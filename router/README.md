# Router: an external PCB router for KiCad boards

A grid router that runs outside KiCad, with negotiated congestion (PathFinder) on the GPU. It is driven by data files, and exact checks decide what is accepted. KiCad is used only to write the result back and to run DRC.
All board-specific constants live in `config.yaml`. The scripts hold only the algorithms.

## Principles
1. **The LLM writes data and rules. Scripts act. Checks gate.**
   The model edits `config.yaml`, the plan and the net classes. It does not edit coordinates by hand.
   Every step is a script, and every result passes an exact gate before it touches the board.
2. **Results only move forward and stay legal.**
   A step is kept only if it improves the count without adding a violation.
   - Rip-up is transactional: a push is kept only if every pushed net re-routes.
   - Legalisation drops a net rather than leave an overlap.
   - The clearance gate drops any net that still has a violation.
   - The board is saved only when DRC shows no shorts and no new clearance errors.
3. **KiCad is used for write-back and DRC only.**
   Geometry goes out to JSON and routing happens in numpy/cupy. Tracks and vias come back in one edit, then `kicad-cli pcb drc` gives the verdict.
4. **Export from the exact board you write to.**
   A stale geometry dump hides newer hand-routed copper, and the router then routes straight through it.
5. **Clearance between two items is the larger of the two nets' class clearances, plus any pad or footprint override.**
   The other nets' copper is inflated by (their clearance - base). Pads with no net but with an override, such as fiducials or holes, become keep-outs.

## Pipeline
| # | Step | Script | Runs in |
|---|---|---|---|
| 1 | Export geometry (pads, tracks, vias, fills, keep-outs, parts, pad clearance overrides) | `export_geom_pcbnew.py` (or `export_geom.py` with the `cad` IPC library) | KiCad's python |
| 2 | Strip: choose the nets to re-route, remove their copper from the geometry, write the plan | `strip_plan.py` | python |
| 2b | Optional: move bottom-side parts out of an IC's pin-exit ring, or nudge parts out of congestion hotspots | `cap_replace.py`, `nudge_parts.py` | python |
| 2c | Optional: uncross swappable MCU GPIO/bus pins before routing | `pin_swap.py` | python |
| 3 | Exit plan: pin exits for the fine-pitch ICs (stub + via or fan-out, min-cost matching) | `exit_plan.py` | python (CPU) |
| 4 | Route: PathFinder negotiated congestion on the GPU | `pathfinder_gpu_fast.py` (`pathfinder_gpu.py` = float64 reference) | python + cupy |
| 4' | Alternatives: sequential maze router with rip-up | `fastroute3L.py` (CPU, 3 layers), `fastroute4.py` (2 layers), `fastroute_gpu.py`, `fastroute_gpu2.py` | python (+ cupy) |
| 4b | Smooth: 2nd-pass 45-degree / curved trace smoothing (clearance-gated) | `smooth_routes.py` | python |
| 5 | Clearance gate: exact shapely check of the new copper; writes a gated copy without the failing nets | `check_clearance.py` | python |
| 6 | Write-back: strip, add, refill zones, save | `apply_pcbnew.py` (or `apply_fastroute.py` with the IPC API) | KiCad's python |
| 7 | DRC and connectivity | `kicad-cli pcb drc --format json --severity-error`, `connect_check.py` | KiCad CLI / python |

## How to run
Set every `PLACEHOLDER` in `config.yaml` first. Then, from this folder (`KPY` = KiCad's python, `PY` = your python with the requirements):
```sh
KPY export_geom_pcbnew.py my_board.kicad_pcb geom.json
PY  strip_plan.py geom.json my_board.kicad_pro my_board.kicad_dru geom_clean.json plan_strip.json
#   merge plan_strip.json's "nets" into a plan file (see plan_example.json for the router keys)
PY  exit_plan.py geom_clean.json plan.json geom_exits.json exits.json
PY  pathfinder_gpu_fast.py geom_exits.json plan.json route_out.json        # PF_ITERS, PF_PRES_MAX env overrides
PY  smooth_routes.py geom_exits.json plan.json route_out.json route_smooth.json --mode auto
PY  check_clearance.py geom_exits.json plan.json route_smooth.json route_gated.json
KPY apply_pcbnew.py my_board.kicad_pcb plan_strip.json route_gated.json my_board.kicad_pcb --whole-nets [removed.json]
kicad-cli pcb drc --format json --severity-error -o drc.json my_board.kicad_pcb
```
- `--whole-nets` removes all copper of every stripped net, not just the items listed. Use it whenever the board may have changed since the export.
- If exit_plan moves plane fan-out, `exits.json` lists the removed items. Pass them to the write-back as `removed.json`.
- Optional part move: `PY cap_replace.py geom.json plan_strip.json moves.json` gives one new spot per part and its new vias. Apply it, delete each moved part's old copper, export again and continue from step 2.
- Run DRC on a board that sits next to its `.kicad_pro`. Without the project file, KiCad falls back to default rules.

## Files
- `config.yaml`: every board-specific value, with placeholders. Set `paths.fab_drc` (or `ROUTER_FAB_DRC`) to your fab's DRC JSON, or leave `null` to inherit the local fab profile in `templates/fab_drc_default.json`.
- `fab_drc.py`: normalizes user-supplied or EasyEDA Pro fab DRC JSONs into router defaults (`via.d`, `via.drill`, `clearance.base_mm`, `board.edge_keepout_mm`).
- `rcfg.py`: the config loader. Uses PyYAML when installed, otherwise a built-in reader for the subset used here, then applies `fab_drc.py` defaults.
- `smooth_routes.py`: clearance-gated 2nd-pass trace smoother (`--mode auto|45|arc`).
- `nudge_parts.py`: heatmap-driven passive nudger obeying `placement_rules.csv` `max_mm`.
- `pin_swap.py`: pre-routing swappable GPIO/bus crossing optimizer.
- `benchmark_boardrepo.py`: discovers public KiCad boards from `https://boardrepo.com/browse` (or local `.kicad_pcb` files), strips signal nets, re-routes, runs DRC, and writes `results.csv` / `results.md`.

## Benchmarking against BoardRepo
```sh
python benchmark_boardrepo.py --limit 10 --out-dir benchmarks --kicad-python "$KPY"
python benchmark_boardrepo.py --repos foostan/crkbd conorpp/u2f-zero --cpu --fab-drc default
python benchmark_boardrepo.py --local-pcb path/to/board.kicad_pcb --smooth-mode 45
```
- `plan_example.json`: the router plan keys and their generic defaults.
- `PROTOCOL.md`: the step-by-step routing protocol and its gates.
- `RESULTS.md`: measured behaviour and speed, in generic terms.
