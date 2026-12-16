# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The public tier's code listings: what a Code view may show a visitor, application-neutral.

``strip(code)`` removes, by Python's own tokenizer (never a regex, which breaks on a ``#`` inside a string), every
comment, every docstring (a string that is a statement of its own) and every tuned number (a numeric literal other
than 0, 1 and 2, shown as ``...``, as the export curates the private receiver). ``public(listing)`` applies it to
every part of a listing and drops what places the code in the repository: the qualified name (``f.<locals>.g``)
becomes the function's own name, and the file and line range go. ``public(listing, hides)`` also drops every part
named in ``hides`` (a profile's declared names, e.g. its request glue) or whose stripped code names one. A module
path of this package in the code (``from <package>.models.x.y import f``, ``<package>/models/x.py``) becomes its last
name (``from y import f``, ``x.py``): the repository's layout is not the visitor's.
"""
from __future__ import annotations

import io
import keyword
import re
import tokenize

PLAIN = frozenset({"0", "1", "2"})        # structure, not tuning: an index, a pair, a half
DROP = ("file", "start", "end")
PACKAGE = __name__.split(".")[0]           # this package's own name: its module paths place code in the repository
MODULE = re.compile(rf"(?<![\w.]){re.escape(PACKAGE)}(?:\.\w+)+|(?<![\w./]){re.escape(PACKAGE)}/[\w./-]*[\w-]")
SKIP = frozenset({tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.COMMENT})


def _docstrings(toks: list) -> set[int]:
    """Indexes of the STRING tokens that are a statement of their own (a docstring, or a bare string)."""
    out, start = set(), True        # ``start``: the previous significant token ended a logical line
    for i, t in enumerate(toks):
        if t.type in SKIP:
            start = start or t.type in (tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT)
            continue
        if start and t.type == tokenize.STRING:
            j = i + 1
            while j < len(toks) and toks[j].type in (tokenize.STRING, tokenize.NL, tokenize.COMMENT):
                j += 1                      # implicitly concatenated parts belong to the same docstring
            if j >= len(toks) or toks[j].type in (tokenize.NEWLINE, tokenize.ENDMARKER):
                out.update(k for k in range(i, j) if toks[k].type == tokenize.STRING)
        start = False
    return out


def strip(code: str) -> str:
    """``code`` without its comments, docstrings and tuned numbers; a body left empty gets ``...``."""
    import textwrap
    src = textwrap.dedent(code)
    toks = list(tokenize.generate_tokens(io.StringIO(src).readline))
    docs = _docstrings(toks)
    lines = src.splitlines(keepends=True)
    edits = []                              # (row, col0, col1, replacement), applied right to left
    for i, t in enumerate(toks):
        if t.type == tokenize.COMMENT or i in docs:
            if t.start[0] == t.end[0]:
                edits.append((t.start[0], t.start[1], t.end[1], ""))
            else:                           # a multi-line docstring: its first row keeps the indent, the rest go
                edits.append((t.start[0], t.start[1], len(lines[t.start[0] - 1].rstrip("\r\n")), ""))
                for r in range(t.start[0] + 1, t.end[0] + 1):
                    edits.append((r, 0, t.end[1] if r == t.end[0] else len(lines[r - 1].rstrip("\r\n")), ""))
        elif t.type == tokenize.NUMBER and t.string not in PLAIN:
            edits.append((t.start[0], t.start[1], t.end[1], "..."))
    for row, a, b, new in sorted(edits, reverse=True):
        s = lines[row - 1]
        lines[row - 1] = s[:a] + new + s[b:]
    edited = {e[0] for e in edits}
    out, prev = [], ""
    for row, s in enumerate(lines, 1):
        body = s.rstrip()
        if not body:
            if row not in edited and out and out[-1]:
                out.append("")              # the code's own blank line, once
            continue                        # a line that held only a comment or a docstring
        if prev.endswith(":") and _indent(body) <= _indent(prev) and not _clause(body):
            out.append(" " * (_indent(prev) + 4) + "...")   # the body was its docstring alone
        out.append(body)
        prev = body
    while out and not out[-1]:
        out.pop()
    if prev.endswith(":"):
        out.append(" " * (_indent(prev) + 4) + "...")
    return "\n".join(out) + "\n"


def _indent(s: str) -> int:
    return len(s) - len(s.lstrip())


def _clause(s: str) -> bool:
    """A line that continues its compound statement (else, elif, except, finally) rather than its body."""
    w = s.strip().split()
    return bool(w) and w[0].rstrip(":") in ("else", "elif", "except", "finally")


def names(code: str, hides) -> list[str]:
    """The names of ``hides`` (dotted names allowed: ``W.GAP``) that ``code`` uses, each as a whole name."""
    return [n for n in hides if re.search(r"(?<![\w.])" + re.escape(n) + r"(?!\w)", code)]


def unpath(code: str) -> str:
    """``code`` with each module path of this package cut to its last name (a dotted path) or file (a path)."""
    return MODULE.sub(lambda m: re.split(r"[./]", m[0])[-1] if "/" not in m[0] else m[0].rsplit("/", 1)[-1], code)


def public(listing: dict | None, hides=()) -> dict | None:
    """A listing as the public tier serves it: every part stripped, no qualified name, no repository path, and no
    part named in ``hides`` or whose code names one."""
    if not listing:
        return listing
    parts = []
    for p in listing.get("parts", []):
        name, code = str(p.get("name", "")).rsplit(".", 1)[-1], unpath(strip(p.get("code", "")))
        if name in hides or names(code, hides):
            continue
        q = {k: v for k, v in p.items() if k not in DROP}
        parts.append({**q, "name": name, "code": code})
    return {**listing, "parts": parts}
