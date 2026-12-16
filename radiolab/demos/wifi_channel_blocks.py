# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The channel split into blocks, each its own kind on the c64 stream (wifi_blocks.REGISTRY), composable in any order.

Every block works over the whole recording (its frames in sample order, one time axis n = 0 at the recording's first
sample, as the composite ``channel`` does) and splits the result back per packet, each frame's meta kept. fs is the
link's 20 MS/s. P is the MEASURED mean power of the block's input over the samples with |x| > 0 (the zero gaps
between packets do not dilute it), the rule of radiolab/models/wifi/channel.py.

    multipath    y[n] = sum_k h_k x[n - k]                taps at 50 ns (one sample), E|h_k|^2 ~ exp(-k 50 ns / tau),
                                                         k = 0 .. floor(5 tau / 50 ns), sum |h_k|^2 = 1; channel.taps
                                                         drawn from Generator(PCG64(seed)); tau = delay_spread_ns
    awgn         y = x + sqrt(P / 10^(snr_db/10) / 2) (g_re + j g_im),  g ~ N(0, 1) from Generator(PCG64(seed))
    cfo          y[n] = x[n] exp(j 2 pi cfo_hz n / fs)
    phase_noise  y[n] = x[n] exp(j phi[n]),  phi[0] = 0,  phi[n] = phi[n-1] + w[n],  w ~ N(0, 2 pi linewidth_hz / fs)
                 (a Wiener phase: a free-running oscillator of two-sided 3-dB linewidth linewidth_hz)
    interferer   y[n] = x[n] + gate[n] i[n],  mean |i|^2 = P 10^(power_db/10) (power_db relative to the signal);
                 tone: i[n] = sqrt(P_i) exp(j (2 pi offset_hz n / fs + theta)), theta uniform from the seed;
                 noise: complex Gaussian kept in the band offset_hz +- bandwidth_hz / 2 (an FFT mask over the
                 recording), scaled to P_i; gate[n] = 1 when (n mod L) < duty L, L = period_us fs samples

The identity of each: multipath delay_spread_ns = 0, awgn snr_db = AWGN_OFF_DB (the top of its range: no noise),
cfo 0 Hz, phase_noise 0 Hz, interferer duty 0; each passes the samples unchanged, bit for bit.

multipath -> cfo -> awgn at delay_spread_ns = 0 and one seed is the composite channel (channel.apply) to complex64
rounding: apply skips the taps draw at 0 ns, so both draw the noise first from the seed. With multipath on, apply
draws the taps and then the noise from ONE generator, the blocks each from their own: the taps are the same, the
noise another realisation of the same SNR (tests/test_wifi_channel_blocks.py holds both).
"""
from __future__ import annotations

import numpy as np

from ..core import Frame
from ..models.wifi import channel as model
from .wifi_knobs import CFO_MAX_HZ

FS = model.FS
AWGN_OFF_DB = 100.0                    # awgn's snr_db at this value (the top of its range) adds no noise
DELAY_SPREAD_MAX_NS = 400.0
LINEWIDTH_MAX_HZ = 50e3
INTERFERER_KINDS = ("tone", "noise")


def _rng(seed) -> np.random.Generator:
    return np.random.Generator(np.random.PCG64(int(seed)))


def signal_power(x: np.ndarray) -> float:
    """Mean |x|^2 over the samples with |x| > 0 (0 when there are none)."""
    sig = np.abs(x) > 0
    return float(np.mean(np.abs(x[sig]) ** 2)) if sig.any() else 0.0


def over_recording(frames, fn):
    """``fn`` (complex128 array -> same length) over the frames joined in sample order, split back per frame."""
    frames = sorted(frames, key=lambda f: (f.meta.get("sample_start", 0), f.meta.get("packet", 0)))
    if not frames:
        return []
    xs = [np.asarray(f.data, np.complex128).ravel() for f in frames]
    y = fn(np.concatenate(xs))
    out, at = [], 0
    for f, x in zip(frames, xs):
        out.append(Frame(y[at:at + x.size].astype(np.complex64), dict(f.meta)))
        at += x.size
    return out


def multipath(frames, delay_spread_ns=50.0, seed=1):
    """The composite channel's multipath alone: channel.taps from Generator(PCG64(seed)), channel._multipath."""
    d = float(delay_spread_ns)
    return over_recording(frames, lambda x: model._multipath(x, model.taps(d, _rng(seed), FS), FS) if d > 0 else x)


def awgn(frames, snr_db=25.0, seed=1):
    """Complex Gaussian noise at ``snr_db`` below the measured signal power P; AWGN_OFF_DB adds none."""
    def add(x):
        if float(snr_db) >= AWGN_OFF_DB:
            return x
        g = _rng(seed).standard_normal((2, x.size))
        return x + np.sqrt(signal_power(x) / 10 ** (float(snr_db) / 10) / 2) * (g[0] + 1j * g[1])
    return over_recording(frames, add)


def cfo(frames, cfo_hz=30e3):
    """A carrier frequency offset: the recording rotated by 2 pi cfo_hz / fs a sample."""
    return over_recording(frames, lambda x: x * np.exp(2j * np.pi * float(cfo_hz) * np.arange(x.size) / FS)
                          if float(cfo_hz) else x)


def wiener_phase(n: int, linewidth_hz: float, rng: np.random.Generator) -> np.ndarray:
    """phi[0] = 0, phi[k] = phi[k-1] + N(0, 2 pi linewidth_hz / fs)."""
    w = rng.standard_normal(n) * np.sqrt(2 * np.pi * float(linewidth_hz) / FS)
    w[:1] = 0.0
    return np.cumsum(w)


def phase_noise(frames, linewidth_hz=0.0, seed=1):
    """An oscillator's phase noise: the recording rotated by a Wiener phase of the given 3-dB linewidth."""
    return over_recording(frames, lambda x: x * np.exp(1j * wiener_phase(x.size, linewidth_hz, _rng(seed)))
                          if float(linewidth_hz) > 0 else x)


def interference(n: int, p_i: float, kind: str, offset_hz: float, bandwidth_hz: float,
                 rng: np.random.Generator) -> np.ndarray:
    """The interferer i[n] of the module docstring before its gate, mean |i|^2 = p_i."""
    t = np.arange(n)
    if kind == "tone":
        return np.sqrt(p_i) * np.exp(1j * (2 * np.pi * offset_hz * t / FS + rng.uniform(0, 2 * np.pi)))
    g = rng.standard_normal((2, n))
    spec = np.fft.fft(g[0] + 1j * g[1])
    f = np.fft.fftfreq(n, 1 / FS)
    dist = (f - offset_hz + FS / 2) % FS - FS / 2            # the circular distance from the band's centre
    i = np.fft.ifft(spec * (np.abs(dist) <= bandwidth_hz / 2))
    p = float(np.mean(np.abs(i) ** 2))
    return i * np.sqrt(p_i / p) if p > 0 else i


def gate(n: int, duty: float, period_us: float) -> np.ndarray:
    """1 where (k mod L) < duty L, L = period_us fs samples (at least one)."""
    period = max(1, int(round(float(period_us) * 1e-6 * FS)))
    return (np.arange(n) % period) < float(duty) * period


def interferer(frames, kind="tone", offset_hz=5e6, power_db=-10.0, bandwidth_hz=1e6, duty=0.0, period_us=100.0,
               seed=1):
    """A tone or band-limited noise at ``offset_hz``, ``power_db`` relative to the signal, on ``duty`` of each burst
    period; duty 0 adds nothing."""
    if kind not in INTERFERER_KINDS:
        raise ValueError(f"interferer kind {kind!r}: one of {INTERFERER_KINDS}")

    def add(x):
        if float(duty) <= 0:
            return x
        i = interference(x.size, signal_power(x) * 10 ** (float(power_db) / 10), kind, float(offset_hz),
                         float(bandwidth_hz), _rng(seed))
        return x + gate(x.size, duty, period_us) * i
    return over_recording(frames, add)


def _num(name, typ, lo, hi):
    return {"name": name, "type": typ, "min": lo, "max": hi}


SEED = _num("seed", "int", 0, 2 ** 31 - 1)
# (kind, function, params at their defaults, knobs, note, title): the split channel's blocks default to the composite
# channel's settings (wifi_knobs.DEFAULTS), the added impairments to their identity
KINDS = (
    ("multipath", multipath, {"delay_spread_ns": 50.0, "seed": 1},
     [_num("delay_spread_ns", "float", 0.0, DELAY_SPREAD_MAX_NS), SEED],
     "exponential power-delay profile, taps at 50 ns out to 5 tau, unit power; 0 ns passes the samples unchanged",
     "Multipath"),
    ("awgn", awgn, {"snr_db": 25.0, "seed": 1}, [_num("snr_db", "float", -5.0, AWGN_OFF_DB), SEED],
     f"y = x + n, |n|^2 = P / 10^(SNR/10), P the measured signal power; {AWGN_OFF_DB:g} dB adds no noise", "AWGN"),
    ("cfo", cfo, {"cfo_hz": 30e3}, [_num("cfo_hz", "float", -CFO_MAX_HZ, CFO_MAX_HZ)],
     "y[n] = x[n] exp(j 2 pi cfo n / fs); 0 Hz passes the samples unchanged", "CFO"),
    ("phase_noise", phase_noise, {"linewidth_hz": 0.0, "seed": 1},
     [_num("linewidth_hz", "float", 0.0, LINEWIDTH_MAX_HZ), SEED],
     "a Wiener phase, increments N(0, 2 pi linewidth / fs); 0 Hz passes the samples unchanged", "Phase noise"),
    ("interferer", interferer, {"kind": "tone", "offset_hz": 5e6, "power_db": -10.0, "bandwidth_hz": 1e6,
                                "duty": 0.0, "period_us": 100.0, "seed": 1},
     [{"name": "kind", "type": "enum", "allowed": list(INTERFERER_KINDS)},
      _num("offset_hz", "float", -FS / 2, FS / 2), _num("power_db", "float", -40.0, 20.0),
      _num("bandwidth_hz", "float", 1e3, FS), _num("duty", "float", 0.0, 1.0), _num("period_us", "float", 1.0, 1e4),
      SEED],
     "a tone or band-limited noise at an offset, its power relative to the signal, on a duty cycle; duty 0 adds "
     "nothing", "Interferer"),
)
SEEDED = tuple(k for k, _, params, *_ in KINDS if "seed" in params)
