# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The glances of the Wi-Fi blocks that carry data rather than samples (the flow core's glance contract: a block's
first view is its glance, drawn in its graph node, in every run): what each shows of one packet, read from the PSDU
as sent (``tx.payload``) and the receiver's copy (``rx.bytes``) and verdict (``compare.result``).

    source   ``raster``    the octets of the source this packet carries, a cell per octet in rows of ``COLS``
    mac      ``segments``  the PSDU as the MAC built it: [A-MPDU delimiter] | MAC header | [LLC/SNAP | IPv4 | UDP] |
                           data | FCS, in octets; a second row the MSDU's fragments when it was cut, this one marked
    mac_rx   ``tiles``     a tile per packet: FCS pass (and the Ack sent), FCS fail (no Ack), or nothing decoded

``raster``, ``segments`` and ``tiles`` are generic view kinds (web/plots.js draws them by kind): ``segments`` is any
labelled strip of named spans with sizes, so another profile draws its own segmentation with it unchanged.
"""
from __future__ import annotations

import numpy as np

from radiolab.mac80211 import encap as E, frames as F
from . import wifi_media as M
from .wifi import NO_RX

COLS = 32                                   # octets a raster row


def parsed(psdu: bytes) -> tuple[bytes, dict | None, int]:
    """(the MPDU in ``psdu``, its parsed header or None when the PSDU is raw data + FCS, its offset in the PSDU)."""
    mpdu = M.unwrap(psdu) or psdu
    p = F.parse(mpdu) if M.parse(psdu) is not None else None
    return mpdu, (p if p and p.get("ok", True) else None), max(psdu.find(mpdu), 0)


def carried(psdu: bytes, framed: bool) -> bytes:
    """The source's octets this packet carries: the frame body less the first fragment's LLC/SNAP, IPv4 and UDP
    headers (framed), the PSDU less its FCS (raw), or the PSDU itself (no MAC block: the source's octets are it)."""
    if not framed:
        return psdu
    mpdu, p, _ = parsed(psdu)
    if p is None:
        return psdu[:-M.FCS_LEN]
    body = mpdu[p["header_length"]:-M.FCS_LEN]
    return body[E.LLC_LEN + E.IPV4_LEN + E.UDP_LEN:] if p["frag"] == 0 else body


def raster(octets: bytes) -> np.ndarray:
    """``octets`` as rows of COLS, the last row zero-padded (the message's n_bytes says where the data ends)."""
    rows = max(1, -(-len(octets) // COLS))
    out = np.zeros(rows * COLS, np.uint8)
    out[:len(octets)] = np.frombuffer(octets, np.uint8)
    return out.reshape(rows, COLS)


def _span(name: str, size: int, **extra) -> dict:
    return {"name": name, "size": int(size), **extra}


def segments(psdu: bytes, fragments: dict) -> list[dict]:
    """The PSDU's spans as the MAC built it, then (a fragmented MSDU) its fragments with this one marked.
    ``fragments``: {sequence number: {fragment number: frame body octets}} over the run's PSDUs."""
    mpdu, p, off = parsed(psdu)
    spans = [_span("A-MPDU delimiter", off)] if off else []
    if p is None:
        spans += [_span("data", len(mpdu) - M.FCS_LEN), _span("FCS", M.FCS_LEN)]
        return [{"label": "PSDU (raw: data + FCS)", "spans": spans}]
    body = len(mpdu) - p["header_length"] - M.FCS_LEN
    spans.append(_span("MAC header", p["header_length"]))
    heads = E.LLC_LEN + E.IPV4_LEN + E.UDP_LEN
    if p["amsdu"]:
        spans.append(_span("A-MSDU subframes", body))
    elif p["frag"] == 0 and body >= heads:
        spans += [_span("LLC/SNAP", E.LLC_LEN), _span("IPv4", E.IPV4_LEN), _span("UDP", E.UDP_LEN),
                  _span("data", body - heads)]
    else:
        spans.append(_span("body", body))
    spans.append(_span("FCS", M.FCS_LEN))
    tail = len(psdu) - off - len(mpdu)
    rows = [{"label": f"MPDU, sequence {p['seq']} fragment {p['frag']}", "spans": spans + (
        [_span("pad", tail)] if tail > 0 else [])}]
    frags = fragments.get(p["seq"], {})
    if len(frags) > 1:
        rows.append({"label": f"MSDU {p['seq']} in {len(frags)} fragments",
                     "spans": [_span(f"frag {j}", n, **({"mark": True} if j == p["frag"] else {}))
                               for j, n in sorted(frags.items())]})
    return rows


def fragment_sizes(psdus: list[bytes]) -> dict:
    """{sequence number: {fragment number: frame body octets}} of the run's MPDUs."""
    out: dict = {}
    for b in psdus:
        mpdu, p, _ = parsed(b)
        if p is not None:
            out.setdefault(p["seq"], {})[p["frag"]] = len(mpdu) - p["header_length"] - M.FCS_LEN
    return out


def verdict(row: dict | None, got: bytes | None, framed: bool, absent: str, withheld: str | None = None) -> dict:
    """A packet's MAC RX tile: ``ok`` (FCS pass: kept, an MPDU acknowledged), ``fail`` (FCS fail: dropped, no Ack),
    ``missed`` (nothing decoded; ``absent`` says why when the receiver did not run here). A backend that gives no
    bytes (``withheld`` says why) but its own FCS verdict (``row["fcs_ok"]``) draws that verdict and says the bytes are
    withheld; a packet it reports missed is missed; with no verdict the tile is ``unavailable`` (``why``)."""
    index = (row or {}).get("index")
    if withheld and not got and (row or {}).get("status") != "missed":     # a loss the backend reports is a loss
        ok = (row or {}).get("fcs_ok")
        if isinstance(ok, bool):        # a verdicts-only backend: its own FCS verdict, its bytes not returned
            act = ("Ack sent" if ok else "no Ack") if framed else ("kept" if ok else "dropped")
            return {"index": index, "status": "ok" if ok else "fail",
                    "label": f"packet {index}: FCS {'pass' if ok else 'fail'}, {act} (verdicts only on this backend: "
                             f"{withheld})"}
        return {"index": index, "status": "unavailable", "why": withheld,
                "label": f"packet {index}: not available on this backend ({withheld})"}
    if row is None or row.get("status") == NO_RX or not got:
        why = absent if row is not None and row.get("status") == NO_RX else "nothing decoded"
        return {"index": index, "status": "missed", "label": f"packet {index}: {why}"}
    ok = row.get("fcs_ok")
    if ok is None:
        ok = M.fcs_check(M.unwrap(got) if framed else got) is None
    act = ("Ack sent" if ok else "no Ack") if framed else ("kept" if ok else "dropped")
    return {"index": index, "status": "ok" if ok else "fail",
            "label": f"packet {index}: FCS {'pass' if ok else 'fail'}, {act}"}


# what a board run's PSDU is: the gateway's test PSDUs as recorded, test data with no MAC framing and no FCS. Said once:
# the session header's ``frame`` (wifi_live.frame_form), the MAC and MAC RX blurbs and the spans below all read it.
BOARD_FRAME = {"framing": "none", "fcs": False, "data": "recorded", "says": "the board's test data: no MAC framing, no FCS",
               "source": "the recorded run's test PSDUs, a fixed set of test vectors the board sent again and again "
                         "(no knob draws them)"}   # its Source blurb (review 5): the recorded TX feed, never random


def board(header: dict, body: bytes | None) -> list[tuple[str, dict, bytes | None]]:
    """The data blocks' glances on a board run, drawn from the board's own messages: its ``tx`` bytes (the PSDU's
    first octets, ``n_bytes`` the whole) give the source's raster and the MAC's spans, its ``compare`` rows the MAC RX
    tiles. A board run plays the gateway's test PSDUs -- test data with no MAC framing and no FCS (its rows say "the
    sent test PSDU carries no FCS") -- so the spans and the tiles say that, never a MAC the board did not run: a tile
    is the bytes received against the bytes sent."""
    view, block = header.get("view"), header.get("block")
    keep = {k: header[k] for k in ("packet", "basis", "t") if k in header}
    if view == "bytes" and block == "tx" and body:
        n = int(header.get("n_bytes", len(body)))
        shown = raster(bytes(body))                 # the octets the board's message carries, never padded as data
        return [("raster", {"block": "source", **keep, "dtype": "u8", "shape": list(shown.shape),
                            "n_bytes": len(body), "of": n}, shown.tobytes()),
                ("segments", {"block": "mac", **keep, "unit": "B",
                              "rows": [{"label": f"PSDU ({BOARD_FRAME['says']})",
                                        "spans": [_span("test data", n)]}]}, None)]
    row = header.get("row")
    if view == "packets" and block == "compare" and isinstance(row, dict):
        i, n, same = row.get("index"), row.get("n_bytes"), row.get("bytes_equal")
        if row.get("status") == "equal":
            tile = {"index": i, "status": "ok", "label": f"packet {i}: the {n} bytes as sent"}
        elif row.get("status") == "differs":
            tile = {"index": i, "status": "fail", "label": f"packet {i}: {same}/{n} bytes as sent, the first "
                                                           f"difference at byte {row.get('first_diff')}"}
        else:
            tile = {"index": i, "status": "missed", "label": f"packet {i}: nothing decoded"}
        return [("tiles", {"block": "mac_rx", **keep, "basis": row.get("basis", header.get("basis")), "tile": tile},
                 None)]
    return []
