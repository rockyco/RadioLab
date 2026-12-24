# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""View messages: one per view frame, the same for every backend (math, rtl, board, reference).

Wire form: a 4-byte little-endian header length, the UTF-8 JSON header, then the optional body.
The header carries ``v`` (= 1), ``view``, ``block``, ``packet``, ``basis`` (``model`` | ``RTL`` |
``board`` | ``reference``: an open-source receiver installed locally | ``recording``: data shown as it was recorded), ``t`` (session sample index), and, with a body, ``shape`` and ``dtype`` (``f32`` | ``u8``).
A view message with ``withheld`` (and no body) says this backend gives no data for the view, and why; the page
shows the reason in the view's place and never counts the packet as missed.
The ``session`` message opens a stream: it carries the graph JSON and the backends available with
their throughput, and has no basis; a ``status`` message (no basis, no body) answers a browser command
(``processing``, ``ready`` or ``refused`` with its reason). The browser tells backends apart only by ``basis``.
A message may carry ``keep``: the per-sample data it was reduced from (an envelope's |x|, float32), sent to the view
server only. :func:`encode` takes it as an array in the header and appends its bytes after the body (the header then
holds its length in samples); the server cuts it off with :func:`strip` and keeps it for the slices a zoom asks for
(``views.slices``), so it never reaches a browser.
"""
from __future__ import annotations

import json
import math

VERSION = 1
VIEWS = ("spectrum", "waterfall", "persistence", "constellation", "correlation", "packets", "envelope", "bytes",
         "estimates", "media", "decision",
         "map", "plan", "profile", "timeline",       # a chart with two axes: an image, lines and marks (web/plots.js chart)
         "raster", "segments", "tiles")   # the glances of data blocks: octets, spans with sizes, verdict tiles
SESSION = "session"
STATUS = "status"   # the server's state after a browser command: processing | ready | refused, with a message (or busy: a refused visitor, with the cap)
BASES = ("model", "RTL", "board", "reference", "recording")   # recording: data as it was recorded, nothing of ours computed it
DTYPES = {"f32": 4, "u8": 1}
KEEP_SIZE = 4      # a kept sample: float32
# A row judged against an estimate (another receiver's output, not the stimulus's truth) agrees or disagrees with
# it; only a truth reference reads pass or fail (the core rule, 2026-12-18), on every profile.
REFERENCE_KINDS = ("truth", "estimate")
ESTIMATE_VERDICTS = {"pass": "agrees", "fail": "disagrees", "no_tolerance": "not_judged"}
# A row's verdicts: judged (pass/fail; agrees/disagrees against an estimate); 'no_tolerance' (a declared null);
# 'not_judged' (a value is there, or its record says why the packet was refused by design, but nothing judges it:
# no tolerance for this packet); 'could_not_run' (a value or reference that does not exist, no known cause).
VERDICTS = ("pass", "fail", "agrees", "disagrees", "no_tolerance", "not_judged", "could_not_run")
# A row against an estimate is never passed or failed: it agrees, disagrees, is not judged, or could not run.
ESTIMATE_ALLOWED = ("agrees", "disagrees", "not_judged", "could_not_run")


def _estimate_rows(header: dict) -> None:
    for r in header.get("rows") or []:
        if isinstance(r, dict) and r.get("reference_kind") == "estimate" and "verdict" in r \
                and r["verdict"] not in ESTIMATE_ALLOWED:
            said = ESTIMATE_VERDICTS.get(r["verdict"], "not_judged")
            raise ValueError(f"estimates row {r.get('name')!r} is judged against an estimate: its verdict is "
                             f"{said!r}, never {r['verdict']!r}")


def _check(header: dict, body: bytes | None) -> None:
    if header.get("v") != VERSION:
        raise ValueError(f"unsupported protocol version {header.get('v')!r}")
    view = header.get("view")
    if view in (SESSION, STATUS):
        if body is not None:
            raise ValueError(f"a {view} message has no body")
        return
    if view not in VIEWS:
        raise ValueError(f"unknown view {view!r}; expected one of {VIEWS}")
    if header.get("basis") not in BASES:
        raise ValueError(f"basis must be one of {BASES}, got {header.get('basis')!r}")
    drawn = header.get("bases")          # one drawing from more than one source: every basis it draws, its own first
    if drawn is not None and not (isinstance(drawn, list) and len(set(map(str, drawn))) == len(drawn) > 1 and drawn[0] == header["basis"]
                                  and all(b in BASES for b in drawn)):
        raise ValueError(f"bases must list two or more of {BASES}, the message's basis first, got {drawn!r}")
    if view == "estimates":
        _estimate_rows(header)
    if body is None:
        return
    dtype, shape = header.get("dtype"), header.get("shape")
    if dtype not in DTYPES:
        raise ValueError(f"dtype must be one of {tuple(DTYPES)}, got {dtype!r}")
    if not isinstance(shape, list) or not all(isinstance(d, int) and d >= 0 for d in shape):
        raise ValueError(f"shape must be a list of non-negative ints, got {shape!r}")
    keep = header.get("keep", 0)
    if not isinstance(keep, int) or isinstance(keep, bool) or keep < 0:
        raise ValueError(f"keep must be a non-negative int, got {keep!r}")
    want = math.prod(shape) * DTYPES[dtype] + KEEP_SIZE * keep
    if len(body) != want:
        raise ValueError(f"body is {len(body)} bytes; shape {shape} of {dtype} needs {want}")


def encode(view: str, header: dict, body: bytes | None = None) -> bytes:
    """Return the wire bytes of one view message; refuse (ValueError) a malformed one."""
    h = dict(header)
    h["v"] = VERSION
    h["view"] = view
    body = None if body is None else bytes(body)
    if h.get("keep") is not None and not isinstance(h["keep"], int):   # the per-sample data behind the body
        tail = bytes(memoryview(h["keep"]).cast("B"))
        if len(tail) % KEEP_SIZE:
            raise ValueError("keep is not float32 samples")
        h["keep"], body = len(tail) // KEEP_SIZE, (body or b"") + tail
    elif h.get("keep") is None:
        h.pop("keep", None)
    _check(h, body)
    hb = json.dumps(h, separators=(",", ":")).encode("utf-8")
    return len(hb).to_bytes(4, "little") + hb + (body or b"")


def decode(data: bytes) -> tuple[dict, bytes | None]:
    """Invert :func:`encode`: return ``(header, body)``, body None when absent."""
    if len(data) < 4:
        raise ValueError("message shorter than its length prefix")
    n = int.from_bytes(data[:4], "little")
    if 4 + n > len(data):
        raise ValueError(f"header length {n} runs past the {len(data)}-byte message")
    try:
        header = json.loads(data[4:4 + n].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError(f"header is not UTF-8 JSON: {e}") from None
    if not isinstance(header, dict):
        raise ValueError("header is not a JSON object")
    body = data[4 + n:] or None
    _check(header, body)
    k = KEEP_SIZE * header.pop("keep", 0)
    return header, (body[:len(body) - k] or None) if k else body


def strip(data: bytes, header: dict | None = None, **mark) -> tuple[bytes, dict, bytes]:
    """``(wire, header, kept)``: the message without its ``keep`` samples (``mark`` added to its header), the header,
    and the samples' float32 bytes (empty when it carries none)."""
    h = dict(header if header is not None else peek(data))
    k = KEEP_SIZE * h.pop("keep", 0)
    if not k and not mark:
        return data, h, b""
    n = int.from_bytes(data[:4], "little")
    h.update(mark)
    hb = json.dumps(h, separators=(",", ":")).encode("utf-8")
    return len(hb).to_bytes(4, "little") + hb + data[4 + n:len(data) - k], h, data[len(data) - k:] if k else b""


def peek(data: bytes) -> dict:
    """The header alone, unchecked (for pacing a stream already encoded)."""
    n = int.from_bytes(data[:4], "little")
    return json.loads(data[4:4 + n].decode("utf-8"))
