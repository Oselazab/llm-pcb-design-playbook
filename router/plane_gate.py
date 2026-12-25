"""plane_gate.py: plane-island gate. A write-back may not cut any plane net into more islands than the base board has.

usage: python plane_gate.py geom.json base_drc.json new_drc.json
Plane nets are the nets poured on an inner layer. Per plane net, the "unconnected" items of the new board's KiCad DRC
must not exceed those of the base board's. Exit code 1 when any plane got worse."""
import collections
import json
import sys
from pathlib import Path

from geomlib import net_in


def unconnected_by_net(report: dict) -> collections.Counter:
    c = collections.Counter()
    for v in report["unconnected_items"]:
        c[net_in(v["items"][0]["description"]) or "?"] += 1
    return c


def compare(geom: dict, base: dict, new: dict) -> list[dict]:
    planes = sorted({f["net"] for f in geom["fills"] if f["layer"] not in ("F.Cu", "B.Cu")})
    a, b = unconnected_by_net(base), unconnected_by_net(new)
    return [dict(net=n, base=a[n], new=b[n], worse=b[n] > a[n]) for n in planes]


def main() -> int:
    geom, base, new = (json.loads(Path(f).read_text(encoding="utf-8")) for f in sys.argv[1:4])
    rows = compare(geom, base, new)
    if not rows:
        print("plane gate: FAIL no inner-layer pours in the geometry (wrong file, or zones not filled)")
        return 1
    for r in rows:
        print(f"{'WORSE' if r['worse'] else 'ok':5s} {r['net']:24s} unconnected {r['base']:4d} -> {r['new']:4d}")
    bad = [r["net"] for r in rows if r["worse"]]
    print("plane gate:", "FAIL " + ", ".join(bad) if bad else "PASS")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
