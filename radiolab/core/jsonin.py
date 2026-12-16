# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""One guarded JSON parse for whatever arrives from outside (a stream command, a POST body, an update source).

``parse_json`` is ``json.loads`` that only ever fails with ``ValueError``: a document nested past ``MAX_DEPTH`` is
refused before it reaches code that walks it recursively, and the parser's own ``RecursionError`` (``"[" * 60000``)
is never let out, so a reader thread or a request handler cannot be killed by a document's shape.
"""
from __future__ import annotations

import json

MAX_DEPTH = 32      # a chain, a preset or a command nests a few levels; far past this is never a real document


def parse_json(text: str | bytes):
    """The document in ``text``; ``ValueError`` (``JSONDecodeError`` and ``UnicodeDecodeError`` are ones) on bad
    JSON, bad UTF-8 or nesting past ``MAX_DEPTH``."""
    try:
        doc = json.loads(text)
    except RecursionError:
        raise ValueError(f"JSON nested past {MAX_DEPTH} levels") from None
    stack = [(doc, 1)]
    while stack:
        node, depth = stack.pop()
        kids = node.values() if isinstance(node, dict) else node if isinstance(node, list) else ()
        for kid in kids:
            if isinstance(kid, (dict, list)):
                if depth >= MAX_DEPTH:
                    raise ValueError(f"JSON nested past {MAX_DEPTH} levels")
                stack.append((kid, depth + 1))
    return doc
