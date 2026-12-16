# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The ``reference`` rx backend: an open-source receiver installed on the user's machine, beside AlgoSilicon's.

The run's channel output (one segment a packet, in packet order) goes to the plugin as one stream
(``radiolab.backends.reference``); each packet it decodes is matched to the segment holding its start. Its bytes
are the packet's rx bytes (basis ``reference``); a packet it did not decode is ``missed`` under it, never "rx not
available". The plugin gives bytes only: under ``reference`` the rx block shows the plugin's source and licence in
place of views, and its stage knobs run at their defaults. Where AlgoSilicon's receiver model is installed too (the
server's or the prebuilt wheel), each packet row also carries the model's verdict on the same samples and how the
two relate (``vs_model``: same bytes, differs, same verdict, both fail), as the rtl backend's rows do.
"""
from __future__ import annotations

import numpy as np

from ..backends import reference as R
from ..core import Frame
from ..views import compute
from . import wifi as W
from . import wifi_stages
from .wifi_verdicts import vs_model


class ReferenceRx:
    """rx backend ``reference``: the plugin's bytes for every packet, the model's bytes kept beside them."""

    def __init__(self, cmd: list[str]):
        self.cmd, self.last = cmd, None

    def __call__(self, frames, **_):
        segs = sorted((f for f in frames), key=lambda f: f.meta["packet"])
        spans, start = [], 0
        for f in segs:
            n = int(np.asarray(f.data).size)
            spans.append((f.meta["packet"], start, n))
            start += n
        stream = np.concatenate([np.asarray(f.data, np.complex64) for f in segs]) if segs else np.zeros(0, np.complex64)
        result = R.decode(stream, W.RATE_HZ, self.cmd)
        got = R.assign(result["packets"], spans)
        self.last = {"packets": len(segs), "decoded": len(got), "seconds": result["seconds"],
                     "packets_per_s": len(segs) / result["seconds"] if result["seconds"] > 0 else None}
        model = {}
        if wifi_stages.AVAILABLE:            # the model on the same samples, for the "vs ours" row
            model = {f.meta["packet"]: bytes(np.asarray(f.data, np.uint8)).hex()
                     for f in W._rx("math")(frames) if f.meta.get("port") == "bytes"}
        out = []
        for f in segs:
            p = got.get(f.meta["packet"])
            psdu = np.frombuffer(p["psdu"], np.uint8).copy() if p else np.zeros(0, np.uint8)
            out.append(Frame(psdu, {**f.meta, "port": "bytes", "basis": R.BASIS, "ref_decoded": p is not None,
                                    "ref_format": p and p.get("format"), "model_psdu": model.get(f.meta["packet"])}))
        return out


def compare_any(frames, fallback=W.compare):
    """The graph's own compare (``fallback``: the math one, or the gateway recipe's), except for packets the reference
    receiver ran on: those rows are its own (missed when it decoded nothing), with the model's verdict beside them
    where the model is installed."""
    rx = [f for f in frames if f.meta.get("port") == "rx"]
    ref = {f.meta["packet"]: f for f in rx if "ref_decoded" in f.meta}
    if not ref:
        return fallback(frames)
    out = []
    for f in sorted((f for f in frames if f.meta.get("port") == "tx"), key=lambda f: f.meta["packet"]):
        i, g = f.meta["packet"], ref.get(f.meta["packet"])
        sent, cfg = bytes(np.asarray(f.data, np.uint8)), f.meta.get("cfg", {})
        psdu = bytes(np.asarray(g.data, np.uint8)) if g is not None and g.meta["ref_decoded"] else None
        row = compute.packet_row(i, cfg, sent, psdu, W.fcs_ok(psdu), R.BASIS)
        row["label"] = f.meta.get("label", "")
        if g is not None and wifi_stages.AVAILABLE:
            row.update(vs_model(row, sent, g.meta.get("model_psdu"), cfg))
        out.append(Frame(np.array([row["bytes_equal"]], np.float32), {"packet": i, "row": row}))
    return out


def attach(graph, cmd: list[str]) -> ReferenceRx:
    """Give the graph's rx the reference backend and its compare the dispatch above, over the compare it had (the
    link's, or a gateway recipe's): attaching twice wraps once."""
    by = {b.name: b for b in graph.order()}
    rx = ReferenceRx(cmd)
    by["rx"].backends = {**by["rx"].backends, R.NAME: rx}
    own = by["compare"].backends["math"]
    own = getattr(own, "fallback", own)

    def compare(frames):
        return compare_any(frames, own)
    compare.fallback = own
    by["compare"].backends = {**by["compare"].backends, "math": compare}
    return rx
