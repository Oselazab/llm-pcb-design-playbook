# Changelog

## Unreleased

- Added `docs/routing_tools_review.md`: how the playbook compares with Freerouting, DeepPCB, Quilter, Flux, EasyEDA, KiCad 10, Altium, Cadence, Siemens and others, with recommendations. Linked from the README.

## v1.2.1 (2026-12-14)

- Added variable fab DRC profile support: bundled local fab DRC as `templates/fab_drc_default.json`, added `router/fab_drc.py` (supporting EasyEDA Pro DRC JSONs and flat overrides via `paths.fab_drc` / `ROUTER_FAB_DRC`), wired defaults into `router/rcfg.py` and `router/config.yaml`, and added `build_fab_dru()` in `tools/pcbgate/rules.py`.
- Upgraded `router/pathfinder_gpu_fast.py` for higher completion: added HV layer direction bias (`layer_dirs`, `wrong_way_pen`), progressive search-window expansion, transactional cluster rip-up legalization, and `_heatmap.json` congestion export.
- Added `router/nudge_parts.py` (heatmap-driven passive nudger obeying `placement_rules.csv` `max_mm`), `router/pin_swap.py` (pre-routing swappable GPIO/bus crossing optimizer), and `router/benchmark_boardrepo.py` (multi-board strip-and-reroute benchmark against `boardrepo.com` public KiCad repos).
- Fixed silent-pass bugs in `tools/pcbgate`:
  - `placement.py`: preserve unresolved `NEEDS_OVERRIDE` status in `measure()`, handle unitless Farads (`1F`) and malformed decimals (`4.7u5`) safely in `cap_farads()`, and avoid defaulting unknown cap values to `decoupling_hf`.
  - `gates.py`: fail `placement` on `NEEDS_OVERRIDE` rows; fail `pin_pad_sync` and `unrouted` (instead of reporting `PASS`) when `kicad-cli drc` raises an exception.
  - `domains.py`: align `board.outline` y-origin with `lint.py` (`y0 != 0`) and report parts whose nets are missing from `nets.csv`.
- Fixed `router/check_clearance.py` and `router/strip_plan.py`:
  - Replaced hardcoded `0.5 mm` STRtree query buffer with dynamic `max_clr`, enforced `pad_clr_overrides` and `fills`, and dropped exit stubs/vias of failed nets in `gated_out.json`.
  - Broadened `.kicad_dru` net extraction in `strip_plan.py` to match both `A.NetName` and `B.NetName`.
- Added `router/smooth_routes.py`: clearance-gated 2nd-pass trace smoother (`--mode auto|45|arc`) converting grid staircases into 45-degree octilinear bends or smooth curved fillets.
- Removed stale duplicate files (`templates/bom_verification_prompt.md`, `templates/placement_rules_schema.csv`, `router/README_router.md`), synced `PLAYBOOK.md` and `router/` docs, and added unit tests in `tests/test_pcbgate.py` and `tests/test_router.py`.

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
