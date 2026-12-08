# Prompt: phase 4, schematic as code

Inputs: approved BOM, `nets.csv`, datasheets, the symbol libraries.
Outputs: `design.py` (every sheet, part, value, pin-to-net map, footprint, MPN), the generated `.kicad_sch`, `DESIGN_NOTES.md` (from the template).

Task:
1. Write the circuit as data in `design.py`: one entry per part, with every pin mapped to a net by pin number. Use the pin numbers of the exact package in the BOM, taken from the datasheet pin table; cite the page in a comment.
2. Generate the schematic with the writer. Do not edit generated files by hand while the generator is still the source.
3. Run ERC and the pin read-back: for every pin, the net in the KiCad file equals the net in `design.py`.
4. Export a BOM from the symbol fields and diff it against the approved BOM. Every difference goes in `DESIGN_NOTES.md` with a reason, or gets fixed.
5. Fill `pinmap_verified.csv`: one row per IC, status `CHECKED` only when you compared every pin with the datasheet table this session.

Gate: `pcbgate gates <dir> --sch <file> --only erc` passes and the read-back reports 0 mismatches. From here on the KiCad files are the source; the generator is not re-run.
