# Router results: behaviour and speed, in generic terms

Measured on one 4-layer board: about 500 parts, about 250 signal nets to route, a 0.35 mm-pitch QFN MCU, and 3 routing layers (top, one inner layer, bottom) on a 0.05 mm grid, which gives a raster of about 2600 x 2600 cells.
Hardware: a laptop with a 6 GB mobile RTX GPU (cupy, CUDA 12) and a 4-core CPU.
Read the numbers as rates and ratios. They will differ on other boards.

## Sequential maze router (fastroute*)
| Version | Nets routed | Throughput |
|---|---|---|
| CPU numba Dijkstra (`fastroute3L.py`) | ~82 % of nets | ~2 nets/s overall; search ~12 searches/s |
| GPU wavefront search (`fastroute_gpu.py`) | same count | ~3.5 nets/s; search 2.2x faster than the CPU |
| Incremental clearance index (`fastroute_gpu2.py`) | same count | ~5 nets/s (1.5x over fastroute_gpu) |

- The GPU search is a Bellman-Ford wavefront with alternating row and column sweeps. Its path cost matches Dijkstra to 1e-13 on random grids. Only ties between equal-cost paths can differ.
- Depth-2 transactional rip-up blows up exponentially: single nets ran for tens of minutes to hours. Keep depth 1.
- Changing the net order hardly changes the count. For more nets, change the algorithm (negotiated congestion), not the hardware.

## Pin-exit planner (exit_plan.py)
- About 40–60 pins/s on a 0.35 mm QFN plus two smaller ICs (a few seconds per chip). One `linear_sum_assignment` per side, with conflict removal and re-solve.
- Pins without an exit are almost always caused by bottom-side decoupling parts and their vias sitting in the ring just outside the pins. Clear that ring first (`cap_replace.py`).

## PathFinder on the GPU (pathfinder_gpu_fast.py)
| Variant | Routed after gate | Seconds per iteration | Exact violations before gate |
|---|---|---|---|
| float64, pres uncapped | ~86 % | ~8.5 | a few (<= 0.011 mm) |
| float32, fewer syncs | ~87 % | ~7.6 | ~10 |
| float32 + map for wide nets + pres cap 200 | ~86 % | **~5.8 (about 4.5 late)** | **0** |

- Roughly 40–55 nets per second per negotiation iteration (all nets re-searched in batches).
- The number of overlapping nets falls by about 4x over 30 iterations, then levels off. The rest goes to legalisation, which drops about 8 % of nets.
- Capping the present-congestion factor at about 200 speeds up convergence of the sweeps and removes the last exact violations.

## Write-back and checks
- pcbnew write-back strips, adds and refills: about 400 items/s added and 0.5 k items/s removed. Zone refill takes most of the time (about 10 s for about 25 zones).
- `kicad-cli pcb drc` takes about 1 minute for a board of this size.
- Lesson: the exact clearance gate passed, but KiCad DRC found shorts, because the geometry dump was older than the board. Hand-routed copper added after the export was invisible to the router.
  Fix: always export from the exact board you write to, strip whole nets (`--whole-nets`), and use DRC as the final gate.
- Lesson: pad and footprint clearance overrides (fiducials 0.5 mm) and the larger of two nets' clearances must be in the geometry. Otherwise DRC finds what the gate missed.
