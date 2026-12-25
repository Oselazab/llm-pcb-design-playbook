"""rename_refs.py: rename reference designators in the schematic, board and rule files in one step.

usage: python rename_refs.py plan  board.kicad_pcb map.csv [--keep U1,J1]
       python rename_refs.py apply map.csv OUT_DIR file.kicad_sch ... board.kicad_pcb rules.kicad_dru
plan   writes an old,new map: letters by part type, fitted parts first, then top to bottom in 10 mm bands, left to right.
       Edit the CSV before use. --keep leaves those references alone.
apply  writes renamed copies to OUT_DIR and never touches the inputs. It stops when two parts would share a reference, when a
       mapped part is missing, or when a rule file selects parts with a wildcard or by a reference it cannot place.
Give apply ALL sheets, the board and the rule file together. Then run ERC and DRC with schematic parity: automatic net names
(Net-(R1-Pad1)) follow the reference, and KiCad may pick another pin for them, which "Update PCB from Schematic" settles."""
from __future__ import annotations

import csv
import re
import sys
from pathlib import Path

REF = re.compile(r'(\(property "Reference" "|\(fp_text reference "|\(reference ")([^"]+)(")')
AUTO_NET = re.compile(r'("(?:[^"]*/)?(?:unconnected-|Net-)\()([A-Za-z_]+[A-Za-z0-9_]*)(-)')
RULE = re.compile(r"((?:memberOfFootprint|intersectsCourtyard|intersectsFrontCourtyard|intersectsBackCourtyard|insideCourtyard"
                  r"|insideFrontCourtyard|insideBackCourtyard|memberOf)\(\s*'|\.Reference\s*[!=]=\s*'|(?:unconnected-|Net-)\()([^'\-)]+)")
KEEP_PREFIX = ("FID", "MH", "TP", "PS", "RV", "SW", "FB", "RN", "JP", "BT", "LS")


def prefix(ref: str) -> str:
    return next((p for p in KEEP_PREFIX if re.match(p + r"(\d|_|$)", ref)), ref[0])


def footprints(text: str) -> list[dict]:
    out = []
    for block in re.split(r"\n(?:\t|  )(?=\()", text):
        if not block.startswith("(footprint "):
            continue
        ref, at = REF.search(block), re.search(r"\(at ([-\d.]+) ([-\d.]+)", block)
        if ref and at:
            attr = re.search(r"\(attr ([^)]*)\)", block)
            out.append(dict(ref=ref.group(2), x=float(at.group(1)), y=float(at.group(2)), dnp=bool(attr and "dnp" in attr.group(1).split())))
    return out


def plan(parts: list[dict], keep=()) -> dict[str, str]:
    mapping = {r: r for r in keep}
    missing = set(keep) - {p["ref"] for p in parts}
    if missing:
        raise SystemExit(f"--keep names parts that are not on the board: {sorted(missing)}")
    used, count = set(keep), {}
    for p in sorted(parts, key=lambda p: (p["dnp"], p["y"] // 10, round(p["x"], 1), p["ref"])):
        if p["ref"] in mapping:
            continue
        letters = prefix(p["ref"])
        n = count.get(letters, 0) + 1
        while f"{letters}{n}" in used:
            n += 1
        count[letters] = n
        mapping[p["ref"]] = f"{letters}{n}"
    return mapping


def check(mapping: dict[str, str], refs: set[str]) -> None:
    new = [mapping.get(r, r) for r in refs]
    twice = sorted({r for r in new if new.count(r) > 1})
    if twice:
        raise SystemExit(f"these references would be used twice: {twice}")
    missing = sorted(set(mapping) - refs)
    if missing:
        raise SystemExit(f"in the map but not in the files: {missing}")


def rename(text: str, kind: str, mapping: dict[str, str], refs: set[str]) -> str:
    sub = lambda m: m.group(1) + mapping.get(m.group(2), m.group(2)) + (m.group(3) if m.lastindex > 2 else "")
    if kind == ".kicad_dru":
        odd = sorted({m.group(2) for m in RULE.finditer(text) if m.group(2) not in refs and not m.group(1).startswith("memberOf(")})
        if odd:
            raise SystemExit(f"the rule file selects parts this script cannot place (wildcard, ${{...}} or unknown): {odd}. Write them out first")
        return RULE.sub(sub, text)
    text = REF.sub(sub, text)
    return AUTO_NET.sub(sub, text) if kind == ".kicad_pcb" else text


def apply(mapping: dict[str, str], out: Path, files: list[Path]) -> None:
    texts = {f: f.read_bytes().decode("utf-8") for f in files}
    other = [f.name for f in files if f.suffix not in (".kicad_sch", ".kicad_pcb", ".kicad_dru")]
    if other:
        raise SystemExit(f"not a schematic, board or rule file: {other}")
    if any((out / f.name).resolve() == f.resolve() for f in files) or len({f.name for f in files}) < len(files):
        raise SystemExit("OUT_DIR must be another folder, and file names must differ")
    refs = {m.group(2) for f, t in texts.items() if f.suffix != ".kicad_dru" for m in REF.finditer(t)
            if not m.group(2).startswith("#") and re.search(r"\d", m.group(2))}
    check(mapping, refs)
    done = {f: rename(t, f.suffix, mapping, refs) for f, t in texts.items()}      # all or nothing: write only when every file passed
    out.mkdir(parents=True, exist_ok=True)
    for f, t in done.items():
        (out / f.name).write_bytes(t.encode("utf-8"))


def main() -> int:
    argv = sys.argv[1:]
    if len(argv) >= 3 and argv[0] == "plan":
        keep = argv[argv.index("--keep") + 1].split(",") if "--keep" in argv else []
        mapping = plan(footprints(Path(argv[1]).read_text(encoding="utf-8")), keep)
        with open(argv[2], "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows([("old", "new"), *mapping.items()])
    elif len(argv) >= 4 and argv[0] == "apply":
        rows = list(csv.DictReader(open(argv[1], encoding="utf-8-sig")))
        mapping = {r["old"]: r["new"] for r in rows}
        if len(mapping) < len(rows):
            raise SystemExit("the map lists an old reference twice")
        apply(mapping, Path(argv[2]), [Path(a) for a in argv[3:]])
    else:
        raise SystemExit(__doc__)
    print(argv[0], len(mapping), "references,", sum(a != b for a, b in mapping.items()), "renamed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
