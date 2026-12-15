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
    frame_y0 = float(o.get("y0", 0))
    board_y0 = board.outline[1] if board.outline else frame_y0
    barrier_parts = set(safety.get("barrier_parts") or [])
    problems = []
    for fp in board.footprints:
        if fp.dnp or not fp.pads:
            continue
        named_nets = [p.net for p in fp.pads if p.net]
        doms = {nets.domain(n) for n in named_nets}
        doms.discard(None)
        if len(doms) > 1 and fp.ref not in barrier_parts:
            problems.append(f"{fp.ref}: nets in domains {sorted(doms)} but it is not a barrier part")
            continue
        if fp.ref in barrier_parts:
            continue
        if not doms:
            if named_nets:
                problems.append(f"{fp.ref}: pads have nets {sorted(set(named_nets))} with no domain in nets.csv")
            continue
        dom = doms.pop()
        for p in fp.pads:
            y = (p.y - board_y0) + frame_y0
            band = next((b for b in bands if float(b["y"][0]) <= y <= float(b["y"][1])), None)
            if band is None:
                problems.append(f"{fp.ref} pad {p.number}: outside every band (y {y:.2f})")
                break
            if band.get("keepout") or band["domain"] != dom:
                problems.append(f"{fp.ref} pad {p.number}: domain {dom} but sits in band {band['domain']}")
                break
    return problems
