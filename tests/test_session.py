# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Session on the generic tone demo: record -> process -> views, the content-hash cache,
a backend switch that re-runs only downstream, and a throughput that is measured."""
from collections import Counter

import numpy as np

import pytest

from radiolab.core import Frame, session as session_mod
from radiolab.core.session import Session
from radiolab.demos import tone
from radiolab.views import protocol

RECORD_KEYS = {"graph", "backends", "input_sha256", "packets", "wall_s", "packets_per_s", "per_packet", "basis"}
ROW_KEYS = {"index", "cfg", "bytes_equal", "n_bytes", "fcs_ok", "status", "first_diff"}
SCENARIO = {"source": {"packets": 10, "seed": 3}, "channel": {"snr_db": 30.0}}


def _spy(graph) -> Counter:
    """Count every backend call, keyed (block, backend)."""
    calls = Counter()
    for b in graph.blocks:
        for name, fn in list(b.backends.items()):
            def wrap(frames, _fn=fn, _key=(b.name, name), **params):
                calls[_key] += 1
                return _fn(frames, **params)
            b.backends[name] = wrap
    return calls


def _session(tmp_path, scenario=SCENARIO):
    g = tone.tone_graph()
    calls = _spy(g)
    s = Session(g, {}, tmp_path / "cache", taps=tone.TAPS)
    base = s.record(scenario)
    return g, s, base, calls


def test_ten_packets_at_high_snr_are_equal(tmp_path):
    _, s, base, _ = _session(tmp_path)
    assert base.with_name(base.name + ".sigmf-meta").exists()
    rec = s.process()
    assert set(rec) == RECORD_KEYS
    assert rec["packets"] == 10
    assert all(set(r) == ROW_KEYS for r in rec["per_packet"])
    assert [r["status"] for r in rec["per_packet"]] == ["equal"] * 10
    assert [r["index"] for r in rec["per_packet"]] == list(range(10))
    assert rec["basis"]["rx"] == "model" and rec["backends"]["rx"] == "math"
    assert len(rec["input_sha256"]) == 64


def test_compare_selects_at_low_snr(tmp_path):
    _, s, _, _ = _session(tmp_path, {"source": {"packets": 10, "seed": 3}, "channel": {"snr_db": -6.0}})
    rec = s.process()
    assert any(r["status"] == "differs" for r in rec["per_packet"])


def test_second_process_calls_no_block(tmp_path):
    g, s, base, calls = _session(tmp_path)
    s.process()
    assert calls[("channel", "math")] == calls[("rx", "math")] == calls[("compare", "math")] == 1
    calls.clear()
    first = s.process()
    assert sum(calls.values()) == 0
    again = Session(g, {}, tmp_path / "cache", taps=tone.TAPS).process(base)  # the cache is on disk
    assert sum(calls.values()) == 0
    assert again["per_packet"] == first["per_packet"] and again["wall_s"] == first["wall_s"]


def test_backend_switch_reruns_only_downstream(tmp_path):
    g = tone.tone_graph()
    rx = next(b for b in g.blocks if b.name == "rx")
    math_rx = rx.backends["math"]

    def alt(frames, **params):  # a second model of the receiver: same function, its own backend
        return [Frame(f.data, {**f.meta, "basis": "model"}) for f in math_rx(frames, **params)]
    rx.backends["alt"] = alt
    calls = _spy(g)
    s = Session(g, {}, tmp_path / "cache", taps=tone.TAPS)
    s.record(SCENARIO)
    s.process()
    calls.clear()
    s.set_backend("rx", "alt")
    rec = s.process()
    assert dict(calls) == {("rx", "alt"): 1, ("compare", "math"): 1}
    assert rec["backends"]["rx"] == "alt"
    with pytest.raises(KeyError):
        s.set_backend("channel", "rtl")


def test_throughput_is_measured(tmp_path, monkeypatch):
    _, s, _, _ = _session(tmp_path)
    ticks = iter(range(1000))
    monkeypatch.setattr(session_mod, "_clock", lambda: float(next(ticks)))
    rec = s.process()
    assert rec["wall_s"] == 3.0  # three processing blocks, each timed start -> end by the clock
    assert rec["packets_per_s"] == pytest.approx(rec["packets"] / rec["wall_s"])


def test_throughput_positive_on_the_real_clock(tmp_path):
    _, s, _, _ = _session(tmp_path)
    rec = s.process()
    assert rec["wall_s"] > 0 and rec["packets_per_s"] > 0
    assert rec["packets_per_s"] == pytest.approx(rec["packets"] / rec["wall_s"])


def test_views_session_then_per_packet(tmp_path):
    _, s, _, _ = _session(tmp_path)
    rec = s.process()
    msgs = list(s.views())
    for m in msgs:
        protocol.decode(protocol.encode(*m))
    view, header, body = msgs[0]
    assert view == "session" and body is None
    assert header["graph"] == rec["graph"]
    assert header["backends"]["math"]["packets_per_s"] == rec["packets_per_s"]
    assert header["throughput"]["wall_s"] == rec["wall_s"]
    per = [m[0] for m in msgs[1:]]
    assert per == ["spectrum", "waterfall", "constellation", "packets"] * 10  # no correlation tap here
    rows = [m[1]["row"] for m in msgs if m[0] == "packets"]
    assert [r["status"] for r in rows] == ["equal"] * 10
    assert all(m[1]["basis"] == "model" for m in msgs[1:])


def _chain(read_inner: bool = False):
    """data (u8) -> frame (u8) -> mod (c64) -> sink: the recorded part is data, frame and mod."""
    from radiolab.core import Block, Frame, Graph, Port
    g = Graph()
    g.add(Block("data", [], [Port("out", "u8")], {"math": lambda fs, n=3: [
        Frame(np.full(4, i, np.uint8), {"packet": i, "basis": "model"}) for i in range(n)]}, {"n": 3}))
    g.add(Block("frame", [Port("in", "u8")], [Port("out", "u8")], {"math": lambda fs: [
        Frame(np.append(f.data, 0xFF).astype(np.uint8), {**f.meta}) for f in fs]}))
    g.add(Block("mod", [Port("in", "u8")], [Port("x", "c64", 1e6), Port("bytes", "u8")], {"math": lambda fs: [
        o for f in fs for o in (Frame(f.data.astype(np.complex64), {**f.meta, "port": "x"}),
                                Frame(f.data.copy(), {**f.meta, "port": "bytes"}))]}))
    g.add(Block("sink", [Port("x", "c64", 1e6), Port("b", "u8")], [Port("n", "f32")], {"math": lambda fs: [
        Frame(np.array([f.data.size], np.float32), {**f.meta}) for f in fs if f.meta["port"] == "x"]}))
    g.connect("data.out", "frame.in")
    g.connect("frame.out", "mod.in")
    g.connect("mod.x", "sink.x")
    g.connect("frame.out" if read_inner else "mod.bytes", "sink.b")
    return g


def test_record_runs_the_bytes_chain_before_the_samples_and_refuses_reading_inside_it(tmp_path):
    s = Session(_chain(), {}, tmp_path)
    s.record({"data": {"n": 2}})
    s.process()
    assert [b.name for b in s._sources()] == ["data", "frame", "mod"]
    assert [f.data.size for f in s._outputs["sink.n"]] == [1, 1] and s.run["packets"] == 2
    assert [list(f.data) for f in s._outputs["mod.bytes"]] == [[0, 0, 0, 0, 255], [1, 1, 1, 1, 255]]
    bad = Session(_chain(read_inner=True), {}, tmp_path / "b")
    with pytest.raises(ValueError, match="sink.b reads frame.out, which is not recorded"):
        bad.record({})
