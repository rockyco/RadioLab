# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""View protocol and the pure-numpy view computations."""
import numpy as np
import pytest

from radiolab.views import compute, protocol


def _hdr(**kw):
    h = {"block": "rx", "packet": 3, "basis": "model", "t": 1234, "shape": [64], "dtype": "f32"}
    h.update(kw)
    return h


def test_round_trip_with_body():
    body = np.arange(64, dtype=np.float32).tobytes()
    data = protocol.encode("spectrum", _hdr(), body)
    hlen = int.from_bytes(data[:4], "little")
    assert data[4 + hlen:] == body
    header, out = protocol.decode(data)
    assert header["v"] == 1 and header["view"] == "spectrum" and header["basis"] == "model"
    assert header["packet"] == 3 and header["t"] == 1234
    assert out == body


def test_round_trip_without_body():
    row = {"index": 0, "status": "equal"}
    data = protocol.encode("packets", {"block": "rx", "packet": 0, "basis": "RTL", "t": 0, "row": row}, None)
    header, out = protocol.decode(data)
    assert header["row"] == row and out is None


@pytest.mark.parametrize("view", ["spectrum", "waterfall", "constellation", "correlation", "packets"])
def test_every_view_is_accepted(view):
    protocol.decode(protocol.encode(view, _hdr(basis="board"), np.zeros(64, np.float32).tobytes()))


def test_session_message_needs_no_basis():
    msg = {"graph": {"blocks": [], "edges": []}, "backends": {"math": {"packets_per_s": 12.5}}}
    header, body = protocol.decode(protocol.encode("session", msg, None))
    assert header["view"] == "session" and header["backends"]["math"]["packets_per_s"] == 12.5
    assert body is None


@pytest.mark.parametrize("bad", [
    lambda: protocol.encode("histogram", _hdr(), None),
    lambda: protocol.encode("spectrum", {k: v for k, v in _hdr().items() if k != "basis"}, None),
    lambda: protocol.encode("spectrum", _hdr(basis="sim"), None),
    lambda: protocol.encode("spectrum", _hdr(dtype="f64"), np.zeros(64).tobytes()),
    lambda: protocol.encode("spectrum", _hdr(), b"\0" * 10),
    lambda: protocol.decode(b"\x10\0\0\0{}"),
    lambda: protocol.decode(protocol.encode("spectrum", _hdr(), None).replace(b'"model"', b'"other"')),
])
def test_refusals(bad):
    with pytest.raises(ValueError):
        bad()


def test_packet_row_equal_differs_missed():
    tx = bytes(range(40))
    row = compute.packet_row(7, {"mcs": 3, "length": 40}, tx, tx, True, "model")
    assert row["status"] == "equal" and row["first_diff"] is None
    assert row["bytes_equal"] == 40 and row["n_bytes"] == 40 and row["fcs_ok"] is True
    for k in (0, 17, 39):
        rx = bytearray(tx)
        rx[k] ^= 0x01
        row = compute.packet_row(7, {}, tx, bytes(rx), False, "RTL")
        assert row["status"] == "differs" and row["first_diff"] == k and row["bytes_equal"] == 39
    row = compute.packet_row(8, {}, tx, None, None, "board")
    assert row["status"] == "missed" and row["bytes_equal"] == 0 and row["basis"] == "board"
    row = compute.packet_row(9, {}, tx, tx[:30], False, "model")
    assert row["status"] == "differs" and row["first_diff"] == 30


def test_spectrum_of_tone_peaks_at_its_bin():
    n, nfft = 1024, 64
    for k in (-20, -3, 5, 17):
        x = np.exp(2j * np.pi * k * np.arange(n) / nfft)
        s = compute.spectrum(x, nfft)
        assert s.dtype == np.float32 and s.shape == (nfft,)
        assert int(np.argmax(s)) == k + nfft // 2


def test_waterfall_constellation_correlation_shapes():
    rng = np.random.default_rng(1)
    x = rng.standard_normal(4000) + 1j * rng.standard_normal(4000)
    w = compute.waterfall_rows(x, 64, 10)
    assert w.shape == (10, 64) and w.dtype == np.float32
    pts = compute.decimate_constellation(x, 2048)
    assert pts.shape == (2048, 2) and pts.dtype == np.float32
    assert compute.decimate_constellation(x[:100]).shape == (100, 2)
    stf = np.tile(rng.standard_normal(16) + 1j * rng.standard_normal(16), 10)
    a = compute.lstf_autocorr(np.concatenate([x[:200], stf, x[:200]]))
    assert a.dtype == np.float32 and a.max() <= 1.0 + 1e-5 and a[220] > 0.99
    ref = x[:64]
    c = compute.lltf_xcorr(np.concatenate([x[1000:1300], ref, x[2000:2100]]), ref)
    assert int(np.argmax(c)) == 300 and c.max() > 0.99


def _db(p):
    return (10.0 * np.log10(np.asarray(p, np.float64))).astype(np.float32)


def test_the_running_trace_is_the_packet_average_it_replaced():
    rng = np.random.default_rng(1)
    rows = [_db(rng.uniform(0.1, 10.0, 16)) for _ in range(7)]
    t = compute.SpectrumTrace(3, "running")
    for k, r in enumerate(rows):
        got = t.add(r)["avg"]
    assert np.allclose(got, compute.average_db(rows[-3:]), atol=1e-5)


def test_the_exponential_trace_is_matlabs_normalised_weighting():
    # dsp.SpectrumEstimator (R2026a, ForgettingFactor 0.9) on powers 1, 4, 9 gave 1, 2.578947, 4.948339 times the first
    t = compute.SpectrumTrace(1, "exponential", 0.9)
    got = [float(10 ** (t.add(_db([p]))["avg"][0] / 10)) for p in (1.0, 4.0, 9.0)]
    assert np.allclose(got, [1.0, 2.578947368, 4.948339483], rtol=1e-5)


def test_the_holds_bound_every_averaged_trace():
    rng = np.random.default_rng(2)
    t, seen = compute.SpectrumTrace(2, "running"), []
    for _ in range(9):
        tr = t.add(_db(rng.uniform(0.01, 100.0, 32)))
        seen.append(tr["avg"])
    assert np.array_equal(tr["max"], np.max(seen, axis=0)) and np.array_equal(tr["min"], np.min(seen, axis=0))
    assert all(v.dtype == np.float32 for v in tr.values())


def test_the_trace_mode_names_the_series():
    tr = compute.SpectrumTrace().add(_db(np.ones(8)))
    names = lambda mode: [n for n, _ in compute.trace_series(tr, "out", mode)]  # noqa: E731
    assert names("normal") == ["out"]
    assert names("max hold") == ["out", "out_max"]
    assert names("max and min hold") == ["out", "out_max", "out_min"]
    with pytest.raises(ValueError, match="trace"):
        compute.trace_series(tr, "out", "peak")
    with pytest.raises(ValueError, match="method"):
        compute.SpectrumTrace(1, "median")


def test_persistence_draws_each_spectrum_as_one_connected_trace():
    rows = np.array([[-50.0, -10.0, -30.0], [-48.0, -12.0, -30.0]], np.float32)
    p = compute.Persistence(bins=8, columns=5)
    v = p.add(rows)
    assert p.lo == -60.0 and p.hi == 0.0 and v.shape == (8, 5)          # the extremes 6 dB out, to whole 5 dB
    hit = v > 0
    for c in range(5):                                                   # every column: one unbroken run of levels
        lv = np.flatnonzero(hit[:, c])
        assert lv.size and np.array_equal(lv, np.arange(lv[0], lv[-1] + 1))
    assert np.all(v.max(axis=0) == 100.0)                                # both spectra pass every column somewhere
    again = p.add(rows[:1] + 200.0)                                      # out of range: the top row, the range kept
    assert p.n == 3 and np.all(again[-1] >= 100.0 / 3 - 1e-4) and p.lo == -60.0


def test_density_counts_symbols_in_the_axes_limits():
    d = compute.Density(grid=4, limit=1.0)
    v = d.add(np.array([0.5 + 0.5j, 0.5 + 0.5j, -0.5 - 0.5j, 5 + 5j]))   # the last is outside: not counted
    assert v.dtype == np.float32 and v.shape == (4, 4) and d.counts.sum() == 3
    assert v[1, 3] == 1.0 and v[3, 1] == 0.5 and v[0, 0] == 0.0          # row 0 the top: +Q up, +I right; linear


def test_u8_keeps_every_hit_cell():
    v = compute.to_u8(np.array([0.0, 1e-6, 0.5, 1.0]))
    assert v.dtype == np.uint8 and v.tolist() == [0, 1, 128, 255]
    assert compute.to_u8(np.zeros(3)).tolist() == [0, 0, 0]


def test_the_constellation_limit_is_the_pages():
    from pathlib import Path
    import re
    js = (Path(__file__).resolve().parents[1] / "web" / "matlab_colors.js").read_text()
    limits = re.search(r'"axesLimits":\s*\[\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)', js)
    assert limits and float(limits.group(2)) == compute.CONSTELLATION_LIMIT == -float(limits.group(1))


def test_a_silent_spectrum_is_not_counted_and_the_page_knows_the_level():
    from pathlib import Path
    import re
    silent = np.full(4, compute.FLOOR_DB, np.float32)
    p = compute.Persistence(bins=8)
    v = p.add(np.stack([silent, np.array([-30.0, -20.0, -25.0, -28.0], np.float32)]))
    assert p.n == 1 and p.lo == -40.0 and np.all(v.max(axis=0) == 100.0)
    assert compute.SILENT_DB == compute.FLOOR_DB + 10.0 == -190.0
    js = (Path(__file__).resolve().parents[1] / "web" / "plots.js").read_text()
    assert float(re.search(r"const SILENT_DB = (-?[\d.]+);", js).group(1)) == compute.SILENT_DB


def test_few_symbols_are_points_and_many_a_histogram():
    rng = np.random.default_rng(3)
    d = compute.Density()
    first = rng.normal(size=1500) + 1j * rng.normal(size=1500)
    d.add(first)
    few = d.scatter()
    assert few.shape == (1500, 2) and np.allclose(few[:, 0] + 1j * few[:, 1], first.astype(np.complex64))
    d.add(rng.normal(size=600) + 1j * rng.normal(size=600))       # past SCATTER_POINTS: the histogram from now on
    assert d.symbols > compute.SCATTER_POINTS - 100 and d.scatter() is None
    d.add(np.zeros(3))
    assert d.scatter() is None                                        # it never goes back to points


def test_the_zoom_is_served_and_names_only_real_views():
    """zoom.js is served, loaded before draw.js (which registers its redraw), and zooms only views the stream sends."""
    import re
    from pathlib import Path
    from radiolab.views import server
    web = Path(__file__).resolve().parents[1] / "web"
    assert server.FILES["/zoom.js"][0] == "zoom.js"
    html = (web / "index.html").read_text()
    assert html.index('src="zoom.js"') < html.index('src="draw.js"')
    axes = re.search(r"const AXES = \{([^}]*)\}", (web / "zoom.js").read_text()).group(1)
    assert set(re.findall(r"(\w+):", axes)) <= set(protocol.VIEWS)


# -- the public front's security bounds (review 2026-12-13) --------------------------------------------------------
import base64
import json
import os
import socket
import threading
import time
import urllib.error
import urllib.request

from radiolab.core import cancel as CX
from radiolab.views import server, ws
from radiolab.views import visitors as VS
from radiolab.views.visitors import SLOW, Visitors

_MSGS = [protocol.encode("session", {"backends": {"math": {"packets_per_s": 3.0}}}, None)] + [
    protocol.encode("spectrum", {"block": "rx", "packet": i, "basis": "model", "t": i, "shape": [4], "dtype": "f32"},
                    np.full(4, i, np.float32).tobytes()) for i in range(20)]


class _App:
    """A visitor's app with no compute: its messages, a control that may hold, an api that may raise."""
    hold = None        # an Event: control waits on it, checking the cancel flag
    raises = None

    def __init__(self, vid):
        self.vid = vid

    def factory(self, backend=None):
        return iter(_MSGS)

    next_run = factory

    def control(self, cmd):
        if self.raises:
            raise self.raises
        while self.hold is not None and not self.hold.wait(0.02):
            try:
                CX.check()
            except CX.Cancelled:
                return {"state": "refused", "message": "cancelled"}
        return {"state": "ready"}

    def api(self, method, path, query):
        if self.raises:
            raise self.raises
        return 200, {"ok": True}


def _serve(**kw):
    srv = server.make_server(kw.pop("factory", lambda b: iter(_MSGS)), port=0, **kw)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _stop(srv):
    srv.shutdown()
    srv.server_close()


def _masked(opcode, payload):
    mask, n = os.urandom(4), len(payload)
    head = bytes([0x80 | opcode, 0x80 | n]) if n < 126 else bytes([0x80 | opcode, 0x80 | 126]) + n.to_bytes(2, "big")
    return head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload))


def _open(srv, path, headers=()):
    """A raw client socket after its upgrade request; the answer's status line."""
    s = socket.create_connection(srv.server_address, timeout=10)
    key = base64.b64encode(os.urandom(16)).decode()
    extra = "".join(f"{k}: {v}\r\n" for k, v in headers)
    s.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{srv.server_address[1]}\r\nUpgrade: websocket\r\n"
              f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n{extra}\r\n".encode())
    resp = b""
    while b"\r\n\r\n" not in resp:
        c = s.recv(1)
        if not c:
            break
        resp += c
    return s, resp.split(b"\r\n", 1)[0].decode()


def _statuses(s, within_s, seen=None, until=None):
    """The status headers the stream sends within ``within_s``, and whether it closed (and with which code); every
    binary frame's header goes to ``seen``, and ``until`` of them end the read."""
    out, closed, end = [], None, time.monotonic() + within_s
    seen = [] if seen is None else seen
    buf = b""
    s.settimeout(0.2)
    while time.monotonic() < end and closed is None and (until is None or len(seen) < until):
        try:
            c = s.recv(65536)
        except socket.timeout:
            continue
        if not c:
            closed = closed or -1
            break
        buf += c
        while len(buf) >= 2:
            n, at = buf[1] & 0x7F, 2
            if n == 126:
                if len(buf) < 4:
                    break
                n, at = int.from_bytes(buf[2:4], "big"), 4
            elif n == 127:
                if len(buf) < 10:
                    break
                n, at = int.from_bytes(buf[2:10], "big"), 10
            if len(buf) < at + n:
                break
            op, data, buf = buf[0] & 0x0F, buf[at:at + n], buf[at + n:]
            if op == 2:
                seen.append(protocol.peek(data))
            if op == 2 and seen[-1].get("view") == "status":
                out.append(seen[-1])
            elif op == 8:
                closed = int.from_bytes(data[:2], "big") if len(data) >= 2 else 1005
    return out, closed


def test_ws_refuses_a_foreign_origin():
    srv = _serve()
    port = srv.server_address[1]
    try:
        s, line = _open(srv, "/ws?backend=math", [("Origin", "https://evil.example")])
        s.close()
        assert line.split()[1] == "403"                                   # a page elsewhere cannot open a stream
        s, line = _open(srv, "/ws?backend=math", [("Origin", f"http://127.0.0.1:{port}")])
        s.close()
        assert line.split()[1] == "101"                                   # the page's own origin can
        s, line = _open(srv, "/ws?backend=math")
        s.close()
        assert line.split()[1] == "101"                                   # no Origin: not a browser page
    finally:
        _stop(srv)
    srv = _serve(origins=("https://edge.example",))    # behind a proxy: the edge's origin, its scheme not compared
    try:
        s, line = _open(srv, "/ws?backend=math", [("Origin", "http://EDGE.example:443")])
        s.close()
        assert line.split()[1] == "101"
    finally:
        _stop(srv)


def test_a_paused_stream_frees_its_place(monkeypatch):
    monkeypatch.setattr(server, "IDLE_S", 0.6, raising=False)
    srv = _serve(visitors=Visitors(_App, max_visitors=1))
    try:
        a, _ = _open(srv, "/ws?backend=math&v=visitor-aaaa")
        a.sendall(_masked(1, b'{"cmd": "pause"}'))
        states, closed = _statuses(a, 5.0)
        assert [h["state"] for h in states][-1:] == ["idle"] and closed == 1000     # the page offers Resume
        a.close()
        b, _ = _open(srv, "/ws?backend=math&v=visitor-bbbb")
        states, _ = _statuses(b, 0.5)
        assert "busy" not in [h["state"] for h in states]                           # the place is free again
        b.close()
    finally:
        _stop(srv)


def test_a_session_closes_at_its_lifetime():
    srv = _serve(visitors=Visitors(_App, max_visitors=1, session_s=0.8))
    try:
        a, _ = _open(srv, "/ws?backend=math&v=visitor-aaaa")
        states, closed = _statuses(a, 5.0)
        assert closed == server.SESSION_EXPIRED     # the page: "session expired", and a new session on request
        a.close()
    finally:
        _stop(srv)


def test_one_client_holds_at_most_two_ids():
    srv = _serve(visitors=Visitors(_App, max_visitors=8), trust_proxy=True)
    socks = []
    try:
        for i in range(3):
            s, _ = _open(srv, f"/ws?backend=math&v=visitor-{i:04d}", [("CF-Connecting-IP", "203.0.113.7")])
            socks.append(s)
        states, closed = _statuses(socks[2], 1.0)
        assert states and states[0]["state"] == "busy" and states[0]["message"] == getattr(VS, "PEER", "?").format(n=2)
        s, _ = _open(srv, "/ws?backend=math&v=visitor-other", [("CF-Connecting-IP", "198.51.100.9")])
        socks.append(s)
        assert "busy" not in [h["state"] for h in _statuses(s, 0.5)[0]]          # another client still gets in
    finally:
        for s in socks:
            s.close()
        _stop(srv)


def _post(srv, path, body=b'{"name": "x"}'):
    req = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}{path}", data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def test_api_posts_share_the_change_limit():
    vs = Visitors(_App, max_visitors=2, max_sets=2, per_s=60)
    srv = _serve(visitors=vs)
    try:
        vs.acquire("visitor-post")
        codes = [_post(srv, "/api/chain/preset?v=visitor-post")[0] for _ in range(3)]
        assert codes == [200, 200, 429]                                   # a preset POST is a change like a knob
        assert _post(srv, "/api/chain/preset?v=visitor-post")[1]["message"] == SLOW
    finally:
        _stop(srv)


def test_one_run_per_visitor():
    vs = Visitors(_App, max_visitors=2)
    app = vs.acquire("visitor-run")
    app.hold = threading.Event()
    first = threading.Thread(target=vs.control, args=("visitor-run", app, {"cmd": "set"}), daemon=True)
    first.start()
    time.sleep(0.2)
    second = []
    t = threading.Thread(target=lambda: second.append(vs.control("visitor-run", app, {"cmd": "set"})), daemon=True)
    t.start()
    t.join(1.0)
    app.hold.set()
    first.join(2.0)
    assert second == [{"state": "refused", "message": VS.RUNNING, "later": True}]          # refused at once, never queued; it may go again


def test_a_gone_visitors_change_stops():
    vs = Visitors(_App, max_visitors=2)
    app = vs.acquire("visitor-gone")
    app.hold, gone, out = threading.Event(), threading.Event(), []
    t = threading.Thread(target=lambda: out.append(vs.control("visitor-gone", app, {"cmd": "set"}, gone)), daemon=True)
    t.start()
    time.sleep(0.2)
    gone.set()                                                            # its stream closed
    t.join(2.0)
    assert out == [{"state": "refused", "message": "cancelled"}]


def test_public_rate_is_clamped():
    srv = _serve(visitors=Visitors(_App, max_visitors=1))
    try:
        s, _ = _open(srv, "/ws?backend=math&rate=1000&v=visitor-fast")
        t0, seen = time.monotonic(), []
        _statuses(s, 5.0, seen, until=len(_MSGS))
        s.close()
        # at the public top rate (8) the 20 packets take 19 intervals; at the asked 1000 they took 5 ms
        top = getattr(server, "PUBLIC_RATE_MAX", 8.0)       # the review's bound, where the server names none
        assert len(seen) == len(_MSGS) and time.monotonic() - t0 >= 0.8 * 19 * server.PACKET_S / top
    finally:
        _stop(srv)


def test_a_dribbled_request_is_closed_at_the_deadline(monkeypatch):
    monkeypatch.setattr(server, "HEADER_TIMEOUT_S", 1.0)
    srv = _serve()
    try:
        for head in (b"GET / HTTP/1.1\r\nX-Slow: ", b"POST /api/chain/check HTTP/1.1\r\nContent-Length: 200\r\n\r\n"):
            s = socket.create_connection(srv.server_address, timeout=5)
            s.sendall(head)
            t0, closed = time.monotonic(), False
            while time.monotonic() - t0 < 3.0 and not closed:
                try:
                    s.sendall(b"a")
                    s.settimeout(0.3)
                    closed = s.recv(1024) == b""
                except socket.timeout:
                    pass
                except OSError:
                    closed = True
            s.close()
            assert closed and time.monotonic() - t0 < 2.0, head           # one deadline, never restarted per byte
    finally:
        _stop(srv)


def test_deep_nesting_keeps_the_reader():
    a, b = socket.socketpair()
    conn = ws.Connection(a)
    b.sendall(_masked(1, b"[" * 60000))
    b.sendall(_masked(1, b'{"cmd": "pause"}'))
    assert conn.commands.get(timeout=5) == {"cmd": "pause"}
    a.close()
    b.close()


def test_chain_check_refuses_deep_json_with_400():
    from radiolab.flow.live import Live
    live = object.__new__(type("L", (Live,), {"REGISTRY": object()}))
    status, res = live.chain_api("POST", "/api/chain/check", {"body": ["[" * 60000]})
    assert status == 400 and res["state"] == "refused"


def test_unexpected_errors_are_generic():
    from radiolab.flow.live import Live
    live = object.__new__(Live)
    assert live.control({"cmd": "set", "block": ["rx"], "param": "x"})["state"] == "refused"   # never hashed
    vs = Visitors(_App, max_visitors=2)
    srv = _serve(visitors=vs)
    try:
        app = vs.acquire("visitor-oops")
        app.raises = TypeError("secret detail")
        s, _ = _open(srv, "/ws?backend=math&v=visitor-oops")
        s.sendall(_masked(1, b'{"cmd": "set", "block": "rx", "param": "p", "value": 1}'))
        states, _ = _statuses(s, 2.0)
        s.close()
        assert [h["message"] for h in states if h["state"] == "refused"] == [server.GENERIC]
        status, res = _post(srv, "/api/chain/check?v=visitor-oops")
        assert status == 500 and "secret" not in json.dumps(res)
    finally:
        _stop(srv)


def test_every_answer_carries_the_security_headers():
    srv = _serve()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        for path, method in (("/", "GET"), ("/app.js", "GET"), ("/nope", "GET"), ("/api/nope", "POST")):
            try:
                r = urllib.request.urlopen(urllib.request.Request(base + path, method=method, data=b"" if method == "POST"
                                                                  else None), timeout=10)
                hdrs, body = r.headers, r.read()
            except urllib.error.HTTPError as e:
                hdrs, body = e.headers, e.read()
            assert hdrs["Content-Security-Policy"] == server.CSP and "frame-ancestors 'none'" in server.CSP, path
            assert hdrs["X-Content-Type-Options"] == "nosniff" and hdrs["Referrer-Policy"] == "no-referrer", path
            assert hdrs["Server"] == "radiolab" and b"Python/" not in body, path   # I1: no version anywhere
    finally:
        _stop(srv)
