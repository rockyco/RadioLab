# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The ``rtl`` rx backend's graph over gateway results, live or recorded: no gateway protocol here.

The TX and channel follow the public request recipe (``wifi_request``): each request's packets, its channel, its
16-bit words, so ``math`` and ``rtl`` decode the same windows. ``RtlRx`` takes each packet's verdict from a client's
``run`` (the hosted gateway's client, or ``wifi_public.RecordedGateway`` over a recorded gallery); ``compare_rtl``
keeps those rows (basis ``RTL``) and sets the model's verdict on the same input beside each (``vs_model``). The live
gateway run (an invitation, the gateway protocol) is ``wifi_rtl``, which the open edition does not carry.
"""
from __future__ import annotations

import json
import re

import numpy as np

from ..core import Frame
from ..core.session import Session
from ..views import compute
from . import wifi as W
from . import wifi_stages
from .wifi_request import case_cfg, iq, packet_words, request_payloads, request_sent, split_requests  # noqa: F401

FULL_SCALE = 32768.0


def tx_requests(frames, requests=(), gap=W.GAP, **_):
    """The TX of the gateway's recipe: each packet's transmitted samples, before the channel (``GAP // 2`` zeros
    either side); its request and index ride along, so the channel block applies the request's own channel."""
    out, i = [], 0
    for req in requests:
        cfg = case_cfg(req["case"])
        pad = np.zeros(int(gap) // 2)
        for k, (sent, mpdu) in enumerate(zip(request_sent(req), request_payloads(req))):
            x = np.concatenate([pad, sent, pad]).astype(np.complex64)
            meta = {"packet": i, "cfg": cfg, "label": W.label(cfg), "request": dict(req), "index": k, "pad": pad.size}
            out.append(Frame(x, {**meta, "port": "samples"}))
            out.append(Frame(np.frombuffer(mpdu, np.uint8).copy(), {**meta, "port": "payload"}))
            i += 1
    return out


def request_channel(frames, requests=(), **_):
    """The request's channel, as the gateway applies it: each packet's transmitted samples through it, quantised to
    the 16-bit words the hosted receiver RTL is driven with (``wifi_request.packet_words``), as complex samples.
    Packet ``i`` is found by its index among ``requests`` (the scenario's, as the TX has them: a replayed frame
    carries its packet index, not the TX frame's meta), else by the frame's own ``request``/``index``. The words
    come from the recipe's complex128 transmission (``request_sent``), never from the recorded complex64 copy: that
    rounding would move them off the gateway's request (``request_packets``, byte for byte)."""
    where = [(req, k) for req in requests for k in range(int(req["packets"]))]
    out, sent = [], {}
    for f in frames:
        m = f.meta
        if "request" in m:
            req, k = m["request"], int(m["index"])
        elif where and int(m.get("packet", -1)) in range(len(where)):
            req, k = where[int(m["packet"])]
        else:
            out.append(Frame(f.data, dict(m)))
            continue
        key = json.dumps(req, sort_keys=True)
        if key not in sent:
            sent[key] = request_sent(req)
        pad = (np.asarray(f.data).size - sent[key][k].size) // 2
        words = packet_words(req, k, sent[key][k])
        y = np.concatenate([np.zeros(pad), iq(words) / FULL_SCALE, np.zeros(pad)]).astype(np.complex64)
        out.append(Frame(y, dict(m)))
    return out


WITHHELD = "this RTL result holds a verdict per packet (bytes equal, FCS), not the decoded bytes"


class RtlRx:
    """rx backend ``rtl``: gateway rows for the verdicts and, where a row carries them (``psdu_hex``), the RTL's
    decoded bytes; the math receiver for the views. A packet without them is withheld, never filled in."""

    def __init__(self, client: GatewayClient, requests: list[dict]):
        self.client, self.requests, self.results = client, requests, []

    def __call__(self, frames, **_):
        rows, base, self.results = {}, 0, []
        for req in self.requests:
            r = self.client.run(req)
            self.results.append(r)
            for row in r["rows"]:
                rows[base + row["index"]] = {**row, "index": base + row["index"], "same_input": r["same_input"],
                                             "rtl_label": r["rtl_label"]}
            base += req["packets"]
        math = W._rx("math")(frames)
        out = [f for f in math if f.meta.get("port") != "bytes"]
        model = {f.meta["packet"]: bytes(np.asarray(f.data, np.uint8)).hex() for f in math if f.meta.get("port") == "bytes"}
        for f in frames:   # every packet is marked rtl; one the gateway did not report carries no row
            row = rows.get(f.meta["packet"])
            meta = {**f.meta, "port": "bytes", "basis": "RTL", "model_psdu": model.get(f.meta["packet"]),
                    "rtl_row": None if row is None else {k: v for k, v in row.items() if k != "psdu_hex"}}
            if row is not None and "psdu_hex" in row:   # the RTL's own bytes (empty: it ended no PSDU)
                out.append(Frame(np.frombuffer(bytes.fromhex(row["psdu_hex"] or ""), np.uint8).copy(), meta))
            else:
                out.append(Frame(np.zeros(0, np.uint8), {**meta, "withheld": WITHHELD}))
        return out


def compare_rtl(frames):
    """The math compare, except under ``rtl``: a packet keeps the gateway's row (basis RTL), and a packet the gateway
    did not report (a refused or expired request) gets no row at all, never a model row in its place."""
    rx = [f for f in frames if f.meta.get("port") == "rx"]
    rtl = {f.meta["packet"]: f.meta["rtl_row"] for f in rx if "rtl_row" in f.meta}
    math = [f for f in frames if not (f.meta.get("port") == "rx" and "rtl_row" in f.meta)]
    out = [f for f in W.compare(math) if f.meta["packet"] not in rtl]
    tx = {f.meta["packet"]: f for f in frames if f.meta.get("port") == "tx"}
    model = {f.meta["packet"]: f.meta.get("model_psdu") for f in rx if "rtl_row" in f.meta}
    for i, row in sorted(rtl.items()):
        if row is None:
            continue
        cfg = tx[i].meta.get("cfg", {}) if i in tx else {}
        full = {**row, "cfg": cfg, "label": W.label(cfg) if cfg else ""}
        if i in tx and wifi_stages.AVAILABLE:     # the model beside the RTL, where it is installed
            full.update(vs_model(row, bytes(np.asarray(tx[i].data, np.uint8)), model.get(i), cfg))
        out.append(Frame(np.array([row["bytes_equal"]], np.float32), {"packet": i, "row": full}))
    return out


VERDICT = ("status", "bytes_equal", "first_diff", "fcs_ok")


def vs_model(rtl_row: dict, sent: bytes, model_hex: str | None, cfg: dict) -> dict:
    """The model's row on the same input beside the RTL's, and how they relate. The gateway returns the RTL's
    verdict against the sent bytes (its bytes, where it sends them, go to the views). ``same bytes``: both decoded the sent bytes. ``same verdict``:
    both failed with the same verdict (the wrong bytes themselves are not compared). ``both fail``: both failed,
    differently. ``differs``: one decoded the packet and the other did not -- the only disagreement on outcome."""
    psdu = None if model_hex is None else bytes.fromhex(model_hex)
    m = compute.packet_row(rtl_row["index"], cfg, sent, psdu, W.fcs_ok(psdu), "model")
    model = {k: m[k] for k in VERDICT}
    same = all(model[k] == rtl_row.get(k) for k in VERDICT)
    ok_model, ok_rtl = m["status"] == "equal", rtl_row.get("status") == "equal"
    vs = ("same bytes" if ok_model and ok_rtl else "differs" if ok_model != ok_rtl
          else "same verdict" if same else "both fail")
    return {"model": model, "vs_model": vs}


def rtl_graph(client: GatewayClient, requests: list[dict], graph=None):
    """The link graph with the gateway's recipe in it: the TX sends the requests' packets (the source's random data
    with its FCS, byte for byte), the channel is each request's own, the rx the RTL's. ``graph``: the running chain's
    (its front the default chain's: flow.Live.FIXED_FRONT), default the link's own."""
    g = W.link_graph() if graph is None else graph
    by = {b.name: b for b in g.order()}
    by["tx"].backends = {"math": tx_requests}
    by["channel"].backends = {"math": request_channel}
    by["rx"].backends = {**by["rx"].backends, "rtl": RtlRx(client, requests)}
    by["compare"].backends = {"math": compare_rtl}
    return g


def rtl_summary(session: Session, client: GatewayClient) -> dict:
    rows = [f.meta["row"] for f in session._outputs.get(W.TAPS["packets"], []) if f.meta["row"].get("basis") == "RTL"]
    same = [r["same_input"] for r in rows]
    label = next((r["rtl_label"] for r in rows if r.get("rtl_label")), None)
    return {"state": client.state, "rtl_label": label, "packets": len(rows),
            "equal": sum(r["status"] == "equal" for r in rows), "fcs_ok": sum(r["fcs_ok"] is True for r in rows),
            "same_input": (all(same) if same else None), "packets_per_s": client.packets_per_s,
            "vs_model_differs": sum(r.get("vs_model") == "differs" for r in rows),
            "gateway_job_wall_s": round(client.job_wall_s, 3)}


def session_label(s: dict) -> str:
    same = {True: "same input: yes (the input digests match)", False: "same input: no (the input digests differ)",
            None: "same input: not checked"}[s["same_input"]]
    head = f"RTL: {s['rtl_label']}" if s["rtl_label"] else "RTL: (no result)"
    vs = s.get("vs_model_differs")
    agree = "" if vs is None else f" | model vs RTL: {s['packets'] - vs}/{s['packets']} agree"
    return f"{head} | {same} | {s['equal']}/{s['packets']} packets equal{agree} | RTL run {s['state']}"


def max_packets(product: dict, case: str) -> int:
    for c in product.get("cases", []):
        m = re.search(r"up to (\d+) packets", c.get("label", ""))
        if c.get("id") == case and m:
            return int(m.group(1))
    return int(product.get("max_frames", 1))
