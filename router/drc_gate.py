"""drc_gate.py: run KiCad DRC and compare it with the base board, because "0 new errors" is only a fact after a comparison.

usage: python drc_gate.py run board.kicad_pcb report.json        (needs kicad-cli: PATH, or KICAD_CLI)
       python drc_gate.py compare base.json new.json             exit 1 when any count got worse
       python drc_gate.py compare zero new.json                  exit 1 unless the board is clean
       python drc_gate.py culprits report.json ops.json exclude.json   exit 0 stable, 3 new exclusions written, 1 stuck

run refills the zones and refuses a board without its .kicad_pro and .kicad_dru beside it: KiCad would silently use default
rules. One unknown property in a .kicad_dru also switches the whole file off without an error, so after every rule edit plant
a violation the new rule must catch (see docs/EDIT_PROTOCOL.md).
culprits finds the edits of ops.json that lie within 0.3 mm of a DRC error or an unconnected end and adds their
[net, layer] to exclude.json, so the pass can run again without them."""
import collections
import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path


def kicad_cli() -> str:
    c = os.environ.get("KICAD_CLI") or shutil.which("kicad-cli")
    if not c:
        raise SystemExit("kicad-cli not found: put it on PATH or set KICAD_CLI")
    return c


def run(board, report) -> dict:
    board = Path(board)
    missing = [board.with_suffix(s).name for s in (".kicad_pro", ".kicad_dru") if not board.with_suffix(s).is_file()]
    if missing:
        raise SystemExit(f"{missing} not found next to {board.name}: DRC would run with default rules")
    Path(report).unlink(missing_ok=True)                  # an old report must never pass for a new one
    subprocess.run([kicad_cli(), "pcb", "drc", "--refill-zones", "--format", "json", "--severity-all", "-o", str(report), str(board)],
                   check=True, stdout=subprocess.DEVNULL)
    return json.loads(Path(report).read_text(encoding="utf-8"))


def counts(report: dict) -> collections.Counter:
    c = collections.Counter(f'{v["severity"]}:{v["type"]}' for v in report["violations"])
    c["error:unconnected"] = len(report["unconnected_items"])
    c["error:schematic_parity"] = len(report.get("schematic_parity") or [])
    return +c


def worse(base: collections.Counter, new: collections.Counter) -> list[tuple[str, int, int]]:
    return [(k, base[k], new[k]) for k in sorted(set(base) | set(new)) if new[k] > base[k]]


def seg_dist(p, a, b) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = dx * dx + dy * dy
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / n)) if n else 0.0
    return math.dist(p, (a[0] + t * dx, a[1] + t * dy))


def culprits(report: dict, ops: dict, near: float = 0.3) -> set:
    groups = [v["items"] for v in report["violations"] if v["severity"] == "error"] + [u["items"] for u in report["unconnected_items"]]
    pts = [(i["pos"]["x"], i["pos"]["y"]) for g in groups for i in g]
    out = {(t["net"], t["layer"]) for t in ops["tracks"] if any(seg_dist(p, t["a"], t["b"]) < near for p in pts)}
    return out | {(t["net"], t["layer"]) for t in ops["remove_tracks"] if any(seg_dist(p, *t["pts"]) < near for p in pts)}


def main() -> int:
    load = lambda f: json.loads(Path(f).read_text(encoding="utf-8"))
    if len(sys.argv) < 4:
        raise SystemExit(__doc__)
    cmd, a, b = sys.argv[1:4]
    if cmd == "run":
        print(dict(counts(run(a, b))) or "clean")
        return 0
    if cmd == "compare":
        base, new = collections.Counter() if a == "zero" else counts(load(a)), counts(load(b))
        for k in sorted(set(base) | set(new)):
            print(f"{'WORSE' if new[k] > base[k] else 'ok':5s} {k:36s} {base[k]:5d} -> {new[k]:5d}")
        bad = worse(base, new)
        print("drc gate:", "FAIL" if bad else "PASS")
        return 1 if bad else 0
    if cmd == "culprits":
        f = Path(sys.argv[4])
        old = {tuple(x) for x in load(f)} if f.is_file() else set()
        rep = load(a)
        new = culprits(rep, load(b)) - old
        f.write_text(json.dumps(sorted(old | new)), encoding="utf-8")
        errors = any(v["severity"] == "error" for v in rep["violations"]) or bool(rep["unconnected_items"])
        print("culprits:", f"{len(new)} new exclusions" if new else "STUCK: errors that no edit explains" if errors else "stable")
        return 3 if new else 1 if errors else 0
    raise SystemExit(__doc__)


if __name__ == "__main__":
    sys.exit(main())
