# Gate report

| Gate | Pass condition | Status | Value |
| --- | --- | --- | --- |
| data | data files consistent: 0 problems | PASS | 0 |
| erc | ERC errors = 0 | SKIP |  |
| pin_pad_sync | schematic/board mismatches = 0 | SKIP |  |
| drc | DRC errors (excluding unrouted) = 0 | SKIP |  |
| unrouted | unrouted connections = 0 | SKIP |  |
| footprints | footprints not VERIFIED = 0 (blocks fab export) | FAIL | 2 |
| domains | parts outside their domain band = 0 | PASS |  |
| placement | fitted parts past their limit, not on the accepted list = 0 | FAIL | 1 |
| safety_rules | board's .kicad_dru matches safety_rules.yaml | PASS |  |

## erc

- needs --sch and kicad-cli

## pin_pad_sync

- needs --pcb and kicad-cli

## drc

- needs --pcb and kicad-cli

## unrouted

- needs --pcb and kicad-cli

## footprints

- Package_SON:WSON-6_1.5x1.5mm_P0.5mm: status VERIFY, not VERIFIED
- Package_SON:WSON-6_1.5x1.5mm_P0.5mm: 3 pads but the symbol has 6 pins

## domains

- no domain bands on this board

## placement

- C4: PAST_LIMIT 4.92 mm > 2 mm to U2 pin 11

## safety_rules

- no mains section
