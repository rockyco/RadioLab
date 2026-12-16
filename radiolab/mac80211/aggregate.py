# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Aggregation: the A-MSDU (MSDUs in one frame body) and the A-MPDU (MPDUs in one PSDU, each after a delimiter).

A-MSDU subframe: DA (6) | SA (6) | Length (2, big-endian, as in IEEE 802.3) | MSDU | padding to a multiple of 4 octets,
except after the last subframe.

A-MPDU subframe: delimiter (4) | MPDU | padding to a multiple of 4 octets. The delimiter's 16 first bits are EOF (B0,
VHT only; reserved 0 in HT), reserved (B1), MPDU Length (B2-B15: in HT the 12-bit length in B4-B15 with B2-B3 0; in
VHT B2-B3 are the two high bits of a 14-bit length), then a CRC-8 over those 16 bits (x^8 + x^2 + x + 1, register
preset to ones, the remainder complemented and sent high bit first) and the signature 0x4E. A VHT PSDU is always an
A-MPDU (one MPDU: a single MPDU with EOF set) filled to the PSDU length with EOF padding delimiters (EOF 1, length 0)
and up to 3 zero octets.

A receiver walks the delimiters; one that fails its CRC or signature is skipped by searching the following 4-octet
boundaries for the next valid delimiter.
"""
from __future__ import annotations

from . import frames as F

SIGNATURE = 0x4E
DELIM_LEN = 4


def crc8(bits: list[int]) -> int:
    """The delimiter CRC of ``bits`` (in transmit order), as the octet placed in B16-B23."""
    reg = 0xFF
    for b in bits:
        fb = ((reg >> 7) & 1) ^ b
        reg = (reg << 1) & 0xFF
        if fb:
            reg ^= 0x07
    out = ~reg & 0xFF                                  # c7 .. c0, c7 sent first: it is the octet's bit 0
    return int(f"{out:08b}"[::-1], 2)


def _bits16(v: int) -> list[int]:
    return [(v >> i) & 1 for i in range(16)]


def delimiter(length: int, eof: bool = False, vht: bool = False) -> bytes:
    if length >= (1 << (14 if vht else 12)):
        raise ValueError(f"an MPDU of {length} octets does not fit the {'VHT' if vht else 'HT'} delimiter")
    if eof and not vht:
        raise ValueError("EOF is a VHT delimiter field")
    w = int(bool(eof)) | ((length >> 12) & 3) << 2 | (length & 0xFFF) << 4
    return w.to_bytes(2, "little") + bytes([crc8(_bits16(w)), SIGNATURE])


def parse_delimiter(d: bytes, vht: bool = True) -> dict:
    w = int.from_bytes(d[0:2], "little")
    out = {"eof": w & 1 if vht else 0, "length": (w >> 4) | (((w >> 2) & 3) << 12 if vht else 0),
           "crc": d[2], "signature": d[3]}
    out["valid"] = d[3] == SIGNATURE and crc8(_bits16(w)) == d[2]
    return out


def _pad4(n: int) -> int:
    return -n % 4


# -- A-MSDU ------------------------------------------------------------------------------------------------------------
def amsdu(subframes: list[tuple]) -> bytes:
    """The A-MSDU of [(DA, SA, MSDU), ...]."""
    out = b""
    for k, (da, sa, msdu) in enumerate(subframes):
        sub = F.addr(da) + F.addr(sa) + len(msdu).to_bytes(2, "big") + msdu
        out += sub + (bytes(_pad4(len(sub))) if k < len(subframes) - 1 else b"")
    return out


def parse_amsdu(body: bytes) -> dict:
    """{"ok", "reason", "subframes": [{"da", "sa", "length", "msdu", "offset"}]}."""
    out, pos = {"ok": False, "reason": None, "subframes": []}, 0
    while pos < len(body):
        if len(body) - pos < 14:
            out["reason"] = f"{len(body) - pos} octets left at {pos}, too short for a subframe header"
            return out
        n = int.from_bytes(body[pos + 12:pos + 14], "big")
        if pos + 14 + n > len(body):
            out["reason"] = f"subframe at {pos} says {n} octets; {len(body) - pos - 14} remain"
            return out
        out["subframes"].append({"da": F.show(body[pos:pos + 6]), "sa": F.show(body[pos + 6:pos + 12]), "length": n,
                                 "msdu": body[pos + 14:pos + 14 + n], "offset": pos})
        pos += 14 + n
        if pos < len(body):
            pos += _pad4(14 + n)
    out["ok"] = True
    return out


# -- A-MPDU ------------------------------------------------------------------------------------------------------------
def ampdu(mpdus: list[bytes], vht: bool = False, psdu_length: int | None = None) -> tuple[bytes, int]:
    """(the A-MPDU, its length before EOF padding) of ``mpdus``. HT: every subframe but the last padded to 4 octets.
    VHT: every subframe padded, EOF set on a single MPDU, then EOF padding up to ``psdu_length`` when given."""
    out = b""
    single = vht and len(mpdus) == 1
    for k, m in enumerate(mpdus):
        sub = delimiter(len(m), eof=single, vht=vht) + m
        last = k == len(mpdus) - 1
        out += sub + (bytes(_pad4(len(sub))) if vht or not last else b"")
    pre = len(out)
    if psdu_length is not None:
        if not vht:
            raise ValueError("EOF padding is VHT's")
        if psdu_length < pre:
            raise ValueError(f"the A-MPDU is {pre} octets; the PSDU holds {psdu_length}")
        eofpad = delimiter(0, eof=True, vht=True)
        out += eofpad * ((psdu_length - pre) // 4) + bytes((psdu_length - pre) % 4)
    return out, pre


def deaggregate(psdu: bytes, vht: bool = False) -> dict:
    """The MPDUs of an A-MPDU as a receiver finds them: {"mpdus": [{"offset", "mpdu", "eof"}], "skipped": [offset of
    each invalid delimiter skipped], "padding": EOF padding delimiters seen, "reason": None or what ended the walk}."""
    out = {"mpdus": [], "skipped": [], "padding": 0, "reason": None}
    pos = 0
    while pos + DELIM_LEN <= len(psdu):
        d = parse_delimiter(psdu[pos:pos + DELIM_LEN], vht)
        if not d["valid"]:
            out["skipped"].append(pos)
            pos += 4
            continue
        n = d["length"]
        if n == 0:
            out["padding"] += 1
            pos += DELIM_LEN
            continue
        if pos + DELIM_LEN + n > len(psdu):
            out["reason"] = f"delimiter at {pos} says {n} octets; {len(psdu) - pos - DELIM_LEN} remain"
            out["skipped"].append(pos)
            pos += 4
            continue
        out["mpdus"].append({"offset": pos + DELIM_LEN, "mpdu": psdu[pos + DELIM_LEN:pos + DELIM_LEN + n],
                             "eof": d["eof"]})
        pos += DELIM_LEN + n + _pad4(DELIM_LEN + n)
    return out
