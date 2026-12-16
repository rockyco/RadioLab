# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The built-in source media (vectors/media, made by tests/make_media.py): a clip a viewer can see advance."""
import hashlib
import json
from pathlib import Path

MEDIA = Path(__file__).resolve().parent.parent / "vectors" / "media"


def test_every_clip_frame_is_distinct():
    """No two frames of a built-in clip are the same bytes (a repeated frame reads on screen as a stall), and no
    frame repeats a still image."""
    index = json.loads((MEDIA / "index.json").read_text())
    stills = {hashlib.sha256((MEDIA / f).read_bytes()).hexdigest()
              for e in index["image"].values() for f in e["files"]}
    assert index["video"], "no built-in clip to check"
    for name, e in index["video"].items():
        digests = [hashlib.sha256((MEDIA / f).read_bytes()).hexdigest() for f in e["files"]]
        assert len(digests) > 1, name
        same = [(a, b) for i, a in enumerate(e["files"]) for j, b in enumerate(e["files"])
                if i < j and digests[i] == digests[j]]
        assert not same, f"{name}: identical frames {same}"
        assert not stills & set(digests), f"{name}: a frame repeats a still image"
        assert e["bytes"] == sum((MEDIA / f).stat().st_size for f in e["files"]), f"{name}: index bytes stale"
