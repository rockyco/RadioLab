# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Phase F: the live flowgraph -- knob validation, downstream-only recompute, the TX field markers against the
standard's durations, the session graph's shape, a WebSocket round trip and the rtl greying under a stub gateway."""
import json
import math
import socket
import sys
import threading
import time
from collections import Counter
from pathlib import Path

import numpy as np
import pytest

from radiolab.core.session import Session
from radiolab.demos import wifi_knobs as K
from radiolab.demos import wifi_views
from radiolab.demos.wifi_live import Live
from radiolab.models import wifi as model
from radiolab.models.wifi import tx_model
from radiolab.views import compute, protocol, server

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ws import _handshake, _masked, _read_frame  # noqa: E402

US = 20  # samples per microsecond at 20 MS/s


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    return Live(tmp_path_factory.mktemp("live"), {"tx": {"packets": 4}})


def test_knob_spec_validation():
    spec = K.spec(K.DEFAULTS, ["math"])
    assert K.validate(spec["channel"], "snr_db", "12.5") == 12.5
    assert K.validate(spec["tx"], "mcs", "5") == 5 and K.validate(spec["tx"], "format", "VHT") == "VHT"
    assert K.validate(spec["tx"], "packets", 3.0) == 3
    for text in ("0", "50", "100", "200"):            # a <select> sends String(200.0) = "200" for the float choice
        assert K.validate(spec["channel"], "delay_spread_ns", text) == float(text)
    for block, param, value, why in (("channel", "snr_db", 99, "out of range"), ("channel", "volume", 1, "no knob"),
                                     ("tx", "packets", 2.5, "integer"), ("tx", "mcs", 9, "one of"),
                                     ("channel", "cfo_hz", "fast", "number")):
        with pytest.raises(ValueError, match=why):
            K.validate(spec[block], param, value)
    locked = K.spec(K.DEFAULTS, ["math", "board"], locked=K.RECORDED)
    with pytest.raises(ValueError, match="greyed: recorded run"):
        K.validate(locked["channel"], "snr_db", 10)
    assert any("illustrative exponential profiles" in (k.get("note") or "") for k in spec["channel"])


def test_the_trace_knob_adds_the_holds_to_the_measured_spectra(live):
    views = dict(K.DEFAULTS["views"], trace="max and min hold", average="exponential", forgetting=0.8, averaging=1)
    series = Counter()
    for view, h, body in wifi_views.messages(live.session, int(live.values["tx"]["gap"]), views):
        if view == "spectrum":
            series[(h["block"], h["series"])] += 1
    packets = live.values["tx"]["packets"]
    assert series == {(b, s): packets for b, s in [("tx", "out"), ("tx", "out_max"), ("tx", "out_min"),
                                                   ("channel", "in"), ("channel", "out"), ("channel", "out_max"),
                                                   ("channel", "out_min")]}
    spec = K.spec(K.DEFAULTS, ["math"])
    assert K.validate(spec["views"], "trace", "max hold") == "max hold"
    assert K.validate(spec["views"], "constellation", "points") == "points"
    assert K.validate(spec["views"], "forgetting", "0.95") == 0.95
    with pytest.raises(ValueError, match="out of range"):
        K.validate(spec["views"], "forgetting", 1.0)


@pytest.mark.private
def test_the_channel_shows_persistence_and_the_rx_a_density(live):
    views = dict(K.DEFAULTS["views"], constellation="density", wf_averaging=4)
    got, state = {}, {}
    for _ in range(4):                     # enough runs for more symbols than the point view draws
        for view, h, body in wifi_views.messages(live.session, int(live.values["tx"]["gap"]), views, state):
            if view == "constellation" and "grid" not in h:
                assert h["symbols"] <= compute.SCATTER_POINTS and h["shape"][1] == 2
    for view, h, body in wifi_views.messages(live.session, int(live.values["tx"]["gap"]), views, state):
        if view in ("persistence", "constellation", "waterfall"):
            got[view] = (h, body)
    h, body = got["persistence"]
    p = np.frombuffer(body, np.uint8).reshape(h["shape"])
    assert h["block"] == "channel" and h["dtype"] == "u8" and h["shape"] == [128, 256] and h["lo"] < h["hi"]
    assert np.all(p.max(axis=0) > 0) and p.max() == 255 and h["spectra"] > 0
    h, body = got["constellation"]
    d = np.frombuffer(body, np.uint8)
    assert h["grid"] == 128 and h["shape"] == [128, 128] and d.max() == 255 and d.min() == 0 and h["symbols"] > 0
    h, body = got["waterfall"]
    assert h["shape"][1] == views["nfft"] and np.all(np.isfinite(np.frombuffer(body, np.float32)))
    points = dict(views, constellation="points")
    for view, h, body in wifi_views.messages(live.session, int(live.values["tx"]["gap"]), points):
        if view == "constellation":
            assert "grid" not in h and h["shape"][1] == 2


@pytest.mark.private
def test_the_views_build_up_across_runs_and_restart_on_a_setting(live):
    views = dict(K.DEFAULTS["views"], constellation="density")
    state = live.views_state("math")
    assert live.views_state("math") is state                            # the same settings: the same accumulators
    symbols = []
    for _ in range(2):
        for view, h, _b in wifi_views.messages(live.session, int(live.values["tx"]["gap"]), views, state):
            if view == "constellation":
                last = h["symbols"]
        symbols.append(last)
    assert symbols[1] == 2 * symbols[0]                                  # the second run added to the first
    epoch = live.views_epoch
    live.values["channel"]["seed"] += 1                                  # the loop's own seed step: not a setting
    assert live.views_state("math") is state and live.views_epoch == epoch
    live.values["tx"]["mcs"] = (live.values["tx"]["mcs"] + 1) % 8       # a setting: a fresh start
    try:
        assert live.views_state("math") is not state and live.views_state("math") == {}
        assert live.views_epoch == epoch + 1                             # and the page is told to clear
        view, header, _b = next(live._messages(live.session, {}, dict(live.values["views"])))   # no run computed ahead
        assert view == "session" and header["views_epoch"] == live.views_epoch
    finally:
        live.values["tx"]["mcs"] = (live.values["tx"]["mcs"] - 1) % 8
        live.values["channel"]["seed"] -= 1


def _counting(monkeypatch) -> Counter:
    calls = Counter()
    run = Session._run

    def counted_run(self, block, backend, frames):   # every block invocation, the TX's in record() included
        calls[block.name] += 1
        return run(self, block, backend, frames)
    monkeypatch.setattr(Session, "_run", counted_run)
    return calls


@pytest.mark.private
def test_a_knob_recomputes_its_block_and_downstream_only(tmp_path, monkeypatch):
    live = Live(tmp_path, {"tx": {"packets": 3}})
    calls = _counting(monkeypatch)
    res = live.control({"cmd": "set", "block": "channel", "param": "snr_db", "value": 5})
    assert res["state"] == "ready" and "cached Source, MAC TX, TX-PHY" in res["message"]
    assert calls == Counter({"channel": 1, "rx": 1, "compare": 1, "mac_rx": 1})   # source, MAC and TX not recomputed
    calls.clear()
    assert live.control({"cmd": "set", "block": "views", "param": "nfft", "value": 128})["state"] == "ready"
    assert not calls                                                       # a view knob runs no block
    assert live.control({"cmd": "set", "block": "tx", "param": "mcs", "value": 4})["state"] == "ready"
    assert calls == Counter({"source": 1, "mac": 1, "tx": 1, "channel": 1, "rx": 1, "compare": 1, "mac_rx": 1})
    calls.clear()
    refused = live.control({"cmd": "set", "block": "channel", "param": "snr_db", "value": 99})
    assert refused["state"] == "refused" and not calls and live.values["channel"]["snr_db"] == 5


def _n_dbps(cfg):
    if cfg["format"] == "Non-HT":
        return tx_model.NONHT[cfg["mcs"]][0] * 4                  # Mb/s x 4 us
    bpsc, (num, den) = tx_model.HTVHT[cfg["mcs"]]
    return 52 * bpsc * num // den


@pytest.mark.parametrize("fmt,mcs,expect", [
    ("Non-HT", 4, [("L-STF", 8), ("L-LTF", 8), ("L-SIG", 4)]),
    ("HT-MF", 3, [("L-STF", 8), ("L-LTF", 8), ("L-SIG", 4), ("HT-SIG", 8), ("HT-STF", 4), ("HT-LTF", 4)]),
    ("VHT", 5, [("L-STF", 8), ("L-LTF", 8), ("L-SIG", 4), ("VHT-SIG-A", 8), ("VHT-STF", 4), ("VHT-LTF", 4),
                ("VHT-SIG-B", 4)]),
])
def test_tx_field_markers_are_the_standard_durations(fmt, mcs, expect):
    cfg = K.tx_cfg({"format": fmt, "mcs": mcs, "coding": "BCC", "length": 100})
    mpdu = model.mpdu_for(cfg)
    x = model.transmit(cfg, mpdu)
    fl = wifi_views.fields(cfg, x.size)
    assert fl[0]["start"] == 0 and all(a["end"] == b["start"] for a, b in zip(fl, fl[1:])) and fl[-1]["end"] == x.size
    assert [(f["name"], (f["end"] - f["start"]) / US) for f in fl[:-1]] == expect
    n_sym = math.ceil((16 + 8 * len(mpdu) + 6) / _n_dbps(cfg))      # SERVICE + PSDU + tail, one BCC encoder
    assert (fl[-1]["name"], fl[-1]["end"] - fl[-1]["start"]) == ("Data", n_sym * 4 * US)


def test_session_graph_json_shape(live):
    h = live.session_header("math")
    g = h["graph"]
    assert [b["name"] for b in g["blocks"]] == ["source", "mac", "tx", "channel", "rx", "compare", "mac_rx"]
    for b in g["blocks"]:
        assert set(b) >= {"name", "title", "inputs", "outputs", "backends", "views", "mini", "knobs"}
        assert b["mini"] == (b["views"] or [None])[0] and all({"name", "dtype"} <= set(p) for p in b["inputs"] + b["outputs"])
        assert b["views"] and b["mini"] == b["views"][0]      # every block a glance (flow.live), a note its caption
    assert {(e["src"], e["dst"]) for e in g["edges"]} == {("source.data", "mac.data"), ("mac.psdu", "tx.psdu"),
                                                          ("tx.samples", "channel.in"), ("channel.out", "rx.in"),
                                                          ("tx.payload", "compare.tx"), ("rx.bytes", "compare.rx"),
                                                          ("tx.payload", "mac_rx.sent"), ("rx.bytes", "mac_rx.rx")}
    rates = {e["src"]: (e["dtype"], e["rate_hz"]) for e in g["edges"]}
    assert rates["tx.samples"] == ("c64", 20e6) and rates["rx.bytes"][0] == "u8"
    assert [k["name"] for k in h["knobs"]["views"]] == ["nfft", "depth", "trace", "average", "averaging", "forgetting",
                                                     "wf_averaging", "constellation"]
    json.dumps(h)


def _read_until_quiet(s, secs=3.0):
    out, s_timeout = [], s.gettimeout()
    s.settimeout(secs)
    try:
        while True:
            op, data = _read_frame(s)
            if op == 8:
                break
            if op == 9:          # a public stream's ping (the browser answers it): no message
                continue
            out.append(protocol.decode(data))
    except socket.timeout:
        pass
    s.settimeout(s_timeout)
    return out


def _by_block(msgs):
    got = {}
    for h, body in msgs:
        if h["view"] not in ("session", "status"):
            key = (h.get("block"), h["view"], h.get("series"), h.get("packet"))
            got[key] = body if body is not None else json.dumps(h.get("row") or h.get("estimates"), sort_keys=True)
    return got


@pytest.mark.private
def test_websocket_set_snr_refreshes_downstream_views_only(tmp_path):
    live = Live(tmp_path, {"tx": {"packets": 3}})
    srv = server.make_server(live.factory, port=0, control=live.control)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with socket.create_connection(srv.server_address, timeout=10) as s:
            _handshake(s, "/ws?rate=1000&backend=math")
            first = _read_until_quiet(s)
            assert first[0][0]["view"] == "session"
            s.sendall(_masked(1, json.dumps({"cmd": "set", "block": "channel", "param": "snr_db", "value": 5}).encode()))
            second = _read_until_quiet(s, 20.0)
    finally:
        srv.shutdown()
        srv.server_close()
    states = [h["state"] for h, _ in second if h["view"] == "status"]
    assert states == ["processing", "ready"]
    assert any(h["view"] == "session" for h, _ in second)
    a, b = _by_block(first), _by_block(second)
    tx = [k for k in a if k[0] == "tx"]
    assert tx and all(a[k] == b[k] for k in tx)                             # TX unchanged
    for block in ("channel", "rx", "compare"):
        keys = [k for k in a if k[0] == block and k in b]
        assert keys and any(a[k] != b[k] for k in keys), block              # refreshed
    rows = [json.loads(b[k])["status"] for k in b if k[1] == "packets"]
    assert rows and "equal" not in rows


class _StubGateway:
    state = "active"


def test_rtl_greys_out_a_combination_the_stub_gateway_does_not_offer():
    live = Live.__new__(Live)   # the knob logic alone: no gateway request is sent
    live.values = json.loads(json.dumps(K.DEFAULTS))
    live.values["rx"]["backend"] = "rtl"
    live.rtl, live.board = (_StubGateway(), {}), None
    live.offer = {"state": "active", "cases": {"htmf_bcc_mcs3_l100": 4}}
    spec = live.knobs("rtl")
    mcs = next(k for k in spec["tx"] if k["name"] == "mcs")
    assert 3 not in mcs["disabled"] and mcs["disabled"][4] == "the RTL run offers no HT-MF MCS 4 BCC case of 100 octets"
    assert "VHT" in next(k for k in spec["tx"] if k["name"] == "format")["disabled"]
    assert spec["tx"][4]["note"] == "sent to the RTL run in batches of at most 4 packets"
    with pytest.raises(ValueError, match="greyed: the RTL run offers no"):
        K.validate(spec["tx"], "mcs", 4)
    live.values["tx"]["mcs"] = 4                       # an unoffered case greys the rtl backend itself
    assert "rtl" in live.knobs("rtl")["rx"][0]["disabled"]
    assert K.spec(live.values, ["math"])["tx"][1]["disabled"] == {}       # math greys nothing


@pytest.mark.private
def test_the_loop_brings_new_packets_under_math_and_a_bounded_cache(tmp_path, monkeypatch):
    from radiolab.flow import live as flow_live   # the cache bound is the core's
    live = Live(tmp_path, {"tx": {"packets": 3}, "channel": {"snr_db": 25}})
    seed = live.values["channel"]["seed"]
    msgs = lambda it: _by_block([({**h, "view": v}, b) for v, h, b in it])  # noqa: E731
    first = msgs(live.factory("math"))
    second = msgs(live.next_run("math"))
    assert live.values["channel"]["seed"] == seed + 3                       # packet i draws seed + i: no repeat
    tx_bytes = [k for k in first if k[0] == "tx" and k[1] == "bytes"]
    assert len(tx_bytes) == 3 and len({first[k] for k in tx_bytes}) == 3    # every packet its own payload ...
    assert all(first[k] != second[k] for k in tx_bytes)                     # ... and every run new ones
    assert any(first[k] != second.get(k) for k in first if k[0] == "channel")
    for run in (first, second):                                             # and the RX still matches the TX
        rows = [json.loads(v) for k, v in run.items() if k[0] == "compare" and k[1] == "packets" and k[3] is not None]
        assert len(rows) == 3 and all(r["bytes_equal"] and r["fcs_ok"] for r in rows)
    list(live.next_run("math"))
    assert live.values["channel"]["seed"] == seed + 3                       # several viewers: one advance a second
    monkeypatch.setattr(flow_live, "CACHE_MAX_BYTES", 0)
    monkeypatch.setattr(flow_live, "CACHE_KEEP_S", 0.0)
    if live._ahead is not None:
        live._ahead["done"].wait(60)
    monkeypatch.setattr(live, "_run_ahead", lambda: None)   # the prune alone: no run computed ahead after it
    live._advanced = 0.0
    list(live.next_run("math"))
    assert not list((tmp_path / "blocks").glob("*.npz"))


def test_the_next_run_is_computed_ahead_and_equals_one_computed_in_place(tmp_path):
    """The loop never stops to compute: while a run streams, the next one (seed + packets) is computed in a thread;
    next_run takes it and it is the run a fresh Live at that seed computes. A knob change drops it."""
    def rows_and_bytes(live, msgs):
        out = [(v, h.get("block"), h.get("packet"), h.get("row", {}).get("status"), bytes(b or b""))
               for v, h, b in msgs if v in ("bytes", "packets", "constellation")]
        return out
    # the constellation as points: the run's own symbols (a density adds the runs up by design, wifi_views.view_state)
    live = Live(tmp_path / "a", {"tx": {"packets": 3}, "views": {"constellation": "points"}})
    list(live.factory("math"))
    ahead = live._ahead
    assert ahead is not None and ahead["values"]["channel"]["seed"] == live.values["channel"]["seed"] + 3
    assert ahead["done"].wait(60) and ahead["result"] is not None
    got = rows_and_bytes(live, live.next_run("math"))
    assert live.session is ahead["result"][1]                               # the run computed ahead was taken
    fresh = Live(tmp_path / "b", {"tx": {"packets": 3}, "channel": {"seed": live.values["channel"]["seed"]},
                                  "views": {"constellation": "points"}})
    assert got == rows_and_bytes(fresh, fresh.factory("math"))
    assert live._ahead is not None and live._ahead["done"].wait(60)         # and the one after it is on its way
    live.control({"cmd": "set", "block": "channel", "param": "snr_db", "value": 12})
    stale = live._ahead
    live._advanced = 0.0
    list(live.next_run("math"))
    assert live.values["channel"]["snr_db"] == 12 and live.session is not (stale or {}).get("result", (0, 0))[1]
    rows = [r for r in live.session.run["per_packet"]]
    assert len(rows) == 3


def test_a_stream_keeps_its_run_while_a_chain_is_rebuilt(live):
    """set_chain holds no session while it builds the new chain (seconds); a stream already open goes on with the
    session it was opened on, never reading the Live's mid-build state."""
    messages = live.factory("math")
    first = next(iter(messages))
    with live.lock:
        held, live.session = live.session, None        # what set_chain leaves while _build runs
        try:
            rest = list(messages)
        finally:
            live.session = held
    assert first[0] == "session" and len(rest) > 1


@pytest.mark.private
def test_a_refused_backend_is_never_taken_up_later_without_a_click(tmp_path, monkeypatch):
    """A switch the profile refuses is refused once: the runs and settings after it stay on the backend that runs, also
    once the refused one could run (found 2026-12-24: every loop asked for it again, and the page changed by itself)."""
    live = Live(tmp_path, {"tx": {"packets": 1}})
    why = {"now": "it cannot run at these settings"}
    monkeypatch.setattr(live, "switch_refused", lambda backend: why["now"])
    monkeypatch.setattr(live, "extra_backends", lambda: ["rtl"])
    real, asked = live.factory, []
    monkeypatch.setattr(live, "factory", lambda backend=None, **how: (asked.append(backend), real(backend, **how))[1])
    srv = server.make_server(live.factory, port=0, control=live.control, loop=True, next_run=live.next_run)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with socket.create_connection(srv.server_address, timeout=10) as s:
            _handshake(s, "/ws?rate=20&backend=rtl")
            first = _some(s, 3.0)
            why["now"] = None                                  # the refused backend could run from here on
            s.sendall(_masked(1, json.dumps({"cmd": "set", "block": "channel", "param": "snr_db", "value": 30}).encode()))
            later = _some(s, 4.0)
    finally:
        srv.shutdown()
        srv.server_close()
    said = [h for h, _ in first + later if h["view"] == "status" and h["state"] == "refused"]
    assert len(said) == 1 and said[0]["message"] == "it cannot run at these settings"
    headers = [h for h, _ in first + later if h["view"] == "session"]
    assert len(headers) >= 3 and {h["backend"] for h in headers} == {"math"}, [h["backend"] for h in headers]
    assert asked[0] == "rtl" and "rtl" not in asked[1:]


def _some(s, seconds):
    """What arrives in ``seconds`` of a looping stream."""
    out, end = [], time.monotonic() + seconds
    while (left := end - time.monotonic()) > 0:
        s.settimeout(left)
        try:
            op, data = _read_frame(s)
        except socket.timeout:
            break
        if op == 2:
            out.append(protocol.decode(data))
    return out
