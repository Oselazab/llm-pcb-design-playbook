# LLM PCB Design Playbook

A model-agnostic process for designing a printed circuit board with the help of an LLM, from the brief to fabrication files. It is distilled from a real, completed board of high complexity (mains-powered, 4 layers, about 500 parts, isolated domains, precision analog, a 50 MHz bus and a fine-pitch QFN MCU). All client, product and part details have been removed.

Status: v1.2. Process documentation, templates, one prompt per phase, a gate runner (`tools/pcbgate`) with tests, and an external GPU router for KiCad boards (`router/`). The placement scripts are described in `scripts_catalog.csv` but not yet rebuilt. This is not yet a skill or plugin.

## The one-line idea

**The LLM writes data (rules, decisions, part tables) and code. Scripts act on the board. Numbered checks decide whether the next step may start.** Wherever the model moved parts by reasoning about coordinates directly, it made logical mistakes that still passed DRC.

## Contents

| Path | What it is |
| --- | --- |
| `PLAYBOOK.md` | The process, phase by phase: inputs, outputs, tools, checks, human gates, what is scripted and what needs judgment, lessons, and how to standardize it with open tools |
| `process_steps.csv` | Every step as one row: phase, inputs, outputs, tool, deterministic or judgment, human gate |
| `scripts_catalog.csv` | The script library the process needs, by function, with inputs, outputs, gate role and whether it exists yet |
| `templates/` | Starting data files for a new board (list in `PLAYBOOK.md` section 6.2) |
| `prompts/` | One prompt per phase, written as a contract on its output |
| `tools/pcbgate/` | The gate runner: data lint, placement rules table, placement, footprint, domain and safety-rule gates, ERC and DRC through `kicad-cli` |
| `router/` | External grid router for KiCad boards: geometry export, strip plan, pin-exit planner, PathFinder negotiated-congestion routing on the GPU (cupy) or sequential maze routing on the CPU, exact clearance gate, write-back and DRC. See `router/README.md` and `router/PROTOCOL.md` |
| `docs/routing_tools_review.md` | How the playbook compares with Freerouting, DeepPCB, Quilter, Flux, EasyEDA, KiCad, Altium, Cadence and Siemens, and what to integrate next |
| `examples/small_board/` | A worked example on a small 2-layer board, with two planted mistakes the gates catch |
| `tests/` | Tests for `pcbgate` and the fixture boards |

## Quick start

```sh
pip install -r requirements.txt
cp -r templates my_board            # then fill in requirements.yaml, frame.yaml, nets.csv ...
cd tools
python -m pcbgate lint ../my_board
python -m pcbgate table ../my_board --pcb ../my_board/board.kicad_pcb
python -m pcbgate gates ../my_board --pcb ../my_board/board.kicad_pcb --sch ../my_board/board.kicad_sch
```

The report lands in `my_board/reports/gates.md`. See `tools/README.md` for each command and `examples/small_board/README.md` for a full walk-through. Run the tests with `python -m unittest discover -s tests` from the repository root.

Note: the unmodified `templates/` folder fails `lint` on purpose, because the SELV-EXT spacing in `safety_rules.yaml` is a placeholder until you set it from your isolator's rating.

## Scope

Boards of the same or lower complexity than the source board: up to 4-6 layers, a few hundred parts, one MCU, mixed analog/digital, optionally a mains section with isolation barriers. Simpler boards skip the safety and domain steps.

## Notes

- `cad` in the CSVs is a command-line tool that reads, edits and checks KiCad boards with KiCad's own engine. Any equivalent works: `kicad-cli`, the KiCad IPC API through `kicad-python`, or your own scripts.
- The original scripts held board-specific constants, so they are not included. Rebuild them against the data files in `templates/`; `scripts_catalog.csv` marks which ones `pcbgate` already covers.
- This is process guidance, not a safety certification. Designing to a standard's spacing is not the same as being certified to it.
