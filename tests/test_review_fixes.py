# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The visitor-eye review of 2026-12-15 (public deploy): each finding's check, on the neutral core and the page.

Page checks run a synthetic stream (radiolab.views.server over a frames function) in headless Chrome, as
tests/test_ui.py does; they skip when no Chrome is on PATH."""
import contextlib
import json
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import numpy as np
import pytest

from radiolab.demos import wifi_public as P
from radiolab.demos.wifi_live import Live as WifiLive
from radiolab.views import protocol, server

sys.path.insert(0, str(Path(__file__).parent))
from test_ui import _Cdp, _chrome  # noqa: E402
from test_wifi_public import gallery  # noqa: E402,F401  (the fixture)


@contextlib.contextmanager
def page(frames, tmp_path, api=None, control=None, width=None):
    """A page over a synthetic stream: yields (cdp, wait_for)."""
    exe = _chrome()
    if exe is None:
        pytest.skip("no Chrome or Chromium on PATH")
    srv = server.make_server(frames, port=0, api=api or (lambda *a: None), control=control or (lambda _: {}))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    profile = tmp_path / "profile"
    size = [f"--window-size={width},900"] if width else []
    proc = subprocess.Popen([exe, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={profile}",
                             "--remote-debugging-port=0", *size, f"http://127.0.0.1:{srv.server_port}/"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def wait_for(predicate, what, t=15):
        deadline = time.monotonic() + t
        while not predicate():
            assert time.monotonic() < deadline, what
            time.sleep(0.05)

    cdp = None
    try:
        port_file = profile / "DevToolsActivePort"
        wait_for(port_file.is_file, "no DevTools port")
        port = int(port_file.read_text().splitlines()[0])
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as r:
            tab = next(t for t in json.load(r) if t["type"] == "page")
        cdp = _Cdp(tab["webSocketDebuggerUrl"])
        yield cdp, wait_for
    finally:
        if cdp is not None:
            cdp.s.close()
        proc.kill()
        proc.wait(10)
        srv.shutdown()
        srv.server_close()


GRAPH = {"blocks": [{"name": "rx", "title": "RX", "views": ["correlation"]}], "edges": []}


def _stream(stream, of=None):
    def frames(backend):
        yield ("session", {"backend": "math", "backends": {"math": {}}, "graph": GRAPH,
                           **({"stream": stream} if stream else {}), **({"stream_of": of} if of else {})}, None)
        for p in range(3, 200):
            yield ("correlation", {"block": "rx", "basis": "model", "packet": p, "shape": [4], "dtype": "f32"},
                   np.arange(4, dtype=np.float32).tobytes())
    return frames


# -- finding 1: the status word is each backend's own basis -------------------------------------------------------
def test_every_session_header_states_its_backends_basis(tmp_path, gallery):  # noqa: F811
    """Public: the rtl gallery and the recorded board replay say "replay", math "computed"; an rtl gateway that
    runs now (the demo tier, no gallery) says "computed" too: its run is finished before it is played."""
    app = P.PublicApp(tmp_path, gallery, None)
    try:
        assert app.live.session_header("math")["stream"] == "computed"
        assert app.live.session_header("rtl")["stream"] == "replay"
    finally:
        app.close()
    live = WifiLive.__new__(WifiLive)
    live.board, live.board_live, live.offer = None, None, {"state": "ok", "cases": {}}
    assert live.recorded("rtl") is False and live.recorded("math") is False
    assert live.stream_word("rtl") == live.stream_word("math") == "computed"


@pytest.mark.parametrize("stream,of,word", [("replay", None, "replay"), ("live", None, "live"), ("computed", None, "computed"),
                                            ("computed", "RTL", "computed (RTL)"), ("replay", "stored RTL run", "replay (stored RTL run)")])
def test_the_status_word_follows_the_header_and_pause(tmp_path, stream, of, word):
    with page(_stream(stream, of), tmp_path) as (cdp, wait_for):
        status = "document.querySelector('#status').textContent"
        wait_for(lambda: ", packet" in (cdp.eval(status) or ""), "no packet")
        assert cdp.eval(status).startswith(word + ", packet"), cdp.eval(status)
        cdp.eval("document.querySelector('#play').click()")          # the visitor's Pause: never "live"
        time.sleep(0.5)
        assert cdp.eval(status).startswith("paused"), cdp.eval(status)
        cdp.eval("document.querySelector('#play').click()")
        cdp.eval("Object.defineProperty(document, 'hidden', {configurable: true, get: () => true});"
                 "document.dispatchEvent(new Event('visibilitychange'))")   # a hidden tab pauses: not "live" either
        time.sleep(0.5)
        assert cdp.eval(status).startswith("paused: tab hidden"), cdp.eval(status)


def test_the_marks_name_each_plots_own_basis_and_a_block_never_passes_a_models_plot_off_as_the_rtls(tmp_path):
    """The header says that rx ran as RTL and ch as a recording's reference; the plots say model, both, and reference."""
    graph = {"blocks": [{"name": "rx", "title": "RX", "views": ["correlation", "estimates"], "basis": "RTL", "group": "one design"},
                        {"name": "ch", "title": "CH", "views": ["correlation"]}], "edges": []}

    def frames(backend):
        yield ("session", {"backend": "math", "backends": {"math": {}}, "graph": graph, "stream": "computed", "source": True}, None)
        for p in range(3, 200):
            head = {"packet": p, "shape": [4], "dtype": "f32"}
            yield ("correlation", {**head, "block": "rx", "basis": "model"}, np.arange(4, dtype=np.float32).tobytes())
            yield ("estimates", {"block": "rx", "basis": "RTL", "bases": ["RTL", "model"], "packet": p, "rows": []}, None)
            yield ("correlation", {**head, "block": "ch", "basis": "reference"}, np.arange(4, dtype=np.float32).tobytes())
    with page(frames, tmp_path) as (cdp, wait_for):
        run = lambda basis: cdp.eval("onSession({backend: 'math', backends: {math: {}}, stream: 'computed', source: true, graph: " + json.dumps({**graph, "blocks": [      # noqa: E731
            {**graph["blocks"][0], "basis": basis}, graph["blocks"][1]]}) + "}); 1")
        made = lambda b: cdp.eval(f"(document.querySelector('.node[data-block=\"{b}\"] .made') || {{}}).textContent") or ""      # noqa: E731
        wait_for(lambda: "plots" in made("rx") and made("ch"), "no marks")
        assert made("rx") == "RTL; some plots: software model" and made("ch") == "reference"
        tags = cdp.eval("[...document.querySelectorAll('#panels .panel[data-block=\"rx\"]')].map((p) => p.dataset.view + ': ' + p.querySelector('.basis').textContent).join('; ')")
        assert "correlation: software model" in tags and "estimates: RTL + software model" in tags, tags
        assert cdp.eval("document.querySelector('.node-group').textContent") == "one design"
        cdp.eval("document.querySelector('.node[data-block=\"rx\"] .code-toggle').click()")     # the code is the model's, also of a block the RTL ran
        code = lambda: cdp.eval("document.querySelector('#graph-code header b').textContent")      # noqa: E731
        assert code() == "RX: the software model's Python, not the RTL's (read-only)" and cdp.eval("Graph.whose('rx')") in code()
        run("model")                       # the same chain and the same plots, another run: the block's mark follows the run
        wait_for(lambda: made("rx") == "software model; some plots: RTL", made("rx"))
        assert code() == "RX: the software model's Python (read-only)"      # an open listing follows the run too
        run("RTL")
        wait_for(lambda: made("rx") == "RTL; some plots: software model", made("rx"))


@pytest.mark.parametrize("bases", [["RTL"], ["model", "RTL"], ["RTL", "RTL"], ["RTL", "guess"], "RTL"])
def test_a_message_from_two_sources_lists_both_its_own_basis_first(bases):
    from radiolab.views import protocol

    head = {"block": "rx", "packet": 0, "basis": "RTL", "rows": []}
    protocol.encode("estimates", {**head, "bases": ["RTL", "model"]}, None)
    with pytest.raises(ValueError, match="bases"):
        protocol.encode("estimates", {**head, "bases": bases}, None)


def test_the_sweep_refuses_live_over_a_computed_or_stored_run():
    from ui_audit_sweep import false_live

    assert false_live("live, slot 12, run 2", "math", "") and false_live("live, slot 12", "rtl", "simulated in a stored run of 2026-12-22")
    assert false_live("live, packet 3", "board", "Board: a recorded run, replayed")
    assert not false_live("live, packet 3", "board", "Board: live") and not false_live("computed (model), slot 12, run 2", "math", "")


# -- findings 2 and 3: an open block's stages under board say why; a missing packet reads as a visitor sentence --
def _board_app(tmp_path, gallery):  # noqa: F811
    import struct
    msgs = [protocol.encode("session", {"backend": "board", "label": "board (recorded)"}, None)]
    f = tmp_path / "b.views"
    f.write_bytes(b"".join(struct.pack("<I", len(m)) + m for m in msgs))
    app = P.PublicApp(tmp_path, gallery, f)
    list(app.factory("board"))
    return app


def test_board_stages_say_why_they_have_no_view(tmp_path, gallery):  # noqa: F811
    app = _board_app(tmp_path, gallery)
    try:
        st, m = app.api("GET", "/api/rx/minis", {"packet": ["114"]})
        assert st == 200 and len(m["minis"]) == 14
        assert all(v == {"kind": "text", "t": app.live.NO_STAGE_SAMPLES} for v in m["minis"].values())
        st, v = app.api("GET", "/api/rx/view", {"packet": ["114"], "stage": ["detect"]})
        assert st == 200 and v["views"][0]["text"] == app.live.NO_STAGE_SAMPLES
    finally:
        app.close()


def test_a_missing_packet_or_stage_is_a_visitor_sentence(tmp_path, gallery):  # noqa: F811
    app = P.PublicApp(tmp_path, gallery, None)
    try:
        for path, q in (("/api/rx/view", {"packet": ["114"], "stage": ["nosuch"]}),
                        ("/api/rx/view", {"packet": ["114"], "stage": ["detect"]}),
                        ("/api/mac_rx/view", {"packet": ["114"], "stage": ["fcs"]})):
            st, out = app.api("GET", path, q)
            assert st in (400, 404) and out["error"], (path, out)
            assert "'" not in out["error"] and "114" not in out["error"] and "nosuch" not in out["error"], out
    finally:
        app.close()


# -- finding 4: stage knob groups read the stage's name, never its id ---------------------------------------------
def test_every_stage_knob_names_its_stage():
    from radiolab.demos import wifi_knobs
    ks = wifi_knobs.stage_knobs({})
    assert ks and all(k["stage_label"] and k["stage_label"] != k["stage"] for k in ks)


def test_stage_knob_groups_show_stage_labels(tmp_path):
    knob = {"name": "pilot_tracking", "label": "pilot phase tracking", "type": "bool", "value": True, "default": True,
            "stage": "eq/pilot", "stage_label": "Equalisation"}
    graph = {"blocks": [{"name": "rx", "title": "RX-PHY", "views": ["correlation"], "knobs": [knob]}], "edges": []}

    def frames(backend):
        yield ("session", {"backend": "math", "backends": {"math": {}}, "graph": graph, "stream": "live"}, None)
        for p in range(3, 200):
            yield ("correlation", {"block": "rx", "basis": "model", "packet": p, "shape": [4], "dtype": "f32"},
                   np.arange(4, dtype=np.float32).tobytes())

    with page(frames, tmp_path) as (cdp, wait_for):
        legends = "[...document.querySelectorAll('fieldset.knobgroup legend')].map(l => l.textContent)"
        wait_for(lambda: any("Equalisation" in t or "eq/pilot" in t for t in cdp.eval(legends) or []), "no stage group")
        got = cdp.eval(legends)
        assert "RX-PHY: Equalisation" in got and not any("eq/pilot" in t for t in got), got


# -- finding 5: a hex row shows all its bytes at a phone's width, and the offsets step by the bytes a row shows ----
def test_hex_rows_fit_the_panel_at_phone_width(tmp_path):
    graph = {"blocks": [{"name": "tx", "title": "TX-PHY", "views": ["bytes"]}], "edges": []}

    def frames(backend):
        yield ("session", {"backend": "math", "backends": {"math": {}}, "graph": graph, "stream": "live"}, None)
        for p in range(3, 400):
            yield ("bytes", {"block": "tx", "basis": "model", "packet": p, "shape": [64], "dtype": "u8", "offset": 0,
                             "n_bytes": 100}, np.arange(64, dtype=np.uint8).tobytes())

    with page(frames, tmp_path) as (cdp, wait_for):
        for width, mobile in ((390, True), (1280, False)):
            cdp.call("Emulation.setDeviceMetricsOverride", width=width, height=844, deviceScaleFactor=1, mobile=mobile)
            time.sleep(1.0)
            q = ("(() => { const h = document.querySelector('.panel[data-view=bytes] .hex'); if (!h) return null;"
                 " const ls = [...h.querySelectorAll('.hexline')]; return {w: h.clientWidth, sw: h.scrollWidth,"
                 " per: ls.map(l => l.querySelectorAll('span').length),"
                 " off: ls.map(l => parseInt(l.textContent.split(/ +/)[1], 16))}; })()")
            wait_for(lambda: (cdp.eval(q) or {}).get("per"), "no hex rows")
            h = cdp.eval(q)
            per = h["per"][0]
            assert h["sw"] <= h["w"], (width, h)                                       # nothing clipped or scrolled
            assert all(n == per for n in h["per"]) and h["off"] == [i * per for i in range(len(h["off"]))], (width, h)
            assert per >= (8 if width >= 1280 else 4), h


# -- a hex panel's natural width is a whole 16-byte row's, never the rows it shows: rows that follow the panel's width
#    would otherwise shrink the panel to the rows and the rows to the panel (layout.js sizes a panel by its content),
#    leaving a phone's Bytes row 278 of 374 px (ui sweep 2026-12-15, layout@390) ----
def test_hex_panel_fills_its_row(tmp_path):
    graph = {"blocks": [{"name": "tx", "title": "TX-PHY", "views": ["bytes"]}], "edges": []}

    def frames(backend):
        yield ("session", {"backend": "math", "backends": {"math": {}}, "graph": graph, "stream": "live"}, None)
        for p in range(3, 400):
            yield ("bytes", {"block": "tx", "basis": "model", "packet": p, "shape": [64], "dtype": "u8", "offset": 0,
                             "n_bytes": 100}, np.arange(64, dtype=np.uint8).tobytes())

    q = ("(() => { const p = document.querySelector('#panels .panel[data-view=bytes]'), b = document.querySelector('#panels');"
         " if (!p || !p.querySelector('.hexline')) return null; const s = getComputedStyle(b);"
         " return {panel: p.getBoundingClientRect().width, full: parseFloat(p.querySelector('.hex').dataset.full) || 1e9,"
         " box: b.clientWidth - parseFloat(s.paddingLeft) - parseFloat(s.paddingRight)}; })()")
    with page(frames, tmp_path) as (cdp, wait_for):
        for width, mobile in ((390, True), (1280, False), (390, True)):
            cdp.call("Emulation.setDeviceMetricsOverride", width=width, height=844, deviceScaleFactor=1, mobile=mobile)
            time.sleep(1.5)
            wait_for(lambda: cdp.eval(q), "no hex rows")
            got = cdp.eval(q)
            if width < 400:                           # a phone's one column: the row's width
                assert got["panel"] >= got["box"] - 1, (width, got)
            else:                                     # a desk: at least a whole 16-byte row, whatever count it shows
                assert got["panel"] >= min(got["box"], got["full"]) - 1, (width, got)


# -- finding 7: every rate on the page names its basis; the edges' pkt/s is the played rate the header line names ----
def test_every_rate_names_its_basis(tmp_path):
    graph = {"blocks": [{"name": "tx", "title": "TX-PHY", "views": ["bytes"], "outputs": [{"name": "o", "dtype": "u8"}]},
                        {"name": "rx", "title": "RX-PHY", "views": ["bytes"], "inputs": [{"name": "i", "dtype": "u8"}]}],
             "edges": [{"src": "tx.o", "dst": "rx.i", "dtype": "u8"}]}

    def frames(backend):
        yield ("session", {"backend": "math", "backends": {"math": {"packets_per_s": 2.39}}, "graph": graph,
                           "stream": "live"}, None)
        for p in range(3, 400):
            for b in ("tx", "rx"):
                yield ("bytes", {"block": b, "basis": "model", "packet": p, "shape": [8], "dtype": "u8", "offset": 0,
                                 "n_bytes": 8}, np.arange(8, dtype=np.uint8).tobytes())

    with page(frames, tmp_path) as (cdp, wait_for):
        q = ("JSON.stringify({head: document.querySelector('#throughput').textContent, pace: document.querySelector('#pace').textContent,"
             " edges: [...document.querySelectorAll('.edge-label')].map(l => l.textContent)})")
        wait_for(lambda: "pkt/s" in json.loads(cdp.eval(q) or '{}').get("pace", ""), f"no played rate named: {cdp.eval(q)} {cdp.eval('window.__errs || null')}", t=25)
        got = json.loads(cdp.eval(q))
        assert "Compute speed: math 2.39 packets/s" in got["head"], got
        played = got["pace"].split("Played on the edges: ")[1].split(" pkt/s")[0]
        rates = [t.split(" pkt/s")[0].split()[-1] for t in got["edges"] if "pkt/s" in t]
        assert rates and all(abs(float(r) - float(played)) <= 0.15 for r in rates), got   # one rate, sampled 0.8 s apart


# -- finding 9: stage titles whole, jargon said in words, the backend menu lists only what runs here ----------------
def _stage_labels():
    root = Path(__file__).resolve().parents[1] / "radiolab"
    out = set()
    for f in root.rglob("*stages*.json"):
        for n in (json.loads(f.read_text()).get("nodes") or []):
            if isinstance(n, dict) and (n.get("label") or n.get("title")):
                out.add(n.get("label") or n.get("title"))
    return sorted(out)


def test_titles_whole_jargon_explained_menu_lists_what_runs(tmp_path):
    labels = _stage_labels()
    assert "OFDM demodulation" in labels, labels
    graph = {"blocks": [{"name": "rx", "title": "RX-PHY", "views": ["correlation"]}], "edges": []}

    def frames(backend):
        yield ("session", {"backend": "math", "backends": {"math": {}}, "graph": graph, "stream": "live",
                           "label": "board (recorded build72d)",
                           "refused_backends": {"reference": "runs on your own machine only"}}, None)
        for p in range(3, 200):
            yield ("correlation", {"block": "rx", "basis": "model", "packet": p, "shape": [4], "dtype": "f32"},
                   np.arange(4, dtype=np.float32).tobytes())

    with page(frames, tmp_path) as (cdp, wait_for):
        wait_for(lambda: cdp.eval("document.querySelector('#backend') && document.querySelector('#backend').options.length"),
                 "no backend menu")
        opts = json.loads(cdp.eval("JSON.stringify([...document.querySelector('#backend').options].map(o => o.value))"))
        assert opts == ["math"], opts                                     # the refused backend is not offered
        assert "FPGA build" in cdp.eval("document.querySelector('#run-label').title")
        cut = json.loads(cdp.eval(f"JSON.stringify({json.dumps(labels)}.filter(l => Sub.titleFit(l).text !== l))"))
        assert cut == [], cut                                             # every stage's whole name
    inside = (Path(__file__).resolve().parents[1] / "web" / "inside.js").read_text()
    assert '$("#in-lease").title = "A lease is' in inside                 # the lease said in words on hover


# -- review 3, item 2: every panel says what the backend's PSDU really carries ---------------------------------------
FCS_SAID = r"(?<!no )\bFCS\b|CRC-32"        # a claim that the PSDU ends in an FCS ("no FCS" claims the opposite)


def _fcs_claim(text: str):
    """True when ``text`` says the PSDU carries an FCS, False when it says it carries none, None when silent."""
    return False if "no FCS" in text else True if re.search(FCS_SAID, text) else None


def _data_claim(text: str):
    """Where ``text`` says the PSDU's data comes from: ``recorded`` (a recording's test PSDUs), ``random``, or the
    source kind it names (the source knob's ``prbs``, ``pattern``, ``text``); None when it says none."""
    t = text.lower()
    for kind, said in (("recorded", r"\brecorded\b.*\btest\b"), ("random", r"\brandom\b"), ("prbs", r"\bprbs"),
                       ("pattern", r"\bbyte pattern\b"), ("text", r"\bascii\b")):
        if re.search(said, t):
            return kind
    return None


def _raster_caption(v: dict) -> str:
    """The page's raster caption for message ``v`` (web/draw.js rasterCaption), run under node."""
    js = (Path(__file__).parents[1] / "web" / "draw.js").read_text()
    fn = re.search(r"^function rasterCaption\(v\) \{.*?^\}", js, re.S | re.M)
    assert fn, "draw.js has no rasterCaption: the raster caption cannot be read"
    if shutil.which("node") is None:
        pytest.skip("no node on PATH")
    return subprocess.run(["node", "-e", f"const Words = {{say: (s) => s}};\n{fn.group(0)}\nprocess.stdout.write(rasterCaption({json.dumps(v)}))"],
                          capture_output=True, text=True, check=True, timeout=30).stdout


def test_blurbs_and_captions_agree_with_each_backends_frame(tmp_path, gallery):  # noqa: F811
    """On each backend the MAC and MAC RX blurbs, the board's own panels and the raster caption say the same about the
    PSDU's FCS and length as the backend's session header (a board run: test data, no MAC framing, no FCS; the
    reviewer's c_p_src.png had the MAC TX node claim a CRC-32 its panel denied, the source "carries 64 octets" of a
    100 B PSDU)."""
    from radiolab.demos import wifi_glance as G
    app = _board_app(tmp_path, gallery)
    try:
        for backend in ("board", "rtl", "math"):
            hdr = app.live.session_header(backend)
            notes = {b["name"]: b.get("note", "") for b in hdr["graph"]["blocks"]}
            said = {f"{n} blurb": notes[n] for n in ("mac", "mac_rx")}
            if backend == "board":            # the board's own panels: the spans and the raster of its tx bytes
                tx = {"view": "bytes", "block": "tx", "packet": 52, "basis": "model", "offset": 0, "n_bytes": 100}
                glances = {v: h for v, h, _ in G.board(tx, bytes(range(64)))}
                said["MAC spans"] = glances["segments"]["rows"][0]["label"]
            claims = {k: _fcs_claim(t) for k, t in said.items()}
            assert len(set(claims.values()) - {None}) == 1, f"{backend}: the panels disagree on the FCS: {said}"
            if backend == "board":            # the raster's length: the packet's whole, of which 64 octets are drawn
                cap = _raster_caption(glances["raster"])
                assert "64 of its 100 octets" in cap and "carries 64" not in cap, cap
            form = hdr.get("frame")
            assert form is not None, f"{backend}: the session header states no frame form"
            assert set(claims.values()) - {None} == {form["fcs"]}, f"{backend}: {said} against {form}"
            if form["length"] is not None:    # a length a blurb states is the header's
                stated = [int(a or b) for t in said.values() for a, b in re.findall(r"PSDU of (\d+)|(\d+) octets", t)]
                assert all(n == form["length"] for n in stated), f"{backend}: {stated} against {form}"
            src = notes["source"]             # review 5: the Source blurb states the backend's own data
            assert _data_claim(src) == form.get("data"), f"{backend}: the Source says {src!r} against {form}"
    finally:
        app.close()


def test_a_models_plot_beside_another_receiver_names_its_input(tmp_path):
    from radiolab.demos.wifi_live import DRAWN_FROM
    graph = {"blocks": [{"name": "rx", "inputs": [], "outputs": [], "params": {}, "views": ["constellation"], "basis": "board"}], "edges": []}
    def frames(_=None):                                                                            # noqa: E306
        yield ("session", {"backend": "board", "backends": {"board": {}}, "graph": graph, "stream": "replay",
                           "drawn_from": {"rx": {"constellation": DRAWN_FROM["board"]}}}, None)
        for p in range(200):
            yield ("constellation", {"block": "rx", "basis": "model", "packet": p, "shape": [2, 2], "dtype": "f32"},
                   np.ones(4, dtype=np.float32).tobytes())
    with page(frames, tmp_path) as (cdp, wait_for):
        said = lambda: cdp.eval("(document.querySelector('.panel[data-block=rx][data-view=constellation] .caption') || {}).innerText") or ""      # noqa: E731
        for width in (1280, 390):
            cdp.call("Emulation.setDeviceMetricsOverride", width=width, height=844, deviceScaleFactor=1, mobile=width < 500)
            wait_for(lambda: "tones" in said(), said())
            assert said().startswith(DRAWN_FROM["board"]), said()
            assert cdp.eval("document.documentElement.scrollWidth <= document.documentElement.clientWidth")
