"""specctra.py: the text side of the Freerouting hand-over. No KiCad and no Java needed, so it can be tested alone.

prepare_dsn()  marks the nets Freerouting must leave alone, and adds the keepouts that KiCad's own DSN export leaves out.
read_ses()     turns a Freerouting session into the {"tracks", "vias"} format every router here writes, so the same gate and
               the same write-back judge both engines."""
from __future__ import annotations

import re

KEEP = "playbook_keep_"          # net classes with this prefix are not routed
VIA_SIZE = re.compile(r"_(\d+(?:\.\d+)?):(\d+(?:\.\d+)?)_um")
UNIT_MM = {"um": 0.001, "mm": 1.0, "mil": 0.0254, "inch": 25.4, "cm": 10.0}
TOKEN = re.compile(r'"([^"]*)"|([()])|([^\s()"]+)')


def _tokens(text: str, start: int = 0):
    """(kind, value, begin, end); kind is "(" , ")" or "a". A quote inside `(string_quote ")` is an atom, not a string."""
    text_from = text.find("(string_quote", start)
    skip = (text_from, text.find(")", text_from) + 1) if text_from >= 0 else (-1, -1)
    pos = start
    while True:
        m = TOKEN.search(text, pos)
        if not m:
            return
        if skip[0] <= m.start() < skip[1]:
            pos = skip[1]
            continue
        pos = m.end()
        yield (m[2] or "a"), (m[1] if m[1] is not None else m[3]), m.start(), m.end()


def parse(text: str, start: int = 0) -> list:
    """The first s-expression at or after `start`, as nested lists of strings."""
    stack: list[list] = [[]]
    for kind, value, _, _ in _tokens(text, start):
        if kind == "(":
            stack.append([])
        elif kind == ")":
            done = stack.pop()
            stack[-1].append(done)
            if len(stack) == 1:
                return done
        elif len(stack) > 1:
            stack[-1].append(value)
    raise ValueError("unbalanced brackets in the Specctra file")


def _find(node: list, name: str) -> list[list]:
    return [c for c in node if isinstance(c, list) and c and c[0] == name]


def _quote(name: str) -> str:
    return f'"{name}"'


def _span(text: str, start: int) -> int:
    """End of the bracket that opens at `start`."""
    depth = 0
    for kind, _, _, end in _tokens(text, start):
        depth += (kind == "(") - (kind == ")")
        if not depth:
            return end
    raise ValueError("unbalanced brackets in the Specctra file")


def _classes(text: str) -> list[tuple[int, int]]:
    return [(m.start(), _span(text, m.start())) for m in re.finditer(r"^[ \t]*\(class\s", text, re.M)]


def _dump(node) -> str:
    if isinstance(node, str):
        return node if re.fullmatch(r"-?[\w.:/]+", node) else _quote(node)
    return "(" + " ".join(map(_dump, node)) + ")"


def _add_via(text: str, d: float, drill: float) -> tuple[str, str]:
    """A through via of this size in the library, named the way KiCad names them, and alone in the via list: Freerouting takes
    any via of that list, whatever the net class says."""
    layers = [n[1] for n in _find(_find(parse(text), "structure")[0], "layer")]
    name = f"Via[0-{len(layers) - 1}]_{d * 1000:g}:{drill * 1000:g}_um"
    at = re.search(r"^[ \t]*\(via\s", text, re.M)
    if not at:
        raise ValueError("no via list in the DSN file")
    text = f"{text[:at.start()]}    (via {_quote(name)}){text[_span(text, at.start()):]}"
    if f"(padstack {_quote(name)}" not in text:
        shapes = " ".join(f"(shape (circle {_quote(l)} {d * 1000:g}))" for l in layers)
        end = _span(text, re.search(r"^[ \t]*\(library", text, re.M).start())
        text = text[:end - 1] + f"  (padstack {_quote(name)} {shapes} (attach off))\n  )" + text[end:]
    return text, name


def prepare_dsn(text: str, route_nets: dict[str, tuple[float, float]], keepouts: list[dict],
                layer_names: dict[str, str] | None = None, via: tuple[float, float] | None = None) -> tuple[str, list[str]]:
    """route_nets: net -> (width, clearance) in mm, from the plan. Every other net moves to a class Freerouting is told to
    ignore, with its clearance unchanged. keepouts: [{"layers", "outline" in mm}]; layer_names: standard name -> DSN name.
    via: (diameter, drill) in mm of the only via it may use, instead of the vias of the net classes.
    Returns the new text and the names of the classes to ignore."""
    ignore, out, last, count = [], [], 0, 0
    if via:
        text, via_name = _add_via(text, *via)
    for start, end in _classes(text):
        node = parse(text, start)
        nets, body = [n for n in node[2:] if isinstance(n, str) and n], [n for n in node[2:] if isinstance(n, list)]
        circuit = f"(circuit (use_via {_quote(via_name)}))" if via else " ".join(_dump(n) for n in body if n[0] == "circuit")
        rule = " ".join(_dump(n) for n in body if n[0] == "rule")
        groups: dict = {}
        for n in nets:
            groups.setdefault(route_nets.get(n), []).append(n)
        out.append(text[last:start])
        for size, members in groups.items():
            if size is None:
                name, rest = f"{KEEP}{count}", f"{circuit} {rule}"
                ignore.append(name)
            else:
                name = f"playbook_route_{count}"
                rest = f"{circuit} (rule (width {size[0] * 1000:.1f}) (clearance {size[1] * 1000:.1f}))"
            count += 1
            out.append(f"    (class {name} {' '.join(map(_quote, members))} {rest})\n")
        last = end
    text = "".join(out) + text[last:]
    names, lines = layer_names or {}, []
    for k in keepouts:
        if len(k["outline"]) < 3:
            continue
        pts = "  ".join(f"{x * 1000:.1f} {-y * 1000:.1f}" for x, y in k["outline"] + k["outline"][:1])
        lines += [f'    (keepout "" (polygon {_quote(names.get(layer, layer))} 0  {pts}))\n' for layer in k["layers"]]
    at = re.search(r"^[ \t]*\(via\s", text, re.M)
    if lines and not at:
        raise ValueError("no via list in the DSN file")
    return (text[:at.start()] + "".join(lines) + text[at.start():] if lines else text), ignore


def read_ses(text: str, nets: set[str], layer_names: dict[str, str] | None = None, clean=lambda n: n) -> dict:
    """{"tracks", "vias"} in mm for the nets in `nets`. layer_names: name used in the session -> standard name."""
    names, tracks, vias = layer_names or {}, [], []
    routes = _find(parse(text), "routes")[0]
    res = _find(routes, "resolution")[0]
    scale = UNIT_MM[res[1]] / float(res[2])
    mm = lambda x, y: [round(float(x) * scale, 5), round(-float(y) * scale, 5) + 0.0]
    for net in (n for block in _find(routes, "network_out") for n in _find(block, "net")):
        name = clean(net[1])
        if name not in nets:
            continue
        for path in (p for wire in _find(net, "wire") for p in _find(wire, "path")):
            pts = [mm(x, y) for x, y in zip(path[3::2], path[4::2])]
            tracks += [dict(net=name, layer=names.get(path[1], path[1]), a=a, b=b, w=round(float(path[2]) * scale, 5))
                       for a, b in zip(pts, pts[1:]) if a != b]
        for via in _find(net, "via"):
            size = VIA_SIZE.search(via[1])
            if not size:
                raise ValueError(f"via type without a size in its name: {via[1]}")
            vias.append(dict(net=name, at=mm(via[2], via[3]), d=float(size[1]) / 1000, drill=float(size[2]) / 1000))
    return dict(tracks=tracks, vias=vias)
