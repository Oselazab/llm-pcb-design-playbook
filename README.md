<div align="center">

<img src="docs/images/hero-banner.png" alt="LLM PCB Design Playbook Hero Banner" width="100%" />

# LLM PCB Design Playbook

### Current version: v1.4

Released 2026-12-26 · [What changed](CHANGELOG.md)

**A model-agnostic, gate-driven process for designing printed circuit boards with an LLM—from brief to fabrication files.**

[![Version](https://img.shields.io/badge/version-v1.4-blue.svg)](CHANGELOG.md)
[![License: CC BY-NC-SA 4.0](https://img.shields.io/badge/License-CC%20BY--NC--SA%204.0-lightgrey.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](requirements.txt)
[![KiCad](https://img.shields.io/badge/KiCad-10%20(8%20and%209%20untested)-314CB0.svg)](https://www.kicad.org/)
[![Tests](https://img.shields.io/badge/tests-75%20passing-brightgreen.svg)](tests/)
[![GPU Router](https://img.shields.io/badge/GPU%20Router-CUDA%20%2F%20CuPy%20Optional-76B900.svg)](router/README.md)

[Architecture](docs/ARCHITECTURE.md) · [Getting Started](docs/GETTING_STARTED.md) · [Gates Reference](docs/GATES_REFERENCE.md) · [GPU Router Guide](docs/ROUTER_GUIDE.md) · [Edit Protocol](docs/EDIT_PROTOCOL.md) · [Routing Tools Review](docs/routing_tools_review.md) · [Full Playbook](PLAYBOOK.md) · [Worked Example](examples/small_board/README.md)

</div>

---

## The One-Line Idea

> **The LLM writes data (rules, decisions, part tables) and code. Deterministic scripts act on the board. Numbered checks decide whether the next step may start.**

This playbook targets the core failure mode of LLM-assisted PCB design: **when a model moves parts or routes traces by reasoning about coordinates directly, it makes logical mistakes that still pass KiCad DRC.**

It describes a method, not a product. All examples are generic or fictional.

---

## System Architecture

![System Architecture](docs/images/architecture-paradigm.png)

| Aspect | Ad-Hoc LLM PCB Editing | LLM PCB Design Playbook |
| --- | --- | --- |
| **State & Memory** | Decisions buried in chat history | Structured YAML, CSV, and Markdown files (`templates/`) |
| **Placement & Routing** | LLM guesses `(x, y)` coordinates | LLM writes rules & generator code; scripts act on the board |
| **Verification** | Relies only on KiCad DRC | **9 `pcbgate` numeric gates** + exact Shapely clearance gate + DRC |
| **Isolation & Safety** | Manual visual inspection | Contiguous domain bands in `frame.yaml` + auto-generated `.kicad_dru` |
| **BOM & Pinouts** | Unchecked datasheet assumptions | Mandatory source URLs/pages; `UNVERIFIED` / `OPEN` until proven |

Deep dive: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)

---

## The 12-Phase Process

Every phase has a fixed prompt contract in [`prompts/`](prompts/README.md), deterministic inputs/outputs in [`process_steps.csv`](process_steps.csv), and explicit human approval gates before irreversible steps.

```mermaid
flowchart LR
    P0["0. Intake<br/>requirements.yaml"] --> P1["1. Architecture<br/>options_sheet.md"]
    P1 --> P2["2. BOM Verify<br/>bom.csv"]
    P2 --> P3["3. Safety<br/>safety_rules.yaml"]
    P3 --> P4["4. Schematic<br/>Generator + ERC"]
    P4 --> P5["5. Review<br/>Pin/Domain Audit"]
    P5 --> P6["6. Footprints<br/>footprints.csv"]
    P6 --> P7["7. Frame<br/>frame.yaml"]
    P7 --> P8["8. Placement<br/>pcbgate table/measure"]
    P8 --> P9["9. Routing & DRC<br/>GPU PathFinder + DRC"]
    P9 --> P10["10. Delivery<br/>Gerbers & Silkscreen"]
    P10 --> P11["11. Client Msg<br/>client_message.md"]
```

<details>
<summary><strong>Phase Index & Prompt Contracts (Phases 0–11)</strong></summary>

| Phase | Prompt | Primary Outputs | Gate |
| --- | --- | --- | --- |
| **0. Intake** | [`prompts/00_intake.md`](prompts/00_intake.md) | `requirements.yaml`, `plan.md` | Human confirms scope, hard rules & price |
| **1. Architecture** | [`prompts/01_architecture.md`](prompts/01_architecture.md) | Block diagram, `options_sheet.md` | Human signs off architecture options |
| **2. BOM** | [`prompts/02_bom.md`](prompts/02_bom.md), [`02b_bom_verification.md`](prompts/02b_bom_verification.md) | `bom.csv`, `certification_list.csv` | Human approves verified MPNs & stock |
| **3. Safety** | [`prompts/03_safety.md`](prompts/03_safety.md) | `safety_rules.yaml`, `.kicad_dru` | Human chooses standard, OVC & pollution degree |
| **4. Schematic** | [`prompts/04_schematic.md`](prompts/04_schematic.md) | `.kicad_sch`, `DESIGN_NOTES.md` | `erc` = 0 errors, pin-by-pin netlist match |
| **5. Review** | [`prompts/05_review.md`](prompts/05_review.md) | `review_report.md`, `REVISION_LOG.md` | Flood-fill domain audit & datasheet pin check |
| **6. Footprints** | [`prompts/06_footprints.md`](prompts/06_footprints.md) | `footprints.csv`, `pinmap_verified.csv` | `footprints` gate PASS (0 `VERIFY` items) |
| **7. Frame** | [`prompts/07_frame.md`](prompts/07_frame.md) | `frame.yaml`, `Edge.Cuts`, domain bands | `lint` PASS + human approves outline & holes |
| **8. Placement** | [`prompts/08_placement.md`](prompts/08_placement.md) | `placement_rules.csv`, `placement_check.csv` | `domains` & `placement` gates PASS |
| **9. Routing** | [`prompts/09_routing.md`](prompts/09_routing.md) | Routed `.kicad_pcb`, DRC report | `check_clearance.py` + `drc` + `unrouted` PASS |
| **10. Delivery** | [`prompts/10_delivery.md`](prompts/10_delivery.md) | Gerbers, drill, BOM, pick-and-place, PDFs | Full `pcbgate gates` PASS |
| **11. Client** | [`prompts/11_client_message.md`](prompts/11_client_message.md) | `client_message.md` | Human reviews & sends |

</details>

---

## `pcbgate`: Deterministic Gate Runner

[`tools/pcbgate/`](tools/pcbgate/) enforces **9 numbered gates** (`data`, `erc`, `pin_pad_sync`, `footprints`, `domains`, `placement`, `safety_rules`, `drc`, `unrouted`) and writes [`reports/gates.md`](examples/small_board/reports/gates.md) and `gates.json`. Exit code is `0` **only** when every gate passes (`SKIP` is not a pass).

### Quick Start

```sh
pip install -r requirements.txt
cp -r templates my_board            # set requirements.yaml, safety_rules.yaml, frame.yaml, nets.csv ...
cd tools
python -m pcbgate lint ../my_board
python -m pcbgate table ../my_board --pcb ../my_board/board.kicad_pcb
python -m pcbgate rules ../my_board --pcb ../my_board/board.kicad_pcb
python -m pcbgate gates ../my_board --pcb ../my_board/board.kicad_pcb --sch ../my_board/board.kicad_sch
```

> **Note:** An unmodified `templates/` folder fails `lint` intentionally—`SELV-EXT` spacing in `safety_rules.yaml` is a marked `TODO` until you set it from your isolator's datasheet rating.

See [docs/GATES_REFERENCE.md](docs/GATES_REFERENCE.md) and [tools/README.md](tools/README.md) for full CLI details.

---

## External GPU Router (`router/`)

[`router/`](router/) is an external grid router for KiCad boards with all board-specific constants isolated in [`router/config.yaml`](router/config.yaml). It supports variable fab DRC profiles ([`templates/fab_drc_default.json`](templates/fab_drc_default.json) or EasyEDA Pro DRC JSONs via `router/fab_drc.py`), pre-routing pin swapping (`pin_swap.py`), IC exit-ring clearing (`cap_replace.py`, `exit_plan.py`), **PathFinder negotiated-congestion routing on the GPU** (`pathfinder_gpu_fast.py` with HV layer bias, progressive window expansion, and transactional cluster rip-up), heatmap-driven passive nudging (`nudge_parts.py`), 45°/curved trace smoothing (`smooth_routes.py`), and an **exact Shapely clearance gate** (`check_clearance.py`).

![Trace Smoothing and Domains](docs/images/router-smoothing-and-domains.png)

### Freerouting and this router in one step

`router/stages.py route --engine both` runs [Freerouting](https://github.com/freerouting/freerouting) and the playbook's rip-up router in turns. Freerouting does the bulk, an exact gate takes out what is illegal, the rip-up router closes what is left open, and KiCad's DRC has the last word. No GPU is needed. Freerouting runs locally as a separate program (Java 25, `FREEROUTING_JAR`). Results on KiCad's demo boards are in the [Router Guide](docs/ROUTER_GUIDE.md#two-routers-one-command).

### After the router

`router/stages.py` closes what the router leaves (plane stitching, short gaps), moves vias off pads, takes out zigzags, and stops at the first gate that fails. [docs/EDIT_PROTOCOL.md](docs/EDIT_PROTOCOL.md) says when to add layers, allow via-in-pad, move parts or hand over to a person, and how to release files that match the checked board (`tools/fab_release.py`).

See [docs/ROUTER_GUIDE.md](docs/ROUTER_GUIDE.md), [router/PROTOCOL.md](router/PROTOCOL.md), and [router/NOTES.md](router/NOTES.md).

---

## Worked Example (`examples/small_board/`)

A self-contained 40 × 30 mm, 2-layer sensor node (USB-C power, 3.3 V LDO, QFN MCU + 16 MHz crystal, I2C sensor, 1 DNP resistor) with **two planted defects** that `pcbgate` catches automatically:

- **`placement` gate:** Catches `C4` at `4.9 mm` from MCU pin 11 against a `2.0 mm` decoupling limit (`PAST_LIMIT`).
- **`footprints` gate:** Catches the sensor's WSON footprint still marked `VERIFY` with `3` pads against a `6`-pin symbol.

Run the unit test suite (88 tests; 8 of them need KiCad, one of those also Freerouting, and are skipped without them) from the repository root:

```sh
pip install -r requirements-test.txt
python -m unittest discover -s tests -v
```

---

## Repository Structure

| Path | Description |
| --- | --- |
| [`PLAYBOOK.md`](PLAYBOOK.md) | Complete phase-by-phase methodology, common pitfalls, lessons, and recommendations |
| [`docs/`](docs/ARCHITECTURE.md) | Professional guides: [Architecture](docs/ARCHITECTURE.md), [Getting Started](docs/GETTING_STARTED.md), [Gates Reference](docs/GATES_REFERENCE.md), [Router Guide](docs/ROUTER_GUIDE.md), [Edit Protocol](docs/EDIT_PROTOCOL.md), [Routing Tools Review](docs/routing_tools_review.md) |
| [`prompts/`](prompts/README.md) | One contract prompt per phase (`00_intake.md` through `11_client_message.md`) |
| [`templates/`](templates/) | Starting YAML/CSV/Markdown templates + default fab DRC profile (`fab_drc_default.json`) |
| [`tools/pcbgate/`](tools/README.md) | Gate runner CLI (`lint`, `table`, `measure`, `rules`, `gates`) |
| [`router/`](router/README.md) | External GPU/CPU PathFinder router, trace smoother, pin swapper, nudger, clearance gate, finishing passes, board edits and stage runner |
| [`tools/rename_refs.py`](tools/rename_refs.py) | Rename references in schematic, board and rules in one step |
| [`tools/fab_release.py`](tools/fab_release.py) | Fab package export, BOM and CPL check, release-to-release Gerber diff |
| [`examples/small_board/`](examples/small_board/README.md) | Worked 2-layer example board with planted defects and committed gate reports |
| [`tests/`](tests/) | Unit tests for `pcbgate` and `router` (`88` tests) |
| [`process_steps.csv`](process_steps.csv) | Every process step as a structured row (phase, inputs, outputs, tool, deterministic vs. judgment, human gate) |
| [`scripts_catalog.csv`](scripts_catalog.csv) | Catalog of helper scripts, gate roles, and implementation status |
| [`VERSION`](VERSION) | Current version number, for people and scripts |
| [`CHANGELOG.md`](CHANGELOG.md) | Version history, newest first |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | Contribution guidelines and engineering standards |

---

## Scope & Disclaimer

- **Scope:** Small to mid-size boards, up to about 6 layers, with or without a mains section. Simpler boards skip the safety and domain steps.
- **KiCad version:** KiCad 10 is the main version, tested on 10.0.9. KiCad 8 and 9 are untested.
- **Tooling note:** `cad` in the CSVs refers to any CLI/API tool that reads, edits, and checks KiCad boards with KiCad's engine (`kicad-cli`, `kicad-python` IPC API, or custom scripts).
- **Safety disclaimer:** This repository provides **process guidance, not safety certification**. Designing to a standard's spacing is not the same as being certified to it.
- **License:** Licensed under [CC BY-NC-SA 4.0](LICENSE) (Attribution-NonCommercial-ShareAlike 4.0 International).
