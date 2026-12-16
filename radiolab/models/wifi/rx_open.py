# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The open textbook 802.11a/n/ac receiver: floating point, CBW20, one spatial stream, long GI, BCC and LDPC.

The open edition of the radio lab runs this receiver where AlgoSilicon's tuned receiver is not installed
(radiolab.models.private). It is the plain textbook chain, one function a stage, each called through this module's
namespace so the demo's stage knobs (demos/wifi_stages.py) can substitute one for a call:

    packet_detect   Schmidl-Cox: lag-16 L-STF autocorrelation over a 48-sample window, normalised by the window
                    power; a packet starts where the metric holds above the threshold for PLATEAU samples
    coarse_cfo      the angle of the lag-16 autocorrelation over the L-STF (range +-fs/32)
    fine_timing     the L-LTF symbol's cross-correlation, both long symbols summed
    fine_cfo        the angle of the lag-64 autocorrelation over the two L-LTF symbols (range +-fs/128)
    fft_symbol      64-point FFT, the window started BACKOFF samples into the cyclic prefix
    chest_lltf      least-squares estimate on the 52 L-LTF tones, the two symbols averaged; noise from their difference
    pilot_track     each symbol's common phase from its four pilots
    phase_line      the least-squares line through the data symbols' pilot phases (the residual CFO's ramp)
    demap .. ldpc   max-log demapping, deinterleaving, depuncturing, soft Viterbi, plain min-sum LDPC (rx_open_codes)
    descramble      the scrambler state from the first seven SERVICE bits (all zero before scrambling)

Formats: non-HT MCS 0-7 (clause 17), HT-mixed MCS 0-7 BCC / LDPC (clause 19), VHT SU MCS 0-8 BCC / LDPC (clause 21).
A PPDU whose signalling asks for anything else (40 MHz or wider, STBC, short GI, more than one stream, MU) is
refused at the control stage with a ``withheld`` reason, never decoded wrongly.

    receive(x, taps=False) -> {format, detect_offset, coarse_cfo_hz, fine_cfo_hz, noise_var_est, chanest, lsig,
                               eq_data (tones x symbols), psdu (bits, LSB first), stage_failed, withheld, taps?}
"""
from __future__ import annotations

import numpy as np

from . import rx_open_codes as codes
from .tx_model import (HTLTF, HT_TONES, HTVHT, LEGACY_TONES, LTF, NONHT, PILOT_SC, crc8, lltf, pilot_polarity, pilots)
from .fixtures_references_wifi_tx_tx_coding import ldpc_params, ldpc_tone_map, scramble

NAME = "open textbook receiver"
FS = 20e6
NFFT, CP = 64, 16
BACKOFF = 4                  # samples into the cyclic prefix: covers a late timing pick on a short channel
LEGACY, HT = tuple(LEGACY_TONES), tuple(HT_TONES)
LAG, WINDOW, PLATEAU = 16, 48, 32
SERVICE, TAIL = 16, 6
LDPC_ITERS = 50
LLTF_SYM = lltf()[-NFFT:]
RATE_BITS = {v[1]: m for m, v in NONHT.items()}           # L-SIG RATE R1..R4 -> non-HT MCS
SEEDS = {tuple(scramble([0] * 7, s)): s for s in range(1, 128)}   # first 7 scrambled zeros -> the initial state


class Failed(Exception):
    """A stage could not go on: ``stage`` names it; ``withheld`` is set when the format is outside this receiver."""

    def __init__(self, stage: str, reason: str, withheld: bool = False):
        super().__init__(reason)
        self.stage, self.reason, self.withheld = stage, reason, withheld


def _bins(tones) -> np.ndarray:
    return np.array(tones) % NFFT


# ---- detection, CFO, timing -----------------------------------------------------------------------------------------


def packet_detect(x: np.ndarray, threshold: float = 0.5) -> dict:
    """{"offset": the first sample whose metric |C|/P stays above ``threshold`` for PLATEAU samples (None if none),
    "autocorr": |C(n)|, "power": P(n)}; C(n) = sum_k x[n+k+16] x*[n+k], P(n) = sum_k |x[n+k+16]|^2, k < 48."""
    prod = x[LAG:] * np.conj(x[:-LAG])
    pw = np.abs(x[LAG:]) ** 2
    c = np.convolve(prod, np.ones(WINDOW), "valid")
    p = np.convolve(pw, np.ones(WINDOW), "valid")
    metric = np.abs(c) / np.maximum(p, 1e-9 * (p.max() if p.size else 1.0) + 1e-30)
    above = np.convolve((metric > threshold).astype(int), np.ones(PLATEAU, int), "valid") == PLATEAU
    hit = np.flatnonzero(above)
    return {"offset": int(hit[0]) if hit.size else None, "autocorr": np.abs(c), "power": p}


def coarse_cfo(x: np.ndarray, det: dict) -> float:
    """Hz: the angle of the lag-16 autocorrelation over 112 samples well inside the L-STF."""
    d = det["offset"] + 32
    seg = x[d:d + 112 + LAG]
    return float(np.angle(np.sum(seg[LAG:] * np.conj(seg[:-LAG]))) * FS / (2 * np.pi * LAG))


def derotate(x: np.ndarray, hz: float) -> np.ndarray:
    return x * np.exp(-2j * np.pi * hz * np.arange(x.size) / FS)


def fine_timing(y: np.ndarray, det: dict) -> int:
    """The first L-LTF symbol's start: the peak of |xcorr(n)| + |xcorr(n + 64)| with the L-LTF symbol."""
    d = det["offset"]
    seg = y[d:d + 400 + 2 * NFFT]
    if seg.size < 2 * NFFT + 1:
        raise Failed("detect", "the packet ends inside its L-LTF")
    w = np.lib.stride_tricks.sliding_window_view(seg, NFFT) @ np.conj(LLTF_SYM)
    m = np.abs(w[:-NFFT]) + np.abs(w[NFFT:])
    return d + int(np.argmax(m))


def fine_cfo(x: np.ndarray, t: int) -> float:
    """Hz: the angle of the lag-64 autocorrelation over the two L-LTF symbols (what the coarse step left)."""
    a, b = x[t:t + NFFT], x[t + NFFT:t + 2 * NFFT]
    return float(np.angle(np.sum(b * np.conj(a))) * FS / (2 * np.pi * NFFT))


# ---- OFDM, channel estimate, pilots ---------------------------------------------------------------------------------


def fft_symbol(y: np.ndarray, start: int) -> np.ndarray:
    """The 64 bins of the symbol whose useful part starts at ``start``, the window BACKOFF samples early."""
    s = start - BACKOFF
    if s < 0 or s + NFFT > y.size:
        raise Failed("ofdm", "the packet ends before its last OFDM symbol")
    return np.fft.fft(y[s:s + NFFT])


def chest_lltf(x1: np.ndarray, x2: np.ndarray) -> tuple[np.ndarray, float]:
    """LS: H_k = (X1_k + X2_k) / 2 / L_k on the 52 tones (64 bins, zero elsewhere); the noise variance per bin is
    mean |X1 - X2|^2 / 2 (the two symbols carry the same signal and independent noise), never below the float
    resolution of the signal power: a noiseless channel (no AWGN block) measures 0, and 1/0 LLRs decode nothing."""
    b = _bins(LEGACY)
    ref = np.array([LTF[k] for k in LEGACY])
    h = np.zeros(NFFT, complex)
    h[b] = (x1[b] + x2[b]) / 2 / ref
    floor = np.finfo(float).eps * float(np.mean(np.abs(x1[b]) ** 2 + np.abs(x2[b]) ** 2) / 2)
    return h, max(float(np.mean(np.abs(x1[b] - x2[b]) ** 2) / 2), floor)


def chest_htltf(x: np.ndarray) -> np.ndarray:
    """LS on the one HT-LTF / VHT-LTF symbol's 56 tones."""
    b = _bins(HT)
    h = np.zeros(NFFT, complex)
    h[b] = x[b] / np.array([HTLTF[k] for k in HT])
    return h


def chest_joint(h_l: np.ndarray, h_ht: np.ndarray) -> np.ndarray:
    """The HT/VHT data's channel from both training fields: on the 52 legacy tones the two L-LTF symbols (scaled to
    the HT field's 64 / sqrt(56) from the L-LTF's 64 / sqrt(52)) and the one HT-LTF symbol averaged by their symbol
    counts (2 : 1); the four outer tones from the HT-LTF alone."""
    b = _bins(LEGACY)
    h = h_ht.copy()
    h[b] = (2 * h_l[b] * np.sqrt(len(LEGACY) / len(HT)) + h_ht[b]) / 3
    return h


def pilot_track(y: np.ndarray, h: np.ndarray, pilots_k, tones=LEGACY) -> float:
    """The symbol's common phase: angle of sum_p Y_p conj(H_p P_p) over the four pilots."""
    b = _bins(PILOT_SC)
    return float(np.angle(np.sum(y[b] * np.conj(h[b] * np.asarray(pilots_k)))))


def phase_line(phases: np.ndarray) -> np.ndarray:
    """The phase removed from each data symbol: the least-squares line through the symbols' unwrapped pilot phases.
    What the CFO estimate left is a phase ramp (constant per symbol, linear in the symbol index), so the line keeps
    the ramp and averages the four pilots' noise over the whole field instead of taking each symbol's alone."""
    phases = np.asarray(phases, float)
    if phases.size < 2:
        return phases
    m = np.arange(phases.size)
    slope, offset = np.polyfit(m, np.unwrap(phases), 1)
    return offset + slope * m


def equalise(y: np.ndarray, h: np.ndarray, nvar: float, tones, phase: float):
    """Zero-forcing on the data tones (pilots and DC skipped), the common phase removed: (points, noise variance)."""
    b = _bins([k for k in tones if k not in PILOT_SC])
    hb = h[b]
    if np.any(np.abs(hb) < 1e-12):
        raise Failed("chest", "a data tone's channel estimate is zero")
    return y[b] / hb * np.exp(-1j * phase), nvar / np.abs(hb) ** 2


# ---- signal fields --------------------------------------------------------------------------------------------------


def _field(y_syms, h, nvar, tones, pil, rotate, phases, eqs):
    """BPSK rate-1/2 SIG symbols -> deinterleaved LLRs (QBPSK symbols rotated back by -j first)."""
    out = []
    for n, y in enumerate(y_syms):
        ph = pilot_track(y, h, pil[n], tones)
        z, nv = equalise(y, h, nvar, tones, ph)
        phases.append(ph)
        eqs.append(z)
        if rotate[n]:
            z = z * -1j
        ncbps = z.size
        out.append(codes.deinterleave(codes.demap(z, nv, 1), 1, ncbps, 16 if ncbps == 48 else 13))
    return np.concatenate(out)


def _sig_bits(llr: np.ndarray) -> np.ndarray:
    return codes.viterbi(codes.depuncture(llr, (1, 2), llr.size // 2))


def _uint(bits) -> int:
    return int(sum(int(b) << i for i, b in enumerate(bits)))


def parse_lsig(bits) -> dict:
    rate = tuple(int(b) for b in bits[:4])
    out = {"rate_bits": rate, "length": _uint(bits[5:17]), "parity_ok": sum(int(b) for b in bits[:18]) % 2 == 0}
    out["mcs"] = RATE_BITS.get(rate)
    out["mbps"] = NONHT[out["mcs"]][0] if out["mcs"] is not None else None
    return out


def parse_htsig(bits) -> dict:
    b = [int(v) for v in bits]
    return {"mcs": _uint(b[0:7]), "cbw40": b[7], "length": _uint(b[8:24]), "stbc": _uint(b[28:30]),
            "ldpc": b[30], "short_gi": b[31], "ness": _uint(b[32:34]), "crc_ok": crc8(b[:34]) == b[34:42]}


def parse_vhtsiga(bits) -> dict:
    b = [int(v) for v in bits]
    return {"bw": _uint(b[0:2]), "stbc": b[3], "group_id": _uint(b[4:10]), "nsts": _uint(b[10:13]) + 1,
            "short_gi": b[24], "ldpc": b[26], "ldpc_extra": b[27], "mcs": _uint(b[28:32]),
            "crc_ok": crc8(b[:34]) == b[34:42]}


def _withheld(what: str):
    raise Failed("control", f"the open textbook receiver decodes CBW20, one stream, long GI; this PPDU signals "
                            f"{what}", withheld=True)


# ---- the data field -------------------------------------------------------------------------------------------------


def _geometry(fmt: str, mcs: int) -> tuple[int, tuple[int, int], int, int, tuple]:
    if fmt == "Non-HT":
        _, _, nbpsc, rate = NONHT[mcs]
        ncbps, tones = 48 * nbpsc, LEGACY
    else:
        nbpsc, rate = HTVHT[mcs]
        ncbps, tones = 52 * nbpsc, HT
    return nbpsc, rate, ncbps, ncbps * rate[0] // rate[1], tones


def descramble(bits: np.ndarray) -> np.ndarray:
    """The scrambler's initial state from the first seven bits (SERVICE bits 0-6, zero before scrambling), then the
    same scrambler over the whole field (scrambling is its own inverse)."""
    seed = SEEDS.get(tuple(int(b) for b in bits[:7]))
    if seed is None:
        raise Failed("descramble", "the first seven SERVICE bits name no scrambler state")
    return np.array(scramble([int(b) for b in bits], seed), np.uint8)


def ldpc_rx(llr: np.ndarray, par: dict, rate: tuple[int, int]) -> tuple[np.ndarray, dict]:
    """The LDPC PPDU decoding: each codeword's sent bits and repetitions combined, shortening bits known zero,
    punctured parity erased, then min-sum; the information bits of every codeword in order."""
    n, k, z = par["length"], par["k"], par["length"] // 24
    cws, at = [], 0
    for shrt, punc, rep in zip(par["shrt"], par["punc"], par["rep"]):
        nsent = n - shrt - punc
        sent = llr[at:at + nsent].copy()
        reps = llr[at + nsent:at + nsent + rep]
        np.add.at(sent, np.arange(rep) % nsent, reps)
        at += nsent + rep
        cw = np.zeros(n)
        cw[:k - shrt] = sent[:k - shrt]
        cw[k - shrt:k] = codes.BIG
        cw[k:n - punc] = sent[k - shrt:]
        cws.append(cw)
    cws = np.array(cws)
    hard, iters, ok = codes.ldpc_decode(cws, rate, z, LDPC_ITERS)
    info = np.concatenate([hard[i, :k - s] for i, s in enumerate(par["shrt"])])
    return info, {"codewords": int(len(cws)), "length": n, "iterations": int(iters), "parity_ok": int(ok.sum()),
                  "llr": cws}


def _data(y, h, nvar, fmt, mcs, ldpc, nsym, first, z, tp, out):
    """The data field's nsym symbols from symbol index ``first``: points, LLRs, decoded and descrambled bits."""
    nbpsc, rate, ncbps, ndbps, tones = _geometry(fmt, mcs)
    z0 = 1 if fmt == "Non-HT" else 3 if fmt == "HT-MF" else 4      # the first data symbol's pilot polarity index
    pil = pilots("legacy", z0, nsym) if fmt == "Non-HT" else pilots("ht", z0, nsym)
    syms = [fft_symbol(y, z + 80 * (first + m)) for m in range(nsym)]
    phases = np.array([pilot_track(yk, h, pil[m], tones) for m, yk in enumerate(syms)])
    applied = phase_line(phases)
    pts, nvs = zip(*(equalise(yk, h, nvar, tones, ph) for yk, ph in zip(syms, applied)))
    out["eq_data"] = np.array(pts).T
    tp["ofdm"]["data_tones"] = np.array([yk[_bins(tones)] for yk in syms])
    tp["eq/pilot"].update(pilot_phase=phases, phase_applied=applied, eq_data=out["eq_data"],
                          pilot_polarity=np.array(pilot_polarity(z0 + nsym)[z0:]))
    pts, nvs = np.array(pts), np.array(nvs)
    if ldpc and fmt == "VHT":                                 # the VHT LDPC tone mapper inverted
        inv = np.argsort(ldpc_tone_map(np.arange(52)).real.astype(int))
        pts, nvs = pts[:, inv], nvs[:, inv]
    llr = codes.demap(pts, nvs, nbpsc)
    tp["demap"]["llr"] = llr
    return llr, nbpsc, rate, ncbps, ndbps


# ---- the receiver ---------------------------------------------------------------------------------------------------


def receive(x, taps: bool = False) -> dict:
    """The packet in ``x`` (complex baseband at 20 MS/s): the module docstring's dict."""
    x = np.asarray(x, np.complex128)
    tp = {s: {} for s in ("detect", "cfo", "ofdm", "chest", "eq/pilot", "demap", "deinterleave", "bcc", "ldpc",
                          "descramble", "fcs", "control", "output")}
    out = {"receiver": NAME, "stage_failed": None, "withheld": None}
    try:
        _receive(x, tp, out)
    except Failed as e:
        out["stage_failed"], out["reason"] = e.stage, e.reason
        if e.withheld:
            out["withheld"] = e.reason
    tp["output"].update(psdu=out.get("psdu"), stage_failed=out["stage_failed"])
    if out.get("psdu") is None:
        tp["output"].pop("psdu")
    tp = {s: v for s, v in tp.items() if v}
    if taps:
        out["taps"] = tp
    return out


def _receive(x, tp, out):
    det = packet_detect(x)
    tp["detect"].update(autocorr=det["autocorr"], power=det["power"])
    if det["offset"] is None:
        raise Failed("detect", "no L-STF found")
    out["detect_offset"] = tp["detect"]["detect_offset"] = det["offset"]
    coarse = coarse_cfo(x, det)
    yc = derotate(x, coarse)
    t = fine_timing(yc, det)
    fine = fine_cfo(yc, t)
    y = derotate(yc, fine)
    out.update(coarse_cfo_hz=coarse, fine_cfo_hz=fine)
    tp["detect"]["timing_offset"] = t - 192
    tp["cfo"].update(coarse_hz=coarse, fine_hz=fine, coarse_derotated=yc[det["offset"]:t + 2 * NFFT],
                     data_derotated=y[t:t + 2 * NFFT + 400])
    x1, x2 = fft_symbol(y, t), fft_symbol(y, t + NFFT)
    tp["ofdm"]["lltf_tones"] = np.array([x1[_bins(LEGACY)], x2[_bins(LEGACY)]])
    h, nvar = chest_lltf(x1, x2)
    out.update(chanest=h[_bins(LEGACY)], noise_var_est=nvar)
    tp["chest"].update(lltf=out["chanest"], noise_var=nvar)
    z = t + 2 * NFFT + CP                                  # symbol 0 (L-SIG) useful part; symbol m at z + 80 m
    phases, eqs = [], []
    lsig_bits = _sig_bits(_field([fft_symbol(y, z)], h, nvar, LEGACY, pilots("legacy", 0, 1), (False,), phases, eqs))
    lsig = parse_lsig(lsig_bits)
    out["lsig"] = tp["control"]["lsig"] = lsig
    sig = {"lsig": lsig_bits}
    tp["bcc"]["sig_bits"] = sig
    if not lsig["parity_ok"] or lsig["mcs"] is None:
        tp["fcs"]["sig_crc_ok"] = False
        raise Failed("control", "L-SIG parity or RATE invalid")
    fmt = "Non-HT"
    if lsig["mcs"] == 0:                                   # 6 Mb/s: HT-SIG (QBPSK, QBPSK) or VHT-SIG-A (BPSK, QBPSK)?
        try:
            y1, y2 = fft_symbol(y, z + 80), fft_symbol(y, z + 160)
            q = []
            for n, yk in enumerate((y1, y2)):
                pz, nv = equalise(yk, h, nvar, LEGACY, pilot_track(yk, h, pilots("legacy", 1, 2)[n]))
                w = 1 / nv                                 # each tone by its SNR: a faded tone's ZF noise votes not
                q.append(np.sum(w * pz.imag ** 2) > np.sum(w * pz.real ** 2))
            fmt = "HT-MF" if q[0] and q[1] else "VHT" if q[1] else "Non-HT"
        except Failed:
            fmt = "Non-HT"
    out["format"] = tp["control"]["format"] = fmt
    if fmt == "Non-HT":
        mcs, ldpc, first = lsig["mcs"], False, 1
        _, rate, _, ndbps, _ = _geometry(fmt, mcs)
        nsym = -(-(SERVICE + 8 * lsig["length"] + TAIL) // ndbps)
        nbytes, hd = lsig["length"], h
    else:
        two = [fft_symbol(y, z + 80), fft_symbol(y, z + 160)]
        rot = (True, True) if fmt == "HT-MF" else (False, True)
        bits = _sig_bits(_field(two, h, nvar, LEGACY, pilots("legacy", 1, 2), rot, phases, eqs))
        hd = chest_htltf(fft_symbol(y, z + 80 * 4))
        tp["chest"]["htltf"] = hd[_bins(HT)]
        hd = chest_joint(h, hd)
        if fmt == "HT-MF":
            s = parse_htsig(bits)
            sig["htsig"] = bits
            tp["control"]["htsig"] = s
            tp["fcs"]["sig_crc_ok"] = bool(s["crc_ok"])
            if not s["crc_ok"]:
                raise Failed("control", "HT-SIG CRC failed")
            if s["mcs"] > 7 or s["cbw40"] or s["stbc"] or s["short_gi"] or s["ness"]:
                _withheld(f"HT MCS {s['mcs']}, CBW40 {s['cbw40']}, STBC {s['stbc']}, short GI {s['short_gi']}, "
                          f"Ness {s['ness']}")
            mcs, ldpc, first, nbytes = s["mcs"], bool(s["ldpc"]), 5, s["length"]
            _, rate, ncbps, ndbps, _ = _geometry(fmt, mcs)
            nsym = (ldpc_params(SERVICE + 8 * nbytes, ncbps, rate)["nsym"] if ldpc
                    else -(-(SERVICE + 8 * nbytes + TAIL) // ndbps))
        else:
            s = parse_vhtsiga(bits)
            sig["vhtsiga"] = bits
            tp["control"]["vhtsiga"] = s
            tp["fcs"]["sig_crc_ok"] = bool(s["crc_ok"])
            if not s["crc_ok"]:
                raise Failed("control", "VHT-SIG-A CRC failed")
            if s["bw"] or s["stbc"] or s["nsts"] != 1 or s["short_gi"] or s["mcs"] > 8 or s["group_id"] != 63:
                _withheld(f"VHT BW code {s['bw']}, STBC {s['stbc']}, {s['nsts']} space-time streams, short GI "
                          f"{s['short_gi']}, MCS {s['mcs']}, group {s['group_id']}")
            mcs, ldpc, first = s["mcs"], bool(s["ldpc"]), 6
            sb = _sig_bits(_field([fft_symbol(y, z + 80 * 5)], hd, nvar, HT, pilots("ht", 3, 1), (False,), phases,
                                  eqs))
            sig["vhtsigb"] = sb
            tp["control"]["vhtsigb"] = {"length_x4": _uint(sb[:17]), "reserved": [int(v) for v in sb[17:20]]}
            if (lsig["length"] + 3) % 3:
                raise Failed("control", "L-SIG LENGTH of a VHT PPDU is not 3 m - 3")
            nsym = ((lsig["length"] + 3) // 3 * 4 + 20 - 40) // 4
            _, rate, ncbps, ndbps, _ = _geometry(fmt, mcs)
            nsym_init = nsym - (s["ldpc_extra"] if ldpc else 0)
            nbytes = (nsym_init * ndbps - SERVICE - (0 if ldpc else TAIL)) // 8
            if nbytes <= 0:
                raise Failed("control", "the VHT data field holds no PSDU")
    tp["eq/pilot"]["sig_points"] = np.concatenate(eqs) if eqs else np.zeros(0, complex)
    llr, nbpsc, rate, ncbps, ndbps = _data(y, hd, nvar, fmt, mcs, ldpc, nsym, first, z, tp, out)
    if ldpc:
        n_pld = SERVICE + 8 * nbytes if fmt == "HT-MF" else nsym_init * ndbps
        par = ldpc_params(n_pld, ncbps, rate)
        if par["nsym"] != nsym:
            raise Failed("ldpc", f"the signalled {nsym} symbols are not the {par['nsym']} the LDPC parameters need")
        scrambled, st = ldpc_rx(llr, par, rate)
        tp["ldpc"].update(codewords=st.pop("llr"), data_bits=scrambled, status=st)
        if st["parity_ok"] < st["codewords"]:
            raise Failed("ldpc", f"{st['codewords'] - st['parity_ok']} of {st['codewords']} codewords left parity "
                                 f"unsatisfied after {st['iterations']} iterations")
    else:
        dl = codes.deinterleave(llr, nbpsc, ncbps, 16 if fmt == "Non-HT" else 13)
        tp["deinterleave"]["llr"] = dl
        mother = codes.depuncture(dl, rate, nsym * ndbps)
        tp["bcc"]["depunctured"] = mother
        scrambled = codes.viterbi(mother)
        tp["bcc"]["data_bits"] = scrambled
    bits = descramble(scrambled)
    tp["descramble"]["bits"] = bits
    if fmt == "VHT":
        tp["fcs"]["sigb_crc_ok"] = bool(crc8([int(v) for v in sig["vhtsigb"][:20]]) == [int(v) for v in bits[8:16]])
    if bits.size < SERVICE + 8 * nbytes:
        raise Failed("output", "the data field is shorter than the signalled PSDU")
    out["psdu"] = bits[SERVICE:SERVICE + 8 * nbytes]
