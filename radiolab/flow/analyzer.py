# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The spectrum analyzer every profile shares, application-neutral: its view settings (the knobs a page renders in
the "views" group), their defaults, the accumulators the views keep across a stream's runs, and the spectrum,
waterfall and persistence spectrum of one signal (MATLAB's spectrumAnalyzer and pspectrum 'persistence', in
``radiolab.views.compute``). A profile names the block whose signal it draws; nothing here names an application.

    DEFAULTS                          the "views" values a profile starts from
    knobs(views) -> [knob, ...]       the view knobs, each naming the views it shapes
    accumulators(views, series)       {hist: {series: trace}, wf, pers}: a stream's accumulators at the view knobs
    messages(x, views, acc, series)   (view, header extra, array) of x's spectrum, waterfall and persistence
"""
from __future__ import annotations

import numpy as np

from ..views import compute
from .knobs import _enum, _num

VIEWS = ("spectrum", "waterfall", "persistence")
WATERFALL_ROWS = 8          # the waterfall rows one run adds (each a spectrum of an equal slice of the signal)
DEFAULTS = {"nfft": 64, "depth": 96, "averaging": 1, "average": "running", "forgetting": 0.9, "trace": "normal",
            "wf_averaging": 1}
SHAPES = {"nfft": VIEWS, "depth": ("waterfall",), "trace": ("spectrum",), "average": ("spectrum",),
          "averaging": ("spectrum",), "forgetting": ("spectrum",), "wf_averaging": ("waterfall",)}


def knobs(vw: dict) -> list[dict]:
    """The analyzer's view knobs at ``vw`` (each with the views it shapes, and when its effect shows)."""
    out = [_enum("nfft", "FFT size", (64, 128, 256, 512), vw["nfft"]),
           _enum("depth", "waterfall depth", (16, 32, 64, 96, 128), vw["depth"], unit="rows"),
           _enum("trace", "spectrum trace", compute.TRACES, vw["trace"]),
           _enum("average", "averaging method", compute.AVERAGES, vw["average"]),
           _num("averaging", "averaging", "int", 1, 16, 1, vw["averaging"], "packets"),
           _num("forgetting", "forgetting factor", "float", 0.5, 0.99, 0.01, vw["forgetting"]),
           _num("wf_averaging", "waterfall averaging", "int", 1, 8, 1, vw["wf_averaging"], "rows")]
    vk = {k["name"]: k for k in out}          # by name: an index drifts when a knob is added
    for name, views in SHAPES.items():
        vk[name]["views"] = list(views)
    vk["averaging"]["note"] = "the running average's length (MATLAB's SpectralAverages)"
    vk["forgetting"]["note"] = "the exponential average's weight on the past (MATLAB's ForgettingFactor)"
    # each acts under its own method only, and on the plain trace: a max/min hold keeps the extremes since the settings
    # last changed, which an average's length or weight barely moves
    vk["average"]["effect_when"] = {"views/trace": "normal"}
    vk["averaging"]["effect_when"] = {"views/trace": "normal", "views/average": "running"}
    vk["forgetting"]["effect_when"] = {"views/trace": "normal", "views/average": "exponential"}
    vk["averaging"]["memory"] = "count"                 # how long each average takes to settle, in packets
    vk["forgetting"]["memory"] = "forgetting"
    vk["trace"]["note"] = ("max and min hold the averaged trace since the settings last changed "
                           "(MATLAB's MaxHoldTrace, MinHoldTrace)")
    vk["wf_averaging"]["note"] = "each row the running average of the last rows, in linear power: steadier, less sharp in time"
    return out


def trace_of(views: dict) -> compute.SpectrumTrace:
    """A spectrum trace at the view knobs: the averaging count, the method and its forgetting factor."""
    return compute.SpectrumTrace(int(views["averaging"]), views.get("average", "running"),
                                 float(views.get("forgetting", 0.9)))


def accumulators(views: dict, series=("out",)) -> dict:
    """A stream's accumulators: a spectrum trace per series, the waterfall averager and the persistence counts."""
    return {"hist": {k: trace_of(views) for k in series},
            "wf": compute.SpectrumTrace(int(views.get("wf_averaging", 1))), "pers": compute.Persistence()}


def messages(x, views: dict, acc: dict, series: str = "out"):
    """(view, header extra, array) of ``x``'s spectrum (the trace's series at the view knobs), its waterfall rows and
    its persistence spectrum, each added to ``acc`` (accumulators) so they build up over the stream's runs."""
    x = np.asarray(x)
    nfft, mode = int(views["nfft"]), views.get("trace", "normal")
    for name, arr in compute.trace_series(acc["hist"][series].add(compute.spectrum(x, nfft)), series, mode):
        yield "spectrum", {"series": name}, arr
    rows = compute.waterfall_rows(x, nfft, WATERFALL_ROWS)
    yield "waterfall", {}, np.stack([acc["wf"].add(r)["avg"] for r in rows])
    pers = acc["pers"]
    counts = compute.to_u8(pers.add(rows))
    yield "persistence", {"lo": pers.lo, "hi": pers.hi, "spectra": pers.n}, counts
