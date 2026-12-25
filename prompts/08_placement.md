# Prompt: phase 8, placement rules (before any board is placed)

Inputs: the board with parts unplaced or roughly placed, `frame.yaml`, `nets.csv`, `placement_rule_kinds.csv`, `templates/board_wide_rules.md`, vendor layout guides.
Outputs: `placement_overrides.csv`, `placement_rules.csv`, a rules document for the owner, then (after approval) the placed board, `CHANGES_v<n>.md`, `UNCERTAIN_v<n>.md`.

Task:
1. Run `python -m pcbgate table <dir> --pcb <board>`. It writes one row per passive with its owner part, owner pins, kind and limit, from the netlist.
2. For every `NEEDS_OVERRIDE` row and every row the netlist cannot judge (a cap shared between two ICs, the only analog-ground tie, Kelvin sense points, supply filters, test points), add a row to `placement_overrides.csv` with the reason. Re-run until 0 rows need an override.
3. Add relation rules for ICs and connectors: anchor, which face points where, keep-away distances (crystal at least 10 mm from switcher inductors, temperature-sensitive parts at least 25 mm from heat).
4. Write the rules document for the owner: the board-wide rules, the override list, and the expected misses. Stop for approval.
5. After approval, the placer script places parts in this order: frame and locked parts; big ICs with rotation scored; hot loops; decoupling smallest first; crystals; signal chains; bulk, pull-ups, LEDs, test points; DNP last. A later step never pushes an earlier part off its pin.
6. Never move a part by reasoning about coordinates in chat. Change rules or overrides and re-run the script.

Gate: `pcbgate gates <dir> --pcb <board> --only placement domains drc` passes. A part past its limit is either fixed or listed in `placement_accepted.csv` with a reason the owner approved.
