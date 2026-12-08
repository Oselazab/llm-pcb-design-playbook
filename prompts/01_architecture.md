# Prompt: phase 1, architecture and part selection

Inputs: `requirements.yaml`, `plan.md`.
Outputs: `architecture.md` (block diagram as a list or Mermaid, zones, interfaces per edge), `bom_prelim.csv` (columns of `templates/bom.csv`, Status `Unverified` allowed), `options_sheet.md` (from `templates/options_sheet.md`).

Task:
1. Split the board into functional blocks in signal-flow order. Give each block a domain (from `requirements.yaml` safety section) and a main part class.
2. Where a real choice exists (module vs discrete, MCU family, isolation method, connector type), write an options row: what it is, cost, risk, what it rules out. Mark one as recommended and say why in one sentence.
3. Check every option against every hard rule. An option that breaks one is removed, not offered.
4. Preliminary BOM: one row per part class with a candidate MPN only if you opened a page for it this session; else `NOT SELECTED`.

Report: blocks, the number of option rows, any hard rule that constrained a choice.
Gate: the client signs the options sheet.
