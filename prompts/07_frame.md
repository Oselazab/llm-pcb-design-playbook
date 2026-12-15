# Prompt: phase 7, board frame and floorplan

Inputs: `requirements.yaml`, `safety_rules.yaml`, enclosure drawing or notes.
Outputs: `frame.yaml` (from the template), a floorplan note in `decisions_log.md`.

Task:
1. Propose outline, layer count and assembly sides with the reason for each. These are owner decisions: write them as options, not as facts.
2. Assign each external interface to an edge, as the enclosure needs it. Optical windows and LEDs seen through the lid go under `lid`.
3. Domain bands: contiguous, covering the outline, each barrier band at least the creepage for its two neighbours.
4. Inside each band, order blocks by signal flow; heat on `heat_side`, air and temperature sensing on `sensing_side`.
5. Holes, slots and keepouts as data. Safety-critical and mechanical parts go in a locked group.

Check: `pcbgate lint` passes.
Gate: the owner decides size, layers, sides and enclosure-driven placement.
