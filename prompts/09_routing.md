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
   For the batch step run `router/stages.py route <board> <workdir> --engine both`: Freerouting first, then the playbook's rip-up router on the nets that stay open. First route pairs, tuned nets and mains by hand and add them to `nets.fixed_regex`. Use Freerouting only as the local program, never its public web API, on a board under NDA. Read `combine.json` and report which router joined what and which nets are open.
3. Where the router ignores custom rules, route that net group under a temporary netclass and restore it afterwards.
4. If unrouted connections stall in the same place twice, stop: that is a placement problem. Report the area; do not add layers or widen spacing.
5. When three router runs end within one net of each other, stop routing. Propose the next step of the ladder in `docs/EDIT_PROTOCOL.md` with its evidence (for example: blocked pins now, blocked pins with the bottom parts removed). The owner approves layers, via-in-pad and part moves.
6. Close and clean with `router/stages.py finish` and `polish`. Report `route_audit.py` totals before and after.
7. Every edit follows the edit loop: copy, export, plan as JSON, exact check, apply, DRC compared with the board before, keep or revert whole. Save every script you wrote in the project folder.
8. Plant one fault per safety rule and show that DRC reports it.

Gate: `pcbgate gates <dir> --pcb <board>` reports drc 0 and unrouted 0. The owner approves the start of routing.
