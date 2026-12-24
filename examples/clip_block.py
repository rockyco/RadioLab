# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""A new block in the Wi-Fi link, with no change to RadioLab itself: an amplifier that clips.

    python examples/clip_block.py --serve --chain examples/wifi_clip.json
"""
import sys

import numpy as np

from radiolab.core import Block, Frame, Port
from radiolab.demos import wifi, wifi_blocks
from radiolab.flow.registry import Kind


def clip(frames, backoff_db=3.0):
    """Limit |x| to ``backoff_db`` above the packet's rms (its idle samples left out)."""
    out = []
    for f in frames:
        size = np.abs(f.data)
        top = np.sqrt(np.mean(size[size > 0] ** 2)) * 10 ** (backoff_db / 20)
        y = f.data * np.minimum(1, top / np.maximum(size, 1e-12))
        out.append(Frame(y.astype(np.complex64), dict(f.meta)))
    return out


IN, OUT = Port("in", "c64", wifi.RATE_HZ), Port("out", "c64", wifi.RATE_HZ)
wifi_blocks.REGISTRY.register(Kind(
    name="clip", title="Clipping amplifier", inputs=(IN,), outputs=(OUT,),
    make=lambda name, params: Block(name, [IN], [OUT], {"math": clip}, params),
    params={"backoff_db": 3.0},
    knobs=({"name": "backoff_db", "type": "float", "min": 0.0, "max": 12.0},),
    note="limits the amplitude to the backoff above its rms"))

if __name__ == "__main__":
    raise SystemExit(wifi.main(sys.argv[1:]))
