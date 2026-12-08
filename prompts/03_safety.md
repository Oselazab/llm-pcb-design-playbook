# Prompt: phase 3, safety review (only when the board touches mains or another hazardous voltage)

Inputs: `requirements.yaml`, approved BOM, the standard's spacing tables (owner supplies the document or edition), isolator and power-module datasheets.
Outputs: `safety_rules.yaml` (from the template), `certification_list.csv`, `safety_review.md`.

Task:
1. Confirm with the owner the standard, overvoltage category, pollution degree, altitude and insulation type for each barrier. Do not pick them yourself.
2. For each pair of domains, look up creepage and clearance in the named table and write them in `spacing_mm` with the table number in a comment.
3. List every part that may straddle a barrier in `barrier_parts`, and check its own rated creepage covers the requirement. Where a package is shorter than required, specify a slot and its width.
4. Give every net a domain in `nets.csv`. Do not infer a domain from a net name.
5. `certification_list.csv`: one row per safety-relevant part (fuse, MOV, isolator, power module, Y-caps, terminals) with the listing file number and URL, or `NOT CERTIFIED`.
6. In `safety_review.md`, state plainly whether the scope is "designed with the standard's spacing" or "certified". They are not the same.

Check: `python -m pcbgate lint <data dir>` passes (barrier band widths match the spacing).
Gate: the owner chooses the standard and the category.
