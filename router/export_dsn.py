"""export_dsn.py: write the Specctra DSN file for Freerouting with KiCad's own exporter.

usage: <kicad python> export_dsn.py board.kicad_pcb plan.json out.dsn
The copper of the planned nets stays movable. All other copper is locked in memory, so Freerouting routes around it. The
board file is not changed. It must have its .kicad_pro beside it, or KiCad exports default widths and clearances."""
import json
import sys

import pcbnew

src, plan_file, dst = sys.argv[1:4]
with open(plan_file, encoding="utf-8") as f:
    plan = json.load(f)
movable = {n["net"] for n in plan["nets"]} - set(plan.get("keep_copper", []))
board = pcbnew.LoadBoard(src)
locked = 0
for t in board.GetTracks():
    fixed = t.GetNetname() not in movable
    t.SetLocked(fixed)
    locked += fixed
if not pcbnew.ExportSpecctraDSN(board, dst):
    raise SystemExit("KiCad could not write the DSN file: the board needs one closed outline on Edge.Cuts")
print(f"wrote {dst}: {len(board.GetTracks())} track items, {locked} locked")
