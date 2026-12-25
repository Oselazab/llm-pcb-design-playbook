# Router notes: how the routers behave

No speed or completion figures are given here. Measure your own boards with `benchmark_boardrepo.py`, or read the times a run prints.

## Sequential maze router (fastroute*)
- `fastroute3L.py` searches on the CPU. `fastroute_gpu.py` moves the search to the GPU, and `fastroute_gpu2.py` adds an incremental clearance index. They differ in speed, not in how many nets they route.
- The GPU search is a Bellman-Ford wavefront with alternating row and column sweeps. It finds the same path cost as Dijkstra. Only ties between equal-cost paths can differ.
- Depth-2 transactional rip-up blows up exponentially. Keep depth 1.
- Changing the net order hardly changes the count. For more nets, change the algorithm (negotiated congestion), not the hardware.

## Pin-exit planner (exit_plan.py)
- One `linear_sum_assignment` per side, with conflict removal and re-solve.
- Pins without an exit are almost always caused by bottom-side decoupling parts and their vias sitting in the ring just outside the pins. Clear that ring first (`cap_replace.py`).

## PathFinder on the GPU (pathfinder_gpu_fast.py)
- `pathfinder_gpu.py` is the float64 reference. The fast version uses float32, fewer syncs and a map for wide nets.
- The number of overlapping nets falls quickly at first, then levels off. The rest goes to legalisation, which drops the nets it cannot make legal.
- Capping the present-congestion factor (`PF_PRES_MAX`, 200) helps the sweeps converge and avoids small rounding violations at the exact gate.

## Write-back and checks
- In the pcbnew write-back, the zone refill takes most of the time.
- The exact clearance gate can pass while KiCad DRC finds shorts, when the geometry dump is older than the board. Hand-routed copper added after the export is invisible to the router.
  Fix: always export from the exact board you write to, strip whole nets (`--whole-nets`), and use DRC as the final gate.
- Pad and footprint clearance overrides (fiducials, for example) and the larger of two nets' clearances must be in the geometry. Otherwise DRC finds what the gate missed.
