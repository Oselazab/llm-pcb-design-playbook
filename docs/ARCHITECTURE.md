# Architecture & Design Philosophy

> **Core Rule:** The LLM writes **data** (rules, decisions, part tables) and **generator code**. Deterministic **scripts** act on the board. **Numbered gates** decide whether the next phase may start.

---

## System Overview

![System Architecture](images/architecture-paradigm.png)

### Why Direct Coordinate Reasoning Fails

On the source board (130 × 130 mm, 4 layers, ~500 parts, 360 fitted, mains + SELV + energy-metering front end + 50 MHz bus + fine-pitch QFN MCU), every attempt to let an LLM move components or draw tracks by reasoning about `(x, y)` coordinates directly produced **logical defects that still passed KiCad DRC**:

| Failure Mode Observed | Why DRC Missed It | How the Playbook Prevents It |
| --- | --- | --- |
| **Decoupling & crystal caps placed too far** | Copper connectivity is valid; DRC only checks clearance/width | `placement_rules.csv` enforces `max_mm` pad-to-pad limits via `pcbgate measure` |
| **Pin/package mapping mismatches** | KiCad ERC checks electrical types on the symbol, not datasheet truth | `footprints.csv` + `pinmap_verified.csv` require verified pin counts & datasheet page references |
| **Reversed diodes / swapped SOT-23 pins** | Valid netlist & valid footprint pads | Phase 5 multi-pass schematic review + s-expression pin-by-pin read-back |
| **Isolation slot too short under IC** | Slot was present, but end-pin surface creepage was 7.25 mm vs. 8.0 mm | `safety_rules.yaml` + `pcbgate lint` checks barrier band width ≥ required creepage; `pcbgate rules` emits `.kicad_dru` |
| **Stale geometry dump during routing** | External router didn't see newer hand-routed copper | `router/PROTOCOL.md` requires exporting from the exact target `.kicad_pcb`, stripping `--whole-nets`, and gating with `kicad-cli pcb drc` |

---

## Data-File Dependency Graph

Every phase produces structured files that the next phase consumes. Decisions live in version-controlled files—not in chat history—so any LLM or engineer can resume work cleanly.

```mermaid
flowchart LR
    REQ["requirements.yaml<br/>(Scope, Layers, Envelope)"] --> SAF["safety_rules.yaml<br/>(Clearance & Creepage)"]
    REQ --> FRM["frame.yaml<br/>(Outline, Holes, Domain Bands)"]
    REQ --> NET["nets.csv<br/>(Domain & Role per Net)"]

    SAF --> LINT["pcbgate lint"]
    FRM --> LINT
    NET --> LINT

    NET --> TBL["pcbgate table"]
    OVR["placement_overrides.csv"] --> TBL
    TBL --> PR["placement_rules.csv"]

    SAF --> RUL["pcbgate rules"]
    ORD["routing_order.yaml"] --> RUL
    RUL --> DRU[".kicad_dru"]

    PR --> GATE["pcbgate gates<br/>(9 Numeric Gates)"]
    DRU --> GATE
    FP["footprints.csv"] --> GATE
    PCB[".kicad_pcb / .kicad_sch"] --> GATE

    GATE -->|PASS| RTR["External GPU Router<br/>(router/)"]
    RTR --> CLR["check_clearance.py<br/>(Exact Shapely Gate)"]
    CLR --> WB["apply_pcbnew.py<br/>(--whole-nets)"]
    WB --> DRC["kicad-cli pcb drc"]
```

---

## Multi-Domain Isolation Model

For boards with hazardous voltages (e.g., 300 V / Overvoltage Category III / Pollution Degree 2) alongside SELV logic and external ports:

1. **Contiguous Domain Bands (`frame.yaml`):** The board outline is partitioned into non-overlapping bands (e.g., `MAINS`, `BARRIER`, `SELV`, `EXT`). `pcbgate lint` verifies that bands are contiguous, cover the full outline, and that every barrier band is at least as wide as the creepage distance between its neighboring domains.
2. **Domain Containment (`pcbgate domains`):** Every fitted part's pads must sit inside its net domain's band. Only designated `barrier_parts` (optocouplers, isolated DC-DC converters, Y-capacitors, transformers) may span two domains.
3. **Generated DRC Rules (`pcbgate rules`):** `safety_rules.yaml` compiles directly into KiCad `.kicad_dru` custom clearance and creepage constraints per netclass pair, plus `extra_dru` rules from `routing_order.yaml`.

---

## Uncertainty & Change Tracking

Every automated step that touches the design writes two companion logs (templates in `templates/`):

- **`CHANGES` note:** Exact summary of what the script or step modified, inputs used, and gate outputs.
- **`UNCERTAIN` list:** Every assumption or unverified item tagged as `OPEN`, `ASSUMED`, or `CHECKED` with explicit closure criteria.
- **`decisions_log.md`:** Architectural and trade-off decisions approved by the human owner/client.
