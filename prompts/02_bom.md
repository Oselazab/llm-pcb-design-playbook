# Prompt: phase 2, BOM optimisation

Inputs: `requirements.yaml`, signed `options_sheet.md`, `bom_prelim.csv` or the latest `bom_rev<X>.csv`, datasheets in `datasheets/`.
Outputs: `bom_rev<next>.csv` (columns of `templates/bom.csv`), `bom_optimisation_rev<next>.md`.

Task:
1. For each line check rating against the worst case in the requirements: voltage (including surge and mains peak), current, power, temperature, isolation.
2. Look for parts made redundant by another part (for example filtering already inside a certified power module) and parts too slow or too small for their job (for example a multiplexed ADC for several AC channels).
3. Check stock. A zero-stock line gets an in-stock alternate with the same footprint, or a footprint change noted.
4. Every change goes in the optimisation note: line, before, after, why, source.
5. Then split the BOM into batches of about 20 lines and run `02b_bom_verification.md` on each batch.
6. Collect every `BLOCKED` datasheet from the batches into one list for the owner to download in one go into `datasheets/`.

Report: lines changed, lines still `UNVERIFIED` or `NOT SELECTED`, the BLOCKED list.
Gate: the client approves the BOM (fitted and DNP blocks, alternates).
