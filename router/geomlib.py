"""geomlib.py: shared geometry model for the finishing passes (stitch, gap close, relax, re-route, audit).

Reads the JSON written by export_geom_pcbnew.py and the net classes of the .kicad_pro next to the board, and answers one
question exactly (shapely, not a raster): is this copper legal on these layers?
Clearance between two items is max(own class, other class, pad override) + margin, as in check_clearance.py."""
from __future__ import annotations

import fnmatch
import json
import re
from dataclasses import dataclass
from pathlib import Path

from shapely.geometry import LineString, Point, Polygon
from shapely.strtree import STRtree

from rcfg import CFG  # board-specific constants: config.yaml

FIN = dict(CFG.get("finish") or {})
LAYERS = list(CFG["board"]["copper_layers"])
SIGNAL_LAYERS = list(CFG["board"]["route_layers"])
BASE = float(CFG["clearance"]["base_mm"])
KEEPOUT = None  # "net" of a keepout: foreign to every net


def poly(points, holes=()):
    p = Polygon(points, holes)
    return p if p.is_valid else p.buffer(0)


def net_in(description: str) -> str | None:
    """Net name out of a KiCad DRC item description ("Pad 3 [NET] of U1 on F.Cu")."""
    m = re.search(r"\[(.*?)\]", description)
    return m.group(1) if m else None


def std_layers(description: str, geom: dict) -> str:
    """A DRC item description with the board's own layer names replaced by the standard ones (F.Cu, ...)."""
    for user, std in geom.get("layer_names", {}).items():
        if user != std:
            description = re.sub(rf"(?<= on ){re.escape(user)}(?=,| |$)", lambda _: std, description)
    return description


@dataclass(eq=False)
class Item:
    geom: object
    net: str | None
    layers: frozenset
    kind: str            # pad | track | via | keepout | viakeepout
    clr: float = 0.0     # local clearance override, mm
    hole: object = None  # drilled hole polygon


class NetClasses:
    def __init__(self, pro: dict):
        ns = pro["net_settings"]
        self.by_name = {c["name"]: c for c in ns["classes"]}
        self.patterns = ns.get("netclass_patterns") or []
        self._cache: dict[str, dict] = {}

    def of(self, net: str) -> dict:
        if net not in self._cache:
            name = next((p["netclass"] for p in self.patterns if fnmatch.fnmatchcase(net, p["pattern"])), "Default")
            self._cache[net] = self.by_name.get(name) or self.by_name["Default"]
        return self._cache[net]

    def clr(self, net: str | None) -> float:
        return max(BASE, self.of(net).get("clearance") or 0.0) if net else BASE

    def width(self, net: str) -> float:
        return self.of(net).get("track_width") or BASE


class Geo:
    """The board's copper as shapely items with a spatial index; copper can be added and removed while a pass runs."""

    def __init__(self, geom: dict, pro: dict, margin: float | None = None):
        self.g, self.cls = geom, NetClasses(pro)
        self.margin = float(FIN.get("margin_mm", 0.01)) if margin is None else margin
        self.hole_clr = float(FIN.get("hole_clearance_mm", 0.2))
        self.hole_gap = float(FIN.get("hole_to_hole_mm", 0.25))
        self.vip = via_in_pad()
        self.items: list[Item] = []
        allcu, prefix = frozenset(LAYERS), CFG["domains"]["area_prefix"]
        for p in geom["pads"]:
            sides = allcu if p["drill"] else frozenset(["F.Cu" if p["side"] == "top" else "B.Cu"])
            shape = poly(p["poly"]) if len(p["poly"]) > 2 else Point(p["at"]).buffer(max(0.3, (p["drill"] or 0) / 2))
            hole = Point(p["at"]).buffer(p["drill"] / 2) if p["drill"] else None
            self.items.append(Item(shape, p["net"] or "", sides, "pad", float(p.get("clr") or 0.0), hole))
        for t in geom["tracks"]:
            self.items.append(self.track_item(t["net"], t["layer"], t["w"], t["pts"]))
        for v in geom["vias"]:
            self.items.append(self.via_item(v["net"], v["at"], v["d"], v["drill"]))
        for k in geom["keepouts"]:
            if (k.get("name") or "").startswith(prefix) or len(k.get("outline") or []) < 3:
                continue
            kind = "viakeepout" if str(k.get("rule")) == "False" else "keepout"  # tracks allowed: still no new vias
            self.items.append(Item(poly(k["outline"]), KEEPOUT, frozenset(k["layers"] or LAYERS) & allcu, kind))
        self._max_clr = max([self.cls.clr(i.net) for i in self.items] + [i.clr for i in self.items] + [BASE])
        self._dirty = True

    @staticmethod
    def track_item(net, layer, w, pts) -> Item:
        pts = [tuple(p) for p in pts]
        core = Point(pts[0]) if all(p == pts[0] for p in pts) else LineString(pts)
        return Item(core.buffer(w / 2), net, frozenset([layer]), "track")

    @staticmethod
    def via_item(net, at, d, drill) -> Item:
        c = Point(at)
        return Item(c.buffer(d / 2), net, frozenset(LAYERS), "via", 0.0, c.buffer(drill / 2))

    def add(self, *items: Item) -> None:
        self.items += items
        self._dirty = True

    def remove(self, drop) -> None:
        self.items = [i for i in self.items if not drop(i)]
        self._dirty = True

    def _index(self):
        if self._dirty:
            self._tree = STRtree([i.geom for i in self.items])
            self._holes = [i for i in self.items if i.hole is not None]
            self._htree = STRtree([i.hole for i in self._holes])
            self._dirty = False

    def near(self, shape, reach: float):
        self._index()
        return [self.items[i] for i in self._tree.query(shape.buffer(reach))]

    def need(self, net: str, other: Item) -> float:
        return max(self.cls.clr(net), self.cls.clr(other.net), other.clr) + self.margin

    def hole_clearance(self, o: Item) -> float:
        """Hole to foreign copper: the via-in-pad preset's value for its small holes, the board value otherwise."""
        x0, _, x1, _ = o.hole.bounds
        small = self.vip and o.kind == "via" and x1 - x0 <= self.vip["drill"] + 1e-3
        return self.vip["hole_clr"] if small else self.hole_clr

    def clear(self, shape, net: str, layers, via: bool = False) -> bool:
        """True when this copper of `net` keeps its clearance to every other net on `layers` (and to foreign holes)."""
        layers = frozenset(layers)
        for o in self.near(shape, self._max_clr + self.margin):
            if o.net == net and o.net is not KEEPOUT:
                continue
            if o.kind == "viakeepout" and not via:
                continue
            if layers & o.layers and o.geom.distance(shape) < self.need(net, o) - 1e-9:
                return False
            if o.hole is not None and o.hole.distance(shape) < self.hole_clearance(o) - 1e-9:
                return False
        return True

    def segment_ok(self, net, layer, w, a, b) -> bool:
        return self.clear(self.track_item(net, layer, w, [a, b]).geom, net, [layer])

    def via_ok(self, net, at, d, drill, hole_clr: float | None = None) -> bool:
        """Copper clearance on every layer, hole to foreign copper, and hole to every other hole (own net included)."""
        hole = Point(at).buffer(drill / 2)
        if not self.clear(Point(at).buffer(d / 2), net, LAYERS, via=True):
            return False
        hc = self.hole_clr if hole_clr is None else hole_clr
        if any(o.net != net and o.kind in ("pad", "track", "via") and o.geom.distance(hole) < hc - 1e-9
               for o in self.near(hole, hc)):
            return False
        return all(self._holes[i].hole.distance(hole) >= self.hole_gap - 1e-9 for i in self._htree.query(hole.buffer(self.hole_gap)))

    def plane_layer(self) -> dict[str, str]:
        """net -> the inner layer it is poured on."""
        inner = {}
        for f in self.g["fills"]:
            if f["layer"] not in ("F.Cu", "B.Cu"):
                inner[f["net"]] = f["layer"]
        return inner


def load(geom_file, pro_file, margin: float | None = None) -> Geo:
    return Geo(json.loads(Path(geom_file).read_text(encoding="utf-8")),
               json.loads(Path(pro_file).read_text(encoding="utf-8")), margin)


def via_in_pad() -> dict | None:
    """The configured via-in-pad preset with its refs, or None when off. Refuses a preset with missing numbers."""
    v = dict(FIN.get("via_in_pad") or {})
    if not v.get("preset"):
        return None
    f = Path(__file__).resolve().parents[1] / "templates" / "via_in_pad_presets.json"
    preset = json.loads(f.read_text(encoding="utf-8"))["presets"][v["preset"]]
    missing = [k for k in ("d", "drill", "clr", "hole_clr", "hole_to_hole") if preset.get(k) is None]
    if missing:
        raise SystemExit(f"via-in-pad preset {v['preset']} has no value for {missing}: fill them from the fab first")
    return {**preset, "refs": list(v.get("refs") or [])}


def write_ops(path, **ops) -> dict:
    """Write an edit list for board_ops.py apply. Unknown keys are refused so a typo cannot drop an edit."""
    known = {"remove_tracks", "remove_vias", "tracks", "vias", "move_vias"}
    if set(ops) - known:
        raise ValueError(f"unknown op {sorted(set(ops) - known)}")
    out = {k: ops.get(k, []) for k in sorted(known)}
    Path(path).write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out
