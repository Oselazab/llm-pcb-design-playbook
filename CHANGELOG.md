# Changelog

## v1.2 (2026-12-09)

- Added `router/`, an external grid router for KiCad boards with all board constants in `config.yaml`: geometry export, strip plan, pin-exit planner, PathFinder negotiated congestion on the GPU, sequential maze routers, exact clearance gate, pcbnew/IPC write-back, and `PROTOCOL.md` (the routing steps and their gates) and `RESULTS.md` (measured speed and completion).
- Added the CC BY-NC-SA 4.0 `LICENSE`.

## v1.1 (2026-12-08)

Review fixes and the first tooling.

- Added `tools/pcbgate`, the gate runner: data lint, placement rules table from the netlist, placement measurement, footprint, domain and safety-rule gates, and ERC, DRC, pin/pad sync and unrouted through `kicad-cli`. 15 tests in `tests/`.
- Added `prompts/`, one prompt per phase. The BOM verification prompt moved there from `templates/`.
- Added the missing templates: `nets.csv`, `footprints.csv`, `pinmap_verified.csv`, `bom.csv`, `certification_list.csv`, `routing_order.yaml`, `placement_overrides.csv`, `placement_accepted.csv`, `plan.md`, `options_sheet.md`, `DESIGN_NOTES_template.md`, `VERSIONS.md`, `REVISION_LOG.md`, `review_report_template.md`, `client_message_template.md`.
- Added `examples/small_board`, a worked example with two planted mistakes.
- Fixed name drift: `placement_rules_schema.csv` is now `placement_rules.csv`; section 6.2 now lists every data file under its template name.
- `frame.yaml`: marked as example values, MH1 moved inside the outline, barrier band widths tied to `safety_rules.yaml` and checked by `lint`.
- `safety_rules.yaml`: the SELV-EXT spacing is now a marked TODO that `lint` refuses until it is set. Net domains moved to `nets.csv`.
- `scripts_catalog.csv`: merged duplicate rows (`sexp.py`/`sx.py`, `silk.py`/`silk_upright.py`), renamed the old second `apply.py` to `apply_frame.py`, noted overlapping dump scripts, made `deliver.sh` paths and version arguments, and added a `status` column.
- `process_steps.csv`: added the net-domain, data-lint, footprint-gate, override, cap-rename, DRC-rules and silkscreen steps; pointed gates at `pcbgate`.
- `PLAYBOOK.md`: defined the owner and client roles, linked `board_wide_rules.md`, added silkscreen to delivery, rewrote 6.2 (data files and gates) and 6.4 (state of each item).

## v1 (2026-12)

First version: playbook, step and script tables, templates.
