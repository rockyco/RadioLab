# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The block registry, application-neutral: the kinds of block a chain file may name.

A kind is what a palette shows and what a chain's block is made from: a name and a title, its typed ports (dtype,
rate), its params with their defaults, the knobs a chain may set (each with its range), its views, whether it opens
into a stage graph (its inside), and a factory ``make(name, params) -> Block``. A profile registers its kinds in a
``Registry``; ``radiolab.flow.chain`` checks a chain file against it and builds the graph.

A knob here is ``{"name", "type": "int" | "float" | "enum", "min", "max"}`` (numbers) or ``{"name", "type": "enum",
"allowed": [...]}``; a param a chain sets must be one of its kind's knobs and inside the knob's range.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Callable

from ..core import Block, Port


@dataclass(frozen=True)
class Kind:
    name: str
    title: str
    inputs: tuple[Port, ...]
    outputs: tuple[Port, ...]
    make: Callable[[str, dict], Block]          # (block name, its params: the defaults with the chain's on top)
    params: dict = field(default_factory=dict)  # every param the block is made with, at its default
    knobs: tuple[dict, ...] = ()                # the params a chain may set, each with its range
    views: tuple[str, ...] = ()
    inside: bool = False
    note: str = ""
    declares: dict = field(default_factory=dict)  # check (a): {passthrough|reproduces: {of: X}} (radiolab.flow.copies)

    def knob(self, param: str) -> dict | None:
        return next((k for k in self.knobs if k["name"] == param), None)

    def block(self, name: str, params: dict | None = None) -> Block:
        return self.make(name, {**copy.deepcopy(self.params), **(params or {})})

    def to_json(self) -> dict:
        return {"name": self.name, "title": self.title, "inputs": [p.to_json() for p in self.inputs],
                "outputs": [p.to_json() for p in self.outputs], "params": copy.deepcopy(self.params),
                "knobs": [dict(k) for k in self.knobs], "views": list(self.views), "inside": self.inside,
                "note": self.note}


def out_of_range(knob: dict, value) -> str | None:
    """Why ``value`` is outside ``knob``'s range, or None when it is inside."""
    if knob["type"] == "enum" or "allowed" in knob:
        return None if value in knob["allowed"] else f"not one of {list(knob['allowed'])}"
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return f"not a number ({type(value).__name__})"
    if knob["type"] == "int" and not float(value).is_integer():
        return "not an integer"
    if not knob["min"] <= value <= knob["max"]:
        return f"outside [{knob['min']}, {knob['max']}]"
    return None


class Registry:
    def __init__(self, kinds: list[Kind] | None = None) -> None:
        self._kinds: dict[str, Kind] = {}
        for k in kinds or []:
            self.register(k)

    def register(self, kind: Kind) -> Kind:
        if kind.name in self._kinds:
            raise ValueError(f"kind {kind.name!r} is already registered")
        for k in kind.knobs:
            if k["name"] not in kind.params:
                raise ValueError(f"kind {kind.name!r}: knob {k['name']!r} is not one of its params")
        self._kinds[kind.name] = kind
        return kind

    def get(self, name: str) -> Kind | None:
        return self._kinds.get(name)

    def __contains__(self, name: str) -> bool:
        return name in self._kinds

    @property
    def kinds(self) -> list[Kind]:
        return list(self._kinds.values())

    def to_json(self) -> list[dict]:
        return [k.to_json() for k in self._kinds.values()]
