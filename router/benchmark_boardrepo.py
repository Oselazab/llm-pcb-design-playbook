"""benchmark_boardrepo.py: benchmark the local router against completed KiCad boards from boardrepo.com.

Discovers public KiCad repositories listed on https://boardrepo.com/browse, shallow-clones
their GitHub sources, strips signal nets, re-routes with the local GPU (or CPU) router +
smooth_routes.py + check_clearance.py, writes back via apply_pcbnew.py, and compares
completion %, DRC errors, via count, and trace length against the original completed board.

usage:
  python benchmark_boardrepo.py --limit 10 --out-dir benchmarks
  python benchmark_boardrepo.py --repos foostan/crkbd conorpp/u2f-zero --cpu
  python benchmark_boardrepo.py --local-pcb path/to/board.kicad_pcb --fab-drc default
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROUTER_DIR = Path(__file__).resolve().parent
EXCLUDED_PREFIXES = {
    ".well-known", "api", "about", "blog", "browse", "categories", "category",
    "component", "docs", "explore", "login", "pricing", "privacy", "projects",
    "search", "signup", "tag", "tags", "terms", "topic", "topics", "boards",
}
CSV_FIELDS = [
    "board", "slug", "layers", "total_nets", "routed_nets", "completion_pct",
    "orig_length_mm", "new_length_mm", "orig_vias", "new_vias",
    "orig_drc_errors", "new_drc_errors", "wall_s", "status", "notes",
]


def discover_boardrepo_slugs(limit: int = 10, url: str = "https://boardrepo.com/browse") -> list[str]:
    """Fetch public owner/repo project slugs from boardrepo.com/browse."""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    html = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "ignore")
    hrefs = re.findall(r'href="/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)"', html)
    slugs: list[str] = []
    seen: set[str] = set()
    for slug in hrefs:
        owner = slug.split("/", 1)[0].lower()
        if owner in EXCLUDED_PREFIXES or slug in seen:
            continue
        seen.add(slug)
        slugs.append(slug)
        if len(slugs) >= limit:
            break
    return slugs


def fetch_repo(slug: str, dest_dir: Path) -> list[tuple[Path, Path]]:
    """Shallow-clone a GitHub repo for `slug` and return [(kicad_pcb, kicad_pro), ...]."""
    repo_dir = dest_dir / slug.replace("/", "__")
    if not repo_dir.exists():
        repo_dir.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "clone", "--depth", "1", f"https://github.com/{slug}.git", str(repo_dir)],
            check=True, capture_output=True, text=True, timeout=180,
        )
    pairs: list[tuple[Path, Path]] = []
    for pcb in sorted(repo_dir.rglob("*.kicad_pcb")):
        if any(part.startswith(".") or "backup" in part.lower() for part in pcb.parts):
            continue
        pro = pcb.with_suffix(".kicad_pro")
        pairs.append((pcb, pro))
    return pairs


def _detect_layers(pcb_path: Path) -> tuple[list[str], list[str], list[str]]:
    """Infer copper_layers, route_layers, and layer_dirs from the .kicad_pcb text."""
    txt = pcb_path.read_text(encoding="utf-8", errors="ignore")
    in_layers = []
    for m in re.finditer(r'\(\s*\d+\s+"(F\.Cu|In\d+\.Cu|B\.Cu)"\s+(?:signal|power|mixed|jumper)\b', txt):
        if m.group(1) not in in_layers:
            in_layers.append(m.group(1))
    in_layers.sort(key=lambda l: 0 if l == "F.Cu" else 999 if l == "B.Cu" else int(l[2:-3]))      # stack order: KiCad lists B.Cu second
    if not in_layers:
        in_layers = ["F.Cu", "B.Cu"]
    route_layers = [l for l in in_layers if l != "In1.Cu"] if len(in_layers) >= 4 else list(in_layers)
    dirs = ["H" if i % 2 == 0 else "V" for i in range(len(route_layers))]
    return in_layers, route_layers, dirs


def _geom_bbox(geom: dict, pad: float = 2.0) -> list[float]:
    xs: list[float] = []
    ys: list[float] = []
    for p in geom.get("pads", []):
        xs.append(float(p["at"][0]))
        ys.append(float(p["at"][1]))
        for pt in p.get("poly", []):
            xs.append(float(pt[0]))
            ys.append(float(pt[1]))
    for t in geom.get("tracks", []):
        for pt in t.get("pts", []):
            xs.append(float(pt[0]))
            ys.append(float(pt[1]))
    if not xs:
        return [0.0, 0.0, 100.0, 100.0]
    return [
        round(min(xs) - pad, 2),
        round(min(ys) - pad, 2),
        round(max(xs) + pad, 2),
        round(max(ys) + pad, 2),
    ]


def _geom_metrics(geom: dict) -> tuple[float, int]:
    length = 0.0
    for t in geom.get("tracks", []):
        pts = t.get("pts", [])
        if len(pts) >= 2:
            length += math.hypot(pts[-1][0] - pts[0][0], pts[-1][1] - pts[0][1])
    return round(length, 2), len(geom.get("vias", []))


def _ring_area(ring: list) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1]))) / 2


def make_board_config(
    pcb_path: Path,
    pro_path: Path,
    dru_path: Path,
    geom: dict,
    out_cfg: Path,
    fab_drc: str | None = None,
) -> dict:
    """Write a per-board config.yaml driven by exported geometry and fab DRC."""
    copper_layers, route_layers, layer_dirs = _detect_layers(pcb_path)
    bbox = _geom_bbox(geom)
    fab_val = json.dumps(fab_drc) if fab_drc not in (None, "", "default") else "null"
    # what the board's own project says; a fab profile given by the user goes first
    project = json.loads(pro_path.read_text(encoding="utf-8")) if pro_path.exists() else {}
    classes = project.get("net_settings", {}).get("classes") or [{"name": "Default"}]
    default = next((c for c in classes if c["name"] == "Default"), classes[0])
    least = {k: v for k, v in project.get("board", {}).get("design_settings", {}).get("rules", {}).items() if v}      # DRC holds every net to these
    own = {}
    if not fab_drc:
        edge, drill = least.get("min_copper_edge_clearance"), max(default.get("via_drill") or 0, least.get("min_through_hole_diameter", 0))
        d = max(default.get("via_diameter") or 0, least.get("min_via_diameter", 0), drill + 2 * least.get("min_via_annular_width", 0) if drill else 0)
        base = max(min((c["clearance"] for c in classes if c.get("clearance")), default=0), least.get("min_clearance", 0))
        own = dict(d=round(d, 4) or None, drill=drill or None, edge=max(edge, 0.1) if edge else None, base=base or None)
    # poured nets stay as they are, and an inner layer that is mostly one pour is a plane, not a routing layer
    area, poured = max((bbox[2] - bbox[0]) * (bbox[3] - bbox[1]), 1e-6), {}
    for f in geom.get("fills", []):
        size = sum(_ring_area(p[0]) for p in f["polys"] if p)
        poured.setdefault(f["layer"], {}).setdefault(f["net"], 0.0)
        poured[f["layer"]][f["net"]] += size
    if geom.get("fills"):
        route_layers = [l for l in copper_layers if not (l.startswith("In") and max(poured.get(l, {0: 0.0}).values()) > 0.4 * area)]
        layer_dirs = ["H" if i % 2 == 0 else "V" for i in range(len(route_layers))]
    pours = sorted({n for nets in poured.values() for n, size in nets.items() if n and size > 20.0})
    fixed = "^(GND|GNDA|AGND|DGND|PGND|VBUS|VCC|VDD|3V3|5V|12V)$|MAINS_|HV_" if not pours else f"^(GND|{'|'.join(map(re.escape, pours))})$|MAINS_|HV_"
    lines = [
        "paths:",
        f"  board: {json.dumps(str(pcb_path))}",
        f"  kicad_pro: {json.dumps(str(pro_path))}",
        f"  kicad_dru: {json.dumps(str(dru_path))}",
        f"  fab_drc: {fab_val}",
        "",
        "board:",
        f"  bbox: {json.dumps(bbox)}",
        f"  edge_keepout_mm: {json.dumps(own.get('edge'))}",
        f"  copper_layers: {json.dumps(copper_layers)}",
        f"  route_layers: {json.dumps(route_layers)}",
        f"  layer_dirs: {json.dumps(layer_dirs)}",
        "  wrong_way_pen: 0.2",
        "",
        "via:",
        f"  d: {json.dumps(own.get('d'))}",
        f"  drill: {json.dumps(own.get('drill'))}",
        "",
        "clearance:",
        f"  base_mm: {json.dumps(own.get('base'))}",
        "",
        "nets:",
        f"  fixed_regex: {json.dumps(fixed)}",
        '  plane_nets: ["GND"]',
        '  ground_nets: ["GND", "GNDA", "AGND", "DGND", "PGND"]',
        "",
        "classes:",
        f"  routable: {json.dumps([c['name'] for c in classes if c['name'] != 'HV'])}",
        '  hard: ["HV"]',
        "  hard_min_width_mm: 5.0",
        "",
        "domains:",
        '  area_prefix: "DOM_"',
        '  route_domain: "DOM_LOW_VOLTAGE"',
        '  hard_band_axis: "y"',
        "  hard_band_below: -1.0",
        "",
        "exit_plan:",
        "  ics: []",
        "  stub_w: 0.10",
        "  rings: 4",
        "  ring_step: 0.25",
        "  plane_radius: 1.5",
        "  ic_zone_mm: 3.0",
    ]
    out_cfg.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"copper_layers": copper_layers, "route_layers": route_layers, "bbox": bbox}


def _run_drc(kicad_cli: str, pcb_path: Path, out_json: Path) -> int:
    subprocess.run(
        [kicad_cli, "pcb", "drc", "--format", "json", "--severity-error", "-o", str(out_json), str(pcb_path)],
        capture_output=True, text=True, timeout=300,
    )
    if not out_json.exists():
        return -1
    rep = json.loads(out_json.read_text(encoding="utf-8"))
    errs = [v for v in rep.get("violations", []) if v.get("severity", "error") == "error"]
    unconn = [v for v in rep.get("unconnected_items", []) if v.get("severity", "error") == "error"]
    return len(errs) + len(unconn)


def _run_py(exe: str, script: Path, args: list[str], env: dict[str, str], timeout: int = 600):
    try:
        subprocess.run([exe, str(script)] + args, env=env, check=True, capture_output=True, text=True, timeout=timeout)
    except subprocess.CalledProcessError as e:
        tail = ((e.stderr or "") + "\n" + (e.stdout or "")).strip()[-300:]
        raise RuntimeError(f"{script.name} exited {e.returncode}: {tail}") from e


def benchmark_board(
    slug: str,
    pcb_path: Path,
    pro_path: Path,
    work_dir: Path,
    kicad_py: str,
    py_exe: str,
    kicad_cli: str | None,
    use_cpu: bool = False,
    smooth_mode: str = "auto",
    fab_drc: str | None = None,
    engine: str | None = None,
    minutes: float = 10,
) -> dict:
    """Strip and re-route one board, returning a summary metrics row."""
    t0 = time.time()
    work_dir.mkdir(parents=True, exist_ok=True)
    board_copy = work_dir / pcb_path.name
    pro_copy = work_dir / pro_path.name
    dru_src = pcb_path.with_suffix(".kicad_dru")
    dru_copy = work_dir / dru_src.name
    shutil.copy2(pcb_path, board_copy)
    if pro_path is not None and pro_path.exists():
        shutil.copy2(pro_path, pro_copy)
    else:
        pro_copy.write_text(
            json.dumps({
                "net_settings": {
                    "classes": [{"name": "Default", "track_width": 0.2, "clearance": 0.2}],
                    "netclass_patterns": [],
                }
            }),
            encoding="utf-8",
        )
    if dru_src.exists():
        shutil.copy2(dru_src, dru_copy)
    else:
        dru_copy.write_text("(version 1)\n", encoding="utf-8")

    cfg_path = work_dir / "config.yaml"
    env = dict(os.environ)
    env["ROUTER_CONFIG"] = str(cfg_path)
    if fab_drc not in (None, "", "default"):
        env["ROUTER_FAB_DRC"] = str(fab_drc)

    # Seed initial config so export_geom_pcbnew.py can load rcfg
    make_board_config(board_copy, pro_copy, dru_copy, {"pads": [], "tracks": []}, cfg_path, fab_drc=fab_drc)
    geom_path = work_dir / "geom.json"
    _run_py(kicad_py, ROUTER_DIR / "export_geom_pcbnew.py", [str(board_copy), str(geom_path)], env)

    geom = json.loads(geom_path.read_text(encoding="utf-8"))
    meta = make_board_config(board_copy, pro_copy, dru_copy, geom, cfg_path, fab_drc=fab_drc)
    orig_len, orig_vias = _geom_metrics(geom)
    orig_drc = _run_drc(kicad_cli, board_copy, work_dir / "orig_drc.json") if kicad_cli else -1

    if engine:
        return _benchmark_engine(engine, minutes, slug, board_copy, work_dir, dict(env, KICAD_PYTHON=kicad_py, KICAD_CLI=kicad_cli or ""), py_exe,
                                 dict(layers=len(meta["copper_layers"]), orig_length_mm=orig_len, orig_vias=orig_vias, orig_drc_errors=orig_drc), t0)

    geom_clean = work_dir / "geom_clean.json"
    plan_strip = work_dir / "plan_strip.json"
    _run_py(py_exe, ROUTER_DIR / "strip_plan.py", [str(geom_path), str(pro_copy), str(dru_copy), str(geom_clean), str(plan_strip)], env)

    plan_data = json.loads((ROUTER_DIR / "plan_example.json").read_text(encoding="utf-8"))
    strip_data = json.loads(plan_strip.read_text(encoding="utf-8"))
    plan_data["pro"] = str(pro_copy)
    plan_data["dru"] = str(dru_copy)
    plan_data["nets"] = strip_data.get("nets", [])
    plan_data["layers"] = meta["route_layers"]
    plan_path = work_dir / "plan.json"
    plan_path.write_text(json.dumps(plan_data, indent=1), encoding="utf-8")

    total_nets = len(plan_data["nets"])
    if total_nets == 0:
        return {
            "board": pcb_path.name, "slug": slug, "layers": len(meta["copper_layers"]),
            "total_nets": 0, "routed_nets": 0, "completion_pct": 100.0,
            "orig_length_mm": orig_len, "new_length_mm": 0.0,
            "orig_vias": orig_vias, "new_vias": 0,
            "orig_drc_errors": orig_drc, "new_drc_errors": orig_drc,
            "wall_s": round(time.time() - t0, 1), "status": "SKIP", "notes": "0 routable nets",
        }

    route_raw = work_dir / "route_raw.json"
    router_script = ROUTER_DIR / ("fastroute3L.py" if use_cpu else "pathfinder_gpu_fast.py")
    _run_py(py_exe, router_script, [str(geom_clean), str(plan_path), str(route_raw)], env, timeout=1800)

    route_smooth = work_dir / "route_smooth.json"
    _run_py(py_exe, ROUTER_DIR / "smooth_routes.py", [str(geom_clean), str(plan_path), str(route_raw), str(route_smooth), "--mode", smooth_mode], env)

    route_gated = work_dir / "route_gated.json"
    _run_py(py_exe, ROUTER_DIR / "check_clearance.py", [str(geom_clean), str(plan_path), str(route_smooth), str(route_gated)], env)

    gated = json.loads(route_gated.read_text(encoding="utf-8"))
    failed = gated.get("failed", {})
    routed_nets = max(0, total_nets - len(failed))
    completion_pct = round(100.0 * routed_nets / total_nets, 1)
    new_len = round(sum(math.hypot(t["b"][0] - t["a"][0], t["b"][1] - t["a"][1]) for t in gated.get("tracks", [])), 2)
    new_vias = len(gated.get("vias", []))

    rerouted_pcb = work_dir / f"rerouted_{pcb_path.name}"
    _run_py(kicad_py, ROUTER_DIR / "apply_pcbnew.py", [str(board_copy), str(plan_strip), str(route_gated), str(rerouted_pcb), "--whole-nets"], env)
    new_drc = _run_drc(kicad_cli, rerouted_pcb, work_dir / "new_drc.json") if kicad_cli else -1

    return {
        "board": pcb_path.name,
        "slug": slug,
        "layers": len(meta["copper_layers"]),
        "total_nets": total_nets,
        "routed_nets": routed_nets,
        "completion_pct": completion_pct,
        "orig_length_mm": orig_len,
        "new_length_mm": new_len,
        "orig_vias": orig_vias,
        "new_vias": new_vias,
        "orig_drc_errors": orig_drc,
        "new_drc_errors": new_drc,
        "wall_s": round(time.time() - t0, 1),
        "status": "PASS" if completion_pct == 100.0 and new_drc <= 0 else "PARTIAL",
        "notes": f"failed={len(failed)}" if failed else "",
    }


def _benchmark_engine(engine: str, minutes: float, slug: str, board: Path, work_dir: Path, env: dict[str, str], py_exe: str, row: dict, t0: float) -> dict:
    """Route with `stages.py route --engine` and read its combine.json. Its last gate compares with the finished board, so a
    failing exit code is a result here, not an error."""
    out = work_dir / "stages"
    r = subprocess.run([py_exe, str(ROUTER_DIR / "stages.py"), "route", str(board), str(out), "--engine", engine, "--minutes", str(minutes)],
                       env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if not (out / "combine.json").exists():
        raise RuntimeError(f"stages.py: {(r.stderr.strip() or r.stdout.strip())[-300:]}")
    res = json.loads((out / "combine.json").read_text(encoding="utf-8"))
    report = json.loads((out / "routed_drc.json").read_text(encoding="utf-8"))
    errors = sum(v["severity"] == "error" for v in report["violations"]) + len(report["unconnected_items"])
    pct = round(100.0 * res["joined"] / res["planned"], 1) if res["planned"] else 100.0
    return dict(row, board=board.name, slug=slug, total_nets=res["planned"], routed_nets=res["joined"], completion_pct=pct,
                new_length_mm=res["length_mm"], new_vias=res["vias"], new_drc_errors=errors, wall_s=round(time.time() - t0, 1),
                status="PASS" if r.returncode == 0 else "PARTIAL", notes=f"engine={engine}")


def write_reports(rows: list[dict], out_dir: Path):
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(out_dir / "results.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        w.writeheader()
        w.writerows(rows)

    lines = [
        "# BoardRepo Routing Benchmark",
        "",
        "| Board | Repo | Layers | Routed / Total | Completion | Orig Len (mm) | New Len (mm) | Orig Vias | New Vias | Orig DRC | New DRC | Time (s) | Status |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        lines.append(
            f"| {r['board']} | {r['slug']} | {r['layers']} | {r['routed_nets']}/{r['total_nets']} | "
            f"{r['completion_pct']}% | {r['orig_length_mm']} | {r['new_length_mm']} | {r['orig_vias']} | "
            f"{r['new_vias']} | {r['orig_drc_errors']} | {r['new_drc_errors']} | {r['wall_s']} | {r['status']} |"
        )
    if rows:
        avg = round(sum(float(r["completion_pct"]) for r in rows) / len(rows), 1)
        lines += ["", f"Average completion across {len(rows)} boards: **{avg}%**"]
    (out_dir / "results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Benchmark local router against completed KiCad boards from boardrepo.com")
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--repos", nargs="*", default=None, help="Explicit owner/repo slugs instead of boardrepo discovery")
    ap.add_argument("--local-pcb", nargs="*", default=None, help="Local .kicad_pcb files to benchmark directly")
    ap.add_argument("--out-dir", default="benchmarks")
    ap.add_argument("--cpu", action="store_true", help="Use CPU fastroute3L.py instead of GPU pathfinder_gpu_fast.py")
    ap.add_argument("--engine", choices=["both", "freerouting", "playbook"], default=None,
                    help="Route with stages.py and this engine instead of the single-router sequence")
    ap.add_argument("--minutes", type=float, default=10, help="Limit of one Freerouting run (with --engine)")
    ap.add_argument("--smooth-mode", choices=["auto", "45", "arc"], default="auto")
    ap.add_argument("--fab-drc", default=None, help="Path to fab DRC JSON, or 'default' for templates/fab_drc_default.json")
    ap.add_argument("--kicad-python", default=sys.executable)
    ap.add_argument("--kicad-cli", default=shutil.which("kicad-cli"))
    ap.add_argument("--fetch-only", action="store_true")
    args = ap.parse_args(argv)

    out_dir = Path(args.out_dir)
    repos_dir = out_dir / "repos"
    targets: list[tuple[str, Path, Path]] = []

    if args.local_pcb:
        for p in args.local_pcb:
            pcb = Path(p).resolve()
            pro = pcb.with_suffix(".kicad_pro")
            if pcb.exists():
                targets.append(("local", pcb, pro))
    else:
        slugs = args.repos if args.repos else discover_boardrepo_slugs(limit=args.limit)
        print(f"discovered {len(slugs)} repos: {slugs}")
        for slug in slugs:
            try:
                for pcb, pro in fetch_repo(slug, repos_dir):
                    targets.append((slug, pcb, pro))
            except Exception as e:  # noqa: BLE001
                print(f"skip {slug}: {e}")

    print(f"found {len(targets)} KiCad board(s)")
    if args.fetch_only:
        return

    rows: list[dict] = []
    for idx, (slug, pcb, pro) in enumerate(targets, 1):
        work = out_dir / "runs" / f"{idx:02d}_{pcb.stem}"
        try:
            row = benchmark_board(
                slug, pcb, pro, work,
                kicad_py=args.kicad_python, py_exe=sys.executable, kicad_cli=args.kicad_cli,
                use_cpu=args.cpu, smooth_mode=args.smooth_mode, fab_drc=args.fab_drc, engine=args.engine, minutes=args.minutes,
            )
        except Exception as e:  # noqa: BLE001
            row = {
                "board": pcb.name, "slug": slug, "layers": 0, "total_nets": 0, "routed_nets": 0,
                "completion_pct": 0.0, "orig_length_mm": 0.0, "new_length_mm": 0.0,
                "orig_vias": 0, "new_vias": 0, "orig_drc_errors": -1, "new_drc_errors": -1,
                "wall_s": 0.0, "status": "ERROR", "notes": str(e)[:120],
            }
        rows.append(row)
        print(f"[{idx}/{len(targets)}] {pcb.name}: {row['completion_pct']}% ({row['status']})")
    write_reports(rows, out_dir)
    print(f"wrote {out_dir / 'results.md'} and {out_dir / 'results.csv'}")


if __name__ == "__main__":
    main()
