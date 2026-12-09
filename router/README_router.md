# Fast external router: quick reference
Run from this folder after filling in `config.yaml`:
`python fastroute3L.py geom_clean.json plan.json out.json` (CPU), or the GPU versions with the same arguments.
- Requires numpy, scipy, numba, shapely, pillow, and cupy for the GPU scripts.
- `geom_clean.json` is the board geometry with the signal copper stripped. Make it with `strip_plan.py` from an `export_geom_pcbnew.py` (or `export_geom.py`) dump.
- `out.json` holds the new tracks and vias. Write them back with `apply_pcbnew.py` (KiCad's python) or `apply_fastroute.py` (KiCad IPC API).
  The removal lists come from the strip plan (`strip_tracks` / `strip_vias`).
