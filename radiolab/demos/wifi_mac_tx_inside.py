# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The MAC TX node opened: the sending MAC as its stages (mac_tx_stages.json) in two layers, the high MAC (the MSDU:
its layers, A-MSDU, sequence number, fragmentation, CCMP) and the low MAC (the MPDU: header + FCS, A-MPDU, channel
access), each one function of the public model (wifi_media over radiolab.mac80211).

Every view is read from the run on screen: the PSDUs as sent (``tx.payload``), their airtime (``tx.samples``), the
MSDUs they carry (the sent fragments joined by the model's defragmenter) and, for the Ack in the access timeline,
whether the RX's copy passed its FCS (``rx.bytes``). A stage this run does not use (A-MSDU, CCMP, A-MPDU outside VHT)
says so, from the header bits of the MPDUs sent.
"""
from __future__ import annotations

import numpy as np

from radiolab.mac80211 import aggregate as AG, ccmp as C, encap as E, frames as F, sequence as S, timing as T
from . import wifi_mac_layers as L
from . import wifi_media as M

GRAPH = L.load("mac_tx_stages.json")
CODE = {"msdu_in": [M.msdu, M.lab_header, M.media.fragments, E.llc_snap, E.ipv4, E.udp], "amsdu_tx": [AG.amsdu],
        "sequence": [M.mpdus], "fragment_tx": [S.fragment, S.fragment_size, M.threshold], "ccmp_tx": [C.encrypt],
        "mpdu": [F.build_data, F.fcs], "ampdu": [AG.ampdu, AG.delimiter, AG.crc8],
        "access": [T.access, T.nav, T.contention_window, T.aifs_us]}
NOT_FRAMED = {"msdu_in": "no MSDU: no LLC/SNAP, IPv4, UDP or app layer", "amsdu_tx": "no A-MSDU",
              "sequence": "no sequence number", "fragment_tx": "no 802.11 fragmentation", "ccmp_tx": "no CCMP",
              "ampdu": "no A-MPDU", "access": "no MAC header, so no Duration (NAV) and no Ack"}
DELIM = "802.11 MAC"



AC_WORDS = {"AC_BK": "background", "AC_BE": "best effort", "AC_VI": "video", "AC_VO": "voice"}


def _ac_words(ac: str) -> str:
    """An access category as a visitor reads it: 'video (AC VI)', never the code's AC_VI."""
    return f"{AC_WORDS.get(ac, ac)} ({ac.replace('_', ' ')})"

def _acked(rx, row: dict) -> bool | None:
    """Whether the RX's copy of a packet passed its FCS (so the receiver sent the Ack): from its bytes where the
    backend returns them, else the backend's own FCS verdict (``row["fcs_ok"]``, the row Compare and the MAC RX tiles
    read: a verdicts-only RTL result); None where neither is known."""
    if rx is not None and rx.data.size:
        return M.fcs_check(M.unwrap(bytes(np.asarray(rx.data, np.uint8)))) is None
    ok = row.get("fcs_ok")
    return ok if isinstance(ok, bool) else (False if rx is not None and not rx.meta.get("withheld") else None)


ACK_WORDS = {True: "yes", False: "no: the RX-PHY's copy failed its FCS", None: "not known: this backend reports no FCS verdict"}


class MacTxInside(L.StageBlock):
    """The MAC TX stage graph's data for one Live session."""
    GRAPH, CODE, NOT_FRAMED = GRAPH, CODE, NOT_FRAMED
    ABOUT = ("The sending MAC's stages, the high MAC (the MSDU) above the low MAC (the MPDU on the air), each one "
             "function of the public 802.11 MAC model, read from the PSDUs of "
             "the run on screen. Click a stage for its views, its </> for its Python.")

    def _run(self) -> dict:
        run = L.sent_run(self.live)
        out = self.live.session._outputs
        got = {f.meta["packet"]: f for f in out.get("rx.bytes", [])}
        rows = {f.meta["packet"]: f.meta.get("row") or {} for f in out.get("compare.result", [])}
        run["acked"] = [_acked(got.get(k), rows.get(k, {})) for k in run["keys"]]
        return run

    def _at(self, run, packet):
        return run["keys"].index(packet)

    @staticmethod
    def _grid(title, columns, rows, mark, basis, status=None) -> dict:
        return {"kind": "grid", "basis": basis, "title": title, "columns": columns, "rows": rows,
                "status": status or ["ok"] * len(rows), "mark": mark}

    # -- high MAC ----------------------------------------------------------------------------------------------------
    def _msdu_in(self, run, packet, basis):
        i, rows = self._at(run, packet), []
        for sn, msdu in run["msdus"].items():
            packets = [k for k, s in zip(run["keys"], run["msdu_of"]) if s == sn]
            rows.append([sn, len(msdu), ", ".join(map(str, packets))])
        sn = run["msdu_of"][i]
        mark = list(run["msdus"]).index(sn) if sn in run["msdus"] else None
        views = [self._grid("MSDUs handed to the MAC", ["MSDU (sequence number)", "octets", "packets (MPDUs)"], rows,
                            mark, basis)]
        if sn in run["msdus"]:
            views.append(L.field_view(L.msdu_rows(run["msdus"][sn], run["image"]),
                                      f"MSDU {sn} (packet {packet}): every field by layer", basis))
        return views

    def _amsdu_tx(self, run, packet, basis):
        n, on = len(run["parsed"]), L.bit_count(run["parsed"], "amsdu")
        return [L.note(f"A-MSDU is off in this run: A-MSDU Present (QoS Control bit 7) is set on {on} of the {n} MPDUs "
                       "sent, so each MPDU body carries one MSDU or one fragment of one. The model's A-MSDU is "
                       "aggregate.amsdu (</>); the lab's MAC has no A-MSDU knob.", basis)]

    def _sequence(self, run, packet, basis):
        i, rows = self._at(run, packet), []
        for sn in run["msdus"]:
            frags = [p["frag"] for p, s in zip(run["parsed"], run["msdu_of"]) if s == sn]
            rows.append([sn, len(frags), ", ".join(str(k) for k, s in zip(run["keys"], run["msdu_of"]) if s == sn)])
        p = run["parsed"][i]
        sc = F.seq_control(p["seq"], p["frag"])
        mark = list(run["msdus"]).index(p["seq"]) if p["seq"] in run["msdus"] else None
        return [self._grid("sequence number per MSDU (modulo 4096)", ["sequence number", "fragments", "packets"], rows,
                           mark, basis),
                L.field_view([["Sequence Control", f"0x{sc:04X}", L.size(bits=16), L.MACL],
                              ["  Sequence Number", p["seq"], L.size(bits=12), L.MACL],
                              ["  Fragment Number", p["frag"], L.size(bits=4), L.MACL]],
                             f"packet {packet}: Sequence Control", basis)]

    def _fragment_tx(self, run, packet, basis):
        i, rows = self._at(run, packet), []
        for k, p, m in zip(run["keys"], run["parsed"], run["mpdus"]):
            rows.append([k, p["seq"], p["frag"], p["more_frag"], len(p["body"]), len(m)])
        p, cfg = run["parsed"][i], run["cfgs"][i]
        thr = M.threshold(cfg)
        msdu = run["msdus"].get(p["seq"], b"")
        return [self._grid("802.11 fragments, one MPDU each", ["packet", "sequence", "Fragment Number",
                                                               "More Fragments", "body octets", "MPDU octets"],
                           rows, i, basis),
                {"kind": "table", "basis": basis, "title": f"packet {packet}: fragmentation",
                 "rows": [["threshold (longest MPDU)", f"{thr} octets"], ["MSDU", f"{len(msdu)} octets"],
                          ["fragment body (all but the last)", f"{S.fragment_size(thr, M.MAC_LEN)} octets"],
                          ["fragments of this MSDU", sum(1 for s in run["msdu_of"] if s == p["seq"])],
                          ["Fragment Number / More Fragments", f"{p['frag']} / {p['more_frag']}"]]}]

    def _ccmp_tx(self, run, packet, basis):
        n, on = len(run["parsed"]), L.bit_count(run["parsed"], "protected")
        return [L.note(f"CCMP is off in this run: Protected Frame (Frame Control bit 14) is set on {on} of the {n} "
                       "MPDUs sent, so their bodies go in the clear. The model's CCMP is ccmp.encrypt (</>; it needs "
                       f"the optional cryptography package: {'available' if _crypto() else 'not installed here'}).",
                       basis)]

    # -- low MAC -----------------------------------------------------------------------------------------------------
    def _mpdu(self, run, packet, basis):
        i, rows, status = self._at(run, packet), [], []
        for k, m in zip(run["keys"], run["mpdus"]):
            ok = F.fcs_ok(m)
            rows.append([k, len(m), f"0x{int.from_bytes(m[-4:], 'little'):08X}", "pass" if ok else "mismatch"])
            status.append("ok" if ok else "fail")
        views = [self._grid("MPDU per packet", ["packet", "octets", "FCS", "CRC-32 check"], rows, i, basis, status)]
        if run["framed"]:
            views.append(L.field_view(L.mac_rows(run["mpdus"][i]), f"packet {packet}: MAC header and FCS", basis))
        else:
            views.append(L.note(self.FCS_ONLY.format(what="no MAC header, the PSDU is the data and its FCS"), basis))
        return views

    def _ampdu(self, run, packet, basis):
        i = self._at(run, packet)
        cfg, psdu = run["cfgs"][i], run["psdus"][i]
        if not L.vht(cfg):
            fmt = cfg.get("format", "?") if isinstance(cfg, dict) else "?"
            return [L.note(f"No A-MPDU in this run: the {fmt} PSDU is the MPDU itself (no delimiter). Every VHT PSDU is "
                           "an A-MPDU: set TX-PHY format VHT to see its delimiters.", basis)]
        rows, n = L.delimiters(psdu)
        first = AG.parse_delimiter(psdu[:AG.DELIM_LEN], vht=True)
        table = L.field_view([["EOF", first["eof"], L.size(bits=1), DELIM], ["reserved", 0, L.size(bits=1), DELIM],
                              ["MPDU length", first["length"], L.size(bits=14), DELIM],
                              ["CRC-8", f"0x{first['crc']:02X} ({'pass' if first['valid'] else 'fail'})",
                               L.size(bits=8), DELIM],
                              ["Delimiter Signature", f"0x{first['signature']:02X}", L.size(bits=8), DELIM]],
                             f"packet {packet}: first MPDU delimiter", basis)
        return [self._grid(f"packet {packet}: delimiters of its A-MPDU ({len(psdu)} octets, {n} MPDU)",
                           ["offset", "EOF", "length", "CRC-8", "signature", "carries"], rows, 0, basis), table]

    def _access(self, run, packet, basis):
        i = self._at(run, packet)
        ev = L.access_events(run["airtime_us"], [a is True for a in run["acked"]], int(self.live.values["channel"]["seed"]))
        dur = run["parsed"][i]["duration"] if run["framed"] else None
        ac = T.TID_AC[M.TID]
        aifsn, cwmin, cwmax = T.EDCA[ac]
        bo = next(e for e in ev if e["event"] == "backoff" and e["attempt"] == i)
        rows = [[k, f"{next(e['t_us'] for e in ev if e['event'] == 'tx' and e['attempt'] == j):.0f}",
                 next(e["slots"] for e in ev if e["event"] == "backoff" and e["attempt"] == j),
                 f"{run['airtime_us'][j]:.0f}", {True: "Ack", False: "no Ack", None: "not known"}[run["acked"][j]]]
                for j, k in enumerate(run["keys"])]
        return [L.timeline(ev, i, dur, basis),
                {"kind": "table", "basis": basis, "title": f"packet {packet}: EDCA",
                 "rows": [["access category (TID %d)" % M.TID, _ac_words(ac)], ["AIFSN / AIFS", f"{aifsn} / {T.aifs_us(aifsn)} us"],
                          ["CWmin / CWmax", f"{cwmin} / {cwmax}"], ["contention window", bo["cw"]],
                          ["backoff drawn", f"{bo['slots']} slots of {T.ifs()['slot_us']} us"],
                          ["band (interframe spaces)", T.ifs_label()],
                          ["Duration (sets the NAV)", "-" if dur is None else
                           f"{dur} us = SIFS + Ack" + (" + signal extension" if T.signal_ext_us() else "")],
                          ["acknowledged", ACK_WORDS[run["acked"][i]]]]},
                self._grid("every packet as one attempt (no retransmission in the lab; a missed Ack doubles the "
                           "next window)", ["packet", "data starts (us)", "backoff slots", "airtime (us)", "Ack"],
                           rows, i, basis, [{True: "ok", False: "fail", None: "unavailable"}[a] for a in run["acked"]])]

    # -- the nodes' mini-plots ---------------------------------------------------------------------------------------
    def _mini(self, run, stage, packet) -> dict:
        n = len(run["keys"])
        if not n:
            return {"kind": "text", "t": "no packets in this run"}
        off = {"amsdu_tx": ("amsdu", "A-MSDU Present", "the lab's MAC has no A-MSDU knob"),
               "ccmp_tx": ("protected", "Protected", "the lab's MAC has no CCMP knob")}
        if stage in off and not L.bit_count(run["parsed"], off[stage][0]):
            sub, bit, why = off[stage]
            return L.unused(f"{bit} is 0 on all {n} MPDUs: {why}")
        if stage == "ampdu" and not any(L.vht(c) for c in run["cfgs"]):
            return L.unused("no A-MPDU: outside VHT the PSDU is the MPDU itself (no delimiter)")
        text = {"msdu_in": lambda: f"{len(run['msdus'])} MSDUs, {'image' if run['image'] else 'random data'}",
                "amsdu_tx": lambda: f"A-MSDU Present on {L.bit_count(run['parsed'], 'amsdu')} of {n}",
                "sequence": lambda: "SN " + ", ".join(map(str, list(run["msdus"])[:6])),
                "ccmp_tx": lambda: f"Protected on {L.bit_count(run['parsed'], 'protected')} of {n}",
                "ampdu": lambda: "A-MPDU, delimiter 0x4E",
                "access": lambda: f"{_ac_words(T.TID_AC[M.TID])}, {sum(a is True for a in run['acked'])}/{n} acked"
                          + ("" if None not in run["acked"] else f" ({run['acked'].count(None)} not known)")}
        if stage == "fragment_tx":
            return {"kind": "bits", "b": [p["more_frag"] for p in run["parsed"]]}
        if stage == "mpdu":
            return {"kind": "bits", "b": [int(F.fcs_ok(m)) for m in run["mpdus"]]}
        return {"kind": "text", "t": text[stage]()}


def _crypto() -> bool:
    try:
        C._need()
        return True
    except C.Unavailable:
        return False
