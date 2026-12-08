# Prompt: verify BOM lines (model-agnostic)

Source of truth for WHAT is on the board: `<BOM file>`. Do not change the design. Verify and complete the data for your assigned lines: `<line range>`.

Rules:
1. Every value you output (MPN, manufacturer, package, each key rating, certification file, price, stock) must come from a page you opened in this session: a manufacturer product page or datasheet, or a distributor page. Record the URL for each line.
2. If no page you opened confirms a value, write `UNVERIFIED` in that field and give the reason in Notes. Never fill a value from memory. Never copy a value from the BOM without re-confirming it on a page.
3. Where the BOM says "MPN TBD" or gives only a class, select ONE exact orderable MPN that meets the rating, and only if you can verify it on a page. Otherwise write MPN = `NOT SELECTED` and explain why.
4. Generic passives: one row per group, giving value, tolerance, voltage, dielectric and size. MPN = `Generic (any basic part of this value/rating/size)`. Status = `Generic - estimate`.
5. Prices: 1-piece price in USD, with the distributor and the date you saw it. If the page shows another currency, record the original and the conversion rate you used. If no price is visible, write `UNVERIFIED`.
6. Backup part: verify that it exists and check its main ratings the same way, or write `UNVERIFIED`.
7. Search only with generic part numbers. Never put project or client details into a web search.
8. If a site blocks you, list the part and the URL under "BLOCKED". Do not guess. The human will save those datasheets.

Output: a UTF-8 CSV with every field double-quoted and exactly these columns:
`Item,RefDes,Qty,Block,Function,Manufacturer,MPN,Package,Key ratings (verified),Certification,Build tag,Unit price USD (1 pc),Price source,Price date,Stock / lifecycle,Datasheet or product URL,Backup manufacturer,Backup MPN,Backup key ratings,Backup URL,Backup footprint,Status,Notes`

Status is one of: `Verified`, `Partly verified`, `Unverified`, `Generic - estimate`, `Not fitted (DNP)`, `Mechanical`.

Report:
- the number of rows written;
- how many rows are Verified, Partly verified and Unverified;
- every line where the verified data contradicts the BOM (wrong rating, wrong package, part does not exist, EOL), with its source.
