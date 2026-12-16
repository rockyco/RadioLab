# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""What an MSDU carries: LLC/SNAP (AA AA 03, OUI 00 00 00, EtherType), and in it an IPv4 datagram with a UDP datagram.

These are the layers above the MAC (IETF RFC 1042 encapsulation, RFC 791 IPv4, RFC 768 UDP); all their fields are
big-endian, unlike the MAC's. Each parser returns its fields tagged with their layer and names a fault instead of
raising.
"""
from __future__ import annotations

import ipaddress

SNAP = bytes([0xAA, 0xAA, 0x03, 0x00, 0x00, 0x00])
ETH_IPV4 = 0x0800
UDP_PROTO = 17
IPV4_LEN, UDP_LEN, LLC_LEN = 20, 8, 8


def _f(fields, layer, name, value, off, n):
    fields.append({"name": name, "value": value, "layer": layer, "offset": off, "length": n, "clause": None})


def llc_snap(payload: bytes, ethertype: int = ETH_IPV4) -> bytes:
    return SNAP + ethertype.to_bytes(2, "big") + payload


def parse_llc(msdu: bytes, base: int = 0) -> dict:
    out = {"ok": False, "reason": None, "fields": [], "payload": b""}
    if len(msdu) < LLC_LEN:
        out["reason"] = f"{len(msdu)} octets, too short for LLC/SNAP"
        return out
    if msdu[:6] != SNAP:
        out["reason"] = f"LLC/SNAP header {msdu[:6].hex(' ')}, not {SNAP.hex(' ')}"
        return out
    out["ethertype"] = int.from_bytes(msdu[6:8], "big")
    _f(out["fields"], "LLC-SNAP", "llc_snap", SNAP.hex(" "), base, 6)
    _f(out["fields"], "LLC-SNAP", "ethertype", f"0x{out['ethertype']:04X}", base + 6, 2)
    out.update(ok=True, payload=msdu[8:])
    return out


def checksum(data: bytes) -> int:
    """The Internet checksum: the ones' complement of the ones' complement sum of 16-bit big-endian words."""
    if len(data) % 2:
        data += b"\x00"
    s = sum(int.from_bytes(data[i:i + 2], "big") for i in range(0, len(data), 2))
    while s >> 16:
        s = (s & 0xFFFF) + (s >> 16)
    return ~s & 0xFFFF


def _ip(a) -> bytes:
    return ipaddress.IPv4Address(a).packed


def udp(payload: bytes, src, dst, sport: int, dport: int) -> bytes:
    """A UDP datagram with its checksum over the IPv4 pseudo-header (a computed 0 is sent as 0xFFFF)."""
    n = UDP_LEN + len(payload)
    head = sport.to_bytes(2, "big") + dport.to_bytes(2, "big") + n.to_bytes(2, "big")
    pseudo = _ip(src) + _ip(dst) + bytes([0, UDP_PROTO]) + n.to_bytes(2, "big")
    c = checksum(pseudo + head + b"\x00\x00" + payload) or 0xFFFF
    return head + c.to_bytes(2, "big") + payload


def ipv4(payload: bytes, src, dst, ident: int, proto: int = UDP_PROTO, ttl: int = 64, dont_fragment: bool = True) -> bytes:
    """An IPv4 datagram (no options): version 4, IHL 5, the header checksum computed."""
    n = IPV4_LEN + len(payload)
    if n > 0xFFFF:
        raise ValueError(f"an IPv4 datagram of {n} octets")
    h = bytes([0x45, 0]) + n.to_bytes(2, "big") + (ident & 0xFFFF).to_bytes(2, "big") \
        + ((0x4000 if dont_fragment else 0)).to_bytes(2, "big") + bytes([ttl, proto]) + b"\x00\x00" + _ip(src) + _ip(dst)
    return h[:10] + checksum(h).to_bytes(2, "big") + h[12:] + payload


def parse_ipv4_udp(dgram: bytes, base: int = 0) -> dict:
    """The IPv4 header and its UDP datagram: fields (tagged IPv4 / UDP), ``payload`` the UDP payload; ``ok`` False and
    ``reason`` when a length, a checksum or the protocol is wrong."""
    out = {"ok": False, "reason": None, "fields": [], "payload": b""}
    f = out["fields"]
    if len(dgram) < IPV4_LEN:
        out["reason"] = f"{len(dgram)} octets, too short for an IPv4 header"
        return out
    ver, ihl = dgram[0] >> 4, (dgram[0] & 0xF) * 4
    total = int.from_bytes(dgram[2:4], "big")
    out.update(version=ver, ihl=ihl, total_length=total, ident=int.from_bytes(dgram[4:6], "big"), ttl=dgram[8],
               protocol=dgram[9], header_checksum=int.from_bytes(dgram[10:12], "big"),
               src=str(ipaddress.IPv4Address(dgram[12:16])), dst=str(ipaddress.IPv4Address(dgram[16:20])))
    for name, off, n in (("version_ihl", 0, 1), ("total_length", 2, 2), ("ident", 4, 2), ("ttl", 8, 1),
                         ("protocol", 9, 1), ("header_checksum", 10, 2), ("src", 12, 4), ("dst", 16, 4)):
        _f(f, "IPv4", name, out.get(name, f"{ver}/{ihl}"), base + off, n)
    if ver != 4 or ihl < IPV4_LEN or total > len(dgram) or total < ihl:
        out["reason"] = f"IPv4 version {ver}, header {ihl} octets, total length {total} of {len(dgram)}"
        return out
    if checksum(dgram[:ihl]) != 0:
        out["reason"] = "IPv4 header checksum mismatch"
        return out
    if out["protocol"] != UDP_PROTO:
        out["reason"] = f"IPv4 protocol {out['protocol']}, not UDP"
        return out
    u = dgram[ihl:total]
    if len(u) < UDP_LEN:
        out["reason"] = "too short for a UDP header"
        return out
    sport, dport, n, c = (int.from_bytes(u[i:i + 2], "big") for i in (0, 2, 4, 6))
    out.update(sport=sport, dport=dport, udp_length=n, udp_checksum=c)
    for name, off in (("sport", 0), ("dport", 2), ("udp_length", 4), ("udp_checksum", 6)):
        _f(f, "UDP", name, out[name], base + ihl + off, 2)
    if n != len(u):
        out["reason"] = f"UDP length {n}, the IPv4 datagram carries {len(u)}"
        return out
    pseudo = dgram[12:20] + bytes([0, UDP_PROTO]) + n.to_bytes(2, "big")
    if c and checksum(pseudo + u) != 0:
        out["reason"] = "UDP checksum mismatch"
        return out
    out.update(ok=True, payload=u[UDP_LEN:], payload_offset=base + ihl + UDP_LEN)
    return out
