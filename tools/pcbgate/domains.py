"""Domain gate: each fitted part sits inside the band of its own domain.

A part's domain comes from its pads' nets through nets.csv and safety_rules.yaml,
never from net-name guessing. Only barrier parts may span two domains.
"""
from __future__ import annotations

from .board import Board
from .data import NetTable


def check(board: Board, frame: dict, safety: dict, nets: NetTable) -> list[str]:
    bands = frame.get("bands") or []
    if not bands:
        return []
    o = frame.get("outline_mm") or {}
    ox, oy = float(o.get("x0", 0)), float(o.get("y0", 0))
    if board.outline:  # band y values are board-local; shift to the board's own origin
        ox, oy = board.outline[0], board.outline[1]
    barrier_parts = set(safety.get("barrier_parts") or [])
    problems = []
    for fp in board.footprints:
        if fp.dnp or not fp.pads:
            continue
        doms = {nets.domain(p.net) for p in fp.pads if p.net}
        doms.discard(None)
        if len(doms) > 1 and fp.ref not in barrier_parts:
            problems.append(f"{fp.ref}: nets in domains {sorted(doms)} but it is not a barrier part")
            continue
        if fp.ref in barrier_parts or not doms:
            continue
        dom = doms.pop()
        for p in fp.pads:
            y = p.y - oy
            band = next((b for b in bands if float(b["y"][0]) <= y <= float(b["y"][1])), None)
            if band is None:
                problems.append(f"{fp.ref} pad {p.number}: outside every band (y {y:.2f})")
                break
            if band.get("keepout") or band["domain"] != dom:
                problems.append(f"{fp.ref} pad {p.number}: domain {dom} but sits in band {band['domain']}")
                break
    return problems
