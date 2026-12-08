"""Minimal reader for KiCad s-expression files (.kicad_pcb, .kicad_sch, .kicad_mod).

Lists become Python lists; bare atoms stay strings; quoted strings become Str
(a str subclass) so callers can tell "1" from 1 if they need to.
"""
from __future__ import annotations


class Str(str):
    """A quoted string atom."""


def parse(text: str):
    tokens = _tokenize(text)
    pos = 0
    stack: list[list] = [[]]
    for kind, val in tokens:
        if kind == "(":
            stack.append([])
        elif kind == ")":
            if len(stack) < 2:
                raise ValueError("unbalanced ')'")
            done = stack.pop()
            stack[-1].append(done)
        else:
            stack[-1].append(val)
        pos += 1
    if len(stack) != 1:
        raise ValueError("unbalanced '('")
    top = stack[0]
    return top[0] if len(top) == 1 else top


def _tokenize(text: str):
    i, n = 0, len(text)
    out = []
    while i < n:
        c = text[i]
        if c in " \t\r\n":
            i += 1
        elif c in "()":
            out.append((c, c))
            i += 1
        elif c == '"':
            j = i + 1
            buf = []
            while j < n and text[j] != '"':
                if text[j] == "\\" and j + 1 < n:
                    nxt = text[j + 1]
                    buf.append({"n": "\n", "t": "\t", '"': '"', "\\": "\\"}.get(nxt, nxt))
                    j += 2
                else:
                    buf.append(text[j])
                    j += 1
            if j >= n:
                raise ValueError("unterminated string")
            out.append(("s", Str("".join(buf))))
            i = j + 1
        else:
            j = i
            while j < n and text[j] not in ' \t\r\n()"':
                j += 1
            out.append(("a", text[i:j]))
            i = j
    return out


def head(node) -> str | None:
    return node[0] if isinstance(node, list) and node and isinstance(node[0], str) else None


def children(node, name: str):
    """All direct children lists whose head is `name`."""
    return [c for c in node[1:] if isinstance(c, list) and head(c) == name]


def child(node, name: str):
    found = children(node, name)
    return found[0] if found else None
