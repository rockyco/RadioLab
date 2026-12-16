# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The TX configuration grid (the Wi-Fi RX lane's generate.m grid): CBW20, 1 SS, long GI, scrambler seed 93;
non-HT MCS 0-7 BCC, HT-MF MCS 0-7 BCC and LDPC, VHT MCS 0-8 BCC and LDPC; lengths 100 and 1000 octets (the PSDU
length for non-HT and HT-MF, APEP_LENGTH for VHT). 84 configurations."""
from __future__ import annotations

import zlib

import numpy as np

from .tx_model import vht_psdu_length

FORMATS = (("Non-HT", range(8), ("BCC",)), ("HT-MF", range(8), ("BCC", "LDPC")), ("VHT", range(9), ("BCC", "LDPC")))
LENGTHS = (100, 1000)
SCRAMBLER_SEED = 93

GRID: list[dict] = [{"format": fmt, "mcs": m, "coding": cod, "length": n, "scrambler_seed": SCRAMBLER_SEED}
                    for fmt, mcs, codings in FORMATS for cod in codings for m in mcs for n in LENGTHS]


def psdu_seed(cfg: dict) -> int:
    """The seed names the configuration (generate.m's rule), not its position in the grid:
    10000 + 1000 f + 100 [LDPC] + 10 MCS + [length > 100], f 1 non-HT, 2 HT-MF, 3 VHT."""
    f = 1 + [x[0] for x in FORMATS].index(cfg["format"])
    return 10000 + 1000 * f + 100 * (cfg["coding"] == "LDPC") + 10 * cfg["mcs"] + (cfg["length"] > 100)


def psdu_length(cfg: dict) -> int:
    """Octets in the PSDU: the length for non-HT and HT-MF; for VHT the PSDU_LENGTH its APEP_LENGTH implies."""
    return vht_psdu_length(cfg) if cfg["format"] == "VHT" else cfg["length"]


def psdu_for(cfg: dict) -> bytes:
    """Deterministic PSDU octets (numpy's PCG64 from psdu_seed: uniform random bits, packed LSB first)."""
    bits = np.random.default_rng(psdu_seed(cfg)).integers(0, 2, 8 * psdu_length(cfg), dtype=np.uint8)
    return np.packbits(bits, bitorder="little").tobytes()


def mpdu_for(cfg: dict) -> bytes:
    """psdu_for(cfg) with its last 4 octets replaced by the 802.11 FCS (9.2.4.8: CRC-32 over the preceding octets,
    sent least significant octet first), so a receiver's FCS check passes. The cross-validation keeps psdu_for."""
    body = psdu_for(cfg)[:-4]
    return body + zlib.crc32(body).to_bytes(4, "little")
