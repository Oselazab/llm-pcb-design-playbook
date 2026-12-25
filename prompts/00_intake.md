# Prompt: phase 0, intake and requirements

Inputs: every document in `<inputs folder>` (brief or job post, specification, NDA or contract, concept images, chat exports).
Outputs: `requirements.yaml` (from `templates/requirements.yaml`) and `plan.md` (from `templates/plan.md`).

Task:
1. Read every input in full. List each in `plan.md` under "Inputs read" with its version or date.
2. Fill `requirements.yaml`. Every hard rule quotes the sentence it came from and names the document.
3. Read the documents against each other. Every place where two documents disagree (part family, isolation method, interfaces, deliverables, price, dates) becomes a row in `contradictions` with status `open`.
4. Look for hidden conflicts: a module or reference design that brings a part a hard rule forbids (for example a connector type the client excluded), a voltage the brief forgets, a certification implied but not paid for.
5. Do not resolve a contradiction yourself. Draft the questions for the client in `plan.md` under "Watch-outs".

Report: the number of hard rules, the number of open contradictions, and the questions that block phase 1.
Gate: the client confirms scope, hard rules, deliverables and price. Stop here until the owner says they have.
