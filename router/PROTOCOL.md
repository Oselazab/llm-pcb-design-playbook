# Routing protocol

Rebuilt from the router notes, as no separate routing protocol file existed. It is one step in the playbook's Phase 9 (routing and DRC).
Each step names its gate. Do not start the next step until the gate passes.

0. **Preconditions.** The placement gate has passed. Net classes and the custom rules (`.kicad_dru`) are final and re-applied by a script. `config.yaml` is filled in, with no placeholders left.
   Gate: `python -c "import rcfg"` loads, and the fixed-net regex matches every plane, mains and power net and no signal net.
1. **Snapshot.** Copy the board to `versions/<board>_<checkpoint>.kicad_pcb` (and the `.kicad_pro`). Never route the only copy.
2. **Export** the geometry from that exact board (`export_geom_pcbnew.py`).
   Gate: the pad count equals the board's pad count, and pads with a clearance override appear as keep-outs or in `pad_clr_overrides`.
3. **Strip** (`strip_plan.py`): every net in the routable classes that is not fixed, not under a custom width rule and not in the hard band.
   Gate: the list of stripped nets is reviewed by a human the first time.
4. **Clear the IC rings** if exits are blocked (`cap_replace.py`). Bottom parts and their vias move inward under the body or outward past the ring.
   Gate: the courtyard check and DRC show no new errors. Report the largest move in cap-to-pin distance and any via-in-pad.
5. **Exit plan** (`exit_plan.py`).
   Gate: blocked pins are reported per IC, and the exits pass the same exact clearance as routing.
6. **Route** (`pathfinder_gpu_fast.py`, 30 iterations, pres cap 200).
   Gate: legalisation leaves no overlaps.
7. **Clearance gate** (`check_clearance.py ... gated.json`): drop every net with a violation, using max(own, other) clearance and the overrides.
   Gate: 0 violations in the gated output.
8. **Write-back** (`apply_pcbnew.py --whole-nets`) into a copy next to the `.kicad_pro`.
9. **DRC** (`kicad-cli pcb drc --severity-error`).
   Gate: 0 shorts and no clearance or width errors beyond the snapshot's own. If it fails, drop the offending nets (or fix the geometry gap that caused them) and repeat from 7. Never save a board that fails.
10. **Record:** nets routed, open nets list, DRC counts by type, copper image, times, and a section in the changes log.
