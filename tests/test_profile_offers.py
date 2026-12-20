# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""What every live demo of the catalogue offers a visitor, whatever its application (the user, 2026-12-19: the wlansync
demo "as visual and as explorable as the Wi-Fi demo"): an analyzer view (spectrum, waterfall or persistence) on some
block with the analyzer's view knobs, named presets, and a Code listing or a stated reason on every block. Names no
block, no demo, no standard."""
import json
import re
import threading
import urllib.request
from pathlib import Path

import pytest

from radiolab.demos import catalogue
from radiolab.flow import analyzer
from radiolab.views.server import make_server

WEB = Path(__file__).resolve().parents[1] / "web"

DEMOS = [d["id"] for d in catalogue.DEMOS]


def _live(demo, tmp_path):
    return catalogue.profile(demo)(tmp_path, {"tx": {"packets": 2}})


@pytest.mark.parametrize("demo", DEMOS)
def test_an_analyzer_view_with_its_view_knobs(demo, tmp_path):
    live = _live(demo, tmp_path)
    drawn = {v for views in live.VIEWS.values() for v in views} & set(analyzer.VIEWS)
    assert drawn, f"{demo}: no block draws {', '.join(analyzer.VIEWS)}"
    knobs = live.knobs(live.session.backends[live.BACKEND_BLOCK]).get("views", [])
    shaped = {v for k in knobs for v in k.get("views", [])}
    assert drawn <= shaped, f"{demo}: no view knob shapes {sorted(drawn - shaped)}"
    assert {k["name"] for k in analyzer.knobs(analyzer.DEFAULTS)} <= {k["name"] for k in knobs}, demo


@pytest.mark.parametrize("demo", DEMOS)
def test_presets_offered_and_listed(demo, tmp_path):
    live = _live(demo, tmp_path)
    assert live.presets(), f"{demo}: no presets"
    status, body = live.chain_api("GET", "/api/chain/presets", {})
    assert status == 200 and body["presets"], f"{demo}: the page lists no preset"


@pytest.mark.parametrize("demo", DEMOS)
def test_every_block_has_code_or_says_why(demo, tmp_path):
    live = _live(demo, tmp_path)
    assert live.SOURCE, f"{demo}: the session header offers no Code"
    for b in live.session.graph.order():
        res = live.api("GET", "/api/source", {"block": [b.name]})
        assert res is not None, f"{demo}: /api/source is not served"
        status, body = res
        assert status == 200, f"{demo}: {b.name} has no Code ({body})"
        assert body.get("parts") or body.get("absent"), f"{demo}: {b.name}: an empty listing that says nothing"
        for p in body.get("parts", []):
            assert p["code"].strip() and p["file"] and p["start"] <= p["end"], f"{demo}: {b.name}: {p['name']}"


@pytest.mark.parametrize("demo", DEMOS)
def test_presets_reach_a_visitor_over_http(demo, tmp_path):
    """The server asks the profile's ``api`` alone: the presets' paths must answer there, not only in chain_api (at
    ece59b9 a profile with settings presets listed them to a direct call and 404'd the page's GET)."""
    live = _live(demo, tmp_path)
    srv = make_server(live.factory, "127.0.0.1", 0, control=live.control, api=live.api)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}/api/chain/presets"
        with urllib.request.urlopen(url, timeout=60) as r:
            listed = json.load(r)["presets"]
    finally:
        srv.shutdown()
        srv.server_close()
    assert [p["name"] for p in listed] == list(_names(live)), demo


def _names(live):
    return [p["name"] for p in live.chain_api("GET", "/api/chain/presets", {})[1]["presets"]]


def test_the_page_offers_presets_without_the_chain_editor():
    """The preset list lives in the chain editor's bar; a profile with no editor (chain_edit false) gets it in a bar
    of its own, outside the editor's, so its presets stay reachable."""
    page = (WEB / "index.html").read_text()
    bar = re.search(r'<div id="ge-bar".*?</div>', page, re.S).group(0)
    assert 'id="preset-bar"' in page and 'id="preset-bar"' not in bar
    assert re.search(r"ChainPresets\.standalone\(off\)", (WEB / "app.js").read_text())
    js = (WEB / "chain_presets.js").read_text()
    assert re.search(r'function standalone\(on\).*?#preset-bar', js, re.S)
    assert "r.chain" in (WEB / "chain_edit.js").read_text().split("async function applyPreset")[1].split("function reset")[0]
