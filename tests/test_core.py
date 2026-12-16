# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Block API and graph: ports, frames, backends, DAG order, JSON form."""
import numpy as np
import pytest

from radiolab.core import Block, Frame, Graph, Port


def _block(name, ins=(), outs=(), dtype="c64", backends=None):
    return Block(
        name,
        inputs=[Port(p, dtype) for p in ins],
        outputs=[Port(p, dtype) for p in outs],
        backends=backends or {"math": lambda frames, **params: frames},
    )


def _chain():
    g = Graph()
    g.add(_block("src", outs=["out"]))
    g.add(_block("mid", ins=["in"], outs=["out"]))
    g.add(_block("sink", ins=["in"]))
    return g


def test_port_is_frozen_and_validates_dtype():
    p = Port("x", "c64", 20e6)
    with pytest.raises(Exception):
        p.name = "y"
    with pytest.raises(ValueError):
        Port("x", "c128")


def test_block_process_dispatches_to_backend_with_params():
    seen = {}

    def math(frames, gain):
        seen["gain"] = gain
        return [Frame(f.data * gain, dict(f.meta)) for f in frames]

    b = Block("amp", [Port("in", "f32")], [Port("out", "f32")], {"math": math}, params={"gain": 2.0})
    out = b.process("math", [Frame(np.ones(3, np.float32), {"packet": 0})])
    assert seen["gain"] == 2.0
    assert np.array_equal(out[0].data, np.full(3, 2.0))
    assert out[0].meta["packet"] == 0
    with pytest.raises(KeyError):
        b.process("rtl", [])


def test_add_rejects_duplicate_name():
    g = _chain()
    with pytest.raises(ValueError):
        g.add(_block("mid"))


def test_order_is_topological():
    g = Graph()
    # added out of order on purpose
    g.add(_block("sink", ins=["a", "b"]))
    g.add(_block("right", ins=["in"], outs=["out"]))
    g.add(_block("left", ins=["in"], outs=["out"]))
    g.add(_block("src", outs=["out"]))
    g.connect("src.out", "left.in")
    g.connect("src.out", "right.in")
    g.connect("left.out", "sink.a")
    g.connect("right.out", "sink.b")
    names = [b.name for b in g.order()]
    pos = {n: i for i, n in enumerate(names)}
    assert sorted(names) == ["left", "right", "sink", "src"]
    for src, dst in [("src", "left"), ("src", "right"), ("left", "sink"), ("right", "sink")]:
        assert pos[src] < pos[dst]


def test_cycle_on_connect_raises():
    g = Graph()
    g.add(_block("a", ins=["in"], outs=["out"]))
    g.add(_block("b", ins=["in"], outs=["out"]))
    g.add(_block("c", ins=["in"], outs=["out"]))
    g.connect("a.out", "b.in")
    g.connect("b.out", "c.in")
    with pytest.raises(ValueError, match="cycle"):
        g.connect("c.out", "a.in")
    assert len(g.to_json()["edges"]) == 2  # the refused edge was not kept
    g2 = Graph()
    g2.add(_block("loop", ins=["in"], outs=["out"]))
    with pytest.raises(ValueError, match="cycle"):
        g2.connect("loop.out", "loop.in")


def test_dtype_mismatch_on_connect_raises():
    g = Graph()
    g.add(_block("src", outs=["out"], dtype="c64"))
    g.add(_block("dec", ins=["in"], dtype="u8"))
    with pytest.raises(TypeError, match="dtype"):
        g.connect("src.out", "dec.in")


def test_connect_rejects_unknown_ports_and_double_driven_input():
    g = _chain()
    with pytest.raises(KeyError):
        g.connect("src.nope", "mid.in")
    with pytest.raises(KeyError):
        g.connect("ghost.out", "mid.in")
    g.connect("src.out", "mid.in")
    g.add(_block("src2", outs=["out"]))
    with pytest.raises(ValueError):
        g.connect("src2.out", "mid.in")


def test_to_json_describes_blocks_and_edges():
    g = _chain()
    g.connect("src.out", "mid.in")
    g.connect("mid.out", "sink.in")
    j = g.to_json()
    assert [b["name"] for b in j["blocks"]] == ["src", "mid", "sink"]
    mid = j["blocks"][1]
    assert mid["inputs"] == [{"name": "in", "dtype": "c64", "rate_hz": None}]
    assert mid["backends"] == ["math"]
    assert j["edges"] == [{"src": "src.out", "dst": "mid.in"}, {"src": "mid.out", "dst": "sink.in"}]
