# LLM PCB Design Playbook

A model-agnostic process for designing a printed circuit board with the help of an LLM, from the brief to fabrication files. It is distilled from a real, completed board of high complexity (mains-powered, 4 layers, about 500 parts, isolated domains, precision analog, a 50 MHz bus and a fine-pitch QFN MCU). All client, product and part details have been removed.

Status: process documentation and templates only. This is not yet a skill or plugin.

## Contents

| File | What it is |
| --- | --- |
| `PLAYBOOK.md` | The process, phase by phase: inputs, outputs, tools, checks, human gates, what is scripted and what needs judgment, lessons, and how to standardize it with open tools |
| `process_steps.csv` | Every step as one row: phase, inputs, outputs, tool, deterministic or judgment, human gate |
| `scripts_catalog.csv` | The script library the process needs, by function, with inputs, outputs and gate role |
| `templates/` | Starting files for a new board: requirements, safety rules, frame, placement rules, BOM verification prompt, decisions log, change and uncertainty notes |

## The one-line idea

**The LLM writes data (rules, decisions, part tables) and code. Scripts act on the board. Numbered checks decide whether the next step may start.** Wherever the model moved parts by reasoning about coordinates directly, it made logical mistakes that still passed DRC.

## Scope

Boards of the same or lower complexity than the source board: up to 4-6 layers, a few hundred parts, one MCU, mixed analog/digital, optionally a mains section with isolation barriers. Simpler boards skip the safety and domain steps.

## Notes

- `cad` in the CSVs is a command-line tool that reads, edits and checks KiCad boards with KiCad's own engine. Any equivalent works: `kicad-cli`, the KiCad IPC API through `kicad-python`, or your own scripts.
- The script names in `scripts_catalog.csv` describe the functions that the process needed. The original scripts held board-specific constants, so they are not included here. Rebuild them against the data files in `templates/`.
