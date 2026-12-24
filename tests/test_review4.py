# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Review 4 (a): a verdicts-only backend draws a stated glance, never an empty grid, and the packet grid's count is
the session header's own (the run's rows, the set its label counts) under every backend."""
import re
from pathlib import Path

import pytest

from radiolab.demos import wifi_public as P
from radiolab.views import protocol
from test_wifi_public import gallery  # noqa: F401  (the fixture)


def _messages(app, backend):
    out = []
    for m in app.factory(backend):
        h = protocol.decode(m)[0] if isinstance(m, bytes) else {**m[1], "view": m[0]}
        out.append(h)
    return out


@pytest.mark.parametrize("backend", ["math", "rtl"])
def test_no_empty_grid_glance_and_the_grid_count_is_the_headers(tmp_path, gallery, backend):  # noqa: F811
    app = P.PublicApp(tmp_path, gallery, None)
    try:
        msgs = _messages(app, backend)
        header, rows = msgs[0], [h for h in msgs if h["view"] == "packets"]
        tiles = [h["tile"] for h in msgs if h["view"] == "tiles"]
        assert tiles and any(t["status"] != "unavailable" for t in tiles), "an empty grid glance"
        assert header["tally"]["packets"] == len(rows) == 12
        label = re.search(r"(\d+)/(\d+) packets equal", header.get("label") or "")
        if label:                                    # the header's own count is the grid's
            assert int(label.group(2)) == header["tally"]["packets"]
            assert int(label.group(1)) == header["tally"]["counts"].get("equal", 0)
    finally:
        app.close()


def test_a_board_header_claims_no_run_count(tmp_path, gallery):  # noqa: F811
    """A board stream's rows arrive as the board sends them: its header carries no run tally, so the page counts the
    rows played "so far" (web/app.js tally) and no two counts disagree."""
    from test_review_fixes import _board_app
    app = _board_app(tmp_path, gallery)
    try:
        hs = [h for h in _messages(app, "board") if h["view"] == "session"]
        assert hs and all("tally" not in h for h in hs)
    finally:
        app.close()


# -- review 4 (c): the public tier shows none of the request glue, and says everything in plain words ------------------

def test_the_public_code_view_shows_no_request_glue(tmp_path, gallery):  # noqa: F811
    """Hosted, no listing has a part named in the declared glue list or whose code names one; the private tier lists
    the glue whole (the tx block runs ``tx_requests``)."""
    from radiolab.demos.wifi_source import PUBLIC_HIDES
    from radiolab.views.curate import names
    (tmp_path / "p").mkdir(), (tmp_path / "l").mkdir()
    pub, own = P.PublicApp(tmp_path / "p", gallery, None), P.PublicApp(tmp_path / "l", gallery, None, local=True)
    try:
        for b in pub.live.graph.order():
            code, out = pub.api("GET", "/api/source", {"block": [b.name]})
            assert code == 200 and out["parts"], b.name
            for p in out["parts"]:
                assert p["name"] not in PUBLIC_HIDES and not names(p["code"], PUBLIC_HIDES), (b.name, p["name"])
        private = own.api("GET", "/api/source", {"block": ["tx"]})[1]
        assert "tx_requests" in [p["name"].rsplit(".", 1)[-1] for p in private["parts"]]
    finally:
        pub.close(); own.close()


def test_a_preset_note_is_the_servers_and_the_public_tier_says_none(tmp_path, gallery):  # noqa: F811
    (tmp_path / "p").mkdir(), (tmp_path / "l").mkdir()
    pub, own = P.PublicApp(tmp_path / "p", gallery, None), P.PublicApp(tmp_path / "l", gallery, None, local=True)
    try:
        name = next(iter(pub.live.presets()))
        a, b = pub.live.apply_preset(name), own.live.apply_preset(name)
        assert a[0] == b[0] == 200 and a[1]["vetted"] == b[1]["vetted"]
        assert "note" not in a[1]
        assert ("note" in b[1]) == (b[1]["vetted"] is False)
        js = (Path(__file__).resolve().parents[1] / "web/chain_presets.js").read_text()
        assert "not the vetted run" not in js and "r.note" in js        # the page says the server's note, or nothing
    finally:
        pub.close(); own.close()


def test_the_public_release_panel_is_version_date_and_plain_words():
    import json as _json
    from radiolab import release
    s, r = release.Page(public=True).api("GET", "/api/release")
    assert s == 200 and set(r) == {"version", "date", "changes", "updates"} and r["changes"]
    assert r["changes"] == release.current()["plain"]
    text = _json.dumps(r)
    assert "radiolab" not in text and "python -m" not in text and "mac_2" not in text
    s, full = release.Page().api("GET", "/api/release")         # the private tier: the release as written
    assert full["title"] and full["changes"] == release.current()["changes"]
    release.checked(release.load())                              # the plain list is a valid key


def test_the_page_words_name_no_private_evaluation_and_no_block_key():
    """The RX-PHY note says the internal stages are shown in a private evaluation (no lease, no trace) on every tier,
    and an inserted block is named by its title between its ports, never by its key (``inserted mac_2``)."""
    import ui_audit_words as U
    web = Path(__file__).resolve().parents[1] / "web"
    note = re.search(r'<p class="caption">The receiver\'s processing stages.*?</p>', (web / "index.html").read_text(), re.S)
    note = re.sub(r"<[^>]+>", " ", note.group(0))
    assert not U.PRIVATE.findall(note) and "shown in a private evaluation" in note
    ge = (web / "graph_edit.js").read_text()
    assert "inserted ${name}" not in ge and "added ${f[0].title" in ge


# -- review 4 (d): the last public-audit words: no CAPS in the plain release, no module path, no lease line -----------

def test_the_plain_release_words_spell_out_every_acronym_a_visitor_is_not_given():
    import ui_audit_words as U
    from radiolab import release
    caps = [m for t in release.current()["plain"] for m in U.CAPS.findall(t) if m not in U.ACRONYMS]
    assert not caps, caps


def test_the_public_code_view_names_no_module_path(tmp_path, gallery):  # noqa: F811
    """Hosted, no listing (a block's or a stage's) carries a dotted module path or a path of the package; the private
    tier serves the code as written."""
    import ui_audit_words as U
    from radiolab.demos import wifi_source as S
    from radiolab.views import curate
    (tmp_path / "p").mkdir()
    pub = P.PublicApp(tmp_path / "p", gallery, None)
    try:
        listings = [curate.public(x, S.PUBLIC_HIDES) for x in S.every_listing(pub.live)]
        listings += [pub.api("GET", "/api/source", {"block": [b.name]})[1] for b in pub.live.graph.order()]
        found = [(x.get("title"), m) for x in listings for p in x["parts"] for m in U.MODULE.findall(p["code"])]
        assert not found, found
        raw = [p["code"] for x in S.every_listing(pub.live) for p in x["parts"]]
        assert any(U.MODULE.search(c) for c in raw)        # the private listing is unchanged: the path is there
    finally:
        pub.close()


def test_the_public_stage_graph_offers_no_trace_so_the_page_shows_no_lease(tmp_path, gallery):  # noqa: F811
    (tmp_path / "p").mkdir(), (tmp_path / "l").mkdir()
    pub, own = P.PublicApp(tmp_path / "p", gallery, None), P.PublicApp(tmp_path / "l", gallery, None, local=True)
    try:
        assert pub.api("GET", "/api/rx/graph", {})[1]["traces"] is False
        assert own.api("GET", "/api/rx/graph", {})[1].get("traces") is not False
        js = (Path(__file__).resolve().parents[1] / "web/inside.js").read_text()
        assert 'traces = g.traces !== false' in js and '$("#in-lease").hidden = !traces' in js
    finally:
        pub.close(); own.close()


def test_mac_rx_counts_the_runs_packets_as_the_grid_does():
    """Review 5 (finding 4): on a replay that loops, the MAC RX tiles caption counted every loop's tiles ("72 packets
    so far") while Compare's grid said the run's 12. The caption counts the current run's tiles, out of the header's
    run tally: the two never state different sizes of one run. Runs web/app.js addTile and web/draw.js tileCount
    under node."""
    import json, shutil, subprocess
    web = Path(__file__).resolve().parents[1] / "web"
    add = re.search(r"^function addTile\(b, h\) \{.*?^\}", (web / "app.js").read_text(), re.S | re.M)
    cnt = re.search(r"^function tileCount\(v, tally\) \{.*?^\}", (web / "draw.js").read_text(), re.S | re.M)
    assert add and cnt, "the tiles count is not a function of the run's tiles and the header's tally"
    if shutil.which("node") is None:
        pytest.skip("no node on PATH")
    js = f"""const Words = {{say: (s) => s}}, TILES = 64, S = {{header: {{seq: 0, tally: {{packets: 3}}}}}};
const run = () => S.header.seq; {add.group(0)}
{cnt.group(0)}
const b = {{views: {{}}}}, out = [];
for (let loop = 1; loop <= 3; loop++) {{ S.header.seq = loop;      // a replay: each loop a new session header
  for (let i = 0; i < 3; i++) {{ addTile(b, {{packet: i, tile: {{status: "ok"}}}});
    out.push(tileCount(b.views.tiles, S.header.tally)); }} }}
out.push(tileCount(b.views.tiles, null));
process.stdout.write(JSON.stringify(out));"""
    said = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True, timeout=30).stdout)
    assert said[2] == said[5] == said[8] == "3 packets: 3 ok", said          # the grid's "3 packets", every loop
    assert said[3] == "3 packets in the run, 1 played this pass: 1 ok", said    # the run's size first, as the grid
    # review 6 (final pass at b71eec7): "1 of the run's 12 packets so far" read as a smaller count than Compare's 12
    assert said[-1] == "3 packets so far: 3 ok", said                         # no tally (a board): played so far
