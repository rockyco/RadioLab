# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The Wi-Fi sync (WLAN_Sync) demo: the profile, the live model with its stage taps, the one judge rule, the public text.

The model and the sweep record are read through their configured paths ($RADIOLAB_WLANSYNC, $RADIOLAB_WLANSYNC_RECORD);
a test that needs one is skipped, by name, where it is not configured. The judge rule is also held on a small record
built here, so it is checked on every machine."""
import copy
import hashlib
import json
import math
import os
import re
from pathlib import Path

import numpy as np
import pytest

from radiolab.demos import catalogue, wlansync_judge as J, wlansync_model as M

needs_model = pytest.mark.skipif(not os.environ.get(M.ENV), reason=f"${M.ENV} not set: no WLAN_Sync model")
needs_record = pytest.mark.skipif(not os.environ.get(J.ENV), reason=f"${J.ENV} not set: no sweep record")
TOUR = Path(__file__).resolve().parents[1] / "tours" / "wlansync.json"
needs_tour = pytest.mark.skipif(not TOUR.is_file(), reason="no video tour in this edition (tours/ is not exported)")


def _gateway_client():
    """The hosted-RTL client, or a skip: the open edition has no gateway (radiolab/backends/rtl.py is not exported)."""
    return pytest.importorskip("radiolab.backends.rtl", reason="no gateway in this edition").GatewayClient


# -- the judge rule, on a record built here -------------------------------------------------------------------------
def _record():
    def bucket(n, rm, mt, err):
        return {"points": n, "max_cfo_rtl_model_hz": rm, "max_cfo_model_true_hz": mt, "max_err_db": err}
    cells = [{"packet": True, "start": s, "outcomes": o} for s, o in
             ((0, [[0, 0]]), (100, [[0, 0]]), (200, [[0, 0], [2, 2]]), (300, [[2, 2]]), (400, [[2, 2]]),
              (500, [[1, 1]]), (599, [[1, 1]]))]
    return {"buckets": {"0": bucket(0, 0, 0, None), "10": bucket(5, 100.2, 2000.1, -48.0),
                        "20": bucket(5, 163.0, 2248.4, -48.1)},
            "grid": {"cfo_hz": [-1e5, 1e5], "start": {"grid": [0, 100, 200, 300, 400, 500, 599], "window": 600}},
            "rule": {"margin": 1.5}, "cells": cells, "model_status": {"no packet detected": 1}}


def test_tolerance_is_derived_from_the_buckets_never_typed():
    r = _record()
    t = J.tolerance(r, 20.0, 0.0)
    assert t["cfo_rtl_model_hz"] == math.ceil(1.5 * 163.0)
    assert t["cfo_model_true_hz"] == math.ceil(1.5 * 2248.4)
    assert t["err_db"] == math.ceil((-48.1 + 10 * math.log10(1.5)) * 10) / 10
    r["buckets"]["20"]["max_cfo_model_true_hz"] *= 2           # a typed-in number would not follow the record
    r["rule"]["margin"] = 2.0
    assert J.tolerance(r, 20.0, 0.0)["cfo_model_true_hz"] == math.ceil(2.0 * 2 * 2248.4)


def test_between_grid_points_the_lower_snr_bucket():
    r = _record()
    assert J.tolerance(r, 19.5, 0.0)["bucket_snr_db"] == 10.0
    assert J.tolerance(r, 19.5, 0.0) == {**J.tolerance(r, 10.0, 0.0)}
    assert J.tolerance(r, 5.0, 0.0) is None                     # the 0 dB bucket has no points
    assert J.tolerance(r, 21.0, 0.0) is None and J.tolerance(r, 10.0, 2e5) is None   # off the swept ranges


def test_expected_code_is_derived_from_the_cells():
    r = _record()
    assert J.expected_code(r, None) == 1
    assert [J.expected_code(r, s) for s in (50, 150, 250, 350, 450, 550)] == [0, None, None, 2, None, 1]
    assert J.offered(r) == [[0, 100, 0], [300, 400, 2], [500, 599, 1]]
    r["cells"][3]["outcomes"] = [[3, 3]]                         # the record changes: so does the expectation
    assert J.expected_code(r, 350) is None and J.expected_code(r, 300) == 3


def test_math_judges_start_by_equality_and_cfo_against_truth_only():
    r = _record()
    truth = {"start": 50, "packet": 75, "cfo_hz": 1000.0}
    tol = J.tolerance(r, 20.0, 0.0)["cfo_model_true_hz"]
    ok = J.judge_math(r, 20.0, 0.0, truth, {"refused": None, "packet": 75, "fine_hz": 1000.0 + tol})
    assert ok["verdict"] == "pass" and [x["name"] for x in ok["rows"]] == ["packet start", "CFO"]
    assert J.judge_math(r, 20.0, 0.0, truth, {"refused": None, "packet": 76, "fine_hz": 1000.0})["verdict"] == "fail"
    assert J.judge_math(r, 20.0, 0.0, truth, {"refused": None, "packet": 75,
                                              "fine_hz": 1000.0 + tol + 1})["verdict"] == "fail"
    assert J.judge_math(r, 30.0, 0.0, truth, {"refused": None, "packet": 75, "fine_hz": 1e3})["verdict"] == "not_judged"
    off = {"start": 150, "packet": 175, "cfo_hz": 0.0}                # between disagreeing swept starts
    assert J.judge_math(r, 20.0, 0.0, off, {"refused": None, "packet": 175, "fine_hz": 0.0})["verdict"] == "not_judged"
    none = {"start": None, "packet": None, "cfo_hz": 0.0}
    assert J.judge_math(r, 20.0, 0.0, none, {"refused": "no packet detected"})["verdict"] == "pass"
    assert J.judge_math(r, 20.0, 0.0, off, {"refused": "no packet detected"})["verdict"] == "not_judged"
    missed = J.judge_math(r, 20.0, 0.0, truth, {"refused": "no packet detected"})   # 0 expected: a missed packet
    assert missed["verdict"] == "fail" and missed["why"] == J.MISSED
    cut = {"start": 350, "packet": 375, "cfo_hz": 0.0}                  # refusal 2 expected, a packet found
    assert J.judge_math(r, 20.0, 0.0, cut, {"refused": None, "packet": 375, "fine_hz": 0.0})["verdict"] == "fail"
    assert J.judge_math(None, 20.0, 0.0, truth, {"refused": None, "packet": 75, "fine_hz": 0})["verdict"] == "not_judged"


def test_a_record_of_other_content_is_refused(tmp_path):
    p = tmp_path / "r.json"
    p.write_text(json.dumps(_record()))
    with pytest.raises(J.Refused, match="sha256"):
        J.load(p)


# -- the pinned record ----------------------------------------------------------------------------------------------
SHIPPED = Path(__file__).resolve().parents[1] / "data" / "wlansync" / "sweep-record.json"     # the open edition's


@pytest.mark.skipif(not (SHIPPED.is_file() or os.environ.get(J.ENV)),
                    reason=f"no data/wlansync/sweep-record.json in this tree and ${J.ENV} not set")
def test_one_record_serves_both_editions():
    """Coordinator, 2026-12-19: the judge pinned the private copy of the record, so the public one (the one the open
    edition ships) was refused and every run read 'not judged'. One record, with no private build path, serves both."""
    path = SHIPPED if SHIPPED.is_file() else Path(os.environ[J.ENV])
    r = J.load(path)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == J.SHA256
    assert "board" not in r["build"]["rtl"] and "rtl_label_private" not in r["build"]
    assert r["build"]["rtl"]["files"] == 99 and r["build"]["rtl_label_public"]


@needs_record
def test_the_record_tolerances_block_is_recomputed_from_its_buckets():
    r = J.load()
    assert hashlib.sha256(open(os.environ[J.ENV], "rb").read()).hexdigest() == J.SHA256
    for k, want in r["tolerances"].items():
        assert J.tolerance(r, float(k), 0.0) == want, k
    t20 = J.tolerance(r, 20.0, 0.0)
    assert (t20["cfo_rtl_model_hz"], t20["cfo_model_true_hz"], t20["err_db"]) == (245, 3373, -46.3)
    assert J.tolerance(r, 17.5, 0.0) == r["tolerances"]["15"]   # the lower bucket, as the record's rule says
    assert "lower" in r["rule"]["between_grid_points"]


# -- the live model and the profile ---------------------------------------------------------------------------------
@needs_model
@pytest.mark.parametrize("req", [{"start": 300, "snr_db": 20, "cfo_hz": 1e5}, {"start": 3100, "snr_db": 10, "cfo_hz": 0},
                                 {"start": 300, "snr_db": 6, "cfo_hz": -3e5, "packet": False}])
def test_stage_taps_equal_the_model(req):
    V, l0 = M.find()
    for c in V.request_captures({"captures": 2, "seed": 4, **req}):
        x = V.iq_of(c["words"])
        t = M.taps(l0, x)
        try:
            s = l0.sync(x)
        except l0.Refused as e:
            assert t["refused"] == str(e)
            continue
        assert t["refused"] is None and (t["start"], t["packet"], t["fine_hz"]) == (s["start"], s["packet"], s["fine_hz"])
        assert np.array_equal(t["out"], s["out"])
        run = np.convolve(t["ratio"] > l0.DETECT_THRESHOLD, np.ones(l0.DETECT_RUN), "valid")
        assert int(np.flatnonzero(run >= l0.DETECT_RUN)[0]) == t["start"]


def _live(tmp_path, **values):
    return catalogue.profile("wlansync")(tmp_path, values)


def _texts(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _texts(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _texts(v)


FORBIDDEN = re.compile(r"bit[- ]exact|fixed[- ]point model|stream\s+model|harness|gateway|emitter|descriptor|"
                       r"\bl[0-3]\b|wlansync_tutorial|worker|\.py\b|[/]home[/]", re.I)


@needs_model
@needs_record
def test_the_demo_runs_judges_and_says_only_public_text(tmp_path):
    entry = catalogue.entry("wlansync")
    assert entry["title"] == "Wi-Fi sync (WLAN_Sync)"
    live = _live(tmp_path)
    assert live.SERIES == "0.3"
    msgs = list(live.factory("math"))
    blocks = msgs[0][1]["graph"]["blocks"]
    assert [b["name"] for b in blocks] == ["source", "channel", "sync", "judge"]
    seen = {(h.get("block"), v) for v, h, _ in msgs[1:]}
    for b in blocks:
        assert all((b["name"], v) in seen for v in b["views"]), b["name"]
    corr = next(h for v, h, _ in msgs if v == "correlation")
    assert corr["threshold"] == 0.5 and corr["marker"]["label"] == "trigger"
    out = next(h for v, h, _ in msgs if v == "envelope" and h["block"] == "sync")
    assert [m["label"] for m in out["markers"]] == ["L-STF", "L-LTF", "L-SIG"]
    judged = [h for v, h, _ in msgs if h and h.get("block") == "judge"]
    assert len(judged) == 4 and all(h["verdict"] == "pass" for h in judged)
    assert judged[0]["tolerance"] == J.load()["tolerances"]["20"]
    inside = [live.api("GET", "/api/sync/graph", {})[1], live.api("GET", "/api/sync/minis", {"packet": ["0"]})[1]]
    inside += [live.api("GET", "/api/sync/view", {"packet": ["0"], "stage": [s]})[1]
               for s in ("prefilter", "detect", "estimate", "output")]
    assert all(v["views"] and v["views"][0]["kind"] != "note" for v in inside[2:])
    text = " ".join(_texts([msgs[0][1], [h for _, h, _ in msgs[1:]], inside, entry]))
    assert not FORBIDDEN.findall(text), FORBIDDEN.findall(text)
    sentences = [s for s in re.split(r"(?<=[.;])\s+", text) if "Python2HLS" in s]
    assert len(set(sentences)) <= 1 and all(s.count("Python2HLS") == 1 for s in sentences)
    cited = re.findall(r"(IEEE Std )?802\.11-\d{4}(?:, (\d+(?:\.\d+)*))?", text)   # a citation names a clause
    assert cited and all(std and clause for std, clause in cited), cited
    assert all(n["clause"] is None or re.fullmatch(r"\d+(\.\d+)*", n["clause"]) for n in inside[0]["nodes"])


@needs_model
@needs_record
def test_knobs_offer_only_the_record_cells(tmp_path):
    live = _live(tmp_path)
    k = {x["name"]: x for x in live.knobs("math")["channel"]}
    assert (k["snr_db"]["min"], k["snr_db"]["max"]) == (3.0, 40.0)
    assert (k["cfo_hz"]["min"], k["cfo_hz"]["max"]) == (-500e3, 500e3)
    said = live.control({"cmd": "set", "block": "source", "param": "start", "value": 3000})
    assert said["state"] == "refused" and "Error" not in said["message"], said
    assert "3000 is not offered" in said["message"] and "disagree" in said["message"] and "Offered: " in said["message"]
    assert live.values["source"]["start"] == 300
    assert live.control({"cmd": "set", "block": "source", "param": "start", "value": 3100})["state"] == "ready"
    judged = [h for v, h, _ in live.factory("math") if h and h.get("block") == "judge"]
    assert all(h["rows"][0]["name"] == "outcome" and h["verdict"] == "pass" for h in judged)
    live.control({"cmd": "set", "block": "source", "param": "packet", "value": False})
    judged = [h for v, h, _ in live.factory("math") if h and h.get("block") == "judge"]
    assert all(h["rows"][0]["reference"] == J.expected_code(J.load(), None) for h in judged)


def test_without_the_model_every_glance_says_why(tmp_path, monkeypatch):
    monkeypatch.delenv(M.ENV, raising=False)
    live = _live(tmp_path)
    msgs = list(live.factory("math"))
    for b in msgs[0][1]["graph"]["blocks"]:
        assert M.NOT_INSTALLED in b["note"]
    assert {h["block"] for _, h, _ in msgs[1:]} == {"source", "channel", "sync", "judge"}


# -- the record's rule as P2H d2a8a13 states it ----------------------------------------------------------------------
def _row(status, model_status, **kw):
    return {"index": 0, "status": status, "model_status": model_status, "packet_rtl": 325, "packet_model": 325,
            "cfo_rtl_hz": 50e3, "cfo_model_hz": 50e3, "err_db": -48.6, "verdict_rtl": None, **kw}


@needs_record
@pytest.mark.parametrize("snr,start,rtl,model,want", [
    (20.0, 300, 0, None, ("pass", "pass")),
    (20.0, 3300, 2, "the packet ends inside the timing search", ("pass", "pass")),
    (20.0, None, 1, "no packet detected", ("pass", "pass")),
    (20.0, 3550, 0, None, ("not_judged", "not_judged")),
    (1.0, 300, 0, None, ("not_judged", "not_judged"))])
def test_the_record_rule_on_the_pinned_record(snr, start, rtl, model, want):
    r = J.load()
    assert J.expected_code(r, 300) == 0 and J.expected_code(r, 3300) == 2 and J.expected_code(r, None) == 1
    code = r["model_status"].get(model, 0) if model else 0
    if model:
        assert code == rtl, (model, r["model_status"])
    truth = {"start": start, "packet": None if start is None else start + 25, "cfo_hz": 50e3}
    taps = {"refused": model, "packet": truth["packet"], "fine_hz": 50e3}
    got = (J.judge_rtl(r, snr, 50e3, _row(rtl, code), start)["verdict"],
           J.judge_math(r, snr, 50e3, truth, taps)["verdict"])
    assert got == want
    missed = J.judge_math(r, 20.0, 50e3, {"start": 300, "packet": 325, "cfo_hz": 50e3},
                          {"refused": "no packet detected"})
    assert missed["verdict"] == "fail"


# -- the rtl backend, against a gateway of the public result form ----------------------------------------------------
def _gateway(tmp_path, answer):
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, cookie=None):
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            if cookie:
                self.send_header("Set-Cookie", f"algosilicon_eval={cookie}; HttpOnly")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._send(200, {"product": "wlansync"})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
            if self.path == "/api/activate":
                return self._send(200, {"state": "active"}, cookie="c")
            code, payload = answer(body)
            self._send(code, payload)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    inv = tmp_path / "invite.json"
    inv.write_text(json.dumps({"token": "t"}))
    return srv, f"http://127.0.0.1:{srv.server_address[1]}", inv


def _result(req, sha):
    rows = [{"index": j, "status": 0, "start_true": req["start"], "packet_rtl": req["start"] + 25,
             "packet_model": req["start"] + 25, "cfo_true_hz": req["cfo_hz"], "cfo_rtl_hz": req["cfo_hz"] + 100.0,
             "coarse_cfo_rtl_hz": req["cfo_hz"] + 900.0, "cfo_model_hz": req["cfo_hz"], "delay_clocks": 412,
             "err_db": -48.6, "err_db_whole": -30.0, "verdict_rtl": "pass", "verdict_math": "pass",
             "expected_status": 0, "has_packet": True, "complete": True, "model_status": 0, "model_status_text": "",
             "samples_rtl": [[0.25, -0.25]] * 400, "samples_model": [[0.25, -0.24]] * 400}
            for j in range(req["captures"])]
    return {"rows": rows, "input_sha256": sha, "passed": True, "tolerance": {"cfo_hz": 368},
            "tolerance_source": {"sha256": J.SHA256, "date": "2026-12-19"}, "rtl_label_public": "wlansync RTL 11ef18353af8"}


@needs_model
@needs_record
def test_the_rtl_backend_draws_the_hosted_rows_beside_the_model(tmp_path):
    GatewayClient = _gateway_client()
    from radiolab.demos import wlansync_rtl as R
    from radiolab.demos.wlansync import NO_BOARD, Wlansync
    V, _ = M.find(None)
    offer = {"on": True}

    def answer(req):
        if not offer["on"]:
            return 400, {"error": "combination_not_offered"}
        return 200, {"session": {}, "result": _result(req, V.request_sha256(req))}
    srv, origin, inv = _gateway(tmp_path, answer)
    try:
        client = R.Client(GatewayClient(origin, inv, spacing_s=0.0))
        assert client.activate() == "active"
        live = Wlansync(tmp_path / "c", {"source": {"captures": 2}}, rtl=client)
        assert "rtl" in live.backends()
        msgs = list(live.factory("rtl"))
        head = msgs[0][1]
        assert head["label"].startswith("the RTL built from WLAN_Sync's HLS C++") and "was given exactly the input" in head["label"]
        assert "11ef18353af8" not in head["label"] and head["label_title"].endswith("wlansync RTL 11ef18353af8")
        sync = next(b for b in head["graph"]["blocks"] if b["name"] == "sync")
        assert f"Board: {NO_BOARD}." in sync["note"]
        rtl = [(v, h) for v, h, _ in msgs[1:] if h.get("basis") == "RTL"]
        assert {(h["block"], v) for v, h in rtl} == {("sync", "constellation"), ("sync", "estimates"), ("sync", "envelope"),
                                                  ("judge", "estimates")}
        judged = [h for v, h in rtl if h["block"] == "judge"]
        assert len(judged) == 2 and all(h["verdict"] == "pass" for h in judged)
        said = [r["words"]["verdict"] for r in judged[0]["rows"] if r.get("reference_kind") == "estimate"]
        assert said and all(w.startswith("pass (") and "agrees" not in w for w in said), said
        out = live.api("GET", "/api/sync/view", {"packet": ["1"], "stage": ["output"]})[1]
        assert [(v["kind"], v["basis"], v["n"]) for v in out["views"]] == [("iq", "RTL", 400), ("iq", "model", 400)]
        offer["on"] = False                                   # the hosted RTL refuses: the page says so plainly
        live.control({"cmd": "set", "block": "channel", "param": "snr_db", "value": 25.0})
        msgs = list(live.factory("rtl"))
        held = [h for _, h, _ in msgs[1:] if h.get("basis") == "RTL"]
        assert held and all(h["withheld"] == R.REFUSED["combination_not_offered"] for h in held)
        assert "does not offer this setting" in next(b for b in msgs[0][1]["graph"]["blocks"]
                                                    if b["name"] == "sync")["note"]
        bad = R.check({**_result({"captures": 1, "start": 300, "cfo_hz": 0.0}, "0" * 64), "rows": []}, 1)
        assert bad == "the result holds 0 rows for 1 captures"
    finally:
        srv.shutdown()
    plain = Wlansync(tmp_path / "d")
    assert "rtl" not in plain.backends()
    note = next(b for b in plain.factory("math").__next__()[1]["graph"]["blocks"] if b["name"] == "sync")["note"]
    assert "RTL: no RTL is configured" in note and f"Board: {NO_BOARD}." in note


@needs_tour
def test_the_tour_is_seven_bilingual_steps_in_public_words():
    spec = json.loads(TOUR.read_text())
    assert len(spec["steps"]) == 7 and all(set(s["caption"]) == {"en", "zh"} for s in spec["steps"])
    assert {s["op"] for s in spec["steps"]} >= {"demo", "view", "inside", "backend"}
    lines = [t for s in spec["steps"] for t in s["caption"].values()] + [t for c in spec["cards"].values()
                                                                          for t in c.values()]
    text = " ".join(lines)
    assert not FORBIDDEN.findall(text), FORBIDDEN.findall(text)
    for lang in ("en", "zh"):
        said = [s for s in spec["steps"] if "Python2HLS" in s["caption"][lang]]
        assert len(said) <= 1 and all(re.split(r"(?<=[.。;])\s*", s["caption"][lang]).__len__() >= 1 for s in said)
        assert sum(len([x for x in re.split(r"(?<=[.。;])\s*", s["caption"][lang]) if "Python2HLS" in x])
                   for s in said) <= 1
    cited = re.findall(r"(IEEE Std )?802\.11-\d{4}(?:, (\d+(?:\.\d+)*)| 第 (\d+(?:\.\d+)*) 条)?", text)
    assert cited and all(std and (a or b) for std, a, b in cited), cited


def _fake_rtl(wall_s=2.0, state="ok"):
    """A hosted RTL stand-in: the _result rows, answered in ``wall_s`` (as the client measured it)."""
    V, _ = M.find(None)

    def call(req):
        res = {**_result(req, V.request_sha256(req)), "state": state, "plain": None, "wall_s": wall_s}
        if state != "ok":
            res.update(rows=[], input_sha256=None, plain="the hosted RTL does not offer this setting")
        return res
    return call


@needs_model
@needs_record
def test_the_rtl_rate_is_the_rtl_round_trip_never_the_models(tmp_path):
    """Review 2026-12-19 F1: 'Compute speed: rtl 355 packets/s' was the model's time labelled rtl."""
    from radiolab.demos.wlansync import Wlansync
    live = Wlansync(tmp_path / "c", {"source": {"captures": 2}}, rtl=_fake_rtl(2.0))
    head = next(iter(live.factory("rtl")))[1]
    assert head["backends"]["rtl"]["packets_per_s"] == pytest.approx(1.0)     # 2 captures over a 2 s round trip
    assert head["throughput"]["packets_per_s"] == pytest.approx(1.0)
    assert "round trip" in head["backends"]["rtl"]["timed"]
    refused = Wlansync(tmp_path / "d", {"source": {"captures": 2}}, rtl=_fake_rtl(2.0, state="refused: x"))
    head = next(iter(refused.factory("rtl")))[1]
    assert head["backends"]["rtl"]["packets_per_s"] is None and "timed" not in head["backends"]["rtl"]


INTERNAL = re.compile(r"\b(coarse_hz|fine_hz|timing|status \d|latency|sha256|bucket|refusal code)\b|\|[^|]*\|\^2|"
                      r"\b\d{7,}\b")


def _page(live, backend):
    """Every string the page receives for ``backend``: the stream, the inside graph and every stage view."""
    msgs = list(live.factory(backend))
    inside = [live.api("GET", "/api/sync/graph", {})[1]]
    inside += [live.api("GET", "/api/sync/view", {"packet": ["0"], "stage": [s]})[1]
               for s in ("prefilter", "detect", "estimate", "output")]
    return msgs, inside, " ".join(_texts([[h for _, h, _ in msgs], inside]))


@needs_model
@needs_record
def test_the_page_names_every_quantity_in_plain_words(tmp_path):
    """Review 2026-12-19 F4: coarse_hz, 'status 0', 'latency 23830 clock', a sha256 prefix, 'Record sha256', 'per SNR
    bucket' and a |...|^2 title reached the page."""
    from radiolab.demos.wlansync import Wlansync
    live = Wlansync(tmp_path / "c", {"source": {"captures": 2}}, rtl=_fake_rtl(2.0))
    for backend in ("math", "rtl"):
        msgs, inside, text = _page(live, backend)
        assert not INTERNAL.findall(text), (backend, INTERNAL.findall(text))
    head = msgs[0][1]
    assert "the server was given exactly the input this page shows" in head["label"]
    est = next(v for v in inside[3]["views"] if v["kind"] == "grid")
    assert est["columns"] == ["estimate", "value", "truth"]
    assert [r[0] for r in est["rows"]][0] == "coarse CFO estimate (Hz)" and est["rows"][2][2] == "325"
    series = next(v for v in inside[3]["views"] if v["kind"] == "series")
    assert max(series["data"]) == pytest.approx(1.0)
    rows = next(h for v, h, _ in msgs if v == "estimates" and h["block"] == "sync" and h["basis"] == "RTL")["rows"]
    delay = next(r for r in rows if r["name"] == "delay")["words"]["value"]
    assert delay == f"412 clocks ({412 / M.clock_hz() * 1e6:.1f} µs at {M.clock_hz() / 1e6:g} MHz)"
    assert next(r for r in rows if r["name"] == "outcome")["words"]["value"] == "packet found"


@needs_model
@needs_record
@needs_tour
def test_python2hls_is_named_once_across_the_page_and_the_tour(tmp_path):
    """Review 2026-12-19 F5: the Sync note, the inside view and the tour each named Python2HLS."""
    from radiolab.demos.wlansync import Wlansync
    spec = json.loads(TOUR.read_text())
    live = Wlansync(tmp_path / "c", {"source": {"captures": 1}}, rtl=_fake_rtl(2.0))
    page = " ".join(_page(live, b)[2] for b in ("math", "rtl")) + " " + " ".join(_texts(catalogue.entry("wlansync")))
    for lang in ("en", "zh"):
        tour = " ".join([s["caption"][lang] for s in spec["steps"]] + [c[lang] for c in spec["cards"].values()])
        assert page.count("Python2HLS") + tour.count("Python2HLS") == 1, lang


@needs_model
@needs_record
def test_refusals_and_limits_read_as_what_they_mean(tmp_path):
    """Review 2026-12-19 F6: a refusal read 'refusal code · pass' over '2 | 2 | 0', the RTL rows 'agrees', the error
    power a bare limit, and the start knob's hint 'refusal 2'."""
    r, past = J.load(), J.outcome(2)
    assert past == "the packet runs past the end of the window" and J.outcome(1) == "no packet found"
    live = _live(tmp_path)
    hint = next(k for k in live.knobs("math")["source"] if k["name"] == "start")["note"]
    assert "refusal" not in hint and past in hint and "the whole packet is inside" in hint, hint
    assert live.control({"cmd": "set", "block": "source", "param": "start", "value": 3100})["state"] == "ready"
    rows = [h["rows"][0] for v, h, _ in live.factory("math") if h and h.get("block") == "judge"]
    assert rows and all(x["words"] == {"value": past, "reference": past, "difference": "",
                                       "verdict": f"pass (the model reports: {past}, as expected)"} for x in rows)
    refusal = J.judge_rtl(r, 20.0, 50e3, _row(2, 2), 3300)["rows"][0]["words"]
    assert refusal == {"value": past, "reference": past, "difference": "",
                       "verdict": f"pass (the RTL and the model both report: {past}, as expected)"}
    ok = J.judge_rtl(r, 20.0, 50e3, _row(0, 0), 300)
    tol, said = ok["tolerance"], [x["words"]["verdict"] for x in ok["rows"]]
    assert said == ["pass (same sample)", f"pass (within ±{tol['cfo_rtl_model_hz']} Hz)", "pass (within the limit)"]
    err = ok["rows"][2]
    assert err["name"] == "output error power vs the model"
    assert (err["words"]["value"], err["words"]["reference"]) == ("\u221248.6 dB", f"limit {J.db(tol['err_db'])}")
    missed = J.judge_rtl(r, 20.0, 50e3, _row(0, 0, err_db=tol["err_db"] + 1), 300)["rows"][2]["words"]["verdict"]
    assert missed == "fail (above the limit)"


@needs_model
@needs_record
def test_the_start_is_explained_and_unjudged_rows_say_so_once(tmp_path):
    """Review 2026-12-19 F7: 'packet start 325' with no word of why 325 when the packet was sent at 300; the trigger
    compared with 300 (before the prefilter) and the start with 325 (after it); five 'not judged: ...' rows."""
    from radiolab.demos.wlansync import Wlansync
    live = Wlansync(tmp_path / "c", {"source": {"captures": 2}}, rtl=_fake_rtl(2.0))
    delay = (len(live.l0.TAPS) - 1) // 2                       # the prefilter's group delay, from its taps
    want = f"{300 + delay} = the packet's first sample 300 + the prefilter's {delay}-sample delay"
    for backend, basis in (("math", "model"), ("rtl", "RTL")):
        msgs = list(live.factory(backend))
        sync = next(h for v, h, _ in msgs if v == "estimates" and h["block"] == "sync" and h["basis"] == basis)
        judge = next(h for v, h, _ in msgs if v == "estimates" and h["block"] == "judge" and h["basis"] == basis)
        start = next(r for r in judge["rows"] if r["name"] in ("packet start", "packet start (model vs truth)"))
        assert start["words"]["reference"] == want, (backend, start)
        assert sync["note"].startswith("Not judged here: ") and all(r["words"]["verdict"] == "" for r in sync["rows"])
        assert not any("not judged" in str(r.get("words")) for r in sync["rows"])
    by = {r["name"]: r for r in next(h for v, h, _ in live.factory("math")
                                     if v == "estimates" and h["block"] == "sync")["rows"]}
    assert by["packet start"]["reference"] == 300 + delay     # one basis
    assert by["trigger"]["reference"] is None and by["trigger"]["words"]["reference"] == "—"   # review 2 F4
    note = next(h for v, h, _ in live.factory("math") if v == "estimates" and h["block"] == "sync")["note"]
    assert note.endswith(f"after the prefilter: true start {want}."), note
    assert by["packet start after the trigger"]["reference"] == 300 + delay - by["trigger"]["value"]


def _free_port() -> int:
    import socket
    with socket.socket() as k:
        k.bind(("127.0.0.1", 0))
        return k.getsockname()[1]


def test_an_unreachable_rtl_server_is_a_stated_absence_retried_never_a_crash(tmp_path):
    """Coordinator, 2026-12-19: the serve crashed at start (URLError, exit 1) when its gateway was not listening yet.
    The client says 'the RTL server is not reachable' for activation and for a run, and tries again on the next run."""
    GatewayClient = _gateway_client()
    from radiolab.demos import wlansync_rtl as R
    inv = tmp_path / "inv.json"
    inv.write_text('{"token": "t"}')
    client = R.Client(GatewayClient(f"http://127.0.0.1:{_free_port()}", inv, spacing_s=0.0, timeout_s=5.0))
    assert client.activate() == R.UNREACHABLE
    tried = []
    client.activate = lambda f=client.activate: tried.append(1) or f()
    out = client({"captures": 1})
    assert out["state"] == R.UNREACHABLE and out["plain"] == "the RTL server is not reachable" and tried == [1], out


@needs_model
def test_the_serve_comes_up_with_math_when_its_rtl_server_is_not_listening(tmp_path):
    """Coordinator, 2026-12-19: `serve --rtl-origin` against a closed port serves the page (math), never exits 1."""
    import subprocess, sys, time, urllib.request
    from pathlib import Path
    inv = tmp_path / "inv.json"
    inv.write_text('{"token": "t"}')
    port = _free_port()
    cmd = [sys.executable, "-m", "radiolab.demos.wlansync", "serve", "--port", str(port), "--cache", str(tmp_path / "c"),
           "--rtl-origin", f"http://127.0.0.1:{_free_port()}", "--invitation", str(inv)]
    proc = subprocess.Popen(cmd, cwd=Path(__file__).resolve().parent.parent, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT)
    try:
        code, end = None, time.monotonic() + 60
        while code is None and time.monotonic() < end and proc.poll() is None:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2) as r:
                    code = r.status
            except OSError:
                time.sleep(0.5)
        assert code == 200, (proc.poll(), proc.stdout.read().decode()[-800:] if proc.poll() is not None else "")
    finally:
        proc.kill()
        proc.wait(timeout=10)
