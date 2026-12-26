"""stages.py: run a whole write-back stage and stop at the first gate that fails. Works the same on Windows and Linux.

usage: python stages.py route BASE.kicad_pcb WORKDIR [--moves MOVES.json] [--vip-mode all|fallback]
                       [--engine auto|both|freerouting|playbook] [--passes N] [--minutes N] [--rounds N]
       python stages.py finish BASE.kicad_pcb WORKDIR PASS [PASS ...]
       python stages.py polish BASE.kicad_pcb WORKDIR
route    moves (optional), export, strip plan, router, exact clearance gate, write-back, DRC, plane gate
         --engine both         Freerouting routes, the playbook's rip-up router repairs what is open, and so on (combine.py)
                  freerouting  Freerouting alone, playbook the routers of this folder alone (GPU with
                  the pin-exit planner when cupy is installed, else the rip-up router on the CPU)
                  auto         both when FREEROUTING_JAR is set, playbook when it is not (default)
         --passes and --minutes limit one Freerouting run (30, 10), --rounds the turns the two routers take (2)
finish   one or more of stitch | gaps | via-off-pad | relax | ground, each: export, plan, write-back, DRC gate against the board before
polish   relax again and again, leaving out the nets DRC objects to, until the report is stable (at most 6 rounds)
BASE is never changed. Every board is written to WORKDIR with its .kicad_pro and .kicad_dru beside it; the last line names
the accepted board. KICAD_PYTHON (python that has pcbnew) and KICAD_CLI must be set unless they are on PATH."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import combine
import drc_gate
import freeroute
from geomlib import CFG, FIN
from plane_gate import unconnected_by_net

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


def route(st: Stage, moves=None, vip_mode=None, engine="auto", passes=30, minutes=10.0, rounds=2) -> Path:
    if engine == "auto":
        engine = "both" if os.environ.get("FREEROUTING_JAR") else "playbook"
    if engine != "playbook":
        freeroute.find()                                                    # stop now, not after the export
        if vip_mode:
            raise SystemExit("--vip-mode belongs to the pin-exit planner: use it with --engine playbook")
    if engine != "freerouting" and not any(map(importlib.util.find_spec, ("numba", "cupy") if engine == "playbook" else ("numba",))):
        raise SystemExit("the playbook router needs numba (CPU) or cupy (GPU, --engine playbook only): pip install -r requirements.txt")
    print("engine:", engine, flush=True)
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
    if engine == "playbook" and (vip_mode or importlib.util.find_spec("cupy")):
        out, new_drc = route_playbook(st, start, plan, vip_mode)
    else:
        Turns(st, start, plan, passes, minutes).run(engine, rounds)
        out, new_drc = st.path("routed.kicad_pcb"), st.path("routed_drc.json")
    if any(f["layer"] not in ("F.Cu", "B.Cu") for f in json.loads(geom.read_text("utf-8"))["fills"]):
        st.tool("plane_gate.py", geom, base_drc, new_drc)
    st.tool("drc_gate.py", "compare", base_drc, new_drc)
    return out


def route_playbook(st: Stage, start: Path, plan: Path, vip_mode) -> tuple[Path, Path]:
    if vip_mode:
        os.environ["EXIT_SET"] = json.dumps({"vip": {**(FIN.get("via_in_pad") or {}), "mode": vip_mode}})
    st.tool("exit_plan.py", st.path("stripped.json"), st.path("plan_exit.json"), st.path("exits_geom.json"), st.path("exits.json"))
    gone = json.loads(st.path("exits.json").read_text("utf-8"))["removed"]
    st.path("exit_removed.json").write_text(json.dumps(dict(strip_tracks=gone["tracks"], strip_vias=gone["vias"])), encoding="utf-8")
    st.tool("pathfinder_gpu_fast.py", st.path("exits_geom.json"), plan, st.path("routed.json"))
    st.tool("check_clearance.py", st.path("exits_geom.json"), plan, st.path("routed.json"), st.path("routed_ok.json"))   # drops failing nets
    out = st.board("routed")
    st.kicad("apply_pcbnew.py", start, plan, st.path("routed_ok.json"), out, st.path("exit_removed.json"), "--whole-nets")
    return out, st.drc(out, "routed")


class Turns:
    """Freerouting, the playbook's rip-up router, or both in turns, on one plan. The order and the choice of the best result
    are in combine.py; this class runs the programs."""

    def __init__(self, st: Stage, start: Path, plan: Path, passes: int, minutes: float):
        self.st, self.start, self.plan, self.passes, self.minutes = st, start, plan, passes, minutes
        self.bare, self.spec = (json.loads(st.path(n).read_text("utf-8")) for n in ("stripped.json", "plan.json"))
        self.planned = {n["net"] for n in self.spec["nets"]}
        self.fixed = combine.fixed_regex(CFG["nets"]["fixed_regex"], self.bare, self.spec)
        self.drc_hit: set[str] = set()

    def save(self, name, data) -> Path:
        self.st.path(name).write_text(json.dumps(data), encoding="utf-8")
        return self.st.path(name)

    def write(self, copper, tag) -> Path:
        board = self.st.board(tag)
        self.st.kicad("apply_pcbnew.py", self.start, self.plan, self.save(f"{tag}_copper.json", copper), board, "--whole-nets")
        return board

    def freerouting(self, copper, _still, tag) -> dict:
        dsn, out = self.st.path(f"{tag}.dsn"), self.st.path(f"{tag}.json")
        self.st.kicad("export_dsn.py", self.write(copper, f"{tag}_in"), self.plan, dsn)
        self.st.tool("freeroute.py", self.st.path("stripped.json"), self.plan, dsn, out, "--passes", self.passes, "--minutes", self.minutes)
        return json.loads(out.read_text("utf-8"))

    def playbook(self, copper, still, tag) -> dict:
        return self.rip_up(copper, combine.with_copper(self.bare, copper), self.spec["nets"], still, tag)

    def rip_up(self, copper, geom, sizes, only, tag, **extra) -> dict:
        plan = self.save(f"{tag}_plan.json", dict(self.spec, nets=sizes, fixed_regex=self.fixed, partial=True, **extra))
        out = self.st.path(f"{tag}.json")
        os.environ["FR_ONLY"] = "|".join(only)
        try:
            self.st.tool("fastroute3L.py", self.save(f"{tag}_in.json", geom), plan, out)
        finally:
            del os.environ["FR_ONLY"]
        return combine.merge(copper, json.loads(out.read_text("utf-8")))

    def accept(self, copper, tag, repair: bool, tries=3) -> tuple[dict, dict]:
        """Write the board and take out new copper until KiCad's DRC finds no error on it. DRC knows rules the gate does not,
        such as hole to hole. With repair, the rip-up router gets a few tries to route the net elsewhere."""
        while True:
            report = json.loads(self.st.drc(self.write(copper, tag), tag).read_text("utf-8"))
            bad, kinds = combine.blamed(report, copper)
            if not bad:
                return copper, report
            names = {i["net"] for i in bad}
            print(f"  took out {len(bad)} new items with a DRC error ({', '.join(kinds)}), nets {sorted(names)}", flush=True)
            self.drc_hit |= names
            copper = combine.without(copper, bad)
            self.bare = combine.forbid(self.bare, bad, CFG["board"]["copper_layers"])
            if repair and tries and (still := combine.gate(self.bare, self.spec, copper)[1]):
                tries -= 1
                again, left = combine.gate(self.bare, self.spec, self.playbook(copper, sorted(still), f"{tag}_repair{tries}"))
                if combine.missing(left) < combine.missing(still):
                    copper = again
            copper = combine.prune(self.bare, copper, combine.gate(self.bare, self.spec, copper)[1])

    @staticmethod
    def errors(report) -> int:
        return sum(n for k, n in drc_gate.counts(report).items() if k.startswith("error:"))

    def cut_pours(self, report) -> list[str]:
        """Nets outside the plan with more loose pieces than on the base board."""
        base = unconnected_by_net(json.loads(self.st.path("base_drc.json").read_text("utf-8")))
        return [n for n, k in sorted(unconnected_by_net(report).items()) if k > base[n] and n not in self.planned]

    def join_pours(self, copper, report, tag) -> tuple[dict, dict, str]:
        """New tracks can cut a pour apart. Join the pieces with tracks, and keep that only if DRC has fewer errors.
        Returns (copper, DRC report, name of the board)."""
        cut = self.cut_pours(report)
        geom = json.loads(self.st.export(self.st.path(f"{tag}.kicad_pcb"), tag).read_text("utf-8")) if cut else {"fills": []}
        cut = [n for n in cut if n in {f["net"] for f in geom["fills"]}]
        if not cut:
            return copper, report, tag
        print("  pours cut apart by the new tracks:", cut, flush=True)
        sizes = self.spec["nets"] + combine.class_sizes(json.loads(Path(self.spec["pro"]).read_text("utf-8")), cut)
        joined, after = self.accept(self.rip_up(copper, geom, sizes, cut, f"{tag}_join", pours=cut), f"{tag}_pours", repair=True)
        better = self.errors(after) < self.errors(report)
        print(f"  DRC errors {self.errors(report)} -> {self.errors(after)}, {'kept' if better else 'not kept'}", flush=True)
        return (joined, after, f"{tag}_pours") if better else (copper, report, tag)

    def run(self, engine: str, rounds: int) -> None:
        """Leaves routed.kicad_pcb, routed_drc.json and combine.json in the work folder."""
        orders, rounds = ([["freerouting", "playbook"], ["playbook", "freerouting"]], rounds) if engine == "both" else ([[engine]], 1)
        engines, bare, best, history = dict(freerouting=self.freerouting, playbook=self.playbook), self.bare, None, []
        for number, order in enumerate(orders, 1):
            print(f"attempt {number}: {' then '.join(order)}", flush=True)
            self.bare, tag = bare, f"attempt{number}"      # what DRC refused in one attempt says nothing about the next
            copper, still, steps = combine.run(bare, self.spec, engines, order, rounds, tag + "_")
            history += [dict(s, attempt=number) for s in steps]
            copper, report = self.accept(combine.prune(bare, copper, still), tag, repair=engine != "freerouting")
            if engine != "freerouting":
                copper, report, tag = self.join_pours(copper, report, tag)
            still = combine.gate(bare, self.spec, copper)[1]
            if best is None or self.errors(report) < best[0]:
                best = self.errors(report), copper, still, tag, number
            if not still and not self.cut_pours(report):
                break
        _, copper, still, tag, number = best
        for f in ("{}.kicad_pcb", "{}_drc.json", "{}_copper.json"):
            shutil.copyfile(self.st.path(f.format(tag)), self.st.path(f.format("routed")))
        self.st.board("routed")                            # project and rules beside it
        done = len(self.planned) - len(still)
        self.save("combine.json", dict(engine=engine, planned=len(self.planned), joined=done, open=still, attempt=number,
                                       drc_hit=sorted(self.drc_hit), steps=history, **combine.numbers(copper)))
        print(f"joined {done} of {len(self.planned)} planned nets (attempt {number}); open {sorted(still)}", flush=True)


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
    for k, kind in (("--moves", str), ("--vip-mode", str), ("--engine", str), ("--passes", int), ("--minutes", float), ("--rounds", int)):
        if k in a:
            i = a.index(k)
            opt[k[2:].replace("-", "_")] = kind(a[i + 1])
            del a[i:i + 2]
    if len(a) < 3 or a[0] not in ("route", "finish", "polish") or opt.get("engine", "auto") not in ("auto", "both", "freerouting", "playbook"):
        raise SystemExit(__doc__)
    st = Stage(a[1], a[2])
    done = route(st, **opt) if a[0] == "route" else finish(st, a[3:]) if a[0] == "finish" else polish(st)
    print("accepted board:", done)


if __name__ == "__main__":
    main()
