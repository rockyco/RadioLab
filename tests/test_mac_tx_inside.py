# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Inside the MAC TX, and the MAC's two layers: the sending MAC opens into its stages (mac_tx_stages.json), high MAC
above low MAC, each one public model function; a VHT run shows its A-MPDU delimiters on both sides; every stage names
its 802.11-2020 clause (or none); every header field is listed with the layer it belongs to."""
from __future__ import annotations

import os

import json
from pathlib import Path

import pytest

from radiolab.demos.wifi_live import Live
from radiolab.demos.wifi_source import stage_listing
from radiolab.mac80211 import timing as T
from radiolab.demos import wifi_stages
from radiolab.models import private

REPO = Path(__file__).resolve().parents[1]
TX_IDS = ["msdu_in", "amsdu_tx", "sequence", "fragment_tx", "ccmp_tx", "mpdu", "ampdu", "access"]
MAC_FILES = ("radiolab/demos/wifi_media.py", "radiolab/flow/media.py", "radiolab/mac80211/")
FIELD_COLS = ["field", "value", "bits/octets", "layer"]
CLAUSES = Path(os.environ.get("RADIOLAB_MAC_CLAUSES") or Path(__file__).resolve().parents[1] / "data" / "clauses_80211_2020.json")


def _live(tmp, *sets):
    lv = Live(tmp)
    for b, p, v in sets:
        assert lv.control({"cmd": "set", "block": b, "param": p, "value": v})["state"] == "ready"
    list(lv.factory("math"))
    return lv


@pytest.fixture(scope="module")
def ht(tmp_path_factory):
    return _live(tmp_path_factory.mktemp("ht"), ("source", "data", "image"))


@pytest.fixture(scope="module")
def vht(tmp_path_factory):
    return _live(tmp_path_factory.mktemp("vht"), ("source", "data", "image"), ("tx", "format", "VHT"))


def views(lv, block, stage, packet=0):
    status, v = lv.inside.api("GET", f"/api/{block}/view", {"packet": [str(packet)], "stage": [stage]})
    assert status == 200, v
    return v["views"]


def by_title(vs):
    return {x.get("title") or x["kind"]: x for x in vs}


def test_the_mac_tx_graph_its_layers_and_every_stage_view(ht):
    status, g = ht.inside.api("GET", "/api/mac/graph", {})
    disk = json.loads((REPO / "radiolab/models/wifi/mac_tx_stages.json").read_text())
    assert status == 200 and [n["id"] for n in g["nodes"]] == TX_IDS == [n["id"] for n in disk["nodes"]]
    assert disk["schema"] == "radiolab.mac_stages/1" and g["edges"] == disk["edges"] and g["layers"] == disk["layers"]
    assert [L["id"] for L in g["layers"]] == ["high", "low"] and all(L["label"] for L in g["layers"])
    assert [n["layer"] for n in g["nodes"]] == ["high"] * 5 + ["low"] * 3
    assert [(e["src"], e["dst"]) for e in g["edges"]] == list(zip(TX_IDS, TX_IDS[1:]))
    n = len(ht.session._outputs["tx.payload"])
    minis = ht.inside.api("GET", "/api/mac/minis", {"packet": ["0"]})[1]["minis"]
    assert set(minis) == set(TX_IDS)
    for sid in TX_IDS:
        lst = stage_listing(sid, "mac")
        assert lst["parts"] and all(p["file"].startswith(MAC_FILES) and not p.get("curated") for p in lst["parts"])
        for k in range(n):
            assert views(ht, "mac", sid, k)
    hdr = by_title(views(ht, "mac", "mpdu"))["packet 0: MAC header and FCS"]
    rows = {r[0]: r[1] for r in hdr["rows"]}     # QoS Data, To DS, More Fragments; Duration = SIFS + Ack
    assert rows["Frame Control"] == "0x0588" and rows["Duration/ID"] == 60 and rows["Address 1 (RA)"] == "aa:bb:cc:dd:ee:ff"
    assert rows["FCS"].endswith("(pass)")
    acc = by_title(views(ht, "mac", "access", 1))
    tl = acc[f"packet 1: channel access (us; {T.ifs_label()})"]       # the band's SIFS, extension and slot named
    assert tl["kind"] == "timeline" and tl["unit"] == "us"
    assert [L["lane"] for L in tl["lanes"]] == ["this station (TX)", "receiver", "other station: NAV"]
    assert all(a <= b for L in tl["lanes"] for a, b, _ in L["segs"]) and tl["lanes"][0]["segs"]
    me = tl["lanes"][0]["segs"]                   # AIFS, backoff, data (and its signal extension at 2.4 GHz) back to
    assert all(me[j][1] == me[j + 1][0] for j in range(len(me) - 1))   # back; the receiver answers after the last
    rx = tl["lanes"][1]["segs"]                   # an Ack needs the receiver model; without it (a clone) the MPDU
    assert rx[0][0] == me[-1][1] and rx[0][1] - rx[0][0] == T.sifs_us()  # fails its FCS and the SIFS is "no Ack"
    assert rx[0][2] == (f"SIFS {T.sifs_us()} us" if wifi_stages.AVAILABLE else "no Ack")   # any receiver decodes
    assert [x[2] for x in me[3:]] == ([f"signal extension {T.signal_ext_us()} us"] if T.signal_ext_us() else [])


def _crc8(w: int) -> int:
    """The delimiter CRC-8 (x^8 + x^2 + x + 1, preset ones, complemented) in its reflected form, over the 16 bits
    B0..B15 sent LSB first: written apart from aggregate.crc8."""
    reg = 0xFF
    for i in range(16):
        reg = (reg >> 1) ^ 0xE0 if (reg ^ (w >> i)) & 1 else reg >> 1
    return reg ^ 0xFF


@pytest.mark.private   # needs the receiver model: skipped in a clone without it
def test_a_vht_run_shows_its_ampdu_delimiters_and_the_rx_checks_their_crc(vht):
    n = len(vht.session._outputs["tx.payload"])
    for k in range(n):
        tx = next(x for x in views(vht, "mac", "ampdu", k) if x["kind"] == "grid" and x["columns"][0] == "offset")
        rx = next(x for x in views(vht, "mac_rx", "deaggregate", k) if x["kind"] == "grid")
        assert tx["rows"] and [r[:5] for r in tx["rows"]] == [r[:5] for r in rx["rows"]]    # clean channel: as sent
        assert sum(r[-1] == "MPDU" for r in tx["rows"]) == 1 and all(r[0] % 4 == 0 for r in rx["rows"])
        for off, eof, length, crc, sig, what in rx["rows"]:
            w = eof | ((length >> 12) & 3) << 2 | (length & 0xFFF) << 4
            assert int(crc, 16) == _crc8(w) and sig == "0x4E" and what in ("MPDU", "padding")
        assert rx["status"] == ["ok"] * len(rx["rows"])
        de = dict(by_title(views(vht, "mac_rx", "deaggregate", k))[f"packet {k}: de-aggregation"]["rows"])
        assert de["MPDUs found"] == 1 and de["invalid delimiters skipped"] == 0


@pytest.mark.skipif(not CLAUSES.exists(), reason="the 802.11-2020 clause list is not on this host")
def test_each_stage_names_a_checked_clause_or_none():
    known = {e["number"] for e in json.loads(CLAUSES.read_text()) if e.get("number")}
    for f in ("mac_tx_stages.json", "mac_rx_stages.json"):
        for s in json.loads((REPO / "radiolab/models/wifi" / f).read_text())["nodes"]:
            c = s["clause"]
            assert c is None or c in known or all(p.strip() in known for p in c.split(",")), (f, s["id"], c)
            assert (c is None) == (s["id"] == "address_filter"), (s["id"], c)


def test_every_header_field_is_listed_with_its_layer(ht, vht):
    grids, names = [], set()
    for lv in (ht, vht):
        for block in ("mac", "mac_rx"):
            ids = [n["id"] for n in lv.inside.api("GET", f"/api/{block}/graph", {})[1]["nodes"]]
            for sid in ids:
                for k in (0, 1):
                    for v in views(lv, block, sid, k):
                        if v["kind"] == "grid" and v["columns"][0] == "field":
                            assert v["columns"] == FIELD_COLS, (block, sid, v["title"])
                            assert all(len(r) == 4 and r[3] for r in v["rows"]), (block, sid, v["title"])
                            grids.append(v)
                            names |= {r[0].strip() for r in v["rows"]}
    assert len(grids) >= 4 and {"Frame Control", "Duration/ID", "QoS Control", "time to live", "CRC-8"} <= names
    mac = {r[0] for v in grids if v["title"].endswith("MAC header and FCS") for r in v["rows"] if r[0][0] != " "}
    assert {"Frame Control", "Duration/ID", "Address 1 (RA)", "QoS Control", "FCS"} <= mac
    for lv in (ht, vht):            # a key/value table never lists a MAC header field outside a field grid
        for block in ("mac", "mac_rx"):
            for sid in [n["id"] for n in lv.inside.api("GET", f"/api/{block}/graph", {})[1]["nodes"]]:
                for v in views(lv, block, sid, 0):
                    if v["kind"] == "table":
                        assert not mac & {str(r[0]).strip() for r in v["rows"]}, (block, sid, v["title"])


def test_the_ack_follows_the_runs_own_fcs_verdict_where_the_bytes_are_withheld(ht):
    """Review 6 (final pass at b71eec7, high): a recorded RTL result holds a verdict per packet, not the decoded
    bytes; MAC TX read the Ack from the bytes alone and said "0/12 acked" and "no: the RX-PHY's copy failed its FCS"
    while Compare said 12/12 equal and MAC RX "FCS pass, Ack sent". The Ack is the verdict Compare and MAC RX read."""
    import numpy as np
    from radiolab.core import Frame
    from radiolab.demos.wifi_verdicts import WITHHELD
    out = ht.session._outputs
    keep = {k: list(out[k]) for k in ("rx.bytes", "compare.result")}
    try:
        out["rx.bytes"] = [Frame(np.zeros(0, np.uint8), {**f.meta, "withheld": WITHHELD}) for f in keep["rx.bytes"]]
        for verdict, said in ((True, "yes"), (False, "no: the RX-PHY's copy failed its FCS"),
                              (None, "not known: this backend reports no FCS verdict")):
            out["compare.result"] = [Frame(f.data, {**f.meta, "row": {**f.meta["row"], "fcs_ok": verdict}})
                                     for f in keep["compare.result"]]
            edca = by_title(views(ht, "mac", "access", 1))["packet 1: EDCA"]
            assert dict(edca["rows"])["acknowledged"] == said
            n = len(keep["compare.result"])
            mini = ht.inside.api("GET", "/api/mac/minis", {"packet": ["1"]})[1]["minis"]["access"]["t"]
            assert f"{n if verdict else 0}/{n} acked" in mini and (("not known" in mini) == (verdict is None)), mini
    finally:
        out.update(keep)


def test_on_a_board_stream_the_mac_stages_say_the_packets_are_the_boards(ht):
    """Review 6 (final pass at b71eec7): on the board the MAC TX stages drew the session the board stream left behind
    (packets 0-11 under a header at packet 236; "this view is not available" above packet 10's drawing). As the
    RX-PHY's stages do, every MAC stage says the board's packets carry no stage samples here."""
    was = ht._streaming
    try:
        ht._streaming = "board"
        why = ht.stage_samples("board")
        assert why
        for block in ("mac", "mac_rx"):
            status, g = ht.inside.api("GET", f"/api/{block}/graph", {})
            if status != 200:
                continue
            for node in g["nodes"]:
                v = views(ht, block, node["id"], 236)
                assert [x["kind"] for x in v] == ["note"] and v[0]["text"] == why, (block, node["id"], v)
            minis = ht.inside.api("GET", f"/api/{block}/minis", {"packet": ["236"]})[1]["minis"]
            assert minis and all(m == {"kind": "text", "t": why} for m in minis.values()), minis
    finally:
        ht._streaming = was
