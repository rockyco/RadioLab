# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Knobs, application-neutral: a knob is a dict the page renders and the server validates.

    {"name", "label", "type": enum | int | float | bool | upload, "value", "unit",
     enum: "allowed", "disabled" {value: reason}; int/float: "min", "max", "step";
     upload: "accept", "max_bytes", "max_frames";
     "nearest" (an enum of recorded points: a number between them goes to the nearest one, and the answer says so);
     optional: "locked" (greyed, with the reason), "note", "default", "stage" (with "stage_label", the
     stage's name a visitor reads), "what", "enable" {off, on}, "views" (a view setting:
     the views it shapes; a block lists only the settings of the views it draws),
     "blocks" (a view setting: the only blocks whose list shows it, when two draw the same view),
     "effect_when" {"<block>/<knob>": value}: the settings under which its effect shows (the UI sweep sets them first);
     "memory" (an average a view setting's views keep, in packets): "count" (the value is the packets averaged) or
     "forgetting" (the value is the weight on the past: about 1 / (1 - value) packets); the UI sweep waits it out;
     the core adds "loop": true to the knob the loop moves by itself each run (``Live.LOOP_PARAM``)}

``validate`` coerces a browser's value to the knob's type or raises ValueError naming the refusal. The board texts
are the reasons a profile's TX and channel knobs are greyed under a board backend.
"""
from __future__ import annotations

import math

RECORDED = "recorded run: the board replays what it captured"
LIVE_BOARD = "live board: the PS sends its own fixed TX pass over the air; this setting does not reach it"
LIVE_BOARD_BUILD = "live board: the board's RTL build fixes this setting"


def _enum(name, label, allowed, value, disabled=None, unit=""):
    return {"name": name, "label": label, "type": "enum", "allowed": list(allowed), "value": value, "unit": unit,
            "disabled": dict(disabled or {})}


def _num(name, label, kind, lo, hi, step, value, unit=""):
    return {"name": name, "label": label, "type": kind, "min": lo, "max": hi, "step": step, "value": value,
            "unit": unit}



def _same_number(a, value) -> bool:
    """A numeric choice matches the browser's text of it: a <select> sends String(200.0) = "200"."""
    if isinstance(a, bool) or not isinstance(a, (int, float)):
        return False
    try:
        return float(value) == float(a)
    except (TypeError, ValueError):
        return False


def nearest(k: dict, value):
    """The offered choice nearest to a number that is not among them (a recorded sweep's knob, ``nearest``), or None."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    offered = [a for a in k["allowed"] if not k["disabled"].get(a)]
    return min(offered, key=lambda a: abs(a - v)) if offered and math.isfinite(v) else None


def moved(knobs: list[dict], param: str, asked, value) -> str | None:
    """What the answer says where ``asked`` was moved to the recorded point ``value``; None where it stands."""
    k = next(k for k in knobs if k["name"] == param)
    if not k.get("nearest") or _same_number(value, asked):
        return None
    unit = f" {k['unit']}" if k.get("unit") else ""
    return f"{asked}{unit} was not recorded; {value}{unit} is the nearest that was"


def validate(knobs: list[dict], param: str, value):
    """``value`` coerced to the knob's type, or ValueError: unknown knob, locked, out of range, not allowed."""
    k = next((k for k in knobs if k["name"] == param), None)
    if k is None:
        raise ValueError(f"no knob {param!r} (knobs: {[k['name'] for k in knobs]})")
    if k.get("locked"):
        raise ValueError(f"{k['label']} is greyed: {k['locked']}")
    if k["type"] == "upload":
        return value                       # checked whole by the profile's upload
    if k["type"] == "enum":
        value = k.get("aliases", {}).get(str(value), value)     # an earlier name of a choice, as saved before
        match = next((a for a in k["allowed"] if str(a) == str(value) or a == value or _same_number(a, value)), None)
        if match is None and k.get("nearest"):
            match = nearest(k, value)
        if match is None:
            raise ValueError(f"{k['label']} must be one of {k['allowed']}, got {value!r}")
        reason = k["disabled"].get(match)
        if reason:
            raise ValueError(f"{k['label']} {match} is greyed: {reason}")
        return match
    if k["type"] == "bool":
        b = {"true": True, "false": False, "1": True, "0": False}.get(str(value).strip().lower())
        if b is None:
            raise ValueError(f"{k['label']} must be on or off (true/false), got {value!r}")
        return b
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{k['label']} must be a number, got {value!r}") from None
    if k["type"] == "int":
        if v != int(v):
            raise ValueError(f"{k['label']} must be an integer, got {value!r}")
        v = int(v)
    if not k["min"] <= v <= k["max"]:
        raise ValueError(f"{k['label']} {v} {k['unit']} is out of range [{k['min']}, {k['max']}]".replace("  ", " "))
    return v

