# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The Code tab: the Python a block or an RX stage runs, read-only, from the public models only.

``block_listing(live, block, backend)`` is the function the session's graph runs for that block on that backend
(its ``math`` function when the backend runs elsewhere: the RTL on the gateway, the receiver on the board, which
are never shown) plus the public model functions it calls. ``stage_listing(stage)`` is the receiver model's own
functions behind one coarse RX stage, CURATED (``models/wifi/rx_code.json``, written by the export): the real
functions' structure, with their docstrings, comments and tuned numbers (shown as ``...``) removed; the receiver
itself runs on AlgoSilicon's server and is never served. Only functions named in this file are served, looked up
by block or stage name: no path or name from a request reaches ``inspect``. A public listing is a function's
source with its file (relative to the package) and line range; a curated one says so (``curated``: true).

Under the open textbook receiver (``RADIOLAB_RX``, ``models/private.py``) the receiver is in this repository: the rx
listings are its own stage functions (``models/wifi/rx_open.py`` and the codes it calls, ``rx_open_codes.py``) as plain
source, never ``rx_code.json``, for every stage including the six described-only ones (their rule is about
AlgoSilicon's receiver; the open one is in this repository); the hosted public tier strips them as it strips every
listing (``views/curate.public``, ``demos/wifi_public.py``).
"""
from __future__ import annotations

import inspect
from pathlib import Path

import json

from ..models import private
from ..models.wifi import channel as channel_model
from ..models.wifi import tx_model
from ..views import compute
from . import wifi as W
from . import wifi_media, wifi_request, wifi_stages, wifi_verdicts

ROOT = Path(__file__).resolve().parents[1]          # the radiolab package
ELSEWHERE = {"rtl": "the RTL behind this block is not shown: it is simulated on AlgoSilicon's servers, and its "
                    "outputs are compared with this model",
             "board": "the receiver behind this block runs on the ZU67DR board and is not shown; its outputs are "
                      "compared with this model"}

# the request glue (review 4): what turns the page's settings into the RTL service's requests and its answers into
# rows, not the model a visitor evaluates. The public tier's Code view shows none of it (views.curate.public drops a
# part named here or whose code names one); the private tier lists it whole. The words audit reads this list.
PUBLIC_HIDES = ("tx_requests", "request_channel", "compare_rtl", "case_cfg", "W.GAP")

# what each block function calls, by the function's name (the graph's own functions are found on the graph)
HELPERS = {
    "tx": [wifi_request.payload, tx_model.transmit],
    "tx_requests": [wifi_request.request_sent, wifi_request.request_payloads, wifi_request.payload, tx_model.transmit],
    "channel": [channel_model.apply, channel_model.taps],
    "multipath": [channel_model.taps, channel_model._multipath],
    "request_channel": [wifi_request.request_sent, wifi_request.packet_words, channel_model.apply],
    "rx": [W._decode_math, W.decode_bytes, wifi_stages.receive],
    "compare": [compute.packet_row, W.fcs_ok],
    "compare_rtl": [wifi_verdicts.vs_model, compute.packet_row, W.fcs_ok],
    "mac": [wifi_media.mpdus, wifi_media.media.fragments, wifi_media.msdu],
    "mac_rx": [W.fcs_ok, wifi_media.receive, wifi_media.fcs_check, wifi_media.mac_fields, wifi_media.app_check],
}

# the receiver model's functions behind each coarse stage (rx_stages.json), curated by the export (rx_code.json);
# front-end and the six described-only stages have none
CURATED_FILE = ROOT / "models/wifi/rx_code.json"
# absent in the open edition (it is AlgoSilicon's): every RX stage then lists the open receiver's own code
CURATED = json.loads(CURATED_FILE.read_text())["stages"] if CURATED_FILE.is_file() else {}
CURATED_NOTE = ("curated from AlgoSilicon's receiver model, which runs on its server: the functions' structure as "
                "they are; docstrings, comments and tuned numbers (shown as ...) removed")
STAGES = {"front-end": [], **{k: [] for k in ("demap", "deinterleave", "bcc", "ldpc", "fcs", "control")}, **CURATED}
NOTES = {"front-end": "the model takes the received samples as one buffer; it has no code of its own here"}
# stages whose model code carries the RTL's configuration (word widths, metric sizes, pattern tables): the Code
# tab shows their description only under AlgoSilicon's receiver (user ruling 2026-12-08); under the open receiver it
# shows the open receiver's own code for them (OPEN_STAGES)
DESCRIBED_ONLY = frozenset({"demap", "deinterleave", "bcc", "ldpc", "fcs", "control"})
DESCRIBED_NOTE = "this stage's model code carries the implementation's configuration and is not shown"
# the open textbook receiver's functions behind the same coarse stages (models/wifi/rx_open.py), by name
OPEN_STAGES = {"detect": ["packet_detect", "fine_timing"], "cfo": ["coarse_cfo", "fine_cfo", "derotate"],
               "ofdm": ["fft_symbol"], "chest": ["chest_lltf", "chest_htltf", "chest_joint"],
               "eq/pilot": ["pilot_track", "phase_line", "equalise"], "descramble": ["descramble"],
               "demap": ["codes.demap"], "deinterleave": ["codes.deinterleave"],
               "bcc": ["codes.depuncture", "codes.viterbi"], "ldpc": ["ldpc_rx", "codes.ldpc_decode"],
               "fcs": ["crc8"], "control": ["parse_lsig", "parse_htsig", "parse_vhtsiga"],
               "output": ["receive"]}     # a dotted name is looked up through rx_open (codes: rx_open_codes)
# the open receiver checks the SIG fields' CRC-8 in its fcs stage; the PSDU's CRC-32 is the compare block's
OPEN_EXTRA = {"fcs": [W.fcs_ok]}
OPEN_NOTE = "the open textbook receiver (models/wifi/rx_open.py, Apache-2.0), one function a stage"
# no receiver runs (RADIOLAB_RX=none, or private without it) and this tree carries no curated copy (the open edition)
NO_CODE_NOTE = (f"no receiver runs here, so no code of this stage runs in this tree; the open textbook receiver's "
                f"(models/wifi/rx_open.py) is listed under {private.RX_ENV}=open. " + wifi_stages.NOTE)
for _stage in OPEN_STAGES:      # the open receiver's stages exist whether or not the curated code is here
    STAGES.setdefault(_stage, [])


def _open_parts(stage: str) -> list[dict] | None:
    """The open receiver's functions behind ``stage`` as plain source, or None when it is not the receiver run."""
    if private.receiver() != private.OPEN:
        return None
    rx_open = private.rx_stages()
    return [_part(open_function(rx_open, n)) for n in OPEN_STAGES.get(stage, [])] + \
        [_part(f) for f in OPEN_EXTRA.get(stage, [])]


def open_function(rx_open, name: str):
    """``name`` (OPEN_STAGES: a fixed table, never a request's) looked up through the open receiver's module."""
    fn = rx_open
    for attr in name.split("."):
        fn = getattr(fn, attr)
    return fn


def _part(fn) -> dict:
    fn = inspect.unwrap(fn)
    lines, start = inspect.getsourcelines(fn)
    path = Path(inspect.getsourcefile(fn)).resolve()
    return {"name": fn.__qualname__, "file": "radiolab/" + path.relative_to(ROOT).as_posix(), "start": start,
            "end": start + len(lines) - 1, "code": "".join(lines)}


def _curated(part: dict) -> dict:
    n = part["code"].count("\n")
    return {"name": part["name"], "file": "AlgoSilicon server (curated)", "start": 1, "end": n, "code": part["code"],
            "curated": True}


def block_listing(live, block: str, backend: str) -> dict | None:
    blocks = {b.name: b for b in live.graph.order()}
    if block not in blocks:
        return None
    fn = blocks[block].backends["math"]          # the code shown is always the public model's
    key = "rx" if block == "rx" else getattr(inspect.unwrap(fn), "__name__", "")
    out = {"title": f"{block}: the Python it runs", "parts": [_part(fn)] + [_part(h) for h in HELPERS.get(key, [])]}
    if key == "rx":
        own = _open_parts("output")
        out["parts"] += own if own is not None else [_curated(p) for p in CURATED.get("output", [])]
        out["note"] = OPEN_NOTE if own is not None else CURATED_NOTE
    if backend in ELSEWHERE and block in ("rx", "compare"):
        out["note"] = ELSEWHERE[backend]
    elif backend == "board":
        out["note"] = "under board this block's views come from the recorded run; this is the model math runs"
    return out


def _mac_code(module: str):
    def code() -> dict:
        import importlib
        return importlib.import_module(f".{module}", __package__).CODE
    return code


MAC_INSIDES = {"mac": _mac_code("wifi_mac_tx_inside"), "mac_rx": _mac_code("wifi_mac_inside")}   # the MAC stage graphs


def stage_listing(stage: str, block: str = "rx") -> dict | None:
    """One stage's code: an RX stage's (curated or described), or a public block's stage function in full."""
    if block in MAC_INSIDES:
        code = MAC_INSIDES[block]()
        return {"title": f"{stage}: the Python it runs", "parts": [_part(f) for f in code[stage]]} if stage in code else None
    if block != "rx" or stage not in STAGES:
        return None
    own = _open_parts(stage)
    if stage in DESCRIBED_ONLY and own is None:     # AlgoSilicon's receiver: the description only
        return _described(stage, DESCRIBED_NOTE)
    out = {"title": f"{stage}: the receiver model's functions",
           "parts": own if own is not None else [_curated(f) for f in STAGES[stage]]}
    if out["parts"]:
        out["note"] = OPEN_NOTE if own is not None else CURATED_NOTE
    if stage in NOTES:
        out["note"] = NOTES[stage]
    elif not out["parts"]:      # no code of this stage runs here (no receiver, no curated copy): say why, never empty
        return _described(stage, NO_CODE_NOTE)
    return out


def _described(stage: str, note: str) -> dict:
    """A stage's card when its code is not shown: what the stage does (wifi_inside's graph) and why."""
    from .wifi_inside import STAGES as GRAPH
    what = next(n["function"] for n in GRAPH["nodes"] if n["id"] == stage)
    return {"title": f"{stage}: what it does", "parts": [], "description": what, "note": note}


def every_listing(live) -> list[dict]:
    """Every listing the Code tab can serve (the tests hold each to the public boundary)."""
    out = [block_listing(live, b.name, be) for b in live.graph.order() for be in ("math", "rtl", "board")]
    return [x for x in out if x] + [stage_listing(s) for s in STAGES] + [stage_listing(s, b) for b, code in MAC_INSIDES.items()
                                                                         for s in code()]
