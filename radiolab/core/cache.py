# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The content-hash cache of block outputs.

A key is sha256 over the input frames (dtype, shape, data bytes, canonical JSON meta, in order),
the block name, the backend and the block's params as canonical JSON. An entry holds the output
frames and the perf_counter seconds the block took when it ran. Writes are atomic (tmp + rename).
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from pathlib import Path

import numpy as np

from .block import Frame


def plain(v):
    """``json.dumps`` default: numpy scalars and arrays, bytes as hex."""
    if isinstance(v, np.generic):
        return v.item()
    if isinstance(v, np.ndarray):
        return v.tolist()
    if isinstance(v, (bytes, bytearray)):
        return bytes(v).hex()
    raise TypeError(f"{type(v).__name__} is not JSON-serialisable")


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=plain)


class BlockCache:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    @staticmethod
    def key(block: str, backend: str, params: dict, frames: list[Frame]) -> str:
        h = hashlib.sha256()
        for f in frames:
            d = np.ascontiguousarray(f.data)
            h.update(f"{d.dtype.str}{d.shape}".encode())
            h.update(d.tobytes())
            h.update(canonical(f.meta).encode())
        h.update(canonical({"block": block, "backend": backend, "params": params}).encode())
        return h.hexdigest()

    def _path(self, key: str) -> Path:
        return self.root / f"{key}.npz"

    def store(self, key: str, out: list[Frame], wall_s: float) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        head = canonical({"wall_s": wall_s, "meta": [f.meta for f in out]})
        tmp = path.with_name(f"{path.stem}.{os.getpid()}.{threading.get_ident()}.tmp")   # one per writer: a run computed
        # ahead in a thread may store the same key as the stream's own run
        with open(tmp, "wb") as fh:
            np.savez(fh, head=np.array(head), **{f"d{i}": np.asarray(f.data) for i, f in enumerate(out)})
        tmp.replace(path)

    def load(self, key: str) -> tuple[list[Frame], float] | None:
        path = self._path(key)
        if not path.exists():
            return None
        with np.load(path, allow_pickle=False) as z:
            head = json.loads(str(z["head"]))
            out = [Frame(z[f"d{i}"], m) for i, m in enumerate(head["meta"])]
        return out, float(head["wall_s"])
