# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The in-process backend: a block's ``math`` callable run over the frames, in this process.

Every frame it returns is labelled ``basis="model"``: a number that came from a math model is
shown as a model, never as RTL or board output.
"""
from __future__ import annotations

from ..core.block import Block, Frame

NAME = "math"
BASIS = "model"


def run(block: Block, frames: list[Frame]) -> list[Frame]:
    """Run ``block``'s math callable over ``frames``; return its frames labelled ``model``."""
    return [Frame(f.data, {**f.meta, "basis": BASIS}) for f in block.process(NAME, frames)]
