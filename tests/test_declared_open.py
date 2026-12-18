# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The declared chain as the open edition carries it: the wlansync declaration and its recorded plays (data/wlansync),
with no capture reader. Where the tree holds no data/wlansync (the lab tree, whose copies are export evidence) the
recording tests skip; the no-reader test runs in both."""
import gzip
import hashlib
import json
from pathlib import Path

import pytest

from radiolab.flow import declared as D
from radiolab.flow import live as flow

DATA = Path(__file__).resolve().parents[1] / "data/wlansync"
needs_data = pytest.mark.skipif(not (DATA / "manifest.json").is_file(), reason="data/wlansync is not in this tree")


def _example() -> dict:
    spec = Path(__file__).resolve().parents[1] / "docs/radiolab-chain-1-declared.json"
    if (DATA / "chain.public.json").is_file():
        return json.loads((DATA / "chain.public.json").read_text())
    if spec.is_file():
        return json.loads(spec.read_text())["example"]
    pytest.skip("no declaration in this tree")


def test_with_no_reader_every_note_says_so_and_opening_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(D.Declared, "READER", None)
    decl = _example()
    assert D.declaration_faults(decl) == []
    live = D.Declared(tmp_path, decl)
    blocks = live.session_header("math")["graph"]["blocks"]
    assert blocks and all(b["note"].startswith(f"{D.NO_CAPTURE}: {D.NO_READER}") for b in blocks)
    assert not flow.glance_faults(blocks)
    with pytest.raises(NotImplementedError, match=D.NO_READER):
        live.open_capture(tmp_path)
    assert live.capture is None


@needs_data
def test_each_recording_is_the_manifests_and_a_labelled_model_replay():
    manifest = json.loads((DATA / "manifest.json").read_text())
    assert manifest["label"] == "model replay (recorded)" and manifest["board"] is None
    assert len(manifest["streams"]) == 5
    public = {p["id"] for p in json.loads((DATA / "chain.public.json").read_text())["points"] if p.get("public")}
    assert public == set(manifest["public_points"])
    for play, s in manifest["streams"].items():
        raw = (DATA / s["file"]).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == s["sha256"], play
        rec = json.loads(gzip.decompress(raw))
        assert rec["play"] == play and rec["label"] == manifest["label"] and rec["basis"] == "model"
        assert len(rec["packets"]) == len(rec["session"]) == s["packets"]
        assert sum(len(f) for f in rec["packets"]) == s["messages"]
        hidden = set(manifest["hidden_blocks"])
        assert not any(h.get("block") in hidden for f in rec["packets"] for h, _ in f), play
