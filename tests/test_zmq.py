# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""ZeroMQ PUB of cf32 samples (GNU Radio zmq_sub_source compatible); skips without pyzmq."""
import socket
import sys
import threading

import numpy as np
import pytest

from radiolab.io import zmq_pub


def test_missing_pyzmq_is_a_clear_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "zmq", None)
    with pytest.raises(ImportError, match="pip install"):
        zmq_pub.publish(np.zeros(4, np.complex64), "tcp://127.0.0.1:1")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_sub_receives_samples_in_order():
    zmq = pytest.importorskip("zmq")
    endpoint = f"tcp://127.0.0.1:{_free_port()}"
    x = (np.arange(10000) + 1j * -np.arange(10000)).astype(np.complex64)
    ctx = zmq.Context.instance()
    sub = ctx.socket(zmq.SUB)
    sub.setsockopt(zmq.SUBSCRIBE, b"")
    sub.setsockopt(zmq.RCVTIMEO, 5000)
    sub.connect(endpoint)
    t = threading.Thread(target=zmq_pub.publish, args=(x, endpoint), kwargs={"chunk": 4096, "settle_s": 0.5})
    t.start()
    got = b""
    try:
        while len(got) < x.nbytes:
            got += sub.recv()
    finally:
        t.join()
        sub.close(0)
    assert got == x.astype("<c8").tobytes()
