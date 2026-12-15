# Prompt: phase 9, routing

Inputs: the placed board (placement gate passed), `routing_order.yaml`, `safety_rules.yaml`.
Outputs: the routed board, DRC report after each step, `CHANGES_v<n>.md`, `UNCERTAIN_v<n>.md`.

Pre-routing review (write findings, fix nothing yet):
- coupling and differential caps placed as mirrored pairs;
- analog ground island shaped to the analog parts only, one tie;
- switchers away from crystals; ESD parts at their connectors;
- stackup agreed with the fab; impedance classes set; safety DRC rules present.

Task:
1. Run `python -m pcbgate rules <dir> --pcb <board>` to (re)write the `.kicad_dru`. Re-run it after anyone saves Board Setup.
2. Route in the order of `routing_order.yaml`. Run DRC after each step; stop a step when DRC errors rise or its time box runs out, and report the best result so far.
3. Where the router ignores custom rules, route that net group under a temporary netclass and restore it afterwards.
4. If unrouted connections stall in the same place twice, stop: that is a placement problem. Report the area; do not add layers or widen spacing.

Gate: `pcbgate gates <dir> --pcb <board>` reports drc 0 and unrouted 0. The owner approves the start of routing.
