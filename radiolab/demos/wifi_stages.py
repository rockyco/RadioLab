# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The RX stage knobs: settings of the receiver model's own stages, tunable under the math backend.

Each knob is a setting the model already has (a default argument, a module constant, or a correction it applies),
so its default is read from the model, never typed in here, and a receiver at the defaults is the exported model
untouched (``receive`` then calls the model's ``receive`` as it is). A setting away from its default is applied for
the one call by putting a substitute in the model module's namespace (the stage functions call each other through
it) and restoring it after; the model's files are not edited. The model runs on AlgoSilicon's server
(``models.private``); this module is the knobs, not the model. Every receive in the demo goes through
``receive`` under ``LOCK``, so no call ever sees another call's substitutes.

Without AlgoSilicon's model the open textbook receiver (``models/wifi/rx_open.py``) is the model these knobs set
(``OPEN``, ``LABEL`` and ``STAGE_NOTE`` say so); with no receiver at all (``RADIOLAB_RX=none``, ``AVAILABLE`` False) there are no stage knobs (``KNOBS`` and ``DEFAULTS`` empty: a
default is the model's, never typed in here), and ``receive`` raises ``private.PrivateModelMissing``; the demo then
shows ``NOTE`` where the receiver's views would be.

Four stages carry knobs (detect, cfo, ofdm, eq/pilot); the six described-only stages (demap, deinterleave, bcc,
ldpc, fcs, control) carry none, whichever receiver runs (the open receiver's Code tab shows their code). Under
``rtl`` and ``board`` the knobs are greyed: the RTL build fixes these settings, and the model run beside the RTL is
at the defaults so that model vs RTL stays a comparison of the same receiver.

    KNOBS            [{stage, name, label, type, ..., default, what}]
    DEFAULTS         {name: default}
    receive(x, taps=False, stages=None) -> the model's receive dict, with ``stages`` {name: value} applied
    AVAILABLE, NOTE  whether the model is installed; what the demo says where it is not
"""
from __future__ import annotations

import inspect
import math
import threading

import numpy as np

from ..models import private

RECEIVER = private.receiver()             # "server" | "wheel" | "open" | None (models.private, RADIOLAB_RX)
AVAILABLE = RECEIVER is not None
OPEN = RECEIVER == private.OPEN
NOTE = ("The receiver runs on AlgoSilicon's server. See it on the hosted demo, or ask hello@algosilicon.com for an "
        "invitation or an evaluation package.")
LABEL = ("open textbook receiver" if OPEN else "AlgoSilicon receiver" if AVAILABLE else None)
STAGE_NOTE = ("Decoded here by the open textbook receiver (models/wifi/rx_open.py, Apache-2.0), not AlgoSilicon's "
              "tuned receiver, which runs on AlgoSilicon's server: see it on the hosted demo, or ask "
              "hello@algosilicon.com for an invitation or an evaluation package.") if OPEN else None
rm = private.rx_stages() if AVAILABLE else None
rx_public = private.rx() if AVAILABLE else None


def _knobs() -> list[dict]:
    """The stage knobs, their defaults and ranges read from the model; none without it."""
    if not AVAILABLE:
        return []
    threshold = inspect.signature(rm.packet_detect).parameters["threshold"].default
    return [
        {"stage": "detect", "name": "detect_threshold", "label": "detection threshold", "type": "float",
         "min": 0.2, "max": 0.95, "step": 0.05, "default": threshold, "unit": "",
         "what": "a packet starts where the L-STF autocorrelation exceeds this fraction of the signal power; lower finds "
                 "weaker packets and fires on noise sooner",
         # the metric is the signal's share of the power, snr/(1+snr): at the SNR putting it midway between the default
         # and the top of the range (on the SNR knob's 0.5 dB grid), the default detects and the top does not (the UI sweep measures it there)
         "effect_when": {"channel/snr_db": round(20 * math.log10(((threshold + 0.95) / 2) / (1 - (threshold + 0.95) / 2))) / 2}},
        {"stage": "cfo", "name": "coarse_cfo", "label": "coarse CFO correction", "type": "bool", "default": True,
         "what": f"derotate by the lag-16 L-STF estimate; off, the fine step alone must catch the whole CFO, and it "
                 f"wraps past +/-{rm.FS / (2 * 64) / 1e3:.0f} kHz (fs / 128)",
         "effect_when": {"channel/cfo_hz": round(1.25 * rm.FS / (2 * 64))}},      # past the fine step's range
        {"stage": "cfo", "name": "fine_cfo", "label": "fine CFO correction", "type": "bool", "default": True,
         "what": "derotate by the lag-64 L-LTF estimate of what the coarse step left"},
        {"stage": "ofdm", "name": "cp_backoff", "label": "FFT window back-off", "type": "int",
         "min": 0, "max": rm.CP, "step": 1, "default": rm.BACKOFF, "unit": "samples",
         "what": "start each FFT this many samples into the cyclic prefix; near 0 a late timing estimate cuts into "
                 "the next symbol, near the full prefix a long channel leaks the previous one into the window"},
        {"stage": "eq/pilot", "name": "pilot_tracking", "label": "pilot phase tracking", "type": "bool", "default": True,
         "what": "remove each symbol's common phase measured on the four pilots; off, residual CFO and phase noise "
                 "rotate the constellation over the packet"},
    ]


KNOBS = _knobs()
DEFAULTS = {k["name"]: k["default"] for k in KNOBS}
STAGES = sorted({k["stage"] for k in KNOBS})
LOCK = threading.RLock()


def changed(stages: dict | None) -> dict:
    """The settings in ``stages`` away from their defaults (an unknown name is refused)."""
    out = {}
    for name, value in (stages or {}).items():
        if name not in DEFAULTS:
            raise KeyError(f"no RX-PHY stage knob {name!r} (knobs: {sorted(DEFAULTS)})")
        if value != DEFAULTS[name]:
            out[name] = value
    return out


def _substitutes(s: dict) -> dict:
    """{model module attribute: substitute} for the settings away from their defaults."""
    sub = {}
    if "detect_threshold" in s:
        detect, th = rm.packet_detect, float(s["detect_threshold"])
        sub["packet_detect"] = lambda x, threshold=th: detect(x, th)
    if s.get("coarse_cfo") is False:
        sub["coarse_cfo"] = lambda x, det: 0.0
    if s.get("fine_cfo") is False:
        sub["fine_cfo"] = lambda x, t: 0.0
    if "cp_backoff" in s:
        sub["BACKOFF"] = int(s["cp_backoff"])
    if s.get("pilot_tracking") is False:
        sub["pilot_track"] = lambda y, h, pilots, tones=rm.LEGACY: 0.0
    return sub


def receive(x: np.ndarray, taps: bool = False, stages: dict | None = None) -> dict:
    if not AVAILABLE:
        raise private.PrivateModelMissing(f"no receiver runs here ({private.RX_ENV}=none): " + NOTE)
    sub = _substitutes(changed(stages))
    x = np.asarray(x, np.complex128)
    with LOCK:
        saved = {name: getattr(rm, name) for name in sub}
        try:
            for name, value in sub.items():
                setattr(rm, name, value)
            return rx_public.receive(x, taps=taps)
        finally:
            for name, value in saved.items():
                setattr(rm, name, value)
