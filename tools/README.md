# pcbgate

The gate runner for the playbook. Python 3.10+ and PyYAML; `kicad-cli` (KiCad 8 or newer) on `PATH` for the ERC, DRC, pin/pad and unrouted gates. Run from this folder as `python -m pcbgate ...`, or put `tools/` on `PYTHONPATH`.

| Command | What it does |
| --- | --- |
| `lint DATA` | Checks the data files agree: required files, CSV headers, outline against the envelope, layer count, bands contiguous and covering the outline, each barrier band at least the creepage for its neighbours, holes inside the outline, net domains and rule kinds known |
| `table DATA --pcb B` | Writes `placement_rules.csv`: one row per non-owner part with its owner part and pins, rule kind and limit, from the board's nets. Load caps go to the crystal and protection parts to the connector; anything else with more than one candidate owner is marked `NEEDS_OVERRIDE`. Applies `placement_overrides.csv` |
| `measure DATA --pcb B` | Measures `placement_rules.csv` on the placed board (pad-centre distance from the part's pad on the owner's net to the owner pins) and writes `reports/placement_check.csv` with OK, PAST_LIMIT, ACCEPTED, MANUAL, LOCKED, DNP or MISSING |
| `rules DATA --pcb B` | Writes the board's `.kicad_dru` from `safety_rules.yaml` (clearance and creepage per pair of domain netclasses) plus `extra_dru` from `routing_order.yaml` |
| `gates DATA [--pcb B] [--sch S] [--only ...]` | Runs every gate and writes `reports/gates.md` and `gates.json`. Exit code 0 only when every gate passes; SKIP is not a pass |

## Gates

| Gate | Needs | Pass condition |
| --- | --- | --- |
| data | data dir | `lint` finds 0 problems. If it fails, the other gates are skipped |
| erc | `--sch`, kicad-cli | 0 ERC errors |
| pin_pad_sync | `--pcb`, kicad-cli | 0 schematic parity errors |
| drc | `--pcb`, kicad-cli | 0 DRC errors other than unrouted |
| unrouted | `--pcb`, kicad-cli | 0 unconnected items |
| footprints | `--pcb`, `footprints.csv` | Every fitted footprint listed, VERIFIED, pad count = symbol pin count, source, body and height filled, no VERIFY property on the board |
| domains | `--pcb` | Every fitted part's pads sit in the band of its domain; only `barrier_parts` span two domains. Passes trivially with no bands |
| placement | `--pcb`, `placement_rules.csv` | No PAST_LIMIT or MISSING rows; misses listed in `placement_accepted.csv` count as ACCEPTED |
| safety_rules | `--pcb` (mains boards) | The `.kicad_dru` beside the board matches what `rules` would write now |

## Limits

- The board reader parses the `.kicad_pcb` text. It reads footprints, pads, nets and the Edge.Cuts box; it does not evaluate zones or tracks. Distances are pad centre to pad centre.
- Creepage itself is measured by KiCad's DRC (the `creepage` constraint, KiCad 9 and newer) through the generated rules; `pcbgate` checks that those rules are present and current.
- The `kicad-cli` gates have not yet been run against a real project in this repository's tests; they are covered only up to the SKIP path. Try them on your own project and report what breaks.
