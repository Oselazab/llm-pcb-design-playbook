# `pcbgate` CLI & Gates Reference

`pcbgate` (`tools/pcbgate/`) is the deterministic gate runner for the playbook. It validates structured design data, generates placement and KiCad DRC rules, measures placement compliance, and aggregates KiCad CLI checks into `reports/gates.md` and `reports/gates.json`.

Run from `tools/` as `python -m pcbgate <command> ...` (or add `tools/` to `PYTHONPATH`).

---

## CLI Commands

| Command | Syntax | Description |
| --- | --- | --- |
| `lint` | `python -m pcbgate lint DATA_DIR` | Checks that all data files agree: required files, CSV headers, outline vs. envelope, layer count, contiguous domain bands, barrier band width ≥ creepage, mounting holes inside outline, and known net domains/rule kinds. |
| `table` | `python -m pcbgate table DATA_DIR --pcb B [-o CSV]` | Generates `placement_rules.csv` from the board's netlist. Assigns crystal load caps and ESD protection parts automatically; marks shared-rail parts with multiple candidate owners as `NEEDS_OVERRIDE` and applies `placement_overrides.csv`. |
| `measure` | `python -m pcbgate measure DATA_DIR --pcb B [-o CSV]` | Measures pad-centre distances on `B` against `placement_rules.csv` and writes `reports/placement_check.csv`. Exits non-zero if any row is `PAST_LIMIT` or `MISSING`. |
| `rules` | `python -m pcbgate rules DATA_DIR --pcb B [-o DRU]` | Generates `<board>.kicad_dru` from `safety_rules.yaml` (domain netclass clearance/creepage), `routing_order.yaml` (`extra_dru`), and fab DRC defaults (`templates/fab_drc_default.json` via `build_fab_dru()`). |
| `gates` | `python -m pcbgate gates DATA_DIR [--pcb B] [--sch S] [--kicad-cli PATH] [-o OUT_DIR] [--only GATES...]` | Runs all (or selected) gates and writes `reports/gates.md` and `reports/gates.json`. Returns exit code `0` **only** when every gate reports `PASS` (`SKIP` is not a pass). |

---

## The 9 Deterministic Gates

| # | Gate | Required Inputs | Pass Condition |
| --- | --- | --- | --- |
| 1 | `data` | `DATA_DIR` | `lint` finds 0 problems. If `data` fails, all downstream gates are skipped. |
| 2 | `erc` | `--sch`, `kicad-cli` | 0 ERC errors in schematic. |
| 3 | `pin_pad_sync` | `--pcb`, `kicad-cli` | 0 schematic-to-PCB differences of any severity: KiCad rates a missing part or a net conflict as a warning by default, and that still fails here. `SKIP` without a `.kicad_sch` next to the board. Fails if KiCad cannot read the schematic, if the project ignores these checks, or if `kicad-cli drc` errors. |
| 4 | `footprints` | `--pcb`, `footprints.csv` | Every fitted footprint is listed, marked `VERIFIED`, has `pad count == symbol pin count`, filled `source`/`body`/`height`, and no `VERIFY` property on the board. |
| 5 | `domains` | `--pcb`, `frame.yaml`, `nets.csv` | Every fitted part's pads sit inside its net domain's band; only `barrier_parts` span two domains; all part nets exist in `nets.csv`. |
| 6 | `placement` | `--pcb`, `placement_rules.csv` | No `PAST_LIMIT`, `MISSING`, or unresolved `NEEDS_OVERRIDE` rows; approved exceptions in `placement_accepted.csv` count as `ACCEPTED`. |
| 7 | `safety_rules` | `--pcb`, `safety_rules.yaml` | The `.kicad_dru` next to the board matches what `pcbgate rules` generates now (passes trivially when no mains/safety bands exist). |
| 8 | `drc` | `--pcb`, `kicad-cli` | 0 DRC errors other than `unrouted`. |
| 9 | `unrouted` | `--pcb`, `kicad-cli` | 0 unconnected items (fails if `kicad-cli drc` errors/throws). |

---

## Placement Rule Statuses

`pcbgate table` and `pcbgate measure` assign one of the following statuses to each row in `placement_rules.csv` / `reports/placement_check.csv`:

| Status | Meaning | Gate Impact |
| --- | --- | --- |
| `OK` | Measured pad-centre distance ≤ `max_mm` | Pass |
| `ACCEPTED` | Exceeds `max_mm`, but explicitly approved in `placement_accepted.csv` with reason & owner sign-off | Pass |
| `MANUAL` / `LOCKED` / `DNP` | Manually placed, locked, or Do-Not-Populate part | Pass |
| `NEEDS_OVERRIDE` | Multiple candidate owners on a shared rail (e.g., `+3V3`); requires entry in `placement_overrides.csv` | **Fail** |
| `PAST_LIMIT` | Measured distance exceeds `max_mm` and is not in `placement_accepted.csv` | **Fail** |
| `MISSING` | Part or target pin not found on the board | **Fail** |

---

## Known Limits

- `tools/pcbgate/board.py` parses `.kicad_pcb` s-expressions directly (footprints, pads, nets, and `Edge.Cuts` box); it does not evaluate copper zones or routed tracks.
- Distances are measured **pad centre to pad centre**.
- Physical creepage is checked by KiCad 9+'s `creepage` DRC constraint using the `.kicad_dru` file generated and verified by `pcbgate rules` and the `safety_rules` gate.
