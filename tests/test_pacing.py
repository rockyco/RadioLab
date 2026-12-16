# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The stream plays at the rate the Speed names: 1 / (PACKET_S / rate) packets/s while a packet takes less than an
interval to make (the page's caption, 1x = 1 / PACKET_S packets/s), and never bursts after a late packet."""
import queue
import threading
import time

import numpy as np
import pytest

from radiolab.views import protocol, server


class _Conn:
    def __init__(self):
        self.closed, self.commands, self.sent = threading.Event(), queue.Queue(), []

    def send_binary(self, data):
        self.sent.append((time.monotonic(), protocol.peek(data).get("packet")))

    def close(self):
        self.closed.set()


def _messages(n, make_s, views=2):
    """``n`` packets of ``views`` messages each, every packet taking ``make_s`` to make (as a lazy emit does)."""
    body = np.zeros(4, np.float32).tobytes()
    for k in range(n):
        time.sleep(make_s)
        for v in range(views):
            yield protocol.encode("spectrum", {"block": f"b{v}", "packet": k, "basis": "model", "t": k,
                                               "dtype": "f32", "shape": [4]}, body)


def _releases(conn):
    first = {}
    for t, p in conn.sent:
        first.setdefault(p, t)
    return [first[p] for p in sorted(first)]


@pytest.mark.parametrize("make_share", [0.0, 0.5])
def test_the_stream_plays_at_the_speed_whatever_a_packet_takes_to_make(make_share):
    rate = 4.0                                  # 4x: a short interval keeps the test quick
    interval = server.PACKET_S / rate
    conn, n = _Conn(), 13
    server.stream(conn, _messages(n, make_share * interval), rate)
    t = _releases(conn)
    assert len(t) == n
    got = (n - 1) / (t[-1] - t[0])
    # within one scheduler tick per packet of 1 / interval; the old pacer, which timed the interval from after the
    # packet was made, played at 1 / ((1 + make_share) interval): a third slow at make_share 0.5
    assert got == pytest.approx(1 / interval, rel=0.08), (got, 1 / interval)


def test_a_late_packet_goes_at_once_and_the_next_is_not_rushed():
    rate = 4.0
    interval = server.PACKET_S / rate

    def late():
        for k, msg in enumerate(_messages(6, 0.0)):
            if k == 6:                              # packet 3's first message: made 3 intervals late
                time.sleep(3 * interval)
            yield msg
    conn = _Conn()
    server.stream(conn, late(), rate)
    gaps = np.diff(_releases(conn))
    assert gaps[2] == pytest.approx(3 * interval, rel=0.15)        # it went as soon as it was made
    assert all(g >= 0.9 * interval for g in gaps)                  # and no packet after it came in a burst
