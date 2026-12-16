# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""A public channel MATH model for the Wi-Fi TX/RX loop (numpy only): multipath, carrier frequency offset, AWGN and
level, then the receiver's 16-bit {I, Q} input word.

apply() works on complex baseband at `fs` (20 MS/s, one sample = 50 ns). Its order of operations:
  1. multipath, when delay_spread_ns > 0: a tapped delay line at 50 ns spacing with an exponential power-delay
     profile exp(-t / tau), tau the RMS delay spread, taps out to 5 tau, each tap complex Gaussian, the realised taps
     normalised to unit total power; the output keeps the input's length (tap 0 at delay 0, the tail truncated);
  2. CFO: multiply by exp(j 2 pi cfo n / fs), n = 0 at the first sample;
  3. AWGN: complex Gaussian noise on every sample, its variance the MEASURED mean power of the signal portion
     (the samples with |y| > 0 after step 1, so zero padding around a packet does not dilute it) over 10^(snr/10);
  4. level: everything (signal and noise) scaled by 10^(level_db / 20).
Randomness: one numpy Generator(PCG64(seed)) per call, consumed in this order: the multipath taps (taps(): one
standard_normal((2, n_taps)) draw, real rows then imaginary rows; skipped when delay_spread_ns = 0), then the noise
(one standard_normal((2, N)) draw, real row then imaginary row). The same seed gives an identical array.

quantise() is the receiver's input word as the Wi-Fi RX RTL bench builds it (fixtures/systems/wifi_rx/agc_front.py,
raw_words): the complex RMS of the WHOLE input set `backoff_db` below 2^(word_bits - 1), each rail rounded and
saturated to [-2^(word_bits-1), 2^(word_bits-1) - 1]. The bench's level is the AGC's nominal point: RMS at
agc_fs / crest of full scale, i.e. backoff 20 log10(CREST / AGC_FS) = 20.67 dB (not 12 dB); that is the default.
Rounding is half away from zero (the bench's np.round is half to even; the two differ only on an exact .5 tie).
words() packs {Q16, I16} (Q in the upper half) as the RTL's 32-bit in_data.
"""
from __future__ import annotations

import numpy as np

FS = 20e6
TAP_SPACING_NS = 50.0
# The bench's AGC point (fixtures/references/wifi_rx/widths.json: agc.crest, chosen.agc_fs); tests/test_wifi_channel.py
# holds both to that record.
CREST = 4.052936698357537
AGC_FS = 0.375
BACKOFF_DB = float(20 * np.log10(CREST / AGC_FS))


def taps(delay_spread_ns: float, rng: np.random.Generator, fs: float = FS) -> np.ndarray:
    """The multipath taps at TAP_SPACING_NS: exponential power profile of RMS spread `delay_spread_ns`, taps out to
    5x the spread, complex Gaussian per tap from `rng` (one standard_normal((2, n)) draw), unit total power."""
    step = TAP_SPACING_NS * 1e-9 * fs
    if abs(step - round(step)) > 1e-9 or round(step) < 1:
        raise ValueError(f"tap spacing {TAP_SPACING_NS} ns is not a whole number of samples at fs = {fs}")
    n = int(np.floor(5 * delay_spread_ns / TAP_SPACING_NS)) + 1
    power = np.exp(-np.arange(n) * TAP_SPACING_NS / delay_spread_ns)
    g = rng.standard_normal((2, n))
    h = np.sqrt(power / 2) * (g[0] + 1j * g[1])
    return h / np.sqrt(np.sum(np.abs(h) ** 2))


def _multipath(x: np.ndarray, h: np.ndarray, fs: float) -> np.ndarray:
    step = int(round(TAP_SPACING_NS * 1e-9 * fs))
    y = np.zeros(x.size, complex)
    for k, hk in enumerate(h):
        d = k * step
        if d < x.size:
            y[d:] += hk * x[:x.size - d]
    return y


def apply(x, *, snr_db: float, cfo_hz: float, delay_spread_ns: float = 0, level_db: float = 0, seed: int,
          fs: float = FS) -> np.ndarray:
    """The channel of the module docstring on complex baseband `x`; complex128 of the same length."""
    x = np.asarray(x, dtype=np.complex128)
    rng = np.random.Generator(np.random.PCG64(seed))
    y = _multipath(x, taps(delay_spread_ns, rng, fs), fs) if delay_spread_ns > 0 else x.copy()
    y = y * np.exp(2j * np.pi * cfo_hz * np.arange(y.size) / fs)
    sig = np.abs(y) > 0
    p = float(np.mean(np.abs(y[sig]) ** 2)) if sig.any() else 0.0
    g = rng.standard_normal((2, y.size))
    y = y + np.sqrt(p / 10 ** (snr_db / 10) / 2) * (g[0] + 1j * g[1])
    return y * 10 ** (level_db / 20)


def round_half_away(v: np.ndarray) -> np.ndarray:
    """Round to the nearest integer, exact .5 ties away from zero."""
    return np.sign(v) * np.floor(np.abs(v) + 0.5)


def quantise(x, word_bits: int = 16, backoff_db: float = BACKOFF_DB) -> np.ndarray:
    """int16 (N, 2) [I, Q]: the whole input's complex RMS set `backoff_db` below 2^(word_bits-1), each rail rounded
    half away from zero and saturated to [-2^(word_bits-1), 2^(word_bits-1) - 1]."""
    x = np.asarray(x, dtype=np.complex128)
    lim = 2.0 ** (word_bits - 1)
    rms = float(np.sqrt(np.mean(np.abs(x) ** 2)))
    g = lim * 10 ** (-backoff_db / 20) / max(rms, 1e-300)
    iq = np.stack([x.real, x.imag], axis=1) * g
    return np.clip(round_half_away(iq), -lim, lim - 1).astype(np.int16)


def words(iq_int16) -> np.ndarray:
    """uint32 in_data words {Q16, I16}: Q in the upper half, I in the lower, each two's complement."""
    iq = np.asarray(iq_int16, dtype=np.int16).astype(np.uint16).astype(np.uint32)
    return (iq[:, 1] << np.uint32(16)) | iq[:, 0]
