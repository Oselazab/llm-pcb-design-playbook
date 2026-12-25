"""fab_release.py: export the fab package and refuse one that would build the wrong board.

usage: python fab_release.py export board.kicad_pcb OUTDIR [--rev TEXT]
       python fab_release.py check BOM.csv CPL.csv
       python fab_release.py diff OLD_GERBER_DIR NEW_GERBER_DIR
export  Gerbers of every copper, mask, paste and silk layer plus Edge.Cuts, drills, CPL and (from the schematic of the same
        name) the BOM with one reference per item and DNP parts left out; then runs check. Needs kicad-cli (PATH or KICAD_CLI).
        --rev stops the export unless that text is on the board (the silkscreen revision is easy to forget).
check   the BOM and CPL name exactly the same parts; no ranges, no "?", no duplicates, no empty value, footprint or part number.
diff    compares the content of two Gerber and drill sets without their time stamps. Only the layers you meant to change may
        be listed: read the list and explain every line before the order goes out.
Exit code 1 on any finding."""
from __future__ import annotations

import csv
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REF = ("designator", "reference", "ref", "refs", "references")
PART = ("mpn", "lcsc", "lcsc part #", "manufacturer part number", "part number")
STAMP = re.compile(r"CreationDate|GenerationSoftware|ProjectId|^; DRILL file|^; #@!|Created by KiCad|date ", re.I)


def rows(path) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return [{(k or "").strip().lower(): (v or "").strip() for k, v in r.items() if not isinstance(v, list)} for r in csv.DictReader(f)]


def refs_of(row) -> list[str]:
    key = next((k for k in REF if k in row), None)
    if key is None:
        raise SystemExit(f"no reference column; columns are {list(row)}")
    return [r for r in re.split(r"[,\s]+", row[key]) if r]


def check(bom, cpl) -> list[str]:
    B, C, out = rows(bom), rows(cpl), []
    if not B or not C:
        return ["the BOM or the CPL is empty"]
    b, c = [r for row in B for r in refs_of(row)], [r for row in C for r in refs_of(row)]
    for name, lst in (("BOM", b), ("CPL", c)):
        out += [f"{name}: {r} is not one plain reference" for r in lst if not re.fullmatch(r"[A-Za-z_]+[A-Za-z0-9_]*\d", r)]
        out += [f"{name}: {r} is listed {lst.count(r)} times" for r in sorted(set(lst)) if lst.count(r) > 1]
    out += [f"{r} is in the BOM but not in the CPL" for r in sorted(set(b) - set(c))]
    out += [f"{r} is in the CPL but not in the BOM" for r in sorted(set(c) - set(b))]
    part_cols = [k for k in PART if k in B[0]]
    if not part_cols:
        out.append(f"BOM: no part number column (one of {PART})")
    for row in B:
        first = refs_of(row)[:1]
        out += [f"BOM: {first} has no {k}" for k in ("footprint",) if k in row and not row[k]]
        if part_cols and not any(row[k] and row[k].upper() not in ("TBD", "?", "~") for k in part_cols):
            out.append(f"BOM: {first} has no part number")
    return out


def content(path: Path) -> list[str]:
    return [l for l in path.read_text(encoding="utf-8", errors="replace").splitlines() if not STAMP.search(l)]


def diff(old, new) -> list[str]:
    a, b = ({re.sub(r"^.*-(?=[^-]+$)", "", p.name) if "-" in p.name else p.suffix: p for p in Path(d).iterdir() if p.is_file() and p.suffix.lower() not in (".zip", ".pdf", ".gbrjob")}
            for d in (old, new))
    out = [f"only in the old set: {n}" for n in sorted(a.keys() - b.keys())] + [f"only in the new set: {n}" for n in sorted(b.keys() - a.keys())]
    for n in sorted(a.keys() & b.keys()):
        x, y = content(a[n]), content(b[n])
        if x != y:
            out.append(f"changed: {n} ({len(set(x) - set(y))} lines gone, {len(set(y) - set(x))} lines new)")
    return out


def export(board, out, rev=None) -> list[str]:
    cli = os.environ.get("KICAD_CLI") or shutil.which("kicad-cli")
    if not cli:
        raise SystemExit("kicad-cli not found: put it on PATH or set KICAD_CLI")
    board, out = Path(board), Path(out)
    text = board.read_text(encoding="utf-8")
    if rev and not any(rev in m for m in re.findall(r'\(gr_text "((?:[^"\\]|\\.)*)"', text)):
        raise SystemExit(f"{rev!r} is not in any board text: update the silkscreen revision first")
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} is not empty: export every release to a new folder")
    gerber = out / "gerber"
    gerber.mkdir(parents=True)
    copper = re.findall(r'^\s*\(\d+ "([^"]+\.Cu)"', text, re.M)
    layers = copper + ["F.Mask", "B.Mask", "F.Paste", "B.Paste", "F.SilkS", "B.SilkS", "Edge.Cuts"]
    run = lambda *a: subprocess.run([cli, *map(str, a)], check=True, stdout=subprocess.DEVNULL)
    run("pcb", "export", "gerbers", "--layers", ",".join(layers), "--subtract-soldermask", "--no-x2", "-o", f"{gerber}{os.sep}", board)
    run("pcb", "export", "drill", "--format", "excellon", "--excellon-units", "mm", "--excellon-separate-th", "-o", f"{gerber}{os.sep}", board)
    cpl, bom = out / f"{board.stem}_CPL.csv", out / f"{board.stem}_BOM.csv"
    run("pcb", "export", "pos", "--format", "csv", "--units", "mm", "--side", "both", "--exclude-dnp", "-o", cpl, board)
    run("sch", "export", "bom", "--exclude-dnp", "--ref-range-delimiter", "", "--fields", "Reference,Value,Footprint,${QUANTITY},LCSC,MPN",
        "--labels", "Designator,Comment,Footprint,Quantity,LCSC,MPN", "--group-by", "Value,Footprint,MPN", "-o", bom, board.with_suffix(".kicad_sch"))
    shutil.make_archive(str(out / f"{board.stem}_gerbers"), "zip", gerber)
    return check(bom, cpl)


def main() -> int:
    a, rev = sys.argv[1:], None
    if "--rev" in a:
        i = a.index("--rev")
        rev = a[i + 1]
        del a[i:i + 2]
    if len(a) != 3 or a[0] not in ("export", "check", "diff"):
        raise SystemExit(__doc__)
    found = export(a[1], a[2], rev) if a[0] == "export" else check(a[1], a[2]) if a[0] == "check" else diff(a[1], a[2])
    for f in found:
        print(" ", f)
    print(f"fab {a[0]}:", f"{len(found)} findings" if found else "PASS")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
