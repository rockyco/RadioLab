# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Admission and expiry over the public HTTP and WebSocket endpoints."""
import socket
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from email.message import Message
from types import SimpleNamespace

import pytest

from radiolab.views import protocol, server, ws
from radiolab.views.visitors import PEER, Visitors
from test_ws import _handshake, _masked, _read_frame


@contextmanager
def public_server(*, trust_proxy=False, **limits):
    sessions = []

    def make(vid):
        sessions.append(vid)
        session = len(sessions)
        message = protocol.encode("session", {"session": session})
        return SimpleNamespace(factory=lambda _: (message,), next_run=lambda _: (),
                               control=lambda _: {"state": "ready"},
                               api=lambda *_: (200, {"session": session}))

    visitors = Visitors(make, **limits)
    srv = server.make_server(None, port=0, visitors=visitors, trust_proxy=trust_proxy)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield srv.server_address, visitors
    finally:
        srv.shutdown()
        srv.server_close()


@contextmanager
def stream(address, vid, ip=None):
    headers = () if ip is None else (("CF-Connecting-IP", ip),)
    with socket.create_connection(address, timeout=4) as sock:
        _handshake(sock, f"/ws?v={vid}", headers=headers)
        yield sock


def header(sock):
    opcode, data = _read_frame(sock)
    assert opcode == ws.BINARY
    return protocol.peek(data)


def wait_for(predicate):
    end = time.monotonic() + 3
    while not predicate():
        assert time.monotonic() < end
        time.sleep(0.01)


def streams(visitors, vid):
    return visitors.apps[vid]["streams"] if vid in visitors.apps else 0


def test_peer_cap_counts_visitor_ids_by_client_key_and_frees_on_disconnect():
    with public_server(max_per_peer=1, trust_proxy=True) as (address, visitors):
        with stream(address, "visitor-one", "2001:db8:1::1") as first:
            assert header(first)["session"] == 1
            with stream(address, "visitor-two", "2001:db8:1::2") as refused:      # the same /64: the same client
                said = header(refused)
                assert said["message"] == PEER.format(n=1) and said["own"] is True        # the page then says this, not that every place is taken
                assert _read_frame(refused) == (ws.CLOSE, server.TRY_AGAIN.to_bytes(2, "big"))
            with stream(address, "visitor-two", "2001:db8:2::1") as other:
                assert header(other)["session"] == 2
        wait_for(lambda: streams(visitors, "visitor-one") == streams(visitors, "visitor-two") == 0)
        with stream(address, "visitor-three", "2001:db8:1::3") as next_visitor:
            assert header(next_visitor)["view"] == "session"


def test_without_a_trusted_proxy_no_per_client_cap():
    with public_server(max_per_peer=1) as (address, _):
        with stream(address, "visitor-one", "192.0.2.1") as first, stream(address, "visitor-two", "192.0.2.1") as second:
            assert header(first)["session"] == 1 and header(second)["session"] == 2


def test_only_a_single_valid_cloudflare_address_from_loopback_is_used():
    headers = Message()
    headers.add_header("CF-Connecting-IP", "::ffff:192.0.2.5")
    assert server._client_key("127.0.0.1", headers, True) == "192.0.2.5"
    assert server._client_key("192.0.2.10", headers, True) == "192.0.2.10"
    assert server._client_key("::1", headers, True) == "192.0.2.5"
    headers.add_header("CF-Connecting-IP", "192.0.2.6")
    assert server._client_key("127.0.0.1", headers, True) == "127.0.0.1"
    del headers["CF-Connecting-IP"]
    headers.add_header("CF-Connecting-IP", "192.0.2.5, 192.0.2.6")
    assert server._client_key("127.0.0.1", headers, True) == "127.0.0.1"
    del headers["CF-Connecting-IP"]
    headers.add_header("CF-Connecting-IP", "2001:db8:1:2:3::9")
    assert server._client_key("127.0.0.1", headers, True) == "2001:db8:1:2::/64"


def test_session_deadline_covers_paused_streams_and_survives_reconnect():
    vid = "visitor-one"
    age = 1.5
    with public_server(session_s=age) as (address, visitors):
        with stream(address, vid) as first:
            assert header(first)["session"] == 1
            first.sendall(_masked(ws.TEXT, b'{"cmd":"pause"}'))
            time.sleep(0.25)
            with stream(address, vid) as reopened:
                assert header(reopened)["session"] == 1
                assert visitors.ends(vid) - time.monotonic() < age - 0.2
                expired = (ws.CLOSE, server.SESSION_EXPIRED.to_bytes(2, "big"))
                assert _read_frame(first) == _read_frame(reopened) == expired
        wait_for(lambda: streams(visitors, vid) == 0)
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(f"http://127.0.0.1:{address[1]}/api/test?v={vid}", timeout=3)
        assert error.value.code == 404
        with stream(address, vid) as fresh:
            assert header(fresh)["session"] == 2


def test_session_age_follows_the_client_not_the_id():
    """Fix 1: a new id, or the same id after both its streams closed and it was evicted, keeps the client's deadline."""
    age = 1.5
    with public_server(session_s=age, max_visitors=1, trust_proxy=True) as (address, visitors):
        with stream(address, "visitor-aaaa", "192.0.2.7") as first:
            assert header(first)["session"] == 1
            ends = visitors.ends("visitor-aaaa")
        wait_for(lambda: streams(visitors, "visitor-aaaa") == 0)
        time.sleep(0.3)
        with stream(address, "visitor-bbbb", "192.0.2.7") as second:     # evicts visitor-aaaa: max_visitors=1
            assert header(second)["session"] == 2
            assert visitors.ends("visitor-bbbb") == ends
            assert _read_frame(second) == (ws.CLOSE, server.SESSION_EXPIRED.to_bytes(2, "big"))
        wait_for(lambda: streams(visitors, "visitor-bbbb") == 0)
        with stream(address, "visitor-cccc", "198.51.100.4") as other:   # another client: its own fresh session
            assert header(other)["session"] == 3
            assert visitors.ends("visitor-cccc") > ends + 0.5


def test_a_reconnect_past_the_lifetime_reads_session_expired():
    """Fix 2: one of a visitor's two streams still open past the lifetime: the reconnect of the other is told the
    session expired (close 4001), never that every place is in use (1013)."""
    vid = "visitor-one"
    with public_server(session_s=0.5) as (address, visitors):
        assert visitors.acquire(vid) is not None           # the other stream, still counted
        time.sleep(0.6)
        with stream(address, vid) as again:
            status = header(again)
            assert status["state"] == "expired" and status["message"].startswith("session expired")
            assert _read_frame(again) == (ws.CLOSE, server.SESSION_EXPIRED.to_bytes(2, "big"))
        visitors.release(vid)


def test_close_now_waits_for_a_send_in_progress_and_sends_its_code():
    """Fix 3: a send holding the lock briefly (a frame in flight) no longer costs the close frame (the browser saw
    1006 and reconnected into a new session)."""
    origin, client = socket.socketpair()
    with origin, client:
        conn = ws.Connection(origin)
        held = threading.Event()

        def sending():
            with conn._lock:
                held.set()
                time.sleep(0.3)

        threading.Thread(target=sending, daemon=True).start()
        assert held.wait(1.0)
        conn.close_now(server.SESSION_EXPIRED)
        client.settimeout(2.0)
        assert _read_frame(client) == (ws.CLOSE, server.SESSION_EXPIRED.to_bytes(2, "big"))


@pytest.mark.parametrize("reader_closed", [False, True])
def test_forced_close_unblocks_a_slow_socket_writer(reader_closed):
    origin, client = socket.socketpair()
    with origin, client:
        origin.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
        conn = ws.Connection(origin)
        ended = threading.Event()

        def write():
            try:
                conn.send_binary(b"x" * (1024 * 1024))
            except ConnectionError:
                ended.set()

        writer = threading.Thread(target=write, daemon=True)
        writer.start()
        wait_for(conn._lock.locked)
        if reader_closed:
            client.shutdown(socket.SHUT_WR)
            assert conn.closed.wait(1.0)
        conn.close_now(server.SESSION_EXPIRED)
        assert ended.wait(1.0)
        writer.join(1.0)


def test_a_visitors_newest_page_takes_the_place_of_its_own_oldest_stream():
    """Three and more connections of one visitor, the older ones dropped without a word (a lost network): the newest gets
    its place at once, never more than two of it are open, and no other visitor's stream is touched."""
    with public_server(max_visitors=2) as (address, visitors), stream(address, "visitor-two") as other:
        assert header(other)["view"] == "session"
        held = []
        try:
            for k in range(6):
                ctx = stream(address, "visitor-one")
                held.append((ctx, ctx.__enter__()))
                t0 = time.monotonic()
                assert header(held[-1][1])["view"] == "session", k
                assert time.monotonic() - t0 < 2 and streams(visitors, "visitor-one") <= 2
            assert _read_frame(held[0][1]) == (ws.CLOSE, server.REPLACED.to_bytes(2, "big"))     # the oldest was told
            assert streams(visitors, "visitor-two") == 1
        finally:
            for ctx, _ in held:
                ctx.__exit__(None, None, None)
        wait_for(lambda: streams(visitors, "visitor-one") == 0)


def test_quick_reloads_never_find_their_own_places_taken():
    with public_server(max_visitors=1) as (address, visitors):
        for _ in range(8):
            with stream(address, "visitor-one") as page:
                assert header(page)["view"] == "session"
        with stream(address, "visitor-new") as late:              # the places are free for others soon after
            pass
        wait_for(lambda: streams(visitors, "visitor-one") == 0)


def test_a_flood_of_one_visitor_never_streams_more_than_its_limit():
    seen, now, lock = [], [0], threading.Lock()

    def make(vid):
        def run(_):
            with lock:
                now[0] += 1
                seen.append(now[0])
            try:
                for n in range(1000):
                    yield protocol.encode("session", {"n": n})
                    time.sleep(0.01)
            finally:
                with lock:
                    now[0] -= 1
        return SimpleNamespace(factory=run, next_run=run, control=lambda _: {"state": "ready"}, api=lambda *_: (200, {}))
    srv = server.make_server(None, port=0, visitors=Visitors(make, max_visitors=1))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    socks = []
    try:
        for _ in range(15):
            s = socket.create_connection(srv.server_address, timeout=4)
            socks.append(s)
            threading.Thread(target=lambda s=s: _handshake(s, "/ws?v=visitor-one"), daemon=True).start()
        time.sleep(3)
        assert seen and max(seen) <= 2
        assert srv.slots._value >= 20                              # and leaves the server's connections to the others
    finally:
        for s in socks:
            s.close()
        srv.shutdown()
        srv.server_close()
