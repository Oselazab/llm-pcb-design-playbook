# External GPU Router Guide (`router/`)

The `router/` package is an external grid-based PCB router for KiCad boards. It exports exact board geometry to JSON, plans fine-pitch IC pin exits, runs **PathFinder negotiated-congestion routing on the GPU** (CuPy) or sequential maze routing on CPU/GPU, smooths grid staircases into 45° or curved fillets, enforces **exact Shapely clearances**, and writes legal copper back into KiCad.

> **Golden Rule:** All board-specific constants live in `router/config.yaml`. Scripts contain only algorithms. Never route from a stale geometry export.

---

## Routing Pipeline (`router/PROTOCOL.md`)

```mermaid
flowchart TD
    S0["0. Preconditions<br/>pcbgate placement PASS, .kicad_dru current, config.yaml set"] --> S1["1. Snapshot<br/>Copy .kicad_pcb + .kicad_pro"]
    S1 --> S2["2. Export Geometry<br/>export_geom_pcbnew.py -> geom.json"]
    S2 --> S2b["2b. Optional Pin Swap<br/>pin_swap.py (uncross swappable GPIO/bus)"]
    S2b --> S3["3. Strip Routable Nets<br/>strip_plan.py -> geom_clean.json + plan_strip.json"]
    S3 --> S4["4. Optional Ring Clear<br/>cap_replace.py (move bottom passives out of QFN ring)"]
    S4 --> S5["5. Pin-Exit Planner<br/>exit_plan.py -> geom_exits.json + exits.json"]
    S5 --> S6["6. GPU PathFinder Route<br/>pathfinder_gpu_fast.py -> route_out.json + _heatmap.json"]
    S6 --> S6b["6b. Trace Smoothing<br/>smooth_routes.py --mode auto|45|arc -> route_smooth.json"]
    S6b --> S6c{"Open nets from<br/>crowding?"}
    S6c -->|Yes| NUDGE["6c. nudge_parts.py<br/>(respects placement_rules.csv max_mm)"]
    NUDGE --> S5
    S6c -->|No| S7["7. Exact Clearance Gate<br/>check_clearance.py -> route_gated.json"]
    S7 --> S8["8. Write-Back<br/>apply_pcbnew.py --whole-nets"]
    S8 --> S9["9. Final Verdict<br/>kicad-cli pcb drc --severity-error + connect_check.py"]
```

---

## Router Behaviour (`router/NOTES.md`)

- **Negotiated congestion beats net ordering:** Reordering nets in the sequential maze routers (`fastroute*`) barely changes how many nets they complete. Use PathFinder (`pathfinder_gpu_fast.py`) for more.
- **Cap `pres` at 200:** It helps the sweeps converge and avoids small rounding violations at the exact clearance gate.
- **Clear the IC exit ring first:** Blocked QFN pins are almost always caused by bottom-side decoupling caps and their vias sitting in the exit ring. Run `cap_replace.py` before `exit_plan.py`.

---

## Trace Smoothing & Multi-Domain Clearance

![Trace Smoothing and Domains](images/router-smoothing-and-domains.png)

- **2nd-Pass Trace Smoothing (`smooth_routes.py`):** Collapses 0.05 mm grid staircases into clean **45° octilinear bends** (`--mode 45`), **smooth curved fillets** (`--mode arc`), or `--mode auto`, while verifying every smoothed segment against exact clearances.
- **Exact Clearance Gate (`check_clearance.py`):** Uses Shapely with dynamic `max_clr` buffering (replacing fixed 0.5 mm buffers), enforces `pad_clr_overrides` and drops any failing net along with its exit stubs and vias into `gated_out.json`. Zone fills are ignored because the write-back refills them. Nets whose pads are still not joined are listed in `failed` as open.
- **Variable Fab DRC (`fab_drc.py`):** Normalizes user-supplied or EasyEDA Pro DRC JSON files (`paths.fab_drc` in `config.yaml` or `ROUTER_FAB_DRC` env var) into router defaults (`via.d`, `via.drill`, `clearance.base_mm`, `board.edge_keepout_mm`). Leaving it `null` inherits [`templates/fab_drc_default.json`](../templates/fab_drc_default.json).

---

## Quick Command Sequence

From `router/` (`KPY` = KiCad's Python, `PY` = your Python environment with CuPy/Shapely):

```sh
KPY export_geom_pcbnew.py my_board.kicad_pcb geom.json
PY  strip_plan.py geom.json my_board.kicad_pro my_board.kicad_dru geom_clean.json plan_strip.json
PY  exit_plan.py geom_clean.json plan.json geom_exits.json exits.json
PY  pathfinder_gpu_fast.py geom_exits.json plan.json route_out.json
PY  smooth_routes.py geom_exits.json plan.json route_out.json route_smooth.json --mode auto
PY  check_clearance.py geom_exits.json plan.json route_smooth.json route_gated.json
KPY apply_pcbnew.py my_board.kicad_pcb plan_strip.json route_gated.json my_board.kicad_pcb --whole-nets exits.json
kicad-cli pcb drc --format json --severity-error -o drc.json my_board.kicad_pcb
```

## After the Router: Closing and Cleaning

```sh
PY  stages.py route  my_board.kicad_pcb work_route                    # the sequence above, with DRC and plane gates
PY  stages.py finish work_route/routed.kicad_pcb work_close stitch gaps
PY  stages.py finish work_close/2_gaps.kicad_pcb work_vias via-off-pad
PY  stages.py polish work_vias/1_via-off-pad.kicad_pcb work_polish
PY  route_audit.py geom.json my_board.kicad_pro audit.json
```

Set `KICAD_PYTHON` and `KICAD_CLI` first unless both are on `PATH`. When to add layers, allow via-in-pad, move parts or hand over to a person is decided with the ladder in [`EDIT_PROTOCOL.md`](EDIT_PROTOCOL.md).

See [`router/README.md`](../router/README.md) and [`router/PROTOCOL.md`](../router/PROTOCOL.md) for full details.
