# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""What the receiver's RTL made of the pass's frames: simulated in advance, kept in one file, shown only for the very same samples.

The file holds one entry a frame of the pass at its first settings: the settings, a digest of the frame's samples, each
codeword's state, rounds and bytes, and the start, frequency and arrival the RTL measured. ``overlay`` puts them in the place
of the model's; a frame whose settings or samples differ has no RTL result, and the page says so.
"""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

import numpy as np

STORED = Path(__file__).resolve().parents[2] / "vectors" / "starlink" / "rtl_frames.json"
VIEWS = {("find", "estimates"), ("follow", "estimates"), ("headers", "segments"), ("headers", "estimates"), ("words", "segments"), ("words", "profile"), ("words", "estimates"),
         ("shown", "media"), ("shown", "estimates"), ("arrival", "timeline"), ("arrival", "estimates")}      # drawn from the RTL's results; every other view stays the model's
OTHER_SETTINGS = "no RTL result at these settings: the RTL was simulated in advance, for the preset \"a pass overhead\" only. Choose that preset, or choose math"
OTHER_SAMPLES = "no RTL result drawn: the RTL was simulated on other samples than this page's"


def stored(path: Path | None = None) -> dict | None:
    """{moment: entry} and the codewords' bytes by name; None where the file is not there."""
    path = path or STORED
    if not path.exists():
        return None
    d = json.loads(path.read_text())
    return {"scale": d["scale"], "data": {k: base64.b64decode(v) for k, v in d["data"].items()}, "frames": {f["at"]: f for f in d["frames"]}}


def digest(y, scale: float) -> str:
    y = np.asarray(y, np.complex64)
    q = np.round(np.stack([y.real, y.imag], -1) * scale).clip(-32768, 32767).astype("<i2")
    return hashlib.sha256(q.tobytes()).hexdigest()


def look_up(kept: dict, sky: dict, y) -> tuple[dict | None, str | None]:
    """(the frame's entry, None), or (None, why there is none)."""
    entry = kept["frames"].get(sky["at"])
    if entry is None or entry["sky"] != sky:
        return None, OTHER_SETTINGS
    return (entry, None) if entry["digest"] == digest(y, kept["scale"]) else (None, OTHER_SAMPLES)


def overlay(kept: dict, entry: dict, received: dict) -> dict:
    """The model's result of the same frame with everything the RTL measured or decoded in its place."""
    words = [{"ok": bool(ok), "rounds": rounds, "open": None, "data": kept["data"][name] if ok else b""} for ok, rounds, name, _ in entry["words"]]
    held = bool(words) and not entry["stops"]              # the RTL places data only after both header checks hold
    frame = {**received["frame"], "headers": [held, held], "found": entry["start"] is not None, "coarse_hz": entry.get("coarse_hz"), "fine_hz": entry.get("fine_hz"),
             "final_hz": entry.get("fine_hz"), "arrival": entry["arrival"], "by": "RTL"}
    return {**received, "frame": frame, "words": words}
