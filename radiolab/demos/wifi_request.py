# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The input words of one hosted Wi-Fi RX request: the ONE recipe the client and the gateway share.

A request is ``{case, packets, snr_db, cfo_hz, seed}``: ``case`` names a ``GRID`` configuration by
:func:`case_id`; packet ``i`` is ``transmit(cfg, payload(cfg, seed + i))`` (its own random MPDU, as a real
link sends new data every packet) through the math channel at ``snr_db``/``cfo_hz`` with seed ``seed + i`` and,
when the request carries ``delay_spread_ns`` (optional, sent only when not 0), channel.py's multipath at that RMS
spread, quantised over its own span to 16-bit
I/Q and packed into uint32 words ``{Q16, I16}``. The stream the receiver is driven with is ``LEAD``
zero words, then each packet followed by ``GAP`` zero words, one word per ``CLK`` clocks.
``request_sha256`` is the sha256 of the packets' little-endian uint32 words, concatenated (no lead,
no gaps): the gateway reports the same digest as ``input_sha256``, so equal digests mean the hosted
receiver was driven with exactly the words computed here.
"""
from __future__ import annotations

import hashlib
import zlib

import numpy as np

from ..models.wifi import channel, configs, tx_model

LEAD, GAP, CLK = 512, 2048, 16


def case_id(cfg: dict) -> str:
    return f"{cfg['format'].replace('-', '').lower()}_{cfg['coding'].lower()}_mcs{cfg['mcs']}_l{cfg['length']}"


NOT_IN_CATALOGUE = "this setting is not in the RTL run's catalogue"


class NotInCatalogue(ValueError):
    """A request whose case is no GRID configuration: a stated refusal, never a crash of the stream."""


def case_cfg(case: str) -> dict:
    for c in configs.GRID:
        if case_id(c) == case:
            return c
    raise NotInCatalogue(NOT_IN_CATALOGUE)


def in_catalogue(cfg: dict) -> bool:
    """True when ``cfg`` (format, MCS, coding, length) is one of the GRID configurations a request can name."""
    return any(case_id(c) == case_id(cfg) for c in configs.GRID)


def layout(lengths) -> tuple[int, list[int]]:
    """(total words, each packet's first clock) of the stream LEAD + (packet + GAP) * n."""
    starts, at = [], LEAD
    for n in lengths:
        starts.append(at * CLK)
        at += n + GAP
    return at, starts


def payload(cfg: dict, seed: int) -> bytes:
    """A random MPDU for one packet: psdu_length(cfg) - 4 uniform random octets (PCG64 from the seed sequence
    [seed, 1], a stream apart from the channel's [seed]), then the 802.11 FCS (CRC-32, least significant octet
    first), so the receiver's FCS check can pass and the TX and RX bytes can be compared."""
    body = np.random.default_rng([int(seed), 1]).integers(0, 256, configs.psdu_length(cfg) - 4, dtype=np.uint8)
    return body.tobytes() + zlib.crc32(body.tobytes()).to_bytes(4, "little")


def request_payloads(req: dict) -> list[bytes]:
    """Each packet's MPDU, in order (packet i: seed + i)."""
    cfg = case_cfg(req["case"])
    return [payload(cfg, req["seed"] + i) for i in range(req["packets"])]


def request_sent(req: dict) -> list[np.ndarray]:
    """Each packet's transmitted samples (before the channel), in order."""
    cfg = case_cfg(req["case"])
    return [tx_model.transmit(cfg, mpdu) for mpdu in request_payloads(req)]


def packet_words(req: dict, i: int, sent: np.ndarray) -> np.ndarray:
    """Packet ``i``'s uint32 words: its transmitted samples through the request's channel, quantised."""
    return np.asarray(channel.words(channel.quantise(channel.apply(
        sent, snr_db=req["snr_db"], cfo_hz=req["cfo_hz"],
        delay_spread_ns=float(req.get("delay_spread_ns", 0.0)), seed=req["seed"] + i))), dtype="<u4")


def request_packets(req: dict) -> list[np.ndarray]:
    """Each packet's uint32 words, in order."""
    return [packet_words(req, i, x) for i, x in enumerate(request_sent(req))]


def stream(packets: list[np.ndarray]) -> np.ndarray:
    total, starts = layout([len(w) for w in packets])
    out = np.zeros(total, dtype="<u4")
    for w, s in zip(packets, starts):
        out[s // CLK: s // CLK + len(w)] = w
    return out


def request_words(req: dict) -> np.ndarray:
    """The whole stream the receiver is driven with (lead, packets, gaps), uint32."""
    return stream(request_packets(req))


def packets_sha256(packets: list[np.ndarray]) -> str:
    return hashlib.sha256(b"".join(np.asarray(w, "<u4").tobytes() for w in packets)).hexdigest()


def request_sha256(req: dict) -> str:
    return packets_sha256(request_packets(req))


def iq(words: np.ndarray) -> np.ndarray:
    """uint32 words back to complex samples at the int16 scale (I low half, Q high half)."""
    w = np.asarray(words, np.uint32)
    i = (w & 0xFFFF).astype(np.uint16).view(np.int16).astype(np.float64)
    q = (w >> 16).astype(np.uint16).view(np.int16).astype(np.float64)
    return i + 1j * q


def split_requests(req: dict, max_packets: int) -> list[dict]:
    """One scenario as consecutive requests of at most ``max_packets``; packet i overall keeps seed + i."""
    out, done = [], 0
    while done < req["packets"]:
        n = min(int(max_packets), req["packets"] - done)
        out.append({**req, "packets": n, "seed": req["seed"] + done})
        done += n
    return out
