"""convert_layers.py: rebuild a board on another layer stack (for example 4 to 6 copper layers) as a text edit.

usage: python convert_layers.py in.kicad_pcb spec.json out.kicad_pcb
spec.json (templates/convert_4_to_6.json is a worked example):
  rename        {"In2.Cu": "In4.Cu"}   copper items (tracks, zones, fills) that move to another layer
  copper        the new board's copper layers, top to bottom
  copper_ids    KiCad layer numbers for the inner layers that are new ({"In3.Cu": 8, ...}; KiCad 9 and later: In<n> = 2n + 2)
  stackup       list of {name, type, thickness, material?, epsilon_r?, loss_tangent?} between F.Mask and B.Mask, from the
                fab's published stackup
Items that listed every old copper layer (mains and domain keepouts) list every new one, so barriers stay whole.
Run KiCad DRC before and after: with only the layer count changed, the reports must match."""
import json
import re
import sys
from pathlib import Path


def q(names) -> str:
    return " ".join(f'"{n}"' for n in names)


def block_end(s: str, start: int) -> int:
    """Index just past the s-expression that opens at `start` (quoted strings are skipped)."""
    depth, i, quoted = 0, start, False
    while i < len(s):
        c = s[i]
        if quoted:
            i += c == "\\"
            quoted = c != '"'
        elif c == '"':
            quoted = True
        elif c in "()":
            depth += 1 if c == "(" else -1
            if depth == 0:
                return i + 1
        i += 1
    raise SystemExit("unbalanced parentheses")


def stackup_text(layers) -> str:
    out, core = "", 0
    for l in layers:
        name = l.get("name")
        if not name:
            core += 1
            name = f"dielectric {core}"
        out += f'\t\t\t(layer "{name}"\n\t\t\t\t(type "{l["type"]}")\n\t\t\t\t(thickness {l["thickness"]})\n'
        if "material" in l:
            out += f'\t\t\t\t(material "{l["material"]}")\n'
        out += "".join(f"\t\t\t\t({k} {l[k]})\n" for k in ("epsilon_r", "loss_tangent") if k in l) + "\t\t\t)\n"
    return out


def convert(s: str, spec: dict):
    s = s.replace("\r\n", "\n")
    ls = s.index("\t(layers\n")
    le = block_end(s, ls + 1)
    table = s[ls:le]
    old = re.findall(r'\(\d+ "([^"]+\.Cu)"', table)
    old.sort(key=lambda n: (n == "B.Cu", n != "F.Cu", n))
    new = list(spec["copper"])
    bad = [v for v in list(spec["rename"].values()) if v not in new]
    if bad or set(old) - set(new) - set(spec["rename"]):
        raise SystemExit(f"spec does not place every old copper layer: old {old}, new {new}, rename {spec['rename']}")
    added = [n for n in new if n not in old]
    last_inner = [n for n in old if n in new and n not in ("F.Cu", "B.Cu")][-1]
    rows = "".join(f'\t\t({spec["copper_ids"][n]} "{n}" signal)\n' for n in added)
    m = re.search(rf'\t\t\(\d+ "{re.escape(last_inner)}" \w+[^\n]*\n', table)
    table = table[:m.end()] + rows + table[m.end():]
    ss = s.index("\t\t(stackup\n", le)
    se = block_end(s, ss + 2)
    stack = s[ss:se]
    a, b = stack.index('\t\t\t(layer "F.Cu"'), stack.index('\t\t\t(layer "B.Mask"')
    stack = stack[:a] + stackup_text(spec["stackup"]) + stack[b:]
    rest = s[se:]
    n_keep = 0

    def every(m):
        nonlocal n_keep
        names = re.findall(r'"([^"]+)"', m.group(1))
        cu = [n for n in names if n.endswith(".Cu") and "*" not in n and "&" not in n]
        if set(cu) != set(old):
            return "(layers " + q(spec["rename"].get(n, n) for n in names) + ")"
        n_keep += 1
        return "(layers " + q(cu + [n for n in new if n not in cu] + [n for n in names if n not in cu]) + ")"

    rest = re.sub(r'\(layers ((?:"[^"]+" ?)+)\)', every, rest)
    moved = 0
    for src, dst in spec["rename"].items():
        moved += rest.count(f'(layer "{src}")')
        rest = rest.replace(f'(layer "{src}")', f'(layer "\0{dst}")')       # marker: chained renames cannot collide
    rest = rest.replace('(layer "\0', '(layer "')
    return s[:ls] + table + s[le:ss] + stack + rest, dict(moved=moved, all_layer_items=n_keep, added=added)


def main() -> None:
    src, spec, dst = (Path(a) for a in sys.argv[1:4])
    if src.resolve() == dst.resolve():
        raise SystemExit("write to a new file: the input board is the only way back")
    text, info = convert(src.read_text(encoding="utf-8"), json.loads(spec.read_text(encoding="utf-8")))
    with open(dst, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    print("converted", info)


if __name__ == "__main__":
    main()
