# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Graph: a DAG of blocks joined output port -> input port.

Endpoints are written ``"block.port"``. ``connect`` refuses a dtype mismatch, an input
already driven, and any edge that would close a cycle; ``order`` is topological and
stable (ties keep the order blocks were added).
"""
from __future__ import annotations

from .block import Block


class Graph:
    def __init__(self) -> None:
        self._blocks: dict[str, Block] = {}
        self._edges: list[tuple[str, str, str, str]] = []  # (src blk, src port, dst blk, dst port)

    @property
    def blocks(self) -> list[Block]:
        return list(self._blocks.values())

    def add(self, block: Block) -> Block:
        if block.name in self._blocks:
            raise ValueError(f"graph already has a block named {block.name!r}")
        self._blocks[block.name] = block
        return block

    def connect(self, src: str, dst: str) -> None:
        sb, sp = self._split(src)
        db, dp = self._split(dst)
        out = self._block(sb).output(sp)
        inp = self._block(db).input(dp)
        if out.dtype != inp.dtype:
            raise TypeError(f"dtype mismatch: {src} is {out.dtype}, {dst} is {inp.dtype}")
        if any(e[2] == db and e[3] == dp for e in self._edges):
            raise ValueError(f"input {dst} is already connected")
        if sb == db or self._reaches(db, sb):
            raise ValueError(f"connecting {src} -> {dst} would close a cycle")
        self._edges.append((sb, sp, db, dp))

    def order(self) -> list[Block]:
        indeg = {n: 0 for n in self._blocks}
        for _, _, db, _ in self._edges:
            indeg[db] += 1
        ready = [n for n in self._blocks if indeg[n] == 0]
        out: list[Block] = []
        while ready:
            n = ready.pop(0)
            out.append(self._blocks[n])
            for sb, _, db, _ in self._edges:
                if sb == n:
                    indeg[db] -= 1
                    if indeg[db] == 0:
                        ready.append(db)
        if len(out) != len(self._blocks):  # unreachable while connect refuses cycles
            raise ValueError("graph has a cycle")
        return out

    def upstream(self, block: str, port: str) -> tuple[str, str] | None:
        """The (block, port) driving input ``block.port``, or None if unconnected."""
        for sb, sp, db, dp in self._edges:
            if db == block and dp == port:
                return sb, sp
        return None

    def to_json(self) -> dict:
        return {
            "blocks": [b.to_json() for b in self._blocks.values()],
            "edges": [{"src": f"{sb}.{sp}", "dst": f"{db}.{dp}"} for sb, sp, db, dp in self._edges],
        }

    def _block(self, name: str) -> Block:
        if name not in self._blocks:
            raise KeyError(f"graph has no block {name!r}")
        return self._blocks[name]

    @staticmethod
    def _split(endpoint: str) -> tuple[str, str]:
        block, sep, port = endpoint.partition(".")
        if not sep or not block or not port:
            raise ValueError(f"endpoint {endpoint!r} must be 'block.port'")
        return block, port

    def _reaches(self, start: str, goal: str) -> bool:
        seen, stack = set(), [start]
        while stack:
            n = stack.pop()
            if n == goal:
                return True
            if n in seen:
                continue
            seen.add(n)
            stack.extend(db for sb, _, db, _ in self._edges if sb == n)
        return False
