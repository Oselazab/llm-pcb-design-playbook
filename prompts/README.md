# Phase prompts

One prompt per phase, written as a contract on the output: the input files are named, the output file and its columns are fixed, the status words are fixed, and anything not confirmed is written `UNVERIFIED` or `OPEN` instead of guessed. Fill the `<...>` fields and paste the prompt into any capable model with file and web access.

Shared rules for every prompt (paste them above the phase prompt, or keep them in the model's project instructions):

1. Decisions live in files. Read the named input files; write only the named output files. Do not rely on chat history.
2. Never place or route parts by reasoning about coordinates. Write rules, data or code; scripts act on the board; `pcbgate` judges the result.
3. Every value taken from a datasheet or a web page carries its source (URL or file and page). No source: write `UNVERIFIED`.
4. Never put client, product or project details into a web search.
5. Write a `CHANGES` note and an `UNCERTAIN` list for every step that changes the board (templates in `templates/`).
6. Stop and ask the owner before anything that changes the goal or can't be undone (the human gates in `PLAYBOOK.md` section 3).
7. Send nothing to a client and nothing to an outside service. Draft to a file; the owner sends.

| Phase | Prompt |
| --- | --- |
| 0 Intake | `00_intake.md` |
| 1 Architecture | `01_architecture.md` |
| 2 BOM | `02_bom.md`, then `02b_bom_verification.md` per batch of lines |
| 3 Safety | `03_safety.md` |
| 4 Schematic | `04_schematic.md` |
| 5 Review | `05_review.md` |
| 6 Footprints | `06_footprints.md` |
| 7 Frame | `07_frame.md` |
| 8 Placement | `08_placement.md` |
| 9 Routing | `09_routing.md` |
| 10 Delivery | `10_delivery.md` |
| 11 Client | `11_client_message.md` |
