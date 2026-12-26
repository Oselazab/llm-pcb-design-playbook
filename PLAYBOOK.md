# LLM PCB design playbook

Version 1.4, December 2026. See `CHANGELOG.md`.

This playbook describes a process for designing a PCB with an LLM's help, in KiCad, from the brief to fabrication files. It is a method: it describes no particular product, and its examples are generic.

Each section separates three kinds of statement:
- **Common problem:** what tends to go wrong in this phase.
- **Lesson:** why.
- **Recommendation:** what the process does about it.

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
- **Common problem:** a brief, a specification and a contract can disagree, and a ready-made module can contain something a hard rule forbids. Only reading every document against the others finds this.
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
- **What this pass looks for:**
  - parts rated below the worst case;
  - parts too slow or too small for their job;
  - parts made redundant by another part;
  - zero-stock parts, and in-stock alternates for them.
- **Common problem:** some manufacturer and distributor sites block automated downloads, which leaves footprints as placeholders.
- **Recommendation:** when a site blocks the bot, list every blocked datasheet at once. Ask the human to save them all into `datasheets/` in one go.
- **Gate:** the client approves the BOM.
- **Type:** the format is deterministic; the part choice is judgment.

### Phase 3. Safety review (when the board touches mains)

- **Goal:** turn safety intent into numbers that the layout can check.
- **Outputs:** `safety_rules.yaml` (template provided) and a per-part certification list.
- **What the rules hold:**
  - creepage and clearance for each pair of domains, from the table of the standard the owner chose;
  - spacing inside the mains domain and to exposed metal;
  - the order of the parts at the mains input.
  - Where an isolator's package is shorter than the required creepage, a slot under it. Check the end pins too, because the surface path runs round the end of the slot.
- **How the rules reach the board:**
  - domain bands become rule-area keepouts;
  - slots go on Edge.Cuts;
  - each voltage class gets its own netclass;
  - custom DRC rules cover special net groups;
  - a locked group means later placement can never move the safety-critical parts.
- **Common problem:** KiCad's router can ignore custom `.kicad_dru` rules. The workaround is a temporary netclass for each special net group while it is being routed.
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
  - a pin-by-pin read-back of every pin against the intended netlist (0 mismatches);
  - a BOM exported from the symbol fields.
- **Outputs:** the KiCad project, a PDF, a BOM CSV, and `DESIGN_NOTES.md`. The notes record every deviation from the BOM with its reason, the GPIO map, key values, open items and client decisions.
- **Rule:** once layout starts, the KiCad files become the source. The generator is not re-run, because it would overwrite hand edits.
- **Type:** the circuit content is judgment; generation and checks are deterministic.

### Phase 5. Schematic review passes

- **Common problem:** **pin and package mapping mistakes**, which ERC cannot see:
  - a diode or TVS drawn reversed;
  - a pin not tied where the datasheet requires;
  - a symbol with a different pin count from the real part;
  - a symbol using the pin numbers of another package;
  - a swapped SOT-23 pinout.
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

- **Common problem:**
  - placeholders (right body size, unverified pads) stay in the design after the part is chosen;
  - a footprint draws only the pins of a part and not its larger body, so nothing checks the parts underneath.
- **Recommendation:** a footprint counts as done only when it has all of these:
  - a source document and page;
  - a pad count equal to the symbol's pin count;
  - a body outline that includes any overhang;
  - a height.
  
  Track this in `footprints.csv`. A placeholder carries a `VERIFY` flag, and the flag blocks Gerber export.

### Phase 7. Board frame and floorplan

- **Output:** `frame.yaml` (template provided). It holds the outline, the layer stack, the domain bands, the locked parts, the edge assignments, the holes and the keepouts.
- **Recommendation:**
  - Fix the safety spacing before the board size, because a late change to it moves the outline and the enclosure.
  - Let the enclosure set the edges: give each external interface an edge or an opening.
  - Inside a band, order blocks by signal flow, with heat sources away from temperature-sensitive parts.
- **Gate:** the human decides the size, the layers, the assembly sides and the enclosure-driven placement.

### Phase 8. Placement: the phase that goes wrong first

Four ways to place parts, from the weakest to the one this playbook uses:

| Stage | Method | Result |
| --- | --- | --- |
| A | Greedy grid placer. Each part met its own rule ("cap near an IC", "part inside its block"); then autoroute | Passes DRC, but caps end up far from the pins they serve, and routing stalls |
| B | Same placer, with each cap placed next to the IC it is drawn beside in the schematic | Better, but many caps are still past their limit |
| C | Parts gathered into KiCad groups (one per sheet, one sub-group per IC), with the safety parts locked; then placed by hand | Slow, and many passives are still past their limit |
| D | Per-part relation rules, approved first; an every-part table generated from the netlist; a rule-driven placer with an optimiser; the bottom side used only for the misses | Few passives past their limit, each explained. DRC clean |

**Why stages A and B failed (lesson).** The mistakes are logical, not technical. The placer puts each part where its *own* rule is met. It never asks these questions:
- Which **pin** does this capacitor serve? Without that, a cap could sit at the right IC but on the wrong side, or at the flash chip when the MCU's flash-supply pin needed it.
- Which **side** of an IC faces its partner? Rotation was not scored, so buses crossed.
- What does the **enclosure** need at each edge?
- In what **order** must parts claim their space, so the shortest critical links get theirs first?

DRC checks overlap and clearance, not intent, so it passes. The autorouter then stalls in the same crowded spots on every round, because routing resources can't fix a placement problem.

**What fixes it (stage D).**
1. **Rules before the board.** The rules document is written and approved first.
2. **Every passive is tied to a named pin of a named part, with a distance limit for its kind.** The table is generated from the netlist. A short, hand-written override list covers what the netlist can't tell: for example, which of two ICs a shared cap belongs to, or where the only analog-ground tie goes.
3. **Relation rules for ICs and connectors:** an anchor, which face points where, and keep-away distances. Examples: a crystal at least 10 mm from any buck inductor; temperature-sensitive parts kept well away from heat sources.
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
    - openings in the enclosure kept clear;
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
| Expert rules (Kelvin sense points, ground tie, supply filters, test points) | Named by hand | Per row |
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
- A naive repair pass is slow; use a spatial grid.
- Guessing part domains from net-name patterns mis-sorts parts. Store each net's domain as data instead (`nets.csv`).
- Find tall parts by 3D height, not by name pattern.

### Phase 9. Routing and DRC

- **Scripted flow:**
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
  
  When this flow stalls early, suspect the placement.
- **In hand routing:**
  - A wide power class can't leave narrow pads on a fine pitch. The fix is a neck-down rule inside the IC's courtyard.
  - KiCad can overwrite the custom rule file when Board Setup is saved.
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
- **Two routers, one step:** `router/stages.py route --engine both` lets Freerouting route the planned nets, gates the result, and gives the nets that stay open to the playbook's rip-up router. A step is kept only when it joins more pads. Pairs, tuned nets and mains are routed by hand first and listed in `nets.fixed_regex`, because neither router handles them.
- **After the router stalls:** more runs on the same conditions stop helping. Change the conditions instead: more signal layers, filled via-in-pad on the finest-pitch IC, or bottom parts moved out of its pin band. Then let scripts stitch planes and close short gaps, and finish the last nets by pin swap or by hand.
- **Recommendation:** follow the decision ladder and the clean-up order in [`docs/EDIT_PROTOCOL.md`](docs/EDIT_PROTOCOL.md). `router/stages.py` runs each stage and stops at the first failing gate. Judge a clean-up with `route_audit.py`, not with a picture.
- **Prove the rules run:** plant a fault for every safety rule and see DRC report it. Repeat after every change to rules, rule areas or layers.

### Phase 10. Deliverables and versions

- **Convention:**
  - Every board version is a full KiCad project in its own folder, `<board>_v<n>/`.
  - A `versions/` folder holds one `.kicad_pcb` per version, named `<board>_v<n>_<date>_<size>_<state>`.
  - `VERSIONS.md` has one row per version.
  - Each version folder has `CHANGES_v<n>.md` and a fitted-BOM CSV. Placement versions also have `UNCERTAIN_v<n>.md`.
- **Format:** work in KiCad nightly if needed. Deliver with `kicad-cli project downgrade --target <client version>`, and check the file header.
- **Silkscreen before release:** upright references clear of pads, small passives' references on F.Fab, pin-1 marks visible, and on mains boards a barrier line, hazard symbol and warning text (`silk.py`, `mains_silk.py`).
- **Delivery script:** stage the project in the client's KiCad version, then Gerbers, drill, pick-and-place, BOM, STEP and the schematic PDF.
- **Release check (recommended):** `tools/fab_release.py export` into a new folder, `check` (BOM and CPL name the same parts, no ranges, no missing part numbers), `diff` against the last release (explain every changed layer), then [`templates/review_checklist.md`](templates/review_checklist.md) from the top. Check hand-fitted parts on a 1:1 print and rotations in the fab's viewer before anyone pays.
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

## 4. What goes wrong, and the rule for it

| Problem | Root cause | Rule for the future |
| --- | --- | --- |
| Logical placement errors that passed DRC | No pin ownership, no rotation score, no placement order | Accept a placement on the rules report, not on DRC |
| Autorouting stalled | Crossing ratsnest from a poor placement | Route only after the placement gate passes |
| Pin-map errors invisible to ERC | The generator trusted the symbols | Verify each pin map against a named datasheet page before layout |
| Placeholder footprints and missing bodies | Blocked sites; a pins-only footprint | Footprint checklist with body and height; VERIFY blocks export |
| Custom rules ignored by the router or overwritten | Tool behaviour | A script re-applies the rules; temporary netclasses while routing |
| Version drift between sessions and the PC | Several editors at once | One writer per version; copy in before working; a versions table |
| Slow or stuck automated passes | Naive search | Time-box each step; report the best result so far |
| Domain guessed from net names | Regex heuristic | Store each net's domain in `nets.csv` |
| Router stuck at the same count for many runs | The pin band is walled in, or there are too few layers | After three runs within one net, change the conditions (`docs/EDIT_PROTOCOL.md`, section 2) |
| New exit vias placed through copper that was meant to stay | The planner did not see nets that were only added to | List them in `keep_copper` |
| Isolation rules silent | The rule area they name is missing | Plant a fault for every safety rule, after every change |
| Whole rule file off after one edit | One unknown property; KiCad gives no error | Compare DRC before and after each rule edit |
| Clean-up pass opened many connections | Offset junctions were snapped together | Keep or revert a whole edit on the DRC comparison |
| Placeholder footprint in a release | The footprint gate was not run on the release board | Run every gate again on the release; fit parts on a 1:1 print |
| BOM and placement file did not match one to one | Reference ranges in the BOM export | `fab_release.py check` before every order |
| Working scripts lost with their cloud sessions | They were never copied to the project | Save each script in the project folder in the turn that uses it |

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
| Routing | Fan-out, batch autoroute, DRC, plane stitching, gap closing, clean-up, audit counts | Order, classes, stackup, when to add layers or move parts, hand fixes |
| Delivery | Format downgrade, fab outputs, BOM and CPL check, release diff, version files | Explaining the diff, wording of CHANGES and UNCERTAIN |

---

## 6. Standardizing without paid services

### 6.1 Tools (facts, checked December 2026)

| Tool | What it is | Cost / licence | Where the design goes |
| --- | --- | --- | --- |
| KiCad + `kicad-cli` | ECAD. The CLI covers ERC, DRC, netlist, Gerber, drill, STEP, render and format downgrade | Free, open source | Stays local |
| KiCad SWIG `pcbnew` Python | In-process board scripting | Free. Deprecated since KiCad 9.0; removal planned for 11.0 | Stays local |
| KiCad IPC API + `kicad-python` | The new stable API to a running KiCad, usable from many languages | Free | Stays local |
| Python on the s-expression text | Direct edits to the file (translate, rename, group) | Free | Stays local |
| Freerouting | Autorouter using Specctra `.dsn`/`.ses` files, with a CLI and headless mode. `router/freeroute.py` runs it as one engine of the routing step | Free, GPL-3.0. The maintainer's time is limited | Stays local when the jar runs on your machine. Version 2.5 sends usage statistics unless started with `-da`, which `freeroute.py` does. Its public web API uploads the board |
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

| # | Item | State (v1.3) |
| --- | --- | --- |
| 1 | Move every board-specific constant into the data files | Done for the templates and router (`router/config.yaml`): bands, spacing, net domains, overrides, routing order and extra DRC rules are data. The original placement scripts still need porting |
| 2 | Port the scripts to one API | Partly done. `tools/pcbgate` reads boards from the file and calls `kicad-cli`; `router/` provides both `kicad-python` IPC (`export_geom.py`, `apply_fastroute.py`) and headless `pcbnew` (`export_geom_pcbnew.py`, `apply_pcbnew.py`); the placer and optimiser scripts are still to be rebuilt against `kicad-python` |
| 3 | Write the gate runner | Done: `tools/pcbgate`, with tests |
| 4 | Write one prompt per phase | Done: `prompts/` |
| 5 | Test the whole flow on a small board | Partly done: `examples/small_board` runs the data, footprint, domain and placement gates on a small fixture board; `router/benchmark_boardrepo.py` benchmarks the router end-to-end against completed KiCad boards from `boardrepo.com` |
