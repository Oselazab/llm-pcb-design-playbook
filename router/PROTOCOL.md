# Routing protocol

Rebuilt from the router notes, as no separate routing protocol file existed. It is one step in the playbook's Phase 9 (routing and DRC).
Each step names its gate. Do not start the next step until the gate passes.

0. **Preconditions.** The placement gate has passed. Net classes and the custom rules (`.kicad_dru`) are final and re-applied by a script. `config.yaml` is filled in, with no placeholders left. Set `paths.fab_drc` (or `ROUTER_FAB_DRC`) to your target fab's DRC JSON, or leave `null`/`"default"` to use the local fab profile (`templates/fab_drc_default.json`).
   Gate: `python -c "import rcfg"` loads, and the fixed-net regex matches every plane, mains and power net and no signal net.
1. **Snapshot.** Copy the board to `versions/<board>_<checkpoint>.kicad_pcb` (and the `.kicad_pro`). Never route the only copy.
2. **Export** the geometry from that exact board (`export_geom_pcbnew.py`).
   Gate: the pad count equals the board's pad count, and pads with a clearance override appear as keep-outs or in `pad_clr_overrides`.
2b. **Optional pin swap** (`pin_swap.py`): uncross swappable MCU GPIO/bus pins before routing, update schematic/PCB, and re-verify `pin_pad_sync`.
3. **Strip** (`strip_plan.py`): every net in the routable classes that is not fixed, not under a custom width rule and not in the hard band.
   Gate: the list of stripped nets is reviewed by a human the first time.
4. **Clear the IC rings** if exits are blocked (`cap_replace.py`). Bottom parts and their vias move inward under the body or outward past the ring.
   Gate: the courtyard check and DRC show no new errors. Report the largest move in cap-to-pin distance and any via-in-pad.
5. **Exit plan** (`exit_plan.py`).
   Gate: blocked pins are reported per IC, and the exits pass the same exact clearance as routing.
6. **Route** (`pathfinder_gpu_fast.py`, 30 iterations, pres cap 200, HV layer bias, progressive window expansion, and transactional cluster rip-up legalization) on a fine decimal grid rasterized from exact vector geometry (not from a raster screenshot, so every cell retains net, layer, drill, and pad-override metadata; use rendered images for visual inspection only). Writes `_heatmap.json` for any remaining congestion hotspots.
   Gate: legalisation leaves no overlaps.
   Without a GPU, or with Freerouting, `stages.py route --engine both|freerouting|playbook` replaces steps 5 to 9. Freerouting routes, the gate of step 7 takes out what is illegal, and the rip-up router repairs the open nets.
   Gate: a step is kept only when fewer connections are missing. Read `combine.json` for who did what.
6b. **Smooth** (`smooth_routes.py`, `--mode auto|45|arc`): 2nd-pass CPU/Shapely trace smoother that collapses grid staircases into clean 45-degree octilinear bends or smooth curved fillets while enforcing exact clearances.
   Gate: smoothed segments introduce 0 clearance violations.
6c. **Optional heatmap nudge** (`nudge_parts.py` on `_heatmap.json` + `placement_rules.csv`): if any nets remain open due to component crowding, nudge non-locked passives out of the hotspot while preserving `placement_rules.csv` `max_mm` limits, then re-run `exit_plan.py` and `pathfinder_gpu_fast.py`.
7. **Clearance gate** (`check_clearance.py ... gated.json`): drop every net with a violation (including its exit stubs), using max(own, other, pad_override) clearance across pads, tracks, vias, and keepouts (zone fills are refilled in step 8). Planned nets that are still open are listed in `failed`.
   Gate: 0 violations in the gated output. Look at every net listed as open.
8. **Write-back** (`apply_pcbnew.py --whole-nets`) into a copy next to the `.kicad_pro`.
9. **DRC** (`kicad-cli pcb drc --severity-error`).
   Gate: 0 shorts and no clearance or width errors beyond the snapshot's own. If it fails, drop the offending nets (or fix the geometry gap that caused them) and repeat from 7. Never save a board that fails.
   Compare with the base board, do not only read the new count: `drc_gate.py compare base.json new.json`.
9b. **Plane gate** (`plane_gate.py geom.json base_drc.json new_drc.json`).
   Gate: no net poured on an inner layer has more unconnected items than on the base board.
10. **Record:** nets routed, open nets list, DRC counts by type, copper image, times, and a section in the changes log.

`stages.py route BASE.kicad_pcb WORKDIR` (with `--engine playbook` and cupy installed) runs steps 2 to 9b in this order (without the optional ones and without 6b, which `stages.py polish` replaces) and stops at the first failing gate.

## After the router: closing and cleaning

When three runs end within one net of each other, more routing will not help. Follow the decision ladder and the clean-up order in [`docs/EDIT_PROTOCOL.md`](../docs/EDIT_PROTOCOL.md):

11. **Change the conditions**, one at a time: more layers (`convert_layers.py`), via-in-pad (`finish.via_in_pad`), bottom parts out of the pin band (`cap_replace.py`, then `board_ops.py apply-moves`).
    Gate: DRC of the converted board matches the original; simulated blocked pins drop by at least half before parts move.
12. **Close** (`stages.py finish BASE WORKDIR stitch gaps`): plane stitching, then short gaps.
    Gate: fewer unconnected items, nothing else worse.
13. **Clean** (`stages.py finish BASE WORKDIR via-off-pad`, `stages.py polish BASE WORKDIR`, `reroute_net.py`).
    Gate: `route_audit.py` numbers improve and DRC is no worse.

Plan keys for partial runs: `keep_copper` (nets that are only added to; their copper stays and blocks), `partial` (route the reachable pins of a net and skip the rest), `plane_only_layers` (plane layers a plane net may drop into and signals may not use; list them in `layers` too).

For multi-board regression benchmarking against completed open-source KiCad projects from `boardrepo.com`, see `benchmark_boardrepo.py`.
