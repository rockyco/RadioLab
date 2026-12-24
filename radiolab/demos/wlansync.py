# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Wi-Fi sync (WLAN_Sync): the synchronisation front of an 802.11 receiver, a profile over the neutral core.

Source (one or more synthetic packets, their true start and CFO kept) -> Channel (AWGN and a carrier offset, the one
request recipe of WLAN_Sync's ``vectors.request_captures``) -> Sync (WLAN_Sync's model, live, opened inside as four
stages: prefilter, detect, estimate, output) -> Judge (start by equality, CFO against truth, refusals by code, within
tolerances derived from the RTL-vs-model sweep record; ``wlansync_judge``).

    python -m radiolab.demos.wlansync serve --port P [--wlansync DIR] [--record FILE] [--demos FILE]

rtl: ``--rtl-local --rtl-build DIR`` runs the RTL WLAN_Sync's HLS C++ generated into DIR (``wlansync_tutorial.hls
--out DIR``) on this machine in Verilator (``wlansync_local``: no gateway, no invitation, no lease); or ``--rtl-origin``
and ``--invitation`` name a hosted RTL (product ``wlansync``; ``wlansync_rtl``). Either way each run draws the RTL's
rows beside the model's on the same input and states whether the input digest it reports equals the one computed
here; the two are refused together. An edition without the hosted-RTL client (``radiolab.backends.rtl``) has no
gateway: ``--rtl-origin`` then serves the page with that absence stated, and ``--rtl-local`` is its RTL route. The
local RTL is said to match the build the record's limits were measured on, or to differ from it
(``wlansync_local.against_record``). board: no board recording in this build; never stood in for.
"""
from __future__ import annotations

import argparse
import copy
import time
from pathlib import Path

import numpy as np

from ..core import Block, Graph, Port
from ..flow import analyzer
from ..flow.declared import correlation_header
from ..flow.setting_presets import SettingPresets
from ..flow.live import Live
from ..views import compute
from . import wlansync_judge as J
from . import wlansync_model as M
from . import wlansync_rtl as R
from . import wlansync_views as WV

try:
    from ..backends.rtl import GatewayClient
except ImportError:                     # the open edition: no hosted-RTL client, the RTL runs on this machine only
    GatewayClient = None

NO_GATEWAY = "no hosted RTL in this edition (the RTL runs on this machine: --rtl-local and --rtl-build)"
NO_RTL = ("no RTL is configured for this page (it starts with --rtl-local and --rtl-build" +
          (", or with --rtl-origin and --invitation)" if GatewayClient is not None else "; no hosted RTL in this edition)"))
NO_BOARD = "no board recording in this build"
RTL_WORDS = "the RTL built from WLAN_Sync's HLS C++"   # what ran, in words; its build id only on hover


class NotOffered(ValueError):
    """A setting the page does not offer: its text says why, and is the whole refusal."""

FS = 20e6
WINDOW = 3700                           # vectors.WINDOW of WLAN_Sync 8ab2073 (checked against it when it loads)
FIELDS = ((0, "L-STF"), (160, "L-LTF"), (320, "L-SIG"))
SHOWN_OUT = 400                         # the output samples drawn: L-STF, L-LTF and L-SIG
UNIT = "1 = the model output's peak"     # the output in one unit under every backend (review 1 round 2, F3)
CLAUSE = "IEEE Std 802.11-2020, 17.3.3"
TITLES = {"source": "Source", "channel": "Channel", "sync": "Sync", "judge": "Judge"}
VIEWS = {"source": ["envelope", *analyzer.VIEWS], "channel": [*analyzer.VIEWS, "constellation", "envelope"],
         "sync": ["constellation", "correlation", "estimates", "envelope"], "judge": ["estimates"]}
ABOUT = ("The synchronisation front of WLAN_Sync (github.com/rockyco/WLAN_Sync): it finds the packet, estimates and "
         "removes the carrier offset and finds the packet's first sample.")
STAGES = {
    "nodes": [                              # model: the stage's values in words (its dot: the model computes its plots)
        {"id": "prefilter", "model": ["the filtered samples"], "layer": "sync", "label": "Prefilter",
         "function": "A low-pass FIR keeps the occupied band; its group delay shifts every index after it", "clause": None},
        {"id": "detect", "model": ["the detector's ratio and trigger"], "layer": "sync", "label": "Detect",
         "function": "The short training field repeats every 16 samples: the lag-16 autocorrelation over its window's "
                     "power stays above 0.5 for 32 samples and the packet is found", "clause": "17.3.3"},
        {"id": "estimate", "model": ["the correlation and the estimates"], "layer": "sync", "label": "Estimate",
         "function": "Coarse CFO from the short field's lag-16 phase; the packet start from the cross-correlation "
                     "with the long training field; fine CFO from its lag-64 phase", "clause": "17.3.3"},
        {"id": "output", "model": ["the corrected samples"], "layer": "sync", "label": "Output",
         "function": "The samples from the packet start with the estimated offset removed", "clause": "17.3.3"}],
    "edges": [{"src": "prefilter", "dst": "detect"}, {"src": "detect", "dst": "estimate"},
              {"src": "estimate", "dst": "output"}],
    "layers": [{"id": "sync", "label": f"Synchronisation ({CLAUSE})"}]}


def _peak(z) -> float:
    """The output's unit: the largest |sample| of the model's output (the RTL's drawn against it), 1 when silent."""
    z = np.asarray(z)
    return float(np.max(np.abs(z))) if z.size and np.max(np.abs(z)) > 0 else 1.0


def _iq(pairs) -> np.ndarray:
    return np.array([complex(i, q) for i, q in pairs])


def _none(frames, **params):                # the graph's blocks: the profile computes the run itself (_Run)
    return []


def _graph() -> Graph:
    g = Graph()
    g.add(Block("source", [], [Port("out", "c64", FS)], {"math": _none}, {}))
    g.add(Block("channel", [Port("in", "c64", FS)], [Port("out", "c64", FS)], {"math": _none}, {}))
    g.add(Block("sync", [Port("in", "c64", FS)], [Port("out", "c64", FS)], {"math": _none}, {}))
    g.add(Block("judge", [Port("in", "c64", FS, label="corrected")], [Port("result", "f32")], {"math": _none}, {}))
    g.connect("source.out", "channel.in")
    g.connect("channel.out", "sync.in")
    g.connect("sync.out", "judge.in")
    return g


class _Run:
    """One run: every capture's truth, clean and impaired samples, stage taps and verdict, computed at once."""

    def __init__(self, graph, backend: str, caps: list[dict], wall_s: float) -> None:
        self.graph, self.caps, self.backends = graph, caps, {"sync": backend}
        self.run = {"packets": len(caps), "wall_s": wall_s, "packets_per_s": len(caps) / wall_s if wall_s else None}

    def set_backend(self, block: str, backend: str) -> None:
        self.backends[block] = backend

    def process(self) -> None:
        """Computed at construction: nothing more runs."""


class Wlansync(SettingPresets, Live):
    SERIES = "0.3"
    DEMO = "wlansync"
    RELEASE_NOTES = None
    DEFAULTS = {"source": {"captures": 4, "seed": 1, "start": 300, "packet": True},
                "channel": {"snr_db": 20.0, "cfo_hz": 100e3}, "sync": {"backend": "math"}, "judge": {}, "views": dict(analyzer.DEFAULTS)}
    SOURCE = True                               # every block's Code (/api/source, wlansync_views.listing)
    PRESET_KEEPS = ("views",)
    TITLES, VIEWS = TITLES, VIEWS
    INSIDES = ("sync",)
    BACKEND_BLOCK, CAPTURE_BLOCK = "sync", "channel"
    LOOP_PARAM = None    # the seed stays where it is set: every loop replays the same run, under every backend (F8)
    # the run is captures x PACKET_S = 4 x 0.25 s = 1 s, the core's 1 s stage refresh: it sampled the same packet each
    # loop (heading = header 2/20 math, 0/20 rtl, measured 2026-12-19); at one packet interval 9-14/20, lag <= 1 packet
    INSIDE_REFRESH_S = 0.25
    FIXED_FRONT = ()
    CHAIN_EDIT = False
    rtl = None                                  # (request) -> a wlansync_rtl result; adds the rtl backend

    def __init__(self, cache_dir: Path, values: dict | None = None, board=None, wlansync=None, record=None,
                 rtl=None, no_rtl: str = NO_RTL) -> None:
        self.rtl, self.no_rtl = rtl, (None if rtl is not None else no_rtl)
        values = {b: kv for b, kv in (values or {}).items() if b in self.DEFAULTS}
        try:
            self.V, self.l0 = M.find(wlansync)
            self.missing = None
        except M.Missing as e:
            self.V = self.l0 = None
            self.missing = str(e)
        try:
            self.record, self.no_record = J.load(record), None
        except J.Refused as e:
            self.record, self.no_record = None, str(e)
        if self.V is not None and self.V.WINDOW != WINDOW:
            raise RuntimeError(f"WLAN_Sync's window is {self.V.WINDOW}, this profile draws {WINDOW}")
        self.packet_n = 0 if self.V is None else int(self.V.packet(self.V.REQUEST["mbps"], self.V.REQUEST["length"],
                                                                   np.random.default_rng(0)).size)
        super().__init__(cache_dir, values, board)
        self._build()

    # -- the run ------------------------------------------------------------------------------------------------
    def request(self, values: dict | None = None) -> dict:
        v = values or self.values
        s, c = v["source"], v["channel"]
        return {"captures": int(s["captures"]), "seed": int(s["seed"]), "start": int(s["start"]),
                "packet": bool(s["packet"]), "snr_db": float(c["snr_db"]), "cfo_hz": float(c["cfo_hz"])}

    def _compute(self, values: dict, session=None, name: str = "session"):
        graph, t0 = _graph(), time.perf_counter()
        backend = values["sync"].get("backend", "math")
        if self.V is None:
            return graph, _Run(graph, backend, [], 0.0)
        req = self.request(values)
        self._check_start(req)
        delay = (len(self.l0.TAPS) - 1) // 2
        caps = []
        for j, c in enumerate(self.V.request_captures(req)):
            rng = np.random.default_rng([req["seed"], 1000 + j])        # the recipe's first draw: the clean packet
            x = self.V.packet(self.V.REQUEST["mbps"], self.V.REQUEST["length"], rng)
            clean = np.zeros(WINDOW, complex)
            n = min(x.size, WINDOW - req["start"]) if req["packet"] else 0
            if n:
                clean[req["start"]: req["start"] + n] = x[:n]
            y = self.V.iq_of(c["words"])
            # end: the packet's last sample on the prefiltered axis (the detector's), as packet is its first
            truth = {"start": c["start"], "packet": None if c["start"] is None else c["start"] + delay,
                     "end": None if c["start"] is None or not n else c["start"] + n - 1 + delay,
                     "cfo_hz": c["cfo_hz"], "complete": c["complete"]}
            taps = M.taps(self.l0, y)
            judged = J.judge_math(self.record, req["snr_db"], req["cfo_hz"], truth, taps)
            caps.append({"clean": clean, "rx": y, "truth": truth, "taps": taps, "judge": judged})
        run = _Run(graph, backend, caps, time.perf_counter() - t0)
        if backend == "rtl" and self.rtl is not None:
            self._rtl_run(run, req)
        return graph, run

    def _rtl_run(self, run: "_Run", req: dict) -> None:
        """The hosted RTL on this run's request: each capture's row and its RTL judge beside the model's."""
        res = self.rtl(req)
        res["same_input"] = (None if res["input_sha256"] is None else
                             res["input_sha256"] == self.V.request_sha256(req))
        run.rtl = res
        for cap, row in zip(run.caps, res["rows"]):
            cap["rtl"] = row
            cap["judge_rtl"] = J.judge_rtl(self.record, req["snr_db"], req["cfo_hz"], row,
                                          cap["truth"]["start"])

    RTL_TIMED = "the round trip to the hosted RTL simulation"

    def _words(self, what: str, default: str) -> str:
        """The rtl callable's own words for ``what`` (the local RTL says what ran here), else the hosted RTL's."""
        return getattr(self.rtl, what, None) or default

    def timed(self, run: dict, backend: str):
        """Only what this run measured: under rtl the packets over the hosted RTL's round trip (the model's own time
        is not the RTL's); None when the RTL answered nothing."""
        if backend != "rtl":
            return run["packets_per_s"]
        res = getattr(self.session, "rtl", None)
        if res is None or res["state"] != "ok" or not res["rows"] or not res["wall_s"]:
            return None
        return len(res["rows"]) / res["wall_s"]

    def extra_backends(self) -> list[str]:
        return ["rtl"] if self.rtl is not None else []

    def rebuild_for(self, backend: str) -> bool:
        return True                             # each backend runs its own request: the rtl's is sent, the math's not

    def failed(self, what: str, e: Exception) -> str:
        if isinstance(e, NotOffered):
            return f"{what}: {e}"
        return super().failed(what, e)

    def _check_start(self, req: dict) -> None:
        if self.record is None or not req["packet"]:
            return
        if not any(lo <= req["start"] <= hi for lo, hi, _ in J.offered(self.record)):
            raise NotOffered(f"packet position {req['start']} is not offered: the sweep behind the Judge gives no "
                             "single outcome here (the swept positions on either side disagree). Offered: "
                             + self._bands())

    def _bands(self) -> str:
        out, whole = [], WINDOW - self.packet_n        # the last start whose packet ends inside the window
        for lo, hi, c in J.offered(self.record):
            if c != 0:
                left = (f"the packet runs past the end of the window, and fewer than the {self.l0.SEARCH_LEN} samples needed "
                        "to find its start follow the trigger: it is refused" if c == 2 else
                        "too little of the packet is left to trigger on: " + J.outcome(c)) if self.l0 else J.outcome(c)
                out.append(f"{lo}..{hi}: {left}")
                continue
            if lo <= whole:
                out.append(f"{lo}..{min(hi, whole)}: the whole packet is inside the {WINDOW}-sample window")
            if hi > whole:
                out.append(f"{max(lo, whole + 1)}..{hi}: the window cuts off the packet's end, but enough is left to find it: its "
                           "start is still found")
        return "; ".join(out)

    # -- the knobs ----------------------------------------------------------------------------------------------
    def knobs(self, backend: str) -> dict:
        s, c = self.values["source"], self.values["channel"]
        snr = (3.0, 40.0)
        cfo = (-500e3, 500e3)
        if self.record is not None:
            ok = [float(k) for k, b in self.record["buckets"].items() if b["points"]]
            snr = (min(ok), max(float(k) for k in self.record["buckets"]))
            cfo = (min(self.record["grid"]["cfo_hz"]), max(self.record["grid"]["cfo_hz"]))
        start = {"name": "start", "label": "packet position", "type": "int", "min": 0, "max": WINDOW - 1, "step": 1,
                 "value": s["start"], "unit": "sample"}
        if self.record is not None:
            start["note"] = "offered: " + self._bands()
        return {"views": analyzer.knobs(self.values["views"]),
                "source": [{"name": "captures", "label": "captures", "type": "int", "min": 1, "max": 8, "step": 1,
                            "value": s["captures"], "unit": ""},
                           {"name": "seed", "label": "seed", "type": "int", "min": 0, "max": 2 ** 31 - 1, "step": 1,
                            "value": s["seed"], "unit": "",
                            "note": "the same noise every loop, under every backend: set another seed for a new draw"},
                           start,
                           {"name": "packet", "label": "packet sent", "type": "bool", "value": s["packet"]}],
                "channel": [{"name": "snr_db", "label": "SNR", "type": "float", "min": snr[0], "max": snr[1],
                             "step": 0.5, "value": c["snr_db"], "unit": "dB"},
                            {"name": "cfo_hz", "label": "CFO", "type": "float", "min": cfo[0], "max": cfo[1],
                             "step": 1000.0, "value": c["cfo_hz"], "unit": "Hz"}],
                "sync": [], "judge": []}

    def _apply(self, block: str, param: str, value) -> list[str]:
        if block == "views":
            return []
        self._build()
        return [b.name for b in self.graph.order()]

    def view_state(self, state: dict, views: dict) -> dict:
        """The analyzer's accumulators of the Source and the Channel, kept across the stream's loops."""
        if not state:
            state.update({b: analyzer.accumulators(views) for b in ("source", "channel")})
        return state

    def setting_presets(self) -> dict[str, dict]:
        return WV.setting_presets(self.record, self.DEFAULTS)

    def _root(self) -> Path | None:
        return None if self.V is None else Path(self.V.__file__).resolve().parents[1]

    # -- what the browser reads ---------------------------------------------------------------------------------
    def block_note(self, name: str, backend: str) -> str | None:
        if self.missing:
            said = f"{self.missing}: the page draws nothing live."
            if name == "sync":                  # what else is absent is still said (review: a clone has no checkout)
                return " ".join([said, f"RTL: {self.no_rtl or self._words('words', RTL_WORDS)}.", f"Board: {NO_BOARD}."])
            return said
        if name == "sync":
            rtl = self._rtl_said(backend)
            return " ".join([ABOUT] + ([rtl] if rtl else []) + [f"Board: {NO_BOARD}."])
        if name == "channel" and self.V is not None:
            return self._quantised()
        if name == "judge":
            return (f"{self.no_record}." if self.record is None else
                    "The packet start must match exactly and the CFO must fall within a limit. Limits come from a "
                    "sweep of the RTL against the model over SNR, CFO and packet position, with a 1.5x margin; "
                    "between two swept SNRs the lower one's limit applies. A packet the sync cannot take is judged by "
                    "what it reports; settings outside the sweep are not judged." +
                    (" " + self.rtl.recorded if getattr(self.rtl, "recorded", None) else ""))
        return None

    def _quantised(self) -> str:
        """Where the page leaves the Source's units (review 2, F5): the Channel ends in the RTL's input words, read
        from the vectors module that makes them (its saturation bounds and backoff), never typed in."""
        lo, hi = np.iinfo(np.int16).min, np.iinfo(np.int16).max
        return ("The Channel adds noise at the SNR and turns the packet by the CFO, then quantises it to the RTL's "
                f"input words: 16-bit signed I and Q ({lo}..{hi}), the RMS {self.V.BACKOFF_DB:g} dB below full scale. "
                "Its envelope and spectrum are in those integer units, so they read far above the Source's.")

    def _rtl_said(self, backend: str) -> str | None:
        if self.rtl is None:
            return f"RTL: {self.no_rtl}."
        res = getattr(self.session, "rtl", None)
        if backend != "rtl" or res is None:
            return None
        if res["state"] != "ok":
            return f"RTL: {res['plain']}."
        who = self._words("who", "the server")
        same = {True: f"{who} was given exactly the input this page shows",
                False: f"{who} was given a DIFFERENT input from the one this page shows"}[res["same_input"]]
        return f"RTL: {self._words('words', RTL_WORDS)}; {same}."

    def header_extra(self, hdr: dict, backend: str) -> None:
        res = getattr(self.session, "rtl", None) if backend == "rtl" else None
        hdr["bases"] = ["model", "RTL"] if res is not None else ["model"]
        if res is not None and hdr["backends"].get("rtl", {}).get("packets_per_s") is not None:
            hdr["backends"]["rtl"]["timed"] = self._words("timed", self.RTL_TIMED)      # what the rate measured, said beside it
        if res is not None:
            hdr["label"] = self._rtl_said(backend)[len("RTL: "):]
            if res.get("rtl_label_public"):            # the build id in the tooltip only (review 2, F4)
                hdr["label_title"] = f"The RTL build that ran: {res['rtl_label_public']}"

    def emit(self, session, views, state):
        if not session.caps:
            for b in self.VIEWS:
                yield (self.VIEWS[b][0], {"block": b, "packet": 0, "basis": "model", "t": 0,
                                          "withheld": self.missing or "no capture", "absent": True}, None)
            return
        for n, cap in enumerate(session.caps):
            views = {**analyzer.DEFAULTS, **(views or {})}      # a caller with no view settings: the defaults
            yield from self._packet(n, cap, session, views, self.view_state(state, views))

    def _packet(self, n: int, cap: dict, session, views: dict, state: dict):
        def msg(view, block, arr, **extra):
            u8 = np.asarray(arr).dtype == np.uint8
            arr = np.ascontiguousarray(arr, dtype=np.uint8 if u8 else np.float32)
            return (view, {"block": block, "packet": n, "basis": "model", "t": n, "dtype": "u8" if u8 else "f32",
                           "shape": list(arr.shape), **extra}, arr.tobytes())
        t, truth, judged = cap["taps"], cap["truth"], cap["judge"]
        start_mark = [{"at": truth["start"], "label": "packet sent"}] if truth["start"] is not None else []
        for block, x in (("source", cap["clean"]), ("channel", cap["rx"])):
            env, red = compute.envelope(x)
            words = " (the RTL's 16-bit input words)" if block == "channel" else ""
            yield msg("envelope", block, env, **red, markers=start_mark,
                      label=f"envelope of the {WINDOW}-sample window{words}")
            for view, extra, arr in analyzer.messages(x, views, state[block]):
                yield msg(view, block, arr, **extra)
        cfo = truth["cfo_hz"]
        every = [WV.tones(c["rx"], c["truth"]["start"]) for c in session.caps]    # one axis for the run's packets
        yield WV.tones_msg("channel", n, "model", WV.tones(cap["rx"], truth["start"]),
                          "no packet sent" if truth["start"] is None else "the window ends inside the long field",
                          title="L-LTF tones, CFO in", extent=WV.extent(*every),
                          caption=f"The long training field's 52 tones as the Channel delivers them: the FFT of each of its "
                                  f"two 64-sample symbols at the packet's true start, 1 = their RMS. {WV.cfo_words(cfo)}")
        ratio = t.get("ratio")
        if ratio is None or ratio.size < 2:
            yield ("correlation", {"block": "sync", "packet": n, "basis": "model", "t": n,
                                   "withheld": f"refused: {t['refused']}", "absent": True}, None)
        else:
            vp = {"series": "lstf_metric", "threshold": self.l0.DETECT_THRESHOLD,
                  "title": "detect: lag-16 autocorrelation over power",
                  "marker": {"of": "detect", "name": "trigger"}}
            hdr = correlation_header(vp, at=t.get("start"), drawn=int(ratio.size))
            spans, why = self._past_end(t, truth, int(ratio.size))
            notes = [f"no trigger: {t['refused']}" if t.get("start") is None else self._early(t, truth), why]
            hdr.update(spans=spans, **({"note": "; ".join(filter(None, notes))} if any(notes) else {}))
            yield msg("correlation", "sync", ratio, **hdr)
        rtl = getattr(session, "rtl", None)
        yield WV.sync_tones(n, t, cap, rtl)
        if rtl is not None:
            yield from self._rtl_packet(n, cap, rtl)
            return
        rows = self._estimates(t, truth)
        yield ("estimates", {"block": "sync", "packet": n, "basis": "model", "t": n, "rows": rows,
                             **({"note": self._unjudged(truth)} if t["refused"] is None else {})}, None)
        if t.get("out") is None:
            yield ("envelope", {"block": "sync", "packet": n, "basis": "model", "t": n,
                                "withheld": f"refused: {t['refused']}", "absent": True}, None)
        else:
            out = t["out"][:SHOWN_OUT]
            env, red = compute.envelope(out / _peak(out))
            yield msg("envelope", "sync", env, **red, label=f"output from the packet start, offset removed ({UNIT})",
                      markers=[{"at": a, "label": lab} for a, lab in FIELDS if a < out.size])
        rows = judged["rows"] or [{"name": "verdict", "unit": "", "value": None, "reference": None,
                                   "verdict": judged["verdict"], **({"why": judged["why"]} if judged["why"] else {})}]
        yield ("estimates", {"block": "judge", "packet": n, "basis": "model", "t": n, "rows": rows,
                             "verdict": judged["verdict"], "tolerance": judged["tolerance"]}, None)

    def _rtl_packet(self, n: int, cap: dict, res: dict):
        """The sync estimates, output envelope and judge of one capture under rtl (basis RTL), or why they are absent."""
        row = cap.get("rtl")
        if row is None:
            for view, block in (("estimates", "sync"), ("envelope", "sync"), ("estimates", "judge")):
                yield (view, {"block": block, "packet": n, "basis": "RTL", "t": n, "withheld": res["plain"] or
                              "the RTL returned no row for this capture", "absent": True}, None)
            return
        said = "the RTL against the model on the same input; the Judge block applies the tolerances"
        rows = []
        for name, unit, v, ref in (("packet start", "sample", row["packet_rtl"], row["packet_model"]),
                                   ("coarse CFO estimate", "Hz", row["coarse_cfo_rtl_hz"], None),
                                   ("fine CFO estimate", "Hz", row["cfo_rtl_hz"], row["cfo_model_hz"]),
                                   ("delay", "", row["delay_clocks"], None),
                                   ("outcome", "", row["status"], row["model_status"])):
            r = {"name": name, "unit": unit, "value": round(v, 1) if isinstance(v, float) else v, "reference": ref,
                 "reference_kind": "estimate", "verdict": "not_judged", "why": said, "words": {"verdict": ""}}
            if name == "delay":
                r["words"].update(value=self._delay(v), reference="—")
            elif name == "outcome":
                r["words"].update(value=J.outcome(v), reference=J.outcome(ref))
            elif isinstance(v, (int, float)) and isinstance(ref, (int, float)):
                r["difference"] = v - ref
            rows.append(r)
        yield ("estimates", {"block": "sync", "packet": n, "basis": "RTL", "t": n, "rows": rows,
                             "note": f"Not judged here: {said}."}, None)
        if row["samples_rtl"]:
            out = _iq(row["samples_rtl"])
            env, red = compute.envelope(out / _peak(_iq(row["samples_model"]) if row["samples_model"] else out))
            arr = np.ascontiguousarray(env, dtype=np.float32)
            yield ("envelope", {"block": "sync", "packet": n, "basis": "RTL", "t": n, "dtype": "f32",
                                "shape": list(arr.shape), **red, "label": f"RTL output from the packet start ({UNIT})",
                                "markers": [{"at": a, "label": lab} for a, lab in FIELDS]}, arr.tobytes())
        else:
            yield ("envelope", {"block": "sync", "packet": n, "basis": "RTL", "t": n, "absent": True,
                                "withheld": f"the RTL found no packet ({row['model_status_text'] or row['status']})"},
                   None)
        j, m = cap["judge_rtl"], cap["judge"]
        rows = [{**r, "basis": "RTL"} for r in j["rows"]] + [
            {**r, "basis": "model", "name": f"{r['name']} (model vs {'expected' if r['name'] == 'outcome' else 'truth'})"}
            for r in m["rows"]]
        made = [b for b in ("RTL", "model") if any(r["basis"] == b for r in rows)]
        if not rows:
            rows = [{"name": "verdict", "unit": "", "value": None, "reference": None, "verdict": j["verdict"],
                     **({"why": j["why"]} if j["why"] else {})}]
        yield ("estimates", {"block": "judge", "packet": n, "basis": "RTL", "t": n, "rows": rows,
                             **({"bases": made} if len(made) > 1 else {}),
                             "verdict": j["verdict"], "tolerance": j["tolerance"],
                             **({"why": j["why"]} if j["why"] else {})}, None)

    def _delay(self, clocks) -> str:
        """The RTL's delay in clocks and, at the clock WLAN_Sync's testbench states, in microseconds."""
        if not isinstance(clocks, (int, float)):
            return "—"
        clk = M.clock_hz()
        return f"{clocks:,} clocks" + (f" ({clocks / clk * 1e6:.1f} µs at {clk / 1e6:g} MHz)" if clk else "")

    def _past_end(self, t: dict, truth: dict, size: int) -> tuple[list[dict], str]:
        """The detect ratio's tail past the packet (F10): from the first index whose later window (the one whose power
        divides) reaches past the packet's last sample, that window holds less and less of the packet and, p indices
        on, none; the ratio then divides by the noise's power, not the packet's, so it has no meaning there and may
        cross the threshold. Shaded, never clipped: ([{from, to, label}], its words), or ([], "") with no packet end
        inside the drawn ratio."""
        e, p, w = truth.get("end"), self.l0.SHORT_PERIOD, self.l0.DETECT_WINDOW
        a = None if e is None else e - p - w + 2          # ratio[i]'s later window is y[i + p, i + p + w - 1]
        if a is None or not 0 <= a < size:
            return [], ""
        trig = t.get("start")
        done = (f"the detector already triggered at sample {trig}" if trig is not None and trig < a
                else f"the trigger at sample {trig} falls in it" if trig is not None else "")
        why = (f"the packet's last sample is {e}: from sample {a} the {w} samples whose power the detector divides "
               f"by run past it, and from {e - p + 1} they hold only noise, so the ratio there means nothing and may "
               "cross the threshold" + (f"; {done}" if done else ""))
        return [{"from": a, "to": size - 1, "label": "window past the packet's end"}], why

    def _early(self, t: dict, truth: dict) -> str:
        """Why the trigger lies before the packet's first sample: ratio[n] is taken over y[n .. n + p + w - 1], so its
        window meets the packet before n does; "" when the trigger is not explained by that."""
        span = self.l0.SHORT_PERIOD + self.l0.DETECT_WINDOW
        lead = 0 if truth["packet"] is None or t.get("start") is None else truth["packet"] - t["start"]
        if not 0 < lead < span:
            return ""
        return (f"the trigger is {lead} sample{'' if lead == 1 else 's'} before the packet's first, as it should be: the "
                f"ratio at a sample is taken over the {span} samples from it on, so it rises while the packet is still ahead")

    @staticmethod
    def _unjudged(truth: dict) -> str:
        """The Sync table's one note: nothing here is judged, and every position is counted after the prefilter."""
        basis = "" if truth["packet"] is None else (" The trigger and the start count samples after the prefilter: "
                                                    f"true start {J.true_start(truth)}.")
        return "Not judged here: the Judge block judges the start and the CFO." + basis

    def _estimates(self, t: dict, truth: dict) -> list[dict]:
        """The sync's estimates beside the truth, every position on ONE basis: samples after the prefilter (the true
        start is the packet's first sample plus the prefilter's delay). Not judged here: the note says so once."""
        said = "the Judge block judges the start and the CFO"
        if t["refused"] is not None:
            return [{"name": "refused", "unit": "", "value": None, "reference": None, "verdict": "not_judged",
                     "why": f"{t['refused']} ({t['stage']})"}]
        after = None if truth["packet"] is None else truth["packet"] - t["start"]
        rows = [("trigger", "sample", t["start"], None),        # fires before the start by design: no reference
                ("coarse CFO estimate", "Hz", round(t["coarse_hz"], 1), truth["cfo_hz"]),
                ("packet start after the trigger", "sample", t["timing"], after),
                ("packet start", "sample", t["packet"], truth["packet"]),
                ("fine CFO estimate", "Hz", round(t["fine_hz"], 1), truth["cfo_hz"])]
        out = []
        for name, unit, v, ref in rows:
            r = {"name": name, "unit": unit, "value": v, "reference": ref, "verdict": "not_judged", "why": said,
                 "words": {"verdict": ""} if ref is not None else {"reference": "—", "difference": "—", "verdict": ""}}
            if v is not None and ref is not None:
                r["difference"] = v - ref
            out.append(r)
        return out

    @staticmethod
    def _correlation_note(t: dict, g, field: int) -> str:
        """The estimate correlation's caption (review 2, F4): where x = 0 is, its unit, and what its peak says."""
        pk = int(np.argmax(g)) if g.size else None
        at = None if t.get("timing") is None else t["timing"] + WV.LTF_AT      # where the sync puts the field's first sample
        tail = "" if pk is None or at is None else (
            (f"; its highest peak, at x = {pk}, is where" if pk == at else
             f"; its highest peak is at x = {pk}; the sync took x = {at}, where")
            + f" the whole {field}-sample long training field lines up: x = {at} is its first sample, its guard interval "
              f"included, and its first 64-sample symbol starts {WV.LTF_SYMBOLS[0] - WV.LTF_AT} samples later, at "
              f"x = {at + WV.LTF_SYMBOLS[0] - WV.LTF_AT} ({CLAUSE}). The packet starts {WV.LTF_AT} samples before the "
              f"field, {t['timing']} samples after the trigger")
        return (f"x: samples after the trigger (x = 0 is sample {t.get('start')}, counted after the prefilter); "
                "y: the squared correlation with the long training field, 1 at its peak" + tail)

    @staticmethod
    def _estimate_grid(t: dict, truth: dict) -> dict:
        """The estimate stage's numbers, each beside the truth the Source kept (none for a value with no truth)."""
        def say(v):
            return "—" if v is None else f"{v:.1f}" if isinstance(v, float) else str(v)   # as the core's qty: no separator
        off = None if truth["packet"] is None or t.get("start") is None else truth["packet"] - t["start"]
        rows = [("coarse CFO estimate (Hz)", t.get("coarse_hz"), truth["cfo_hz"]),
                ("packet start after the trigger (samples)", t.get("timing"), off),
                ("packet start (sample)", t.get("packet"), truth["packet"]),
                ("fine CFO estimate (Hz)", t.get("fine_hz"), truth["cfo_hz"])]
        return {"kind": "grid", "basis": "model", "title": "estimates beside the truth",
                "columns": ["estimate", "value", "truth"], "rows": [[n, say(v), say(r)] for n, v, r in rows]}

    # -- inside the Sync block ----------------------------------------------------------------------------------
    def api(self, method: str, path: str, query: dict):
        q = {k: (v[0] if isinstance(v, list) else v) for k, v in query.items()}
        if (method, path) == ("GET", "/api/source"):
            out = WV.listing(q.get("block", ""), self.values["sync"].get("backend", "math"), self.V, self.l0,
                             self._root(), q.get("stage"))
            return (200, out) if out else (404, {"error": "no code for that block"})
        if method != "GET" or not path.startswith("/api/sync/"):
            return None
        kind = path.rsplit("/", 1)[1]
        try:
            if kind == "graph":
                return 200, {"schema": "radiolab.stagegraph/1", **copy.deepcopy(STAGES), "traces": False,
                             "about": ABOUT, "lease": "none", "traced": []}
            if kind == "minis":
                return 200, self.minis(int(q["packet"]))
            if kind == "view":
                return 200, self.stage_view(int(q["packet"]), q["stage"])
        except (KeyError, ValueError, IndexError) as e:
            return 400, {"error": self.unavailable(path, e)}
        return None

    def _cap(self, packet: int) -> dict:
        caps = self.session.caps
        if not 0 <= packet < len(caps):
            raise KeyError(packet)
        return caps[packet]["taps"]

    # a stage view carries every sample of one packet window (3700): a zoom then reaches sample resolution, one L-STF
    # period (16 samples) drawn sample by sample (review 2, F3); only a longer series is thinned
    STAGE_POINTS = 4096

    @staticmethod
    def _thin(a: np.ndarray, most: int = STAGE_POINTS) -> tuple[list, int]:
        step = max(1, -(-a.size // most))
        return [round(float(v), 5) for v in a[::step]], step

    def stage_view(self, packet: int, stage: str) -> dict:
        if stage not in {n["id"] for n in STAGES["nodes"]}:
            raise KeyError(stage)
        if not self.session.caps:
            return {"stage": stage, "packet": packet, "lease": "none", "bases": ["none"],
                    "views": [{"kind": "note", "basis": "none", "text": self.missing or "no capture"}]}
        t = self._cap(packet)
        views = []
        if stage == "prefilter" and "y" in t:
            views.append(WV.filter_view(self.l0.TAPS, t["x"], t["y"]))
            re_, step = self._thin(t["y"].real)
            views.append({"kind": "iq", "basis": "model", "title": "prefiltered samples", "re": re_,
                          "im": self._thin(t["y"].imag)[0], "n": int(t["y"].size), "step": step})
        elif stage == "detect" and "ratio" in t:
            d, step = self._thin(t["ratio"])
            truth = self.session.caps[packet]["truth"]
            spans, why = self._past_end(t, truth, int(t["ratio"].size))
            early = self._early(t, truth)
            said = ([early[0].upper() + early[1:] + "."] if early else []) + ([f"Shaded: {why}."] if why else [])
            views.append({"kind": "series", "basis": "model", "title": "lag-16 autocorrelation over power",
                          "data": d, "n": int(t["ratio"].size), "step": step, "spans": spans,
                          "marks": {"threshold": self.l0.DETECT_THRESHOLD, "markers": [] if t.get("start") is None else
                                    [{"at": int(t["start"]), "label": f"trigger {t['start']}"}]},
                          **({"note": " ".join(said)} if said else {})})
            views.append({"kind": "table", "basis": "model", "title": "detector",
                          "rows": [["threshold", self.l0.DETECT_THRESHOLD], ["run", f"{self.l0.DETECT_RUN} samples"],
                                   ["trigger", t.get("start", "none")]]})
        elif stage == "estimate" and "g" in t:
            g = t["g"] / (float(np.max(t["g"])) or 1.0)
            d, step = self._thin(g)
            views.append({"kind": "series", "basis": "model",
                          "title": "correlation power with the long training field (1 = its peak)",
                          "data": d, "n": int(g.size), "step": step, "x_unit": "samples",
                          "note": self._correlation_note(t, g, int(self.l0.long_training_field().size))})
            views.append(self._estimate_grid(t, self.session.caps[packet]["truth"]))
        elif stage == "output" and "out" in t:
            o = t["out"][:SHOWN_OUT]
            row = self.session.caps[packet].get("rtl") or {}
            row = row if row.get("samples_rtl") else {"samples_model": [(v.real, v.imag) for v in o]}
            unit = _peak(_iq(row["samples_model"]) if row.get("samples_model") else _iq(row["samples_rtl"]))
            for basis, key in (("RTL", "samples_rtl"), ("model", "samples_model")):   # the RTL's beside the model's
                if row.get(key):
                    z = _iq(row[key]) / unit
                    views.append({"kind": "iq", "basis": basis,
                                  "title": f"{basis} output from the packet start, first {z.size} samples ({UNIT})",
                                  "re": [round(float(v), 5) for v in z.real], "im": [round(float(v), 5) for v in z.imag],
                                  "n": int(z.size), "step": 1})
        if not views:
            views.append({"kind": "note", "basis": "model", "text": f"refused before this stage: {t['refused']}"})
        return {"stage": stage, "packet": packet, "lease": "none", "views": views,
                "bases": sorted({v["basis"] for v in views})}

    def minis(self, packet: int) -> dict:
        ids = [n["id"] for n in STAGES["nodes"]]
        if not self.session.caps:
            return {"packet": packet, "minis": {s: {"kind": "text", "t": self.missing or "no capture"} for s in ids},
                    "rtl": {}, "held": []}
        t = self._cap(packet)
        src = {"prefilter": np.abs(t["y"]) if "y" in t else None, "detect": t.get("ratio"), "estimate": t.get("g"),
               "output": np.abs(t["out"][:SHOWN_OUT]) if "out" in t else None}
        out = {}
        for s in ids:
            a = src[s]
            out[s] = ({"kind": "line", "y": self._thin(a, 64)[0]} if a is not None and a.size > 1 else
                      {"kind": "text", "t": f"refused: {t['refused']}"})
        made = {"output": ["RTL", "model"]} if (self.session.caps[packet].get("rtl") or {}).get("samples_rtl") else {}
        return {"packet": packet, "minis": out, "rtl": {}, "held": [], "made": made}      # made: a stage's bases, its views'


LOCAL_HOSTS = ("127.0.0.1", "localhost")


def local_rtl(wlansync, build, record=None, work=None):
    """(rtl, no_rtl) for ``--rtl-local``: the local RTL when it can run here, else None and the page's sentence for why
    (no checkout, no Verilator, no generated RTL): a stated absence, never an exception."""
    from .wlansync_local import Local, plain
    rtl = Local(wlansync, build, record, work)
    if rtl.state == "active":
        return rtl, NO_RTL
    said = f" {rtl.recorded[0].lower()}{rtl.recorded[1:].rstrip('.')}" if rtl.recorded else ""
    return None, f"the RTL on this machine could not run: {plain(rtl.state)}" + (f";{said}" if said else "")


def main(argv=None) -> int:
    import tempfile
    from . import catalogue
    ap = argparse.ArgumentParser(prog="python -m radiolab.demos.wlansync", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("serve", help="the Wi-Fi sync demo in the browser (private tier)")
    sp.add_argument("--wlansync", default=None, help=f"the WLAN_Sync checkout (default ${M.ENV})")
    sp.add_argument("--record", default=None, help=f"the sweep record (default ${J.ENV}); pinned by sha256")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8098)
    sp.add_argument("--rate", type=float, default=1.0)
    sp.add_argument("--cache", type=Path, default=None)
    sp.add_argument("--rtl-origin", default=None, help="the hosted RTL's origin (product wlansync); adds the rtl backend")
    sp.add_argument("--invitation", type=Path, default=None, help="the evaluation invitation file for --rtl-origin")
    sp.add_argument("--rtl-local", action="store_true", help="run the RTL on this machine (Verilator); needs --rtl-build")
    sp.add_argument("--rtl-build", type=Path, default=None,
                    help="the build directory wlansync_tutorial.hls --out wrote (its RTL in hls/syn/verilog)")
    sp.add_argument("--rtl-gallery", type=Path, default=None,
                    help="recorded RTL runs in place of an RTL (wlansync_public record writes such a file)")
    catalogue.add_argument(sp)
    args = ap.parse_args(argv)
    if args.host not in LOCAL_HOSTS:
        ap.error(f"--host {args.host}: refused; this demo serves the private tier on 127.0.0.1 only")
    page = catalogue.page(ap, args.demos, Wlansync.DEMO)
    rtl, no_rtl = None, NO_RTL
    cache = args.cache or Path(tempfile.mkdtemp(prefix="radiolab-wlansync-"))
    if sum(map(bool, (args.rtl_local, args.rtl_origin, args.rtl_gallery))) > 1:
        ap.error("--rtl-local, --rtl-origin and --rtl-gallery: refused together; the page has one RTL")
    if args.rtl_build is not None and not args.rtl_local:
        ap.error("--rtl-build needs --rtl-local")
    if args.rtl_local:
        if args.rtl_build is None:
            ap.error("--rtl-local needs --rtl-build")
        rtl, no_rtl = local_rtl(args.wlansync, args.rtl_build, args.record, cache / "rtl")
    elif args.rtl_origin:
        if args.invitation is None:
            ap.error("--rtl-origin needs --invitation")
        if GatewayClient is None:       # stated on the page, never a crash
            print(f"--rtl-origin: no gateway in this edition; serving without it ({NO_GATEWAY})")
            no_rtl = NO_GATEWAY
    if args.rtl_origin and GatewayClient is not None:
        client = R.Client(GatewayClient(args.rtl_origin, args.invitation))
        state = client.activate()       # never raises: an origin that does not answer is UNREACHABLE
        if state in ("active", R.UNREACHABLE):
            rtl = client                 # unreachable: rtl is offered, each run says why and tries again
        else:
            no_rtl = f"the hosted RTL at {args.rtl_origin} is not available: {R.plain(state)}"
    if args.rtl_gallery:
        from .wlansync_public import recorded_live
        live = recorded_live(cache, args.rtl_gallery, args.wlansync, args.record)
    else:
        live = Wlansync(cache, wlansync=args.wlansync, record=args.record, rtl=rtl, no_rtl=no_rtl)
    from ..views.server import serve
    serve(live.factory, args.host, args.port, args.rate, control=live.control,
          api=lambda m, p, q: page.api(m, p) or live.api(m, p, q), loop=True, next_run=live.next_run, notes=False)
    return 0


if __name__ == "__main__":
    from radiolab.demos.wlansync import main as _main
    raise SystemExit(_main())
