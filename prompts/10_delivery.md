# Prompt: phase 10, delivery

Inputs: the released board and schematic, `requirements.yaml` (deliver_format, deliverables), `VERSIONS.md`.
Outputs: `<board>_v<n>/` with the project in the client's KiCad version, fab files, `CHANGES_v<n>.md`, fitted-BOM CSV, an updated `VERSIONS.md`.

Task:
1. Run the full gate set. Do not deliver with any FAIL or SKIP unless the owner accepts it in writing in `decisions_log.md`.
2. Copy the project into `<board>_v<n>/`. If you work in a newer KiCad than the client, run `kicad-cli` downgrade to `deliver_format` and check the file header version.
3. Run `python tools/fab_release.py export <board> <new folder> --rev v<n>` for Gerbers, drill, pick-and-place and BOM, then `diff` against the last release and explain every changed layer. Add STEP and the schematic PDF with `kicad-cli`.
4. Write `CHANGES_v<n>.md` from the template, with the gate results table filled from `reports/gates.md`.
5. Fill in `review_checklist.md` from the top, with an evidence file per line. List what only a person can check: 1:1 paper fit, rotations in the fab's viewer, the fab's production files.
6. Add the version row to `VERSIONS.md`.
7. Tell the owner to update the PCB from the schematic (F8) if refs or nets changed, and to run DRC once on their machine with the full libraries.
