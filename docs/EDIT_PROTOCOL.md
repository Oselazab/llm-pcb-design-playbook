# Edit protocol: from "mostly routed" to an ordered board

[`router/PROTOCOL.md`](../router/PROTOCOL.md) gets most nets routed. This page covers what comes after: closing the last nets, cleaning up, taking review findings back into the board, and releasing files that build the board you checked. Each rule below prevents a known failure or has measurably helped.

## 1. The edit loop

Every change to a board file, however small, runs this loop. `router/stages.py` does it for the standard passes.

1. **Copy.** Start from the owner's latest saved board. Write to a new file with its `.kicad_pro` and `.kicad_dru` beside it. The tools refuse to overwrite their input.
2. **Export** the geometry from that exact file.
3. **Plan as data.** A pass writes an edit list (JSON), never the board. Format:
   `{"remove_tracks": [{net, layer, pts}], "remove_vias": [{net, at}], "move_vias": [{net, old, new}], "tracks": [{net, layer, w, a, b}], "vias": [{net, at, d, drill}]}`
4. **Check exactly** against real shapes (`router/geomlib.py`): the larger of both nets' clearances and any pad override, plus 0.01 mm. A raster may propose; it never decides.
5. **Apply** with `board_ops.py apply`. A removal that matches nothing stops the run, because it means the plan came from another board.
6. **Refill zones, run DRC, compare** with the board before the edit (`drc_gate.py compare`). Also run `plane_gate.py`: no plane may fall into more pieces.
7. **Keep or revert the whole edit.** Never patch a failed edit by hand on top. `drc_gate.py culprits` finds which nets caused the errors, so the pass can run again without them.
8. **Record** the version, what changed, why, the counts before and after, and the script with its arguments. Save the script in the project folder. A script that only ever existed in a cloud session is lost with it.

## 2. Closing the last nets: the decision ladder

Climb only when the step below has stopped helping. "Stopped" means three runs within one net of each other.

| Step | Do | Evidence that it is the right step | Tool |
| --- | --- | --- | --- |
| P1 | Fix the fab and stackup from its published capability page | Rules cite a page, not memory | `fab_drc.py`, `safety_rules.yaml` |
| P2 | Add two signal layers | Escape or congestion is the blocker, not placement. DRC on the converted, not yet re-routed board matches the original | `convert_layers.py` |
| P3 | Allow filled via-in-pad on the fine-pitch ICs only | The fab offers it on this layer count at a price the owner accepts | `finish.via_in_pad`, `exit_plan.py`, `templates/via_in_pad.kicad_dru.txt` |
| P4 | Clear bottom-side parts out of the IC's pin band | Simulate first: delete the blockers in the geometry JSON and count blocked pins. Go on only if it frees at least half | `cap_replace.py`, `board_ops.py apply-moves` |
| P5 | Rip up and route everything again on the new conditions | More routed nets, no new violation | `stages.py route` |
| P6 | Route the rest with the plan key `"partial": true` | A net with one unreachable pin still gets its other pins | `pathfinder_gpu_fast.py` |
| P7 | Drop stranded power and ground copper into its plane | "Unconnected" items on plane nets | `stages.py finish ... stitch` |
| P8 | Close short gaps | Both ends are copper and less than 4 mm apart | `stages.py finish ... gaps` |
| P9 | Hand over what is left | Swap a pin to a free one that faces the far end, route by hand, or accept a costlier process | `board_ops.py pin-swap`, the owner |

Expect these steps to close most of the open connections, and a pin swap or hand routing to close the rest. Repeated router runs on unchanged conditions do not help.

Rules for this stage:
- **Copper that stays must be an obstacle.** List nets that are only added to in the plan's `keep_copper`. Otherwise the exit planner puts new vias through them.
- **The exit planner gets signal nets only.** Give it a plane net and it spends exit sites on pins that need a plane via.
- **Drilled copper blocks every layer of the stackup.** After adding layers, check that pads and vias are stamped on all of them.
- **Pin swaps need three checks:** the new pin is not a strapping, crystal, USB or flash pin; its function can be remapped; and the change is written into the firmware pin map and the schematic in the same revision.

## 3. Cleaning up a routed board

Order matters: each pass makes the next one safer. Start and end with `route_audit.py`, so the result is a table and not an opinion.

1. **Remove** dangling ends in small batches (`board_ops.py dangling`), refill, run DRC, and put back any batch that opened a connection.
2. **Merge** near-coincident vias of one net (`merge-vias`, 0.15 mm). Report wider overlaps; do not move them.
3. **Move vias off pads** (`stages.py finish ... via-off-pad`). An open via in a solder pad drains the joint.
4. **Relax** zigzags (`stages.py polish`), which keeps every via and junction in place.
5. **Re-route whole nets** that are still ugly (`reroute_net.py`). A new route must win on length, bends and vias together.
6. **Set widths**: one width per signal net with a neck at small pads (`class-widths`), wide power where it fits (`widen`). Feed the UUIDs that raised an error back with `--keep`.
7. **Chamfer** corners under 90 degrees (`chamfer-acute`).
8. **Stitch** ground only where it does not choke other nets (`stages.py finish ... ground`). A starting point: at least 0.45 mm to foreign copper on all layers and 4 mm between stitching vias. Keep isolation barriers out with `finish.ground_stitch.avoid`.
9. **Look for buried stubs.** A track end that stops inside a pour of its own net does nothing, and DRC does not call it dangling. Look for them on the ground nets. Before removing one, check that it is not the only link between a pad and the pour.
10. **Place reference texts last** (`place-refs`), one size for all, close to the part. Cap the distance from the courtyard, or an automatic pass puts texts far from their parts. When there is no room, list the part; do not move its text away.

What fails, so do not do it:
- **Snapping offset junctions** onto each other opens many connections. Leave a joint that overlaps enough to conduct.
- **Removing by position alone** deletes copper of the wrong layer. Match net, layer and both ends, or the UUID.
- **Deduplicating by python object** counts one track several times. pcbnew hands out a new wrapper on each call; use the UUID.
- **Copying only the `.kicad_pcb`** gives a clean DRC against default rules.

Leave differential pairs, length-matched groups, mains and anything the owner routed by hand out of automatic passes (`finish.skip_regex`).

## 4. Rules that really run

- One unknown property or a typo switches the **whole** `.kicad_dru` off without an error.
- A rule that names a rule area checks nothing if the area is missing. Isolation rules can stay silent for that reason.
- So test every safety rule by **planting a fault**: put copper where the rule must object, run DRC, see the error, remove the copper. Keep the before and after reports. Do it again after every change to rules, areas or layers.
- Set zones to remove islands always (`--islands-always`), then check that nothing depended on an island.
- Put hole-clearance exceptions in the courtyard of the one part that needs them, never board-wide.

## 5. Taking a review back into the board

1. Turn the review into a table with one row per finding, and check each one on the board: `CONFIRMED`, `FALSE` or `NOT FIXED`, with the measurement. Some findings, from people and from models, are wrong.
2. Fix confirmed items one script per topic, so each can be reverted alone.
3. Read the fix from the source: a datasheet page for a pad or drill, the fab's page for a limit. Write the page number next to the number in the script.
4. Rename references with `tools/rename_refs.py`: it changes the schematic, board and rule file in one step from an old-to-new CSV, which stays with the release. Rename before the review documents are written, because they cite references. Then update the documents, fab files and firmware notes from the same CSV.
5. Get a review from someone who did not make the board, person or model. A fresh reader finds what self-reviews miss.
6. Run [`templates/review_checklist.md`](../templates/review_checklist.md) from the top. Do not only re-check what changed.

## 6. Release

A release is a new folder, never an update of an old one.

1. `python tools/fab_release.py export board.kicad_pcb fab_v<n> --rev v<n>`: Gerbers, drills, CPL and BOM. It stops when the BOM and CPL do not name the same parts, or when a reference range, a `?`, a duplicate or a missing part number is left.
2. `python tools/fab_release.py diff fab_v<n-1>/gerber fab_v<n>/gerber`: explain every changed layer. A small fix that changes many layers is not a small fix.
3. **No placeholder footprints.** A placeholder that reaches the order means holes that do not fit the part. The `footprints` gate blocks this only when it is run on the release board.
4. **Check hand-soldered parts on paper.** Print the board 1:1 and stand the real parts on it.
5. **Check part rotation in the fab's own viewer**, and write down the evidence for each part whose rotation you change.
6. Bare metal such as screws and shields needs clearance as a body, not only at its pads. Draw it as a rule area and test it with a planted fault.
7. Exposed drill sizes come from the largest lead plus a margin, not from the footprint library.
8. The owner compares the fab's production files with the release before approving them.
