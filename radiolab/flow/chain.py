# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""A chain file, application-neutral: the blocks of a run and their wiring, as data (schema ``radiolab.chain/1``).

    {"schema": "radiolab.chain/1",
     "blocks": [{"name": "channel", "kind": "channel", "params": {"snr_db": 20}}, ...],
     "edges":  [{"src": "tx.samples", "dst": "channel.in"}, ...]}

``faults(chain, registry, required)`` names every fault it finds (an empty list: the chain is good): the schema, the
size bound, an unknown kind, a duplicate name, a param that is not a knob of its kind or is outside the knob's range,
an endpoint that is not ``block.port`` or names an unknown block or port, a dtype or rate mismatch (or, across rec
ports that both name their fields, a field mismatch), an input
connected twice or left unconnected, a cycle, and a block the profile's hooks require that is missing (or of another
kind). ``build`` makes the Graph of a good chain, blocks and edges in the file's order; ``check`` raises
``ChainError`` (a ValueError) carrying the faults.
"""
from __future__ import annotations

import json
from pathlib import Path

from ..core import Graph
from ..core.jsonin import parse_json
from .registry import Registry, out_of_range

SCHEMA = "radiolab.chain/1"
MAX_BLOCKS = 16                 # a chain's size bound (the page's canvas, and a visitor's run)
MAX_EDGES = 4 * MAX_BLOCKS


class ChainError(ValueError):
    def __init__(self, faults: list[str]) -> None:
        super().__init__("; ".join(faults))
        self.faults = list(faults)


def load(path: Path) -> dict:
    """A chain file's content; ChainError names a file that cannot be read or is not JSON."""
    try:
        text = Path(path).read_text()
    except FileNotFoundError:
        raise ChainError([f"{path}: no such file"]) from None
    except OSError as e:
        raise ChainError([f"{path}: cannot be read ({e.strerror or e})"]) from None
    try:
        return parse_json(text)
    except ValueError as e:
        where = f"{e.msg}, line {e.lineno} column {e.colno}" if isinstance(e, json.JSONDecodeError) else str(e)
        raise ChainError([f"{path}: not JSON ({where})"]) from None


def _split(endpoint) -> tuple[str, str] | None:
    if not isinstance(endpoint, str):
        return None
    block, sep, port = endpoint.partition(".")
    return (block, port) if sep and block and port and "." not in port else None


def faults(chain, registry: Registry, required: dict[str, str] | None = None) -> list[str]:
    """Every fault of ``chain``; ``required`` = {block name: why the profile needs it}, each of the kind of its name."""
    if not isinstance(chain, dict):
        return [f"a chain is a JSON object, not {type(chain).__name__}"]
    if chain.get("schema") != SCHEMA:
        return [f"schema {chain.get('schema')!r}: expected {SCHEMA!r}"]
    blocks, edges = chain.get("blocks"), chain.get("edges")
    if not isinstance(blocks, list) or not isinstance(edges, list):
        return ["a chain has a 'blocks' list and an 'edges' list"]
    if len(blocks) > MAX_BLOCKS or len(edges) > MAX_EDGES:
        return [f"size: {len(blocks)} blocks and {len(edges)} edges; at most {MAX_BLOCKS} blocks and {MAX_EDGES} edges"]
    out: list[str] = []
    kinds: dict[str, object] = {}                 # block name -> its Kind (blocks with a known kind only)
    for i, b in enumerate(blocks):
        if not isinstance(b, dict) or not isinstance(b.get("name"), str) or not isinstance(b.get("kind"), str):
            out.append(f"block {i}: needs a 'name' and a 'kind' (strings)")
            continue
        name, kind = b["name"], registry.get(b["kind"])
        if not name or "." in name:
            out.append(f"block {name!r}: a name is non-empty and has no '.'")
        if name in kinds or any(o.get("name") == name for o in blocks[:i] if isinstance(o, dict)):
            out.append(f"duplicate name {name!r}")
            continue
        if kind is None:
            out.append(f"block {name!r}: unknown kind {b['kind']!r} (kinds: {sorted(k.name for k in registry.kinds)})")
            continue
        kinds[name] = kind
        params = b.get("params", {})
        if not isinstance(params, dict):
            out.append(f"block {name!r}: params is an object")
            continue
        for p, v in params.items():
            knob = kind.knob(p)
            if knob is None:
                out.append(f"{name}.{p}: not a knob of kind {kind.name!r} (knobs: {[k['name'] for k in kind.knobs]})")
            elif (why := out_of_range(knob, v)) is not None:
                out.append(f"{name}.{p} = {v!r}: {why}")
    driven: dict[tuple[str, str], str] = {}
    succ: dict[str, set[str]] = {n: set() for n in kinds}
    for e in edges:
        src, dst = (e.get("src"), e.get("dst")) if isinstance(e, dict) else (None, None)
        s, d = _split(src), _split(dst)
        if s is None or d is None:
            out.append(f"edge {e!r}: src and dst are 'block.port'")
            continue
        if s[0] not in kinds or d[0] not in kinds:
            declared = {b.get("name") for b in blocks if isinstance(b, dict)}
            unknown = [x for x in (s[0], d[0]) if x not in declared]
            if unknown:
                out.append(f"edge {src} -> {dst}: unknown block {unknown[0]!r}")
            continue                              # a block of an unknown kind: already named above
        op = next((p for p in kinds[s[0]].outputs if p.name == s[1]), None)
        ip = next((p for p in kinds[d[0]].inputs if p.name == d[1]), None)
        if op is None:
            out.append(f"edge {src} -> {dst}: unknown port {src} (outputs of {kinds[s[0]].name}: "
                       f"{[p.name for p in kinds[s[0]].outputs]})")
        if ip is None:
            out.append(f"edge {src} -> {dst}: unknown port {dst} (inputs of {kinds[d[0]].name}: "
                       f"{[p.name for p in kinds[d[0]].inputs]})")
        if op is None or ip is None:
            continue
        if op.dtype != ip.dtype:
            out.append(f"edge {src} -> {dst}: dtype mismatch ({src} is {op.dtype}, {dst} is {ip.dtype})")
        elif op.rate_hz is not None and ip.rate_hz is not None and op.rate_hz != ip.rate_hz:
            out.append(f"edge {src} -> {dst}: rate mismatch ({src} at {op.rate_hz:g} Hz, {dst} at {ip.rate_hz:g} Hz)")
        elif op.fields and ip.fields and tuple(op.fields) != tuple(ip.fields):
            out.append(f"edge {src} -> {dst}: field mismatch ({src} carries {list(op.fields)}, {dst} reads "
                       f"{list(ip.fields)})")
        if d in driven:
            out.append(f"input {dst} is connected twice (from {driven[d]} and {src})")
        driven[d] = src
        succ[s[0]].add(d[0])
    for name, kind in kinds.items():
        for p in kind.inputs:
            if (name, p.name) not in driven:
                out.append(f"input {name}.{p.name} is not connected")
    cyc = _cycle(succ)
    if cyc:
        out.append(f"cycle: {' -> '.join(cyc)}")
    for name, why in (required or {}).items():
        b = next((b for b in blocks if isinstance(b, dict) and b.get("name") == name), None)
        if b is None:
            out.append(f"missing block {name!r} (kind {name!r}): the profile needs it ({why})")
        elif b.get("kind") != name:
            out.append(f"block {name!r} is of kind {b.get('kind')!r}: the profile needs kind {name!r} ({why})")
    return out


def _cycle(succ: dict[str, set[str]]) -> list[str] | None:
    state: dict[str, int] = {}
    path: list[str] = []

    def visit(n: str) -> list[str] | None:
        state[n] = 1
        path.append(n)
        for m in sorted(succ.get(n, ())):
            if state.get(m) == 1:
                return path[path.index(m):] + [m]
            if m not in state and (c := visit(m)):
                return c
        path.pop()
        state[n] = 2
        return None

    for n in succ:
        if n not in state and (c := visit(n)):
            return c
    return None


def check(chain, registry: Registry, required: dict[str, str] | None = None) -> dict:
    found = faults(chain, registry, required)
    if found:
        raise ChainError(found)
    return chain


def build(chain: dict, registry: Registry) -> Graph:
    """The Graph of a checked chain: blocks and edges in the file's order."""
    g = Graph()
    for b in chain["blocks"]:
        g.add(registry.get(b["kind"]).block(b["name"], b.get("params")))
    for e in chain["edges"]:
        g.connect(e["src"], e["dst"])
    return g


def front(chain: dict, block: str) -> dict:
    """The part of ``chain`` in front of ``block``: its ancestors (name and kind) and the edges into them and it."""
    ups: dict[str, set[str]] = {}
    for e in chain["edges"]:
        ups.setdefault(e["dst"].split(".")[0], set()).add(e["src"].split(".")[0])
    seen, stack = set(), [block]
    while stack:
        for u in ups.get(stack.pop(), ()):
            if u not in seen:
                seen.add(u)
                stack.append(u)
    kinds = {b["name"]: b["kind"] for b in chain["blocks"]}
    return {"blocks": sorted((n, kinds.get(n)) for n in seen),
            "edges": sorted((e["src"], e["dst"]) for e in chain["edges"] if e["dst"].split(".")[0] in seen | {block})}
