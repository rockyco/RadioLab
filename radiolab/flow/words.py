# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The label pass: what a visitor reads names a block by its title and a knob by its label, never by its key, and a
stage's values read as labelled words ("CRC: ok"), never as ``key=value`` or a Python repr. A profile supplies its
labels: ``labels`` {key: label} and ``values`` {key: {raw value: words}}, with ``"*"`` for every key. An unlabelled
key reads as its words (``_`` a space); True/False/None as yes/no/none. Names no block, knob or demo."""
from __future__ import annotations

BASE = {True: "yes", False: "no", None: "none"}


NUMBERS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve")


def count(n: int) -> str:
    """A small count in words ("seven"), a larger one in digits."""
    return NUMBERS[n] if 0 <= n < len(NUMBERS) else str(n)


def knob_label(knobs: list[dict], name: str) -> str:
    """The label of knob ``name`` in a block's knob list (its words when it has none)."""
    return next((k.get("label") or phrase(name) for k in knobs or [] if k.get("name") == name), phrase(name))


def knob_value(knobs: list[dict], name: str, v) -> str:
    """The value of knob ``name`` as a visitor reads it: the knob's own label for that value (its ``labels``, e.g. a
    capture's title for its play), never its key; else ``value``."""
    k = next((k for k in knobs or [] if k.get("name") == name), {})
    said = k.get("labels") if isinstance(k.get("labels"), dict) else {}
    return str(said[v]) if isinstance(v, (str, int)) and not isinstance(v, bool) and v in said else value(v)


def phrase(key, labels: dict | None = None) -> str:
    key = str(key)
    return (labels or {}).get(key) or key.replace("_", " ")


def value(v, words: dict | None = None, labels: dict | None = None) -> str:
    """A value as a visitor reads it: the profile's words for it, else yes/no/none, a number in %g, a list joined,
    a mapping as its labelled values."""
    words = words or {}
    if isinstance(v, (bool, type(None))) or (isinstance(v, str) and v in words):
        return str(words.get(v, BASE.get(v, v)))
    if isinstance(v, float):
        return f"{v:g}"
    if isinstance(v, (list, tuple)):
        return ", ".join(value(x, words, labels) for x in v)
    if isinstance(v, dict):
        return "; ".join(f"{phrase(k, labels)} {value(x, words, labels)}" for k, x in v.items())
    return str(v)


def labelled(pairs, labels: dict | None = None, values: dict | None = None) -> list[list[str]]:
    """[[label, words], ...] for (key, value) pairs."""
    values = values or {}
    return [[phrase(k, labels), value(v, {**values.get("*", {}), **values.get(str(k), {})}, labels)] for k, v in pairs]


def glance(rows, width: int = 60, n: int = 2) -> str:
    """The first ``n`` labelled rows on one line: "label: words, label: words"."""
    return ", ".join(f"{a}: {b}" for a, b in list(rows)[:n])[:width]
