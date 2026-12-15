"""rcfg.py: load router config.yaml (board-specific constants live there, never in the scripts).
Search order: $ROUTER_CONFIG, ./config.yaml, <script folder>/config.yaml.
Uses PyYAML when installed; otherwise a small built-in reader for the subset used by config.yaml:
nested mappings by indentation, '#' comments, and values written as JSON literals (numbers, "strings", [lists], true/false/null)."""
import os, json, sys

def _strip_comment(line):
    out, q = [], None
    for ch in line:
        if q:
            out.append(ch)
            if ch == q: q = None
        elif ch in '"\'':
            q = ch; out.append(ch)
        elif ch == '#':
            break
        else:
            out.append(ch)
    return ''.join(out).rstrip()

def _scalar(v):
    v = v.strip()
    if v == '': return None
    try:
        return json.loads(v)
    except Exception:
        if len(v) >= 2 and v[0] == v[-1] == "'": return v[1:-1].replace("''", "'")
        return v

def _mini_yaml(text):
    root = {}; stack = [(-1, root)]
    for raw in text.splitlines():
        line = _strip_comment(raw)
        if not line.strip(): continue
        ind = len(line) - len(line.lstrip(' '))
        key, _, val = line.strip().partition(':')
        while stack and stack[-1][0] >= ind: stack.pop()
        cur = stack[-1][1]
        if val.strip() == '':
            cur[key.strip()] = {}; stack.append((ind, cur[key.strip()]))
        else:
            cur[key.strip()] = _scalar(val)
    return root

def load(path=None):
    cands = [path, os.environ.get('ROUTER_CONFIG'), 'config.yaml',
             os.path.join(os.path.dirname(os.path.abspath(sys.argv[0] if sys.argv and sys.argv[0] else __file__)), 'config.yaml'),
             os.path.join(os.path.dirname(os.path.abspath(__file__)), 'config.yaml')]
    for c in cands:
        if c and os.path.isfile(c):
            txt = open(c, encoding='utf-8').read()
            try:
                import yaml
                cfg = yaml.safe_load(txt)
            except ImportError:
                cfg = _mini_yaml(txt)
            return _apply_fab_defaults(cfg)
    raise SystemExit('rcfg: no config.yaml found (set ROUTER_CONFIG or run from the router folder)')


def _apply_fab_defaults(cfg):
    from fab_drc import load_fab_drc
    fab = load_fab_drc((cfg.get('paths') or {}).get('fab_drc'))
    cfg['fab_drc_resolved'] = fab
    board = cfg.setdefault('board', {})
    if board.get('edge_keepout_mm') is None:
        board['edge_keepout_mm'] = fab['edge_keepout_mm']
    via = cfg.setdefault('via', {})
    if via.get('d') is None:
        via['d'] = fab['via_d_mm']
    if via.get('drill') is None:
        via['drill'] = fab['via_drill_mm']
    clr = cfg.setdefault('clearance', {})
    if clr.get('base_mm') is None:
        clr['base_mm'] = fab['base_clearance_mm']
    return cfg

CFG = load()
