# LLM PCB design playbook

Version 1.2.1, December 2026. See `CHANGELOG.md`.

This playbook describes a process for designing a PCB with an LLM's help, in KiCad, from the brief to fabrication files. It comes from one completed board. That board had the following:

- a 130 x 130 mm, 4-layer outline;
- about 500 parts, of which about 360 were fitted;
- a mains section, isolated from the logic and from an external port by milled-slot barriers;
- an energy-metering front end;
- an MCU with a fine-pitch QFN package and a high-speed PHY.

Every client, product and part-number detail has been removed.

Each section separates three kinds of statement:
- **Observed:** what happened on the source board.
- **Lesson:** why it went wrong or right.
- **Recommendation:** a proposal for the reusable process.

---

## 1. Principles

1. **Decisions live in files, not in chat.** Each phase writes a data file: YAML, CSV or Markdown. The next phase reads that file. This lets any model, or a person, continue the work.
2. **The LLM never places or routes by reasoning about coordinates.** It writes the rules and the code. Scripts move the parts, and checks judge the result.
3. **Every gate is a number.** Examples: ERC errors = 0, pin/pad mismatches = 0, unverified footprints = 0, parts past their placement limit at or below an accepted list, DRC errors = 0, unrouted = 0.
4. **Rules come before the board.** The placement rules are written and approved before any board is generated.
5. **Uncertainty is written down.** Every automated step writes a CHANGES note and an UNCERTAIN list. Each UNCERTAIN item is OPEN, ASSUMED or CHECKED, with how to close it.
6. **A human approves anything that changes the goal or can't be undone.** That covers scope, part options, safety class, board size and sides, enclosure-driven placement, the start of routing, and every client message.

Two human roles appear throughout. The **owner** is the engineer running the process and directing the LLM. The **client** is whoever the board is for. On a personal project they are the same person.

---

## 2. Phases

### Phase 0. Intake and requirements

- **Goal:** know what must be built, what is forbidden, and what is paid for.
- **Inputs:** job post or brief, specification, NDA or contract, concept images, chat history.
- **Output:** `requirements.yaml` (template provided) and a living plan file with an activity log.
- **Observed:** the brief, the spec and the NDA disagreed on the MCU family and on how sensing was isolated. A popular module for the chosen MCU hid a radio chip, which broke a no-RF rule. These were found only by reading all three documents against each other.
- **Gate:** the client confirms scope, hard rules, deliverables and price before design starts.
- **Type:** judgment.

### Phase 1. Architecture and part selection

- **Goal:** pick the functional blocks and the main parts. Let the client choose where there are real options.
- **Outputs:** a block diagram with zones, a preliminary BOM, and an options sheet. Each option row gives what it is, its cost, its risk and what it rules out, plus a recommendation.
- **Gate:** the client signs off the options.
- **Type:** judgment.

### Phase 2. BOM optimization and verification

- **Goal:** a BOM in which every line is real, in stock, correctly rated and sourced.
- **Outputs:** BOM revisions (Rev A, B, ...), one verification file per block, a component-certification CSV, and client summaries (PDF and spreadsheet).
- **Method:** the verification prompt in `prompts/02b_bom_verification.md`. Every value comes from a page opened in that session, with its URL. Anything not confirmed is written `UNVERIFIED`. Each line gets one exact orderable MPN or `NOT SELECTED`. Prices carry the distributor and the date. The CSV columns are fixed.
- **Observed catches:**
  - a fuse rated below the supply's maximum voltage;
  - a multiplexed ADC too slow for several AC current channels, replaced by a metering IC;
  - parts made redundant by an EMC-compliant power module;
  - zero-stock parts, and the in-stock alternates for them.
- **Observed problem:** several manufacturer and distributor sites block automated downloads. Some footprints stayed placeholders for days.
- **Recommendation:** when a site blocks the bot, list every blocked datasheet at once. Ask the human to save them all into `datasheets/` in one go.
- **Gate:** the client approves the BOM.
- **Type:** the format is deterministic; the part choice is judgment.

### Phase 3. Safety review (when the board touches mains)

- **Goal:** turn safety intent into numbers that the layout can check.
- **Outputs:** `safety_rules.yaml` (template provided) and a per-part certification list.
- **Observed rules (example: 300 V class, overvoltage category III, pollution degree 2):**
  - mains to SELV: creepage at least 8.0 mm and clearance at least 6.4 mm, with milled slots;
  - phase to phase: at least 3.0 mm;
  - mains to the metal mounting plate: at least 5.5 mm;
  - mains input order: terminal, then fuse, then MOV, then power module.
  - Slots under the isolation ICs were lengthened after a check found the end pins 7.25 mm apart over the surface, against the 8.0 mm rule.
- **How the rules reach the board:**
  - domain bands become rule-area keepouts;
  - slots go on Edge.Cuts;
  - each voltage class gets its own netclass;
  - custom DRC rules cover divider strings;
  - a locked group means later placement can never move the safety-critical parts.
- **Observed problem:** KiCad's interactive and scripted router ignored the custom `.kicad_dru` rules. The workaround was a temporary netclass for each special net group while it was being routed.
- **Recommendation:** be explicit about scope. "Designed with safety-standard intent" is not "certified". Write the difference into the client message.
- **Gate:** the human chooses the standard and the category.
- **Type:** the spacing lookup and keepout generation are deterministic.

### Phase 4. Schematic generation

- **Goal:** a KiCad schematic that matches the BOM exactly, produced quickly.
- **Method:** the circuit is written as Python code. A generator then writes the `.kicad_sch` files. It has these parts:
  - a design file holding each sheet and each part, with its value, pin-to-net map, footprint and MPN;
  - a layout/writer module;
  - a symbol loader for stock and vendor libraries;
  - a module of custom symbols;
  - an s-expression helper.
- **Checks:**
  - ERC: 0 errors;
  - a pin-by-pin read-back of every pin against the intended netlist (about 1,600 pins, 0 mismatches);
  - a BOM exported from the symbol fields.
- **Outputs:** the KiCad project, a PDF, a BOM CSV, and `DESIGN_NOTES.md`. The notes record every deviation from the BOM with its reason, the GPIO map, key values, open items and client decisions.
- **Rule:** once layout starts, the KiCad files become the source. The generator is not re-run, because it would overwrite hand edits.
- **Type:** the circuit content is judgment; generation and checks are deterministic.

### Phase 5. Schematic review passes

- **Observed:** four review passes found 4 critical errors and many smaller ones. Nearly all the critical errors were **pin or package mapping mistakes**, and ERC could not see any of them:
  - unidirectional TVS diodes drawn reversed;
  - a regulator output not tied to the pin the datasheet requires;
  - a transformer drawn with 6 pins when the real part has 8;
  - an isolator symbol using the 8-pin package numbers on a 16-pin footprint;
  - a diode with its SOT-23 pinout swapped.
- **Method:**
  - parse the pads and symbols with a small s-expression parser;
  - flood-fill the nets out from each domain's ground and supply, stopping at the barrier parts, to prove every net's domain;
  - compare each IC's pins with its datasheet table and the vendor's design checklist.
- **Output:** a new versioned report file for each revision, plus a revision log with a status tracker for every finding.
- **Recommendation:** before layout, every IC needs the field "pin map verified against datasheet table, page N".
- **Type:**
  - deterministic: ERC, net flood-fill, pin/pad sync and pin-count checks;
  - judgment: datasheet comparison and fixes.

### Phase 6. Footprints

- **Observed:**
  - most footprints came from the stock library;
  - the custom ones were drawn from datasheet land patterns;
  - placeholders (right body size, unverified pads) were used where the part was not yet chosen or the datasheet was blocked;
  - one plug-in module's footprint drew only its pin header, not its 35 x 23 mm body, so the parts underneath were unchecked until a body outline was added on F.Fab.
- **Recommendation:** a footprint counts as done only when it has all of these:
  - a source document and page;
  - a pad count equal to the symbol's pin count;
  - a body outline that includes any overhang;
  - a height.
  
  Track this in `footprints.csv`. A placeholder carries a `VERIFY` flag, and the flag blocks Gerber export.

### Phase 7. Board frame and floorplan

- **Output:** `frame.yaml` (template provided). It holds the outline, the layer stack, the domain bands, the locked parts, the edge assignments, the holes and the keepouts.
- **Observed:**
  - The board size grew twice, the second time when the safety spacing was raised. The enclosure had to follow.
  - A trial at 6 layers barely improved routing.
  - The edges were set by the enclosure: the mains entry on one edge, the sensor leads on another, the optical port nose through a wall cut-out, the field connector on a fourth, and an IR window in the lid.
  - Inside the logic band, blocks were ordered by signal flow, with heat sources on one side and air sensors on the cool side.
- **Gate:** the human decides the size, the layers, the assembly sides and the enclosure-driven placement.

### Phase 8. Placement: the phase that went wrong first

The placement method changed four times, and this history is the main lesson.

| Stage | Method | Result |
| --- | --- | --- |
| A | Greedy grid placer. Each part met its own rule ("cap near an IC", "part inside its block"); then autoroute | Passed DRC, but 46 IC supply pins had their cap more than 5 mm away. A buck's output caps were about 50 mm from the buck. Routing stalled with 74 connections open |
| B | Same placer, with each cap placed next to the IC it is drawn beside in the schematic | 46 caps still more than 3 mm away |
| C | Parts gathered into KiCad groups (one per sheet, one sub-group per IC), with the safety parts locked; then placed by hand | Reviews found key parts parked off the board. 137 of 279 tied passives were past their limit |
| D | Per-part relation rules, approved first; an every-part table generated from the netlist; a rule-driven placer with an optimiser; the bottom side used only for the misses | Passives past their limit fell from 137 to 6, each explained. DRC clean |

**Why stages A and B failed (lesson).** The mistakes were logical, not technical. The placer put each part where its *own* rule was met. It never asked these questions:
- Which **pin** does this capacitor serve? Without that, a cap could sit at the right IC but on the wrong side, or at the flash chip when the MCU's flash-supply pin needed it.
- Which **side** of an IC faces its partner? Rotation was not scored, so buses crossed.
- What does the **enclosure** need at each edge?
- In what **order** must parts claim their space, so the shortest critical links get theirs first?

DRC checks overlap and clearance, not intent, so it passed. The autorouter then stalled in the same crowded spots on every round. Neither more layers nor wider spacing helped, because routing resources can't fix a placement problem.

**What fixed it (stage D).**
1. **Rules before the board.** The rules document is written and approved first.
2. **Every passive is tied to a named pin of a named part, with a distance limit for its kind.** The table is generated from the netlist. A short, hand-written override list covers what the netlist can't tell: for example, which of two ICs a shared cap belongs to, or where the only analog-ground tie goes.
3. **Relation rules for ICs and connectors:** an anchor, which face points where, and keep-away distances. Examples: a crystal at least 10 mm from any buck inductor; air sensors at least 25 mm from heat sources.
4. **IC rotation is scored** by the summed pin-to-partner distance in all four rotations. A tie is broken by a stated reason.
5. **Placement order, from the shortest allowed link outward.** A later step may never push an earlier part off its pin. The order is:
    1. the frame and locked parts;
    2. big ICs, with their rotation fixed;
    3. the vendor-defined hot loops;
    4. decoupling at its own pins, smallest value first;
    5. crystals and their load caps;
    6. signal-chain parts in schematic order;
    7. bulk caps, pull-ups, straps, LEDs and test points;
    8. DNP parts last.
6. **Board-wide rules that no per-part rule overrides** (full list in `templates/board_wide_rules.md`):
    - one domain per part;
    - one unbroken ground plane, with a single analog island and a single tie point;
    - high-speed nets over unbroken plane;
    - heat on one side, sensing on the other;
    - real body heights;
    - a clear view for optical windows;
    - service access;
    - courtyards apart, with escape lanes kept open.
7. **The measured result is the gate.** Re-run the table on the placed board. Every fitted row must read OK, or be listed with the reason it can't.

**Distance limits used.** These come from vendor layout guides, so treat them as targets:

| Kind of part | Tied to | Limit (mm) |
| --- | --- | --- |
| 0.1 uF class decoupling | One pin group, one to one, smallest value first | 2 |
| 1-10 uF | The pin group it feeds, behind the 0.1 uF | 5 |
| Bulk, 22 uF and up | Where the rail enters its owner | 10 |
| Crystal load caps | The crystal pad, mirrored, with equal gaps | 2 |
| Small C0G filter at a pin | The IC pin, mirrored with its pair | 3 |
| Signal-chain parts | In schematic order, straight to the IC pin | 5 |
| Connector protection | First part after the connector pin | 5 |
| Connector filter or termination | Inward from the connector pin | 8 |
| Pull-up, strap, bias | Its net, near the pin, out of the escape lane | 10 |
| Switch-node inductor | The SW pin, with a hot loop under 3 mm | 3 |
| Expert rules (shunt Kelvin, ground tie, module filters, test points) | Named by hand | Per row |
| Safety-locked parts | Stay where they are | None |

**Placement pipeline (each step is a script):**
1. Dump each footprint's local geometry.
2. Run the priority-ordered placer, constrained to the domain bands, with a spiral search for each part.
3. Run the optimiser, which relocates, swaps and shoves passives to cut the summed overshoot.
4. Apply the positions through KiCad's engine.
5. Optionally, move 2-pad passives that still miss onto the bottom side, under their pins, in the allowed band only.
6. Use the space this frees for the remaining top-side misses.
7. Check: DRC, re-run the rules table, render a ratsnest picture, and write the UNCERTAIN list.

**Problems inside stage D:**
- The first repair pass took more than 25 minutes; a spatial grid cut it to about 5.
- A bug placed caps inside a connector cage outline. DRC caught it.
- Part domains were guessed from net-name patterns, which mis-sorted 3 parts. Store each net's domain as data instead (`nets.csv`).
- Tall parts were found by name pattern rather than by 3D height.

### Phase 9. Routing and DRC

- **Observed scripted flow:**
  1. plane fan-out vias;
  2. escape stubs for fine-pitch ICs;
  3. a routing work copy;
  4. IC escapes;
  5. power first, routed wide;
  6. signals in area batches, at 0.15 mm then 0.1 mm;
  7. zones;
  8. leftover pairs;
  9. rip-up and retry, keeping a change only if it improves the count;
  10. copy back to the real board.
  
  Open connections fell from 152 to 74, then stalled. That was a placement problem.
- **Observed in hand routing:**
  - A 0.3 mm power class can't leave 0.2 mm pads on a 0.35 mm pitch. The fix is a neck-down rule inside the IC's courtyard.
  - KiCad later overwrote that custom rule file when Board Setup was saved.
- **Pre-routing review checklist:**
  - differential or coupling caps placed as mirrored pairs;
  - analog ground island shaped to the analog parts only;
  - switchers kept away from crystals;
  - ESD parts at their connectors;
  - a stackup defined with the fab;
  - impedance classes set (100 ohm differential, 90 ohm USB);
  - classes for the high-speed buses;
  - a DRC rule for the safety spacing.
- **Recommendation:** route only after the placement gate passes. Use the local GPU router pipeline in `router/` (`router/PROTOCOL.md`) for signal nets: optional pre-route `pin_swap.py` -> PathFinder negotiated congestion (`pathfinder_gpu_fast.py` with HV layer bias, progressive window expansion, and cluster rip-up legalization) -> 2nd-pass trace smoothing (`smooth_routes.py`) -> exact Shapely clearance gating (`check_clearance.py`) -> `pcbnew` write-back (`apply_pcbnew.py` — used deliberately for headless local execution alongside `kicad-python` IPC) -> final `kicad-cli pcb drc`. If nets remain open, run `nudge_parts.py` on `_heatmap.json` while obeying `placement_rules.csv`. Fab DRC rules default to `templates/fab_drc_default.json` unless overridden via `fab_drc` in `router/config.yaml` or `routing_order.yaml`. Route in a fixed order, and run DRC after each block:
  1. mains (already fixed);
  2. power loops and plane vias;
  3. fine-pitch escapes;
  4. high-speed buses;
  5. analog pairs;
  6. slow signals.
  
  Keep the custom rules in a separate file that a script re-applies.

### Phase 10. Deliverables and versions

- **Convention (observed, recommended as is):**
  - Every board version is a full KiCad project in its own folder, `<board>_v<n>/`.
  - A `versions/` folder holds one `.kicad_pcb` per version, named `<board>_v<n>_<date>_<size>_<state>`.
  - `VERSIONS.md` has one row per version.
  - Each version folder has `CHANGES_v<n>.md` and a fitted-BOM CSV. Placement versions also have `UNCERTAIN_v<n>.md`.
- **Format:** work in KiCad nightly if needed. Deliver with `kicad-cli project downgrade --target <client version>`, and check the file header.
- **Silkscreen before release:** upright references clear of pads, small passives' references on F.Fab, pin-1 marks visible, and on mains boards a barrier line, hazard symbol and warning text (`silk.py`, `mains_silk.py`).
- **Delivery script:** stage the project in the client's KiCad version, then Gerbers, drill, pick-and-place, BOM, STEP and the schematic PDF.
- **Handover rules:**
  - start every step from the human's latest saved board;
  - tell them to update the PCB from the schematic (F8) when refs or nets changed;
  - run DRC once on their machine, which has the full libraries.

### Phase 11. Client communication

- Draft every message to a file. The human sends it.
- Use plain language and keep it short, with no part-level jargon for a non-technical client. Attach one board image.
- Never claim a purchase or a certification that has not happened.
- Template: what is done, what we need from you (numbered), what is next.

---

## 3. Human gates

1. Scope, hard rules and price.
2. Part options (the sign-off sheet).
3. BOM approval and client build decisions (fitted or DNP blocks, in-stock alternates).
4. The safety standard and category.
5. Output format and tool version.
6. Board size, layers and assembly sides.
7. Hand placement or automated placement.
8. Review fixes to apply.
9. Placement rules and enclosure decisions, approved before any board is generated.
10. Whether bottom-side parts are allowed.
11. Stackup and routing start.
12. Whether any design may go to an outside service.
13. Every client message.

## 4. What went wrong, and the rule it produced

| Problem | Root cause | Rule for the future |
| --- | --- | --- |
| Logical placement errors that passed DRC | No pin ownership, no rotation score, no placement order | Accept a placement on the rules report, not on DRC |
| Autorouting stalled | Crossing ratsnest from a poor placement | Route only after the placement gate passes |
| Pin-map errors invisible to ERC | The generator trusted the symbols | Verify each pin map against a named datasheet page before layout |
| Placeholder footprints and a missing module body | Blocked sites; a header-only footprint | Footprint checklist with body and height; VERIFY blocks export |
| Custom rules ignored by the router or overwritten | Tool behaviour | A script re-applies the rules; temporary netclasses while routing |
| Version drift between sessions and the PC | Several editors at once | One writer per version; copy in before working; a versions table |
| Slow or stuck automated passes | Naive search | Time-box each step; report the best result so far |
| Domain guessed from net names | Regex heuristic | Store each net's domain in `nets.csv` |

## 5. Deterministic or judgment

| Step | Script (same result every run) | Judgment (LLM or human) |
| --- | --- | --- |
| Requirements | File layout, checklist | Contradictions, scope |
| BOM | CSV schema, status words, evidence rule | Part choice, ratings, alternates |
| Safety | Spacing lookup; keepout and DRC generation | Standard, category, what may cross |
| Schematic | Generate files, ERC, pin read-back, BOM export | The circuit itself |
| Review | Net flood-fill, pin/pad sync, pin counts | Datasheet comparison, fixes |
| Footprints | Pad count vs symbol | Land pattern from the drawing |
| Frame | Outline, bands, keepouts from data | Edge assignment, enclosure decisions |
| Placement | Rules table, distances, rotation score, placer, optimiser, DRC | Rule kinds, limits, overrides, accepted misses |
| Routing | Fan-out, batch autoroute, DRC | Order, classes, stackup, hand fixes |
| Delivery | Format downgrade, fab outputs, version files | Wording of CHANGES and UNCERTAIN |

---

## 6. Standardizing without paid services

### 6.1 Tools (facts, checked December 2026)

| Tool | What it is | Cost / licence | Where the design goes |
| --- | --- | --- | --- |
| KiCad + `kicad-cli` | ECAD. The CLI covers ERC, DRC, netlist, Gerber, drill, STEP, render and format downgrade | Free, open source | Stays local |
| KiCad SWIG `pcbnew` Python | In-process board scripting | Free. Deprecated since KiCad 9.0; removal planned for 11.0 | Stays local |
| KiCad IPC API + `kicad-python` | The new stable API to a running KiCad, usable from many languages | Free | Stays local |
| Python on the s-expression text | Direct edits to the file (translate, rename, group) | Free | Stays local |
| Freerouting | Autorouter using Specctra `.dsn`/`.ses` files, with a CLI and headless mode | Free, GPL-3.0. The maintainer's time is limited | Stays local (it can also be self-hosted) |
| Cloud AI design and routing services (MCP-connected design tools, cloud auto-placers) | Upload a design and get it placed, routed or checked | Paid plans or free tiers. One major service's free tier may use uploads for training; on-prem or private deployment is offered only on enterprise plans | Uploaded to the vendor's servers |

Sources:
- [KiCad PCB Python bindings](https://dev-docs.kicad.org/en/apis-and-binding/pcbnew/)
- [KiCad IPC API](https://dev-docs.kicad.org/en/apis-and-binding/ipc-api/for-addon-developers/)
- [Freerouting](https://github.com/freerouting/freerouting/)
- [Quilter free tier terms](https://quilter.ai/free-ai-pcb-design)

### 6.2 Recommended standard: "the LLM writes data, scripts act, checks gate"

1. **Data files.** Each has a starting file in `templates/`; copy the folder into a new project and fill it in.

   | File | Phase | What it holds |
   | --- | --- | --- |
   | `requirements.yaml` | 0 | Scope, hard rules, envelope, interfaces, deliverables, contradictions |
   | `plan.md` | 0 | Inputs read, watch-outs, phase status, activity log |
   | `options_sheet.md` | 1 | Choices for the client to sign |
   | `bom.csv` | 2 | The BOM, with evidence URLs and fixed status words |
   | `safety_rules.yaml` | 3 | Domains, spacing, barrier and locked parts |
   | `certification_list.csv` | 3 | Listing file per safety-relevant part |
   | `nets.csv` | 3-4 | Every net's domain and role (never guessed from its name) |
   | `pinmap_verified.csv` | 4-5 | Each IC's pin map, checked against a named datasheet page |
   | `DESIGN_NOTES.md`, `REVISION_LOG.md` | 4-5 | Deviations, GPIO map, review findings and their status |
   | `footprints.csv` | 6 | Source, pad count, body, height, VERIFIED or VERIFY |
   | `frame.yaml` | 7 | Outline, stackup, domain bands, edges, holes |
   | `placement_rule_kinds.csv` | 8 | Rule kinds, limits and placement order |
   | `placement_rules.csv` | 8 | One row per part: owner, pins, kind, limit, measured, status |
   | `placement_overrides.csv` | 8 | What the netlist can't tell, by hand, with reasons |
   | `placement_accepted.csv` | 8 | Approved misses, with reasons |
   | `routing_order.yaml` | 9 | Netclasses, routing order, time box, extra DRC rules |
   | `decisions_log.md` | all | Every owner or client decision |
   | `VERSIONS.md`, `CHANGES_v<n>.md`, `UNCERTAIN_v<n>.md` | 8-10 | Version table and per-version notes |

2. **Script library:** KiCad, `kicad-cli` and Python, written against the IPC API (`kicad-python`) rather than SWIG. Direct s-expression edits are kept for safe text-level jobs only. `scripts_catalog.csv` lists the functions needed and which ones `tools/pcbgate` already provides.
3. **The gate runner** (`tools/pcbgate`, see `tools/README.md`): each gate writes a short report, which the LLM reads instead of the board itself. A gate that cannot run reports SKIP, and SKIP never counts as a pass.

   | Gate | Pass condition | How it is checked |
   | --- | --- | --- |
   | data | 0 problems | Data files agree: bands contiguous, barrier widths at least the creepage, envelope, layers, holes, CSV headers |
   | ERC | 0 errors | `kicad-cli sch erc` |
   | Pin/pad sync | 0 mismatches | `kicad-cli pcb drc --schematic-parity` |
   | Footprints | 0 not VERIFIED | `footprints.csv` against the board: status, pad count, symbol pin count, source, body, height |
   | Domains | 0 parts outside their band | Pad nets through `nets.csv` against `frame.yaml` bands; only barrier parts may span two domains |
   | Placement | Parts past their limit within the accepted list | `placement_rules.csv` measured on the board |
   | Safety rules | `.kicad_dru` matches the data | Regenerated from `safety_rules.yaml`, so an overwrite by Board Setup is caught |
   | DRC | 0 errors | `kicad-cli pcb drc`, which also applies the creepage and clearance rules |
   | Unrouted | 0 | Same DRC run |
4. **Prompts written as contracts on the output** (`prompts/`, one per phase): fixed columns, allowed status words, "UNVERIFIED instead of guessing", one task per prompt, and the input files named. A thin adapter maps actions such as "read board", "run DRC" and "place parts" onto whatever tools a given model has.
5. **An open autorouter only for the slow nets.** Use it after the placement gate passes and after the critical nets are routed by rule or by hand.

### 6.3 Where paid or cloud tools fit

- For designs that are not under NDA, or with the client's written consent, a cloud placer or router can give a quick second opinion. Compare its output against the rules report.
- For NDA work, use only on-prem or private deployments. Check whether a free tier trains on uploads.

### 6.4 Work left to turn this into a skill or plugin

| # | Item | State (v1.2) |
| --- | --- | --- |
| 1 | Move every board-specific constant into the data files | Done for the templates and router (`router/config.yaml`): bands, spacing, net domains, overrides, routing order and extra DRC rules are data. The original placement scripts still need porting |
| 2 | Port the scripts to one API | Partly done. `tools/pcbgate` reads boards from the file and calls `kicad-cli`; `router/` provides both `kicad-python` IPC (`export_geom.py`, `apply_fastroute.py`) and headless `pcbnew` (`export_geom_pcbnew.py`, `apply_pcbnew.py`); the placer and optimiser scripts are still to be rebuilt against `kicad-python` |
| 3 | Write the gate runner | Done: `tools/pcbgate`, with tests |
| 4 | Write one prompt per phase | Done: `prompts/` |
| 5 | Test the whole flow on a small board | Partly done: `examples/small_board` runs the data, footprint, domain and placement gates on a small fixture board; `router/benchmark_boardrepo.py` benchmarks the router end-to-end against completed KiCad boards from `boardrepo.com` |
