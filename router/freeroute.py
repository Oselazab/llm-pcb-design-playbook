"""freeroute.py: run Freerouting as one more router engine. It reads and writes the same files as the others here.

usage: python freeroute.py geom.json plan.json board.dsn out.json [--passes 30] [--minutes 10]
board.dsn comes from export_dsn.py. geom.json is the board without the copper of the planned nets.
Needs Java 25 or later and the Freerouting jar, both on this machine:
  FREEROUTING_JAR   path to freerouting-<version>.jar (https://github.com/freerouting/freerouting/releases)
  JAVA              path to java, when the one on PATH is too old
Freerouting is GPL-3.0 and is not part of this repository: it runs as a separate program. The board never leaves the machine.
Its public web API is not used, and its usage statistics are switched off."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import specctra
from rcfg import CFG  # board-specific constants: config.yaml

MIN_JAVA = 25


def find() -> tuple[str, str]:
    """(java, jar), or a SystemExit that says what is missing."""
    jar = os.environ.get("FREEROUTING_JAR", "")
    if not Path(jar).is_file():
        raise SystemExit("Freerouting not found: set FREEROUTING_JAR to the downloaded jar")
    java = os.environ.get("JAVA") or shutil.which("java")
    if not java:
        raise SystemExit(f"Java not found: install Java {MIN_JAVA} or later, or set JAVA")
    r = subprocess.run([java, "-version"], capture_output=True, text=True)
    m = re.search(r'version "(\d+)', r.stderr + r.stdout)
    if not m or int(m[1]) < MIN_JAVA:
        raise SystemExit(f"Freerouting needs Java {MIN_JAVA} or later, {java} is {m[1] if m else 'unknown'}: set JAVA")
    return java, jar


def dsn_layers(text: str) -> list[str]:
    return [n[1] for n in specctra._find(specctra._find(specctra.parse(text), "structure")[0], "layer")]


def run(dsn: Path, ses: Path, ignore: list[str], routable: list[bool], passes: int, minutes: float) -> None:
    """Route dsn into ses. Stops with an error when Freerouting leaves no session file: an old one never counts."""
    java, jar = find()
    ses.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory() as home:            # its own settings folder: the user's Freerouting setup stays as it is
        flags = [f"--router.autorouter.max_passes={passes}", "--gui.enabled=false", f"--user_data_path={home}",
                 f"--router.job_timeout={int(minutes) // 60:02d}:{int(minutes) % 60:02d}:{int(minutes * 60) % 60:02d}",
                 "--router.layers.routable=" + ",".join(str(r).lower() for r in routable)]
        cmd = [java, "-Djava.awt.headless=true", "-jar", jar, "-de", str(dsn), "-do", str(ses), "-da", *flags]
        if ignore:
            cmd.append("--router.autorouter.ignore_net_classes=" + ",".join(ignore))
        log = dsn.with_suffix(".log")
        with open(log, "w", encoding="utf-8") as f:
            try:
                subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, timeout=minutes * 60 + 120)
            except subprocess.TimeoutExpired:              # job_timeout should have ended it with its best result so far
                raise SystemExit(f"Freerouting did not stop after {minutes:g} minutes: lower --passes (log: {log})")
    if not ses.is_file():
        raise SystemExit(f"Freerouting wrote no result (log: {log})")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs=4, metavar=("geom.json", "plan.json", "board.dsn", "out.json"))
    ap.add_argument("--passes", type=int, default=30)
    ap.add_argument("--minutes", type=float, default=10)
    a = ap.parse_args()
    geom, plan = (json.loads(Path(f).read_text(encoding="utf-8")) for f in a.files[:2])
    dsn, out = Path(a.files[2]), Path(a.files[3])
    own = geom.get("layer_names", {})                      # name on the board -> standard name
    least = json.loads(Path(plan["pro"]).read_text(encoding="utf-8")).get("board", {}).get("design_settings", {}).get("rules", {}).get("min_track_width") or 0
    size = {n["net"]: (n["w"], n["clr"]) for n in plan["nets"]}
    # rule areas are in KiCad's export already; these three kinds of keepout are not
    extra = [k for k in geom["keepouts"] if (k["name"] or "").startswith(("PADCLR_", "COPPER_GRAPHIC", "BOARD_EDGE"))]
    text, ignore = specctra.prepare_dsn(dsn.read_text(encoding="utf-8"), size, extra, {std: name for name, std in own.items()},
                                        (CFG["via"]["d"], CFG["via"]["drill"]))         # the via the other routers here use
    ready = dsn.with_name(dsn.stem + "_ready.dsn")
    ready.write_text(text, encoding="utf-8")
    use = plan.get("layers", CFG["board"]["route_layers"])
    ses = dsn.with_suffix(".ses")
    run(ready, ses, ignore, [own.get(n, n) in use for n in dsn_layers(text)], a.passes, a.minutes)
    got = specctra.read_ses(ses.read_text(encoding="utf-8"), set(size), own)
    necks = [t for t in got["tracks"] if t["w"] < size[t["net"]][0] - 1e-6]
    for t in necks:                                        # Freerouting necks a track down to reach a tight pad. That is fine
        t["w"] = max(t["w"], min(least, size[t["net"]][0]))      # down to the board's minimum; the gate judges the wider track
    out.write_text(json.dumps(dict(got, remove_tracks=[], remove_vias=[], failed={})), encoding="utf-8")
    print(f"freerouting: {len(got['tracks'])} tracks, {len(got['vias'])} vias on {len({t['net'] for t in got['tracks']})} of {len(size)} planned nets, {len(necks)} tracks necked down")


if __name__ == "__main__":
    main()
