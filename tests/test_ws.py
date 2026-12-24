# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""RFC 6455 push-only WebSocket and the view server, driven by a stdlib socket client."""
import base64
import hashlib
import json
import os
import socket
import threading
import time
import urllib.error
import urllib.request

import numpy as np
import pytest

from radiolab.views import protocol, server, ws

GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _recv_exact(s, n):
    buf = b""
    while len(buf) < n:
        chunk = s.recv(n - len(buf))
        assert chunk, "connection closed early"
        buf += chunk
    return buf


def _handshake(s, path="/ws", host="127.0.0.1", headers=()):
    key = base64.b64encode(os.urandom(16))
    s.sendall(b"GET " + path.encode() + b" HTTP/1.1\r\nHost: " + host.encode() + b"\r\nUpgrade: websocket\r\n"
              b"Connection: Upgrade\r\nSec-WebSocket-Key: " + key + b"\r\nSec-WebSocket-Version: 13\r\n"
              + b"".join(f"{name}: {value}\r\n".encode() for name, value in headers) + b"\r\n")
    resp = b""
    while b"\r\n\r\n" not in resp:
        resp += s.recv(1)
    lines = resp.decode().split("\r\n")
    assert lines[0].startswith("HTTP/1.1 101")
    hdrs = {k.strip().lower(): v.strip() for k, v in (ln.split(":", 1) for ln in lines[1:] if ":" in ln)}
    assert hdrs["sec-websocket-accept"] == base64.b64encode(hashlib.sha1(key + GUID).digest()).decode()


def _read_frame(s):
    b0, b1 = _recv_exact(s, 2)
    assert b0 & 0x80 and not b1 & 0x80  # FIN set, server frames unmasked
    n = b1 & 0x7F
    if n == 126:
        n = int.from_bytes(_recv_exact(s, 2), "big")
    elif n == 127:
        n = int.from_bytes(_recv_exact(s, 8), "big")
    return b0 & 0x0F, _recv_exact(s, n)


def _masked(opcode, payload):
    mask = os.urandom(4)
    n = len(payload)
    head = bytes([0x80 | opcode, 0x80 | n]) if n < 126 else bytes([0x80 | opcode, 0x80 | 126]) + n.to_bytes(2, "big")
    return head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload))


@pytest.mark.parametrize("size", [0, 125, 126, 65535, 65536])
def test_text_and_binary_frames_arrive_unchanged(size):
    lsock = socket.create_server(("127.0.0.1", 0))
    text = ("x" * size)
    blob = os.urandom(size)
    got = {}

    def serve_one():
        conn, _ = lsock.accept()
        c = ws.accept_socket(conn)
        c.send_text(text)
        c.send_binary(blob)
        got["cmd"] = c.commands.get(timeout=5)
        c.close()

    t = threading.Thread(target=serve_one, daemon=True)
    t.start()
    with socket.create_connection(lsock.getsockname(), timeout=5) as s:
        _handshake(s)
        assert _read_frame(s) == (1, text.encode())
        assert _read_frame(s) == (2, blob)
        s.sendall(_masked(1, b'{"cmd":"rate","value":2}'))
        assert _read_frame(s)[0] == 8
    t.join(5)
    lsock.close()
    assert got["cmd"] == {"cmd": "rate", "value": 2}


def test_frame_length_encodings():
    assert ws.frame(2, b"a" * 125)[:2] == b"\x82\x7d"
    assert ws.frame(2, b"a" * 126)[:4] == b"\x82\x7e\x00\x7e"
    assert ws.frame(2, b"a" * 65536)[:10] == b"\x82\x7f" + (65536).to_bytes(8, "big")


@pytest.fixture()
def view_server():
    msgs = [protocol.encode("session", {"backends": {"math": {"packets_per_s": 3.0}}}, None)]
    msgs += [protocol.encode("spectrum", {"block": "rx", "packet": i, "basis": "model", "t": i, "shape": [4],
                                          "dtype": "f32"}, np.full(4, i, np.float32).tobytes()) for i in range(3)]
    seen = []

    def factory(backend):
        seen.append(backend)
        return iter(msgs)

    srv = server.make_server(factory, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv, msgs, seen
    srv.shutdown()
    srv.server_close()


def test_static_files_and_refusals(view_server):
    srv, _, _ = view_server
    base = "http://127.0.0.1:%d" % srv.server_address[1]
    for path, kind in (("/", "text/html"), ("/index.html", "text/html"), ("/app.js", "javascript"),
                       *((f"/{n}.js", "javascript") for n in ("draw", "graph", "knobs", "plots", "chain_edit")),
                       ("/style.css", "text/css")):
        with urllib.request.urlopen(base + path) as r:
            assert r.status == 200 and kind in r.headers["Content-Type"]
    for path in ("/../pyproject.toml", "/%2e%2e/LICENSE", "/web/", "/radiolab/views/server.py", "/x.js"):
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(base + path)
        assert e.value.code == 404


def test_ws_streams_the_messages_in_order(view_server):
    srv, msgs, seen = view_server
    with socket.create_connection(srv.server_address, timeout=5) as s:
        _handshake(s, "/ws?rate=1000&backend=math")
        for m in msgs:
            assert _read_frame(s) == (2, m)
        assert _read_frame(s)[0] == 8
    assert seen == ["math"]
    header, _ = protocol.decode(msgs[0])
    assert json.loads(json.dumps(header))["view"] == "session"


def test_a_looping_stream_replays_the_run_and_pause_holds_it():
    msgs = [protocol.encode("session", {"backends": {"math": {}}}, None)]
    msgs += [protocol.encode("spectrum", {"block": "rx", "packet": i, "basis": "model", "shape": [1], "dtype": "f32"},
                             np.zeros(1, np.float32).tobytes()) for i in range(2)]
    srv = server.make_server(lambda backend: iter(msgs), port=0, control=lambda cmd: {"state": "ready"}, loop=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with socket.create_connection(srv.server_address, timeout=60) as s:
            _handshake(s, "/ws?rate=1000&backend=math")
            assert [_read_frame(s) for _ in range(3 * len(msgs))] == [(2, m) for m in msgs] * 3   # no command sent
            s.sendall(_masked(1, json.dumps({"cmd": "pause"}).encode()))
            s.settimeout(1.0)
            end = time.monotonic() + 60                      # a stream that never pauses never falls silent
            try:
                while True:                                  # what was in flight, however much a loaded machine sent
                    _read_frame(s)
                    assert time.monotonic() < end, "the stream still sends 60 s after pause"
            except (socket.timeout, TimeoutError):
                pass                                         # silent for 1 s: it holds
            s.settimeout(60)
            s.sendall(_masked(1, json.dumps({"cmd": "play"}).encode()))
            while _read_frame(s)[1] not in msgs:             # the run's own messages again, past any status reply
                assert time.monotonic() < end + 60, "no message of the run after play"
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_knob_restart_replays_the_run_it_computed_never_the_next_one():
    """A set command that restarts the stream replays factory() (the run the knob change computed); only the end of
    a run advances through next_run(). Advancing on a restart computed the run a second time before the change
    showed (about 5 s at PSDU length 1000)."""
    msgs = [protocol.encode("session", {"backends": {"math": {}}}, None)]
    msgs += [protocol.encode("spectrum", {"block": "rx", "packet": i, "basis": "model", "shape": [1], "dtype": "f32"},
                             np.zeros(1, np.float32).tobytes()) for i in range(3)]
    calls = []

    def factory(backend):
        calls.append("factory")
        return iter(msgs)

    def next_run(backend):
        calls.append("next_run")
        return iter(msgs)
    srv = server.make_server(factory, port=0, control=lambda cmd: {"state": "ready", "restart": True}, loop=True,
                             next_run=next_run, rate=0.5)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with socket.create_connection(srv.server_address, timeout=5) as s:
            _handshake(s, "/ws?rate=0.5&backend=math")
            assert [_read_frame(s) for _ in range(2)] == [(2, m) for m in msgs[:2]]   # session, packet 0
            s.sendall(_masked(1, json.dumps({"cmd": "set", "block": "channel", "param": "snr_db", "value": 9}).encode()))
            seen = []
            while len([f for f in seen if f == (2, msgs[0])]) < 1:
                seen.append(_read_frame(s))
            assert calls == ["factory", "factory"]                    # replayed, not advanced
    finally:
        srv.shutdown()
        srv.server_close()


def test_every_script_the_page_loads_is_served():
    """A script index.html loads (the chain editor's chain_edit.js among them) is on the server's allowlist."""
    import re
    srcs = re.findall(r'<script src="([^"]+)"', (server.WEB / "index.html").read_text())
    assert "chain_edit.js" in srcs
    assert [s for s in srcs if f"/{s}" not in server.FILES] == []
