# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Port, Frame and Block: the unit a flowgraph is built from.

A block declares its ports and, per backend ("math", "rtl", "board"), one callable
``fn(frames, **params) -> list[Frame]``. A block has only the backends it declares.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import numpy as np

# c64: complex samples; i16x2: fixed-point I/Q words; u8: bytes; f32: reals; llr8: soft bits; rec: a record or event
# stream (markers and their fields; a rec port may name its fields, and an edge's two ends then name the same).
DTYPES = frozenset({"c64", "i16x2", "u8", "f32", "llr8", "rec"})


@dataclass(frozen=True)
class Port:
    name: str
    dtype: str
    rate_hz: float | None = None
    label: str = ""              # what a visitor reads on the port's tag (its name when empty)
    fields: tuple = ()           # a rec port's field names (empty: not named)

    def __post_init__(self) -> None:
        if self.dtype not in DTYPES:
            raise ValueError(f"port {self.name!r}: dtype {self.dtype!r} not in {sorted(DTYPES)}")
        if self.fields and self.dtype != "rec":
            raise ValueError(f"port {self.name!r}: fields name a rec port's record, not a {self.dtype} port's")

    def to_json(self) -> dict:
        return {"name": self.name, "dtype": self.dtype, "rate_hz": self.rate_hz, **({"label": self.label} if self.label else {}),
                **({"fields": list(self.fields)} if self.fields else {})}


@dataclass
class Frame:
    """One unit of data on an edge. ``meta`` carries packet, sample_start, sample_count,
    cfg and basis ("model" | "RTL" | "board")."""

    data: np.ndarray
    meta: dict = field(default_factory=dict)


class Block:
    def __init__(self, name: str, inputs: list[Port], outputs: list[Port],
                 backends: dict[str, Callable], params: dict | None = None) -> None:
        if not name or "." in name:
            raise ValueError(f"block name {name!r} must be non-empty and contain no '.'")
        for ports in (inputs, outputs):
            names = [p.name for p in ports]
            if len(set(names)) != len(names):
                raise ValueError(f"block {name!r}: duplicate port names {names}")
        if not backends:
            raise ValueError(f"block {name!r}: at least one backend is required")
        self.name = name
        self.inputs = list(inputs)
        self.outputs = list(outputs)
        self.backends = dict(backends)
        self.params = dict(params or {})

    def input(self, port: str) -> Port:
        return _find(self, self.inputs, port, "input")

    def output(self, port: str) -> Port:
        return _find(self, self.outputs, port, "output")

    def process(self, backend: str, frames: list[Frame]) -> list[Frame]:
        if backend not in self.backends:
            raise KeyError(f"block {self.name!r} has no backend {backend!r} "
                           f"(has {sorted(self.backends)})")
        out = self.backends[backend](frames, **self.params)
        if not isinstance(out, list) or not all(isinstance(f, Frame) for f in out):
            raise TypeError(f"block {self.name!r} backend {backend!r} must return list[Frame]")
        return out

    def to_json(self) -> dict:
        return {
            "name": self.name,
            "inputs": [p.to_json() for p in self.inputs],
            "outputs": [p.to_json() for p in self.outputs],
            "backends": sorted(self.backends),
            "params": self.params,
        }

    def __repr__(self) -> str:
        return f"Block({self.name!r}, backends={sorted(self.backends)})"


def _find(block: Block, ports: list[Port], name: str, kind: str) -> Port:
    for p in ports:
        if p.name == name:
            return p
    raise KeyError(f"block {block.name!r} has no {kind} port {name!r}")
