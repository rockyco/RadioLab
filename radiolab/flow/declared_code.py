# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""A declared chain's Code listings (draft 8, R12; the user's rule 0d2: every Code button opens code).

The declaration names where its code lives: ``design.source`` {repo, commit} and, per kind, ``code`` [{file,
function[, lines [a, b]]}] or ``code`` null beside ``code_reason``. The listing is read from a checkout of that repo at
exactly that commit (the caller names the checkout; the core names no application). ``faults`` refuses a commit
mismatch, a missing file, a function the file does not define and a ``lines`` range outside its function's span;
``listings`` gives each block its listing ({title, parts [{name, file, start, end, code}]}) or its stated reason
({reason}). The static replay embeds the same listings at export, from the pinned checkout.
"""
from __future__ import annotations

import ast
from pathlib import Path


class Refused(ValueError):
    """A declaration's code that the checkout does not hold as declared."""


def head(checkout: Path) -> str | None:
    """The checkout's HEAD commit, read from its git directory (no subprocess), or None."""
    git = checkout / ".git"
    if git.is_file():                                   # a worktree: 'gitdir: <path>'
        git = (checkout / git.read_text().split(":", 1)[1].strip()).resolve()
    try:
        ref = (git / "HEAD").read_text().strip()
    except OSError:
        return None
    if not ref.startswith("ref: "):
        return ref
    name = ref[5:]
    for base in (git, (git / "commondir").exists() and (git / (git / "commondir").read_text().strip()).resolve()):
        if base and (base / name).exists():
            return (base / name).read_text().strip()
        packed = base / "packed-refs" if base else None
        if packed and packed.exists():
            for line in packed.read_text().splitlines():
                if line.endswith(" " + name):
                    return line.split()[0]
    return None


def _function(tree: ast.AST, name: str):
    return next((n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                 and n.name == name), None)


def _kinds(decl: dict) -> dict:
    return {k["name"]: k for k in decl.get("kinds", [])}


def faults(decl: dict, checkout: Path | None) -> list[str]:
    """Why ``checkout`` cannot list ``decl``'s code as declared ([] when it can, or when no kind declares code)."""
    coded = [k for k in decl.get("kinds", []) if k.get("code")]
    if not coded:
        return []
    src = (decl.get("design") or {}).get("source") or {}
    if checkout is None:
        return [f"no checkout of {src.get('repo')} at {src.get('commit')} to list the code from"]
    got, want = head(checkout), str(src.get("commit") or "")
    if not got or not want or not got.startswith(want) and not want.startswith(got):
        return [f"the checkout {checkout} is at {got}, the declaration's source at {want}: refused"]
    out, trees = [], {}
    for k in coded:
        for e in k["code"]:
            f = checkout / e["file"]
            if e["file"] not in trees:
                try:
                    trees[e["file"]] = ast.parse(f.read_text())
                except (OSError, SyntaxError) as x:
                    trees[e["file"]] = None
                    out.append(f"kind {k['name']!r}: {e['file']} cannot be read ({type(x).__name__})")
            if trees[e["file"]] is None:
                continue
            fn = _function(trees[e["file"]], e["function"])
            if fn is None:
                out.append(f"kind {k['name']!r}: {e['file']} defines no function {e['function']!r}")
            elif e.get("lines") and not fn.lineno <= e["lines"][0] <= e["lines"][1] <= fn.end_lineno:
                out.append(f"kind {k['name']!r}: lines {e['lines']} sit outside {e['function']} "
                           f"({fn.lineno}-{fn.end_lineno} in {e['file']})")
    return out


def listings(decl: dict, checkout: Path | None) -> dict:
    """{block: {title, parts} | {reason}} for every block; ``Refused`` naming every fault first."""
    found = faults(decl, checkout)
    if found:
        raise Refused("; ".join(found))
    src, kinds, out = (decl.get("design") or {}).get("source") or {}, _kinds(decl), {}
    where = f"{src.get('repo')}@{str(src.get('commit'))[:7]}"
    for b in decl.get("blocks", []):
        k = kinds[b["kind"]]
        if not k.get("code"):
            out[b["name"]] = {"reason": k.get("code_reason") or "no code is declared for this block"}
            continue
        parts = []
        for e in k["code"]:
            text = (checkout / e["file"]).read_text()
            fn = _function(ast.parse(text), e["function"])
            a, z = e.get("lines") or (fn.lineno, fn.end_lineno)
            body = "".join(text.splitlines(keepends=True)[a - 1:z])
            parts.append({"name": e["function"], "file": f"{where}/{e['file']}", "start": a, "end": z, "code": body})
        out[b["name"]] = {"title": f"{b['name']}: the code it runs", "parts": parts,
                          **({"note": k["code_note"]} if k.get("code_note") else {})}
    return out
