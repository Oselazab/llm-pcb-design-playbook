"""stages.py: run a whole write-back stage and stop at the first gate that fails. Works the same on Windows and Linux.

usage: python stages.py route BASE.kicad_pcb WORKDIR [--moves MOVES.json] [--vip-mode all|fallback]
       python stages.py finish BASE.kicad_pcb WORKDIR PASS [PASS ...]
       python stages.py polish BASE.kicad_pcb WORKDIR
route    moves (optional), export, strip plan, pin exits, GPU router, exact clearance gate, write-back, DRC, plane gate
finish   one or more of stitch | gaps | via-off-pad | relax | ground, each: export, plan, write-back, DRC gate against the board before
polish   relax again and again, leaving out the nets DRC objects to, until the report is stable (at most 6 rounds)
BASE is never changed. Every board is written to WORKDIR with its .kicad_pro and .kicad_dru beside it; the last line names
the accepted board. KICAD_PYTHON (python that has pcbnew) and KICAD_CLI must be set unless they are on PATH."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import drc_gate
from geomlib import FIN

HERE = Path(__file__).resolve().parent


def sh(*cmd, ok=(0,)) -> int:
    print("+", *(Path(c).name if os.sep in str(c) else c for c in map(str, cmd[1:])), flush=True)
    code = subprocess.run([str(c) for c in cmd]).returncode
    if code not in ok:
        raise SystemExit(f"stopped: {Path(str(cmd[1])).name} returned {code}")
    return code


class Stage:
    def __init__(self, base, work):
        self.base, self.work = Path(base).resolve(), Path(work).resolve()
        self.work.mkdir(parents=True, exist_ok=True)
        self.pro = self.base.with_suffix(".kicad_pro")
        self.kpy = os.environ.get("KICAD_PYTHON") or shutil.which("python3") or sys.executable
        if subprocess.run([self.kpy, "-c", "import pcbnew"], capture_output=True).returncode:
            raise SystemExit(f"{self.kpy} has no pcbnew: set KICAD_PYTHON to KiCad's own python")

    def tool(self, name, *args, ok=(0,)):
        return sh(sys.executable, HERE / name, *args, ok=ok)

    def kicad(self, name, *args):
        return sh(self.kpy, HERE / name, *args)

    def path(self, name) -> Path:
        return self.work / name

    def board(self, name) -> Path:
        """A new board path with the project and rule files beside it."""
        b = self.path(name + ".kicad_pcb")
        if b == self.base:
            raise SystemExit("the work folder holds the base board: use another folder")
        for s in (".kicad_pro", ".kicad_dru"):
            shutil.copyfile(self.base.with_suffix(s), b.with_suffix(s))
        return b

    def drc(self, board, name) -> Path:
        r = self.path(name + "_drc.json")
        print("  drc", name, dict(drc_gate.counts(drc_gate.run(board, r))) or "clean", flush=True)
        return r

    def export(self, board, name) -> Path:
        g = self.path(name + "_geom.json")
        self.kicad("export_geom_pcbnew.py", board, g)
        return g


def split(geom: dict, plan: dict):
    """Take the copper of the nets to route out of the geometry. Nets in plan["keep_copper"] are only added to: their copper
    stays, so the exit planner and the router see it as an obstacle, and the exit planner does not plan them."""
    keep = set(plan.get("keep_copper", []))
    nets = ({n["net"] for n in plan["nets"]} | {t["net"] for t in plan.get("strip_tracks", []) + plan.get("strip_vias", [])}) - keep
    full = dict(plan, strip_tracks=[dict(net=t["net"], pts=t["pts"]) for t in geom["tracks"] if t["net"] in nets],
                strip_vias=[dict(net=v["net"], at=v["at"]) for v in geom["vias"] if v["net"] in nets])
    bare = dict(geom, tracks=[t for t in geom["tracks"] if t["net"] not in nets], vias=[v for v in geom["vias"] if v["net"] not in nets])
    return bare, full, dict(full, nets=[n for n in plan["nets"] if n["net"] not in keep])


def route(st: Stage, moves=None, vip_mode=None) -> Path:
    base_drc, start = st.drc(st.base, "base"), st.base
    if moves:
        start = st.board("moved")
        st.kicad("board_ops.py", "apply-moves", st.base, start, moves)
    geom, plan = st.export(start, "start"), st.path("plan.json")
    if not plan.is_file():                      # a plan placed in WORKDIR by hand is used as it is (partial re-routes)
        st.tool("strip_plan.py", geom, st.pro, st.base.with_suffix(".kicad_dru"), st.path("stripped.json"), plan)
    data = json.loads(plan.read_text("utf-8"))
    data.setdefault("pro", str(st.pro))
    data.setdefault("dru", str(st.base.with_suffix(".kicad_dru")))
    plan.write_text(json.dumps(data), encoding="utf-8")
    for name, data in zip(("stripped.json", "plan.json", "plan_exit.json"), split(*(json.loads(f.read_text("utf-8")) for f in (geom, plan)))):
        st.path(name).write_text(json.dumps(data), encoding="utf-8")
    if vip_mode:
        os.environ["EXIT_SET"] = json.dumps({"vip": {**(FIN.get("via_in_pad") or {}), "mode": vip_mode}})
    st.tool("exit_plan.py", st.path("stripped.json"), st.path("plan_exit.json"), st.path("exits_geom.json"), st.path("exits.json"))
    gone = json.loads(st.path("exits.json").read_text("utf-8"))["removed"]
    st.path("exit_removed.json").write_text(json.dumps(dict(strip_tracks=gone["tracks"], strip_vias=gone["vias"])), encoding="utf-8")
    st.tool("pathfinder_gpu_fast.py", st.path("exits_geom.json"), plan, st.path("routed.json"))
    st.tool("check_clearance.py", st.path("exits_geom.json"), plan, st.path("routed.json"), st.path("routed_ok.json"))   # drops failing nets
    out = st.board("routed")
    st.kicad("apply_pcbnew.py", start, plan, st.path("routed_ok.json"), out, st.path("exit_removed.json"), "--whole-nets")
    new_drc = st.drc(out, "routed")
    st.tool("plane_gate.py", geom, base_drc, new_drc)
    st.tool("drc_gate.py", "compare", base_drc, new_drc)
    return out


PASSES = {"stitch": ("stitch_planes.py", True), "gaps": ("gap_close.py", True),
          "via-off-pad": ("via_off_pad.py", False), "relax": ("relax_routes.py", False),
          "ground": ("stitch_ground.py", False)}


def finish(st: Stage, names) -> Path:
    unknown = [n for n in names if n not in PASSES]
    if unknown or not names:
        raise SystemExit(f"unknown pass {unknown}; choose from {list(PASSES)}")
    now, now_drc = st.base, st.drc(st.base, "base")
    for i, name in enumerate(names, 1):
        script, needs_drc = PASSES[name]
        tag = f"{i}_{name}"
        ops, out = st.path(tag + "_ops.json"), st.board(tag)
        st.tool(script, st.export(now, tag), *([now_drc] if needs_drc else []), st.pro, ops)
        st.kicad("board_ops.py", "apply", now, out, ops)
        new = st.drc(out, tag)
        st.tool("drc_gate.py", "compare", now_drc, new)
        now, now_drc = out, new
    return now


def polish(st: Stage, rounds=6) -> Path:
    base_drc = st.drc(st.base, "base")
    if any(k.startswith("error:") for k in drc_gate.counts(json.loads(base_drc.read_text("utf-8")))):
        raise SystemExit("polish needs a fully routed board without DRC errors: finish that first")
    geom, exclude = st.export(st.base, "base"), st.path("exclude.json")
    exclude.write_text("[]", encoding="utf-8")
    for i in range(1, rounds + 1):
        ops, out = st.path("polish_ops.json"), st.board("polished")
        st.tool("relax_routes.py", geom, st.pro, ops, exclude)
        st.kicad("board_ops.py", "apply", st.base, out, ops)
        new = st.drc(out, "polished")
        if st.tool("drc_gate.py", "culprits", new, ops, exclude, ok=(0, 3)) == 0:
            st.tool("drc_gate.py", "compare", base_drc, new)
            return out
    raise SystemExit(f"polish did not settle in {rounds} rounds: see {exclude}")


def main() -> None:
    a = sys.argv[1:]
    opt = {}
    for k in ("--moves", "--vip-mode"):
        if k in a:
            i = a.index(k)
            opt[k] = a[i + 1]
            del a[i:i + 2]
    if len(a) < 3 or a[0] not in ("route", "finish", "polish"):
        raise SystemExit(__doc__)
    st = Stage(a[1], a[2])
    done = route(st, opt.get("--moves"), opt.get("--vip-mode")) if a[0] == "route" else finish(st, a[3:]) if a[0] == "finish" else polish(st)
    print("accepted board:", done)


if __name__ == "__main__":
    main()
