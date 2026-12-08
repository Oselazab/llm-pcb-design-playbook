# Prompt: phase 5, schematic review pass

Inputs: the schematic, datasheets, vendor design checklists, `pinmap_verified.csv`, `REVISION_LOG.md`.
Outputs: `review_R<n>.md` (from `templates/review_report_template.md`), updated `REVISION_LOG.md` and `pinmap_verified.csv`.

Task, deterministic part (scripts):
1. Parse symbols and pads. Flood-fill every net out from each domain's ground and supply, stopping at barrier parts. Any net reached from two domains is a finding.
2. Compare symbol pin count with footprint pad count for every part.

Task, judgment part (one IC at a time):
3. For each IC, open its datasheet pin table and the vendor checklist. Check every pin: function, the net it is on, required external parts and their values.
4. Look specifically for the errors ERC cannot see: diode or TVS polarity, a regulator pin tied wrong, a transformer or module with the wrong pin count, a symbol using another package's pin numbers, a swapped SOT-23 pinout.
5. Severity: CRITICAL (will not work or is unsafe), SHOULD, INFO. Every finding cites the datasheet page.

Do not change the schematic in this pass. Report the findings; the owner decides which fixes to apply.
