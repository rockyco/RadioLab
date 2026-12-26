# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The satellite downlink page without the signal and receiver models, as a clone runs it: the pass and the picture are
drawn, every other block says what is missing, and no backend is offered that has nothing to show."""
import json

import pytest

from radiolab.demos import starlink as D, starlink_public as P, starlink_views as V
from radiolab.models import starlink as SAT
from radiolab.views.visitors import Visitors

DRAWN = {"picture", "sky"}


@pytest.fixture
def live(tmp_path, monkeypatch):
    """The page where no model is found: a directory named explicitly is the one place looked in, and this one is empty."""
    monkeypatch.setenv(SAT.ENV, str(tmp_path))
    assert SAT.link() is None
    return D.Starlink(tmp_path)


def test_every_block_without_a_model_says_so_and_the_others_are_drawn(live):
    heads = [h for _, h, _ in list(live.factory("math"))[1:]]
    said = {b: {h.get("withheld") for h in heads if h["block"] == b} for b in live.TITLES}
    assert {b for b, s in said.items() if s == {SAT.ABSENT}} == set(live.TITLES) - DRAWN
    assert all(any(h["block"] == b and not h.get("withheld") for h in heads) for b in DRAWN)


def test_the_page_offers_no_rtl_and_its_first_line_says_what_is_missing(live):
    hdr = live.session_header("math")
    assert live.extra_backends() == [] and SAT.ABSENT in hdr["label"]
    assert "not affiliated with SpaceX" in hdr["label"] and "radiolab.algosilicon.com/starlink" in hdr["label"]


def test_no_preset_promises_a_signal_or_a_picture_received(live):
    presets = live.presets()
    assert set(presets) == {"overhead", "low_orbit"}
    assert not any(w in json.dumps(presets) for w in ("picture", "noise", "codeword"))


def test_every_setting_can_be_changed_without_the_models(live):
    for param, value in (("at", 40), ("altitude_km", 340), ("snr_db", 4.0), ("clock_ppm", 80), ("on", False)):
        assert live.control({"cmd": "set", "block": "sky", "param": param, "value": value})["state"] != "refused", param
    assert list(live.factory("math"))


def test_the_public_server_mounts_no_page_without_the_models(tmp_path, monkeypatch):
    monkeypatch.setenv(SAT.ENV, str(tmp_path))
    assert P.mount(tmp_path, Visitors(lambda vid: None)) == {}


def test_the_pass_overhead_and_on_both_sides_of_it():
    top = SAT.pass_at(550, 0)
    assert top["elevation"] == pytest.approx(90) and top["range_m"] == pytest.approx(550e3)
    assert top["doppler_hz"] == pytest.approx(0, abs=1e-6) and top["loss_db"] == pytest.approx(0, abs=1e-9)
    before, after = SAT.pass_at(550, -60), SAT.pass_at(550, 60)
    assert before["doppler_hz"] == pytest.approx(-after["doppler_hz"]) and before["doppler_hz"] > 0
    assert before["range_m"] == pytest.approx(after["range_m"]) and before["loss_db"] > 0


def test_the_pieces_are_the_picture_and_its_source_is_stated():
    pieces, data = D.frame_data(D.PICTURE.read_bytes())
    assert b"".join(pieces) == D.PICTURE.read_bytes() and len(data) == D.WORD * D.WORDS
    words = [{"ok": i != 3, "data": data[i * D.WORD:(i + 1) * D.WORD]} for i in range(D.WORDS)]
    assert [i for i, p in enumerate(V.pieces_of(words, len(pieces))) if p is None] == [3]
    source = json.loads((D.PICTURE.parent / "SOURCE.json").read_text())
    assert "Public domain" in source["terms"] and D.PICTURE.name in source["copies"]


def test_every_block_has_code_to_open(live):
    for b in live.TITLES:
        status, body = live.api("GET", "/api/source", {"block": [b]})
        assert status == 200 and all(p["code"].strip() for p in body["parts"])
