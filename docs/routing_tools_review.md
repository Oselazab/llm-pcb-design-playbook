# Routing and AI layout tools: how the playbook compares (December 2026)

Scope: PCB autorouters and AI layout tools, free and paid, measured against this playbook's goal of a process any LLM can follow, for KiCad and EasyEDA users, with human sign-off gates. Vendor numbers are the vendors' own claims, not tested here.

## Short answer

Do not compete on the router. The playbook's value is the process around routing: data-driven rules, a protocol with a gate at every step, and DRC as the final word. Make routing a pluggable step, with Freerouting as the free default (it serves KiCad and EasyEDA alike), DeepPCB and Quilter as optional paid engines, and `router/` as the in-house engine for dense fine-pitch work. Every engine's output goes through the same `check_clearance` + `kicad-cli drc` + connectivity gates. The biggest gap against the market is placement, not routing.

**Status, v1.4:** recommendations 1 and 2 are built. `stages.py route --engine both` uses Freerouting and `router/` in turns behind one gate; see [ROUTER_GUIDE.md](ROUTER_GUIDE.md). DeepPCB and Quilter are not connected.

## The landscape

| Tool | Type | Price | KiCad | EasyEDA | Scope | What it means for the playbook |
|---|---|---|---|---|---|---|
| **Freerouting** v2.5 (Oct 2026) | Open-source autorouter (GPL) | Free | KiCad plugin; IPC mode for KiCad 10; DSN/SES | Via DSN/SES (the route JLCPCB's own Claude + EasyEDA write-up used) | Routing | **Integrate as the default engine.** Native CLI, a local REST API and an MCP tool (`autoroute_board`), so an LLM can call it directly |
| **DeepPCB** (InstaDeep) | Cloud RL router | Paid per board; KiCad plugin is open-source | Plugin for KiCad 10, or upload `.kicad_pcb` | Accepts EasyEDA Pro files | Routing only, keeps placement | **Optional engine.** Claims median 96.9 % completion over 27,721 KiCad boards, sweet spot ≤ 4 layers / ~800 pins, ≤ 1,200 airwires in the public plugin. No DDR length matching |
| **Quilter** | Cloud AI placement + routing | Free for personal / academic / small teams; usage-based above | Imports KiCad, Altium, Cadence, Siemens | Not listed | Placement, routing, pours, bypass caps, physics checks per candidate | **Optional engine, and the model to borrow from:** several candidates per run, each with a physics/DRC report |
| **Flux** (Copilot + AI Auto-Layout) | Browser EDA with AI | Credit tiers | Own format | No | Schematic to layout | Not an integration target (closed project format). Borrow the idea of the copilot reviewing against the design's own rules |
| **EasyEDA Pro** | Free EDA, JS API | Free | — | Native | Has an interactive autorouter, but **no autoroute call in the API** (v3.2.149) | EasyEDA path = export DSN, run Freerouting, import SES. Same gates as KiCad |
| **KiCad 10** | Free EDA | Free | Native | — | No built-in autorouter. New: graphical rule editor that writes custom rules, time-domain tuning, DRC fix suggestions, IPC API | Target for `.kicad_dru` generation from the playbook's rule files; `kicad-cli` stays the final gate |
| **GridLess** (Nov 2026), **KiCadRoutingTools** | Open-source KiCad routers (topological Rust; A* Rust) | Free | KiCad 9/10 plugins + CLI | No | Routing; KiCadRoutingTools adds BGA/QFN fan-out, diff pairs, length matching | Watch. KiCadRoutingTools covers diff pairs and length matching that `router/` lacks; both are young, single-author projects |
| **TopoR** | Commercial topological router | Paid | Via DSN-style import | No | Any-angle routing | Mostly superseded for hobby use; GridLess is the open equivalent |
| **Altium** Situs / ActiveRoute | Incumbent EDA, assisted routing | Subscription | No | No | Topological autoroute; ActiveRoute routes a selected bundle along a guide path | Closed. Borrow ActiveRoute's idea: route **bundles in an order a human chose** (`routing_order.yaml`) |
| **Cadence Allegro X AI** | Enterprise, generative | Enterprise licence | No | No | Placement, planes and critical-net routing with Sigrity SI/PI | Closed. Borrow the order: placement, then planes, then critical nets, then the rest |
| **Siemens Xpedition** (AI design reuse) | Enterprise | Enterprise licence | No | No | Reuse of proven blocks, sketch routing | Closed. Borrow design-block reuse: proven sub-circuits with their placement and routing as templates |
| CELUS, Circuit Mind, ProtoFlow, JITX | Requirements → schematic (JITX: code → layout) | Mixed | Export to KiCad (most) | — | Front end, no routing (except JITX) | Fit phases 1–4 (architecture, BOM, schematic), not routing |

## Where the playbook stands

Strengths no tool above offers:
- **Model-agnostic process with human gates** at each phase. Commercial AI tools return a finished board; they do not tell you which decision a human must sign off.
- **Rules as data** (`placement_rules.csv`, `safety_rules.yaml`, net domains) and checks that must pass before the next step. Quilter's per-candidate reports are the closest commercial equivalent.
- **Safety and isolation** (mains, creepage bands, domains). None of the AI routers handles this; DeepPCB and Quilter leave it to the engineer.
- **`router/`'s gating discipline**: transactional rip-up, a net is dropped rather than left illegal, the board is saved only when DRC passes. The lessons in `router/NOTES.md` (export from the exact board, use the larger of two clearances) apply to every engine.

Weaknesses:
- **Completion.** `router/` can leave nets open on dense boards, and no comparable completion figures are published for it. The in-house router is unlikely to beat dedicated engines on ordinary boards.
- **Hardware.** The PathFinder router needs CUDA (cupy). Most users will not have it. The rip-up router and Freerouting run on the CPU.
- **No diff pairs, length matching or impedance** in `router/` or the gates.
- **Placement scripts not rebuilt.** Quilter, Flux and Allegro X AI all place parts; the playbook only checks placement.
- **EasyEDA** is only partly supported: `router/fab_drc.py` reads EasyEDA Pro DRC JSON for fab limits, but `pcbgate` and the router read KiCad boards only.

## Recommendations, in order

1. **Add an engine-neutral routing step** (`router/engines.md` + a small adapter per engine): input = a board plus the strip plan, output = a routed copy, then the same gates. Engines: Freerouting (default, CLI or its MCP tool), DeepPCB (KiCad plugin / upload), Quilter (when placement is also wanted), `router/` (dense fine-pitch, GPU). Record the engine and its settings in `VERSIONS.md`.
2. **Make Freerouting the documented default**, because it is the one engine that serves both KiCad (plugin / IPC) and EasyEDA (DSN/SES). Add a recipe: export DSN, run `java -jar freerouting.jar -de board.dsn -do board.ses -da --gui.enabled=false`, import SES, run gates. Do not add `-drc`: in version 2.5 it checks the board and does not route it.
3. **EasyEDA path for `pcbgate`**: read the EasyEDA Pro board through its API export (or the neutral board JSON from `daishuge/pcb-skill`, MIT) so the placement, domain and safety gates run on EasyEDA boards too. Use the stdlib Gerber/drill checks as the EDA-neutral final gate.
4. **Borrow Quilter's candidates idea**: run 2–3 engines or settings (`router/benchmark_boardrepo.py` already does strip-and-reroute benchmarking for one engine and can be extended to others), and let `pcbgate` write one comparison table (nets routed, vias, DRC by type, safety gate result). The human picks one. This keeps the sign-off gate and uses the market's best routers.
5. **Rebuild placement next**: it is the larger gap. Until then, document Quilter as the optional AI placement engine, with the playbook's placement gate checking its result.
6. **Add critical-net support**: generate `.kicad_dru` (diff pairs, length/time-domain tuning, widths) from the rule files for KiCad 10, and route critical nets by hand or with KiCadRoutingTools before the bulk router runs (the Allegro X AI order).
7. **Keep `router/` but make it optional**: mark it as the advanced, GPU-only engine (v1.2.1 added trace smoothing, fab DRC, pin swap and part nudging), and keep `PROTOCOL.md` as the protocol every engine follows.

## Sources

- Elecrow, "AI Tools for PCB Design: Which of the 10 Actually Fits Your Workflow in 2026" (25 Nov 2026): https://www.elecrow.com/blog/ai-tools-for-pcb-design.html.html
- Freerouting releases (v2.5.0, Oct 2026): https://github.com/freerouting/freerouting/releases
- DeepPCB, KiCad autorouter alternative: https://deeppcb.com/kicad-autorouter-alternative/
- Quilter, pricing guide 2026: https://www.quilter.ai/blog/generative-pcb-design-tool-pricing-in-2026-a-guide-to-saas-credits-and-subscriptions
- JLCPCB, "Claude Code PCB Design: Can It Build a Real Board in EasyEDA Pro?" (Nov 2026): https://jlcpcb.com/blog/claude-code-pcb-design
- KiCad 10.0.0 release: https://www.kicad.org/blog/2026/03/Version-10.0.0-Released/
- GridLess (KiCad forum, Nov 2026): https://forum.kicad.info/t/gridless-a-gridless-topor-style-autorouter-for-kicad-10/72497
- KiCadRoutingTools: https://github.com/atomic14/KiCadRoutingTools
- Flux AI Auto-Layout: https://www.flux.ai/docs/tutorials/copilot-use-cases/auto-layout
- Cadence Allegro X AI: https://www.businesswire.com/news/home/20230406005098/en
- Siemens Xpedition AI design reuse: https://atlaspcb.com/news/news-siemens-xpedition-ai-design-reuse-automation-2026
