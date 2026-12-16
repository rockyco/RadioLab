# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The bit-level stages of the open textbook receiver (rx_open.py): soft demapping, deinterleaving, depuncturing,
a soft-decision Viterbi decoder for the K = 7 BCC and a plain min-sum LDPC decoder for the 802.11n codes.

Written from textbook methods and the lab's own TX (fixtures_references_wifi_tx_tx_coding: its interleaver
permutation, puncturing patterns, constellation and base matrices are the transmitter's definitions, inverted here).
Soft values are log-likelihood ratios L = log P(b = 0) / P(b = 1): positive means 0.

    demap(z, nvar, nbpsc) -> LLRs (max-log)          deinterleave(llr, nbpsc, ncbps, ncol) -> LLRs
    depuncture(llr, rate, n_in) -> mother-code LLRs  viterbi(mother_llr) -> bits
    ldpc_decode(llr, rate, z, iters) -> (bits, iterations, parity_ok)
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np

from . import fixtures_references_wifi_tx_ldpc_base as tb
from .fixtures_references_wifi_tx_tx_coding import G0, G1, KMOD, NCOL_B, PUNCTURE, interleave_perm, qam_map

BIG = 1e4                    # the LLR of a bit known to be 0 (an LDPC shortening bit): finite, so no inf - inf


# ---- soft demapping (max-log) ---------------------------------------------------------------------------------------


@lru_cache(maxsize=None)
def _axis_table(m: int) -> tuple[np.ndarray, np.ndarray]:
    """The PAM levels of one axis of the square QAM with m bits an axis, and their bit labels (first bit first),
    read from the TX's own mapper: (levels (2^m,), bits (2^m, m))."""
    labels = np.array([[(v >> (m - 1 - i)) & 1 for i in range(m)] for v in range(1 << m)], np.uint8)
    nbpsc = 2 * m
    levels = np.array([qam_map(list(lab) + list(lab), nbpsc)[0].real for lab in labels])
    return levels, labels


def _axis_llr(r: np.ndarray, nvar: np.ndarray, m: int) -> np.ndarray:
    """Max-log LLRs of the m bits on one real axis: (min over b=1 of d^2 - min over b=0 of d^2) / nvar,
    nvar the complex noise variance (each axis carries half of it, so 1 / (2 nvar / 2) = 1 / nvar)."""
    levels, labels = _axis_table(m)
    d2 = (r[:, None] - levels[None, :]) ** 2
    out = np.empty((r.size, m))
    for i in range(m):
        one = labels[:, i] == 1
        out[:, i] = (d2[:, one].min(axis=1) - d2[:, ~one].min(axis=1)) / nvar
    return out


def demap(z: np.ndarray, nvar: np.ndarray, nbpsc: int) -> np.ndarray:
    """LLRs of the equalised points z (noise variance nvar each), N_BPSC a point in transmit order: BPSK on I;
    otherwise the first half of the bits on I, the second half on Q (17.3.5.8)."""
    z, nvar = np.asarray(z, complex).ravel(), np.broadcast_to(np.asarray(nvar, float), np.shape(z)).ravel()
    nvar = np.maximum(nvar, 1e-12)
    if nbpsc == 1:
        return -4 * z.real / nvar                    # b 0 -> -1, b 1 -> +1: (|r - 1|^2 - |r + 1|^2) / nvar
    m = nbpsc // 2
    i_llr, q_llr = _axis_llr(z.real, nvar, m), _axis_llr(z.imag, nvar, m)
    return np.concatenate([i_llr, q_llr], axis=1).ravel()


# ---- deinterleaving and depuncturing --------------------------------------------------------------------------------


def deinterleave(llr: np.ndarray, nbpsc: int, ncbps: int, ncol: int) -> np.ndarray:
    """The interleaver inverted per symbol: the TX put input bit k at j(k), so output k reads position j(k)."""
    perm = np.array(interleave_perm(ncbps, nbpsc, ncol))
    llr = np.asarray(llr, float).reshape(-1, ncbps)
    return llr[:, perm].ravel()


def depuncture(llr: np.ndarray, rate: tuple[int, int], n_in: int) -> np.ndarray:
    """The rate-1/2 mother stream (A0 B0 A1 B1 ...) of n_in input bits: received values at the kept positions,
    0 (an erasure) at the punctured ones."""
    keep = np.array(PUNCTURE[tuple(rate)], bool)
    mask = np.resize(keep, 2 * n_in)
    if int(mask.sum()) != len(llr):
        raise ValueError(f"{len(llr)} soft values for {int(mask.sum())} kept positions")
    out = np.zeros(2 * n_in)
    out[mask] = llr
    return out


# ---- soft-decision Viterbi (K = 7, g0 133, g1 171) ------------------------------------------------------------------


def _parity(v: int) -> int:
    return bin(v).count("1") & 1


@lru_cache(maxsize=None)
def _trellis():
    """For each next state ns (the last six inputs, bit 0 the newest): its two predecessors (ns >> 1, plus 32 for the
    second) and the +-1 forms (1 - 2c) of the A and B outputs on each branch, as the TX's encoder computes them."""
    pred = np.zeros((2, 64), np.int64)
    sign = np.zeros((2, 2, 64))                      # [predecessor, output A/B, ns]
    for ns in range(64):
        b = ns & 1
        for j, s in enumerate((ns >> 1, (ns >> 1) | 32)):
            reg = ((s << 1) | b) & 0x7F
            win = sum(((reg >> d) & 1) << (6 - d) for d in range(7))
            pred[j, ns] = s
            sign[j, 0, ns] = 1 - 2 * _parity(win & G0)
            sign[j, 1, ns] = 1 - 2 * _parity(win & G1)
    return pred, sign


def viterbi(mother: np.ndarray) -> np.ndarray:
    """The most likely input bits of the mother stream's soft values (correlation metric, maximised), from the
    all-zero state, traced back from the best final state."""
    pred, sign = _trellis()
    la, lb = np.asarray(mother[0::2], float), np.asarray(mother[1::2], float)
    n = la.size
    pm = np.full(64, -1e18)
    pm[0] = 0.0
    dec = np.zeros((n, 64), bool)
    s0a, s0b, s1a, s1b = sign[0, 0], sign[0, 1], sign[1, 0], sign[1, 1]
    p0, p1 = pred[0], pred[1]
    for t in range(n):
        m0 = pm[p0] + s0a * la[t] + s0b * lb[t]
        m1 = pm[p1] + s1a * la[t] + s1b * lb[t]
        d = m1 > m0
        dec[t] = d
        pm = np.where(d, m1, m0)
        pm -= pm.max()
    state, bits = int(np.argmax(pm)), np.zeros(n, np.uint8)
    for t in range(n - 1, -1, -1):
        bits[t] = state & 1
        state = (state >> 1) | (32 if dec[t, state] else 0)
    return bits


# ---- plain min-sum LDPC (802.11n codes, Annex F base matrices) ------------------------------------------------------


@lru_cache(maxsize=None)
def ldpc_graph(rate: tuple[int, int], z: int):
    """The Tanner graph of H expanded from the base matrix as the TX expands it: (check index, variable index) of
    every edge, sorted by check, the start of each check's edges, the check count and the code length."""
    base = np.array(tb.BASE_MATRICES[tuple(rate)][z], np.int64)
    eye = np.arange(z)
    chk, var = [], []
    for r in range(base.shape[0]):
        for c in range(NCOL_B):
            s = base[r, c]
            if s >= 0:
                chk.append(r * z + eye)
                var.append(c * z + (eye + s) % z)
    chk, var = np.concatenate(chk), np.concatenate(var)
    order = np.argsort(chk, kind="stable")
    chk, var = chk[order], var[order]
    starts = np.flatnonzero(np.r_[True, chk[1:] != chk[:-1]])
    return chk, var, starts, base.shape[0] * z, NCOL_B * z


def ldpc_decode(llr: np.ndarray, rate: tuple[int, int], z: int, iters: int = 50):
    """Flooding min-sum on codeword LLRs (ncw, n): each check sends every edge the product of the other edges'
    signs times the smallest other magnitude. Stops when every codeword's syndrome is zero.
    Returns (hard bits (ncw, n), iterations run, parity_ok (ncw,))."""
    chk, var, starts, m, n = ldpc_graph(tuple(rate), z)
    lch = np.atleast_2d(np.asarray(llr, float))
    v2c = lch[:, var]
    hard = (lch < 0).astype(np.uint8)
    ok = np.zeros(lch.shape[0], bool)
    it = 0
    for it in range(1, iters + 1):
        a = np.abs(v2c)
        min1 = np.minimum.reduceat(a, starts, axis=1)
        is1 = a == min1[:, chk]
        cnt = np.add.reduceat(is1, starts, axis=1)
        min2 = np.minimum.reduceat(np.where(is1, np.inf, a), starts, axis=1)
        min2 = np.where(cnt >= 2, min1, min2)
        mag = np.where(is1, min2[:, chk], min1[:, chk])
        neg = v2c < 0
        par = np.add.reduceat(neg, starts, axis=1) & 1
        c2v = np.where(par[:, chk].astype(bool) ^ neg, -mag, mag)
        total = lch + np.stack([np.bincount(var, weights=row, minlength=n) for row in c2v])
        hard = (total < 0).astype(np.uint8)
        ok = ~(np.add.reduceat(hard[:, var], starts, axis=1) & 1).any(axis=1)
        if ok.all():
            break
        v2c = total[:, var] - c2v
    return hard, it, ok
