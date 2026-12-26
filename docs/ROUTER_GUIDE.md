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

## Two Routers, One Command

`stages.py route --engine both` uses [Freerouting](https://github.com/freerouting/freerouting) and the playbook's own rip-up router on the same plan:

```mermaid
flowchart LR
    P["Plan<br/>(strip_plan.py)"] --> F["Freerouting<br/>all planned nets"]
    F --> G1["Exact clearance gate<br/>takes out illegal pieces"]
    G1 --> R["Rip-up router<br/>open nets only"]
    R --> G2["Exact clearance gate"]
    G2 -->|"still open: next round"| F
    G2 -->|best result| D["KiCad DRC<br/>refused pieces are routed elsewhere"]
    D --> J["Join pours the<br/>new tracks cut apart"]
    J --> E["plane gate + DRC gate"]
    J -.->|"still open: second attempt,<br/>rip-up router first"| R
```

- **Only progress is kept.** A step counts when fewer connections are missing than before. Otherwise its copper is thrown away.
- **Both routers see the same board.** Freerouting gets the planned nets only, at the width and clearance of the plan and with the via of `config.yaml`. It also gets the keepouts KiCad's DSN export leaves out: board edge clearance, pads with a clearance override, and copper graphics.
- **Second attempt.** If nets are still open after DRC, the whole step runs again with the rip-up router first. The attempt with fewer DRC errors becomes `routed.kicad_pcb`.
- **DRC decides last.** A new piece that DRC refuses is taken out, and the rip-up router looks for another way. Freerouting may neck a track down to reach a tight pad, but never below the board's minimum width.
- **`combine.json`** in the work folder lists every step, which router made it, and the nets that stay open.

| `--engine` | What runs | Needs |
|---|---|---|
| `both` | Freerouting and the rip-up router in turns | Java 25, `FREEROUTING_JAR`, `numba` |
| `freerouting` | Freerouting alone, same gates | Java 25, `FREEROUTING_JAR` |
| `playbook` | The routers of this folder: PathFinder with the exit planner when `cupy` is installed, otherwise the rip-up router | `cupy` or `numba` |
| `auto` (default) | `both` when `FREEROUTING_JAR` is set, otherwise `playbook` | |

```sh
export FREEROUTING_JAR=~/tools/freerouting-2.5.0.jar     # from its releases page; JAVA=... if the java on PATH is older than 25
PY stages.py route my_board.kicad_pcb work_route --engine both --minutes 10
```

`--passes` and `--minutes` limit one Freerouting run (30 and 10). `--rounds` limits the turns (2).

**Your board stays on your machine.** Freerouting runs as a local program. `freeroute.py` switches off its usage statistics and never uses its web API.

**What neither router does:** differential pairs, length matching and impedance. Route those nets by hand first and add them to `nets.fixed_regex`. Freerouting is GPL-3.0 and is not included here; it is started as a separate program.

### Comparison on KiCad's demo boards

Each finished demo board was stripped of its tracks and routed again (`benchmark_boardrepo.py --engine …`). Setup: KiCad 10.0.9, Freerouting 2.5.0 with a limit of 4 minutes per run, 4 CPU cores, no GPU. "Missing" counts the unconnected items KiCad's DRC reports afterwards, cut ground pours included.

| Board | Nets | `both` | `freerouting` | `playbook` (CPU) |
|---|---|---|---|---|
| `pic_programmer` | 33 | 33 joined, 0 missing, 32 s | 33 joined, 5 missing, 15 s | 33 joined, 0 missing, 39 s |
| `complex_hierarchy` | 49 | 49 joined, 0 missing, 19 s | 49 joined, 2 missing, 15 s | 49 joined, 0 missing, 32 s |
| `multichannel_mixer` | 77 | 77 joined, 0 missing, 102 s | 73 joined, 8 missing, 63 s | 77 joined, 0 missing, 59 s |
| `interf_u` | 109 | 109 joined, 0 missing, 170 s | 109 joined, 1 missing, 166 s | 86 joined, 29 missing, 107 s |
| `StickHub` (dense) | 44 | 40 joined, 14 missing, 14 min | 33 joined, 22 missing, 3 min | 39 joined, 35 missing, 16 s |
| `One-Air-Max` (4 layers) | 110 | 106 joined, 22 missing, 26 min | 101 joined, 39 missing, 5 min | 99 joined, 30 missing, 8 min |
| `tinytapeout-demo` (4 layers) | 107 | 66 joined, 60 missing, 32 min | 45 joined, 132 missing, 5 min | 65 joined, 128 missing, 3 min |

- `both` finished the first four boards. On those, `freerouting` left connections open on every board and `playbook` on one.
- No engine finished the three dense boards. `both` left the fewest connections open, but it takes up to four Freerouting runs, so it is the slowest. Expect to move parts or finish such boards by hand.
- On `One-Air-Max` every engine also added `solder_mask_bridge` errors (10 on the finished board; 12 with `freerouting`, 15 with `playbook`, 16 with `both`).
- Thermal reliefs are not repaired: `complex_hierarchy` ends with 1 new `starved_thermal` error and `interf_u` with 2, whichever engine is used. Fix those by hand.
- A net can be joined and still show up as missing: tracks may cut a ground pour into pieces. `both` and `playbook` join the pieces again where there is room (on `One-Air-Max` some stay open).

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
PY  stages.py route  my_board.kicad_pcb work_route --engine both      # or --engine playbook for the sequence above; with DRC and plane gates
PY  stages.py finish work_route/routed.kicad_pcb work_close stitch gaps
PY  stages.py finish work_close/2_gaps.kicad_pcb work_vias via-off-pad
PY  stages.py polish work_vias/1_via-off-pad.kicad_pcb work_polish
PY  route_audit.py geom.json my_board.kicad_pro audit.json
```

Set `KICAD_PYTHON` and `KICAD_CLI` first unless both are on `PATH`. When to add layers, allow via-in-pad, move parts or hand over to a person is decided with the ladder in [`EDIT_PROTOCOL.md`](EDIT_PROTOCOL.md).

See [`router/README.md`](../router/README.md) and [`router/PROTOCOL.md`](../router/PROTOCOL.md) for full details.
