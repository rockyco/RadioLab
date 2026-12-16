# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The ``reference`` rx backend: an open-source receiver plugin, run as a separate process, offered only where it is
installed (``tests/ref_rx_stub.py`` stands in for it: it reports the packets the test plans, by sample position)."""
import os
import json
import sys
from pathlib import Path

import numpy as np
import pytest

from radiolab.backends import reference as R
from radiolab.demos import wifi_knobs as K
from radiolab.demos import wifi_stages
from radiolab.demos.wifi_live import Live

STUB = Path(__file__).with_name("ref_rx_stub.py")


@pytest.fixture
def stub(monkeypatch, tmp_path):
    monkeypatch.setenv("RADIOLAB_REF_RX", f"{sys.executable} {STUB}")
    monkeypatch.setenv("STUB_LOG", str(tmp_path / "stub.log"))
    R._about.clear()
    yield tmp_path
    R._about.clear()


def _plan(live, tmp_path, keep=None, shift=0, extra=()):
    """The stub's report for the live run: packet k's PSDU at its segment's start + gap/2 (+ shift), for k in keep."""
    out = live.session._outputs
    key = lambda f: f.meta["packet"]
    segs = sorted(out["channel.out"], key=key)
    pay = {f.meta["packet"]: bytes(f.data).hex() for f in out["tx.payload"]}
    gap, start, plan = int(live.values["tx"]["gap"]), 0, []
    for f in segs:
        k = f.meta["packet"]
        if keep is None or k in keep:
            plan.append({"start": start + gap // 2 + shift, "psdu_hex": pay[k], "format": "HT-MF", "mcs": 3})
        start += int(np.asarray(f.data).size)
    plan += list(extra)
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan))
    return path


def _rows(live):
    return sorted((f.meta["row"] for f in live.session._outputs["compare.result"]), key=lambda r: r["index"])


def test_absent_or_turned_off_it_is_not_offered(monkeypatch, tmp_path):
    monkeypatch.setenv("RADIOLAB_REF_RX", "none")
    assert R.command() is None
    assert "reference" not in Live(tmp_path, {"tx": {"packets": 2}}).backends()
    monkeypatch.setenv("RADIOLAB_REF_RX", str(tmp_path / "no-such-command"))
    assert R.command() is None


def test_assign_by_position():
    spans = [(0, 0, 100), (1, 100, 100), (2, 200, 100)]
    pk = [{"start": 10, "psdu": b"a"}, {"start": 30, "psdu": b"dup"}, {"start": 250, "psdu": b"c"},
          {"start": 999, "psdu": b"out"}, {"start": None, "psdu": b"none"}]
    assert R.assign(pk, spans) == {0: pk[0], 2: pk[2]}       # first in a span kept; outside or unplaced dropped


def test_reference_rows_are_its_own_and_name_its_source_and_licence(stub, monkeypatch):
    live = Live(stub / "c", {"tx": {"packets": 4}})
    assert live.backends()[:2] == ["math", "reference"]
    monkeypatch.setenv("STUB_PLAN", str(_plan(live, stub, keep={0, 1, 3}, shift=7)))   # packet 2 missed
    r = live.control({"cmd": "set", "block": "rx", "param": "backend", "value": "reference"})
    assert r["state"] == "ready", r
    rows = _rows(live)
    assert [x["status"] for x in rows] == ["equal", "equal", "missed", "equal"]
    assert {x["basis"] for x in rows} == {"reference"} and all(x["fcs_ok"] for x in rows if x["status"] == "equal")
    noted, note = live.noted("reference")
    assert noted == {"rx"} and "stub-rx" in note and "AGPL-3.0" in note and "https://example.invalid/stub" in note
    hdr = live.session_header("reference")
    assert "AGPL-3.0" in hdr["label"] and "decoded 3/4" in hdr["label"]
    stages = [k for k in live.knobs("reference")["rx"] if k.get("stage")]
    if wifi_stages.AVAILABLE:            # our receiver beside it runs at the defaults; a clone has no stage knobs
        assert stages and all(k["locked"] == K.REFERENCE_FIXED for k in stages)
    else:
        assert stages == []
    calls = [json.loads(line) for line in (stub / "stub.log").read_text().splitlines()]
    assert calls[0] == ["--about"] and calls[-1][0] == "DECODE" and calls[-1][2:] == ["--rate", "20000000.0"]


def test_a_second_detection_in_a_span_and_one_past_the_stream_are_dropped(stub, monkeypatch):
    live = Live(stub / "c", {"tx": {"packets": 2}})
    extra = [{"start": 250, "psdu_hex": "00" * 10}, {"start": 10 ** 9, "psdu_hex": "11" * 10}]
    monkeypatch.setenv("STUB_PLAN", str(_plan(live, stub, extra=extra)))
    assert live.control({"cmd": "set", "block": "rx", "param": "backend", "value": "reference"})["state"] == "ready"
    assert [x["status"] for x in _rows(live)] == ["equal", "equal"]


def test_a_failing_plugin_is_refused_with_its_reason_and_the_last_run_stays(stub, monkeypatch):
    live = Live(stub / "c", {"tx": {"packets": 2}})
    before = _rows(live)
    monkeypatch.setenv("STUB_EXIT", "3")
    r = live.control({"cmd": "set", "block": "rx", "param": "backend", "value": "reference"})
    assert r["state"] == "refused" and "exited 3" in r["message"] and "told to fail" in r["message"]
    assert _rows(live) == before


def test_an_image_travels_through_the_reference_receiver(stub, monkeypatch):
    """Under reference the link's own source and MAC run, as under math: the image's MPDUs go out and the frames the
    MAC reassembles from the plugin's bytes are the image, byte for byte."""
    live = Live(stub / "c", {"tx": {"packets": 2}})
    assert live.control({"cmd": "set", "block": "source", "param": "data", "value": "image"})["state"] == "ready"
    monkeypatch.setenv("STUB_PLAN", str(_plan(live, stub)))
    assert live.control({"cmd": "set", "block": "rx", "param": "backend", "value": "reference"})["state"] == "ready"
    assert live.shows_media() and all(x["status"] == "equal" for x in _rows(live))
    msgs = list(live.factory("reference"))
    sent = [m for m in msgs if m[0] == "media" and m[1]["block"] == "source"]
    got = [m for m in msgs if m[0] == "media" and m[1]["block"] == "mac_rx"]
    assert len(sent) == 1 and got and got[-1][2] == sent[0][2]


@pytest.mark.private
def test_reference_vs_ours_on_the_same_samples(stub, monkeypatch):
    live = Live(stub / "c", {"tx": {"packets": 3}})
    monkeypatch.setenv("STUB_PLAN", str(_plan(live, stub, keep={0, 2})))
    assert live.control({"cmd": "set", "block": "rx", "param": "backend", "value": "reference"})["state"] == "ready"
    rows = _rows(live)
    assert [x["vs_model"] for x in rows] == ["same bytes", "differs", "same bytes"]   # ours decodes all three
    assert all(x["model"]["status"] == "equal" for x in rows)


def test_the_public_tier_never_offers_it_and_refuses_it_by_name(stub):
    from radiolab.demos.wifi_public import REFERENCE_LOCAL_ONLY, PublicApp
    app = PublicApp(stub, None, None)
    try:
        assert "reference" not in app.live.backends()
        r = app.control({"cmd": "set", "block": "rx", "param": "backend", "value": "reference"})
        assert r == {"state": "refused", "message": REFERENCE_LOCAL_ONLY}
        hdr = app.live.session_header("math")   # the page lists it with this reason, and says it when picked
        assert hdr["refused_backends"] == {"reference": REFERENCE_LOCAL_ONLY} and "reference" not in hdr["backends"]
    finally:
        app.close()


GALLERY = Path(os.environ.get("RADIOLAB_DATA") or Path(__file__).resolve().parents[1] / "data") / "rtl_gallery.json"   # RADIOLAB_DATA, as radiolab.desktop reads it


@pytest.mark.skipif(not GALLERY.is_file(), reason="the recorded RTL gallery is AlgoSilicon's (not in this repository)")
def test_beside_a_recorded_gallery_on_the_desktop(stub, monkeypatch):
    """The desktop application (PublicApp local): the recorded RTL gallery and a local reference receiver side by
    side; reference rows on the gallery's own samples, and the RTL rows back when switched back."""
    from radiolab.demos.wifi_public import PublicApp
    app = PublicApp(stub, json.loads(GALLERY.read_text()), None, local=True)
    try:
        live = app.live
        assert live.backends() == ["math", "rtl", "reference"] and live.allow_upload
        list(app.factory("rtl"))             # as the page does: the rtl stream first (it snaps to a recorded point)
        monkeypatch.setenv("STUB_PLAN", str(_plan(live, stub)))
        assert app.control({"cmd": "set", "block": "rx", "param": "backend", "value": "reference"})["state"] == "ready"
        rows = _rows(live)
        assert rows and {x["basis"] for x in rows} == {"reference"} and all(x["status"] == "equal" for x in rows)
        assert app.control({"cmd": "set", "block": "rx", "param": "backend", "value": "rtl"})["state"] == "ready"
        rtl = [h["row"] for v, h, _ in app.factory("rtl") if v == "packets"]
        assert rtl and {x["basis"] for x in rtl} == {"RTL"}
    finally:
        app.close()
