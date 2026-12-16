# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""ZeroMQ PUB of complex samples as raw little-endian cf32 (GNU Radio ``zmq_sub_source`` compatible).

pyzmq is optional (``pip install 'algosilicon-radio-lab[zmq]'``); without it ``publish`` raises
ImportError naming the install line. The PUB socket binds ``endpoint``; a subscriber that joins
late misses what was sent before it joined (ZeroMQ PUB semantics), so ``settle_s`` waits first.
"""
from __future__ import annotations

import time

import numpy as np

INSTALL = "pip install 'algosilicon-radio-lab[zmq]'  (or: pip install pyzmq)"


def _zmq():
    try:
        import zmq
    except ImportError as e:
        raise ImportError(f"ZeroMQ export needs pyzmq, which is not installed: {INSTALL}") from e
    return zmq


def publish(samples: np.ndarray, endpoint: str, chunk: int = 4096, settle_s: float = 0.2,
            linger_ms: int = 2000) -> int:
    """Bind a PUB socket at ``endpoint`` and send ``samples`` as cf32 messages of ``chunk``
    samples each, in order. Returns the number of bytes sent."""
    zmq = _zmq()
    x = np.ascontiguousarray(np.asarray(samples).ravel(), dtype="<c8")
    if chunk <= 0:
        raise ValueError(f"chunk must be positive, got {chunk}")
    ctx = zmq.Context.instance()
    sock = ctx.socket(zmq.PUB)
    sock.setsockopt(zmq.LINGER, linger_ms)
    try:
        sock.bind(endpoint)
        time.sleep(settle_s)
        sent = 0
        for a in range(0, x.size, chunk):
            part = x[a:a + chunk].tobytes()
            sock.send(part)
            sent += len(part)
        return sent
    finally:
        sock.close()
