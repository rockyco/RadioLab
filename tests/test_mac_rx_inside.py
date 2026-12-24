# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Inside the MAC RX: the receiving MAC opens into its stages (mac_rx_stages.json), each one function of wifi_media,
with views computed from the run's MPDUs; the RX's own /api/rx/* answers stay byte for byte as they were."""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import random
import zlib
from pathlib import Path

import numpy as np
import pytest

from radiolab.demos import wifi_inside as W
from radiolab.demos import wifi_mac_inside as MI
from radiolab.demos import wifi_media as M
from radiolab.demos.wifi_live import Live
from radiolab.models import private
from radiolab.demos.wifi_source import stage_listing

REPO = Path(__file__).resolve().parents[1]
IDS = ["deaggregate", "fcs_check", "address_filter", "duplicate", "ack", "reorder", "decrypt", "defragment", "amsdu_rx",
       "deliver"]
MAC_FILES = ("radiolab/demos/wifi_media.py", "radiolab/flow/media.py", "radiolab/mac80211/")      # every stage is a public model function
BAD = 1                                  # the packet whose FCS the test corrupts


def _digest(x) -> str:
    return hashlib.sha256(json.dumps(x, sort_keys=True).encode()).hexdigest()


# /api/rx/* captured before the MAC RX inside existed (2026-12-10, Live(packets=2), one math run, packet 0); views and
# minis re-pinned 2026-12-13 after the label pass: against aa88663 only the stage tables' words differ (row and table
# titles as labels, e.g. "cfo.coarse_hz" -> "coarse CFO (Hz)", ": htsig" -> ": HT-SIG", and each cell as its display string, 29530.501684 ->
# "29530.5", true -> "yes"); every series and the graph and source answers are byte-identical
# views re-pinned 2026-12-24: against dfc268c two texts differ, an unused stage's note and "stopped at stage" ("" -> "none")
RX_BEFORE = {"graph": "cd32f7d53db33427996e8bb100c31ef9611c78dc3c7b577cbe134ad219523224",
             "views": "ac95472acb1615f9596f3c2c84665c35f5c0eb4e30437b51d0e29ca6c7d5ba25",
             "minis": "0de855babb9a2578a63d441b81ed322d351fcdc8ddf8ed4230428a6aa928074a",
             "source": "83bc3e9d691e10af78c7cc78b66d20f2e70005958bc3e34b687cfb77dbd95867"}


@pytest.fixture(scope="module")
def rx_live(tmp_path_factory):
    lv = Live(tmp_path_factory.mktemp("rx"), {"tx": {"packets": 2}})
    list(lv.factory("math"))
    return lv


@pytest.fixture(scope="module")
def image_live(tmp_path_factory):
    """An image source (4 MPDUs at 25 dB, all arrive), then packet BAD's received FCS corrupted in the run's output."""
    lv = Live(tmp_path_factory.mktemp("mac"))
    assert lv.control({"cmd": "set", "block": "source", "param": "data", "value": "image"})["state"] == "ready"
    list(lv.factory("math"))
    f = next(f for f in lv.session._outputs["rx.bytes"] if f.meta["packet"] == BAD)
    assert f.data.size and M.parse(bytes(np.asarray(f.data, np.uint8))) is not None
    f.data = np.asarray(f.data, np.uint8).copy()
    f.data[-1] ^= 0xFF
    return lv


def view(lv, stage, packet=BAD):
    status, v = lv.inside.api("GET", "/api/mac_rx/view", {"packet": [str(packet)], "stage": [stage]})
    assert status == 200, v
    return {x["kind"] if x["kind"] not in ("table", "media") else x["title"]: x for x in v["views"]}


@pytest.mark.private   # needs the receiver model: skipped in a clone without it
def test_the_mac_rx_graph_api_and_its_declaration(image_live):
    status, g = image_live.inside.api("GET", "/api/mac_rx/graph", {})
    disk = json.loads((REPO / "radiolab/models/wifi/mac_rx_stages.json").read_text())
    assert status == 200 and [n["id"] for n in g["nodes"]] == IDS == [n["id"] for n in disk["nodes"]]
    assert g["edges"] == disk["edges"] and g["traces"] is False and all(n["label"] and n["function"] for n in g["nodes"])
    assert set(disk) == {"schema", "layers", "nodes", "edges"} and disk["schema"] == "radiolab.mac_stages/1"
    assert g["layers"] == disk["layers"] and [L["id"] for L in disk["layers"]] == ["low", "high"]
    assert all(L["label"] for L in disk["layers"]) and [n["layer"] for n in g["nodes"]] == ["low"] * 5 + ["high"] * 5
    assert set(image_live.INSIDES) == {"rx", "mac", "mac_rx"} == {"rx", *image_live.inside.blocks}
    blocks = {b["name"]: b for b in image_live.session_header("math")["graph"]["blocks"]}
    assert {n for n, b in blocks.items() if b.get("inside")} == {"rx", "mac", "mac_rx"}
    assert image_live.inside.api("GET", "/api/mac_rx/view", {"packet": ["0"], "stage": ["nope"]})[0] == 400
    assert image_live.inside.api("GET", "/api/mac_rx/view", {"packet": ["99"], "stage": ["fcs_check"]})[0] == 400
    assert image_live.inside.api("POST", "/api/mac_rx/trace", {"packet": ["0"]}) is None   # no RTL trace here
    assert image_live.inside.api("GET", "/api/compare/graph", {}) is None                  # no inside declared
    for sid in IDS:          # each stage's code card is its own public function in full, never curated
        lst = stage_listing(sid, "mac_rx")
        assert lst["parts"] and not any(p.get("curated") for p in lst["parts"]) and "note" not in lst
        assert all(p["file"].startswith(MAC_FILES) for p in lst["parts"])
        status, src = image_live.inside.api("GET", "/api/source", {"stage": [sid], "block": ["mac_rx"]})
        assert status == 200 and src == lst
    assert [p["name"] for p in stage_listing("defragment", "mac_rx")["parts"]] == ["receive", "Defragmenter", "app_check"]


@pytest.mark.private   # needs the receiver model: skipped in a clone without it
def test_each_stage_shows_the_corrupted_mpdu_and_the_0x80_fill(image_live):
    n = len(image_live.session._outputs["tx.payload"])
    assert n == 4                        # two MSDUs (two image_link fragments), each in two 802.11 fragments
    fcs = view(image_live, "fcs_check")
    assert [r[-1] for r in fcs["grid"]["rows"]] == ["pass", "FCS mismatch", "pass", "pass"]
    assert fcs["grid"]["status"] == ["ok", "fail", "ok", "ok"] and fcs["grid"]["mark"] == BAD
    assert dict(fcs[f"packet {BAD}"]["rows"])["result"] == "FCS mismatch"
    adr = view(image_live, "address_filter")
    # Address 1 (RA) is the AP (the BSSID), Address 2 (TA) the station; every intact MPDU is for this station
    assert adr["grid"]["rows"][0][1:] == ["aa:bb:cc:dd:ee:ff", "02:a1:c0:00:00:02", "yes"]
    assert adr["grid"]["rows"][BAD][-1] == MI.DROPPED and adr["grid"]["status"] == ["ok", "fail", "ok", "ok"]
    s, v = image_live.inside.api("GET", "/api/mac_rx/view", {"packet": ["0"], "stage": ["ack"]})
    said = " ".join(x.get("text", "") for x in v["views"])
    assert s == 200 and v["views"][0]["title"].endswith("by the standard")
    assert "0 of this run's 4 packets (HT-MF)" in said and "Non-HT PPDUs only" in said      # the RTL's subset, stated
    frag = view(image_live, "defragment")
    assert [r[1:3] for r in frag["grid"]["rows"]] == [[0, 0], ["-", "-"], [1, 0], [1, 1]]
    assert frag["grid"]["rows"][3][5:8] == [0, 1, 2]                 # FRAME 0 (lab header), SEQ 1 of TOTAL 2
    assert frag["grid"]["rows"][BAD][-1] == MI.DROPPED
    out = view(image_live, "deliver")
    assert out["fragmap"]["frames"] == [{"frame": 0, "cells": ["lost", "lost", "ok", "ok"]}]
    lost = M.CHUNK                       # MSDU 0 lost whole: its 802.11 fragment 1 failed the FCS
    assert dict(out["frame 0 (packet 1): rebuilt against sent"]["rows"])["bytes filled with 0x80"] == lost
    sent = base64.b64decode(out["frame 0 as sent"]["data"])
    got = base64.b64decode(out["frame 0 as rebuilt"]["data"])
    assert sent == image_live.media_frames(image_live.values)[0] and M.is_jpeg(sent)
    assert set(got[:lost]) == {M.FILL} and got[lost:] == sent[lost:]
    assert out["frame 0 as rebuilt"]["fragments"] == ["lost", "lost", "ok", "ok"]
    assert dict(out["frame 0 (packet 1): rebuilt against sent"]["rows"])["first differing byte"] == 0
    m = image_live.inside.api("GET", "/api/mac_rx/minis", {"packet": ["0"]})[1]["minis"]
    assert m["fcs_check"] == {"kind": "bits", "b": [1, 0, 1, 1]}
    assert m["defragment"] == {"kind": "bits", "b": [0, 0, 1, 1]} and m["deliver"]["t"] == "frame 0: 2/4 fragments"
    assert set(m) == set(IDS)


def test_fcs_only_runs_show_the_fcs_and_say_the_rest_is_absent(rx_live):
    fcs = view(rx_live, "fcs_check", 0)
    assert fcs["grid"]["rows"] and all(r[-1] in ("pass", "FCS mismatch") or "decoded" in r[-1]
                                       for r in fcs["grid"]["rows"])
    for sid in set(IDS) - {"fcs_check"}:
        assert list(view(rx_live, sid, 0)) == ["note"]


def test_bytes_a_backend_keeps_are_never_nothing_decoded(tmp_path):
    """Framed MPDUs whose bytes the backend does not return: the FCS check shows the backend's own verdicts (none where
    it gives none), every stage that reads the bytes says they are not returned, and nothing reads as a loss."""
    lv = Live(tmp_path)
    assert lv.control({"cmd": "set", "block": "source", "param": "data", "value": "image"})["state"] == "ready"
    list(lv.factory("math"))
    said = {0: True, 1: False}
    for f in lv.session._outputs["rx.bytes"]:
        f.data, f.meta["withheld"] = np.zeros(0, np.uint8), "verdicts only"
    for f in lv.session._outputs["compare.result"]:
        f.meta["row"] = {**f.meta["row"], "fcs_ok": said.get(f.meta["packet"])}
    fcs = view(lv, "fcs_check", 0)
    assert [r[-1] for r in fcs["grid"]["rows"]][:3] == ["pass", "FCS mismatch", "no verdict"]
    assert {r[1] for r in fcs["grid"]["rows"]} == {"not returned"} and "verdicts only" in fcs["note"]["text"]
    for sid in set(IDS) - {"fcs_check", "deaggregate"}:
        got = view(lv, sid, 0)
        assert list(got) == ["note"] and "verdicts only" in got["note"]["text"], sid
    assert "decoded" not in json.dumps([MI.MacInside(lv).view(0, s) for s in IDS] + [MI.MacInside(lv).minis(0)])


def test_parse_takes_only_intact_qos_data_of_this_link():
    """wifi_media.parse is the standard parse (radiolab.mac80211.frames) filtered to this link: every MPDU sent parses
    with its MSDU's sequence number and its fragment number; a flipped bit fails the FCS; a frame from another
    station (Address 2 changed, FCS refreshed) is not this link's."""
    rng = random.Random(7)
    sent = M.mpdus([os.urandom(2500), bytes(range(256)) * 3], 1000) + M.mpdus([b"\xff\xd8x\xff\xd9"], 60)
    assert all(M.parse(c) is None for c in (None, b"", bytes(39), bytes(40)))
    keys = [(p["seq"], p["frag"], p["more_frag"]) for p in (M.parse(m) for m, _ in sent)]
    assert keys[:5] == [(0, 0, 1), (0, 1, 0), (1, 0, 1), (1, 1, 0), (2, 0, 0)] and keys[5][:2] == (0, 0)
    for m, _ in sent:
        for _ in range(20):
            b = bytearray(m)
            b[rng.randrange(len(b))] ^= 1 << rng.randrange(8)
            assert M.parse(bytes(b)) is None
        other = bytearray(m[:-4]); other[10] ^= 0x01                 # Address 2: another transmitter
        assert M.parse(bytes(other) + zlib.crc32(bytes(other)).to_bytes(4, "little")) is None


@pytest.mark.private
@pytest.mark.skipif(private.receiver() == private.OPEN, reason="the digests pin AlgoSilicon's receiver; the open textbook receiver is another receiver")
def test_the_rx_answers_are_byte_for_byte_as_before(rx_live):
    api = rx_live.inside.api
    now = {"graph": api("GET", "/api/rx/graph", {}), "minis": api("GET", "/api/rx/minis", {"packet": ["0"]}),
           "views": {s: api("GET", "/api/rx/view", {"packet": ["0"], "stage": [s]}) for s in W.TAPS},
           "source": api("GET", "/api/source", {"stage": ["cfo"]})}
    assert {k: _digest(json.loads(json.dumps(v))) for k, v in now.items()} == RX_BEFORE
    assert api("GET", "/api/source", {"stage": ["cfo"], "block": ["rx"]}) == now["source"]
