"""pin_swap.py: pre-routing GPIO / swappable-pin crossing & wirelength optimizer (SciPy).
usage: python pin_swap.py geom.json swappable.json pin_swaps.json

swappable.json format:
  {"groups": [{"ic": "U1", "pins": ["12", "13", "14", "15"]}]}

For each swappable group on an IC, finds each pin's partner centroid (average position of all
other pads on that net) and solves minimum-wirelength assignment via linear_sum_assignment,
reducing ratsnest crossings before routing starts.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np
from scipy.optimize import linear_sum_assignment


def _segments_cross(a1, a2, b1, b2) -> bool:
    def ccw(p, q, r):
        return (r[1] - p[1]) * (q[0] - p[0]) > (q[1] - p[1]) * (r[0] - p[0])
    return ccw(a1, b1, b2) != ccw(a2, b1, b2) and ccw(a1, a2, b1) != ccw(a1, a2, b2)


def _count_crossings(pairs: list[tuple[tuple[float, float], tuple[float, float]]]) -> int:
    n = 0
    for i in range(len(pairs)):
        for j in range(i + 1, len(pairs)):
            if _segments_cross(pairs[i][0], pairs[i][1], pairs[j][0], pairs[j][1]):
                n += 1
    return n


def optimize_swaps(geom: dict, swappable: dict) -> dict:
    """Compute optimal pin-to-net swaps for each swappable group."""
    pads_by_net: dict[str, list[dict]] = {}
    ic_pads: dict[tuple[str, str], dict] = {}
    for p in geom.get("pads", []):
        ic_pads[(p["ref"], str(p["num"]))] = p
        if p.get("net"):
            pads_by_net.setdefault(p["net"], []).append(p)

    swaps = []
    total_cross_before = 0
    total_cross_after = 0
    total_len_before = 0.0
    total_len_after = 0.0

    for grp in swappable.get("groups", []):
        ic = grp["ic"]
        pins = [str(p) for p in grp["pins"]]
        active_pins = []
        nets = []
        targets = []

        for pin in pins:
            pad = ic_pads.get((ic, pin))
            if not pad or not pad.get("net"):
                continue
            net = pad["net"]
            others = [op["at"] for op in pads_by_net.get(net, []) if not (op["ref"] == ic and str(op["num"]) == pin)]
            if not others:
                continue
            tx = sum(pt[0] for pt in others) / len(others)
            ty = sum(pt[1] for pt in others) / len(others)
            active_pins.append((pin, tuple(pad["at"])))
            nets.append(net)
            targets.append((tx, ty))

        k = len(active_pins)
        if k < 2:
            continue

        orig_pairs = [(active_pins[i][1], targets[i]) for i in range(k)]
        cross_before = _count_crossings(orig_pairs)
        len_before = sum(math.hypot(a[0] - b[0], a[1] - b[1]) for a, b in orig_pairs)

        cost = np.zeros((k, k), dtype=np.float64)
        for i in range(k):
            px, py = active_pins[i][1]
            for j in range(k):
                tx, ty = targets[j]
                cost[i, j] = math.hypot(px - tx, py - ty)

        row_ind, col_ind = linear_sum_assignment(cost)
        new_pairs = [(active_pins[r][1], targets[c]) for r, c in zip(row_ind, col_ind)]
        cross_after = _count_crossings(new_pairs)
        len_after = sum(math.hypot(a[0] - b[0], a[1] - b[1]) for a, b in new_pairs)

        total_cross_before += cross_before
        total_cross_after += cross_after
        total_len_before += len_before
        total_len_after += len_after

        for r, c in zip(row_ind, col_ind):
            pin_r = active_pins[r][0]
            old_net = nets[r]
            new_net = nets[c]
            if old_net != new_net:
                swaps.append({
                    "ic": ic,
                    "pin": pin_r,
                    "from_net": old_net,
                    "to_net": new_net,
                })

    return {
        "swaps": swaps,
        "crossings_before": total_cross_before,
        "crossings_after": total_cross_after,
        "length_before_mm": round(total_len_before, 3),
        "length_after_mm": round(total_len_after, 3),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Pre-routing swappable-pin crossing optimizer")
    ap.add_argument("geom")
    ap.add_argument("swappable")
    ap.add_argument("out")
    args = ap.parse_args(argv)

    geom = json.loads(Path(args.geom).read_text(encoding="utf-8"))
    swappable = json.loads(Path(args.swappable).read_text(encoding="utf-8"))
    res = optimize_swaps(geom, swappable)
    Path(args.out).write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(
        f"pin_swap: {len(res['swaps'])} swaps | crossings {res['crossings_before']} -> {res['crossings_after']} | "
        f"length {res['length_before_mm']} -> {res['length_after_mm']} mm"
    )


if __name__ == "__main__":
    main()
