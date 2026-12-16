# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""CCMP (AES-128 in CCM mode, 8-octet MIC) protection of a data MPDU, with the 8-octet CCMP header that carries the
48-bit packet number (PN) and the key ID.

The AES-CCM itself comes from the optional ``cryptography`` package (``pip install algosilicon-radio-lab[crypto]``);
without it ``AVAILABLE`` is False and ``encrypt``/``decrypt`` raise ``Unavailable`` saying so. Everything here other
than the AES-CCM call (the AAD, the nonce, the header) is this module's own and is checked against the CCMP test
vector of the standard's annex (tests/test_mac80211.py).

AAD: Frame Control with Retry, Power Management and More Data masked to 0, the subtype's bits 4-6 masked for a data
frame, Protected kept 1 (and +HTC/Order masked for QoS data); Addresses 1-3; Sequence Control with the sequence
number masked to 0; Address 4 when present; QoS Control's TID alone when present.
Nonce: the priority octet (the TID, or 0) | Address 2 | PN5 .. PN0.
CCMP header: PN0 | PN1 | 0 | ExtIV (bit 5) and Key ID (bits 6-7) | PN2 | PN3 | PN4 | PN5.
"""
from __future__ import annotations

from . import frames as F

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESCCM
    AVAILABLE = True
except ImportError:                       # the optional dependency is absent: say so when encryption is asked for
    AESCCM, AVAILABLE = None, False

NOTE = "CCMP needs the optional 'cryptography' package (pip install algosilicon-radio-lab[crypto])"
MIC_LEN, HDR_LEN = 8, 8


class Unavailable(RuntimeError):
    pass


def _need():
    if not AVAILABLE:
        raise Unavailable(NOTE)


def ccmp_header(pn: int, key_id: int = 0) -> bytes:
    p = pn.to_bytes(6, "little")
    return bytes([p[0], p[1], 0, 0x20 | (key_id & 3) << 6, p[2], p[3], p[4], p[5]])


def _split(mpdu: bytes) -> tuple[bytes, dict]:
    """(the MAC header, the parse) of an MPDU without its FCS."""
    p = F.parse(mpdu + F.fcs(mpdu))
    if not p["ok"] or p["type"] != 2:
        raise ValueError(f"CCMP protects a data frame: {p['reason'] or 'not a data frame'}")
    return mpdu[:p["header_length"]], p


def aad_nonce(header: bytes, p: dict, pn: int) -> tuple[bytes, bytes]:
    fc = int.from_bytes(header[0:2], "little")
    fc &= ~((1 << 11) | (1 << 12) | (1 << 13))            # Retry, Power Management, More Data
    fc &= ~(0x70 << 0) if p["type"] == 2 else 0xFFFF       # subtype bits 4-6 of a data frame
    fc |= 1 << 14                                          # Protected
    qos = bool(p["subtype"] & 8)
    if qos:
        fc &= ~(1 << 15)
    aad = fc.to_bytes(2, "little") + header[4:22] + (int.from_bytes(header[22:24], "little") & 0xF).to_bytes(2, "little")
    off = 24
    if p["to_ds"] and p["from_ds"]:
        aad += header[24:30]
        off = 30
    prio = 0
    if qos:
        prio = header[off] & 0xF
        aad += bytes([prio, 0])
    nonce = bytes([prio]) + header[10:16] + pn.to_bytes(6, "big")
    return aad, nonce


def encrypt(mpdu: bytes, tk: bytes, pn: int, key_id: int = 0) -> bytes:
    """The protected MPDU (with a new FCS) of a plaintext data MPDU given without its FCS; Protected is set."""
    _need()
    header, p = _split(mpdu)
    header = (int.from_bytes(header[0:2], "little") | 1 << 14).to_bytes(2, "little") + header[2:]
    aad, nonce = aad_nonce(header, p, pn)
    ct = AESCCM(tk, tag_length=MIC_LEN).encrypt(nonce, mpdu[len(header):], aad)
    body = header + ccmp_header(pn, key_id) + ct
    return body + F.fcs(body)


def decrypt(mpdu: bytes, tk: bytes) -> tuple[bytes, int]:
    """(the plaintext body, the PN) of a protected MPDU with its FCS; ValueError when the MIC fails."""
    _need()
    p = F.parse(mpdu)
    if not p["ok"] or not p["protected"]:
        raise ValueError(p["reason"] or "the frame is not protected")
    hl, body = p["header_length"], p["body"]
    hdr = body[:HDR_LEN]
    if not hdr[3] & 0x20:
        raise ValueError("the CCMP header's ExtIV bit is 0")
    pn = int.from_bytes(bytes([hdr[0], hdr[1], hdr[4], hdr[5], hdr[6], hdr[7]]), "little")
    aad, nonce = aad_nonce(mpdu[:hl], p, pn)
    try:
        return AESCCM(tk, tag_length=MIC_LEN).decrypt(nonce, body[HDR_LEN:], aad), pn
    except Exception as e:                     # cryptography's InvalidTag
        raise ValueError("CCMP MIC mismatch") from e
