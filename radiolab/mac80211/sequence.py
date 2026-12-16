# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Sequence-number machinery of the 802.11 MAC: fragmentation and defragmentation, duplicate detection, the receive
reordering buffer of a Block Ack agreement and the Block Ack scoreboard (compressed bitmap).

Sequence numbers count modulo 4096. Fragments of one MSDU share its sequence number, number 0, 1, ... in the
fragment number, and every fragment but the last has More Fragments set; all fragments but the last are of equal
length, an even number of octets, so that no MPDU exceeds the fragmentation threshold.
"""
from __future__ import annotations

from . import frames as F

MOD = 4096


def sn_add(a: int, b: int) -> int:
    return (a + b) % MOD


def sn_diff(a: int, b: int) -> int:
    """(a - b) modulo 4096."""
    return (a - b) % MOD


# -- fragmentation -----------------------------------------------------------------------------------------------------
def fragment_size(threshold: int, header_len: int) -> int:
    """Body octets of every fragment but the last, for MPDUs of at most ``threshold`` octets (header + body + FCS):
    the even MPDU length not above the threshold, less its header and FCS."""
    n = (threshold & ~1) - header_len - F.FCS_LEN
    if n <= 0:
        raise ValueError(f"a fragmentation threshold of {threshold} octets leaves no body after a {header_len}-octet "
                         "header and the FCS")
    return n


def fragment(msdu: bytes, threshold: int, *, seq: int, retry: int = 0, **header) -> list[bytes]:
    """The MPDUs of one MSDU under ``threshold``: one MPDU when it fits, else fragments numbered 0, 1, ... with More
    Fragments on all but the last. ``header`` is build_data's address, DS and QoS arguments."""
    hl = F.header_len(header.get("to_ds", 0), header.get("from_ds", 0), header.get("qos") is not None)
    if hl + len(msdu) + F.FCS_LEN <= threshold:
        return [F.build_data(msdu, seq=seq, frag=0, retry=retry, **header)]
    n = fragment_size(threshold, hl)
    parts = [msdu[i:i + n] for i in range(0, len(msdu), n)]
    if len(parts) > 16:
        raise ValueError(f"{len(parts)} fragments; the fragment number holds 16")
    return [F.build_data(p, seq=seq, frag=k, more_frag=int(k < len(parts) - 1), retry=retry, **header)
            for k, p in enumerate(parts)]


def _key(p: dict) -> tuple:
    """A receiver's per-transmitter context: Address 2 and, for a QoS data frame, its TID."""
    return p.get("addr2"), p.get("tid") if p.get("subtype", 0) & 8 else None


class Defragmenter:
    """Rebuilds MSDUs from parsed data MPDUs (frames.parse). ``add`` returns (msdu, None) when this MPDU completes an
    MSDU, (None, None) while fragments are held and (None, reason) for an MPDU it cannot use. A fragment that does not
    follow the held ones (another sequence number, a gap in the fragment numbers) drops the partial MSDU."""

    def __init__(self) -> None:
        self.held: dict[tuple, dict] = {}
        self.dropped: list[str] = []

    def add(self, p: dict) -> tuple[bytes | None, str | None]:
        k = _key(p)
        seq, frag, more = p["seq"], p["frag"], p["more_frag"]
        cur = self.held.get(k)
        if cur is not None and (cur["seq"] != seq or cur["next"] != frag):
            self.dropped.append(f"MSDU {cur['seq']}: fragment {cur['next']} never arrived")
            del self.held[k]
            cur = None
        if cur is None:
            if frag != 0:
                return None, f"fragment {frag} of MSDU {seq} without fragment 0"
            if not more:
                return p["body"], None
            self.held[k] = {"seq": seq, "next": 1, "parts": [p["body"]]}
            return None, None
        cur["parts"].append(p["body"])
        cur["next"] += 1
        if more:
            return None, None
        del self.held[k]
        return b"".join(cur["parts"]), None


class DuplicateFilter:
    """The receiver's duplicate cache: a frame with Retry set that repeats the <Address 2, sequence number, fragment
    number> last seen from that transmitter (per TID for QoS data) is a duplicate."""

    def __init__(self) -> None:
        self.cache: dict[tuple, tuple[int, int]] = {}

    def is_duplicate(self, p: dict) -> bool:
        k, sf = _key(p), (p["seq"], p["frag"])
        dup = bool(p.get("retry")) and self.cache.get(k) == sf
        self.cache[k] = sf
        return dup


class ReorderBuffer:
    """The recipient's receive reordering buffer of one Block Ack agreement (window ``size``, start ``WinStartB``).

    ``receive(sn, item)`` and ``bar(ssn)`` return the items released to the next layer, in sequence-number order;
    an MPDU older than the window is discarded (``discarded``), one beyond it moves the window and releases what falls
    out of it, gaps included."""

    def __init__(self, win_start: int = 0, size: int = 64) -> None:
        self.win_start, self.size = win_start % MOD, size
        self.buf: dict[int, object] = {}
        self.discarded: list[int] = []

    @property
    def win_end(self) -> int:
        return sn_add(self.win_start, self.size - 1)

    def _release_in_order(self) -> list:
        out = []
        while self.win_start in self.buf:
            out.append(self.buf.pop(self.win_start))
            self.win_start = sn_add(self.win_start, 1)
        return out

    def _flush_below(self, new_start: int) -> list:
        out = []
        while self.win_start != new_start:
            if self.win_start in self.buf:
                out.append(self.buf.pop(self.win_start))
            self.win_start = sn_add(self.win_start, 1)
        return out

    def receive(self, sn: int, item=None) -> list:
        d = sn_diff(sn, self.win_start)
        if d < self.size:                                  # inside the window
            if sn not in self.buf:
                self.buf[sn] = item if item is not None else sn
            return self._release_in_order()
        if d < MOD // 2:                                   # beyond the window: it ends at sn now
            out = self._flush_below(sn_add(sn, MOD - self.size + 1))
            self.buf[sn] = item if item is not None else sn
            return out + self._release_in_order()
        self.discarded.append(sn)                          # older than the window
        return []

    def bar(self, ssn: int) -> list:
        """A BlockAckReq's Starting Sequence Number: release everything before it, then what is in order from it."""
        if sn_diff(ssn, self.win_start) < MOD // 2:
            return self._flush_below(ssn) + self._release_in_order()
        return []


class Scoreboard:
    """The recipient's Block Ack record: which sequence numbers arrived, answered as the compressed bitmap of a
    BlockAck starting at ``ssn`` (bit i: sequence number ssn + i)."""

    def __init__(self) -> None:
        self.got: set[int] = set()

    def receive(self, sn: int) -> None:
        self.got.add(sn % MOD)

    def bitmap(self, ssn: int, bits: int = 64) -> int:
        return sum(1 << i for i in range(bits) if sn_add(ssn, i) in self.got)


def acknowledged(bitmap: int, ssn: int, sent: list[int]) -> dict[int, bool]:
    """The originator's reading of a BlockAck: each sequence number it sent, acknowledged or not."""
    return {sn: sn_diff(sn, ssn) < 64 and bool(bitmap >> sn_diff(sn, ssn) & 1) for sn in sent}
