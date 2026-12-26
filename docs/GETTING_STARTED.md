# Getting Started

This guide walks you through installing dependencies, running the `pcbgate` verifier on the worked example, and starting a new board from `templates/`.

---

## 1. Prerequisites

| Requirement | Purpose | Notes |
| --- | --- | --- |
| **Python 3.10+** | Core gate runner (`pcbgate`) & test suite | Standard library + `PyYAML>=6.0` |
| **KiCad 10 (`kicad-cli`)** | ERC, DRC, pin/pad parity, and unrouted gates | Tested on 10.0.9; KiCad 8 and 9 are untested. Optional for `lint`, `table`, `measure`, `rules`; required on `PATH` for full `gates` |
| **Router Dependencies** *(optional)* | External GPU/CPU router (`router/`) | See [`router/requirements.txt`](../router/requirements.txt); CUDA 12 + `cupy` for GPU PathFinder |
| **Freerouting 2.5 + Java 25** *(optional)* | Second router for `stages.py route --engine both` | Download the jar from its [releases page](https://github.com/freerouting/freerouting/releases), set `FREEROUTING_JAR` (and `JAVA` if needed). Runs on your machine only |

Install the core dependency from the repository root:

```sh
pip install -r requirements.txt
```

Verify your environment by running the unit test suite:

```sh
pip install -r requirements-test.txt
python -m unittest discover -s tests -v
```

The run must end with `OK`. Tests that need KiCad's python, `numba` or `g++` are skipped when those are missing.

---

## 2. Walk-Through: `examples/small_board`

`examples/small_board/` is a 40 × 30 mm, 2-layer sensor node (USB-C power, 3.3 V LDO, QFN MCU + 16 MHz crystal, I2C temperature sensor, and 1 DNP resistor) with **two planted defects**.

Run `pcbgate` from the `tools/` directory:

```sh
cd tools

# 1. Validate data files (requirements, frame, nets, placement rules)
python -m pcbgate lint ../examples/small_board
# Expected: data OK

# 2. Generate placement_rules.csv from the netlist + overrides
python -m pcbgate table ../examples/small_board --pcb ../examples/small_board/board/sensor_node.kicad_pcb

# 3. Run all applicable gates and write reports/gates.md
python -m pcbgate gates ../examples/small_board --pcb ../examples/small_board/board/sensor_node.kicad_pcb
```

Inspect `examples/small_board/reports/gates.md` and `examples/small_board/reports/placement_check.csv`:
- **`placement` gate catches `C4`:** Located `4.9 mm` from MCU pin 11, exceeding the `2.0 mm` limit for `100 nF` decoupling (`PAST_LIMIT`).
- **`footprints` gate catches the sensor:** WSON footprint is still marked `VERIFY` and has `3` pads against a `6`-pin symbol.

*(Note: `sensor_node.kicad_pcb` is a minimal fixture, so `erc`, `pin_pad_sync`, `drc`, and `unrouted` report `SKIP` unless a full `.kicad_sch` and `kicad-cli` are provided.)*

---

## 3. Starting a New Board

1. **Copy `templates/` into a new project directory:**
   ```sh
   cp -r templates my_board
   ```
2. **Fill in the core contract files:**
   - `my_board/requirements.yaml` — envelope dimensions, layer count, mains/isolation flags.
   - `my_board/safety_rules.yaml` — set `SELV-EXT` clearance/creepage from your isolator rating (or remove mains domains for non-isolated boards).
   - `my_board/frame.yaml` — board outline, mounting holes, and contiguous domain bands.
   - `my_board/nets.csv` — net-to-domain and role mapping.
   - `my_board/footprints.csv` — verified footprint list, pad counts, and datasheet references.
3. **Run `lint` early and often:**
   ```sh
   cd tools
   python -m pcbgate lint ../my_board
   ```
   > **Note:** An unmodified `templates/` folder **fails `lint` intentionally** because `SELV-EXT` spacing in `safety_rules.yaml` is a placeholder `TODO` until you set it from your isolator's datasheet rating.

---

## 4. Using the Phase Prompts (`prompts/`)

Each phase in `PLAYBOOK.md` has a matching prompt contract in [`prompts/`](../prompts/README.md):

1. Paste the **Shared Rules** from `prompts/README.md` into your LLM's system/project instructions.
2. Fill in the `<...>` placeholders in the relevant phase prompt (e.g., `prompts/02b_bom_verification.md` or `prompts/08_placement.md`).
3. Let the LLM author the structured YAML/CSV/code files, then run `pcbgate` to verify before advancing.
