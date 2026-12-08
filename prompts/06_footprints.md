# Prompt: phase 6, footprints

Inputs: the schematic, the board, `footprints.csv`, datasheets.
Outputs: footprints in the project library, updated `footprints.csv`.

Task:
1. List every footprint the board uses in `footprints.csv`.
2. Stock-library footprints: confirm the package name matches the datasheet's package drawing; source_doc = `KiCad stock library`.
3. Custom footprints: draw from the datasheet land pattern (not the package outline). Record source_doc and page. Pad count must equal the symbol's pin count, counting exposed pads and mounting tabs.
4. Draw the full body outline on F.Fab including overhangs (a module's whole body, not just its header), and record the height in mm.
5. A footprint you could not verify (datasheet blocked, part not chosen) is a placeholder with status `VERIFY`.

Gate: `pcbgate gates <dir> --pcb <board> --only footprints` passes. VERIFY blocks fab export.
