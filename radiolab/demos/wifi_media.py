# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""TX source data: an image or a video carried as the P2V webcam link's application fragments, in UDP/IPv4 datagrams,
in standard IEEE 802.11 QoS Data frames (radiolab.mac80211).

Layer by layer, the bytes of one JPEG frame (an image is one frame, a video one JPEG per frame, the webcam's form):

    app        lab app header (this lab's, app layer): FRAME u16 LE, the JPEG frame's number, then the P2V image_link v2
               bytes unchanged: 0xA5 | 0x5A | SEQ u16 LE | TOTAL u16 LE | LEN u16 LE | payload[LEN] | CRC32 LE over
               the rest (read 2026-12-09 from the zu67dr-wifi-webcam-demo deliverable, image_link.py); at most CHUNK
               JPEG octets a fragment, so the IPv4 datagram fits an MTU of 1500 octets
    UDP        source port SPORT, destination port DPORT, length, checksum over the IPv4 pseudo-header
    IPv4       20 octets, DF set, Identification = the datagram's count, header checksum
    LLC/SNAP   AA AA 03 00 00 00 + EtherType 0x0800: the MSDU
    MAC        QoS Data, To DS 1 (the camera station to its access point): Address 1 = BSSID, Address 2 = SA,
               Address 3 = DA; Sequence Control = the MSDU's 12-bit sequence number and the fragment number; QoS
               Control TID 5 (video), Normal Ack; Duration DURATION_US (SIFS + an Ack at 6 Mb/s non-HT); FCS. An MSDU longer than the fragmentation threshold (the PSDU
               length knob, or for VHT its APEP length less the delimiter) is sent in 802.11 fragments, More
               Fragments set on all but the last; each MPDU is one PHY packet, whose PSDU length is the MPDU's
    VHT        each MPDU in a VHT single-MPDU A-MPDU (delimiter, EOF 1), EOF-padded to the PSDU length

Random data under this framing is the UDP payload itself (one datagram a packet, sized to fill the packet). The
receiver checks the FCS, drops duplicates, defragments, checks LLC/SNAP, IPv4 and UDP, then the fragment's magic and
CRC; an MSDU with a lost fragment is lost whole, as an 802.11 receiver discards it. image_link v2 carries no frame
number (P2V put it in the MAC sequence number, which the standard MAC owns per MSDU), so the lab app header carries
it: the receiver places each delivered fragment by the FRAME and SEQ it received, never by the run as sent. What is
lost is filled with 0x80, as the P2V link does; the browser decodes the JPEG.

Duration/ID: SIFS + the Ack's airtime at 6 Mb/s non-HT (14 octets: 44 us), rounded up to 1 us: 60 us. MATLAB's
netmod MAC (edcaMAC/generateQoSDataFrame.m, R2026a) computes a Normal-Ack data frame's Duration the same way (SIFS +
the response's airtime, rounded up), its response at the basic rate the data MCS maps to; it does not fragment, so the
longer Duration of a fragment followed by another (More Fragments 1) is not confirmed by MATLAB, and every MPDU here
keeps 60 us.
"""
from __future__ import annotations

import base64
import binascii
import json
from pathlib import Path

from radiolab.mac80211 import aggregate as AG, encap as E, frames as F, sequence as S
from radiolab.mac80211 import timing as T

APP = "P2V image_link v2, app layer"
LAB = "lab app header, app layer"
LAB_LEN, HDR_LEN, CRC_LEN, FCS_LEN = 2, 8, 4, 4                     # LAB_LEN: FRAME u16 LE
MAGIC, MAGIC2, FILL = 0xA5, 0x5A, 0x80
DST, SRC, BSSID = 0x02A1C0000001, 0x02A1C0000002, 0xAABBCCDDEEFF
IP_SRC, IP_DST, SPORT, DPORT = "192.0.2.2", "192.0.2.1", 50000, 5000   # RFC 5737 documentation addresses
TID, MTU = 5, 1500
MAC_LEN = F.header_len(1, 0, True)                                  # 26: QoS Data, To DS
OVER = E.LLC_LEN + E.IPV4_LEN + E.UDP_LEN                           # 36 octets between MAC body and UDP payload
CHUNK = MTU - E.IPV4_LEN - E.UDP_LEN - LAB_LEN - HDR_LEN - CRC_LEN           # JPEG octets in one app fragment
MAX_PACKETS = 128                    # a source needing more is refused with its count and what to change
UPLOAD_MAX_BYTES = 46_000            # one WebSocket command (64 KiB) holds this much JPEG as base64
UPLOAD_MAX_FRAMES = 8
MEDIA = Path(__file__).resolve().parents[2] / "vectors" / "media"
KINDS = ("random", "image", "video", "webcam")
SENT = ("image", "video", "webcam")   # what the page may send: a file it encoded, or its camera's frames
ACK_US = T.ack_airtime_us()                                         # an Ack at 6 Mb/s non-HT (17.4.3): 44 us
DURATION_US = T.ack_duration_us(ACK_US)                            # 60 us in both bands; the Ack at 6 Mb/s
HEADER = dict(addr1=BSSID, addr2=SRC, addr3=DST, to_ds=1, from_ds=0, duration=DURATION_US,
              qos={"tid": TID, "ack_policy": 0})


def _vht(cfg) -> bool:
    return isinstance(cfg, dict) and cfg.get("format") == "VHT"


def threshold(cfg) -> int:
    """The longest MPDU one packet carries: the PSDU length; for VHT the APEP length less the delimiter."""
    if isinstance(cfg, int):
        return cfg
    return (cfg["length"] - AG.DELIM_LEN) & ~3 if _vht(cfg) else cfg["length"]


def capacity(cfg) -> int:
    """UDP payload octets that fill one packet (no fragmentation) at ``cfg`` (or a PSDU length)."""
    return threshold(cfg) - MAC_LEN - FCS_LEN - OVER


def fragments(blob: bytes, frag: int = CHUNK) -> list[bytes]:
    """The app layer: ``blob`` in image_link v2 fragments of at most ``frag`` octets."""
    total = -(-len(blob) // frag)
    out = []
    for seq in range(total):
        payload = blob[seq * frag:(seq + 1) * frag]
        body = bytes([MAGIC, MAGIC2]) + seq.to_bytes(2, "little") + total.to_bytes(2, "little") \
            + len(payload).to_bytes(2, "little") + payload
        out.append(body + (binascii.crc32(body) & 0xFFFFFFFF).to_bytes(4, "little"))
    return out


def lab_header(frame: int) -> bytes:
    """The lab app header in front of a frame's image_link bytes: FRAME u16 LE (the frame's number, mod 65536)."""
    return (frame % 65536).to_bytes(LAB_LEN, "little")


def msdu(app: bytes, ident: int) -> bytes:
    """An app datagram as an MSDU: UDP, IPv4, LLC/SNAP."""
    return E.llc_snap(E.ipv4(E.udp(app, IP_SRC, IP_DST, SPORT, DPORT), IP_SRC, IP_DST, ident))


def mpdus(frames: list[bytes], cfg, app: str = "image") -> list[tuple[bytes, dict]]:
    """(PSDU, its packet's cfg) of every MPDU carrying ``frames`` in order: JPEG blobs as the lab app header then
    image_link fragments (``app`` "image"), or each blob one UDP payload (``app`` "raw", random data). An MSDU longer
    than the threshold is sent in 802.11 fragments; a threshold that leaves no fragment body is refused."""
    if (threshold(cfg) & ~1) - MAC_LEN - FCS_LEN <= 0:
        raise ValueError(f"a {threshold(cfg)}-octet MPDU carries no payload after its {MAC_LEN}-octet header and FCS")
    apps = [lab_header(k) + a for k, b in enumerate(frames) for a in fragments(b)] if app == "image" else list(frames)
    out = []
    for sn, a in enumerate(apps):
        for m in S.fragment(msdu(a, sn), threshold(cfg), seq=sn % 4096, **HEADER):
            if _vht(cfg):
                _, pre = AG.ampdu([m], vht=True)
                c = {**cfg, "length": pre}
                from radiolab.models.wifi.tx_model import vht_psdu_length
                out.append((AG.ampdu([m], vht=True, psdu_length=vht_psdu_length(c))[0], c))
            else:
                out.append((m, {**cfg, "length": len(m)} if isinstance(cfg, dict) else len(m)))
    return out


def packets_for(frames: list[bytes], cfg) -> int:
    per = (threshold(cfg) & ~1) - MAC_LEN - FCS_LEN
    if per <= 0:
        return 0
    one = threshold(cfg) - MAC_LEN - FCS_LEN                        # an MSDU that fits is not fragmented
    sizes = [OVER + LAB_LEN + len(a) for b in frames for a in fragments(b)]
    return sum(1 if n <= one else -(-n // per) for n in sizes)


MPDU_MIN = MAC_LEN + FCS_LEN


# -- the receiving side ------------------------------------------------------------------------------------------
def unwrap(psdu: bytes | None) -> bytes | None:
    """The MPDU of a PSDU: itself, or the first MPDU of a (VHT) A-MPDU."""
    if psdu is None or F.fcs_ok(psdu):
        return psdu
    d = AG.deaggregate(psdu, vht=True)
    return d["mpdus"][0]["mpdu"] if d["mpdus"] else psdu


def fcs_check(mpdu: bytes | None, least: int = MPDU_MIN) -> str | None:
    """None when the MPDU's FCS passes; else why the MAC drops it."""
    if mpdu is None:
        return "nothing decoded"
    if len(mpdu) < least:
        return f"{len(mpdu)} B, shorter than {least} B"
    return None if F.fcs_ok(mpdu) else "FCS mismatch"


def parse(psdu: bytes | None) -> dict | None:
    """The standard parse (radiolab.mac80211.frames) of a packet's MPDU when it is a valid QoS Data frame of this
    link; None otherwise."""
    p = F.parse(unwrap(psdu)) if psdu else None
    return p if p and p["ok"] and p["kind"] == "QoS Data" and p["addr2"] == F.show(F.addr(SRC)) else None


def mac_fields(p: dict) -> dict:
    """The MAC header as the views show it."""
    return {"frame_control": p["frame_control"], "duration": p["duration"], "addr1": p["addr1"],
            "addr2": p["addr2"], "addr3": p["addr3"], "sequence": p["seq"], "fragment": p["frag"],
            "more_frag": p["more_frag"], "retry": p["retry"]}


def app_check(d: bytes) -> tuple[dict | None, str | None]:
    """(FRAME from the lab app header; SEQ, TOTAL, LEN and payload of the image_link fragment after it, None) when
    the fragment's magic and CRC pass; (read, why) if not. Only the received bytes decide."""
    if len(d) < LAB_LEN + HDR_LEN + CRC_LEN:
        return None, f"{len(d)} B, shorter than the lab app header and an image_link fragment"
    frame, b = int.from_bytes(d[:LAB_LEN], "little"), d[LAB_LEN:]
    if b[0] != MAGIC or b[1] != MAGIC2:
        return {"frame": frame}, f"magic {b[:2].hex(' ')}, not {MAGIC:02x} {MAGIC2:02x}"
    seq, total, n = (int.from_bytes(b[i:i + 2], "little") for i in (2, 4, 6))
    f = {"frame": frame, "seq": seq, "total": total, "len": n}
    if HDR_LEN + n + CRC_LEN != len(b):
        return f, f"LEN {n} does not match the datagram"
    if binascii.crc32(b[:HDR_LEN + n]) & 0xFFFFFFFF != int.from_bytes(b[HDR_LEN + n:], "little"):
        return f, "fragment CRC mismatch"
    return {**f, "payload": b[HDR_LEN:HDR_LEN + n]}, None


def receive(psdus: list[bytes | None], image: bool = True) -> list[dict]:
    """One row a packet, as the receiving MAC and the layers above it see the stream in order: fcs, header (MAC),
    step (what the MAC did with it), msdu (its sequence number), fields (every parsed field with its layer), app
    (image_link fields), delivered (the app payload, at the packet that completed its MSDU) and why (None when its
    MSDU reached the app)."""
    defrag, dup, rows = S.Defragmenter(), S.DuplicateFilter(), []
    for psdu in psdus:
        m = unwrap(psdu)
        r = {"mpdu": m, "fcs": fcs_check(m), "header": None, "step": None, "msdu": None, "fields": [], "app": None,
             "delivered": b"", "why": "dropped by the MAC"}
        rows.append(r)
        if r["fcs"] is not None:
            r["why"] = "dropped at the FCS"
            continue
        p = F.parse(m)
        if not p["ok"] or p["kind"] != "QoS Data":
            r["step"] = p["reason"] or f"a {p.get('kind')} frame"
            continue
        r.update(header=mac_fields(p), msdu=p["seq"], fields=list(p["fields"]))
        if dup.is_duplicate(p):
            r["step"] = "duplicate"
            continue
        whole, why = defrag.add(p)
        if whole is None:
            r["step"] = why or f"fragment {p['frag']} held"
            r["why"] = why or "held"
            continue
        r["step"] = "MSDU complete"
        llc = E.parse_llc(whole)
        ip = E.parse_ipv4_udp(llc["payload"], E.LLC_LEN) if llc["ok"] else {"ok": False, "fields": []}
        r["fields"] += llc["fields"] + ip["fields"]
        if not ip["ok"]:
            r["why"] = llc["reason"] or ip["reason"]
            continue
        if image:
            a, r["why"] = app_check(ip["payload"])
            r["app"] = {k: v for k, v in (a or {}).items() if k != "payload"} or None
            for k in ("frame", "seq", "total", "len"):
                if a and k in a:
                    r["fields"].append({"name": k.upper(), "value": a[k], "clause": None,
                                        "layer": "app: " + ("lab app header" if k == "frame" else "P2V image_link v2")})
            r["delivered"] = a["payload"] if r["why"] is None else b""
        else:
            r["why"], r["delivered"] = None, ip["payload"]
    done = {r["msdu"] for r in rows if r["step"] == "MSDU complete" and r["why"] is None}
    for r in rows:                         # a held fragment whose MSDU completed reached the app with it
        if r["why"] == "held" and r["msdu"] in done:
            r["why"] = None
        elif r["why"] == "held":
            r["why"] = f"MSDU {r['msdu']} incomplete: a fragment was lost"
    return rows


class Reassembly:
    """The received frames, packet by packet (one cell a packet: the JPEG octets its MPDU carries): what arrived in
    place, 0x80 where its MSDU did not. The cells (the cut as sent) are drawn from the run as sent; a delivered
    fragment is placed by the FRAME (lab app header) and SEQ (image_link) it arrived with, nothing else."""

    def __init__(self, sent: list[bytes]) -> None:
        self.sent = list(sent)
        self.index = {b: i for i, b in enumerate(self.sent)}
        rows = receive(self.sent)
        self.image = all(r["app"] and r["why"] is None for r in rows if r["step"] == "MSDU complete")
        if not self.image:
            rows = receive(self.sent, image=False)
        self.cell: list[tuple[int, int, int]] = []        # packet -> (frame, msdu sequence number, JPEG octets)
        self.parts: dict[int, list[int]] = {}               # frame -> its fragments' keys, in order
        self.chunk: dict[tuple[int, int], int] = {}         # (frame, fragment) -> JPEG octets
        start, held, count = 0, [], 0
        for i, r in enumerate(rows):
            held.append(i)
            if r["step"] != "MSDU complete":
                continue
            if self.image:                                  # the sent run's own header fields, as a receiver reads them
                frame, part, n = r["app"]["frame"], r["app"]["seq"], r["app"]["len"]
            else:                                           # random data: one MSDU, one frame
                frame, part, n, count = count, 0, len(r["delivered"]), count + 1
            self.parts.setdefault(frame, []).append(part)
            self.chunk[frame, part] = n
            off = OVER + (LAB_LEN + HDR_LEN if self.image else 0)     # the JPEG's place in the MSDU
            for j in held:
                b0, b1 = start, start + len(rows[j]["header"] and F.parse(rows[j]["mpdu"])["body"])
                self.cell.append((frame, r["msdu"], max(0, min(b1, off + n) - max(b0, off))))
                start = b1
            held, start = [], 0
        self.layout = {k: [c[2] for c in self.cell if c[0] == k] for k in self.parts}
        self.got: dict[tuple[int, int], bytes] = {}
        self._rx: list[bytes | None] = [None] * len(self.sent)
        self.placed: set[int] = set()                       # the packets placed so far (arrived or lost)

    def frame_of(self, sent: bytes) -> int:
        return self.cell[self.index[sent]][0]

    def add(self, sent: bytes, received: bytes | None) -> int:
        """Place one packet (in packet order); returns the frame its cell belongs to (in the cut as sent). What it
        delivers is placed by the frame and fragment numbers it carries."""
        i = self.index[sent]
        self._rx[i] = received
        self.placed.add(i)
        rows = receive(self._rx[:i + 1], self.image)
        r = rows[-1]
        if r["step"] == "MSDU complete" and r["why"] is None:
            key = (r["app"]["frame"], r["app"]["seq"]) if self.image else (r["msdu"], 0)   # random: MSDU i is frame i
            if self.chunk.get(key) == len(r["delivered"]):
                self.got[key] = r["delivered"]
        return self.cell[i][0]

    def packets(self, k: int) -> list[int]:
        """Frame ``k``'s packets (its cells), as indices into the run as sent."""
        return [i for i, c in enumerate(self.cell) if c[0] == k]

    def arrived(self, k: int) -> int:
        """How many of frame ``k``'s cells have been placed so far (in packet order: the first ones)."""
        return sum(i in self.placed for i in self.packets(k))

    def frame(self, k: int) -> tuple[bytes, list[str]]:
        """(the frame's bytes, each packet's cell "ok" or "lost")."""
        blob = b"".join(self.got.get((k, p), bytes([FILL]) * self.chunk[k, p]) for p in self.parts[k])
        return blob, ["ok" if (k, p) in self.got else "lost" for p in self._cell_parts(k)]

    def _cell_parts(self, k: int) -> list[int]:
        """The fragment key of each of frame ``k``'s cells, in cell order."""
        sns = []
        for f, sn, _ in self.cell:
            if f == k and sn not in sns:
                sns.append(sn)
        by_sn = dict(zip(sns, self.parts[k]))
        return [by_sn[sn] for f, sn, _ in self.cell if f == k]


# -- the sources -------------------------------------------------------------------------------
def builtin() -> dict:
    """{"image": {name: [jpeg, ...]}, "video": {name: [jpeg, ...]}} from vectors/media."""
    index = json.loads((MEDIA / "index.json").read_text())
    return {kind: {name: [(MEDIA / f).read_bytes() for f in e["files"]] for name, e in items.items()}
            for kind, items in index.items()}


def is_jpeg(b: bytes) -> bool:
    return len(b) >= 4 and b[:2] == b"\xff\xd8" and b[-2:] == b"\xff\xd9"


def upload(value: dict) -> tuple[str, list[bytes]]:
    """(kind, frames) of a browser upload {"kind", "frames": [base64 JPEG, ...]}: a file it encoded (image, video)
    or its camera's frames (webcam); ValueError names what is wrong."""
    if not isinstance(value, dict) or value.get("kind") not in SENT:
        raise ValueError("an upload is {kind: image | video | webcam, frames: [base64 JPEG, ...]}")
    raw = value.get("frames")
    if not isinstance(raw, list) or not raw:
        raise ValueError("an upload carries at least one frame")
    if len(raw) > (1 if value["kind"] == "image" else UPLOAD_MAX_FRAMES):
        raise ValueError(f"at most {UPLOAD_MAX_FRAMES} video or camera frames (an image is one)")
    try:
        frames = [base64.b64decode(f, validate=True) for f in raw]
    except (binascii.Error, TypeError, ValueError):
        raise ValueError("a frame is not base64") from None
    if sum(map(len, frames)) > UPLOAD_MAX_BYTES:
        raise ValueError(f"the upload is {sum(map(len, frames))} B; at most {UPLOAD_MAX_BYTES} B")
    if not all(is_jpeg(f) for f in frames):
        raise ValueError("every frame must be one JPEG (the page encodes what you choose)")
    return value["kind"], frames


