# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""What each view shows, computed from complex baseband samples and PSDUs (pure numpy).

Every array returned is float32, ready to go out as an ``f32`` view body.
"""
from __future__ import annotations

from collections import deque

import numpy as np

_FLOOR = 1e-20
FLOOR_DB = 10.0 * np.log10(_FLOOR)   # the level of an all-zero slice (-200 dB)
SILENT_DB = FLOOR_DB + 10.0          # a spectrum whose every bin is under it is silence (zero samples), no signal


def spectrum(x: np.ndarray, nfft: int = 64) -> np.ndarray:
    """Welch power spectrum in dB per bin: Hann window, 50 % overlap, fftshifted (DC at nfft//2)."""
    x = np.asarray(x, dtype=np.complex128).ravel()
    if x.size < nfft:
        x = np.concatenate([x, np.zeros(nfft - x.size)])
    hop = nfft // 2
    starts = np.arange(0, x.size - nfft + 1, hop)
    win = np.hanning(nfft + 2)[1:-1]  # periodic-like Hann with no zero end points
    segs = x[starts[:, None] + np.arange(nfft)] * win
    power = np.mean(np.abs(np.fft.fft(segs, axis=1)) ** 2, axis=0) / np.sum(win ** 2)
    return (10.0 * np.log10(np.fft.fftshift(power) + _FLOOR)).astype(np.float32)


def waterfall_rows(x: np.ndarray, nfft: int = 64, rows: int = 16) -> np.ndarray:
    """``rows`` spectra of consecutive equal slices of ``x``: shape (rows, nfft), dB."""
    x = np.asarray(x).ravel()
    edges = np.linspace(0, x.size, rows + 1).astype(int)
    return np.stack([spectrum(x[a:b], nfft) for a, b in zip(edges[:-1], edges[1:])])


SCATTER_POINTS = 2048   # the most symbols the point view draws (decimate_constellation keeps every one up to it)


def decimate_constellation(points: np.ndarray, max_points: int = SCATTER_POINTS) -> np.ndarray:
    """At most ``max_points`` evenly spaced points, as (n, 2) float32 rows of (I, Q)."""
    p = np.asarray(points).ravel()
    if p.size > max_points:
        p = p[np.linspace(0, p.size - 1, max_points).round().astype(int)]
    return np.stack([p.real, p.imag], axis=1).astype(np.float32)


def _sliding_sum(v: np.ndarray, window: int) -> np.ndarray:
    c = np.concatenate([[0], np.cumsum(v)])
    return c[window:] - c[:-window]


LSTF_NORMS = ("geometric", "later")


def lstf_autocorr(x: np.ndarray, lag: int = 16, window: int = 48, norm: str = "geometric") -> np.ndarray:
    """Normalised delay-and-correlate metric |C| / energy, C = sum x[n+k] x*[n+k+lag] over the window, in [0, 1].

    ``norm`` names the energy: "geometric" sqrt(E1 E2) of the earlier and the later window (the default), or "later"
    P = sum |x[n+k+lag]|^2, the later window's alone (the Schmidl-Cox form a detector deciding on |C|/P draws).
    Index n starts the window; a periodic L-STF holds it near 1.
    """
    if norm not in LSTF_NORMS:
        raise ValueError(f"norm {norm!r}: expected one of {LSTF_NORMS}")
    x = np.asarray(x, dtype=np.complex128).ravel()
    if x.size < window + lag:
        return np.zeros(0, np.float32)
    prod = x[:-lag] * np.conj(x[lag:])
    c = _sliding_sum(prod, window)
    e2 = _sliding_sum(np.abs(x[lag:]) ** 2, window)
    if norm == "later":
        return (np.abs(c) / (e2 + _FLOOR)).astype(np.float32)
    e1 = _sliding_sum(np.abs(x[:-lag]) ** 2, window)
    return (np.abs(c) / np.sqrt(e1 * e2 + _FLOOR)).astype(np.float32)


def lltf_xcorr(x: np.ndarray, ref: np.ndarray) -> np.ndarray:
    """Normalised cross-correlation magnitude against a known L-LTF symbol, in [0, 1].

    Index n aligns ``ref[0]`` with ``x[n]``.
    """
    x = np.asarray(x, dtype=np.complex128).ravel()
    ref = np.asarray(ref, dtype=np.complex128).ravel()
    if x.size < ref.size:
        return np.zeros(0, np.float32)
    c = np.correlate(x, ref, mode="valid")  # numpy conjugates the second argument
    ex = _sliding_sum(np.abs(x) ** 2, ref.size)
    return (np.abs(c) / np.sqrt(ex * np.sum(np.abs(ref) ** 2) + _FLOOR)).astype(np.float32)


def packet_row(index: int, cfg: dict, psdu_tx: bytes, psdu_rx: bytes | None, fcs_ok, basis: str) -> dict:
    """One row of the packet grid: transmitted PSDU against the decoded one.

    ``status`` is ``equal`` (same bytes, same length), ``differs`` (``first_diff`` is the first
    differing byte offset, or the shorter length) or ``missed`` (nothing decoded).
    """
    n = len(psdu_tx)
    row = {"index": int(index), "cfg": dict(cfg), "n_bytes": n, "fcs_ok": fcs_ok, "basis": basis}
    if psdu_rx is None:
        return {**row, "status": "missed", "bytes_equal": 0, "first_diff": None}
    m = min(n, len(psdu_rx))
    a = np.frombuffer(bytes(psdu_tx), np.uint8)[:m]
    b = np.frombuffer(bytes(psdu_rx), np.uint8)[:m]
    diff = np.flatnonzero(a != b)
    equal = int(m - diff.size)
    if diff.size:
        first = int(diff[0])
    elif len(psdu_rx) != n:
        first = m
    else:
        return {**row, "status": "equal", "bytes_equal": equal, "first_diff": None}
    return {**row, "status": "differs", "bytes_equal": equal, "first_diff": first}


def envelope(x: np.ndarray, max_points: int = 1024, fields=()) -> tuple[np.ndarray, dict]:
    """|x| reduced for a time-envelope panel so that it keeps the structure that defines the signal (skill section 0d):
    never the maximum alone. Returns (body, header): body float32 [2, n], row 0 the minimum and row 1 the maximum of
    |x| over each bin (equal in a bin of one sample); header {step, samples, fine}. The bins are ``step`` samples
    (the smallest power of two that keeps them to ``max_points``; 1 when the whole fits, so one value per sample),
    except on ``fine`` = [s0, s1), one sample per bin: the run of leading ``fields`` ([{name, start, end}] in samples
    of ``x``) that fits ``max_points``, so a zoom to one of those fields reaches sample resolution. ``samples`` is
    len(x); :func:`envelope_positions` gives each bin's first sample. ``keep`` is |x| itself (float32): the view
    server keeps it, never sends it, and answers a deeper zoom with its slice (``protocol.strip``, ``views.slices``)."""
    a = np.abs(np.asarray(x).ravel()).astype(np.float64)
    n = a.size
    step = 1
    while -(-n // step) > max_points:
        step *= 2
    s0 = s1 = 0
    if step == 1:
        s1 = n
    elif fields:
        first = min(int(f["start"]) for f in fields)
        end = first
        for f in sorted(fields, key=lambda f: int(f["start"])):
            if int(f["end"]) - first > max_points:
                break
            end = int(f["end"])
        s0, s1 = (first // step) * step, min(n, -(-end // step) * step)
        if s1 <= s0:
            s0 = s1 = 0

    def pool(seg):
        if not seg.size:
            return np.zeros((2, 0))
        pad = (-seg.size) % step
        lo = np.concatenate([seg, np.full(pad, np.inf)]).reshape(-1, step).min(axis=1)
        hi = np.concatenate([seg, np.full(pad, -np.inf)]).reshape(-1, step).max(axis=1)
        return np.stack([lo, hi])

    body = np.concatenate([pool(a[:s0]), np.stack([a[s0:s1], a[s0:s1]]), pool(a[s1:])], axis=1)
    return body.astype(np.float32), {"step": int(step), "samples": int(n), "fine": [int(s0), int(s1)],
                                     "keep": a.astype(np.float32)}


def envelope_positions(header: dict, bins: int) -> np.ndarray:
    """The first sample of each of ``bins`` envelope bins under ``header`` (:func:`envelope`); web/draw.js mirrors it."""
    step, (s0, s1) = int(header["step"]), header.get("fine", [0, 0])
    c1, f = -(-s0 // step), s1 - s0
    k = np.arange(bins)
    return np.where(k < c1, k * step, np.where(k < c1 + f, s0 + (k - c1), s1 + (k - c1 - f) * step))


def average_db(rows: list[np.ndarray]) -> np.ndarray:
    """The mean of dB spectra taken in linear power, back in dB."""
    p = np.mean([10.0 ** (np.asarray(r, np.float64) / 10.0) for r in rows], axis=0)
    return (10.0 * np.log10(p + _FLOOR)).astype(np.float32)


TRACES = ("normal", "max hold", "max and min hold")
AVERAGES = ("running", "exponential")


class SpectrumTrace:
    """One series' spectrum as MATLAB's spectrumAnalyzer draws it. The average is taken in linear power: ``running``
    over the last ``count`` spectra (SpectralAverages), or ``exponential`` with forgetting factor ``lam`` in
    dsp.SpectrumEstimator's normalised form, w <- lam w + 1, P <- P + (S - P) / w (so the first spectrum is taken as
    it is; checked against R2026a, 2026-12-09). The holds are the per-bin maximum and minimum of the averaged traces
    since the trace was made (MaxHoldTrace, MinHoldTrace: the hold of the spectral estimates the display shows)."""

    def __init__(self, count: int = 1, method: str = "running", lam: float = 0.9):
        if method not in AVERAGES:
            raise ValueError(f"averaging method {method!r} is not one of {AVERAGES}")
        if not 0.0 < lam < 1.0 or int(count) < 1:
            raise ValueError("the forgetting factor is in (0, 1) and the count at least 1")
        self.method, self.lam = method, float(lam)
        self.rows: deque = deque(maxlen=int(count))
        self.power, self.weight = None, 0.0
        self.max = self.min = None

    def add(self, db: np.ndarray) -> dict:
        """Take one dB spectrum; {"avg", "max", "min"}: float32 dB, the holds as they stand after it."""
        db = np.asarray(db, np.float64)
        if self.method == "running":
            self.rows.append(db)
            avg = np.asarray(average_db(list(self.rows)), np.float64)
        else:
            s = 10.0 ** (db / 10.0)
            self.weight = self.lam * self.weight + 1.0
            self.power = s if self.power is None else self.power + (s - self.power) / self.weight
            avg = 10.0 * np.log10(self.power + _FLOOR)
        self.max = avg if self.max is None else np.maximum(self.max, avg)
        self.min = avg if self.min is None else np.minimum(self.min, avg)
        return {k: v.astype(np.float32) for k, v in (("avg", avg), ("max", self.max), ("min", self.min))}


def trace_series(trace: dict, name: str, mode: str) -> list[tuple[str, np.ndarray]]:
    """The series a spectrum view sends for ``mode`` (TRACES): the average as ``name``, then ``name_max`` and
    ``name_min`` when the mode holds them."""
    if mode not in TRACES:
        raise ValueError(f"trace {mode!r} is not one of {TRACES}")
    out = [(name, trace["avg"])]
    if mode != "normal":
        out.append((name + "_max", trace["max"]))
    if mode == "max and min hold":
        out.append((name + "_min", trace["min"]))
    return out


POWER_BINS = 128       # the persistence spectrum's power levels (rows)
TRACE_COLUMNS = 256    # its frequency columns: each spectrum interpolated onto them, so a trace reads as a line
DENSITY_GRID = 128     # the constellation density's cells a side
CONSTELLATION_LIMIT = 1.375   # comm.ConstellationDiagram's default axes limits (web/matlab_colors.js holds the same)
CONSTELLATION_MODES = ("points", "density")


class Persistence:
    """MATLAB's persistence spectrum (pspectrum(x, 'persistence')): every short-time spectrum is a trace across
    frequency, interpolated onto TRACE_COLUMNS columns (or its own bins, when more) and joined column to column (a jump between two columns fills
    the levels between them, so each spectrum is one connected line); each cell counts the spectra whose trace passes
    through it. The view is that count as a percentage of the spectra taken, row 0 the lowest level. The level range is
    fixed by the first spectra taken (their extremes 6 dB out, to whole 5 dB) so every later count lands on the same
    levels; a level outside it counts in the edge row. A silent spectrum (every bin under SILENT_DB: zero samples) is
    not a spectrum of anything and is not counted."""

    def __init__(self, bins: int = POWER_BINS, columns: int = TRACE_COLUMNS):
        self.bins, self.columns = int(bins), int(columns)
        self.counts, self.n, self.lo, self.hi, self.width = None, 0, 0.0, 0.0, 0

    def add(self, rows: np.ndarray) -> np.ndarray:
        """Count the spectra in ``rows`` (spectra x bins, dB) and return the percentages, levels x columns."""
        rows = np.atleast_2d(np.asarray(rows, np.float64))
        rows = rows[rows.max(axis=1) > SILENT_DB]
        if not rows.size:
            return (np.zeros((self.bins, self.columns)) if self.counts is None
                    else 100.0 * self.counts / max(self.n, 1)).astype(np.float32)
        if self.counts is None or self.width != rows.shape[1]:
            self.lo = 5.0 * np.floor((rows.min() - 6.0) / 5.0)
            self.hi = 5.0 * np.ceil((rows.max() + 6.0) / 5.0)
            self.width = rows.shape[1]
            self.cols = max(self.columns, self.width)          # never fewer columns than the spectrum has bins
            self.counts, self.n = np.zeros((self.bins, self.cols)), 0
        grid = np.linspace(0.0, rows.shape[1] - 1.0, self.cols)
        trace = np.stack([np.interp(grid, np.arange(rows.shape[1]), r) for r in rows])
        level = np.clip(((trace - self.lo) / (self.hi - self.lo) * self.bins).astype(int), 0, self.bins - 1)
        nxt = np.concatenate([level[:, 1:], level[:, -1:]], axis=1)      # the next column's level (the last: itself)
        low, high = np.minimum(level, nxt), np.maximum(level, nxt)
        levels = np.arange(self.bins)[None, None, :]
        self.counts += ((levels >= low[:, :, None]) & (levels <= high[:, :, None])).sum(axis=0).T
        self.n += rows.shape[0]
        return (100.0 * self.counts / self.n).astype(np.float32)


class Density:
    """The constellation as a 2-D histogram (the '2D color histogram' display of comm.EyeDiagram, on the I/Q plane):
    the equalised symbols counted in a grid x grid square over +-limit; row 0 is the top (Q = +limit). The view is
    each cell's count over the most-hit cell's (linear; the page draws a rarely hit cell faint)."""

    def __init__(self, grid: int = DENSITY_GRID, limit: float = CONSTELLATION_LIMIT):
        self.grid, self.limit = int(grid), float(limit)
        self.counts = np.zeros((self.grid, self.grid))
        self.points: list = []          # the symbols themselves while they are few enough to draw every one
        self.symbols = 0                # every symbol taken, inside the axes limits or not
        self.scattering = True          # until the symbols outnumber what the point view draws; never again after

    def scatter(self) -> np.ndarray | None:
        """Every symbol so far as the point view's (n, 2) rows while the point view can draw them all
        (SCATTER_POINTS); None after: a histogram then shows them better than a decimated scatter."""
        if not self.points:
            return None
        return decimate_constellation(np.concatenate(self.points))

    def add(self, points: np.ndarray) -> np.ndarray:
        p = np.asarray(points).ravel()
        self.scattering = self.scattering and self.symbols + p.size <= SCATTER_POINTS
        self.points = self.points + [p] if self.scattering else []
        self.symbols += p.size
        col = np.floor((p.real + self.limit) / (2 * self.limit) * self.grid).astype(int)
        row = np.floor((self.limit - p.imag) / (2 * self.limit) * self.grid).astype(int)
        inside = (col >= 0) & (col < self.grid) & (row >= 0) & (row < self.grid)
        np.add.at(self.counts, (row[inside], col[inside]), 1)
        top = self.counts.max()
        return (self.counts / top if top else self.counts).astype(np.float32)


def to_u8(v: np.ndarray) -> np.ndarray:
    """A non-negative map as u8 over its maximum, for the wire: 0 stays 0 and any non-zero cell is at least 1, so a
    rarely hit cell is never lost to rounding."""
    v = np.asarray(v, np.float64)
    top = v.max() if v.size else 0.0
    if top <= 0:
        return np.zeros(v.shape, np.uint8)
    return np.where(v > 0, np.maximum(1, np.round(255.0 * v / top)), 0).astype(np.uint8)


def byte_window(tx: bytes, rx: bytes | None, first_diff, n: int = 48) -> tuple[int, np.ndarray]:
    """(offset, u8 rows) of ``n`` bytes around the first difference: row 0 the sent bytes, row 1 the decoded
    ones (absent when nothing was decoded); a shorter decode is padded with 0 past its end."""
    start = 0 if first_diff is None else max(0, int(first_diff) - n // 4)
    start = max(0, min(start, len(tx) - n))
    a = np.frombuffer(bytes(tx[start:start + n]), np.uint8)
    if rx is None:
        return start, a[None, :].copy()
    b = np.zeros(a.size, np.uint8)
    got = np.frombuffer(bytes(rx[start:start + n]), np.uint8)
    b[:got.size] = got
    return start, np.stack([a, b])
