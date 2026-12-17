# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Chains: the block registry (radiolab.flow.registry), the chain file (radiolab.flow.chain), the Wi-Fi kinds
(radiolab.demos.wifi_blocks) and the /api/chain routes. Runs with or without the receiver model (a clone marks every
packet NO_RX, a row all the same)."""
import copy
import hashlib
import json
import threading
import urllib.error
import urllib.request

import numpy as np
import pytest

from radiolab.core import Block, Frame, Graph, Port
from radiolab.demos import wifi as W
from radiolab.demos import wifi_blocks as WB
from radiolab.demos import wifi_public as P
from radiolab.demos.wifi_live import Live
from radiolab.flow import chain as C
from radiolab.flow.registry import Kind, Registry
from radiolab.views.server import make_server

REQ = Live.required(Live.__new__(Live))           # the Wi-Fi profile's required blocks, from its hooks
IQ = json.loads((WB.CHAINS / "wifi_iq.json").read_text())


def default():
    return WB.default_chain()


def faults(chain, registry=WB.REGISTRY):
    return C.faults(chain, registry, REQ)


def _edit(fn):
    ch = default()
    fn(ch)
    return ch


def _old_link_graph() -> Graph:
    """link_graph() as it was wired in code before the chain file (HEAD 89dc6a3)."""
    g = Graph()
    g.add(Block("source", [], [Port("data", "u8")], {"math": W.source}, {"kind": "random", "packets": [], "media": []}))
    g.add(Block("mac", [Port("data", "u8")], [Port("psdu", "u8")], {"math": W.mac}, {"kind": "FCS only", "cfg": None}))
    g.add(Block("tx", [Port("psdu", "u8")], [Port("samples", "c64", W.RATE_HZ), Port("payload", "u8")], {"math": W.tx},
                {"gap": W.GAP}))
    phy = W.wifi_graph()
    for b in phy.order():
        if b.name != "tx":
            g.add(b)
    g.add(Block("mac_rx", [Port("sent", "u8"), Port("rx", "u8")], [Port("data", "u8")], {"math": W.mac_rx},
                {"kind": "FCS only"}))
    g.connect("source.data", "mac.data")
    g.connect("mac.psdu", "tx.psdu")
    for e in phy.to_json()["edges"]:
        g.connect(e["src"], e["dst"])
    g.connect("tx.payload", "mac_rx.sent")
    g.connect("rx.bytes", "mac_rx.rx")
    return g


def _digest(run: dict) -> str:
    rec = {k: run[k] for k in ("input_sha256", "packets", "per_packet", "basis")}
    return hashlib.sha256(json.dumps(rec, sort_keys=True, default=str).encode()).hexdigest()


def _wiring(g: Graph) -> dict:
    """The graph without its port labels: the words a visitor reads, not the wiring this test pins."""
    j = g.to_json()
    for b in j["blocks"]:
        for side in ("inputs", "outputs"):
            for p in b[side]:
                p.pop("label", None)
    return j


# -- the default chain is the previous graph ------------------------------------------------------------------------
def test_default_chain_is_the_previous_graph():
    assert faults(default()) == []
    assert _wiring(W.link_graph()) == _wiring(_old_link_graph())


def test_default_chain_run_digest_unchanged(tmp_path):
    class Old(Live):
        def chain_graph(self):
            return _old_link_graph()
    new, old = Live(tmp_path / "new", {"tx": {"packets": 3}}), Old(tmp_path / "old", {"tx": {"packets": 3}})
    assert _wiring(new.graph) == _wiring(old.graph)
    assert _digest(new.session.run) == _digest(old.session.run)


# -- each refusal names its fault -----------------------------------------------------------------------------------
@pytest.mark.parametrize("fix, said", [
    (lambda c: c["blocks"][3].update(kind="warp_drive"), "unknown kind 'warp_drive'"),
    (lambda c: c["blocks"].append({"name": "channel", "kind": "channel"}), "duplicate name 'channel'"),
    (lambda c: c["edges"][3].update(src="channel.output"), "unknown port channel.output"),
    (lambda c: c["edges"][3].update(dst="rx.input"), "unknown port rx.input"),
    (lambda c: c["edges"][4].update(src="tx.samples"), "dtype mismatch (tx.samples is c64, compare.tx is u8)"),
    (lambda c: c["edges"].append({"src": "tx.samples", "dst": "rx.in"}), "input rx.in is connected twice"),
    (lambda c: c["edges"].pop(3), "input rx.in is not connected"),
    (lambda c: c["blocks"][3].update(params={"snr_db": 99}), "channel.snr_db = 99: outside [-5.0, 40.0]"),
    (lambda c: c["blocks"][3].update(params={"delay_spread_ns": 70.0}), "channel.delay_spread_ns = 70.0: not one of"),
    (lambda c: c["blocks"][3].update(params={"colour": "red"}), "channel.colour: not a knob of kind 'channel'"),
    (lambda c: c.update(schema="radiolab.chain/0"), "schema 'radiolab.chain/0'"),
])
def test_refusals(fix, said):
    found = faults(_edit(fix))
    assert any(said in f for f in found), found


def test_rate_mismatch():
    fast = Kind("fast", "40 MS/s probe", (Port("in", "c64", 40e6),), (Port("out", "c64", 40e6),),
                lambda n, p: Block(n, [Port("in", "c64", 40e6)], [Port("out", "c64", 40e6)], {"math": lambda f: f}))
    reg = Registry(WB.REGISTRY.kinds + [fast])
    ch = default()
    ch["blocks"].append({"name": "probe", "kind": "fast"})
    ch["edges"][3]["dst"] = "probe.in"
    ch["edges"].append({"src": "probe.out", "dst": "rx.in"})
    assert any("rate mismatch (channel.out at 2e+07 Hz, probe.in at 4e+07 Hz)" in f for f in faults(ch, reg))


def test_cycle():
    ch = default()
    ch["blocks"] += [{"name": "a", "kind": "iq_imbalance"}, {"name": "b", "kind": "iq_imbalance"}]
    ch["edges"] += [{"src": "a.out", "dst": "b.in"}, {"src": "b.out", "dst": "a.in"}]
    assert any(f.startswith("cycle: a -> b -> a") for f in faults(ch)), faults(ch)


@pytest.mark.parametrize("name, hook", [("rx", "BACKEND_BLOCK"), ("compare", "TAPS"), ("source", "DEFAULTS"),
                                        ("tx", "DEFAULTS")])
def test_required_block_missing(name, hook):
    ch = default()
    ch["blocks"] = [b for b in ch["blocks"] if b["name"] != name]
    ch["edges"] = [e for e in ch["edges"] if name not in (e["src"].split(".")[0], e["dst"].split(".")[0])]
    found = faults(ch)
    assert any(f.startswith(f"missing block {name!r}") and hook in f for f in found), found


def test_required_block_of_another_kind():
    """channel is optional (Live.OPTIONAL): the chain file allows any kind under its name, the profile refuses it."""
    ch = _edit(lambda c: c["blocks"][3].update(kind="iq_imbalance"))
    live = Live.__new__(Live)
    live.REGISTRY = WB.REGISTRY
    assert any(f.startswith("block 'channel' is of kind 'iq_imbalance'") for f in live.chain_faults(ch))


def test_size_bound():
    ch = default()
    prev = "channel"
    ch["edges"] = [e for e in ch["edges"] if e["dst"] != "rx.in"]
    for i in range(C.MAX_BLOCKS - len(ch["blocks"]) + 1):
        ch["blocks"].append({"name": f"iq{i}", "kind": "iq_imbalance"})
        ch["edges"].append({"src": f"{prev}.out", "dst": f"iq{i}.in"})
        prev = f"iq{i}"
    ch["edges"].append({"src": f"{prev}.out", "dst": "rx.in"})
    assert len(ch["blocks"]) == C.MAX_BLOCKS + 1
    assert faults(ch) == [f"size: 17 blocks and {len(ch['edges'])} edges; at most 16 blocks and 64 edges"]
    ch["blocks"].pop()
    ch["edges"][-2:] = [{"src": f"iq{i - 1}.out", "dst": "rx.in"}]
    assert faults(ch) == []


def test_check_raises_naming_every_fault():
    ch = _edit(lambda c: (c["blocks"][3].update(kind="nope"), c["blocks"].append({"name": "rx", "kind": "rx"})))
    with pytest.raises(C.ChainError) as e:
        C.check(ch, WB.REGISTRY, REQ)
    assert "unknown kind 'nope'" in str(e.value) and "duplicate name 'rx'" in str(e.value)


# -- the new kind ---------------------------------------------------------------------------------------------------
def test_iq_imbalance_identity_and_image():
    n = np.arange(4096)
    k = 410                                          # a tone on an FFT bin: no leakage into the image bin
    x = np.exp(2j * np.pi * k / n.size * n).astype(np.complex64)
    f = [Frame(x, {"packet": 0, "sample_start": 0})]
    assert np.allclose(WB.iq_imbalance(f)[0].data, x, atol=1e-6)
    y = WB.iq_imbalance(f, gain_db=1.0, phase_deg=5.0)[0]
    assert y.meta == {"packet": 0, "sample_start": 0} and y.data.dtype == np.complex64
    s = np.fft.fft(np.asarray(y.data, np.complex128))
    irr = 10 * np.log10(abs(s[k]) ** 2 / abs(s[-k]) ** 2)
    assert irr == pytest.approx(WB.image_rejection_db(1.0, 5.0), abs=0.01)
    assert 20 < irr < 30       # 1 dB and 5 deg: about 23 dB of image rejection
    i, q = x.real.astype(np.float64), x.imag.astype(np.float64)        # I kept, Q = g (Q cos phi - I sin phi)
    g, phi = 10 ** (1 / 20), np.deg2rad(5.0)
    assert np.allclose(y.data.real, i, atol=1e-5) and np.allclose(y.data.imag, g * (q * np.cos(phi) - i * np.sin(phi)),
                                                                     atol=1e-5)


def test_composed_chain_runs_end_to_end(tmp_path):
    assert faults(IQ) == []
    live = Live(tmp_path, {"tx": {"packets": 3}}, chain=IQ)
    names = [b.name for b in live.graph.order()]
    assert names.index("channel") < names.index("iq") < names.index("rx")
    assert live.graph.to_json()["blocks"][4]["params"] == {"gain_db": 1.0, "phase_deg": 5.0}
    assert live.values["channel"]["snr_db"] == 30.0               # a chain's param on a profile knob sets the knob
    rows = live.session.run["per_packet"]
    assert len(rows) == 3 and all(r["status"] for r in rows)
    hdr = live.session_header("math")
    iq = next(b for b in hdr["graph"]["blocks"] if b["name"] == "iq")
    assert iq["title"] == "I/Q imbalance" and "conj" in iq["note"]
    assert any(e == {"src": "iq.out", "dst": "rx.in", "dtype": "c64", "rate_hz": W.RATE_HZ}
               for e in hdr["graph"]["edges"])


def test_rtl_and_board_not_offered_for_a_changed_front(tmp_path):
    live = Live(tmp_path, {"tx": {"packets": 2}}, board=lambda: iter(()))
    assert "board" in live.backends()
    snr = _edit(lambda c: c["blocks"][3].update(params={"snr_db": 12.0}))   # params only: the same front
    assert live.set_chain(snr)["state"] == "ready" and "board" in live.backends()
    res = live.set_chain(IQ)
    assert res["state"] == "ready" and "board" not in res["backends"] and "not offered" in res["message"]
    assert live.session_header("math")["backends"].keys() == {"math"} | ({"reference"} & set(live.backends()))


# -- the API --------------------------------------------------------------------------------------------------------
def _body(chain):
    return {"body": [json.dumps(chain)]}


def test_api_routes(tmp_path):
    live = Live(tmp_path, {"tx": {"packets": 2}})
    st, kinds = live.api("GET", "/api/chain/kinds", {})
    assert st == 200 and kinds["schema"] == C.SCHEMA and kinds["max_blocks"] == 16
    assert {k["name"] for k in kinds["kinds"]} == {"source", "mac", "tx", "channel", "rx", "compare", "mac_rx",
                                                   "iq_imbalance", "multipath", "awgn", "cfo", "phase_noise",
                                                   "interferer"}
    assert kinds["optional"] == list(Live.OPTIONAL) == ["mac", "channel", "mac_rx"]
    assert set(kinds["required"]) == {"source", "tx", "rx", "compare"}
    st, cur = live.api("GET", "/api/chain", {})
    assert st == 200 and cur["default"] and cur["chain"] == default() == cur["default_chain"]
    st, ok = live.api("POST", "/api/chain/check", _body(IQ))
    assert st == 200 and ok == {"ok": True, "faults": [], "front_default": False}
    bad = _edit(lambda c: c["blocks"][0].update(kind="nope"))
    st, no = live.api("POST", "/api/chain/check", _body(bad))
    assert st == 200 and not no["ok"] and "unknown kind 'nope'" in no["faults"][0]
    assert live.api("GET", "/api/chain", {})[1]["default"]          # check changed nothing
    st, res = live.api("POST", "/api/chain", _body(bad))
    assert st == 400 and res["state"] == "refused" and res["faults"]
    st, res = live.api("POST", "/api/chain", _body(IQ))
    assert st == 200 and res["state"] == "ready" and res["restart"] is True
    assert "iq" in [b.name for b in live.graph.order()] and len(live.session.run["per_packet"]) == 2
    cur = live.api("GET", "/api/chain", {})[1]
    assert cur["chain"] == IQ and not cur["default"] and cur["default_chain"] == default()   # the editor's reset
    assert live.api("POST", "/api/chain", {"body": ["{not json"]})[0] == 400


def test_api_over_http_with_a_body(tmp_path):
    live = Live(tmp_path, {"tx": {"packets": 2}})
    srv = make_server(live.factory, "127.0.0.1", 0, 1.0, control=live.control, api=live.api)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        def post(path, data):
            req = urllib.request.Request(base + path, data=data, method="POST",
                                         headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                return e.code, None
        assert post("/api/chain/check", json.dumps(IQ).encode()) == (200, {"ok": True, "faults": [],
                                                                         "front_default": False})
        assert post("/api/chain/check", b"x" * (64 << 10 + 1))[0] == 413
        assert post("/api/rx/trace", b"{}")[0] == 400                 # a body anywhere else stays refused
        with urllib.request.urlopen(base + "/api/chain/kinds") as r:
            assert len(json.loads(r.read())["kinds"]) == len(WB.REGISTRY.kinds) == 13
    finally:
        srv.shutdown()
        srv.server_close()


def test_public_refuses_post_desktop_allows(tmp_path):
    hosted = P.PublicApp(tmp_path, None, None)
    try:
        assert hosted.api("GET", "/api/chain", {})[0] == 200
        assert hosted.api("GET", "/api/chain/kinds", {})[0] == 200
        assert hosted.api("POST", "/api/chain/check", _body(IQ))[1]["ok"]
        st, res = hosted.api("POST", "/api/chain", _body(IQ))
        assert st == 403 and res["state"] == "refused" and "own machine" in res["message"]
    finally:
        hosted.close()
    desk = P.PublicApp(tmp_path, None, None, local=True, chain=copy.deepcopy(IQ))
    try:
        assert desk.api("GET", "/api/chain", {})[1]["chain"] == IQ        # --chain: the desktop starts on it
        st, res = desk.api("POST", "/api/chain", _body(default()))
        assert st == 200 and res["state"] == "ready"
        assert desk.api("GET", "/api/chain", {})[1]["default"]
    finally:
        desk.close()


def test_cli_refuses_a_bad_chain(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(_edit(lambda c: c["blocks"].pop())))
    with pytest.raises(C.ChainError, match="unknown block 'mac_rx'"):     # mac_rx optional: its edges dangle
        Live(tmp_path / "c", {"tx": {"packets": 2}}, chain=W.load_chain(bad))
    with pytest.raises(SystemExit) as stop:                                 # the command line: one line, exit 2
        W.main(["--serve", "--chain", str(bad), "--packets", "1", "--cache", str(tmp_path / "c2")])
    assert stop.value.code == 2 and "unknown block 'mac_rx'" in capsys.readouterr().err


def test_cli_chain_needs_serve_and_the_channel_flags_reach_the_run(tmp_path, capsys, monkeypatch):
    """--chain acts only on the served demo, so without --serve it is refused (exit 2), never silently ignored;
    --seed and --cfo-hz reach the run's channel when given, and its own defaults (scenario()'s) stand when not."""
    from radiolab.demos import wifi_blocks
    with pytest.raises(SystemExit) as stop:
        W.main(["--chain", str(wifi_blocks.CHAINS / "wifi_iq.json"), "--packets", "1", "--cache", str(tmp_path / "c")])
    assert stop.value.code == 2 and "--chain needs --serve" in capsys.readouterr().err
    seen, real = [], W.scenario

    def spy(*a, **kw):                  # the run's own call names its packets (the graph's defaults call it bare)
        out = real(*a, **kw)
        if a:
            seen.append(out["channel"])
        return out
    monkeypatch.setattr(W, "scenario", spy)
    for n, flags in enumerate(([], ["--seed", "7", "--cfo-hz", "1000"])):
        assert W.main(["--packets", "1", "--cache", str(tmp_path / f"r{n}"), "--report", str(tmp_path / "t.json"),
                       *flags]) == 0
    capsys.readouterr()
    assert (seen[0]["seed"], seen[0]["cfo_hz"]) == (1, 30e3) and (seen[1]["seed"], seen[1]["cfo_hz"]) == (7, 1000.0)
    args = W.argparse.Namespace(cfo_hz=None, seed=5)
    assert W.recorded_channel(args) == {"cfo_hz": 50e3, "seed": 5}       # the hosted RTL and board runs' defaults


def test_apply_reports_the_run_digest_and_a_chain_reproduces_its_run(tmp_path):
    """POST api/chain answers with the digest of the run it computed: a chain saved and applied again (the editor's
    save/load round trip) gives the same digest; another chain, another digest."""
    live = Live(tmp_path, {"tx": {"packets": 2}})
    iq = copy.deepcopy(IQ)
    next(b for b in iq["blocks"] if b["name"] == "channel").setdefault("params", {})["seed"] = 7
    first = live.api("POST", "/api/chain", _body(iq))[1]
    other = live.api("POST", "/api/chain", _body(default()))[1]
    again = live.api("POST", "/api/chain", _body(json.loads(json.dumps(iq))))[1]
    assert first["digest"] and first["digest"] == again["digest"] == live.run_digest()
    assert other["digest"] != first["digest"]


def test_a_chain_applied_again_after_the_loop_moved_on_gives_the_same_run(tmp_path):
    """The math loop moves the loop parameter on each run; applying a chain restarts the stream, and with it the loop,
    so a chain that leaves the loop parameter unset (the default chain) gives the same run each time it is applied."""
    live = Live(tmp_path, {"tx": {"packets": 2}})
    first = live.api("POST", "/api/chain", _body(default()))[1]
    block, param = live.LOOP_PARAM
    moved = live.next_values()
    moved[block][param] = live.values[block][param] + 5
    live.advance(moved)
    assert live.values[block][param] != live.loop_start
    again = live.api("POST", "/api/chain", _body(default()))[1]
    assert first["digest"] and again["digest"] == first["digest"]
    assert live.values[block][param] == live.loop_start
