# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The public tier: per-visitor sessions, the recorded RTL gallery and the recorded board replay."""
import json
import socket
import struct
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from radiolab.demos import wifi_public as P
from radiolab.demos.wifi_mac_inside import MacInside
from radiolab.views import protocol, server
from radiolab.views.visitors import BUSY, SLOW, Visitors

sys.path.insert(0, str(Path(__file__).parent))
from test_wifi_live import _read_until_quiet  # noqa: E402
from test_ws import _handshake, _masked  # noqa: E402

CASE = P.GALLERY["case"]


def _rows(n, equal):
    return [{"index": i, "bytes_equal": 100 if i < equal else 90, "n_bytes": 100, "fcs_ok": i < equal,
             "status": "equal" if i < equal else "differs", "first_diff": None if i < equal else 7, "basis": "RTL"}
            for i in range(n)]


@pytest.fixture()
def gallery():
    """A synthetic gallery at two SNR points, requests split as the gateway's bound of 8 splits 12 packets."""
    runs = []
    for snr, equal in ((10, 2), (25, 8)):
        for seed, n in ((P.GALLERY["seed"], 8), (P.GALLERY["seed"] + 8, 4)):
            req = {"case": CASE, "packets": n, "snr_db": float(snr), "cfo_hz": P.GALLERY["cfo_hz"], "seed": seed}
            runs.append({"request": req, "result": {"state": "ok", "rows": _rows(n, min(n, equal)),
                                                    "same_input": True, "input_sha256": "ab" * 32,
                                                    "rtl_label": "build72d", "passed": False, "wall_s": 1.0}})
    tx = {"format": "HT-MF", "mcs": 3, "coding": "BCC", "length": 100}
    return {"recorded": "2026-12-08T20:00:00+00:00", "packets_per_s": 2.9, "runs": runs,
            "product": {"max_frames": 8, "cases": [{"id": CASE, "label": "HT-MF BCC MCS3"}]},
            "points": {"tx": tx, "packets": 12, "snr_db": [10, 25], "cfo_hz": P.GALLERY["cfo_hz"],
                       "seed": P.GALLERY["seed"], "label": "HT-MF MCS3 BCC 100B, 12 packets"}}


def test_the_recorded_gateway_answers_only_recorded_requests(gallery):
    gw = P.RecordedGateway(gallery)
    req = dict(gallery["runs"][0]["request"])
    assert gw.run(req)["rows"] == gallery["runs"][0]["result"]["rows"] and gw.state == "recorded 2026-12-08"
    assert gw.run({**req, "snr_db": 11.0})["state"] == "not in the recorded gallery"
    assert "invitation" in gw.trace(req)["state"]


@pytest.mark.private
def test_rtl_on_the_gallery_snaps_to_a_point_and_only_offers_its_points(tmp_path, gallery):
    app = P.PublicApp(tmp_path, gallery, None)
    app.live.values["channel"]["snr_db"] = 22.0
    msgs = list(app.factory("rtl"))
    rows = [h["row"] for v, h, _ in msgs if v == "packets"]
    assert app.live.values["channel"]["snr_db"] == 25 and len(rows) == 12
    assert {r["basis"] for r in rows} == {"RTL"} and all("vs_model" in r for r in rows)
    spec = app.live.knobs("rtl")
    snr = next(k for k in spec["channel"] if k["name"] == "snr_db")
    assert snr["type"] == "enum" and snr["allowed"] == [10, 25]
    assert all(k.get("locked") for k in spec["tx"] + spec["channel"] if k["name"] != "snr_db")
    assert app.control({"cmd": "set", "block": "channel", "param": "snr_db", "value": "10"})["state"] == "ready"
    rows = [h["row"] for v, h, _ in app.factory("rtl") if v == "packets"]
    assert sum(r["status"] == "equal" for r in rows) == 4                  # 2 of 8 + 2 of 4 recorded equal
    assert app.control({"cmd": "set", "block": "channel", "param": "snr_db", "value": 11})["state"] == "ready"
    assert app.live.values["channel"]["snr_db"] == 10                      # never at a point that was not recorded
    assert app.api("POST", "/api/rx/trace", {"packet": ["0"]})[0] == 403
    app.close()
    assert not app.dir.exists()


def test_a_number_between_the_recorded_points_goes_to_the_nearest_and_says_so(tmp_path, gallery):
    """An SNR typed under math and still on its way when rtl was chosen: refused with the list of points, another one shown."""
    live = P.PublicApp(tmp_path, gallery, None).live
    list(live.factory("rtl"))
    points = next(k for k in live.knobs("rtl")["channel"] if k["name"] == "snr_db")["allowed"]
    asked = max(points) + 0.4
    r = live.control({"cmd": "set", "block": "channel", "param": "snr_db", "value": asked})
    assert r["state"] == "ready" and live.values["channel"]["snr_db"] == max(points)
    assert f"{asked} dB was not recorded; {max(points)} dB is the nearest" in r["message"], r
    r = live.control({"cmd": "set", "block": "channel", "param": "snr_db", "value": str(points[0])})
    assert r["state"] == "ready" and "not recorded" not in r["message"]
    assert live.control({"cmd": "set", "block": "channel", "param": "snr_db", "value": "loud"})["state"] == "refused"


def test_the_board_replay_streams_the_recorded_messages(tmp_path, gallery):
    msgs = [protocol.encode("session", {"backend": "board", "label": "board (recorded)"}, None),
            protocol.encode("packets", {"block": "compare", "packet": 0, "basis": "board",
                                        "row": {"index": 0, "status": "equal"}}, None)]
    f = tmp_path / "b.views"
    f.write_bytes(b"".join(struct.pack("<I", len(m)) + m for m in msgs))
    assert list(P.board_frames(f)) == msgs
    app = P.PublicApp(tmp_path, gallery, f)
    out = list(app.factory("board"))
    assert protocol.peek(out[0])["backend"] == "board" and protocol.peek(out[1])["view"] == "packets"
    assert all(k.get("locked") for k in app.live.knobs("board")["channel"])
    # it ends: the last message says so, names the live backends, and the loop sends nothing more (never another backend)
    end = protocol.peek(out[-1])
    assert end["view"] == "status" and end["state"] == "ended" and end["live"] == ["math", "rtl"]
    # the board's own messages pass in order; the rest are the glances the profile draws from them (board_derived)
    own = [protocol.peek(m)["view"] for m in out[:-1] if protocol.peek(m).get("block") in (None, "compare")]
    drawn = {(protocol.peek(m)["block"], protocol.peek(m)["view"]) for m in out[:-1]
             if protocol.peek(m).get("block") not in (None, "compare")}
    assert own == ["session", "packets"] and drawn == {("mac_rx", "tiles")}
    assert list(app.next_run("board")) == []
    # the board's session header still lists the refused backend, so the Backend list keeps it under board
    assert protocol.peek(out[0])["refused_backends"] == {"reference": P.REFERENCE_LOCAL_ONLY}


def test_visitors_are_separate_capped_and_rate_limited(tmp_path):
    made = []

    class App:
        def __init__(self, vid):
            self.vid, self.closed, self.sets = vid, False, 0
            made.append(self)

        def control(self, cmd):
            self.sets += 1
            return {"state": "ready"}

        def close(self):
            self.closed = True

    v = Visitors(App, max_visitors=2, max_streams=1, max_sets=2, per_s=60)
    a, b = v.acquire("visitor-a"), v.acquire("visitor-b")
    assert a is not b and v.acquire("visitor-c") is None                  # full: both have an open stream
    assert v.acquire("visitor-a") is None                                  # one stream per visitor here
    assert [v.control("visitor-a", a, {})["state"] for _ in range(3)] == ["ready", "ready", "refused"]
    assert v.control("visitor-a", a, {})["message"] == SLOW and b.sets == 0
    v.release("visitor-b")
    assert v.acquire("visitor-c") is not None and b.closed                 # an idle visitor makes room
    assert v.get("visitor-b") is None and not Visitors.valid("../x") and not Visitors.valid("short")


def test_a_public_server_keeps_each_visitor_apart_over_http(tmp_path, gallery):
    vs = Visitors(lambda vid: P.PublicApp(tmp_path, gallery, None), max_visitors=1)
    srv = server.make_server(None, port=0, rate=1000, loop=False, visitors=vs)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % srv.server_address[1]
    try:
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(base + "/api/rx/graph?v=nobody-here")
        assert e.value.code == 404
        with socket.create_connection(srv.server_address, timeout=20) as s:
            _handshake(s, "/ws?rate=1000&backend=math&v=visitor-one")
            first = _read_until_quiet(s, 10.0)
            assert first[0][0]["view"] == "session"
            with urllib.request.urlopen(base + "/api/rx/graph?v=visitor-one") as r:
                assert r.status == 200
            with socket.create_connection(srv.server_address, timeout=20) as s2:   # a second visitor: busy
                _handshake(s2, "/ws?v=visitor-two")      # a browser reads no HTTP refusal: it is told over the socket
                said = _read_until_quiet(s2, 10.0)
                assert [h for h, _ in said] == [{**h, **vs.refusal()} for h, _ in said] and len(said) == 1
                assert said[0][0]["max_visitors"] == 1 and said[0][0]["message"] == BUSY.format(cap=1)
            s.sendall(_masked(1, json.dumps({"cmd": "set", "block": "channel", "param": "snr_db",
                                             "value": 5}).encode()))
            states = [h["state"] for h, _ in _read_until_quiet(s, 20.0) if h["view"] == "status"]
            assert states == ["processing", "ready"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_the_board_spectrum_is_the_channel_blocks_received_signal(tmp_path, gallery):
    import numpy as np
    spec = protocol.encode("spectrum", {"block": "board", "packet": 0, "basis": "board", "t": 0, "dtype": "f32",
                                        "shape": [4]}, np.zeros(4, np.float32).tobytes())
    f = tmp_path / "b.views"
    f.write_bytes(struct.pack("<I", len(spec)) + spec)
    app = P.PublicApp(tmp_path, gallery, f)
    h = [x for x in (protocol.decode(m)[0] for m in app.live._board_messages()) if x["view"] != "status"]   # (the end)
    assert [(x["view"], x["block"], x["basis"], x.get("series")) for x in h] == [("spectrum", "channel", "board", "out")]


def test_a_public_server_drops_silent_clients_and_caps_connections(tmp_path, gallery, monkeypatch):
    monkeypatch.setattr(server, "HEADER_TIMEOUT_S", 1.0)
    vs = Visitors(lambda vid: P.PublicApp(tmp_path, gallery, None), max_visitors=1, max_streams=1)
    srv = server.make_server(None, port=0, visitors=vs)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    cap = vs.max_visitors * vs.max_streams + 24
    socks = []
    try:
        socks = [socket.create_connection(srv.server_address, timeout=5) for _ in range(cap)]
        extra = socket.create_connection(srv.server_address, timeout=5)
        assert extra.recv(16) == b""                        # one past the cap: closed unanswered
        extra.close()
        assert socks[0].recv(16) == b""                     # a client that sends nothing is dropped after 1 s
        ok = socket.create_connection(srv.server_address, timeout=5)   # the slots are free again
        ok.sendall(b"GET / HTTP/1.0\r\n\r\n")
        assert ok.recv(64).startswith(b"HTTP/1.0 200")
        ok.close()
    finally:
        for s in socks:
            s.close()
        srv.shutdown()
        srv.server_close()


def test_a_command_flood_never_grows_the_queue():
    from radiolab.views import ws
    a, b = socket.socketpair()
    conn = ws.Connection(a)
    for _ in range(ws.MAX_QUEUED_COMMANDS * 3):
        b.sendall(_masked(1, b'{"cmd": "pause"}'))
    import time
    deadline = time.monotonic() + 5
    while conn.commands.qsize() < ws.MAX_QUEUED_COMMANDS and time.monotonic() < deadline:
        time.sleep(0.05)
    time.sleep(0.3)
    assert conn.commands.qsize() == ws.MAX_QUEUED_COMMANDS
    a.close()
    b.close()


def test_an_open_stream_outlives_the_header_timeout(tmp_path, gallery, monkeypatch):
    import time
    monkeypatch.setattr(server, "HEADER_TIMEOUT_S", 0.5)
    vs = Visitors(lambda vid: P.PublicApp(tmp_path, gallery, None), max_visitors=1)
    srv = server.make_server(None, port=0, rate=1000, visitors=vs)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with socket.create_connection(srv.server_address, timeout=20) as s:
            _handshake(s, "/ws?rate=1000&backend=math&v=visitor-idle")
            _read_until_quiet(s, 5.0)
            time.sleep(1.5)                                  # idle past the header timeout
            s.sendall(_masked(1, json.dumps({"cmd": "set", "block": "channel", "param": "snr_db",
                                             "value": 7}).encode()))
            assert [h["state"] for h, _ in _read_until_quiet(s, 20.0) if h["view"] == "status"] == ["processing",
                                                                                                    "ready"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_rtl_bytes_where_a_run_holds_them_draw_mac_rx_and_compare(tmp_path, gallery):
    """A run that carries the RTL's decoded bytes (a gateway that sends them): MAC RX judges them and compare draws
    them, basis RTL; the packets of a run without them (an old gallery) draw the RTL's FCS verdict, verdicts only,
    and compare withholds their bytes."""
    from radiolab.demos.wifi_request import request_payloads
    for run in gallery["runs"]:
        if run["request"]["seed"] != P.GALLERY["seed"]:
            continue                                   # the second request of each point keeps no bytes
        sent = request_payloads(run["request"])
        for r in run["result"]["rows"]:
            if r["index"] == 5:                        # one packet the RTL decoded wrong: its FCS fails
                r.update(bytes_equal=90, fcs_ok=False, status="differs", first_diff=7)
            got = bytearray(sent[r["index"]])
            if r["status"] != "equal":
                got[r["first_diff"]] ^= 0xFF
            r["psdu_hex"] = bytes(got).hex()
    app = P.PublicApp(tmp_path, gallery, None)
    msgs = list(app.factory("rtl"))
    tiles = [h["tile"] for v, h, _ in msgs if v == "tiles"]
    compare = [(h, b) for v, h, b in msgs if v == "bytes" and h.get("block") == "compare"]
    assert [t["status"] for t in tiles[:8]] == ["ok"] * 5 + ["fail"] + ["ok"] * 2
    # the packets of a run without bytes draw the RTL's own FCS verdict, said to be verdicts only (review 4 (a))
    assert all(t["status"] in ("ok", "fail") and "verdicts only" in t["label"] for t in tiles[8:]) and len(tiles) == 12
    drawn = [(h, b) for h, b in compare if not h.get("withheld")]
    assert len(drawn) == 8 and all(h["basis"] == "RTL" for h, _ in drawn)
    assert [h.get("first_diff") for h, _ in drawn] == [None] * 5 + [7] + [None] * 2
    assert [h["packet"] for h, _ in compare if h.get("withheld")] == [8, 9, 10, 11]
    for v, h, b in msgs:
        protocol.decode(protocol.encode(v, h, b))
    app.close()


def test_a_packet_the_recording_missed_is_missed_everywhere(tmp_path, gallery):
    """Low SNR under rtl (review of efae503): Compare said "1 missed", MAC RX "not available" for the same packet."""
    for run in gallery["runs"]:
        if run["request"]["seed"] == P.GALLERY["seed"]:
            run["result"]["rows"][2].update(status="missed", fcs_ok=None, bytes_equal=0, first_diff=None)
    app = P.PublicApp(tmp_path, gallery, None)
    msgs = list(app.factory("rtl"))
    rows = [h["row"] for v, h, _ in msgs if v == "packets"]
    tiles = [h["tile"] for v, h, _ in msgs if v == "tiles"]
    assert [r["index"] for r in rows if r["status"] == "missed"] == [2] == [t["index"] for t in tiles if t["status"] == "missed"]
    assert "unavailable" not in {t["status"] for t in tiles}
    mac = MacInside(app.live)
    for packet in (0, 2):
        grid = next(v for v in mac.view(packet, "fcs_check")["views"] if v["kind"] == "grid")
        assert [r[0] for r in grid["rows"] if r[-1] == "nothing decoded"] == [2]
    app.close()


def test_a_backend_that_gives_no_bytes_never_counts_its_packets_missed(tmp_path, gallery):
    """The RTL gallery gives verdicts, not decoded bytes: every block reading the rx bytes says "not available on
    this backend" with the backend's reason (the session passes ``withheld`` on), never "nothing decoded"; the MAC RX
    tiles draw the RTL's own FCS verdicts, labelled "verdicts only on this backend" (review 4 (a)), never a grid of
    unavailable cells."""
    app = P.PublicApp(tmp_path, gallery, None)
    msgs = list(app.factory("rtl"))
    tiles = [h["tile"] for v, h, _ in msgs if v == "tiles"]
    held = [h for v, h, b in msgs if v == "bytes" and h.get("block") == "compare"]
    assert len(tiles) == 12 and "unavailable" not in {t["status"] for t in tiles}
    assert all("verdicts only on this backend" in t["label"] for t in tiles)
    # the run's PSDUs are raw (FCS only, no MAC header): kept or dropped, never an Ack (review 6: MAC RX said "Ack
    # sent" while MAC TX, reading the same run, said it had no Ack)
    assert app.live.frame_form("rtl")["framing"] == "FCS only"
    assert all("Ack" not in t["label"] and ("kept" in t["label"] or "dropped" in t["label"]) for t in tiles), tiles[0]
    assert len(held) == 12 and all(h["withheld"] and h["basis"] == "RTL" for h in held)
    data = [f for f in app.live.session._outputs.get("mac_rx.data", []) if not f.data.size]
    assert data and all(f.meta.get("withheld") for f in data)   # the core passed the reason downstream
    # the opened MAC RX says what its tiles say (review of 0.3.3: a red "nothing decoded" beside "12/12 packets equal")
    mac = MacInside(app.live)
    for packet, tile in enumerate(tiles):
        grid = next(v for v in mac.view(packet, "fcs_check")["views"] if v["kind"] == "grid")
        assert (grid["rows"][packet][-1] == "pass") is (tile["status"] == "ok"), (packet, grid["rows"][packet], tile)
    assert mac.minis(0)["minis"]["fcs_check"]["b"] == [int(t["status"] == "ok") for t in tiles]
    for v, h, b in msgs:
        protocol.decode(protocol.encode(v, h, b))
    app.close()


def test_the_public_code_view_keeps_its_promise(tmp_path, gallery):
    """Hosted, every listing is stripped as its note promises (no comment, docstring or tuned number), by the
    tokenizer (a '#' inside a string stays), and names no qualified name or repository path."""
    import io
    import tokenize
    from radiolab.views.curate import strip
    app = P.PublicApp(tmp_path, gallery, None)
    for q in ({"block": ["rx"]}, {"block": ["compare"]}, {"block": ["mac_rx"]}):
        code, out = app.api("GET", "/api/source", q)
        assert code == 200 and out["parts"]
        for p in out["parts"]:
            toks = list(tokenize.generate_tokens(io.StringIO(p["code"]).readline))
            assert not [t for t in toks if t.type == tokenize.COMMENT], (q, p["name"])
            assert not [t for t in toks if t.type == tokenize.NUMBER and t.string not in ("0", "1", "2")], p["name"]
            assert "<locals>" not in p["name"] and "." not in p["name"] and "file" not in p and '"""' not in p["code"]
    assert strip('def f():\n    """d"""\n    return "a # b", 3  # c\n') == 'def f():\n    return "a # b", ...\n'
    app.close()


def test_each_view_setting_names_the_views_it_shapes(tmp_path, gallery):
    """A view setting declares its views (protocol views), so a block that draws neither a waterfall nor a
    constellation lists neither's settings (app.js filters by the block's views)."""
    app = P.PublicApp(tmp_path, gallery, None)
    knobs = app.live.knobs("math")["views"]
    assert all(k.get("views") and set(k["views"]) <= set(protocol.VIEWS) for k in knobs)
    blocks = app.live.session_header("math")["graph"]["blocks"]
    listed = {b["name"]: [k["name"] for k in knobs if set(k["views"]) & set(b["views"])] for b in blocks}
    assert any(0 < len(v) < len(knobs) for v in listed.values()) and any(not v for v in listed.values())
    app.close()


def test_a_recorded_board_run_says_replay(tmp_path, gallery):
    """The board backend's header declares its stream: a recorded run is a "replay", never "live"."""
    msgs = [protocol.encode("session", {"backend": "board", "label": "board (recorded)"}, None)]
    f = tmp_path / "b.views"
    f.write_bytes(b"".join(struct.pack("<I", len(m)) + m for m in msgs))
    app = P.PublicApp(tmp_path, gallery, f)
    hdr = next(protocol.decode(m)[0] for m in app.factory("board") if protocol.peek(m).get("view") == "session")
    assert hdr["stream"] == "replay"
    app.close()


def _board_run(tmp_path, gallery, envelope_shape):
    """A recorded board run with one message of each kind the board sends (ps_server.messages, wifi_board.merge)."""
    import numpy as np
    m = {"packet": 0, "t": 0}
    f32 = lambda shape: (np.zeros(shape, np.float32) + np.arange(shape[-1], dtype=np.float32) / shape[-1]).tobytes()
    msgs = [protocol.encode("session", {"backend": "board", "label": "board (recorded)"}, None),
            protocol.encode("spectrum", {**m, "block": "board", "basis": "board", "dtype": "f32", "shape": [64]}, f32([64])),
            protocol.encode("waterfall", {**m, "block": "board", "basis": "board", "dtype": "f32", "shape": [8, 64]},
                            f32([8, 64])),
            protocol.encode("envelope", {**m, "block": "tx", "basis": "model", "dtype": "f32", "step": 1,
                                         "shape": envelope_shape}, f32(envelope_shape)),
            protocol.encode("spectrum", {**m, "block": "tx", "basis": "model", "dtype": "f32", "shape": [64],
                                         "series": "out"}, f32([64])),
            protocol.encode("bytes", {**m, "block": "tx", "basis": "model", "dtype": "u8", "shape": [4], "n_bytes": 4},
                            bytes(4)),
            protocol.encode("constellation", {**m, "block": "rx", "basis": "model", "dtype": "f32", "shape": [4, 2]},
                            f32([4, 2])),
            protocol.encode("correlation", {**m, "block": "rx", "basis": "model", "dtype": "f32", "shape": [16],
                                            "series": "lstf_autocorr"}, f32([16])),
            protocol.encode("packets", {**m, "block": "compare", "basis": "board",
                                        "row": {"index": 0, "status": "equal", "n_bytes": 4, "bytes_equal": 4}}, None)]
    f = tmp_path / "b.views"
    f.write_bytes(b"".join(struct.pack("<I", len(x)) + x for x in msgs))
    return [protocol.decode(x) for x in P.PublicApp(tmp_path, gallery, f).factory("board")]


def test_a_max_only_board_envelope_is_withheld_with_its_reason(tmp_path, gallery):
    """A recording from before the band (an envelope of each bin's peak alone, no fields) is never drawn as the
    envelope: its panel says why (review 2, finding 1: the public board_run3 recording)."""
    env = [(h, b) for h, b in _board_run(tmp_path, gallery, [903]) if h["view"] == "envelope"]
    assert env and all("recording" in (h.get("withheld") or "") and not b for h, b in env), (
        f"a max-only envelope was relayed as the envelope: {[{k: h.get(k) for k in ('shape', 'withheld')} for h, _ in env]}")
    band = [(h, b) for h, b in _board_run(tmp_path, gallery, [2, 903]) if h["view"] == "envelope"]
    assert band and not any(h.get("withheld") for h, _ in band), "a band envelope was withheld"


def test_every_view_the_board_header_lists_is_received(tmp_path, gallery):
    """A view the board's session header offers is one its stream fills: never a panel that stands empty with
    basis "none" (review 2, finding 2: RX-PHY estimates, Compare bytes)."""
    out = _board_run(tmp_path, gallery, [2, 903])
    hdr = next(h for h, _ in out if h["view"] == "session")
    listed = {(b["name"], v) for b in hdr["graph"]["blocks"] for v in b["views"]}
    got = {(h.get("block"), h["view"]) for h, _ in out if h["view"] not in ("session", "status")}
    assert listed <= got, f"the board header offers views its stream never sends: {sorted(listed - got)}"


def test_a_run_label_says_its_build_in_words(tmp_path, gallery):
    """The status line names no build id (review 2, finding 3): "recorded DATE: build72d on" reads "FPGA build of
    DATE on", the id kept for the tooltip (``label_ids``); the RTL label says no "gateway"."""
    from radiolab.demos import wifi_verdicts
    raw = "board (recorded 2026-12-08: build72d on the ZU67DR, over the air on channel 6, 1112 packets)"
    m = protocol.encode("session", {"backend": "board", "label": raw}, None)
    f = tmp_path / "b.views"
    f.write_bytes(struct.pack("<I", len(m)) + m)
    hdr = protocol.peek(next(iter(P.PublicApp(tmp_path, gallery, f).factory("board"))))
    assert hdr["label"] == "board (FPGA build of 2026-12-08 on the ZU67DR, over the air on channel 6, 1112 packets)", hdr
    assert "label_ids" not in hdr, hdr      # review 5: the public tier says the build in words, in the tooltip too
    from radiolab.flow import live as L
    assert L._plain({"label": raw}).get("label_ids") == ["build72d"]   # a private server keeps it for the tooltip
    rtl = P.PublicApp(tmp_path, gallery, None)
    first = next(iter(rtl.factory("rtl")))      # the live stream's (view, header, body), not wire bytes
    rh = first[1] if isinstance(first, tuple) else protocol.peek(first)
    assert "build72d" not in rh.get("label", "") and "gateway" not in rh.get("label", ""), rh.get("label")
    s = {"same_input": True, "rtl_label": "", "packets": 2, "equal": 2, "state": "ok"}
    assert "gateway" not in wifi_verdicts.session_label(s)


def test_the_public_headers_name_no_build_id_and_no_internal_service(tmp_path, gallery):
    """Review 5 (findings 1, 2): the public tier's session headers -- every word the page reads from them, its
    tooltips' too (a knob's reason, the run label's build) -- carry no build id and no "gateway"."""
    import re
    import ui_audit_words as U
    m = protocol.encode("session", {"backend": "board", "label": "board (recorded 2026-12-08: build72d on the "
                                    "ZU67DR)"}, None)
    f = tmp_path / "b.views"
    f.write_bytes(struct.pack("<I", len(m)) + m)
    app = P.PublicApp(tmp_path, gallery, f)
    try:
        for backend in ("rtl", "board"):
            first = next(iter(app.factory(backend)))
            hdr = first[1] if isinstance(first, tuple) else protocol.peek(first)
            words = []

            def walk(o):
                if isinstance(o, str):
                    words.append(o)
                elif isinstance(o, dict):
                    [walk(v) for v in o.values()]
                elif isinstance(o, list):
                    [walk(v) for v in o]
            walk(hdr)
            bad = [w for w in words if U.BUILD.search(w) or U.INTERNAL.search(w)]
            assert not bad, f"{backend}: {bad}"
            assert any(re.search(r"\bRTL run\b", w) for w in words) or backend == "board"
    finally:
        app.close()


def test_the_rx_constellation_names_its_input_where_the_model_did_not_decode(tmp_path):
    from radiolab.demos.wifi_live import DRAWN_FROM
    live = P.PublicApp(tmp_path, None, None).live
    said = {}
    for be in ("math", "rtl", "board"):
        hdr = {"backends": {be: {}}}
        live.header_extra(hdr, be)
        said[be] = hdr.get("drawn_from")
    assert said["math"] is None
    assert "simulated channel" in said["rtl"]["rx"]["constellation"] and "not read from the RTL" in DRAWN_FROM["rtl"]
    assert "not what the board received" in said["board"]["rx"]["constellation"]
    assert all(w.startswith("Software model, simulated input:") for w in DRAWN_FROM.values())
