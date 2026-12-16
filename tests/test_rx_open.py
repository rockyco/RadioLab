# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The open textbook receiver (radiolab/models/wifi/rx_open.py) against the TX grid and a derived reference.

Run it with ``RADIOLAB_RX=open`` (it calls ``rx_open`` directly, so it holds under any ``RADIOLAB_RX``):

* clean channel: every grid configuration's PSDU decodes byte-exact (a subset by default, the 84 under ``-m full``);
* the demo's default channel (25 dB, 30 kHz CFO, 50 ns delay spread): PER measured, and held between a lower and
  an upper bound derived per packet from the channel that packet met (``packet_bounds``);
* a PER-vs-SNR waterfall on non-HT MCS 2 (QPSK, rate 1/2) over AWGN with 30 kHz CFO, against the union bound
  N sum_d a_d Q(sqrt(2 d gamma)) above and Q(sqrt(2 d_free gamma)) below, the distance spectrum a_d enumerated
  from the code's own trellis, gamma = SNR (64/52) / 2 / 1.5 (the coded bit's Ec/N0, the two-symbol L-LTF
  estimate's noise added to the data's).

No tolerance is typed in. A measured PER is held to a bound by the binomial (Poisson-binomial) tail of the bound:
the test fails when the measurement would be rarer than ``ALPHA`` were the bound true. ``ALPHA`` is the test's
false-alarm rate, not a margin on the PER.
"""
from __future__ import annotations

import math

import numpy as np
import pytest

from radiolab.models.wifi import channel, configs, rx_open, tx_model
from radiolab.models.wifi.rx_open_codes import _trellis

ALPHA = 1e-3                     # the chance a correct receiver fails one assertion here (a false alarm)
GAP = 3 * rx_open.NFFT           # quiet samples either side of a packet, as the demo's TX leaves between packets
DEFAULT = {"snr_db": 25.0, "cfo_hz": 30e3, "delay_spread_ns": 50.0}   # the demo's default channel (demos/wifi.py)
SEEDS = range(4)                 # the default channel's realisations per configuration
WATERFALL_DB = (2.0, 3.0, 4.0, 5.0, 6.0)
WATERFALL_PACKETS = 200
WATERFALL_CFG = {"format": "Non-HT", "mcs": 2, "coding": "BCC", "length": 100, "scrambler_seed": configs.SCRAMBLER_SEED}


def _key(cfg):
    return f"{cfg['format']}-{cfg['coding']}-MCS{cfg['mcs']}-{cfg['length']}"


# the fast subset: each (format, coding)'s lowest and highest MCS at 100 octets, and its highest at 1000
TOP = {fmt: max(mcs) for fmt, mcs, _ in configs.FORMATS}
FAST = [c for c in configs.GRID if (c["length"] == 100 and c["mcs"] in (0, TOP[c["format"]]))
        or (c["length"] == 1000 and c["mcs"] == TOP[c["format"]])]


def _packet(cfg) -> tuple[bytes, np.ndarray]:
    psdu = configs.psdu_for(cfg)
    x = tx_model.transmit(cfg, psdu)
    return psdu, np.concatenate([np.zeros(GAP, complex), x, np.zeros(GAP, complex)])


def _decoded(r: dict) -> bytes | None:
    bits = r.get("psdu")
    return None if bits is None else np.packbits(np.asarray(bits, np.uint8), bitorder="little").tobytes()


def Q(v: float) -> float:
    return 0.5 * math.erfc(v / math.sqrt(2))


# ---- the clean channel ----------------------------------------------------------------------------------------------


def _clean(cfg):
    psdu, x = _packet(cfg)
    r = rx_open.receive(x)
    assert r["stage_failed"] is None and r["withheld"] is None, (r.get("stage_failed"), r.get("reason"))
    assert r["format"] == cfg["format"]
    assert _decoded(r) == psdu


@pytest.mark.parametrize("cfg", FAST, ids=_key)
def test_clean_channel_fast(cfg):
    _clean(cfg)


@pytest.mark.full
@pytest.mark.parametrize("cfg", configs.GRID, ids=_key)
def test_clean_channel_grid(cfg):
    _clean(cfg)


# ---- the derived reference ------------------------------------------------------------------------------------------


def spectrum(dmax: int) -> np.ndarray:
    """a_d, d <= dmax: the number of error events of output weight d (paths leaving the zero state and first coming
    back to it), enumerated on the receiver's own trellis (rx_open_codes._trellis: predecessors and output signs)."""
    pred, sign = _trellis()
    weight = ((1 - sign[:, 0]) / 2 + (1 - sign[:, 1]) / 2).astype(int)          # [predecessor j, next state]
    succ = {s: [] for s in range(64)}
    for ns in range(64):
        for j in range(2):
            succ[int(pred[j, ns])].append((ns, int(weight[j, ns])))
    a = np.zeros(dmax + 1, np.int64)
    cur = np.zeros((dmax + 1, 64), np.int64)                                   # [weight so far, state]
    for ns, w in succ[0]:
        if ns:
            cur[w, ns] += 1
    while cur.any():                                    # every loop off state 0 gains weight: the code is not catastrophic
        new = np.zeros_like(cur)
        for s in range(1, 64):
            for ns, w in succ[s]:
                new[w:, ns] += cur[:dmax + 1 - w, s]
        a += new[:, 0]
        new[:, 0] = 0
        cur = new
    return a


DMAX = 40
A = spectrum(DMAX)
DFREE = int(np.flatnonzero(A)[0])


def binom_tail_ge(k: int, n: int, p: float) -> float:
    return float(sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k, n + 1)))


def poisson_binomial(ps) -> np.ndarray:
    """P(X = k) for X the sum of independent Bernoulli(p_i)."""
    dist = np.array([1.0])
    for p in ps:
        dist = np.concatenate([dist * (1 - p), [0.0]]) + np.concatenate([[0.0], dist * p])
    return dist


# ---- the waterfall --------------------------------------------------------------------------------------------------


def waterfall_bounds(snr_db: float, n_steps: int) -> tuple[float, float, float]:
    """(gamma, lower, upper) for the BCC rate-1/2 QPSK packet of ``n_steps`` trellis steps at ``snr_db``."""
    tones = len(rx_open.LEGACY)
    gamma = 10 ** (snr_db / 10) * (rx_open.NFFT / tones) / 2 / 1.5
    upper = n_steps * sum(int(a) * Q(math.sqrt(2 * d * gamma)) for d, a in enumerate(A) if a)
    return gamma, Q(math.sqrt(2 * DFREE * gamma)), min(1.0, upper)


def test_waterfall_nonht_mcs2_within_the_derived_band():
    psdu, x = _packet(WATERFALL_CFG)
    _, _, _, ndbps, _ = rx_open._geometry("Non-HT", WATERFALL_CFG["mcs"])
    nsym = -(-(rx_open.SERVICE + 8 * len(psdu) + rx_open.TAIL) // ndbps)
    n = WATERFALL_PACKETS
    rows, bad = [], []
    for snr in WATERFALL_DB:
        errors = sum(_decoded(rx_open.receive(channel.apply(x, snr_db=snr, cfo_hz=DEFAULT["cfo_hz"],
                                                            seed=int(1000 * snr) + s))) != psdu for s in range(n))
        gamma, lo, hi = waterfall_bounds(snr, nsym * ndbps)
        # the measured count is held to each bound by that bound's binomial tail (a bound true -> rarer than ALPHA)
        above = binom_tail_ge(errors, n, hi) if hi < 1 else 1.0          # P(>= errors | PER = upper)
        below = 1 - binom_tail_ge(errors + 1, n, lo)                       # P(<= errors | PER = lower)
        rows.append(f"{snr:5.1f} dB  gamma {10 * math.log10(gamma):5.2f} dB  lower {lo:9.2e}  PER {errors / n:6.3f} "
                    f"({errors}/{n})  upper {hi:9.2e}")
        if above < ALPHA / len(WATERFALL_DB) or below < ALPHA / len(WATERFALL_DB):
            bad.append(rows[-1])
    table = "\n".join([f"non-HT MCS 2, {len(psdu)} octets, AWGN + {DEFAULT['cfo_hz'] / 1e3:.0f} kHz CFO, d_free "
                       f"{DFREE}, a_d {dict((d, int(a)) for d, a in enumerate(A) if a and d < DFREE + 8)}"] + rows)
    print("\n" + table)
    assert DFREE == 10            # 17.3.5.6: the 802.11 K = 7 (133, 171) code; the trellis enumeration must find it
    assert not bad, "outside the derived band:\n" + "\n".join(bad) + "\n" + table


# ---- the default channel --------------------------------------------------------------------------------------------


def _tone_snr(x: np.ndarray, cfg: dict, seed: int, chest_noise: np.ndarray, tones) -> np.ndarray:
    """The post-equaliser SNR on each data tone of the packet that met DEFAULT at ``seed``: the realised taps
    (channel.apply draws them first from the seed's generator), the noise power apply sets from the signal it
    measures, the TX's per-tone power 64 / N_tones, and the channel estimate's own noise (``chest_noise``)."""
    h = channel.taps(DEFAULT["delay_spread_ns"], np.random.Generator(np.random.PCG64(seed)))
    y = channel._multipath(x, h, channel.FS)
    p = float(np.mean(np.abs(y[np.abs(y) > 0]) ** 2))
    noise = p / 10 ** (DEFAULT["snr_db"] / 10)
    k = np.array(tones)
    H = np.fft.fft(h, rx_open.NFFT)[k % rx_open.NFFT]
    return np.abs(H) ** 2 * (rx_open.NFFT / len(tones)) / noise / chest_noise


def packet_bounds(cfg: dict, x: np.ndarray, seed: int, nsym: int) -> tuple[float, float]:
    """(lower, upper) on the probability this packet fails, from the SNR on each of its data tones.

    upper: rate-1/2 BCC over BPSK or QPSK, the union bound N sum_d a_d D^d with D the Bhattacharyya parameter
    mean_k exp(-gamma_k) over the tones (the interleaver spreads each code's bits over all of them); every other
    configuration, the union bound over its symbols sum P_s (with every hard decision right, a soft decoder returns
    the sent codeword), P_s <= Q(sqrt(2 snr)) for BPSK and 4 Q(sqrt(3 snr / (M - 1))) for square M-QAM.
    lower: Fano, 1 - C / R - 1 / k, C the Gaussian capacity per data tone (above any constellation's), R the
    configuration's information bits per data tone, k its information bits."""
    nbpsc, rate, ncbps, ndbps, tones = rx_open._geometry(cfg["format"], cfg["mcs"])
    data = [t for t in tones if t not in tx_model.PILOT_SC]
    if cfg["format"] == "Non-HT":
        est = np.full(len(data), 1.5)                  # two L-LTF symbols averaged
    else:                                               # 2 L-LTF + 1 HT-LTF on the legacy tones, the HT-LTF alone outside
        est = np.array([1 + 1 / 3 if abs(t) <= 26 else 2.0 for t in data])
    snr = _tone_snr(x, cfg, seed, est, data)
    if cfg["coding"] == "BCC" and rate == (1, 2) and nbpsc <= 2:
        gamma = snr if nbpsc == 1 else snr / 2
        D = float(np.mean(np.exp(-gamma)))
        upper = nsym * ndbps * sum(int(a) * D ** d for d, a in enumerate(A) if a)
    else:
        m = 2 ** nbpsc
        ps = [Q(math.sqrt(2 * s)) if m == 2 else 4 * Q(math.sqrt(3 * s / (m - 1))) for s in snr]
        upper = nsym * float(np.sum(ps))
    cap = float(np.mean(np.log2(1 + snr)))
    k = nsym * ndbps
    lower = max(0.0, 1 - cap / (nbpsc * rate[0] / rate[1]) - 1 / k)
    return lower, min(1.0, upper)


def _default_channel(grid):
    lows, highs, failed, rows = [], [], [], []
    for cfg in grid:
        psdu, x = _packet(cfg)
        nsym = rx_open.receive(x)["eq_data"].shape[1]           # the clean decode's data symbols (held above)
        for s in SEEDS:
            r = rx_open.receive(channel.apply(x, seed=s, **DEFAULT))
            lo, hi = packet_bounds(cfg, x, s, nsym)
            lows.append(lo), highs.append(hi)
            if _decoded(r) != psdu:
                failed.append(f"{_key(cfg)} seed {s} ({r['stage_failed'] or 'bytes differ'}; bound {hi:.2e})")
    n, k = len(highs), len(failed)
    up, down = poisson_binomial(highs), poisson_binomial(lows)
    p_above, p_below = float(up[k:].sum()), float(down[:k + 1].sum())
    print(f"\ndefault channel {DEFAULT}: PER {k}/{n} = {k / n:.3f}; expected failures between {sum(lows):.2f} "
          f"(Fano) and {sum(highs):.2f} (union); P(>= {k} | upper) {p_above:.3g}, P(<= {k} | lower) {p_below:.3g}")
    print("\n".join(failed))
    assert p_above >= ALPHA, f"more failures ({k}/{n}) than the per-packet upper bounds allow: {failed}"
    assert p_below >= ALPHA, f"fewer failures ({k}/{n}) than capacity allows"
    return k, n


def test_default_channel_per_fast():
    _default_channel(FAST)


@pytest.mark.full
def test_default_channel_per_grid():
    _default_channel(configs.GRID)
