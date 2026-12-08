"""Footprint gate: every footprint on the board is listed in footprints.csv as VERIFIED."""
from __future__ import annotations

from .board import Board


def check(board: Board, rows: list[dict]) -> list[str]:
    table = {r["footprint"]: r for r in rows}
    problems = []
    seen = set()
    for fp in board.footprints:
        if fp.dnp:
            continue
        if fp.properties.get("VERIFY", "").strip() or "VERIFY" in fp.properties.get("Status", "").upper():
            problems.append(f"{fp.ref}: footprint carries a VERIFY flag")
        if fp.lib_id in seen:
            continue
        seen.add(fp.lib_id)
        r = table.get(fp.lib_id)
        if r is None:
            problems.append(f"{fp.lib_id} (first used by {fp.ref}): not in footprints.csv")
            continue
        if r.get("status", "").upper() != "VERIFIED":
            problems.append(f"{fp.lib_id}: status {r.get('status') or 'blank'}, not VERIFIED")
        pads = {p.number for p in fp.pads if p.number}
        if r.get("pad_count") and r["pad_count"].isdigit() and int(r["pad_count"]) != len(pads):
            problems.append(f"{fp.lib_id}: footprints.csv says {r['pad_count']} pads, board has {len(pads)}")
        if r.get("symbol_pin_count") and r.get("pad_count") and r["symbol_pin_count"] != r["pad_count"]:
            problems.append(f"{fp.lib_id}: {r['pad_count']} pads but the symbol has {r['symbol_pin_count']} pins")
        stock = r.get("source_doc", "").lower().startswith("kicad")
        for col in ("source_doc", "source_page", "height_mm"):
            if col == "source_page" and stock:
                continue  # stock-library footprints cite the library, not a datasheet page
            if not r.get(col):
                problems.append(f"{fp.lib_id}: {col} is blank")
        if r.get("body_outline", "").lower() not in ("yes", "y", "true"):
            problems.append(f"{fp.lib_id}: body outline not confirmed")
    return problems
