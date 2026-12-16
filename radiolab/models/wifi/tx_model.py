# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The Wi-Fi TX math model: a floating-point 802.11a/g/n/ac transmitter written from IEEE 802.11-2020 (clause 17
non-HT, clause 19 HT-mixed, clause 21 VHT), CBW20, one spatial stream, one antenna, long GI, BCC and LDPC.

    transmit(cfg, psdu) -> np.ndarray     the PPDU, complex128 at 20 MS/s, no windowing, no idle

cfg: format ("Non-HT" | "HT-MF" | "VHT"), mcs, coding ("BCC" | "LDPC"), length (the PSDU length for non-HT and
HT, APEP_LENGTH for VHT), scrambler_seed (1..127, see tx_coding.scramble). psdu: the PSDU octets, each sent LSB
first (17.3.5.2); for VHT, vht_psdu_length(cfg) octets (the A-MPDU with the MAC's padding).

Scaling: every field is the 64-point inverse DFT of its tones times 64 / sqrt(N_tone) (the standard's
1 / sqrt(N_tone^Field) normalisation with one transmit chain, Tables 19-8 and 21-11), so each field has unit average
power: N_tone 12 for L-STF / HT-STF / VHT-STF, 52 for L-LTF, L-SIG, HT-SIG and VHT-SIG-A, 56 for HT-LTF / VHT-LTF,
VHT-SIG-B and the HT / VHT data; 52 for non-HT data. A 0.8 us cyclic prefix (16 samples) leads each symbol; the
L-LTF carries its 1.6 us GI2 (32 samples). The bit-level stages live in tx_coding.py and are re-exported here.
"""
from __future__ import annotations

import numpy as np

from .fixtures_references_wifi_tx_tx_coding import bcc_encode; from .fixtures_references_wifi_tx_tx_coding import interleave; from .fixtures_references_wifi_tx_tx_coding import ldpc_encode; from .fixtures_references_wifi_tx_tx_coding import ldpc_params; from .fixtures_references_wifi_tx_tx_coding import ldpc_tone_map; from .fixtures_references_wifi_tx_tx_coding import qam_map; from .fixtures_references_wifi_tx_tx_coding import scramble

__all__ = ["transmit", "lstf", "lltf", "lsig", "htsig", "vhtsiga", "vhtsigb", "htstf", "htltf", "vhtltf", "scramble",
           "bcc_encode", "ldpc_encode", "interleave", "qam_map", "pilots", "ofdm_symbol", "vht_psdu_length"]

NFFT, CP = 64, 16
SERVICE, TAIL = 16, 6
LEGACY_TONES = [k for k in range(-26, 27) if k]
HT_TONES = [k for k in range(-28, 29) if k]
PILOT_SC = (-21, -7, 7, 21)
# L-STF S_{-26,26} (17.3.3, Eq. 17-6) without its sqrt(13/6): the 12 non-zero tones (+-1 +-j) / sqrt(2)
_STF = {-24: 1, -20: -1, -16: 1, -12: -1, -8: -1, -4: 1, 4: -1, 8: -1, 12: 1, 16: 1, 20: 1, 24: 1}
STF = {k: s * (1 + 1j) / np.sqrt(2) for k, s in _STF.items()}
# L-LTF L_{-26,26} (Eq. 17-8), DC excluded
LLTF_SEQ = [1, 1, -1, -1, 1, 1, -1, 1, -1, 1, 1, 1, 1, 1, 1, -1, -1, 1, 1, -1, 1, -1, 1, 1, 1, 1,
            1, -1, -1, 1, 1, -1, 1, -1, 1, -1, -1, -1, -1, -1, 1, 1, -1, -1, 1, -1, 1, -1, 1, 1, 1, 1]
LTF = dict(zip(LEGACY_TONES, LLTF_SEQ))
# HT-LTF / VHT-LTF at 20 MHz (Eq. 19-23, 21-35): {1, 1, L_{-26,26}, -1, -1}
HTLTF = {**LTF, -28: 1, -27: 1, 27: -1, 28: -1}
# non-HT MCS (Table 17-4 order) -> (Mb/s, RATE R1..R4, N_BPSC, code rate)
NONHT = {0: (6, (1, 1, 0, 1), 1, (1, 2)), 1: (9, (1, 1, 1, 1), 1, (3, 4)), 2: (12, (0, 1, 0, 1), 2, (1, 2)),
         3: (18, (0, 1, 1, 1), 2, (3, 4)), 4: (24, (1, 0, 0, 1), 4, (1, 2)), 5: (36, (1, 0, 1, 1), 4, (3, 4)),
         6: (48, (0, 0, 0, 1), 6, (2, 3)), 7: (54, (0, 0, 1, 1), 6, (3, 4))}
# HT MCS 0-7 (Table 19-27) and VHT MCS 0-8 (Table 21-30) at 1 SS: (N_BPSCS, code rate)
HTVHT = {0: (1, (1, 2)), 1: (2, (1, 2)), 2: (2, (3, 4)), 3: (4, (1, 2)), 4: (4, (3, 4)), 5: (6, (2, 3)),
         6: (6, (3, 4)), 7: (6, (5, 6)), 8: (8, (3, 4))}
PSI = (1, 1, 1, -1)                                     # the 20 MHz 1 SS pilot pattern Psi (Table 19-19, 21-...)
# HT-SIG / VHT-SIG CRC (19.3.9.4.4): x^8 + x^2 + x + 1, register all ones, output complemented, c7 first


def _uint(v: int, n: int) -> list[int]:
    """n bits of v, LSB first (the transmit order of every SIG subfield)."""
    return [(v >> i) & 1 for i in range(n)]


def crc8(bits) -> list[int]:
    """The SIG CRC over the bits in transmit order, bit-serial as the standard draws it; the 8 check bits c7 first."""
    r = 0xFF
    for b in bits:
        fb = ((r >> 7) & 1) ^ int(b)
        r = (r << 1) & 0xFF
        if fb:
            r ^= 0x07
    r ^= 0xFF
    return [(r >> (7 - i)) & 1 for i in range(8)]


# ---- OFDM ----------------------------------------------------------------------------------------------------------


def _ifft(tones: dict, ntone: int) -> np.ndarray:
    grid = np.zeros(NFFT, complex)
    for k, v in tones.items():
        grid[k % NFFT] = v
    return np.fft.ifft(grid) * NFFT / np.sqrt(ntone)


def ofdm_symbol(tones: dict, ntone: int) -> np.ndarray:
    """One 4 us symbol: {subcarrier k: value} -> 16-sample cyclic prefix + 64 samples, scaled by 64 / sqrt(ntone)."""
    x = _ifft(tones, ntone)
    return np.concatenate([x[-CP:], x])


def pilot_polarity(n: int) -> list[int]:
    """p_0 .. p_{n-1} (17.3.5.10, Eq. 17-25): the scrambler's sequence from the all-ones state, 0 -> +1, 1 -> -1,
    cyclic with period 127."""
    seq = scramble([0] * 127, 0x7F)
    return [1 - 2 * seq[i % 127] for i in range(n)]


def pilots(kind: str, z: int, n: int) -> list[list[float]]:
    """The four pilot values (at -21, -7, 7, 21) of n symbols. 'legacy' (17.3.5.10): {1, 1, 1, -1} p_{z+k}, z 0 the
    L-SIG, 1 the non-HT data and HT-SIG / VHT-SIG-A. 'ht' (19.3.11.10, 21.3.10.10, 1 SS 20 MHz): pilot m of symbol k
    is Psi_{(k + m) mod 4} p_{k+z}, z 3 the HT data and VHT-SIG-B, 4 the VHT data."""
    pol = pilot_polarity(z + n)
    if kind == "legacy":
        return [[v * pol[z + k] for v in (1, 1, 1, -1)] for k in range(n)]
    return [[PSI[(k + m) % 4] * pol[z + k] for m in range(4)] for k in range(n)]


def _data_symbols(syms: np.ndarray, tone_set: list[int], pil: list, ntone: int, rotate=None) -> np.ndarray:
    """The constellation points in data-tone order (ascending subcarrier, pilots and DC skipped), N_SD a symbol,
    with their pilots; `rotate[k]` multiplies symbol k's data tones by j (QBPSK, 19.3.9.4.3)."""
    data_sc = [k for k in tone_set if k not in PILOT_SC]
    nsd, out = len(data_sc), []
    for n in range(syms.size // nsd):
        d = syms[n * nsd:(n + 1) * nsd] * (1j if rotate and rotate[n] else 1)
        tones = dict(zip(data_sc, d))
        tones.update(zip(PILOT_SC, pil[n]))
        out.append(ofdm_symbol(tones, ntone))
    return np.concatenate(out) if out else np.zeros(0, complex)


def _sig_field(bits, nsym: int, tone_set, pil, ntone, rotate=None) -> np.ndarray:
    """A BPSK rate-1/2 BCC field (L-SIG, HT-SIG, VHT-SIG-A, VHT-SIG-B): encode, interleave per symbol, map."""
    ncbps = 2 * len(bits) // nsym
    coded = interleave(bcc_encode(bits, (1, 2)), 1, ncbps, 16 if ncbps == 48 else 13)
    return _data_symbols(qam_map(coded, 1), tone_set, pil, ntone, rotate)


# ---- the fields ----------------------------------------------------------------------------------------------------


def lstf() -> np.ndarray:
    """L-STF (17.3.3): 8 us = 160 samples of the 0.8 us-periodic waveform, 12 tones."""
    x = _ifft(STF, 12)
    return x[np.arange(160) % NFFT]


def lltf() -> np.ndarray:
    """L-LTF (17.3.3): GI2 (32 samples) and two 64-sample symbols, 52 tones."""
    x = _ifft(LTF, 52)
    return np.concatenate([x[32:], x, x])


def lsig(rate: tuple[int, ...], length: int) -> np.ndarray:
    """L-SIG (17.3.4): RATE R1-R4, reserved 0, LENGTH (12 bits, LSB first), even parity over bits 0-16, tail 6;
    BPSK rate 1/2, not scrambled, pilots p_0."""
    bits = list(rate) + [0] + _uint(length, 12)
    bits += [sum(bits) % 2] + [0] * TAIL
    return _sig_field(bits, 1, LEGACY_TONES, pilots("legacy", 0, 1), 52)


def htsig(cfg: dict, length: int) -> np.ndarray:
    """HT-SIG (19.3.9.4.3): HT-SIG1 MCS 7, CBW 20/40 0, HT length 16; HT-SIG2 smoothing 1, not sounding 1,
    reserved 1, aggregation 0, STBC 00, FEC coding (1 LDPC), short GI 0, Ness 00, CRC-8 over bits 0-33, tail 6;
    two QBPSK symbols, pilots p_1, p_2."""
    bits = _uint(cfg["mcs"], 7) + [0] + _uint(length, 16)
    bits += [1, 1, 1, 0, 0, 0, int(cfg["coding"] == "LDPC"), 0, 0, 0]
    bits += crc8(bits) + [0] * TAIL
    return _sig_field(bits, 2, LEGACY_TONES, pilots("legacy", 1, 2), 52, rotate=(True, True))


def vhtsiga(cfg: dict, ldpc_extra: int) -> np.ndarray:
    """VHT-SIG-A (21.3.8.3.3), SU: A1 BW 00 (20 MHz), reserved 1, STBC 0, group ID 63, NSTS-1 000, partial AID 0
    (9 bits), TXOP_PS_NOT_ALLOWED 0, reserved 1; A2 short GI 0, short GI N_SYM disambiguation 0, coding (1 LDPC),
    LDPC extra OFDM symbol, MCS 4, beamformed 0, reserved 1, CRC-8 over bits 0-33, tail 6. Symbol 1 BPSK,
    symbol 2 QBPSK, pilots p_1, p_2."""
    bits = [0, 0, 1, 0] + _uint(63, 6) + [0, 0, 0] + [0] * 9 + [0, 1]
    bits += [0, 0, int(cfg["coding"] == "LDPC"), ldpc_extra] + _uint(cfg["mcs"], 4) + [0, 1]
    bits += crc8(bits) + [0] * TAIL
    return _sig_field(bits, 2, LEGACY_TONES, pilots("legacy", 1, 2), 52, rotate=(False, True))


def vhtsigb_bits(apep_length: int) -> list[int]:
    """VHT-SIG-B at 20 MHz SU (21.3.8.3.6): VHT-SIG-B Length = ceil(APEP_LENGTH / 4) (17 bits), reserved 111."""
    return _uint(-(-apep_length // 4), 17) + [1, 1, 1]


def vhtsigb(cfg: dict) -> np.ndarray:
    """VHT-SIG-B: its 20 bits and tail 6, BPSK rate 1/2 on 52 data tones (N_COL 13 interleaver), pilots z 3."""
    bits = vhtsigb_bits(cfg["length"]) + [0] * TAIL
    return _sig_field(bits, 1, HT_TONES, pilots("ht", 3, 1), 56)


def htstf() -> np.ndarray:
    """HT-STF / VHT-STF at 20 MHz (19.3.9.4.5, 21.3.8.3.4): the L-STF tones, 4 us, N_tone 12."""
    return ofdm_symbol(STF, 12)


def htltf() -> np.ndarray:
    """HT-LTF (19.3.9.4.6), 1 SS: one symbol of HTLTF_{-28,28}, P_HTLTF 1, N_tone 56."""
    return ofdm_symbol(HTLTF, 56)


vhtltf = htltf                                           # VHT-LTF at 20 MHz, 1 SS (21.3.8.3.5): the same sequence


# ---- the data field ------------------------------------------------------------------------------------------------


def _octet_bits(psdu: bytes) -> list[int]:
    return [(b >> i) & 1 for b in psdu for i in range(8)]


def _geometry(cfg: dict) -> tuple[int, tuple[int, int], int, int]:
    """(N_BPSC, code rate, N_CBPS, N_DBPS)."""
    if cfg["format"] == "Non-HT":
        _, _, nbpsc, rate = NONHT[cfg["mcs"]]
        ncbps = 48 * nbpsc
    else:
        nbpsc, rate = HTVHT[cfg["mcs"]]
        ncbps = 52 * nbpsc
    return nbpsc, rate, ncbps, ncbps * rate[0] // rate[1]


def vht_psdu_length(cfg: dict) -> int:
    """PSDU_LENGTH from APEP_LENGTH (21.4.3, m_STBC 1, N_ES 1): BCC N_SYM = ceil((8 APEP + 16 + 6) / N_DBPS),
    PSDU_LENGTH = floor((N_SYM N_DBPS - 22) / 8); LDPC N_SYM_init = ceil((8 APEP + 16) / N_DBPS),
    PSDU_LENGTH = floor((N_SYM_init N_DBPS - 16) / 8)."""
    _, _, _, ndbps = _geometry(cfg)
    tail = TAIL if cfg["coding"] == "BCC" else 0
    nsym = -(-(8 * cfg["length"] + SERVICE + tail) // ndbps)
    return (nsym * ndbps - SERVICE - tail) // 8


def _bcc_data(payload: list[int], ndbps: int, seed: int, tail_last: bool) -> tuple[list[int], int]:
    """SERVICE + PSDU (in `payload`), the tail and the pad to whole symbols, scrambled, the six tail bits then
    reset to zero (17.3.5.3): non-HT and HT put the tail after the PSDU (pad last), VHT at the end (21.3.10.4)."""
    nsym = -(-(len(payload) + TAIL) // ndbps)
    npad = nsym * ndbps - len(payload) - TAIL
    bits = payload + ([0] * npad + [0] * TAIL if tail_last else [0] * TAIL + [0] * npad)
    s = scramble(bits, seed)
    at = len(s) - TAIL if tail_last else len(payload)
    s[at:at + TAIL] = [0] * TAIL
    return s, nsym


def _l_length(nsym_after: int, preamble_us: int) -> int:
    """L-SIG LENGTH of an HT-MF / VHT PPDU (19.3.9.3.5 Eq. 19-..., 21.3.8.2.4): ceil((TXTIME - 20) / 4) 3 - 3."""
    txtime = preamble_us + 4 * nsym_after
    return -(-(txtime - 20) // 4) * 3 - 3


def transmit(cfg: dict, psdu: bytes) -> np.ndarray:
    """The PPDU of `psdu` under `cfg` (module docstring): complex128 at 20 MS/s, each field at unit average power."""
    fmt, seed = cfg["format"], cfg["scrambler_seed"]
    nbpsc, rate, ncbps, ndbps = _geometry(cfg)
    ldpc = cfg["coding"] == "LDPC"
    head = [lstf(), lltf()]
    if fmt == "Non-HT":
        assert not ldpc and len(psdu) == cfg["length"]
        mbps, rbits, _, _ = NONHT[cfg["mcs"]]
        bits, nsym = _bcc_data([0] * SERVICE + _octet_bits(psdu), ndbps, seed, False)
        coded = interleave(bcc_encode(bits, rate), nbpsc, ncbps, 16)
        data = _data_symbols(qam_map(coded, nbpsc), LEGACY_TONES, pilots("legacy", 1, nsym), 52)
        return np.concatenate(head + [lsig(rbits, len(psdu)), data])
    if fmt == "HT-MF":
        assert len(psdu) == cfg["length"]
        payload = [0] * SERVICE + _octet_bits(psdu)
        extra = 0
    else:
        assert len(psdu) == vht_psdu_length(cfg)
        service = [0] * 8 + crc8(vhtsigb_bits(cfg["length"]))
        payload = service + _octet_bits(psdu)
    if ldpc:
        if fmt == "VHT":                                  # 21.3.10.5.4: N_pld = N_SYM_init N_DBPS, PHY pad to it
            payload += [0] * (-(-len(payload) // ndbps) * ndbps - len(payload))
        par = ldpc_params(len(payload), ncbps, rate)
        coded = ldpc_encode(scramble(payload, seed), {"params": par, "rate": rate})
        nsym, extra = par["nsym"], par["extra"]
        syms = qam_map(coded, nbpsc)
        if fmt == "VHT":
            syms = ldpc_tone_map(syms)
    else:
        bits, nsym = _bcc_data(payload, ndbps, seed, fmt == "VHT")
        syms = qam_map(interleave(bcc_encode(bits, rate), nbpsc, ncbps, 13), nbpsc)
        extra = 0
    data = _data_symbols(syms, HT_TONES, pilots("ht", 3 if fmt == "HT-MF" else 4, nsym), 56)
    if fmt == "HT-MF":
        pre = [htsig(cfg, len(psdu)), htstf(), htltf()]
        lsig_len = _l_length(nsym, 36)               # L-STF 8, L-LTF 8, L-SIG 4, HT-SIG 8, HT-STF 4, HT-LTF 4
    else:
        pre = [vhtsiga(cfg, extra), htstf(), vhtltf(), vhtsigb(cfg)]
        lsig_len = _l_length(nsym, 40)               # 20, VHT-SIG-A 8, VHT-STF 4, VHT-LTF 4, VHT-SIG-B 4
    return np.concatenate(head + [lsig(NONHT[0][1], lsig_len)] + pre + [data])

