# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The WLAN_Sync model, found through a configured path and run stage by stage (the Wi-Fi sync demo's math backend).

WLAN_Sync (github.com/rockyco/WLAN_Sync, Apache-2.0) is a package of its own, never copied here: ``find`` imports its
``wlansync_tutorial`` from the directory ``RADIOLAB_WLANSYNC`` names (or the one passed), and says why when it cannot.

    find(where)              (vectors, l0) modules, or raises Missing with the visitor's sentence
    taps(l0, x)              one capture through the model's stages: every stage's output kept for the views, the
                             refusal (its text) where a stage refuses; the result equals ``l0.sync`` (a test holds it)
"""
from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

import numpy as np

ENV = "RADIOLAB_WLANSYNC"
PACKAGE = "wlansync_tutorial"
NOT_INSTALLED = "the WLAN_Sync model is not installed"


class Missing(RuntimeError):
    pass


def find(where: str | Path | None = None):
    """(vectors, l0) from the WLAN_Sync checkout at ``where`` (default: $RADIOLAB_WLANSYNC)."""
    where = where or os.environ.get(ENV)
    if not where:
        raise Missing(f"{NOT_INSTALLED} (no path configured)")
    root = Path(where).expanduser().resolve()
    if not (root / PACKAGE / "l0.py").is_file() or not (root / PACKAGE / "vectors.py").is_file():
        raise Missing(f"{NOT_INSTALLED} (no model at the configured path)")
    loaded = sys.modules.get(PACKAGE)
    if loaded is not None and Path(loaded.__file__).resolve().parent != root / PACKAGE:
        raise Missing(f"{NOT_INSTALLED} (another copy is already loaded)")
    sys.path.insert(0, str(root))
    try:
        return importlib.import_module(f"{PACKAGE}.vectors"), importlib.import_module(f"{PACKAGE}.l0")
    finally:
        sys.path.remove(str(root))



def clock_hz() -> float | None:
    """The RTL's clock (Hz) as WLAN_Sync's own testbench states it (``rtl.CLOCK_HZ``), after ``find``; None if it
    states none (a delay is then said in clocks only)."""
    try:
        return float(importlib.import_module(f"{PACKAGE}.rtl").CLOCK_HZ)
    except (ImportError, AttributeError, TypeError, ValueError):
        return None


def detect_ratio(l0, y: np.ndarray) -> np.ndarray:
    """The detector's metric: |lag-16 autocorrelation| over the window's power, per index (the model's own form)."""
    p, w = l0.SHORT_PERIOD, l0.DETECT_WINDOW
    if len(y) <= p:
        return np.zeros(0)
    corr = l0._window_sum(y[p:] * np.conj(y[: len(y) - p]), w)
    power = l0._window_sum(np.abs(y[p:]) ** 2, w)
    count = max(len(y) - p - w + 1, 0)
    corr, power = corr[:count], power[:count]
    peak = power.max() if count else 0.0
    return np.abs(corr) / np.maximum(power, 1e-9 * peak + 1e-30)


def taps(l0, x) -> dict:
    """Every stage's output for one capture: prefilter y, detect (ratio, start), estimate (coarse_hz, the long-field
    correlation g, timing, packet, fine_hz), output (out); ``refused`` the refusing stage's text, else None."""
    x = np.asarray(x, dtype=complex).ravel()
    t = {"x": x, "refused": None, "stage": None}
    try:
        t["stage"] = "prefilter"
        y = t["y"] = l0.prefilter(x)
        t["stage"] = "detect"
        t["ratio"] = detect_ratio(l0, y)
        start = t["start"] = l0.find_packet_start(y)
        t["stage"] = "estimate"
        a = y[start:]
        coarse = t["coarse_hz"] = l0.estimate_coarse_offset(a)
        b = l0._derotate(a, coarse)
        t["g"] = np.abs(np.correlate(b[: l0.SEARCH_LEN], l0.long_training_field(), mode="valid")) ** 2 \
            if len(b) >= l0.SEARCH_LEN else np.zeros(0)
        timing = t["timing"] = l0.locate_long_field(b)
        if start + timing < 0:
            raise l0.Refused("the timing lands before the capture")
        packet = t["packet"] = start + timing
        z = y[packet:]
        fine = t["fine_hz"] = l0.estimate_fine_offset(l0._derotate(z, coarse), coarse)
        t["stage"] = "output"
        t["out"] = l0._derotate(z, fine)
        t["stage"] = None
    except l0.Refused as e:
        t["refused"] = str(e)
    return t
