"""Read footprints, pads and nets from a .kicad_pcb file (KiCad 6 to 10 format).

Only what the gates need: reference, value, position, side, properties, pads
with board-absolute positions and net names, and the board outline box.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

from . import sexp


@dataclass
class Pad:
    number: str
    x: float
    y: float
    net: str
    w: float
    h: float


@dataclass
class Footprint:
    ref: str
    value: str
    lib_id: str
    x: float
    y: float
    rot: float
    layer: str
    properties: dict = field(default_factory=dict)
    attrs: list = field(default_factory=list)
    pads: list = field(default_factory=list)

    @property
    def dnp(self) -> bool:
        return "dnp" in self.attrs or self.properties.get("DNP", "").lower() in ("1", "yes", "true", "dnp")

    def pads_named(self, numbers) -> list:
        wanted = {str(n) for n in numbers}
        return [p for p in self.pads if p.number in wanted]


def rotate(x: float, y: float, deg: float):
    """KiCad angles are counter-clockwise on screen, with y pointing down."""
    a = math.radians(deg)
    return x * math.cos(a) + y * math.sin(a), -x * math.sin(a) + y * math.cos(a)


def _at(node):
    at = sexp.child(node, "at")
    if at is None:
        return 0.0, 0.0, 0.0
    x, y = float(at[1]), float(at[2])
    rot = float(at[3]) if len(at) > 3 and _is_num(at[3]) else 0.0
    return x, y, rot


def _is_num(s) -> bool:
    try:
        float(s)
        return True
    except (TypeError, ValueError):
        return False


def _net_name(pad_node, net_by_code):
    net = sexp.child(pad_node, "net")
    if net is None:
        return ""
    if len(net) >= 3:
        return str(net[2])
    if len(net) == 2:  # KiCad 10 may write (net "name") only
        v = net[1]
        return net_by_code.get(v, str(v)) if not isinstance(v, sexp.Str) else str(v)
    return ""


def load(path: str | Path) -> "Board":
    tree = sexp.parse(Path(path).read_text(encoding="utf-8"))
    if sexp.head(tree) != "kicad_pcb":
        raise ValueError(f"{path}: not a kicad_pcb file")
    net_by_code = {}
    for n in sexp.children(tree, "net"):
        if len(n) >= 3:
            net_by_code[n[1]] = str(n[2])
    fps = []
    for fpn in sexp.children(tree, "footprint") + sexp.children(tree, "module"):
        fx, fy, frot = _at(fpn)
        layer = str(sexp.child(fpn, "layer")[1]) if sexp.child(fpn, "layer") else "F.Cu"
        props = {}
        for p in sexp.children(fpn, "property"):
            if len(p) >= 3:
                props[str(p[1])] = str(p[2])
        for t in sexp.children(fpn, "fp_text"):  # KiCad 6/7
            if len(t) >= 3 and t[1] in ("reference", "value"):
                props.setdefault("Reference" if t[1] == "reference" else "Value", str(t[2]))
        attr = sexp.child(fpn, "attr")
        attrs = [str(a) for a in attr[1:]] if attr else []
        pads = []
        for pn in sexp.children(fpn, "pad"):
            px, py, _ = _at(pn)
            dx, dy = rotate(px, py, frot)
            size = sexp.child(pn, "size")
            w, h = (float(size[1]), float(size[2])) if size else (0.0, 0.0)
            pads.append(Pad(str(pn[1]), round(fx + dx, 4), round(fy + dy, 4), _net_name(pn, net_by_code), w, h))
        fps.append(Footprint(
            ref=props.get("Reference", "?"), value=props.get("Value", ""), lib_id=str(fpn[1]),
            x=fx, y=fy, rot=frot, layer=layer, properties=props, attrs=attrs, pads=pads))
    return Board(path=str(path), footprints=fps, outline=_outline(tree))


def _outline(tree):
    xs, ys = [], []
    for kind in ("gr_line", "gr_rect", "gr_arc", "gr_poly"):
        for g in sexp.children(tree, kind):
            layer = sexp.child(g, "layer")
            if not layer or str(layer[1]) != "Edge.Cuts":
                continue
            for key in ("start", "end", "mid"):
                pt = sexp.child(g, key)
                if pt:
                    xs.append(float(pt[1])); ys.append(float(pt[2]))
            pts = sexp.child(g, "pts")
            if pts:
                for xy in sexp.children(pts, "xy"):
                    xs.append(float(xy[1])); ys.append(float(xy[2]))
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


@dataclass
class Board:
    path: str
    footprints: list
    outline: tuple | None

    def by_ref(self) -> dict:
        return {f.ref: f for f in self.footprints}


def pad_distance(a: Pad, b: Pad) -> float:
    """Centre-to-centre distance in mm. The rules table limits use this measure."""
    return math.hypot(a.x - b.x, a.y - b.y)
