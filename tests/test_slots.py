# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The visitor slots are shared: a visitor that leaves stops computing at the next packet, a newcomer takes the
place of one with no open stream, and a refused newcomer is told the cap. Measured on the Visitors and Live objects
(the public app over the flow core), the session's math runner slowed so each packet is seen as it is computed."""
import socket
import sys
import threading
import time
from pathlib import Path

from radiolab.core import session as S
from radiolab.demos import wifi_public as P
from radiolab.views import server
from radiolab.views.visitors import Visitors

sys.path.insert(0, str(Path(__file__).parent))
from test_wifi_live import _read_until_quiet  # noqa: E402
from test_ws import _handshake  # noqa: E402

PER_S = 0.02            # each packet's frame takes this long on the run-ahead thread
AHEAD = "radiolab-run-ahead"


def _slow_ahead(monkeypatch):
    """Every frame the run-ahead thread's blocks walk is timed (its start) and takes PER_S: a packet computed."""
    starts, orig = [], S.RUNNERS["math"]

    def run(block, frames):
        if threading.current_thread().name == AHEAD:
            for _ in frames:                # a block walks its frames, one packet's at a time
                starts.append(time.monotonic())
                time.sleep(PER_S)
        return orig(block, frames)
    monkeypatch.setitem(S.RUNNERS, "math", run)
    return starts


def _computing(starts, n=3, timeout=60.0):
    end = time.monotonic() + timeout
    while len(starts) < n:
        assert time.monotonic() < end, "the run ahead never started computing"
        time.sleep(0.01)


def _stopped(live, starts, t_cancel):
    """The run ahead stopped within one packet of the cancel, computed nothing after it, and is never used."""
    for t in (0.5, 1.0):        # still nothing new after a further second
        time.sleep(t)
        after = [s for s in starts if s > t_cancel]
        assert len(after) <= 1, f"{len(after)} packets computed after the cancel"
    assert live._ahead is None


def test_the_last_stream_closing_stops_the_run_computed_ahead_within_one_packet(tmp_path, monkeypatch):
    starts = _slow_ahead(monkeypatch)
    vs = Visitors(lambda vid: P.PublicApp(tmp_path, None, None), max_visitors=2)
    app = vs.acquire("visitor-one")
    app.factory(None)                       # the stream's first run: the next is computed ahead
    ahead = app.live._ahead
    _computing(starts)
    t_cancel = time.monotonic()
    vs.release("visitor-one")               # its last stream closed
    stop_s = time.monotonic() - t_cancel
    assert ahead["done"].is_set() and ahead["result"] is None, "the run ahead was not stopped"
    assert stop_s < 3 * PER_S + 0.2, f"stopped {stop_s:.3f} s after the cancel"
    _stopped(app.live, starts, t_cancel)


def test_a_visitor_with_no_stream_is_evicted_for_a_newcomer_and_its_computation_stops(tmp_path, monkeypatch):
    starts = _slow_ahead(monkeypatch)
    vs = Visitors(lambda vid: P.PublicApp(tmp_path, None, None), max_visitors=1)
    old = vs.acquire("visitor-old")
    vs.release("visitor-old")
    old.factory(None)                       # a run in progress for a visitor with no open stream
    ahead = old.live._ahead
    _computing(starts)
    t_cancel = time.monotonic()
    new = vs.acquire("visitor-new")         # the place is offered at once
    assert new is not None and new is not old and vs.get("visitor-old") is None
    assert ahead["done"].is_set() and ahead["result"] is None, "the evicted visitor's run ahead was not stopped"
    _stopped(old.live, starts, t_cancel)
    assert not old.dir.exists()


def test_a_refused_newcomer_is_told_the_cap(tmp_path):
    vs = Visitors(lambda vid: P.PublicApp(tmp_path, None, None), max_visitors=1, max_streams=1)
    assert vs.acquire("visitor-one") is not None and vs.acquire("visitor-two") is None
    said = vs.refusal()
    assert said["state"] == "busy" and said["max_visitors"] == 1 and "1 places" in said["message"]
    vs.release("visitor-one")
    srv = server.make_server(None, port=0, rate=1000, loop=False, visitors=vs)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        assert vs.acquire("visitor-one") is not None          # the one place is held by an open stream
        with socket.create_connection(srv.server_address, timeout=20) as s:
            _handshake(s, "/ws?v=visitor-two")
            msgs = _read_until_quiet(s, 10.0)
        assert [(h["view"], h["state"], h["max_visitors"]) for h, _ in msgs] == [("status", "busy", 1)]
    finally:
        srv.shutdown()
        srv.server_close()
