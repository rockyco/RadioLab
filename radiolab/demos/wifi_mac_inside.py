# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The MAC RX node opened: the receiving MAC as its stages (mac_rx_stages.json) in two layers, the low MAC (the MPDU
off the air: A-MPDU de-aggregation, FCS, address filter, duplicate detection, Ack/BlockAck) and the high MAC (the MSDU:
reorder, decrypt, defragment, A-MSDU de-aggregation, delivery), each one function of the public model (wifi_media
over radiolab.mac80211), the receiving side of ``wifi_media``.

Every view is computed from the run on screen: the MPDUs as sent (``tx.payload``) and as the RX decoded them
(``rx.bytes``), through the same functions the mac_rx block runs. The code is public, so nothing is curated and no
RTL trace exists here. The framing is read from the run: when every sent MPDU parses, the run carries standard
802.11 QoS Data MPDUs (an image, a video or framed random data); otherwise it is ``FCS only`` (the data and its CRC-32:
the rtl and board runs' framing), and the stages after the FCS say so. A stage this run does not use (reorder without a
Block Ack agreement, CCMP, A-MSDU) says so from the header bits it received.
"""
from __future__ import annotations

import base64
import zlib

import numpy as np

from radiolab.mac80211 import aggregate as AG, ccmp as C, frames as F, sequence as S
from radiolab.mac80211 import timing as T
from . import wifi_mac_layers as L
from . import wifi_media as M

GRAPH = L.load("mac_rx_stages.json")
CODE = {"deaggregate": [M.unwrap, AG.deaggregate, AG.parse_delimiter], "fcs_check": [M.fcs_check],
        "address_filter": [F.by_role, M.parse], "duplicate": [S.DuplicateFilter], "ack": [F.receive, F.build_ack, F.build_ba],
        "reorder": [S.ReorderBuffer], "decrypt": [C.decrypt], "defragment": [M.receive, S.Defragmenter, M.app_check],
        "amsdu_rx": [AG.parse_amsdu], "deliver": [M.Reassembly, M.Reassembly.frame]}
SENT, GOT = "tx.payload", "rx.bytes"
FCS_ONLY = L.StageBlock.FCS_ONLY
NOT_FRAMED = {"address_filter": "no MAC header, no address", "duplicate": "no sequence number",
              "ack": "no Ack Policy", "reorder": "no sequence number", "decrypt": "no CCMP",
              "defragment": "no fragment", "amsdu_rx": "no A-MSDU", "deliver": "one packet is one frame, kept whole or dropped"}
DROPPED = "dropped at the FCS"
NO_BYTES, NO_VERDICT = "not returned", "no verdict"   # a backend that gives verdicts, not the decoded bytes
RTL_ANSWERS = ("Non-HT",)              # the PPDU formats AlgoSilicon's MAC RTL responds to today; the standard names more
OWN = F.show(F.addr(M.BSSID))          # the receiving station: the AP (every MPDU of the link goes To DS)


def _hex(b: bytes) -> str:
    return int.from_bytes(b, "little").to_bytes(4, "big").hex().upper()


def _grid(title, columns, rows, status, keys, packet, basis) -> dict:
    return {"kind": "grid", "basis": basis, "title": title, "columns": columns, "rows": rows, "status": status,
            "mark": keys.index(packet) if packet in keys else None}


class MacInside(L.StageBlock):
    """The MAC RX stage graph's data for one Live session (no lease, no trace: the code is public)."""
    GRAPH, CODE, NOT_FRAMED = GRAPH, CODE, NOT_FRAMED
    ABOUT = ("The receiving MAC's stages, the low MAC (the MPDU off the air) then the high MAC (the MSDU), each one "
             "function of the public 802.11 MAC model, run on the MPDUs of "
             "the run on screen. Click a stage for its views, its </> for its Python.")

    # -- the run -----------------------------------------------------------------------------------------------
    def _run(self) -> dict:
        out = self.live.session._outputs
        sent = {f.meta["packet"]: bytes(np.asarray(f.data, np.uint8)) for f in out.get(SENT, [])}
        cfgs = {f.meta["packet"]: f.meta.get("cfg") for f in out.get(SENT, [])}
        got, basis, held = {}, {}, {}
        for f in out.get(GOT, []):
            got[f.meta["packet"]] = bytes(np.asarray(f.data, np.uint8)) if f.data.size else None
            if not f.data.size and f.meta.get("withheld"):      # not "nothing decoded": the backend keeps the bytes
                held[f.meta["packet"]] = f.meta["withheld"]
            basis[f.meta["packet"]] = f.meta.get("basis", "model")
        framed = bool(sent) and all(M.parse(b) is not None for b in sent.values())
        rows, keys = [], sorted(sent)
        order = [sent[i] for i in keys]
        if framed:
            re_ = M.Reassembly(order)
            rx = M.receive([got.get(i) for i in keys], re_.image)
            tx = M.receive(order, re_.image)
        for n, i in enumerate(keys):
            r = got.get(i)
            if framed:
                x = rx[n]
                rows.append({"packet": i, "mpdu": x["mpdu"], "fcs": x["fcs"], "header": x["header"],
                             "fragment": x["app"], "step": x["step"], "why": x["why"], "fields": x["fields"],
                             "sent_header": tx[n]["header"], "msdu": x["msdu"]})
            else:
                rows.append({"packet": i, "mpdu": r, "fcs": M.fcs_check(r, M.FCS_LEN + 1), "header": None,
                             "fragment": None, "why": DROPPED, "step": None})
        said = {f.meta["packet"]: f.meta.get("row") or {} for f in out.get("compare.result", [])}
        for i in [i for i in held if said.get(i, {}).get("status") == "missed"]:
            del held[i]                     # the backend reports the loss itself: nothing decoded, nothing kept back
        for r in rows:                      # its own FCS verdict stands in for the check: the one the tiles draw
            if r["packet"] in held:
                r["fcs"] = {True: None, False: "FCS mismatch"}.get(said.get(r["packet"], {}).get("fcs_ok"), NO_VERDICT)
        run = {"sent": sent, "got": got, "cfgs": cfgs, "rows": rows, "basis": basis, "framed": framed, "keys": keys,
               "parsed": [], "held": held}
        if framed:
            run["parsed"] = [F.parse(r["mpdu"]) for r in rows if r["header"]]
            run["reasm"], run["as_sent"] = re_, M.Reassembly(order)
            for i in keys:
                run["reasm"].add(sent[i], got.get(i))
                run["as_sent"].add(sent[i], sent[i])
        return run

    @staticmethod
    def _me(run, packet):
        return run["rows"][run["keys"].index(packet)]

    def _held(self, run, stage, packet) -> str | None:
        """Why ``stage`` has nothing to show: it reads received bytes this backend does not return. The FCS check has
        the backend's own verdict, and outside VHT there is no A-MPDU whatever the bytes are."""
        if not run["held"] or stage == "fcs_check" or stage == "deaggregate" and not L.vht(run["cfgs"].get(packet)):
            return None
        return run["held"].get(packet) or next(iter(run["held"].values()))

    # -- low MAC -----------------------------------------------------------------------------------------------
    def _deaggregate(self, run, packet, basis):
        cfg, psdu = run["cfgs"].get(packet), run["got"].get(packet)
        if not L.vht(cfg):
            fmt = cfg.get("format", "?") if isinstance(cfg, dict) else "raw"
            return [L.note(f"No A-MPDU in this run: the {fmt} PSDU is the MPDU itself (no delimiter to walk). Every "
                           "VHT PSDU is an A-MPDU: set TX-PHY format VHT to see its de-aggregation.", basis)]
        if psdu is None:
            return [L.note(f"packet {packet}: nothing decoded, no A-MPDU to walk", basis)]
        rows, n = L.delimiters(psdu)
        d = AG.deaggregate(psdu, vht=True)
        return [_grid(f"packet {packet}: delimiters as received ({len(psdu)} octets)",
                      ["offset", "EOF", "length", "CRC-8", "signature", "result"], rows,
                      ["fail" if r[-1].startswith("invalid") else "ok" for r in rows], [], packet, basis),
                {"kind": "table", "basis": basis, "title": f"packet {packet}: de-aggregation",
                 "rows": [["MPDUs found", n], ["invalid delimiters skipped", len(d["skipped"])],
                          ["EOF padding delimiters", d["padding"]], ["walk ended", d["reason"] or "at the end"]]}]

    def _fcs_check(self, run, packet, basis):
        rows, status = [], []
        for r in run["rows"]:
            m = r["mpdu"]
            fcs, crc = (_hex(m[-4:]), _hex(zlib.crc32(m[:-4]).to_bytes(4, "little"))) if m and len(m) > 4 else ("-", "-")
            n = NO_BYTES if r["packet"] in run["held"] else len(m) if m else 0
            rows.append([r["packet"], n, fcs, crc, "pass" if r["fcs"] is None else r["fcs"]])
            status.append("ok" if r["fcs"] is None else "" if r["fcs"] == NO_VERDICT else "fail")
        me = rows[run["keys"].index(packet)]
        why = run["held"].get(packet)
        said = [L.note(f"The result is the receiver's own FCS verdict: {why}.", basis)] if why else []
        return said + [_grid("FCS per MPDU", ["packet", "bytes", "FCS", "CRC-32", "result"], rows, status, run["keys"],
                             packet, basis),
                {"kind": "table", "basis": basis, "title": f"packet {packet}",
                 "rows": [["bytes", me[1]], ["FCS received", me[2]], ["CRC-32 computed", me[3]], ["result", me[4]]]}]

    def _address_filter(self, run, packet, basis):
        rows, status = [], []
        for r in run["rows"]:
            h = r["header"]
            rows.append([r["packet"]] + ([h["addr1"], h["addr2"], "yes" if h["addr1"] == OWN else "no"] if h
                                         else ["-", "-", DROPPED]))
            status.append("ok" if h and h["addr1"] == OWN else "fail")
        me = self._me(run, packet)
        views = [_grid(f"Address 1 (RA) against this station ({OWN}, the AP)",
                       ["packet", "RA (Address 1)", "TA (Address 2)", "RA is this station"], rows, status, run["keys"],
                       packet, basis)]
        if me["header"]:
            roles = F.by_role(F.parse(me["mpdu"]))
            views.append(L.field_view([[f"Address {j + 1}: {role}", a, L.size(6), L.MACL]
                                       for j, (role, a) in enumerate(roles.items())],
                                      f"packet {packet}: addresses by role (To DS 1, From DS 0)", basis))
        views.append(L.note("The receive step keeps every intact QoS Data MPDU: the lab has one link and every MPDU "
                            "is addressed to the AP, so no frame is dropped here; the column above is the comparison "
                            "an address filter makes. The parse step (</>) also requires this link's TA.", basis))
        return views

    def _duplicate(self, run, packet, basis):
        rows, status = [], []
        for r in run["rows"]:
            h = r["header"]
            res = DROPPED if not h else "duplicate: discarded" if r["step"] == "duplicate" else "new"
            rows.append([r["packet"]] + ([h["addr2"], h["sequence"], h["fragment"], h["retry"]] if h else ["-"] * 4)
                        + [res])
            status.append("ok" if res == "new" else "fail")
        return [_grid("duplicate detection: (TA, Sequence Number, Fragment Number) of a Retry MPDU against the last "
                      "one received", ["packet", "TA", "sequence", "fragment", "Retry", "result"], rows, status,
                      run["keys"], packet, basis)]

    def _ack(self, run, packet, basis):
        rows, status, names = [], [], {v: k for k, v in F.ACK_POLICY.items()}
        for r in run["rows"]:
            p = F.parse(r["mpdu"]) if r["header"] else None
            pol = p.get("ack_policy") if p else None
            owed = F.receive(p, OWN) if p else None
            resp = ("none: " + DROPPED if owed is None else f"{owed['respond']} after SIFS" if owed["respond"] else
                    "none: " + owed["why"])
            rows.append([r["packet"], names.get(pol, "-"), resp])
            status.append("ok" if pol is not None else "fail")
        n, ba = len(run["parsed"]), sum(1 for p in run["parsed"] if p.get("ack_policy") == 3)
        views = [_grid("the response each MPDU earns by the standard", ["packet", "Ack Policy", "response"], rows,
                       status, run["keys"], packet, basis), L.note(self._rtl_answers(run), basis)]
        h = self._me(run, packet)["header"]
        if h:
            d = T.response_duration(h["duration"])                       # 9.2.5.7
            ext = T.signal_ext_us()
            views.append(L.field_view(L.mac_rows(F.build_ack(h["addr2"], d)),
                                      f"packet {packet}: its Ack (RA = the MPDU's TA; Duration = {h['duration']} - SIFS "
                                      f"{T.sifs_us()} - Ack {M.ACK_US}" + (f" - signal extension {ext}" if ext else "")
                                      + f" us; {T.BAND.replace('GHz', ' GHz')})", basis))
        else:
            views.append(L.note(f"packet {packet}: no Ack, the MPDU failed its FCS; the sender's Ack timeout expires and "
                                "it backs off with a doubled window", basis))
        views.append(L.note(f"BlockAck: Ack Policy Block Ack on {ba} of the {n} MPDUs received intact, so no BlockAck "
                            "is sent in this run (frames.build_ba builds one under a Block Ack agreement).", basis))
        return views

    @staticmethod
    def _rtl_answers(run) -> str:
        """What AlgoSilicon's MAC RTL does with this run's PPDUs, beside the standard's answer above."""
        fmts = [cfg.get("format", "?") if isinstance(cfg := run["cfgs"].get(k), dict) else "?" for k in run["keys"]]
        n = sum(f in RTL_ANSWERS for f in fmts)
        return (f"The responses above are the standard's, computed by the model. AlgoSilicon's MAC RTL today responds to "
                f"{' and '.join(RTL_ANSWERS)} PPDUs only: {n} of this run's {len(fmts)} packets "
                f"({', '.join(dict.fromkeys(fmts))}). It sends no Ack to an HT or VHT PPDU, and no BlockAck.")

    # -- high MAC ----------------------------------------------------------------------------------------------
    def _reorder(self, run, packet, basis):
        n, ba = len(run["parsed"]), sum(1 for p in run["parsed"] if p.get("ack_policy") == 3)
        done = [r["msdu"] for r in run["rows"] if r["step"] == "MSDU complete"]
        return [L.note(f"No reordering in this run: Ack Policy Block Ack on {ba} of the {n} MPDUs received intact (no "
                       "Block Ack agreement), so each MSDU goes up as it completes; the model's reorder buffer is "
                       "sequence.ReorderBuffer (</>).", basis),
                {"kind": "table", "basis": basis, "title": "MSDUs in the order they went up",
                 "rows": [["sequence numbers", ", ".join(map(str, done)) or "none"]]}]

    def _decrypt(self, run, packet, basis):
        n, on = len(run["parsed"]), L.bit_count(run["parsed"], "protected")
        return [L.note(f"No decryption in this run: Protected Frame (Frame Control bit 14) is set on {on} of the {n} "
                       "MPDUs received intact; the model's CCMP decapsulation is ccmp.decrypt (</>).", basis)]

    def _defragment(self, run, packet, basis):
        rows, status = [], []
        for r in run["rows"]:
            f, h = r["fragment"] or {}, r["header"] or {}
            rows.append([r["packet"], h.get("sequence", "-"), h.get("fragment", "-"), h.get("more_frag", "-"),
                         r.get("step") or "-", f.get("frame", "-"), f.get("seq", "-"), f.get("total", "-"),
                         f.get("len", "-"), "pass" if r["why"] is None else r["why"]])
            status.append("ok" if r["why"] is None else "fail")
        me = self._me(run, packet)
        views = [_grid("Defragmentation, IPv4/UDP and the image-link fragment per MPDU",
                       ["packet", "MSDU (MAC)", "fragment (MAC)", "more frag (MAC)", "MAC step",
                        "frame number (lab header)", "fragment (image-link)", "fragments (image-link)",
                        "length (image-link)", "result"], rows, status, run["keys"], packet, basis)]
        if me["header"]:
            up = [[L.field(f["name"]), f["value"].hex(" ") if isinstance(f["value"], bytes) else f["value"],
                   L.size(f["length"]) if "length" in f else L.size(M.LAB_LEN if f["name"] == "FRAME" else 2),
                   L.LAYERS.get(f["layer"], f["layer"])] for f in me["fields"] if f["layer"] != "MAC"]
            result = rows[run["keys"].index(packet)][-1]
            views.append(L.field_view(L.mac_rows(me["mpdu"]) + up + [["result", result, "-", "-"]],
                                      f"packet {packet}: every field by layer", basis))
        return views

    def _amsdu_rx(self, run, packet, basis):
        n, on = len(run["parsed"]), L.bit_count(run["parsed"], "amsdu")
        return [L.note(f"No A-MSDU in this run: A-MSDU Present (QoS Control bit 7) is set on {on} of the {n} MPDUs "
                       "received intact, so each MSDU is the body itself; the model's A-MSDU split is "
                       "aggregate.parse_amsdu (</>).", basis)]

    def _deliver(self, run, packet, basis):
        re_ = run["reasm"]
        k = re_.frame_of(run["sent"][packet])
        frames = [{"frame": f, "cells": re_.frame(f)[1]} for f in sorted(re_.layout)]
        got, states = re_.frame(k)
        sizes, (sent, _) = re_.layout[k], run["as_sent"].frame(k)
        diff = next((i for i, (a, b) in enumerate(zip(sent, got)) if a != b), None)
        lost = sum(n for s, n in zip(states, sizes) if s == "lost")
        views = [{"kind": "fragmap", "basis": basis, "title": "fragment map per frame", "frames": frames, "mark": k},
                 {"kind": "table", "basis": basis, "title": f"frame {k} (packet {packet}): rebuilt against sent",
                  "rows": [["fragments arrived", f"{states.count('ok')} of {len(states)}"],
                           ["bytes filled with 0x80", lost], ["frame bytes", sum(sizes)],
                           ["identical to the frame sent", diff is None],
                           ["first differing byte", "-" if diff is None else diff]]}]
        if not M.is_jpeg(sent):
            return views
        b64 = lambda b: base64.b64encode(b).decode()  # noqa: E731
        return [{"kind": "media", "basis": "model", "title": f"frame {k} as sent", "data": b64(sent)},
                {"kind": "media", "basis": basis, "title": f"frame {k} as rebuilt", "data": b64(got),
                 "fragments": states}] + views

    # -- the nodes' mini-plots -------------------------------------------------------------------------------------
    def _mini(self, run, stage, packet) -> dict:
        rows, n = run["rows"], len(run["parsed"])
        if not rows:
            return {"kind": "text", "t": "no MPDUs in this run"}
        bits = {"fcs_check": lambda r: r["fcs"] is None, "ack": lambda r: bool(r["header"]),
                "address_filter": lambda r: bool(r["header"]) and r["header"]["addr1"] == OWN,
                "defragment": lambda r: r["why"] is None}
        if stage == "fcs_check" and all(r["fcs"] == NO_VERDICT for r in rows):
            return {"kind": "text", "t": "no FCS verdict on this backend"}
        if stage in bits:
            return {"kind": "bits", "b": [int(bits[stage](r)) for r in rows]}
        off = {"decrypt": ("protected", "Protected", "nothing to decrypt"),
               "amsdu_rx": ("amsdu", "A-MSDU Present", "no subframes to split")}
        if stage in off and not L.bit_count(run["parsed"], off[stage][0]):
            sub, bit, why = off[stage]
            return L.unused(f"{bit} is 0 on all {n} MPDUs received: {why}")
        if stage == "deaggregate" and not any(L.vht(c) for c in run["cfgs"].values()):
            return L.unused("no A-MPDU: outside VHT the PSDU is the MPDU itself (no delimiter)")
        if stage == "reorder":
            return L.unused("no Block Ack agreement: the lab acknowledges each MPDU on its own, so nothing is reordered")
        text = {"deaggregate": lambda: ("A-MPDU (VHT)" if any(L.vht(c) for c in run["cfgs"].values())
                                        else "no A-MPDU (not VHT)"),
                "duplicate": lambda: f"{sum(r['step'] == 'duplicate' for r in rows)} duplicates of {n}",
                "reorder": lambda: "no Block Ack agreement",
                "decrypt": lambda: f"off: Protected on {L.bit_count(run['parsed'], 'protected')} of {n}",
                "amsdu_rx": lambda: f"off: A-MSDU Present on {L.bit_count(run['parsed'], 'amsdu')} of {n}"}
        if stage in text:
            return {"kind": "text", "t": text[stage]()}
        re_ = run["reasm"]
        k = re_.frame_of(run["sent"][packet]) if packet in run["sent"] else min(re_.layout)
        st = re_.frame(k)[1]
        return {"kind": "text", "t": f"frame {k}: {st.count('ok')}/{len(st)} fragments"}
