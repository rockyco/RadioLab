# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""A new demo in one file: QPSK through noise, with a spectrum, a waterfall and a constellation.

    python examples/mini_demo.py --serve
"""
import argparse
import tempfile
from pathlib import Path

import numpy as np

from radiolab.core import Block, Frame, Graph, Port
from radiolab.core.session import Session
from radiolab.views.server import serve

RATE_HZ = 1e6


def source(frames, packets=8, symbols=1000):
    rng = np.random.default_rng(1)
    bits = rng.choice([-1, 1], (packets, 2, symbols))
    return [Frame(((i + 1j * q) / np.sqrt(2)).astype(np.complex64), {"packet": k}) for k, (i, q) in enumerate(bits)]


def noise(frames, snr_db=15.0):
    rng, sigma = np.random.default_rng(2), 10 ** (-snr_db / 20) / np.sqrt(2)
    return [Frame((f.data + sigma * (rng.standard_normal(f.data.size) + 1j * rng.standard_normal(f.data.size)))
                  .astype(np.complex64), dict(f.meta)) for f in frames]


def session(cache: Path) -> Session:
    g = Graph()
    g.add(Block("source", [], [Port("out", "c64", RATE_HZ)], {"math": source}))
    g.add(Block("noise", [Port("in", "c64", RATE_HZ)], [Port("out", "c64", RATE_HZ)], {"math": noise}))
    g.connect("source.out", "noise.in")
    s = Session(g, {}, cache, taps={"spectrum": "noise.out", "constellation": "noise.out"})   # view -> block.port
    s.record({"noise": {"snr_db": 15.0}})
    s.process()
    return s


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--serve", action="store_true", help="show it in the browser")
    ap.add_argument("--port", type=int, default=8095)
    a = ap.parse_args()
    s = session(Path(tempfile.mkdtemp(prefix="radiolab-mini-")))
    print(s.run["packets"], "packets; views:", sorted({v for v, _, _ in s.views()} - {"session"}))
    if a.serve:
        serve(lambda backend: s.views(), "127.0.0.1", a.port)
