# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""What the two MAC blocks opened share (TX MAC ``mac``: wifi_mac_tx_inside; RX MAC ``mac_rx``: wifi_mac_inside).

Each opens into a layered stage graph (models/wifi/mac_{tx,rx}_stages.json): every stage is tagged ``layer`` "high"
(the MSDU side) or "low" (the MPDU side) and the page draws each layer as one labelled band. Every view is read from
the bytes of the run on screen through the public model (radiolab.mac80211 and wifi_media); a stage the model does not
do in this run says so, read from the run's own header bits. Every header view is a field-by-layer table: field,
value, bits/octets and layer.
"""
from __future__ import annotations

import binascii
import json
from pathlib import Path

import numpy as np

from radiolab.mac80211 import encap as E, frames as F, timing as T
from radiolab.models.wifi.channel import FS
from ..flow import words as WD
from . import wifi_media as M

MODELS = Path(__file__).resolve().parents[1] / "models" / "wifi"
MACL, APP_LAB, APP_LINK, APP_RAW = "802.11 MAC", "app: lab app header", "app: P2V image-link v2", "app: random data"
FRAMED_PRESET = "mac_fragmentation"      # the public preset whose run sends 802.11 frames
LAYERS = {"MAC": MACL, "LLC-SNAP": "LLC/SNAP", "IPv4": "IPv4", "UDP": "UDP"}
COLUMNS = ["field", "value", "bits/octets", "layer"]
NAMES = {"duration": "Duration/ID", "addr1": "Address 1 (RA)", "addr2": "Address 2 (TA)", "addr3": "Address 3",
         "addr4": "Address 4", "sequence_number": "Sequence Number", "fragment_number": "Fragment Number",
         "frame_body": "Frame Body"}
FC_BITS = (("type", 2), ("subtype", 4), ("to_ds", 1), ("from_ds", 1), ("more_frag", 1), ("retry", 1), ("protected", 1))
QOS_BITS = (("tid", 4), ("ack_policy", 2), ("amsdu", 1))
SUB_BITS = {"sequence_number": 12, "fragment_number": 4}


def load(name: str) -> dict:
    return json.loads((MODELS / name).read_text())


def size(octets: int | None = None, bits: int | None = None) -> str:
    return f"{bits} bit{'s' * (bits != 1)}" if bits is not None else f"{octets} octet{'s' * (octets != 1)}"


def field_view(rows: list[list], title: str, basis: str) -> dict:
    return {"kind": "grid", "basis": basis, "title": title, "columns": COLUMNS, "rows": rows,
            "status": ["" for _ in rows], "mark": None}


def note(text: str, basis: str = "model") -> dict:
    return {"kind": "note", "basis": basis, "text": text}


def _show(v):
    return v.hex(" ") if isinstance(v, (bytes, bytearray)) else v


# -- field-by-layer rows ---------------------------------------------------------------------------------------------
# the encapsulation and app-header fields as a visitor reads them (any other name: its words, underscores as spaces)
FIELD_WORDS = {"llc_snap": "LLC/SNAP", "ethertype": "EtherType", "version_ihl": "version / header length",
               "ident": "identification", "ttl": "time to live", "src": "source", "dst": "destination",
               "src_port": "source port", "dst_port": "destination port", "udp_length": "UDP length",
               "udp_checksum": "UDP checksum", "FRAME": "frame number", "SEQ": "sequence number",
               "to_ds": "To DS", "from_ds": "From DS", "more_frag": "More Fragments", "tid": "TID",
               "ack_policy": "Ack Policy", "amsdu": "A-MSDU present"}


def field(name: str) -> str:
    """A header field's name in words."""
    return WD.phrase(name, FIELD_WORDS)


def mac_rows(mpdu: bytes) -> list[list]:
    """The MAC header and FCS of ``mpdu``, Frame Control and QoS Control with their subfields."""
    p, rows = F.parse(mpdu), []
    for f in p["fields"]:
        n, v = f["name"], f["value"]
        if n == "frame_control":
            fc = F.parse_fc(v)
            rows += [["Frame Control", f"0x{v:04X}", size(bits=16), MACL]]
            rows += [[f"  {field(k)}", fc[k], size(bits=b), MACL] for k, b in FC_BITS]
        elif n == "qos_control":
            q = F.parse_qos(v)
            rows += [["QoS Control", f"0x{v:04X}", size(bits=16), MACL]] + [[f"  {field(k)}", q[k], size(bits=b), MACL]
                                                                           for k, b in QOS_BITS]
        elif n == "frame_body":
            rows.append([NAMES[n], f"{f['length']} octets", size(f["length"]), MACL])
        else:
            rows.append([NAMES.get(n, n), _show(v), size(bits=SUB_BITS[n]) if n in SUB_BITS else size(f["length"]),
                         LAYERS.get(f["layer"], f["layer"])])
    if len(mpdu) >= 4:
        fcs = int.from_bytes(mpdu[-4:], "little")
        rows.append(["FCS", f"0x{fcs:08X} ({'pass' if F.fcs_ok(mpdu) else 'mismatch'})", size(4), MACL])
    return rows


def app_rows(d: bytes, image: bool) -> list[list]:
    """The app layer of a UDP payload: the lab app header and the image_link v2 fragment, or random data."""
    if not image:
        return [["payload", f"{len(d)} octets", size(len(d)), APP_RAW]]
    rows = [["FRAME", int.from_bytes(d[:M.LAB_LEN], "little"), size(M.LAB_LEN), APP_LAB]]
    b = d[M.LAB_LEN:]
    if len(b) < M.HDR_LEN + M.CRC_LEN:
        return rows + [["(short)", f"{len(b)} octets", size(len(b)), APP_LINK]]
    n = int.from_bytes(b[6:8], "little")
    rows += [["MAGIC", b[:2].hex(" "), size(2), APP_LINK]]
    rows += [[k, int.from_bytes(b[i:i + 2], "little"), size(2), APP_LINK] for k, i in (("SEQ", 2), ("TOTAL", 4), ("LEN", 6))]
    rows.append(["payload (JPEG)", f"{len(b) - M.HDR_LEN - M.CRC_LEN} octets", size(len(b) - M.HDR_LEN - M.CRC_LEN),
                 APP_LINK])
    crc, got = binascii.crc32(b[:-4]) & 0xFFFFFFFF, int.from_bytes(b[-4:], "little")
    rows.append(["CRC-32", f"0x{got:08X} ({'pass' if crc == got and M.HDR_LEN + n + M.CRC_LEN == len(b) else 'fail'})",
                 size(4), APP_LINK])
    return rows


def msdu_rows(msdu: bytes, image: bool) -> list[list]:
    """LLC/SNAP, IPv4, UDP and the app layer of an MSDU."""
    llc = E.parse_llc(msdu)
    rows = [[field(f["name"]), _show(f["value"]), size(f["length"]), LAYERS.get(f["layer"], f["layer"])] for f in llc["fields"]]
    if not llc["ok"]:
        return rows + [["(fault)", llc["reason"], "-", "LLC/SNAP"]]
    ip = E.parse_ipv4_udp(llc["payload"], E.LLC_LEN)
    rows += [[field(f["name"]), _show(f["value"]), size(f["length"]), LAYERS.get(f["layer"], f["layer"])] for f in ip["fields"]]
    if not ip["ok"]:
        return rows + [["(fault)", ip["reason"], "-", "IPv4/UDP"]]
    return rows + app_rows(ip["payload"], image)


# -- the run as sent -------------------------------------------------------------------------------------------------
def sent_run(live) -> dict:
    """The run's PSDUs as sent (``tx.payload``) with their cfg and airtime, each MPDU parsed, and the MSDUs they carry
    (the sent fragments joined by the model's own defragmenter)."""
    out = live.session._outputs
    frames = sorted(out.get("tx.payload", []), key=lambda f: f.meta["packet"])
    psdus = [bytes(np.asarray(f.data, np.uint8)) for f in frames]
    air = {f.meta["packet"]: f.meta.get("sample_count") for f in out.get("tx.samples", [])}
    keys = [f.meta["packet"] for f in frames]
    framed = bool(psdus) and all(M.parse(b) is not None for b in psdus)
    run = {"keys": keys, "psdus": psdus, "cfgs": [f.meta.get("cfg") for f in frames], "framed": framed,
           "airtime_us": [1e6 * (air.get(k) or 0) / FS for k in keys], "mpdus": [M.unwrap(b) for b in psdus],
           "parsed": [], "msdu_of": [], "msdus": {}, "image": False}
    if framed:
        from radiolab.mac80211 import sequence as S
        run["image"] = M.Reassembly(psdus).image
        defrag = S.Defragmenter()
        for m in run["mpdus"]:
            p = F.parse(m)
            run["parsed"].append(p)
            run["msdu_of"].append(p["seq"])
            whole, _ = defrag.add(p)
            if whole is not None:
                run["msdus"][p["seq"]] = whole
    return run


def vht(cfg) -> bool:
    return isinstance(cfg, dict) and cfg.get("format") == "VHT"


# -- channel access --------------------------------------------------------------------------------------------------
def access_events(airtime_us: list[float], acked: list[bool], seed: int) -> list[dict]:
    """The EDCA event list of this run's packets sent one after another by one station (timing.access): AC from the
    link's TID, each packet one attempt, acknowledged when ``acked``."""
    attempts = [{"airtime_us": a, "ok": ok, "ack_us": M.ACK_US} for a, ok in zip(airtime_us, acked)]
    return T.access(attempts, T.TID_AC[M.TID], seed=seed)


def timeline(events: list[dict], k: int, duration: int | None, basis: str) -> dict:
    """One attempt's exchange as lanes of [start, end, label] in us: this station (AIFS, backoff, data), the
    receiver (SIFS, Ack) and a third station's NAV set from the data frame's Duration."""
    ev = {e["event"]: e for e in events if e.get("attempt") == k}
    aifs, bo, tx = ev["aifs"], ev["backoff"], ev["tx"]
    b = T.ifs()
    sifs, ext = b["sifs_us"], tx.get("ext_us", 0)
    end = tx["t_us"] + tx["airtime_us"]
    me = [[aifs["t_us"], aifs["t_us"] + aifs["us"], f"AIFS {aifs['us']} us"],
          [bo["t_us"], tx["t_us"], f"backoff {bo['slots']} x {b['slot_us']} us"],
          [tx["t_us"], end, f"data {tx['airtime_us']:.0f} us"]]
    if ext:
        me.append([end, end + ext, f"signal extension {ext} us"])
    end += ext
    rx = ([[end, end + sifs, f"SIFS {sifs} us"], [end + sifs, end + sifs + M.ACK_US, "Ack"]]
          + ([[end + sifs + M.ACK_US, end + sifs + M.ACK_US + ext, f"signal extension {ext} us"]] if ext else [])
          if "ack" in ev else [[end, end + sifs, "no Ack"]])
    lanes = [{"lane": "this station (TX)", "segs": me}, {"lane": "receiver", "segs": rx}]
    nav = T.nav({"duration": duration, "addr1": None}, end) if duration is not None else None
    lanes.append({"lane": "other station: NAV", "segs": [[end, nav["until_us"], f"NAV {nav['duration']} us"]] if nav else []})
    return {"kind": "timeline", "basis": basis, "title": f"packet {k}: channel access (us; {T.ifs_label()})", "unit": "us",
            "lanes": lanes}


# -- a block opened into its stages -----------------------------------------------------------------------------------
class StageBlock:
    """A MAC block's stage graph for one Live session (no lease, no trace: the code is public). A subclass sets
    GRAPH, CODE, ABOUT, NOT_FRAMED (stage -> what an unframed run lacks) and defines ``_run`` and ``_<stage>``."""
    GRAPH: dict = {}
    CODE: dict = {}
    ABOUT = ""
    NOT_FRAMED: dict = {}
    FCS_ONLY = "the run's framing is raw PSDU (no MAC header): the data and its CRC-32: {what}"

    def __init__(self, live) -> None:
        self.live = live

    def graph(self) -> dict:
        nodes = [{**n, "model": [f"{f.__module__.rsplit('.', 1)[-1]}.{f.__qualname__}" for f in self.CODE[n["id"]]]}
                 for n in self.GRAPH["nodes"]]
        return {"schema": "radiolab.stagegraph/1", "nodes": nodes, "edges": self.GRAPH["edges"],
                "layers": self.GRAPH["layers"], "traces": False, "about": self.ABOUT}

    def _run(self) -> dict:
        raise NotImplementedError

    def _held(self, run: dict, stage: str, packet: int) -> str | None:
        """Why ``stage`` cannot be shown on this backend (the bytes it reads are not returned), else None."""
        return None

    def _elsewhere(self) -> str | None:
        """Why this session does not hold the packets the page shows (the streaming backend's ``stage_samples``: a
        board's packets are computed on the board, its stream leaves the session as it was), else None."""
        return self.live.stage_samples(self.live.streaming())

    def view(self, packet: int, stage: str) -> dict:
        if stage not in self.CODE:
            raise KeyError(f"no stage {stage!r} in this stage graph")
        why = self._elsewhere()
        if why:     # the packets on screen are not this session's (a board's): every stage says why, as the RX-PHY's do
            return {"stage": stage, "packet": packet, "lease": "no gateway", "views": [note(why, "none")], "bases": ["none"]}
        run = self._run()
        if packet not in run["keys"]:
            raise KeyError(f"no packet {packet} in this session")
        basis = run.get("basis", {}).get(packet, "model")
        if stage in self.NOT_FRAMED and not run["framed"]:
            views = [note(self.FCS_ONLY.format(what=self.NOT_FRAMED[stage]), basis)]
        elif held := self._held(run, stage, packet):
            views = [note(f"This stage reads the received bytes, and there are none to read: {held}.", basis)]
        else:
            views = getattr(self, "_" + stage)(run, packet, basis)
        return {"stage": stage, "packet": packet, "lease": "no gateway", "views": views,
                "bases": sorted({v["basis"] for v in views})}

    def minis(self, packet: int) -> dict:
        """{stage: mini} for one packet: a plot, or {"unused": why} for a stage this run does not exercise (the stage
        graph draws it as a "not used in this run" chip, the reason its tooltip)."""
        why = self._elsewhere()
        if why:
            return {"packet": packet, "minis": {s: {"kind": "text", "t": why} for s in self.CODE}, "rtl": {}, "held": []}
        run = self._run()
        out = {s: unused(f"raw PSDU framing (no MAC header): {self.NOT_FRAMED[s]}") for s in self.NOT_FRAMED
               if not run["framed"]}
        for s in self.CODE:
            if s not in out:
                out[s] = ({"kind": "text", "t": "the received bytes are not returned"} if self._held(run, s, packet)
                          else self._mini(run, s, packet))
        return {"packet": packet, "minis": out, "rtl": {}, "held": [], **({"hint": h} if (h := self._hint(out)) else {})}

    def _hint(self, out: dict) -> str:
        """Where a visitor sees more of the stages at work, when this run leaves most of them unused: the preset that
        sends 802.11 frames (nothing when this server has no such preset)."""
        idle, preset = sum("unused" in m for m in out.values()), self.live.presets().get(FRAMED_PRESET)
        if 2 * idle <= len(out) or preset is None:
            return ""
        return (f"{idle} of these {len(out)} stages have nothing to do in this run: it sends bare data, without 802.11 "
                f"frames. The preset “{json.loads(Path(preset).read_text())['title']}” above the chain sends frames, "
                "and uses more of them.")

    def _mini(self, run, stage, packet) -> dict:
        raise NotImplementedError

    def api(self, method: str, kind: str, q: dict):
        """(status, json) for this block's graph, view and minis."""
        if kind == "graph" and method == "GET":
            return 200, {**self.graph(), "lease": "no gateway", "traced": []}
        if kind == "view" and method == "GET":
            return 200, self.view(int(q["packet"]), q["stage"])
        if kind == "minis" and method == "GET":
            return 200, self.minis(int(q["packet"]))
        return None


def unused(why: str) -> dict:
    """The mini of a stage this run does not exercise: data, not text, so the page draws it as a chip."""
    return {"unused": why}


def bit_count(parsed: list[dict], sub: str) -> int:
    """How many of the run's MPDUs have the header subfield ``sub`` (a Frame Control flag or a QoS Control subfield)
    set."""
    return sum(1 for p in parsed if p.get("ok") and p.get(sub))


def delimiters(psdu: bytes) -> tuple[list[list], int]:
    """Every 4-octet step of a VHT A-MPDU as a receiver walks it (aggregate.parse_delimiter): [offset, EOF, length,
    CRC-8, signature, what it is]; an invalid delimiter is skipped 4 octets on, as aggregate.deaggregate does."""
    from radiolab.mac80211 import aggregate as AG
    rows, pos, n = [], 0, 0
    while pos + AG.DELIM_LEN <= len(psdu):
        d = AG.parse_delimiter(psdu[pos:pos + AG.DELIM_LEN], vht=True)
        rows.append([pos, d["eof"], d["length"], f"0x{d['crc']:02X}", f"0x{d['signature']:02X}",
                     ("MPDU" if d["length"] else "padding") if d["valid"] else "invalid: skipped"])
        step = AG.DELIM_LEN + (d["length"] if d["valid"] else 0)
        pos, n = pos + step + (-step) % 4, n + bool(d["valid"] and d["length"])
    return rows, n
