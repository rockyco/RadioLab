# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The RX node opened (spec section 14, Phase F2, revised 2026-12-08): the receiver as its coarse stages
(rx_stages.json), each with the views it has a source for. The leaves of the RTL are never public.

``stagegraph()`` is the graph the browser draws: one node per stage (its 802.11 function), the stage edges.
``Inside.view(packet, stage)`` is one stage's views, each with a basis:

- ``model``: the stage's taps in rx_taps.json, from ``rx_public.receive(x, taps=True)`` on the packet's RX input
  (the window the RX block reads). receive with taps wraps the model's stage functions while it runs, so every
  taps=True call holds ``TAP_LOCK``.
- ``RTL``: only inside an active gateway lease, after ``trace(packet)``: the gateway's stage-level RTL trace of that
  packet. A trace lives in this object's memory only: never in the session cache, never logged, never in a report
  or SigMF; a lease that ends (401/410) drops every trace, and the views return to model / "no public view".
- neither: "no public view"; nothing is invented.

Without the receiver model (a clone: ``wifi_stages.AVAILABLE`` False) a stage that has model taps shows
``wifi_stages.NOTE`` in their place, and its mini-plot says where the receiver runs.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from pathlib import Path

import numpy as np

from ..flow import words as W
from . import wifi_stages
from .wifi_kinds import model_views, rtl_views
from .wifi_mac_inside import MacInside
from .wifi_mac_tx_inside import MacTxInside

WIFI = Path(__file__).resolve().parents[1] / "models" / "wifi"
STAGES = json.loads((WIFI / "rx_stages.json").read_text())
TAPS = json.loads((WIFI / "rx_taps.json").read_text())["stages"]
TAP_LOCK = threading.Lock()
NO_VIEW = "no public view"
SERVER_ONLY = "on AlgoSilicon's server"   # a stage's mini-plot without the receiver model
MODEL_KEEP = 8                      # packets whose model taps stay in memory
NO_TRACE = ("control", "output", "chest")    # the gateway traces none of these (asking is refused as not_offered)
TOO_LARGE = "trace too large: a trace is bounded; trace fewer stages or a shorter packet"


RECHECK_S = 5.0   # the longest a revoked or expired lease's trace stays viewable

def model_taps(x: np.ndarray, stages: dict | None = None) -> dict:
    """rx_public.receive(x, taps=True)["taps"] at the RX stage knobs ``stages``, one call at a time (the call wraps
    module functions)."""
    with TAP_LOCK:
        return wifi_stages.receive(x, taps=True, stages=stages)["taps"]


def stagegraph() -> dict:
    nodes = [{**n, "model": TAPS.get(n["id"], [])} for n in STAGES["nodes"]]
    return {"schema": "radiolab.rx_stagegraph/1", "nodes": nodes, "edges": STAGES["edges"]}


MINI_POINTS, MINI_DOTS, MINI_BITS = 48, 96, 96


def _squeeze(y, n: int = MINI_POINTS) -> list[float]:
    """y in n points: the mean of each of n equal spans (y itself when it is short)."""
    y = np.asarray(y, float).ravel()
    if y.size <= n:
        return np.round(y, 4).tolist()
    return np.round([s.mean() for s in np.array_split(y, n)], 4).tolist()


def mini(v: dict) -> dict:
    """One view reduced for a node: a line, dots (constellation), bars (histogram), bits or a line of text."""
    k = v["kind"]
    if k == "series":
        return {"kind": "line", "y": _squeeze(v["data"])}
    if k == "iq":
        return {"kind": "line", "y": _squeeze(np.hypot(v["re"], v["im"]))}
    if k == "bins":
        return {"kind": "line", "y": _squeeze(np.mean(np.asarray(v["rows"], float), axis=0))}
    if k == "subcarriers":
        return {"kind": "line", "y": _squeeze(v["mag"])}
    if k == "constellation":
        xy = np.asarray(v["points"], float).reshape(-1, 2)
        return {"kind": "dots", "xy": np.round(xy[:: max(1, len(xy) // MINI_DOTS)][:MINI_DOTS], 3).ravel().tolist()}
    if k == "histogram":
        return {"kind": "bars", "y": [int(c) for c in v["counts"]]}
    if k == "bits":
        return {"kind": "bits", "b": [int(b) for b in v["bits"][:MINI_BITS]]}
    if k == "table":
        return {"kind": "text", "t": W.glance(v["rows"])}
    return {"kind": "text", "t": str(v.get("text", ""))[:60]}


def rtl_mini(views: list[dict]) -> dict:
    """A stage's RTL trace reduced for its node: its first data port with samples as a line, else its first 1-bit
    port as bits, else its strobes as runs (time normalised to the packet's span, at most 4 lanes); no port names."""
    data = next((v for v in views if v["kind"] == "data" and v["values"]), None)
    if data:
        return {"kind": "line", "y": _squeeze(data["values"])}
    bits = next((v for v in views if v["kind"] == "bits" and v["bits"]), None)
    if bits:
        return {"kind": "bits", "b": bits["bits"][:MINI_BITS]}
    lanes = [v["runs"] for v in views if v["kind"] == "strobe" and v["runs"]][:4]
    if lanes:
        t0 = min(a for r in lanes for a, _, _ in r)
        t1 = max(b for r in lanes for _, b, _ in r)
        span = max(1, t1 - t0)
        return {"kind": "runs", "lanes": [[[round((a - t0) / span, 4), round((b - t0) / span, 4),
                                             round(min(1.0, h / max(1, b - a)), 3)] for a, b, h in r[:40]]
                                           for r in lanes]}
    note = next((v.get("text", "") for v in views if v["kind"] == "note"), "no samples in this packet")
    return {"kind": "text", "t": note[:60]}


class Inside:
    """The stage graph's data for one Live session; ``client`` the gateway client (None without the rtl backend)."""

    def __init__(self, live) -> None:
        self.live = live
        self._model: dict = {}      # (packet, input digest) -> taps
        self._traces: dict = {}     # packet -> {"request", "rtl", "stages"}; memory only
        self._lock = threading.Lock()
        self._checked = 0.0        # monotonic time of the last lease re-check
        self.blocks = {"mac": MacTxInside(live), "mac_rx": MacInside(live)}   # the other blocks that open into stages (Live.INSIDES)

    @property
    def client(self):
        return self.live.rtl[0] if self.live.rtl is not None else None

    def lease(self) -> str:
        """The lease state; anything but active drops every trace held. While a trace is held, the lease is
        re-checked with the gateway at most every RECHECK_S seconds (one session call), so a revocation or an
        expiry drops the trace on the next view request, not only on the next trace."""
        state = self.client.state if self.client is not None else "no gateway"
        if state == "active" and self._traces and time.monotonic() - self._checked >= RECHECK_S:
            self._checked = time.monotonic()
            self.client.session()
            state = self.client.state
        if state != "active":
            with self._lock:
                self._traces.clear()
        return state

    def _input(self, packet: int) -> np.ndarray:
        frames = [f for f in self.live.session._outputs.get(self.live.rx_input(), []) if f.meta["packet"] == packet]
        if not frames:
            raise KeyError(f"no packet {packet} in this session")
        return np.asarray(frames[0].data, np.complex128)

    def _taps(self, packet: int) -> dict:
        x = self._input(packet)
        stages = self.live.stages()          # the stage knobs the run on screen was decoded at
        key = (packet, hashlib.sha256(x.tobytes()).hexdigest(), json.dumps(stages, sort_keys=True))
        if key not in self._model:
            taps = model_taps(x, stages)
            with self._lock:
                while len(self._model) >= MODEL_KEEP:
                    self._model.pop(next(iter(self._model)))
                self._model[key] = taps
        return self._model[key]

    def trace(self, packet: int, stages="all") -> dict:
        """Ask the gateway for the stage-level RTL trace of one packet; kept in memory while the lease lasts."""
        if self.lease() != "active":
            return {"state": self.lease(), "message": "RTL traces exist only inside an active lease"}
        if self.live.session.backends.get("rx") != "rtl":   # the math loop moves its seed every run
            return {"state": "rtl only", "message": "switch the backend to rtl to trace: a trace is of the RTL run's "
                                                    "own input, which the rtl backend replays"}
        self._input(packet)
        base = self.live._requests()[0]
        req = {**base, "packets": 1, "seed": base["seed"] + packet}  # packet i overall keeps seed + i
        r = self.client.trace(req, stages)
        if r["state"] != "ok":
            self.lease()
            return {"state": r["state"], "message": TOO_LARGE if "trace_too_large" in r["state"] else r["state"]}
        pk = (r["trace"].get("packets") or [{}])[0]
        known = {n["id"] for n in STAGES["nodes"]} - set(NO_TRACE)
        with self._lock:
            self._traces = {packet: {"request": {**{k: req[k] for k in ("case", "seed", "snr_db", "cfo_hz")},
                                                 "delay_spread_ns": req.get("delay_spread_ns", 0.0)},
                                     "rtl": r["trace"].get("rtl"), "stride_clocks": r["trace"].get("stride_clocks"),
                                     "stages": {s: v for s, v in pk.get("stages", {}).items() if s in known}}}
        return {"state": "ok", "packet": packet, "stages": sorted(self._traces[packet]["stages"])}

    @staticmethod
    def _not_run(taps: dict) -> str:
        """Why a stage has no taps: the receiver stopped before it, or it decoded the packet without this stage."""
        if taps.get("output", {}).get("stage_failed"):
            return "the receiver stopped before this stage on this packet"
        return "not used by this packet: its format and coding do not need this stage"

    def view(self, packet: int, stage: str) -> dict:
        if stage not in TAPS:
            raise KeyError(f"no stage {stage!r} in the RX-PHY stage graph")
        lease = self.lease()
        out = {"stage": stage, "packet": packet, "lease": lease, "views": []}
        why = self.live.stage_samples(self.live.streaming())
        if TAPS[stage] and why:
            out["views"].append({"kind": "note", "basis": "none", "text": why})
        elif TAPS[stage] and not wifi_stages.AVAILABLE:
            out["views"].append({"kind": "note", "basis": "none", "text": wifi_stages.NOTE})
        elif TAPS[stage]:
            if wifi_stages.STAGE_NOTE:            # the open receiver's views, never taken for AlgoSilicon's
                out["views"].append({"kind": "note", "basis": "model", "text": wifi_stages.STAGE_NOTE})
            taps = self._taps(packet)
            for t in TAPS[stage]:
                st, name = t.rsplit(".", 1)
                if name in taps.get(st, {}):
                    out["views"] += model_views(t, taps[st][name])
            if all(v["kind"] == "note" for v in out["views"]):
                out["views"].append({"kind": "note", "basis": "model",
                                     "text": self._not_run(taps)})
        tr = self._trace_for(packet) if lease == "active" else None
        if tr and stage in tr["stages"]:
            out["trace"] = {k: tr[k] for k in ("request", "rtl", "stride_clocks")}
            out["views"] += rtl_views({"module": stage, "ports": tr["stages"][stage].get("signals", {})})
        out["bases"] = sorted({v["basis"] for v in out["views"]}) or ["none"]
        if not out["views"]:
            out["views"].append({"kind": "none", "basis": "none", "text": NO_VIEW})
        return out

    def _trace_for(self, packet: int) -> dict | None:
        """The held trace of this packet, while the lease is active and the run still sends exactly the request
        that was traced (a moved seed or knob is other data: the trace is not shown beside it)."""
        tr = self._traces.get(packet) if self.lease() == "active" else None
        if not tr:
            return None
        base = self.live._requests()[0]
        now = {"case": base["case"], "seed": base["seed"] + packet, "snr_db": base["snr_db"], "cfo_hz": base["cfo_hz"],
               "delay_spread_ns": base.get("delay_spread_ns", 0.0)}
        return tr if now == tr["request"] else None

    NOT_RUN = "this packet's configuration does not run this stage: the model gave it no tap on this packet"

    def minis(self, packet: int) -> dict:
        """Each stage's mini-plot for the stage graph's nodes (as each block of the chain has one): its first model
        view reduced to a few dozen points, the model's public taps only (never an RTL trace); {"unused": why} for a
        stage this packet does not run."""
        why = self.live.stage_samples(self.live.streaming())
        if why:     # the backend's packets carry no stage samples here: every stage says why, never "no view"
            return {"packet": packet, "minis": {s: {"kind": "text", "t": why} for s in TAPS}, "rtl": {}, "held": []}
        taps, out = self._taps(packet) if wifi_stages.AVAILABLE else {}, {}
        for stage, names in TAPS.items():
            views = []
            for t in names:
                st, name = t.rsplit(".", 1)
                if name in taps.get(st, {}):
                    views += model_views(t, taps[st][name])
            v = next((v for v in views if v["kind"] == "constellation"),
                     next((v for v in views if v["kind"] != "table"), views[0] if views else None))
            if not names:
                out[stage] = {"kind": "text", "t": NO_VIEW}
            elif not wifi_stages.AVAILABLE:
                out[stage] = {"kind": "text", "t": SERVER_ONLY}
            else:
                out[stage] = mini(v) if v else {"unused": self.NOT_RUN}
        tr, rtl = self._trace_for(packet), {}
        for stage, v in (tr or {}).get("stages", {}).items():    # inside the lease only, memory only
            rtl[stage] = rtl_mini(rtl_views({"module": stage, "ports": v.get("signals", {})}))
        return {"packet": packet, "minis": out, "rtl": rtl, "held": sorted(self._traces) if self.lease() == "active" else []}

    def api(self, method: str, path: str, query: dict):
        """(status, json) for /api/rx/{graph,minis,view,trace}, /api/<block>/{graph,minis,view} of the other blocks that
        open into stages (``blocks``) and /api/source (the Code tab: ``block``, or ``stage`` with its ``block``, rx by
        default; read-only, the public models only); None for a path it does not serve."""
        q = {k: v[0] for k, v in query.items()}
        try:
            if path == "/api/rx/graph" and method == "GET":
                return 200, {**stagegraph(), "lease": self.lease(), "traced": sorted(self._traces)}
            if path == "/api/rx/minis" and method == "GET":
                return 200, self.minis(int(q["packet"]))
            if path == "/api/rx/view" and method == "GET":
                return 200, self.view(int(q["packet"]), q["stage"])
            if path == "/api/rx/trace" and method == "POST":
                return 200, self.trace(int(q["packet"]))
            m = re.fullmatch(r"/api/(\w+)/(graph|minis|view)", path)
            if m and m[1] in self.blocks:
                if not self.live.present(m[1]):
                    return 404, {"error": self.live.absent(m[1])}
                return self.blocks[m[1]].api(method, m[2], q)
            if path == "/api/source" and method == "GET":
                from .wifi_source import block_listing, stage_listing
                out = (stage_listing(q["stage"], q.get("block", "rx")) if "stage" in q else
                       block_listing(self.live, q["block"], self.live.session.backends["rx"]))
                return (200, out) if out else (404, {"error": "no code for that block or stage"})
        except (KeyError, ValueError) as e:      # a visitor sentence, never the exception's text (its quotes, its key)
            return 400, {"error": self.live.unavailable(path, e)}
        return None
