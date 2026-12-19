# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""IEEE 802.11 MAC frames, byte for byte: build and parse Data, QoS Data, Null, QoS Null, Management, RTS, CTS, PS-Poll, Ack,
BlockAckReq and BlockAck (compressed bitmap).

Every multi-octet MAC field is sent least significant octet first; addresses are sent in their written order. A frame
is its MAC header, its frame body and the FCS (CRC-32 over header and body, least significant octet first).

``parse`` returns every field by name, each with the layer it belongs to and its octet span, and names the reason a
frame is malformed instead of raising, as a receiver reports a frame it drops. HT Control is never built (the
+HTC/Order bit stays 0); a received QoS frame with the bit set is parsed with its 4-octet HT Control field.
"""
from __future__ import annotations

import zlib

LAYER = "MAC"
FCS_LEN = 4
BROADCAST = b"\xff" * 6

# (type, subtype) of every frame built or parsed here (Table 9-1)
KINDS = {"Data": (2, 0), "Null": (2, 4), "QoS Data": (2, 8), "QoS Null": (2, 12),
         "QoS Data +CF-Ack": (2, 9), "QoS Data +CF-Poll": (2, 10), "QoS Data +CF-Ack +CF-Poll": (2, 11),
         "QoS CF-Poll": (2, 14), "QoS CF-Ack +CF-Poll": (2, 15),
         "Ack": (1, 13), "BlockAckReq": (1, 8), "BlockAck": (1, 9), "PS-Poll": (1, 10), "RTS": (1, 11), "CTS": (1, 12),
         "Association Request": (0, 0), "Association Response": (0, 1), "Reassociation Request": (0, 2),
         "Reassociation Response": (0, 3), "Probe Request": (0, 4), "Probe Response": (0, 5),
         "Timing Advertisement": (0, 6), "Beacon": (0, 8), "ATIM": (0, 9), "Disassociation": (0, 10),
         "Authentication": (0, 11), "Deauthentication": (0, 12), "Action": (0, 13), "Action No Ack": (0, 14)}
NAMES = {v: k for k, v in KINDS.items()}
RESERVED = {0: (7, 15), 1: (0, 1, 2, 15), 2: (1, 2, 3, 5, 6, 7, 13)}    # {type: subtypes} Table 9-1 reserves
ACK_POLICY = {"Normal Ack": 0, "No Ack": 1, "No explicit acknowledgment": 2, "Block Ack": 3}

# the address roles of a data frame by (To DS, From DS); with an A-MSDU, Address 3 (and 4) carry the BSSID
ROLES = {(0, 0): ("DA", "SA", "BSSID", None), (0, 1): ("DA", "BSSID", "SA", None),
         (1, 0): ("BSSID", "SA", "DA", None), (1, 1): ("RA", "TA", "DA", "SA")}
ROLES_AMSDU = {(0, 0): ("DA", "SA", "BSSID", None), (0, 1): ("DA", "BSSID", "BSSID", None),
               (1, 0): ("BSSID", "SA", "BSSID", None), (1, 1): ("RA", "TA", "BSSID", "BSSID")}


class Malformed(ValueError):
    """A frame a receiver cannot accept; ``str(e)`` is the reason."""


def addr(a) -> bytes:
    """Six octets from bytes, an int, or text such as '02:a1:c0:00:00:01' or '02A1C0000001'."""
    if isinstance(a, (bytes, bytearray)):
        b = bytes(a)
    elif isinstance(a, int):
        b = a.to_bytes(6, "big")
    else:
        b = bytes.fromhex(str(a).replace(":", "").replace("-", ""))
    if len(b) != 6:
        raise ValueError(f"an address is 6 octets, not {len(b)}")
    return b


def show(b: bytes) -> str:
    return b.hex(":")


def fcs(data: bytes) -> bytes:
    """The FCS of ``data``: CRC-32 (the IEEE 802.3 polynomial), least significant octet first."""
    return (zlib.crc32(data) & 0xFFFFFFFF).to_bytes(4, "little")


def fcs_ok(mpdu: bytes) -> bool:
    return len(mpdu) > FCS_LEN and fcs(mpdu[:-FCS_LEN]) == mpdu[-FCS_LEN:]


# -- the header fields -----------------------------------------------------------------------------------------------
def frame_control(kind: str, to_ds=0, from_ds=0, more_frag=0, retry=0, pwr_mgt=0, more_data=0, protected=0,
                  order=0) -> int:
    """The 16-bit Frame Control: version 0 (b0-1), type (b2-3), subtype (b4-7), then To DS, From DS, More Fragments,
    Retry, Power Management, More Data, Protected Frame and +HTC/Order (b8-15)."""
    t, s = KINDS[kind]
    flags = (to_ds, from_ds, more_frag, retry, pwr_mgt, more_data, protected, order)
    return (t << 2) | (s << 4) | sum((int(bool(f)) << (8 + i)) for i, f in enumerate(flags))


FC_FLAGS = ("to_ds", "from_ds", "more_frag", "retry", "pwr_mgt", "more_data", "protected", "order")


def parse_fc(v: int) -> dict:
    out = {"version": v & 3, "type": (v >> 2) & 3, "subtype": (v >> 4) & 0xF}
    out.update({f: (v >> (8 + i)) & 1 for i, f in enumerate(FC_FLAGS)})
    return out


def seq_control(seq: int, frag: int = 0) -> int:
    """Sequence Control: the 4-bit fragment number (b0-3) and the 12-bit sequence number (b4-15)."""
    if not 0 <= frag < 16 or not 0 <= seq < 4096:
        raise ValueError(f"sequence {seq} / fragment {frag} outside 12 / 4 bits")
    return (seq << 4) | frag


def qos_control(tid=0, eosp=0, ack_policy=0, amsdu=0, txop=0) -> int:
    """QoS Control: TID (b0-3), EOSP (b4), Ack Policy (b5-6), A-MSDU Present (b7), TXOP limit / queue size (b8-15)."""
    return (tid & 0xF) | (int(bool(eosp)) << 4) | ((ack_policy & 3) << 5) | (int(bool(amsdu)) << 7) | ((txop & 0xFF) << 8)


def parse_qos(v: int) -> dict:
    return {"tid": v & 0xF, "eosp": (v >> 4) & 1, "ack_policy": (v >> 5) & 3, "amsdu": (v >> 7) & 1, "txop": v >> 8}


def ba_control(tid: int, ack_policy: int = 0, compressed: int = 1, multi_tid: int = 0) -> int:
    """BAR / BA Control: BA(R) Ack Policy (b0), Multi-TID (b1), Compressed Bitmap (b2), reserved (b3-11), TID_INFO
    (b12-15)."""
    return (ack_policy & 1) | ((multi_tid & 1) << 1) | ((compressed & 1) << 2) | ((tid & 0xF) << 12)


def u16(v: int) -> bytes:
    return int(v).to_bytes(2, "little")


# -- build -------------------------------------------------------------------------------------------------------------
def build_data(body: bytes = b"", *, addr1, addr2, addr3, addr4=None, to_ds=0, from_ds=0, seq=0, frag=0, more_frag=0,
               retry=0, pwr_mgt=0, more_data=0, protected=0, duration=0, qos: dict | None = None,
               null: bool = False) -> bytes:
    """A Data (``qos`` None) or QoS Data frame (``qos`` the QoS Control fields: tid, eosp, ack_policy, amsdu, txop),
    or their Null forms (``null``, no body), with its FCS. Address 4 is present exactly when To DS and From DS are 1."""
    kind = ("QoS " if qos is not None else "") + ("Null" if null else "Data")
    if null and body:
        raise ValueError("a Null frame carries no body")
    if bool(to_ds and from_ds) != (addr4 is not None):
        raise ValueError("Address 4 is present exactly when To DS and From DS are both 1")
    h = u16(frame_control(kind, to_ds, from_ds, more_frag, retry, pwr_mgt, more_data, protected)) + u16(duration)
    h += addr(addr1) + addr(addr2) + addr(addr3) + u16(seq_control(seq, frag))
    if addr4 is not None:
        h += addr(addr4)
    if qos is not None:
        h += u16(qos_control(**qos))
    return h + body + fcs(h + body)


def header_len(to_ds: int, from_ds: int, qos: bool) -> int:
    return 24 + 6 * int(bool(to_ds and from_ds)) + 2 * int(bool(qos))


def response_ra(ta) -> bytes:
    """The RA of a CTS or an Ack: the eliciting frame's TA as a nonbandwidth signaling TA, its Individual/Group bit 0
    (9.3.1.3, 9.3.1.4)."""
    a = addr(ta)
    return bytes([a[0] & 0xFE]) + a[1:]


def build_ack(ra, duration: int = 0) -> bytes:
    """An Ack to the frame whose TA is ``ra`` (9.3.1.4; response_ra)."""
    h = u16(frame_control("Ack")) + u16(duration) + response_ra(ra)
    return h + fcs(h)


def build_cts(ra, duration: int = 0) -> bytes:
    """A CTS to the RTS whose TA is ``ra`` (9.3.1.3; response_ra)."""
    h = u16(frame_control("CTS")) + u16(duration) + response_ra(ra)
    return h + fcs(h)


def build_rts(ra, ta, duration: int = 0) -> bytes:
    h = u16(frame_control("RTS")) + u16(duration) + addr(ra) + addr(ta)
    return h + fcs(h)


def build_ps_poll(bssid, ta, aid: int) -> bytes:
    """A PS-Poll: its Duration/ID is the AID with the two most significant bits at 1 (9.3.1.5.2)."""
    if not 1 <= aid <= 2007:
        raise ValueError(f"AID {aid} outside 1..2007")
    h = u16(frame_control("PS-Poll")) + u16(0xC000 | aid) + addr(bssid) + addr(ta)
    return h + fcs(h)


def build_mgmt(kind: str, body: bytes = b"", *, addr1, addr2, addr3, seq=0, frag=0, retry=0, duration=0) -> bytes:
    """A Management frame of ``kind`` (its body opaque here): DA, SA, BSSID in Addresses 1 to 3."""
    if KINDS[kind][0] != 0:
        raise ValueError(f"{kind} is not a Management frame")
    h = u16(frame_control(kind, retry=retry)) + u16(duration) + addr(addr1) + addr(addr2) + addr(addr3)
    h += u16(seq_control(seq, frag))
    return h + body + fcs(h + body)


def build_bar(ra, ta, tid: int, ssn: int, duration: int = 0, ack_policy: int = 0) -> bytes:
    """A BlockAckReq (compressed): BAR Control and the Starting Sequence Control (fragment number 0)."""
    h = u16(frame_control("BlockAckReq")) + u16(duration) + addr(ra) + addr(ta)
    h += u16(ba_control(tid, ack_policy)) + u16(seq_control(ssn, 0))
    return h + fcs(h)


def build_ba(ra, ta, tid: int, ssn: int, bitmap: int, duration: int = 0, ack_policy: int = 0) -> bytes:
    """A BlockAck with the 8-octet compressed bitmap (bit i acknowledges sequence number SSN + i)."""
    h = u16(frame_control("BlockAck")) + u16(duration) + addr(ra) + addr(ta)
    h += u16(ba_control(tid, ack_policy)) + u16(seq_control(ssn, 0)) + int(bitmap).to_bytes(8, "little")
    return h + fcs(h)


# -- parse -------------------------------------------------------------------------------------------------------------
def _field(fields, name, value, off, n, layer=LAYER):
    fields.append({"name": name, "value": value, "layer": layer, "offset": off, "length": n, "clause": None})


def parse(mpdu: bytes, check_fcs: bool = True) -> dict:
    """Every field of ``mpdu`` (with its FCS) by name. ``ok`` False and ``reason`` say why a receiver would drop it;
    what could be read before the fault is still returned. ``fields`` lists each field with its layer, offset and
    length; ``body`` is the frame body."""
    out = {"ok": False, "reason": None, "fields": [], "body": b"", "length": len(mpdu)}
    f = out["fields"]
    try:
        _parse(bytes(mpdu), out, f, check_fcs)
        out["ok"] = True
    except Malformed as e:
        out["reason"] = str(e)
    return out


def _need(mpdu, n, what):
    if len(mpdu) < n:
        raise Malformed(f"{len(mpdu)} octets, too short for {what} ({n} octets)")


def _parse(mpdu: bytes, out: dict, f: list, check_fcs: bool) -> None:
    _need(mpdu, 10 + FCS_LEN, "the shortest frame (Ack)")
    if check_fcs:
        out["fcs"] = mpdu[-FCS_LEN:].hex()
        if not fcs_ok(mpdu):
            raise Malformed("FCS mismatch")
    fc = int.from_bytes(mpdu[0:2], "little")
    out.update(frame_control=fc, **parse_fc(fc))
    _field(f, "frame_control", fc, 0, 2)
    if out["version"] != 0:
        raise Malformed(f"protocol version {out['version']}, not 0")
    kind = NAMES.get((out["type"], out["subtype"]))
    out["kind"] = kind
    if kind is None:
        known = "reserved (Table 9-1)" if out["subtype"] in RESERVED.get(out["type"], ()) else "not a frame this parser knows"
        raise Malformed(f"type {out['type']} subtype {out['subtype']}: {known}")
    dur = int.from_bytes(mpdu[2:4], "little")
    out["duration"] = dur
    _field(f, "duration", dur, 2, 2)
    end = len(mpdu) - FCS_LEN
    out["addr1"] = show(mpdu[4:10])
    _field(f, "addr1", out["addr1"], 4, 6)
    if kind in ("Ack", "CTS"):
        if end != 10:
            raise Malformed(f"{'an' if kind == 'Ack' else 'a'} {kind} is 14 octets, not {len(mpdu)}")
        out["roles"] = ["RA"]
        return
    if kind in ("RTS", "PS-Poll"):
        _need(mpdu, 16 + FCS_LEN, kind)
        out["addr2"] = show(mpdu[10:16])
        _field(f, "addr2", out["addr2"], 10, 6)
        out["roles"] = ["BSSID" if kind == "PS-Poll" else "RA", "TA"]
        if end != 16:
            raise Malformed(f"{'an' if kind == 'RTS' else 'a'} {kind} is 20 octets, not {len(mpdu)}")
        return
    if out["type"] == 1:                                    # BlockAckReq / BlockAck
        n = 20 if kind == "BlockAckReq" else 28
        _need(mpdu, n + FCS_LEN, kind)
        out["addr2"] = show(mpdu[10:16])
        _field(f, "addr2", out["addr2"], 10, 6)
        ctl, ssc = int.from_bytes(mpdu[16:18], "little"), int.from_bytes(mpdu[18:20], "little")
        out.update(ba_control=ctl, ack_policy=ctl & 1, multi_tid=(ctl >> 1) & 1, compressed=(ctl >> 2) & 1,
                   tid=ctl >> 12, ssn=ssc >> 4, roles=["RA", "TA"])
        _field(f, "ba_control", ctl, 16, 2)
        _field(f, "starting_sequence", ssc >> 4, 18, 2)
        if not out["compressed"] or out["multi_tid"]:
            raise Malformed("only the compressed, single-TID variant is parsed here")
        if kind == "BlockAck":
            out["bitmap"] = int.from_bytes(mpdu[20:28], "little")
            _field(f, "bitmap", f"{out['bitmap']:016x}", 20, 8)
        if end != n:
            raise Malformed(f"a compressed {kind} is {n + FCS_LEN} octets, not {len(mpdu)}")
        return
    data = out["type"] == 2                                 # else Management: three addresses, no QoS Control
    qos = data and out["subtype"] & 8
    hl = header_len(out["to_ds"], out["from_ds"], qos) if data else 24
    _need(mpdu, hl + FCS_LEN, f"a {kind} header")
    for k, off in (("addr2", 10), ("addr3", 16)):
        out[k] = show(mpdu[off:off + 6])
        _field(f, k, out[k], off, 6)
    sc = int.from_bytes(mpdu[22:24], "little")
    out.update(seq_control=sc, seq=sc >> 4, frag=sc & 0xF)
    _field(f, "sequence_number", sc >> 4, 22, 2)
    _field(f, "fragment_number", sc & 0xF, 22, 2)
    off = 24
    if data and out["to_ds"] and out["from_ds"]:
        out["addr4"] = show(mpdu[24:30])
        _field(f, "addr4", out["addr4"], 24, 6)
        off = 30
    amsdu = 0
    if qos:
        q = int.from_bytes(mpdu[off:off + 2], "little")
        out.update(qos_control=q, **parse_qos(q))
        _field(f, "qos_control", q, off, 2)
        amsdu, off = out["amsdu"], off + 2
    if out["order"] and (qos or not data):                  # +HTC: a QoS Data or a Management frame (9.2.4.1.10)
        _need(mpdu, off + 4 + FCS_LEN, "the HT Control field")
        out["ht_control"] = int.from_bytes(mpdu[off:off + 4], "little")
        _field(f, "ht_control", out["ht_control"], off, 4)
        off += 4
    roles = (ROLES_AMSDU if amsdu else ROLES)[(out["to_ds"], out["from_ds"]) if data else (0, 0)]
    out["roles"] = [r for r in roles if r]
    out["header_length"] = off
    out["body"] = mpdu[off:end]
    if out["body"]:
        _field(f, "frame_body", len(out["body"]), off, end - off)
    if data and out["subtype"] & 4 and out["body"]:
        raise Malformed(f"a {kind} frame carries a {len(out['body'])}-octet body")


def by_role(p: dict) -> dict:
    """{'DA': ..., 'SA': ..., 'BSSID': ..., 'RA'/'TA': ...} of a parsed data frame; a receiver's TA is Address 2."""
    names = ("addr1", "addr2", "addr3", "addr4")
    return {r: p[n] for r, n in zip(p.get("roles", []), names) if n in p}


# -- the receive address filter and the response it owes ----------------------------------------------------------------
NO_IMMEDIATE_ACK = {1: "No Ack", 2: "No explicit acknowledgment", 3: "Block Ack (answered on a BlockAckReq)"}


def is_group(a) -> bool:
    """The Individual/Group bit (the least significant bit of the first octet; 9.2.4.3.3, IEEE Std 802-2014 Clause 8)."""
    return bool(addr(a)[0] & 1)


def receive(p: dict, own, bssid=None, nav_idle: bool = True) -> dict:
    """What a STA whose address is ``own`` (in the BSS ``bssid``, None: any) does with a parsed frame (``parse``):
    {"accept", "respond", "why", "clause"}. ``respond`` is the immediate response after SIFS: "Ack" for an individually
    addressed Data or Null frame whose Ack Policy is Normal Ack (a non-QoS one always), a Management frame (not Action
    No Ack) or a PS-Poll, "CTS" for an RTS while the NAV is idle (``nav_idle``), "BlockAck" for a BlockAckReq, else
    None. The frame alone is judged: an MPDU with the same Ack Policy bits inside an A-MPDU is the Implicit BAR of
    9.2.4.5.4, answered by a BlockAck, and an AP's To DS condition (10.3.2.11) is the caller's.
      - a reserved subtype (Table 9-1): dropped, no response (the standard names none);
      - a frame that failed its FCS, or could not be read: dropped, no response (its Duration still sets the NAV only
        when it was read; 10.3.2.4);
      - Address 1 (the RA, 9.2.4.3.7) individual and not ``own``: dropped (another STA's; timing.nav sets the NAV);
      - Address 1 a group address (9.2.4.3.3): accepted when the frame's BSSID (9.2.4.3.4) is ``bssid``, never
        answered (10.3.6);
      - Address 1 == ``own``: accepted; the response by 10.3.2.11 and the Ack Policy (9.2.4.5.4)."""
    out = {"accept": False, "respond": None, "why": "", "clause": ""}
    if not p.get("ok"):
        return {**out, "why": f"dropped: {p.get('reason') or 'not read'}", "clause": "9.2.4.8"}
    ra = addr(p["addr1"])
    if is_group(ra):
        their = by_role(p).get("BSSID")
        if bssid is not None and (their is None or addr(their) != addr(bssid)):
            return {**out, "why": f"group addressed from BSS {their or 'none'}, not this STA's", "clause": "9.2.4.3.4"}
        return {**out, "accept": True, "why": "group addressed: accepted, never acknowledged", "clause": "10.3.6"}
    if ra != addr(own):
        return {**out, "why": f"addressed to {show(ra)}, not this STA", "clause": "9.2.4.3.7"}
    kind = p["kind"]
    if kind == "BlockAckReq":
        return {**out, "accept": True, "respond": "BlockAck", "why": "BlockAckReq: a BlockAck after SIFS",
                "clause": "10.25.6"}
    if kind == "RTS":
        why = "RTS: a CTS after SIFS" if nav_idle else "RTS under a busy NAV: no CTS"
        return {**out, "accept": True, "respond": "CTS" if nav_idle else None, "why": why, "clause": "10.3.2.9"}
    if kind == "Action No Ack":
        return {**out, "accept": True, "why": "Action No Ack: never acknowledged", "clause": "10.3.2.11"}
    if kind in ("Ack", "BlockAck", "CTS"):
        return {**out, "accept": True, "why": f"{kind}: a response, not answered",
                "clause": "10.3.2.9" if kind == "CTS" else "10.3.2.11"}
    pol = p.get("ack_policy", 0) if kind.startswith("QoS") else 0
    if pol:
        return {**out, "accept": True, "why": f"Ack Policy {NO_IMMEDIATE_ACK[pol]}: no immediate Ack",
                "clause": "9.2.4.5.4"}
    why = f"{kind}: an Ack after SIFS" if p["type"] != 2 else "individually addressed, Normal Ack: an Ack after SIFS"
    return {**out, "accept": True, "respond": "Ack", "why": why,
            "clause": "10.3.2.11"}
