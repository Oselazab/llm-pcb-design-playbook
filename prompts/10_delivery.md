# Prompt: phase 10, delivery

Inputs: the released board and schematic, `requirements.yaml` (deliver_format, deliverables), `VERSIONS.md`.
Outputs: `<board>_v<n>/` with the project in the client's KiCad version, fab files, `CHANGES_v<n>.md`, fitted-BOM CSV, an updated `VERSIONS.md`.

Task:
1. Run the full gate set. Do not deliver with any FAIL or SKIP unless the owner accepts it in writing in `decisions_log.md`.
2. Copy the project into `<board>_v<n>/`. If you work in a newer KiCad than the client, run `kicad-cli` downgrade to `deliver_format` and check the file header version.
3. Generate Gerbers, drill, pick-and-place, BOM, STEP and the schematic PDF with `kicad-cli`, paths as arguments.
4. Write `CHANGES_v<n>.md` from the template, with the gate results table filled from `reports/gates.md`.
5. Add the version row to `VERSIONS.md`.
6. Tell the owner to update the PCB from the schematic (F8) if refs or nets changed, and to run DRC once on their machine with the full libraries.
