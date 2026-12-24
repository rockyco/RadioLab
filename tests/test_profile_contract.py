# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The glance contract (radiolab.flow.live) held for every demo of the catalogue, on its default chain and each vetted
preset: every block lists a view, its glance (the first) streams a message, and every stage of a block that opens
shows a mini or says why this run does not use it. Names no block, no demo, no standard."""
import pytest

from radiolab.demos import catalogue
from radiolab.flow import live as flow

PACKETS = 3


def _live(demo, preset, tmp_path):
    live = catalogue.profile(demo)(tmp_path, {"tx": {"packets": PACKETS}})
    if preset is not None:
        live.apply_preset(preset)
    return live


def _presets(demo, tmp_path):
    return sorted(_live(demo, None, tmp_path).presets())


@pytest.mark.parametrize("demo", [d["id"] for d in catalogue.DEMOS])
def test_every_block_shows_a_glance_and_every_stage_a_mini(demo, tmp_path):
    for k, preset in enumerate([None] + _presets(demo, tmp_path / "p")):
        live = _live(demo, preset, tmp_path / str(k))
        backend = live.session.backends[live.BACKEND_BLOCK]
        msgs = list(live.factory(backend))
        blocks = msgs[0][1]["graph"]["blocks"]
        assert not flow.glance_faults(blocks), preset
        seen = {(h.get("block"), view) for view, h, _ in msgs[1:]}
        for b in blocks:
            assert (b["name"], b["views"][0]) in seen, f"{preset}: {b['name']} streams no {b['views'][0]}"
        for name in live.INSIDES:
            if not live.present(name):
                continue
            stages = [n["id"] for n in live.api("GET", f"/api/{name}/graph", {})[1]["nodes"]]
            minis = live.api("GET", f"/api/{name}/minis", {"packet": ["0"]})[1]["minis"]
            for s in stages:
                m = minis.get(s) or {}
                assert m.get("unused") or (m.get("kind") and m.get("kind") != "text" or m.get("t")), \
                    f"{preset}: {name}/{s} shows {m!r}"


@pytest.mark.parametrize("demo", [d["id"] for d in catalogue.DEMOS])
def test_no_run_computed_here_is_called_live(demo, tmp_path):
    """"live" is a board session followed as it runs. A run computed first and then played says "computed"."""
    live = _live(demo, None, tmp_path)
    for backend in [b for b in live.backends() if b != "board"]:
        assert live.session_header(backend)["stream"] in ("computed", "replay", "model replay"), backend
    live.board, live.board_live = None, lambda: iter(())
    assert live.stream_word("board") == "live"
    live.board, live.board_live = lambda: iter(()), None
    assert live.stream_word("board") == "replay"


def test_a_profile_without_a_glance_is_refused_by_name(tmp_path):
    demo = catalogue.DEMOS[0]["id"]
    live = _live(demo, None, tmp_path)
    name = live.session.graph.order()[0].name
    live.block_views = lambda n, backend: [] if n == name else type(live).block_views(live, n, backend)
    with pytest.raises(flow.GlanceMissing, match=repr(name)):
        live.session_header(live.session.backends[live.BACKEND_BLOCK])
