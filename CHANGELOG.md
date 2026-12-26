# Changelog

## v1.4 (2026-12-26)

Freerouting and the playbook router work as one routing step.

**Added**
- `stages.py route --engine both|freerouting|playbook|auto`. With `both`, Freerouting routes the planned nets and the playbook's rip-up router takes the nets that stay open. The exact clearance gate runs after each turn, and only progress is kept. If nets are still open after DRC, a second attempt starts with the rip-up router, and the attempt with fewer DRC errors counts. `auto`, the default, is `both` when `FREEROUTING_JAR` is set and `playbook` when it is not.
- `router/freeroute.py`, `specctra.py` and `export_dsn.py` run Freerouting 2.5 as a local program, with its usage statistics off. `router/combine.py` decides what is kept.
- When DRC refuses a new track or via, only that piece is taken out, and the rip-up router looks for another way.
- Ground pours that the new tracks cut apart are joined again (plan key `pours` of `fastroute3L.py`).
- `--engine playbook` no longer needs a GPU: without `cupy` it uses the rip-up router.
- `benchmark_boardrepo.py --engine` compares the engines on finished boards.
- `fastroute3L.py`: plan key `partial` keeps the joins already made when a net cannot be finished.

**Fixed**
- The export knew the board edge only as a rectangle, so tracks could pass every check and then fail DRC on edge clearance. The real outline, slots and cut-outs are now keepouts for every router.
- Rule areas that allow tracks (pour or part keepouts, rooms of a multichannel layout) blocked every router. They are no longer exported as keepouts, and an area that only forbids vias stops vias only (`check_clearance.py`, `fastroute3L.py`; the other routers still keep tracks out of it).
- `strip_plan.py` ignored the board's own minimum clearance when a net class asks for less, so DRC refused the result.
- Teardrops of stripped nets stayed on the board and were read as pours.
- `benchmark_boardrepo.py` missed copper layers of type power, mixed or jumper. It also used the vias of the default fab profile and routed the Default class only. It now follows the board's own project unless `--fab-drc` is given.
- `docs/routing_tools_review.md` recommended `-drc` when routing with Freerouting. In version 2.5 that option checks the board and does not route it.

**Tests**
- 88 tests (13 new), all run with KiCad 10.0.9 and Freerouting 2.5.0. One test routes a small board with both programs.
- Not run: KiCad 8 and 9, Windows, EasyEDA boards, and the GPU routers on a real GPU.

## v1.3.1 (2026-12-25)

Fixes found by running v1.3 on real boards with KiCad 10.0.9.

**Gates**
- `pin_pad_sync` could not fail at KiCad's default settings: KiCad rates missing parts and net conflicts as warnings, and the gate read errors only. Parity items now count at any severity. The gate no longer passes when KiCad could not read the schematic or the project ignores the checks.

**Router**
- Tracks stopped short of their pads when the net class clearance was above `base_clr`. All six routers now start and end on real copper (`router/raster.py`), and the raster base follows the lowest class clearance on the board.
- On boards with renamed copper layers, existing tracks were invisible to the routers and the clearance gate. The export, `board_ops.py`, `gap_close.py` and `stitch_planes.py` now use the standard layer names.
- `check_clearance.py` no longer treats zone fills as obstacles, which it did since v1.2.1. Zones are refilled at write-back, so this dropped every net that crossed a pour. `plane_gate.py` and DRC still judge the planes.
- `check_clearance.py` now checks that the pads of every planned net are joined, and lists the others in `failed` as open. The benchmark counted such nets as routed.
- `strip_plan.py` routes Default-class nets at the width of the class instead of a fixed 0.1 mm, and never below the board's minimum. Set `classes.default_width_mm` in `config.yaml` to get a narrower width back.
- Copper texts and graphics without a net are exported as keepouts.
- `smooth_routes.py` keeps the points where a branch or via joins a track; it could cut the branch off.
- The exact checks use KiCad's own tolerance (0.0005 mm, was 0.002), and round pads are exported at full size.
- `connect_check.py` read zone fills wrongly and reported poured nets as open.

**Docs and templates**
- Descriptions, example values and example names are now generic throughout.
- KiCad 10 is now the stated main version. KiCad 8 and 9 are listed as untested.

**Tests**
- 75 tests (10 new). The GPU routers now run in the tests without a GPU: `tests/cupy_cpu.py` compiles their kernels for the CPU. Added `requirements-test.txt`.
- Result on a KiCad demo board (2 layers, ground pour, renamed layers, CPU router): 32 of 32 nets connected with 0 DRC errors. v1.3 connected none of them.
- Not run: the GPU routers on a real GPU, and KiCad 8 and 9.

## v1.3 (2026-12-25)

What happens after the router stops.

- Added `docs/EDIT_PROTOCOL.md`: the edit loop, the decision ladder for the last open nets, the clean-up order, how to prove that DRC rules run, how to take a review back into the board, and the release steps.
- Added finishing passes to `router/`: `stitch_planes.py`, `gap_close.py`, `via_off_pad.py`, `relax_routes.py`, `reroute_net.py`, on a shared exact geometry model (`geomlib.py`) and an octilinear A* (`grid_astar.py`).
- Added `router/board_ops.py` (checked `pcbnew` edits, including applying `cap_replace.py` moves, which had no script before), `router/convert_layers.py` (layer-stack conversion from a spec file) and `router/stages.py` (runs whole stages, stops at the first failing gate).
- Added gates and counts: `router/drc_gate.py`, `router/plane_gate.py`, `router/route_audit.py`, `tools/fab_release.py`.
- Added `templates/review_checklist.md`, `via_in_pad_presets.json`, `via_in_pad.kicad_dru.txt`, `convert_4_to_6.json`, and a `finish` section in `router/config.yaml`.
- `exit_plan.py`: optional via-in-pad (`fallback` or `all`); exit vias are now checked on every copper layer, not only the routing layers.
- `pathfinder_gpu_fast.py`: pads and vias block every layer of the stackup (inner layers past In2 were missed on 6-layer boards); new plan keys `plane_only_layers` and `partial`. These GPU changes compile but have not been run on a GPU in this form.
- `apply_pcbnew.py`: with `--whole-nets`, only the plan's nets are stripped whole. Items in the removal list are removed one by one, and `keep_copper` nets keep their copper.
- Added `router/stitch_ground.py` (ground stitching without closing routing channels, `stages.py finish ... ground`) and `tools/rename_refs.py` (rename references in schematic, board and rules together).
- Added a `VERSION` file and a version line at the top of the README; a test keeps them, the playbook and this file in agreement.
- Tests: 65 (39 new). The six board-edit tests need KiCad's python and are skipped without it.
- Not yet run in this form: `stages.py` against a real `kicad-cli` DRC (it was dry-run with stand-ins for DRC and the GPU router), and `board_ops.py` on KiCad 9 or later (it was tested on KiCad 7). `stitch_ground.py` has run on small test boards only. `rename_refs.py` was run on copies of a private KiCad 10 board; ERC and DRC were not run on the result.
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

- Added `router/`, an external grid router for KiCad boards with all board constants in `config.yaml`: geometry export, strip plan, pin-exit planner, PathFinder negotiated congestion on the GPU, sequential maze routers, exact clearance gate, pcbnew/IPC write-back, and `PROTOCOL.md` (the routing steps and their gates) and `NOTES.md` (router behaviour).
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
