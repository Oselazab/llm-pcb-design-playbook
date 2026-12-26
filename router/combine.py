"""combine.py: route one board with Freerouting and the playbook router together. Called by `stages.py route --engine`.

Both engines work on the same plan and hand over the same thing: the new copper of the planned nets. The exact clearance gate
judges it each time. A step is kept only when it joins more pads than the best result so far, so a result never gets worse:

  1. Freerouting routes all planned nets.
  2. The gate takes out every piece that breaks a clearance and lists the open nets.
  3. The playbook's rip-up router routes only the open nets. It may push a routed net only if that net can be routed again.
  4. If nets are still open, Freerouting continues from that result, and step 3 follows again.
  5. If anything is still open after KiCad's DRC, the same is tried with the playbook router going first. The result with
     fewer DRC errors counts.

Tracks of either engine can cut a ground pour apart. stages.py then lets the rip-up router join the pieces again.
This module does the bookkeeping only. stages.py runs the programs, and KiCad's DRC has the last word."""
from __future__ import annotations

import fnmatch
import math
import re

from check_clearance import check_clearance, open_nets
from geomlib import net_in
from shapely.geometry import LineString, Point, Polygon

EMPTY = {"tracks": [], "vias": []}


def with_copper(geom: dict, copper: dict) -> dict:
    """The geometry with the new copper on it, in the format of an exported board."""
    return dict(geom, tracks=geom["tracks"] + [dict(net=t["net"], layer=t["layer"], pts=[t["a"], t["b"]], w=t["w"]) for t in copper["tracks"]],
                vias=geom["vias"] + [dict(net=v["net"], at=v["at"], d=v["d"], drill=v["drill"]) for v in copper["vias"]])


def _track(t: dict) -> tuple:
    a, b = t.get("pts") or (t["a"], t["b"])
    return t["net"], t["layer"], *sorted((tuple(a), tuple(b)))


def _via(v: dict) -> tuple:
    return v["net"], tuple(v["at"])


def merge(copper: dict, repair: dict) -> dict:
    """The copper before a repair, without what the repair ripped up, plus what it added."""
    gone_t, gone_v = {_track(t) for t in repair["remove_tracks"]}, {_via(v) for v in repair["remove_vias"]}
    return dict(tracks=[t for t in copper["tracks"] if _track(t) not in gone_t] + repair["tracks"],
                vias=[v for v in copper["vias"] if _via(v) not in gone_v] + repair["vias"])


def without(copper: dict, items: list[dict]) -> dict:
    gone = {id(i) for i in items}
    return {k: [i for i in copper[k] if id(i) not in gone] for k in ("tracks", "vias")}


def gate(geom: dict, plan: dict, copper: dict) -> tuple[dict, dict[str, int]]:
    """(legal copper, {open net: islands}). geom is the board without the planned nets' copper. Only the pieces that break a
    clearance go, not their whole net: the rest is legal, and the next engine continues from it."""
    legal = without(copper, [])
    while bad := [v[6] for v in check_clearance(geom, plan, legal)[0]]:
        legal = without(legal, bad)
    return legal, open_nets(geom, plan, legal)


def missing(islands: dict[str, int]) -> int:
    """Connections still to be made. Counting nets would hide progress inside a net with many pads."""
    return sum(n - 1 for n in islands.values())


def numbers(copper: dict) -> dict:
    return dict(tracks=len(copper["tracks"]), vias=len(copper["vias"]), length_mm=round(sum(math.dist(t["a"], t["b"]) for t in copper["tracks"]), 1))


def blamed(report: dict, copper: dict) -> tuple[list[dict], list[str]]:
    """The new tracks and vias that are part of a DRC error, and the kinds of error. Only one side of an error is taken:
    without it the error is gone."""
    out: list[dict] = []
    kinds: set[str] = set()
    for v in report["violations"]:
        if v["severity"] != "error":
            continue
        hit = []
        for i in v["items"]:
            net, at = (net_in(i["description"]) or "").replace("{slash}", "/"), (i["pos"]["x"], i["pos"]["y"])
            kind = "vias" if i["description"].startswith("Via") else "tracks" if i["description"].startswith("Track") else None
            for c in copper.get(kind, []):
                if c["net"].replace("{slash}", "/") == net and any(math.dist(p, at) < 0.002 for p in ([c["at"]] if kind == "vias" else [c["a"], c["b"]])):
                    hit.append(c)
        if hit and not any(h is o for h in hit for o in out):
            first = hit[0]["net"]
            out += [h for h in hit if h["net"] == first]
            kinds.add(v["type"])
    return out, sorted(kinds)


def forbid(geom: dict, items: list[dict], layers: list[str]) -> dict:
    """The geometry with a thin keepout where each refused item was, so that a repair cannot put it back there."""
    spots = [(Point(i["at"]).buffer(0.02, 2), layers) if "at" in i else (LineString([i["a"], i["b"]]).buffer(0.01, 1), [i["layer"]]) for i in items]
    return dict(geom, keepouts=geom["keepouts"] + [dict(name="DRC_REFUSED", layers=ls, rule="refused by DRC", outline=[list(p) for p in s.exterior.coords[:-1]])
                                                   for s, ls in spots])


def prune(geom: dict, copper: dict, nets) -> dict:
    """Take the loose ends off the nets that stayed open: tracks with a free end and vias that join nothing."""
    for net in nets:
        pads = [(Polygon(p["poly"]) if len(p["poly"]) > 2 else Point(p["at"]).buffer(0.3), None if p["drill"] or p["side"] == "both" else "F.Cu" if p["side"] == "top" else "B.Cu")
                for p in geom["pads"] if p["net"] == net]
        pads += [(LineString(t["pts"]).buffer(t["w"] / 2), t["layer"]) for t in geom["tracks"] if t["net"] == net]
        pads += [(Point(v["at"]).buffer(v["d"] / 2), None) for v in geom["vias"] if v["net"] == net]
        while True:
            new = [(LineString([t["a"], t["b"]]).buffer(t["w"] / 2), t["layer"], t) for t in copper["tracks"] if t["net"] == net]
            new += [(Point(v["at"]).buffer(v["d"] / 2), None, v) for v in copper["vias"] if v["net"] == net]
            loose = []
            for shape, layer, item in new:
                others = [(s, l) for s, l, i in new if i is not item] + pads
                if "at" in item:
                    on = {l for s, l in others if s.distance(shape) < 1e-4}
                    if len(on) < 2 and None not in on:
                        loose.append(item)
                elif any(not any((l is None or l == layer) and s.distance(Point(p)) < 1e-4 for s, l in others) for p in (item["a"], item["b"])):
                    loose.append(item)
            if not loose:
                break
            copper = without(copper, loose)
    return copper


def fixed_regex(config: str, geom: dict, plan: dict, also=()) -> str:
    """The rip-up router may push planned nets only: everything else counts as fixed for it."""
    planned = {n["net"] for n in plan["nets"]} - set(also)
    rest = sorted({i["net"] for k in ("pads", "tracks", "vias") for i in geom[k] if i.get("net")} - planned)
    return "|".join([f"(?:{config})", *([f"^(?:{'|'.join(map(re.escape, rest))})$"] if rest else [])])


def class_sizes(project: dict, nets: list[str]) -> list[dict]:
    """Plan entries for nets outside the plan, at the width and clearance of their net class."""
    settings, out = project["net_settings"], []
    classes = {c["name"]: c for c in settings["classes"]}
    least = project.get("board", {}).get("design_settings", {}).get("rules", {})
    for net in nets:
        name = next((p["netclass"] for p in settings.get("netclass_patterns") or [] if fnmatch.fnmatchcase(net, p["pattern"])), "Default")
        c = {**classes["Default"], **classes.get(name, {})}
        out.append(dict(net=net, w=max(least.get("min_track_width") or 0, c.get("track_width") or 0.2),
                        clr=max(least.get("min_clearance") or 0, c.get("clearance") or 0.1)))
    return out


def run(geom: dict, plan: dict, engines: dict, order: list[str], rounds: int = 2, tag="", log=print) -> tuple[dict, dict[str, int], list[dict]]:
    """One attempt from the bare board. engines: name -> function(copper so far, open nets, tag) giving the planned nets' copper.
    order: engine names for one round. Returns the best copper, its open nets and one history row per step."""
    best, still, history = dict(EMPTY), open_nets(geom, plan, EMPTY), []
    for r in range(1, rounds + 1):
        before = missing(still)
        for name in order:
            if not still:
                break
            got, left = gate(geom, plan, engines[name](best, sorted(still), f"{tag}{r}_{name}"))
            kept = missing(left) < missing(still)
            history.append(dict(attempt=tag, round=r, engine=name, open_nets=len(left), missing=missing(left), kept=kept, **numbers(got)))
            log(f"  round {r} {name}: {len(plan['nets']) - len(left)} of {len(plan['nets'])} nets joined, "
                f"{missing(left)} connections missing, {'kept' if kept else 'no better, not kept'}")
            if kept:
                best, still = got, left
        if missing(still) == before:
            break
    return best, still, history
