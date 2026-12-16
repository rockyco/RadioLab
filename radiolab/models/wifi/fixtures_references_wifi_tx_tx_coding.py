# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The bit-level stages of the Wi-Fi TX math model, written from IEEE 802.11-2020: the scrambler (17.3.5.5), the
binary convolutional code and its puncturing (17.3.5.6), the BCC interleaver (17.3.5.7, 19.3.11.8.3, 21.3.10.8),
the constellation mapper (17.3.5.8, 21.3.10.9), the LDPC PPDU encoding process (19.3.11.7.5) on the 802.11n
parity-check matrices (Annex F, ldpc_base) and the VHT LDPC tone mapper (21.3.10.10).

Bits are Python ints 0/1 in transmit order throughout.
"""
from __future__ import annotations

from fractions import Fraction
from functools import lru_cache

import numpy as np

from . import fixtures_references_wifi_tx_ldpc_base as tb

# ---- scrambler (17.3.5.5) ------------------------------------------------------------------------------------------


def scramble(bits, seed: int) -> list[int]:
    """The frame-synchronous scrambler S(x) = x^7 + x^4 + 1 from the initial state `seed` (1..127), its binary
    digits written MSB first being x7 .. x1 of Figure 17-7 (seed bit 0 is x1). The standard names the register, not
    an integer for its state; this is wlanWaveformGenerator's ScramblerInitialization reading (crossval.json's
    seed-71 cases decide it), so a seed means one state in both. Each step outputs x7 xor x4, shifts x1..x6 into
    x2..x7 and feeds the output back into x1 (Figure 17-7)."""
    x = [(seed >> k) & 1 for k in range(7)]             # x[0] = x1 .. x[6] = x7
    out = []
    for b in bits:
        s = x[6] ^ x[3]
        x = [s] + x[:6]
        out.append(int(b) ^ s)
    return out


# ---- binary convolutional code (17.3.5.6) --------------------------------------------------------------------------
G0, G1 = 0o133, 0o171                                   # generator polynomials, the MSB the current input
# puncturing patterns over the serial A0 B0 A1 B1 ... order (Figure 17-9): 1 keeps the bit
PUNCTURE = {(1, 2): [1, 1], (2, 3): [1, 1, 1, 0], (3, 4): [1, 1, 1, 0, 0, 1],
            (5, 6): [1, 1, 1, 0, 0, 1, 1, 0, 0, 1]}


def bcc_encode(bits, rate: tuple[int, int]) -> list[int]:
    """K = 7, rate 1/2 mother code, output A (g0 = 133 octal) then B (g1 = 171 octal) per input bit, from the
    all-zero state; then punctured to `rate` (1/2, 2/3, 3/4, 5/6)."""
    reg, out = 0, []
    for b in bits:
        reg = ((reg << 1) | int(b)) & 0x7F              # bit 0 the current input, bit 6 the oldest
        win = sum(((reg >> d) & 1) << (6 - d) for d in range(7))   # MSB-first window to match the octal taps
        out += [bin(win & G0).count("1") & 1, bin(win & G1).count("1") & 1]
    keep = PUNCTURE[tuple(rate)]
    return [v for i, v in enumerate(out) if keep[i % len(keep)]]


# ---- BCC interleaver (17.3.5.7; HT/VHT 1 SS 20 MHz 19.3.11.8.3, 21.3.10.8) ----------------------------------------


@lru_cache(maxsize=None)
def interleave_perm(ncbps: int, nbpsc: int, ncol: int) -> tuple[int, ...]:
    """j(k): the output position of input bit k. First permutation i = (N_CBPS / N_COL)(k mod N_COL) + floor(k /
    N_COL); second j = s floor(i / s) + (i + N_CBPS - floor(N_COL i / N_CBPS)) mod s, s = max(N_BPSC / 2, 1).
    Non-HT N_COL 16; HT/VHT 20 MHz N_COL 13 (N_ROW = 4 N_BPSC); one spatial stream needs no frequency rotation."""
    s = max(nbpsc // 2, 1)
    out = []
    for k in range(ncbps):
        i = (ncbps // ncol) * (k % ncol) + k // ncol
        out.append(s * (i // s) + (i + ncbps - (ncol * i) // ncbps) % s)
    return tuple(out)


def interleave(bits, nbpsc: int, ncbps: int, ncol: int) -> list[int]:
    """Every block of N_CBPS coded bits (one OFDM symbol) through the interleaver: out[j(k)] = in[k]."""
    perm = interleave_perm(ncbps, nbpsc, ncol)
    out = []
    for at in range(0, len(bits), ncbps):
        blk = [0] * ncbps
        for k, j in enumerate(perm):
            blk[j] = bits[at + k]
        out += blk
    return out


# ---- constellation mapper (17.3.5.8, Table 21-... 256-QAM) --------------------------------------------------------
KMOD = {1: 1.0, 2: 1 / np.sqrt(2), 4: 1 / np.sqrt(10), 6: 1 / np.sqrt(42), 8: 1 / np.sqrt(170)}


def _axis(bits) -> int:
    """Gray-coded axis level: the bits (first bit most significant) are the reflected Gray code of the level's
    rank n (levels -(2^m - 1) .. 2^m - 1 step 2), so n is their Gray inverse."""
    g = 0
    for b in bits:
        g = (g << 1) | int(b)
    n, shift = g, g >> 1
    while shift:
        n ^= shift
        shift >>= 1
    return 2 * n - ((1 << len(bits)) - 1)


def qam_map(bits, nbpsc: int) -> np.ndarray:
    """N_BPSC bits a symbol: BPSK b0 -> I; otherwise the first half -> I, the second half -> Q; times K_MOD."""
    sym = []
    for at in range(0, len(bits), nbpsc):
        b = bits[at:at + nbpsc]
        if nbpsc == 1:
            sym.append(complex(2 * b[0] - 1, 0))
        else:
            h = nbpsc // 2
            sym.append(complex(_axis(b[:h]), _axis(b[h:])))
    return np.array(sym, complex) * KMOD[nbpsc]


def ldpc_tone_map(sym: np.ndarray, nsd: int = 52, dtm: int = 4) -> np.ndarray:
    """VHT LDPC tone mapper (21.3.10.10): the k-th symbol of an OFDM symbol goes to data tone
    t(k) = D_TM (k mod (N_SD / D_TM)) + floor(k D_TM / N_SD); D_TM 4 at 20 MHz."""
    out = np.empty_like(sym)
    for at in range(0, sym.size, nsd):
        for k in range(nsd):
            out[at + dtm * (k % (nsd // dtm)) + k * dtm // nsd] = sym[at + k]
    return out


# ---- LDPC (19.3.11.7) -----------------------------------------------------------------------------------------------
NCOL_B = 24


@lru_cache(maxsize=None)
def _parity_generator(rate: tuple[int, int], z: int) -> np.ndarray:
    """H = [H_i | H_p] expanded from the base matrix (entry s: the Z x Z identity cyclically shifted right by s,
    -1: zero); returns P = H_p^-1 H_i over GF(2), so the parity of information u is P u."""
    base = np.array(tb.BASE_MATRICES[rate][z], dtype=np.int64)
    mb = base.shape[0]
    h = np.zeros((mb * z, NCOL_B * z), np.uint8)
    eye = np.arange(z)
    for r in range(mb):
        for c in range(NCOL_B):
            s = base[r, c]
            if s >= 0:
                h[r * z + eye, c * z + (eye + s) % z] = 1
    kcols = (NCOL_B - mb) * z
    aug = np.concatenate([h[:, kcols:], h[:, :kcols]], axis=1)    # [H_p | H_i] -> [I | P] by elimination
    m = mb * z
    for col in range(m):
        piv = col + int(np.flatnonzero(aug[col:, col])[0])
        if piv != col:
            aug[[col, piv]] = aug[[piv, col]]
        rows = np.flatnonzero(aug[:, col])
        rows = rows[rows != col]
        aug[rows] ^= aug[col]
    return aug[:, m:].copy()


def ldpc_params(n_pld: int, ncbps: int, rate: tuple[int, int]) -> dict:
    """19.3.11.7.5 steps a-e (m_STBC 1): N_SYM and N_avbits, the codeword count and length (Table 19-16),
    shortening, puncturing (with the extra-symbol test) and repetition, each spread over the codewords with the
    first (total mod N_CW) one more. Exact rationals, as the standard's arithmetic is."""
    r = Fraction(*rate)
    nsym = int(-((-n_pld) // (ncbps * r)))
    avbits = ncbps * nsym
    if avbits <= 648:
        ncw, length = 1, 1296 if avbits >= n_pld + 912 * (1 - r) else 648
    elif avbits <= 1296:
        ncw, length = 1, 1944 if avbits >= n_pld + 1464 * (1 - r) else 1296
    elif avbits <= 1944:
        ncw, length = 1, 1944
    elif avbits <= 2592:
        ncw, length = 2, 1944 if avbits >= n_pld + 2916 * (1 - r) else 1296
    else:
        ncw, length = int(-((-n_pld) // (1944 * r))), 1944
    k = int(length * r)
    shrt = max(0, ncw * k - n_pld)
    punc = max(0, ncw * length - avbits - shrt)
    extra = (punc > Fraction(1, 10) * ncw * length * (1 - r) and shrt < Fraction(6, 5) * punc * r / (1 - r)) \
        or punc > Fraction(3, 10) * ncw * length * (1 - r)
    if extra:
        avbits += ncbps
        nsym += 1
        punc = max(0, ncw * length - avbits - shrt)
    rep = max(0, round(avbits - ncw * length * (1 - r) - n_pld))

    def spread(total):
        return [total // ncw + (i < total % ncw) for i in range(ncw)]

    return {"nsym": nsym, "avbits": avbits, "ncw": ncw, "length": length, "k": k, "extra": int(extra),
            "shrt": spread(shrt), "punc": spread(punc), "rep": spread(int(rep))}


def ldpc_encode(bits, cfg: dict) -> list[int]:
    """The N_pld scrambled payload bits through the LDPC PPDU encoding: codeword i takes the next K - shrt_i bits,
    zero-filled to K (shortening), its parity P u; it sends the K - shrt_i information bits, the first
    L - K - punc_i parity bits (the last ones punctured), then rep_i bits repeated cyclically from its start.
    `cfg` carries ncbps and rate (and the params of ldpc_params). Returns the N_avbits coded bits."""
    p = cfg["params"]
    z = p["length"] // NCOL_B
    gen = _parity_generator(tuple(cfg["rate"]), z)
    out, at = [], 0
    for shrt, punc, rep in zip(p["shrt"], p["punc"], p["rep"]):
        info = [int(b) for b in bits[at:at + p["k"] - shrt]]
        at += p["k"] - shrt
        u = np.array(info + [0] * shrt, np.uint8)
        parity = (gen.astype(np.int64) @ u) & 1
        sent = info + [int(v) for v in parity[:p["length"] - p["k"] - punc]]
        out += sent + [sent[j % len(sent)] for j in range(rep)]
    assert at == len(bits) and len(out) == p["avbits"], (at, len(bits), len(out), p["avbits"])
    return out
