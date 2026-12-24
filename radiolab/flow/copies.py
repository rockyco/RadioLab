# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Check (a) of 0d2 (settled by the coordinator, 2026-12-19): no block sends view data identical to that of ANY upstream
block (any ancestor in the graph) in the same packet, unless it declares why. Distance does not decide it: a detector
drawing the prefilter's samples two blocks up is a copy.

The two declarations, each ``{of: X}`` on the block's kind (a Kind's ``declares``, a declared chain's kind entry):

- ``passthrough {of: X}``: its output is X's carried on; it draws only its marks over X's panel, labelled;
- ``reproduces {of: X}``: a receiver or judge whose job is to reproduce X, so equality is its success; its view is
  labelled "<block>: equals <X> (decoded)", and any difference from X is flagged (``reproduction``).

``X`` names a block of the chain, or a kind (every block of that kind). A block excused for X may also equal any
other block that sent X's data: their equality is X's data, not a copy of theirs."""
from __future__ import annotations

import hashlib
import json

RELATIONS = ("passthrough", "reproduces")
DATA_KEYS = ("columns", "rows")     # a table or grid view carries its data in its header, with no body


def view_data(h: dict, body) -> bytes | None:
    """The data a view sends: its body, or a table's header rows (and columns) in canonical JSON; None when it sends
    neither (a withheld or absent view)."""
    if body is not None and len(body):
        return bytes(body)
    data = {k: h[k] for k in DATA_KEYS if (h or {}).get(k)}
    return json.dumps(data, sort_keys=True, default=str).encode() if data else None


def upstream_of(graph_json: dict) -> dict:
    """{block: every block upstream of it (its ancestors)} of a graph's JSON (edges 'block.port' -> 'block.port')."""
    feeds: dict = {}
    for e in graph_json.get("edges", ()):
        src, dst = e["src"].split(".")[0], e["dst"].split(".")[0]
        if src != dst:
            feeds.setdefault(dst, set()).add(src)
    out = {}
    for b in feeds:
        seen, todo = set(), list(feeds[b])
        while todo:
            u = todo.pop()
            if u not in seen and u != b:
                seen.add(u)
                todo.extend(feeds.get(u, ()))
        out[b] = seen
    return out


def declared_of(blocks, declares) -> dict:
    """{block: {relation: the blocks X it names}} over a chain's ``blocks`` [{name, kind}], ``declares(kind)`` the
    kind's declaration dict (or None)."""
    out: dict = {}
    for b in blocks:
        d = declares(b["kind"]) or {}
        for rel in RELATIONS:
            of = (d.get(rel) or {}).get("of") if isinstance(d.get(rel), dict) else None
            if of:
                xs = {x["name"] for x in blocks if of in (x["name"], x["kind"])}
                out.setdefault(b["name"], {}).setdefault(rel, set()).update(xs)
    return out


def excuses_of(declared: dict) -> dict:
    """{block: the blocks whose data it may send}: its passthrough and reproduces targets."""
    return {b: set().union(*rels.values()) for b, rels in declared.items()}


def copy_fault(seen: dict, view: str, h: dict, body, excuses=None, upstream=None) -> str | None:
    """Check (a): ``h['block']``'s view data (``view_data``: samples, or a table's rows) identical, byte for byte, to
    an ancestor's (``upstream[block]``) in the same packet (the same frame, for a view of a frame that spans packets: a media frame), the block declaring neither
    passthrough nor reproduces of a block that sent it. ``seen`` {(unit, digest): {block: view}} carries across one
    stream."""
    b, data = (h or {}).get("block"), view_data(h, body)
    if b is None or data is None or (h or {}).get("withheld"):
        return None
    unit = ("frame", h["frame"]) if h.get("frame") is not None else ("packet", h.get("packet"))
    key = (unit, hashlib.sha256(data).hexdigest())
    sent = seen.setdefault(key, {})
    sent.setdefault(b, view)
    first = next((u for u in sent if u != b and u in (upstream or {}).get(b, ())), None)
    if first is None or (excuses or {}).get(b, set()) & set(sent):
        return None
    return (f"{b}.{view} sends {first}'s {sent[first]} data byte for byte ({unit[0]} {unit[1]}); {first} is upstream of "
            f"it and {b} declares neither passthrough nor reproduces of it")


def copy_faults(msgs, excuses=None, upstream=None) -> list[str]:
    """Every check-(a) fault of a stream of (view, header, body) messages."""
    seen: dict = {}
    return [f for v, h, body in msgs if (f := copy_fault(seen, v, h, body, excuses, upstream))]


def reproduction(last: dict, view: str, h: dict, body, of: set, titles) -> dict | None:
    """The header fields of a ``reproduces`` block's view against X's last view of that name (and frame): its label
    "<block>: equals <X> (decoded)", or the difference flagged (``differs``: the bytes that differ). None while X has
    sent no such view. ``last`` {(block, view, frame): body} carries across one stream; X's own views are recorded by
    the caller (``remember``)."""
    b, frame = h.get("block"), h.get("frame")
    x = next((u for u in sorted(of) if (u, view, frame) in last), None)
    if x is None or body is None or h.get("withheld") or h.get("partial"):     # partial: more of it is still to come
        return None
    mine, theirs = bytes(body), last[(x, view, frame)]
    if mine == theirs:
        return {"label": f"{titles(b)}: equals {titles(x)} (decoded)"}
    n = sum(p != q for p, q in zip(mine, theirs)) + abs(len(mine) - len(theirs))
    return {"label": f"{titles(b)}: differs from {titles(x)} in {n} of {len(theirs)} B (decoded)", "differs": n}


def remember(last: dict, view: str, h: dict, body) -> None:
    if body is not None and h.get("block") is not None and not h.get("withheld"):
        last[(h["block"], view, h.get("frame"))] = bytes(body)
