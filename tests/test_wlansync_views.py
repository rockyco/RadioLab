# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The second visitor review of the Wi-Fi sync demo (2026-12-19): its views and layout, one test per finding.

F2: a stage view's caption names each line by the colour it is drawn in (read from the palette, never typed), a
sample-index axis is ticked by the core's nice ticks (never its two ends alone), and the Output view's title promises
no field marks it does not draw. The core checks run plots.js/kinds.js in node; the profile's in Python.
"""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from radiolab.demos import catalogue
from radiolab.demos import wlansync_judge as J
from radiolab.demos import wlansync_model as M

WEB = Path(__file__).resolve().parent.parent / "web"
NODE = shutil.which("node")
needs_model = pytest.mark.skipif(not os.environ.get(M.ENV), reason=f"${M.ENV} not set: no WLAN_Sync model")
needs_record = pytest.mark.skipif(not os.environ.get(J.ENV), reason=f"${J.ENV} not set: no sweep record")

_NODE_CTX = r"""
const vm = require("vm"), fs = require("fs"), path = require("path");
const web = process.argv[1];
const ctx = { console, getComputedStyle: () => ({ getPropertyValue: () => "" }),
  document: { documentElement: { style: { setProperty() {} } }, createElement: () => ({}) } };
vm.createContext(ctx);
for (const f of ["matlab_colors.js", "plots.js"]) vm.runInContext(fs.readFileSync(path.join(web, f), "utf8"), ctx, { filename: f });
const P = vm.runInContext("Plots", ctx), MATLAB = vm.runInContext("MATLAB", ctx);
"""


def _node(body: str):
    return json.loads(subprocess.run([NODE, "-e", _NODE_CTX + body, str(WEB)], capture_output=True, text=True,
                                     timeout=30, check=True).stdout)


def _live(tmp_path, **values):
    return catalogue.profile("wlansync")(tmp_path, values)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_f2_a_caption_names_a_line_by_the_colour_it_is_drawn_in():
    names = _node("console.log(JSON.stringify(MATLAB.plot.order.map(P.colorName)));")
    assert names[:2] == ["blue", "orange"], names          # I and Q: the palette's first two, as drawn
    assert len(set(names)) == len(names), names            # every line of the order has a name of its own
    typed = [f"kinds.js:{i}" for i, line in enumerate((WEB / "kinds.js").read_text().splitlines(), 1)
             if re.search(r"\((blue|pink|orange|red|green|yellow|purple|cyan|magenta)\)", line)]
    assert not typed, f"a colour word typed into a caption: {typed}"


def test_f2_a_sample_index_axis_is_ticked_never_only_its_two_ends():
    src = (WEB / "kinds.js").read_text()
    ends = re.findall(r'\["0", String\([^)]*\)\]', src)
    assert not ends, f"a sample axis labelled only at its two ends: {ends}"
    assert re.search(r"series: \(\) => \{ line\(cv, .*index\(v\.data, v\)[),]", src)
    assert re.search(r"iq: \(\) => \{ line\(cv, .*index\(v\.re, v\)\)", src)


@needs_model
@needs_record
def test_f2_the_output_title_promises_no_marks_it_does_not_draw(tmp_path):
    live = _live(tmp_path)
    for v in live.stage_view(0, "output")["views"]:
        assert v["kind"] == "iq" and "marks" not in v and "markers" not in v
        assert not re.search(r"\d+\s*\.\.\s*\d+|L-STF|L-LTF|L-SIG", v["title"]), v["title"]
        assert f"first {v['n']} samples" in v["title"], v["title"]


# F3: the same output is drawn in one unit under every backend (1 = the model output's peak), so the plot's y range
# fits the data (the core's nice range of a series within [-1, 1] is at most [-1, 1]); the RTL beside it in the same
# unit, so a gain difference between them still shows.

def _rtl_row(cap, gain=0.25):
    """A hosted row for one capture, in the RTL's own units (a quarter of the model's, as the hosted run gives)."""
    out = cap["taps"]["out"][:400] * gain
    pairs = [(float(v.real), float(v.imag)) for v in out]
    return {"samples_rtl": pairs, "samples_model": pairs}


@needs_model
@needs_record
def test_f3_the_output_is_one_unit_under_every_backend(tmp_path):
    live = _live(tmp_path)
    cap = live.session.caps[0]
    math = live.stage_view(0, "output")["views"]
    cap["rtl"] = _rtl_row(cap)
    rtl = live.stage_view(0, "output")["views"]
    for views in (math, rtl):
        for v in views:
            peak = max(max(map(abs, v["re"])), max(map(abs, v["im"])))
            assert 0.5 < peak <= 1.0 + 1e-6, (v["basis"], peak)       # the data fill the unit range
            assert "1 = the model output's peak" in v["title"], v["title"]
    m = next(v for v in rtl if v["basis"] == "model")
    assert max(abs(a - b) for a, b in zip(math[0]["re"], m["re"])) < 1e-4      # the same output, the same numbers
    del cap["rtl"]
    env = {h["block"] + h["basis"]: (h, b) for view, h, b in live.emit(live.session, {}, {})
           if view == "envelope" and h["packet"] == 0 and b}
    h, body = env["syncmodel"]
    assert "1 = the model output's peak" in h["label"] and abs(float(np.frombuffer(body, np.float32).max()) - 1) < 1e-5


# -- F8: one packet index everywhere; the seed behaves one way under every backend ------------------------------------
@needs_model
def test_f8_the_seed_stays_where_it_is_set_under_every_backend(tmp_path):
    """The math loop no longer moves the seed by itself (the rtl backend replays): each loop is the same run, and the
    seed knob says so."""
    live = _live(tmp_path, source={"captures": 1, "seed": 5})
    assert live.LOOP_PARAM is None
    for _ in range(2):
        live._advanced = 0.0                      # past the one-a-second guard
        live.next_run("math")
        assert live.values["source"]["seed"] == 5
    assert live._ahead is None                    # nothing computed ahead for a run that never changes
    seed = next(k for k in live.knobs("math")["source"] if k["name"] == "seed")
    assert "every loop" in seed["note"] and not seed.get("loop")


def test_f8_the_open_stage_heading_and_the_header_name_the_same_packet(tmp_path):
    """Core (inside.js, app.js): packets that arrive inside the one-a-second throttle still end on the last packet (a
    trailing refresh), and the header counts the stream's runs, so a run of one packet does not read "packet 0" for
    ever."""
    import threading, time, urllib.request
    from radiolab.views import server
    from test_ui import _Cdp, _chrome
    exe = _chrome()
    if exe is None:
        pytest.skip("no Chrome or Chromium on PATH")
    gate, hold, runs = threading.Event(), threading.Event(), []

    def frames(backend):
        runs.append(1)
        yield ("session", {"backend": "math", "backends": {"math": {}}, "views_epoch": 1,
                           "graph": {"blocks": [{"name": "rx", "inside": True}], "edges": []}}, None)
        for p in range(4 if len(runs) == 1 else 3):
            if p == 1 and len(runs) == 1:
                gate.wait(20)
            yield ("correlation", {"block": "rx", "basis": "model", "packet": p, "shape": [4], "dtype": "f32"},
                   np.arange(4, dtype=np.float32).tobytes())
        if len(runs) > 1:
            hold.wait(20)

    def api(method, path, query):
        if path == "/api/rx/graph":
            return 200, {"nodes": [{"id": "detect", "label": "Detection", "function": "Detect"}], "edges": [],
                         "lease": "recorded", "traces": False}
        if path == "/api/rx/minis":
            return 200, {"minis": {}, "rtl": {}}
        if path == "/api/rx/view":
            return 200, {"lease": "recorded", "views": [{"kind": "series", "basis": "model", "title": "Metric",
                                                         "data": [0, 1, 0, 1], "n": 4, "step": 1}]}

    srv = server.make_server(frames, port=0, api=api, control=lambda _: {}, loop=True, rate=1000)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    profile = tmp_path / "f8-profile"
    proc = subprocess.Popen([exe, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={profile}",
                             "--remote-debugging-port=0", f"http://127.0.0.1:{srv.server_port}/?rate=500"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def wait_for(predicate, what):
        deadline = time.monotonic() + 15
        while not predicate():
            assert time.monotonic() < deadline, what
            time.sleep(0.05)
    try:
        port_file = profile / "DevToolsActivePort"
        wait_for(port_file.is_file, "no Chrome")
        port = int(port_file.read_text().splitlines()[0])
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as r:
            tab = next(t for t in json.load(r) if t["type"] == "page")
        cdp = _Cdp(tab["webSocketDebuggerUrl"])
        wait_for(lambda: cdp.eval("document.querySelector('#status')?.textContent.includes('packet 0')"), "no stream")
        cdp.eval("document.querySelector('.node[data-block=rx] button.open:not(.code-toggle)').click()")
        wait_for(lambda: cdp.eval("!!Sub.graph()"), "no stage graph")
        cdp.eval("Sub.pick('detect')")
        wait_for(lambda: cdp.eval("!!document.querySelector('#in-panels canvas')?.plotBox"), "no stage plot")
        gate.set()                                # packets 1..3 and the next run's 0..2, inside one second
        wait_for(lambda: cdp.eval("document.querySelector('#status').textContent.includes('run 2')"), "no run count")
        time.sleep(2.5)                           # past the throttle: the trailing refresh has run
        status = cdp.eval("document.querySelector('#status').textContent")
        heading = cdp.eval("document.querySelector('#in-name').textContent")
        assert status.endswith("packet 2, run 2"), status
        assert heading == "Detection, packet 2", (heading, status)
        cdp.s.close()
    finally:
        gate.set(); hold.set()
        proc.kill()
        proc.wait(10)
        srv.shutdown()
        srv.server_close()


# -- F9: the stage graph and the badges at phone width -----------------------------------------------------------------
def test_f9_the_stage_graph_is_readable_and_a_badge_stays_in_its_block_at_phone_width(tmp_path):
    """Core (subgraph.js, style.css): a narrow frame wraps the stages into fewer columns at a readable scale (never
    10 px text drawn at 3-4 px), the frame is as tall as the graph (no band reserved for a control stage it does not
    have), and a long badge wraps inside its block."""
    import threading, time, urllib.request
    from radiolab.views import server
    from test_ui import _Cdp, _chrome
    exe = _chrome()
    if exe is None:
        pytest.skip("no Chrome or Chromium on PATH")
    title = "detect: lag-16 autocorrelation over power, its window, its threshold and its run of samples, each packet"

    def frames(backend):
        yield ("session", {"backend": "math", "backends": {"math": {}},
                           "graph": {"blocks": [{"name": "rx", "inside": True}], "edges": []}}, None)
        yield ("correlation", {"block": "rx", "basis": "model", "packet": 0, "shape": [4], "dtype": "f32",
                               "title": title}, np.arange(4, dtype=np.float32).tobytes())

    def api(method, path, query):
        if path == "/api/rx/graph":
            ids = [f"s{i}" for i in range(7)]
            return 200, {"nodes": [{"id": i, "label": i.upper(), "function": "A stage"} for i in ids],
                         "edges": [{"from": a, "to": b} for a, b in zip(ids, ids[1:])],
                         "lease": "recorded", "traces": False}
        if path == "/api/rx/minis":
            return 200, {"minis": {}, "rtl": {}}

    srv = server.make_server(frames, port=0, api=api, control=lambda _: {})
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    profile = tmp_path / "f9-profile"
    proc = subprocess.Popen([exe, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={profile}",
                             "--remote-debugging-port=0", "about:blank"], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)

    def wait_for(predicate, what):
        deadline = time.monotonic() + 15
        while not predicate():
            assert time.monotonic() < deadline, what
            time.sleep(0.05)
    geo = """(() => { const s = document.querySelector('#subsvg').getBoundingClientRect();
      const w = document.querySelector('#sub-world').getBoundingClientRect();
      return {prim_px: 10 * document.querySelector('#subsvg .sub-prim').getScreenCTM().a, below: s.bottom - w.bottom}; })()"""
    badge = """(() => { const n = document.querySelector('.node[data-block=rx]').getBoundingClientRect();
      const b = document.querySelector('.node[data-block=rx] .badge').getBoundingClientRect();
      return {out: Math.max(b.right - n.right, n.left - b.left), page_out: Math.max(n.right, b.right) - innerWidth,
              width: b.width}; })()"""
    try:
        port_file = profile / "DevToolsActivePort"
        wait_for(port_file.is_file, "no Chrome")
        port = int(port_file.read_text().splitlines()[0])
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as r:
            tab = next(t for t in json.load(r) if t["type"] == "page")
        cdp = _Cdp(tab["webSocketDebuggerUrl"])
        for width in (390, 1280):
            cdp.call("Emulation.setDeviceMetricsOverride", width=width, height=844 if width < 600 else 900,
                     deviceScaleFactor=1, mobile=width < 600)
            cdp.call("Page.navigate", url=f"http://127.0.0.1:{srv.server_port}/")
            wait_for(lambda: cdp.eval(f"!!document.querySelector('.node[data-block=rx] .badge')"
                                      f"&& document.querySelector('.node[data-block=rx] .badge').textContent.startsWith({json.dumps(title)})"),
                     "no badge")
            time.sleep(0.5)
            m = cdp.eval(badge)                            # the graph is hidden while a block is open: measured first
            assert m["width"] > 0 and m["out"] <= 0.5 and m["page_out"] <= 0.5, (width, m)   # in its block and the page
            cdp.eval("document.querySelector('.node[data-block=rx] button.open:not(.code-toggle)').click()")
            wait_for(lambda: cdp.eval("!!document.querySelector('#subsvg .sub-prim')"), "no stage graph")
            time.sleep(0.5)
            g = cdp.eval(geo)
            assert g["prim_px"] >= 9, (width, g)          # the stage text drawn at 9 px or more
            assert g["below"] <= 40, (width, g)           # no empty band below the graph
        cdp.s.close()
    finally:
        proc.kill()
        proc.wait(10)
        srv.shutdown()
        srv.server_close()


# -- F10: the detect ratio's tail past the packet is shaded and said, never clipped -------------------------------------
_CANVAS = r"""
const calls = [];
const ctx2d = new Proxy({ font: "11px x", measureText: (t) => ({ width: 6 * String(t).length }) }, {
  get: (o, k) => k in o ? o[k] : (...a) => { calls.push([k, ...a]); }, set: (o, k, v) => { o[k] = v; return true; } });
vm.runInContext("var window = { devicePixelRatio: 1 };", ctx);
const cv = { clientWidth: 600, clientHeight: 150, getContext: () => ctx2d, closest: () => null, dataset: {} };
"""


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_f10_the_core_shades_a_span_under_the_series_never_hiding_it():
    """Core (plots.js): line()'s spans option draws a shaded region on the drawn axis, under the series (the series
    is stroked after it, every sample still drawn), its label inside, and says where it drew it (canvas.spans)."""
    out = _node(_CANVAS + r"""
    const data = Array.from({ length: 101 }, (_, i) => i % 7);
    P.line(cv, [{ data, color: "#0072bd" }], null, { min: 0, max: 100 }, { spans: [{ from: 60, to: 100, label: "tail" }] });
    const fills = calls.filter((c) => c[0] === "fillRect").length, strokes = calls.map((c) => c[0]).lastIndexOf("stroke");
    const lineTos = calls.filter((c) => c[0] === "lineTo").length;
    console.log(JSON.stringify({ spans: cv.spans, fills, strokes, n: calls.length, lineTos }));""")
    (s,) = out["spans"]
    box = 600 - 6                                          # the plot's right edge (the gutter's 6 px)
    assert s["x1"] == pytest.approx(box, abs=1) and 0 < s["x0"] < s["x1"], s
    assert s["label"] == "tail" and s["labelled"], s
    assert out["lineTos"] >= 100, out                       # the series is drawn over the span, every sample


@needs_model
def test_f10_the_ratio_tail_past_the_packet_is_shaded_and_said(tmp_path):
    """Profile: the correlation message keeps every ratio sample (never clipped), shades from the first index whose
    later window reaches past the packet's end (truth's end, kept in the run) to the last, and says why the ratio is
    undefined there and that the detector already triggered; every crossing past the trigger's run lies in the span.
    The inside detect stage carries the same span and words."""
    live = _live(tmp_path)
    l0, seen = live.l0, 0
    for view, h, body in live.emit(live.session, {}, {}):
        if view != "correlation" or h.get("absent"):
            continue
        cap = live.session.caps[h["packet"]]
        t, truth = cap["taps"], cap["truth"]
        r = np.frombuffer(body, np.float32)
        assert r.size == t["ratio"].size                    # never clipped
        assert truth["end"] == truth["packet"] + int(np.flatnonzero(cap["clean"])[-1] - np.flatnonzero(cap["clean"])[0])
        a = truth["end"] - l0.SHORT_PERIOD - l0.DETECT_WINDOW + 2
        assert h["spans"] == [{"from": a, "to": r.size - 1, "label": "window past the packet's end"}], h["spans"]
        above = np.flatnonzero(r > l0.DETECT_THRESHOLD)
        first_gap = np.flatnonzero(np.diff(above) > 1)
        tail = above[first_gap[0] + 1:] if first_gap.size else []
        assert all(a <= i for i in tail), (a, tail)         # every later crossing is in the shaded span
        assert "means nothing" in h["note"] and f"already triggered at sample {t['start']}" in h["note"], h["note"]
        v = live.stage_view(h["packet"], "detect")["views"][0]
        assert v["spans"] == h["spans"] and all(
            part in v["note"].lower() for part in h["note"].lower().split("; ")), v
        seen += 1
    assert seen == len(live.session.caps) > 0


# -- the stage refresh is the profile's choice, never raised for every demo ----------------------------------------------
@pytest.mark.parametrize("declared", [None, 0.25])
def test_the_open_stage_refresh_is_one_a_second_unless_the_profile_declares_its_own(tmp_path, declared):
    """Core (inside.js, live.py): a session header without inside_refresh_s (the Wi-Fi demo's) re-fetches the open
    stage at most once a second while packets stream at 16 a second (e4709fa's 250 ms quadrupled it for every demo);
    a profile that declares 0.25 s (wlansync: its 1 s run aliased the 1 s refresh) gets its own rate alone."""
    import threading, time, urllib.request
    from radiolab.views import server
    from test_ui import _Cdp, _chrome
    exe = _chrome()
    if exe is None:
        pytest.skip("no Chrome or Chromium on PATH")
    asked = []

    def frames(backend):
        yield ("session", {"backend": "math", "backends": {"math": {}}, "views_epoch": 1,
                           **({"inside_refresh_s": declared} if declared else {}),
                           "graph": {"blocks": [{"name": "rx", "inside": True}], "edges": []}}, None)
        for p in range(8):
            yield ("correlation", {"block": "rx", "basis": "model", "packet": p, "shape": [4], "dtype": "f32"},
                   np.arange(4, dtype=np.float32).tobytes())

    def api(method, path, query):
        if path == "/api/rx/graph":
            return 200, {"nodes": [{"id": "detect", "label": "Detection", "function": "Detect"}], "edges": [],
                         "lease": "recorded", "traces": False}
        asked.append((time.monotonic(), path))
        if path == "/api/rx/minis":
            return 200, {"minis": {}, "rtl": {}}
        if path == "/api/rx/view":
            return 200, {"lease": "recorded", "packet": int(query.get("packet", ["0"])[0]),
                         "views": [{"kind": "series", "basis": "model", "title": "Metric", "data": [0, 1, 0, 1],
                                    "n": 4, "step": 1}]}

    srv = server.make_server(frames, port=0, api=api, control=lambda _: {}, loop=True, rate=1)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    profile = tmp_path / "refresh-profile"
    proc = subprocess.Popen([exe, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={profile}",
                             "--remote-debugging-port=0", f"http://127.0.0.1:{srv.server_port}/?rate=4"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def wait_for(predicate, what):
        deadline = time.monotonic() + 15
        while not predicate():
            assert time.monotonic() < deadline, what
            time.sleep(0.05)
    try:
        port_file = profile / "DevToolsActivePort"
        wait_for(port_file.is_file, "no Chrome")
        port = int(port_file.read_text().splitlines()[0])
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as r:
            tab = next(t for t in json.load(r) if t["type"] == "page")
        cdp = _Cdp(tab["webSocketDebuggerUrl"])
        wait_for(lambda: cdp.eval("/packet \\d/.test(document.querySelector('#status')?.textContent)"), "no stream")
        cdp.eval("document.querySelector('.node[data-block=rx] button.open:not(.code-toggle)').click()")
        wait_for(lambda: cdp.eval("!!Sub.graph()"), "no stage graph")
        cdp.eval("Sub.pick('detect')")
        wait_for(lambda: cdp.eval("!!document.querySelector('#in-panels canvas')?.plotBox"), "no stage plot")
        t0 = time.monotonic()
        time.sleep(4)
        views = sum(1 for t, p in asked if t >= t0 and p == "/api/rx/view")
        heading = cdp.eval("document.querySelector('#in-name').textContent")
        cdp.s.close()
    finally:
        proc.kill()
        proc.wait(10)
        srv.shutdown()
        srv.server_close()
    assert re.fullmatch(r"Detection, packet [0-7]", heading), heading   # the packet of the data drawn
    if declared is None:
        assert views <= 6, f"{views} stage fetches in 4 s: more than one a second"
    else:
        assert views >= 10, f"{views} stage fetches in 4 s: the profile's 0.25 s not applied"


# -- review 2: a Chrome page over the core's own files (style.css, plots.js), no server -------------------------------
def _chrome_page(tmp_path, body_js: str, width: int):
    """Open a file page that loads the core's style.css and plots.js at WIDTH px, run BODY_JS, return its value."""
    import time, urllib.request
    from test_ui import _Cdp, _chrome
    exe = _chrome()
    if exe is None:
        pytest.skip("no Chrome or Chromium on PATH")
    page = tmp_path / "page.html"
    page.write_text(f"""<!doctype html><html><head><meta name="viewport" content="width=device-width">
      <link rel="stylesheet" href="{(WEB / 'style.css').as_uri()}"></head><body>
      <div class="panel" style="width:100%"><div class="est"></div></div>
      <script src="{(WEB / 'matlab_colors.js').as_uri()}"></script><script src="{(WEB / 'plots.js').as_uri()}"></script>
      </body></html>""")
    profile = tmp_path / "chrome-profile"
    proc = subprocess.Popen([exe, "--headless=new", "--disable-gpu", "--no-first-run", "--allow-file-access-from-files",
                             f"--user-data-dir={profile}", "--remote-debugging-port=0", "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        port_file, deadline = profile / "DevToolsActivePort", time.monotonic() + 15
        while not port_file.is_file():
            assert time.monotonic() < deadline, "no Chrome"
            time.sleep(0.05)
        port = int(port_file.read_text().splitlines()[0])
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as r:
            tab = next(t for t in json.load(r) if t["type"] == "page")
        cdp = _Cdp(tab["webSocketDebuggerUrl"])
        cdp.call("Emulation.setDeviceMetricsOverride", width=width, height=844, deviceScaleFactor=1, mobile=width < 600)
        cdp.call("Page.navigate", url=page.as_uri())
        while not cdp.eval("typeof Plots === 'object' && document.readyState === 'complete'"):
            assert time.monotonic() < deadline + 10, "the page did not load"
            time.sleep(0.05)
        out = cdp.eval(body_js)
        cdp.s.close()
        return out
    finally:
        proc.kill()
        proc.wait(10)


@pytest.mark.parametrize("verdict", [True, False])
def test_r2_f1_a_phone_wraps_the_verdict_column_never_the_last_column(tmp_path, verdict):
    """Core (style.css, plots.js): at 390 px the verdict wraps under its row by its column's class; a table whose
    verdict column was dropped (every row left it empty) keeps its difference on the row's line."""
    words = "" if not verdict else "pass (within ±245 Hz)"
    rows = [{"name": n, "value": v, "reference": r, "unit": "Hz", "tolerance": 245, "verdict": "pass",
             "words": {"verdict": words}} for n, v, r in (("CFO", 98454.4, 98400.0), ("trigger", 293, 293))]
    got = _chrome_page(tmp_path, """(() => { Plots.estimates(document.querySelector('.est'), {rows: %s});
      const head = [...document.querySelectorAll('.est th')].map(h => h.textContent);
      return [...document.querySelectorAll('.est tr')].slice(1).map(tr => [...tr.children].map((c, i) => {
        const r = c.getBoundingClientRect(); return {col: head[i], top: Math.round(r.top), w: Math.round(r.width)}; })); })()"""
                       % json.dumps(rows), 390)
    for cells in got:
        name, *rest = cells
        by = {c["col"]: c for c in rest}
        assert by["difference"]["top"] == name["top"], cells        # the difference on the row's line
        if verdict:
            assert by["verdict"]["top"] > name["top"] and by["verdict"]["w"] > 300, cells   # wrapped under it
        else:
            assert "verdict" not in by and by["difference"]["w"] < 150, cells


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_r2_f2_a_peak_a_hair_over_one_reads_on_zero_to_one_never_zero_to_two():
    """Core (plots.js niceRange): an end past a nice one by under half a percent of the axis keeps the nice end (the
    RTL output's peak is 1.001 of the model's: its envelope on 0..1, as the model's); a real overshoot still widens."""
    out = _node(_CANVAS + r"""
    const top = (peak) => { P.line(cv, [{ data: [0, 0.5, peak, 0.2], color: "#0072bd" }], null, { min: 0, max: 3 });
      return cv.yTicks.map((k) => k.t); };
    console.log(JSON.stringify({ model: top(1.0), rtl: top(1.001), real: top(1.1) }));""")
    assert out["model"] == out["rtl"] and float(out["rtl"][0]) == 1.0, out
    assert float(out["real"][0]) >= 1.1, out


@needs_model
def test_r2_f3_the_inside_series_reach_sample_resolution(tmp_path):
    """Profile: the inside Prefilter I/Q and Detect ratio views carry every sample of the packet window (step 1), so a
    zoom to one L-STF period (16 samples) draws it sample by sample; never 'every 4th of 3650 values'."""
    live = _live(tmp_path)
    for stage in ("prefilter", "detect"):
        series = [v for v in live.stage_view(0, stage)["views"] if "step" in v and v["kind"] != "lines"]     # a spectrum has bins
        assert series, stage
        for v in series:
            assert v["step"] == 1 and len(v.get("re", v.get("data", []))) == v["n"], (stage, v["step"], v["n"])


# -- review 2, F4: the words ------------------------------------------------------------------------------------------
_RULE = re.compile(r"^(pass|fail) \((?!pass|fail).+\)$")


@needs_record
def test_r2_f4_every_judge_row_says_its_verdict_by_one_rule():
    """Profile (wlansync_judge.said): every judged row under math and rtl reads 'pass (reason)' or 'fail (reason)', as
    the core words a row ('pass (±3373 Hz)'); never 'same sample (pass)' beside 'pass (±3373 Hz)'."""
    r = J.load()
    tol = J.tolerance(r, 20.0, 50e3)
    truth = {"start": 300, "packet": 325, "cfo_hz": 50e3}
    rows = []
    for d in (0, 1):
        for dcfo in (0.0, tol["cfo_model_true_hz"] * 2):
            model = {"refused": None, "packet": 325 + d, "fine_hz": 50e3 + dcfo, "status": 0}
            rows += J.judge_math(r, 20.0, 50e3, truth, model)["rows"]
    for row in (_rtl_judge_row(0, 0), _rtl_judge_row(0, 0, packet_rtl=1, cfo=1e6, err_db=0.0), _rtl_judge_row(2, 2)):
        rows += J.judge_rtl(r, 20.0, 50e3, row, 300 if row["status"] == 0 else 3300)["rows"]
    said = [x.get("words", {}).get("verdict") for x in rows]
    assert said and all(isinstance(w, str) and _RULE.match(w) for w in said), said
    assert any(w.startswith("fail (") for w in said) and any(w.startswith("pass (") for w in said), said


def _rtl_judge_row(status, model_status, packet_rtl=0, cfo=0.0, err_db=-48.6):
    return {"status": status, "model_status": model_status, "packet_rtl": 325 + packet_rtl, "packet_model": 325,
            "cfo_rtl_hz": 50e3 + cfo, "cfo_model_hz": 50e3, "err_db": err_db, "verdict_rtl": "pass"}


@needs_model
def test_r2_f4_the_trigger_row_has_no_reference_and_the_estimates_one_number_format(tmp_path):
    """Profile: the Sync trigger row shows no reference and no difference ('—'), never 'reference 325, difference
    -30' (the trigger fires before the start by design); the inside estimate grid writes numbers as the core's qty
    does, with no thousands separator ('98454.4', never '98,454.4')."""
    live = _live(tmp_path)
    est = [h for v, h, _ in live.emit(live.session, {}, {}) if h and v == "estimates" and h.get("block") == "sync"]
    assert est
    for h in est:
        trig = next(x for x in h["rows"] if x["name"] == "trigger")
        assert trig["reference"] is None and "difference" not in trig, trig
        assert trig["words"]["reference"] == "—" and trig["words"]["difference"] == "—", trig
    grid = next(v for v in live.stage_view(0, "estimate")["views"] if v["kind"] == "grid")
    cells = [c for row in grid["rows"] for c in row[1:]]
    assert cells and not [c for c in cells if re.search(r"\d,\d", c)], cells


@needs_model
def test_r2_f4_the_estimate_correlation_says_its_x_origin_and_unit(tmp_path):
    """Profile + core (kinds.js index): the long-field correlation says where x = 0 is (the trigger's sample), its
    unit on the last tick, and what its peak means; the core draws a declared ``x_unit``."""
    live = _live(tmp_path)
    t = live.session.caps[0]["taps"]
    v = next(v for v in live.stage_view(0, "estimate")["views"] if v["kind"] == "series")
    assert v["x_unit"] == "samples", v.keys()
    assert f"x = 0 is sample {t['start']}" in v["note"] and f"x = {int(np.argmax(t['g']))}" in v["note"], v["note"]
    assert re.search(r"const index = \(data, v\) => \(\{.*unit: v\.x_unit", (WEB / "kinds.js").read_text())


def test_r2_f4_the_header_says_what_ran_in_words_and_the_build_id_on_hover():
    """Profile + core (app.js): the rtl header label names the RTL in words, never its build id; the id rides in a
    declared ``label_title``, which the core puts in the tooltip before its board wording."""
    from radiolab.demos import wlansync as W
    assert not re.search(r"[0-9a-f]{12}", W.RTL_WORDS) and "HLS C++" in W.RTL_WORDS
    src = (WEB / "app.js").read_text()
    assert re.search(r"run\.title = !h\.label \? \"\" : h\.label_title \? h\.label_title", src)


# -- review 2, F5: the Channel's units, the zero tick, the glance colours ------------------------------------------
@needs_model
def test_r2_f5_the_channel_says_it_quantises_to_the_rtl_input_words(tmp_path):
    """Profile: the Channel's note and its envelope's label say it ends in the RTL's 16-bit input words, with the
    backoff read from the vectors module; the Source's envelope does not."""
    live = _live(tmp_path)
    note = live.block_note("channel", "math")
    assert note and "16-bit" in note and f"{live.V.BACKOFF_DB:g} dB" in note and "-32768..32767" in note, note
    env = {h["block"]: h["label"] for v, h, _ in live.emit(live.session, {}, {}) if h and v == "envelope" and h["packet"] == 0}
    assert "input words" in env["channel"] and "input words" not in env["source"], env


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_r2_f5_a_zero_tick_reads_zero_never_zero_k():
    """Core (plots.js yTicks): an axis with an SI prefix labels its zero '0', never '0k'."""
    out = _node(_CANVAS + r"""
    P.line(cv, [{ data: [0, 4000, 10000, 2000], color: "#0072bd" }], null, { min: 0, max: 3 });
    console.log(JSON.stringify(cv.yTicks.map((k) => k.t)));""")
    assert out[-1] == "0" and out[0].endswith("k"), out


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_r2_f5_a_glance_stripe_takes_the_colour_of_the_verdict_word_it_says():
    """Core (draw.js miniEstimates): an RTL-vs-model row ('agrees') that says 'pass (same sample)' is drawn in the
    pass colour, as the truth rows' 'pass' are; a 'fail (...)' row in the fail colour; one word, one colour."""
    out = subprocess.run([NODE, "-e", r"""
const vm = require("vm"), fs = require("fs"), path = require("path"), web = process.argv[1];
const fills = [];
const ctx2d = new Proxy({ measureText: (t) => ({ width: 6 * String(t).length }) }, {
  get: (o, k) => k in o ? o[k] : k === "fillRect" ? () => fills.push(o.fillStyle) : () => {},
  set: (o, k, v) => { o[k] = v; return true; } });
const ctx = { console, getComputedStyle: () => ({ getPropertyValue: (k) => k }), window: { devicePixelRatio: 1, requestAnimationFrame: () => 0, addEventListener() {} },
  document: { documentElement: { style: { setProperty() {} } }, createElement: () => ({}) } };
vm.createContext(ctx);
for (const f of ["matlab_colors.js", "plots.js"]) vm.runInContext(fs.readFileSync(path.join(web, f), "utf8"), ctx);
vm.runInContext(/\nfunction miniEstimates[\s\S]*?\n}\n/.exec(fs.readFileSync(path.join(web, "draw.js"), "utf8"))[0], ctx);
const cv = { clientWidth: 300, clientHeight: 120, getContext: () => ctx2d, closest: () => null, dataset: {}, style: {} };
const rows = [
  { name: "packet start", value: 325, reference: 325, tolerance: 0, verdict: "pass", unit: "sample" },
  { name: "packet start (RTL vs model)", value: 325, reference: 325, tolerance: 0, verdict: "agrees", reference_kind: "estimate",
    unit: "sample", words: { verdict: "pass (same sample)" } },
  { name: "CFO (RTL vs model)", value: 1, reference: 900, tolerance: 245, verdict: "disagrees", reference_kind: "estimate",
    unit: "Hz", words: { verdict: "fail (outside ±245 Hz)" } }];
vm.runInContext("miniEstimates", ctx)(cv, { rows });
console.log(JSON.stringify(fills));""", str(WEB)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr[-800:]
    fills = json.loads(out.stdout)
    assert fills == ["--equal", "--equal", "--missed"], fills


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_a_glance_label_too_wide_for_a_phone_shortens_its_row_name_and_keeps_the_verdict():
    """Core (draw.js miniEstimates): at 390 px the RTL Judge's five stripes ("packet start (RTL vs model) · pass", ...)
    were drawn with no label at all; each now says a shortened row name and its verdict word, within the stripe."""
    out = subprocess.run([NODE, "-e", r"""
const vm = require("vm"), fs = require("fs"), path = require("path"), web = process.argv[1];
const texts = [];
const ctx2d = new Proxy({ measureText: (t) => ({ width: 6 * String(t).length }) }, {
  get: (o, k) => k in o ? o[k] : k === "fillText" ? (t) => texts.push(t) : () => {},
  set: (o, k, v) => { o[k] = v; return true; } });
const ctx = { console, getComputedStyle: () => ({ getPropertyValue: (k) => k }), window: { devicePixelRatio: 1, requestAnimationFrame: () => 0, addEventListener() {} },
  document: { documentElement: { style: { setProperty() {} } }, createElement: () => ({}) } };
vm.createContext(ctx);
for (const f of ["matlab_colors.js", "plots.js"]) vm.runInContext(fs.readFileSync(path.join(web, f), "utf8"), ctx);
vm.runInContext(/\nfunction miniEstimates[\s\S]*?\n}\n/.exec(fs.readFileSync(path.join(web, "draw.js"), "utf8"))[0], ctx);
const cv = { clientWidth: 150, clientHeight: 60, getContext: () => ctx2d, closest: () => null, dataset: {}, style: {} };
const rows = ["packet start (RTL vs model)", "CFO (RTL vs model)", "output error power vs the model"].map((name) => (
  { name, value: 1, reference: 1, tolerance: 0, verdict: "pass", unit: "sample" }));
vm.runInContext("miniEstimates", ctx)(cv, { rows });
console.log(JSON.stringify({ texts, labels: cv.dataset.labels }));""", str(WEB)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr[-800:]
    got = json.loads(out.stdout)
    assert got["labels"] == "3" and all(t.endswith(" · pass") and 6 * len(t) <= 140 for t in got["texts"]), got
    assert got["texts"][0].startswith("packet start") and "…" in got["texts"][0], got

    thin = subprocess.run([NODE, "-e", out.args[2].replace("clientHeight: 60", "clientHeight: 30")
                           .replace("labels: cv.dataset.labels", "labels: cv.dataset.labels, summary: cv.dataset.summary"), str(WEB)],
                          capture_output=True, text=True, timeout=30)
    got = json.loads(thin.stdout)          # 10 px stripes: no stripe label under 8 px, one count over them instead
    assert got["labels"] == "0" and got["summary"] == "3 pass" and got["texts"] == ["3 pass"], got
