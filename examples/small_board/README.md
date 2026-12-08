# Worked example: small sensor node

A fictional 40 x 30 mm, 2-layer board: USB-C power, a 3.3 V LDO, a QFN MCU with a 16 MHz crystal, an I2C temperature sensor, and one DNP resistor. It is small enough to read in full and it exercises the data, table, placement and footprint steps.

`board/sensor_node.kicad_pcb` is a minimal fixture written by `tests/make_fixtures.py`: footprints, pads, nets and an outline, enough for `pcbgate`. It is not a full KiCad project, so the ERC and DRC gates report SKIP here.

## Files

| File | Filled for this board |
| --- | --- |
| `requirements.yaml` | Scope, envelope 40 x 30 mm, 2 layers, no mains |
| `frame.yaml` | Outline, stackup, edges; no bands because there is one domain |
| `nets.csv` | Every net's domain and role |
| `placement_rule_kinds.csv` | Copied from `templates/` |
| `placement_overrides.csv` | Six rows: the caps and pull-up on shared rails that the netlist can't assign |
| `placement_rules.csv` | Written by `pcbgate table` |
| `footprints.csv` | One row per footprint |
| `reports/` | The gate report as committed |

## Walk-through

From `tools/`:

```sh
python -m pcbgate lint ../examples/small_board
# data OK

python -m pcbgate table ../examples/small_board --pcb ../examples/small_board/board/sensor_node.kicad_pcb
# wrote 10 rows; 0 need an override
```

Without `placement_overrides.csv`, seven rows come back `NEEDS_OVERRIDE`: `+3V3` reaches three ICs and `VBUS` reaches the connector and the LDO, so the netlist can't tell which pin each cap serves. That is the decision the playbook keeps out of the placer and gives to a person or the LLM, with a written reason. The crystal load caps and the ESD part are assigned without help.

```sh
python -m pcbgate gates ../examples/small_board --pcb ../examples/small_board/board/sensor_node.kicad_pcb
```

Two mistakes were planted, and the gates catch both:

| Gate | Finding | How to close it |
| --- | --- | --- |
| placement | `C4` is 4.9 mm from MCU pin 11; the limit for 100 nF decoupling is 2 mm | Move it to pin 11 and re-run, or, if it can't move, add it to `placement_accepted.csv` with the reason and the owner's approval |
| footprints | The sensor's WSON footprint is still `VERIFY`, and has 3 pads against a 6-pin symbol | Draw the land pattern from the datasheet page, fix the pad count, set `VERIFIED` |

Everything else reads OK in `reports/placement_check.csv`, and `R2` is DNP.
