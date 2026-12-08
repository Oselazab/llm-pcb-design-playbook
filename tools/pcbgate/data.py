"""Load the project data files (YAML and CSV) that every phase reads."""
from __future__ import annotations

import csv
import fnmatch
from pathlib import Path

import yaml


def read_yaml(path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def read_csv(path) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path, rows: list[dict], fields: list[str]):
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, quoting=csv.QUOTE_ALL, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def csv_header(path) -> list[str]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return next(csv.reader(f), [])


class NetTable:
    """nets.csv: net, domain, role. The single source for a net's domain (never guess from names)."""

    def __init__(self, rows: list[dict], safety: dict | None = None):
        self.exact = {r["net"]: r for r in rows if r.get("net")}
        self.patterns = []
        for d in (safety or {}).get("domains", []) or []:
            for pat in d.get("nets", []) or []:
                self.patterns.append((pat, d["name"]))
        self.overrides = (safety or {}).get("net_domain_overrides") or {}

    def domain(self, net: str) -> str | None:
        if not net:
            return None
        if net in self.overrides:
            return self.overrides[net]
        if net in self.exact and self.exact[net].get("domain"):
            return self.exact[net]["domain"]
        for pat, dom in self.patterns:  # explicit patterns from safety_rules.yaml, in order
            if pat != "*" and fnmatch.fnmatchcase(net.lstrip("/"), pat):
                return dom
        for pat, dom in self.patterns:
            if pat == "*":
                return dom
        return None

    def role(self, net: str) -> str:
        r = self.exact.get(net)
        return (r or {}).get("role", "") or ""


def load_nets(data_dir: Path, safety: dict | None) -> NetTable:
    p = Path(data_dir) / "nets.csv"
    rows = read_csv(p) if p.exists() else []
    return NetTable(rows, safety)
