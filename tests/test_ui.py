# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The web UI against a synthetic stream: 10 packet rows and one frame of every view.

Runs in Chromium through Playwright when importable (browsers may sit in
PLAYWRIGHT_BROWSERS_PATH=/tmp/algosilicon-playwright); otherwise through a headless Chrome or
Chromium on PATH (driven over the DevTools protocol); skips when neither exists. The screenshot goes to
RADIOLAB_SCREENSHOT, default ``<tmp>/b3_ui.png``.
"""
import base64
import json
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np
import pytest

from radiolab.views import compute, server

WIDTH = 375


def synthetic(backend=None):
    rng = np.random.default_rng(7)
    yield ("session", {"graph": {"blocks": [{"name": n} for n in ("tx", "channel", "rx")], "edges": []},
                       "backends": {"math": {"packets_per_s": 41.0}, "rtl": {"packets_per_s": 2.5}}}, None)
    for i in range(10):
        n = 1600
        x = np.exp(2j * np.pi * 0.1 * np.arange(n)) + 0.1 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))
        base = {"block": "rx", "packet": i, "basis": "model", "t": i * n, "dtype": "f32"}
        s = compute.spectrum(x)
        yield ("spectrum", {**base, "shape": list(s.shape)}, s.tobytes())
        w = compute.waterfall_rows(x, 64, 4)
        yield ("waterfall", {**base, "shape": list(w.shape)}, w.tobytes())
        q = (rng.integers(0, 2, 500) * 2 - 1 + 1j * (rng.integers(0, 2, 500) * 2 - 1)) / np.sqrt(2)
        c = compute.decimate_constellation(q + 0.08 * (rng.standard_normal(500) + 1j * rng.standard_normal(500)))
        yield ("constellation", {**base, "shape": list(c.shape)}, c.tobytes())
        stf = np.tile(rng.standard_normal(16) + 1j * rng.standard_normal(16), 10)
        y = np.concatenate([0.1 * rng.standard_normal(100), stf, rng.standard_normal(200)])
        for name, v in (("lstf_autocorr", compute.lstf_autocorr(y)), ("lltf_xcorr", compute.lltf_xcorr(y, y[260:324]))):
            yield ("correlation", {**base, "series": name, "shape": list(v.shape)}, v.tobytes())
        tx = bytes(rng.integers(0, 256, 100, dtype=np.uint8))
        rx = None if i == 9 else (tx if i != 4 else tx[:17] + b"\xff" + tx[18:])
        row = compute.packet_row(i, {"mcs": i % 8, "length": 100}, tx, rx, rx == tx if rx else None, "model")
        yield ("packets", {**base, "row": row}, None)


@pytest.fixture()
def url():
    srv = server.make_server(synthetic, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d/?rate=500" % srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def _shot(tmp_path) -> Path:
    p = Path(os.environ.get("RADIOLAB_SCREENSHOT", tmp_path / "b3_ui.png"))
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def test_ui_in_playwright_chromium(url, tmp_path):
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", "/tmp/algosilicon-playwright")
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as e:  # browser not installed
            pytest.skip(f"Playwright has no Chromium: {e}")
        page = browser.new_page(viewport={"width": WIDTH, "height": 900})
        page.goto(url)
        page.wait_for_function("document.querySelectorAll('#grid .cell').length === 10", timeout=15000)
        labels = page.eval_on_selector_all(".panel .basis", "els => els.map(e => e.textContent)")
        assert labels == ["model"] * 5
        assert page.evaluate("document.documentElement.scrollWidth") <= WIDTH
        assert page.evaluate("document.querySelectorAll('#graphview .node canvas.mini').length") == 3
        page.hover("#grid .cell.differs")
        assert "first differing byte 17" in page.text_content("#detail")
        assert page.eval_on_selector_all("#backend option", "els => els.map(e => e.value)") == ["math", "rtl"]
        page.screenshot(path=str(_shot(tmp_path)), full_page=True)
        browser.close()


def _chrome():
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
        if shutil.which(name):
            return shutil.which(name)
    return None


class _Cdp:
    """A minimal DevTools-protocol client over a stdlib WebSocket (masked client frames)."""

    def __init__(self, ws_url: str):
        u = urlsplit(ws_url)
        self.s = socket.create_connection((u.hostname, u.port), timeout=20)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET {u.path} HTTP/1.1\r\nHost: {u.netloc}\r\nUpgrade: websocket\r\n"
                        f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        resp = b""
        while b"\r\n\r\n" not in resp:
            resp += self.s.recv(1)
        assert b" 101 " in resp.split(b"\r\n")[0]
        self.n = 0

    def _recv(self, n):
        buf = b""
        while len(buf) < n:
            buf += self.s.recv(n - len(buf))
        return buf

    def call(self, method, **params):
        self.n += 1
        data = json.dumps({"id": self.n, "method": method, "params": params}).encode()
        mask = os.urandom(4)
        head = bytes([0x81, 0x80 | len(data)]) if len(data) < 126 else bytes([0x81, 0xFE]) + len(data).to_bytes(2, "big")
        self.s.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))
        while True:
            msg, fin = b"", False
            while not fin:
                b0, b1 = self._recv(2)
                n = b1 & 0x7F
                n = int.from_bytes(self._recv({126: 2, 127: 8}[n]), "big") if n >= 126 else n
                msg, fin = msg + self._recv(n), bool(b0 & 0x80)
            reply = json.loads(msg)
            if reply.get("id") == self.n:
                return reply.get("result", {})

    def eval(self, expr):
        return self.call("Runtime.evaluate", expression=expr, returnByValue=True)["result"].get("value")


def test_ui_in_headless_chrome(url, tmp_path):
    exe = _chrome()
    if exe is None:
        pytest.skip("no Chrome or Chromium on PATH")
    prof = tmp_path / "profile"
    proc = subprocess.Popen([exe, "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars",
                             f"--user-data-dir={prof}", f"--window-size={WIDTH},900", "--remote-debugging-port=0",
                             url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        port_file, deadline = prof / "DevToolsActivePort", time.monotonic() + 30
        while not port_file.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        port = int(port_file.read_text().split()[0])
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list") as r:
            page = next(t for t in json.load(r) if t["type"] == "page")
        cdp = _Cdp(page["webSocketDebuggerUrl"])  # a headless window is at least 500 px: emulate the phone
        cdp.call("Emulation.setDeviceMetricsOverride", width=WIDTH, height=900, deviceScaleFactor=2, mobile=True)
        deadline = time.monotonic() + 30
        while cdp.eval("document.querySelectorAll('#grid .cell').length") != 10 and time.monotonic() < deadline:
            time.sleep(0.2)
        assert cdp.eval("document.querySelectorAll('#grid .cell').length") == 10
        assert cdp.eval("[...document.querySelectorAll('.panel .basis')].map(e => e.textContent)") == ["software model"] * 5
        assert cdp.eval("[...document.querySelectorAll('#backend option')].map(e => e.value)") == ["math", "rtl"]
        assert cdp.eval("[innerWidth, document.documentElement.scrollWidth]") == [WIDTH, WIDTH]
        assert cdp.eval("document.querySelectorAll('#graphview .node canvas.mini').length") == 3  # the graph
        assert cdp.eval("document.querySelector('.node.sel').dataset.block") == "rx"     # its panels below
        cdp.eval("document.querySelector('#grid .cell.differs').click()")
        assert "first differing byte 17" in cdp.eval("document.querySelector('#detail').textContent")
        time.sleep(0.5)  # let the last animation frame paint
        shot = cdp.call("Page.captureScreenshot", format="png", captureBeyondViewport=True)
        _shot(tmp_path).write_bytes(base64.b64decode(shot["data"]))
    finally:
        proc.kill()
        proc.wait(10)


def test_stage_refresh_reuses_painted_canvases(tmp_path):
    exe = _chrome()
    if exe is None:
        pytest.skip("no Chrome or Chromium on PATH")

    def frames(backend):
        yield ("session", {"backend": "math", "backends": {"math": {}},
                           "graph": {"blocks": [{"name": "rx", "inside": True}], "edges": []}}, None)
        points = np.arange(4, dtype=np.float32)
        yield ("correlation", {"block": "rx", "basis": "model", "packet": 3, "shape": [4], "dtype": "f32"},
               points.tobytes())

    def api(method, path, query):
        if path == "/api/rx/graph":
            return 200, {"nodes": [{"id": "detect", "label": "Detection", "function": "Detect the preamble"}],
                         "edges": [], "lease": "recorded", "traces": False}
        if path == "/api/rx/minis":
            return 200, {"minis": {}, "rtl": {}}
        if path == "/api/rx/view":
            packet = int(query["packet"][0])
            return 200, {"lease": "recorded", "views": [
                {"kind": "series", "basis": "model", "title": "Metric", "data": [packet, 0, -packet, 1], "n": 8, "step": 2},
                {"kind": "subcarriers", "basis": "model", "title": "Estimate", "mag": [0, 1, packet], "phase": [0, 1, 2]},
            ]}

    srv = server.make_server(frames, port=0, api=api, control=lambda _: {})
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    profile = tmp_path / "stage-profile"
    proc = subprocess.Popen([exe, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={profile}",
                             "--remote-debugging-port=0", f"http://127.0.0.1:{srv.server_port}/"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def wait_for(predicate):
        deadline = time.monotonic() + 12
        while not predicate():
            assert time.monotonic() < deadline, "stage plot did not become ready"
            time.sleep(0.05)

    try:
        port_file = profile / "DevToolsActivePort"
        wait_for(port_file.is_file)
        port = int(port_file.read_text().splitlines()[0])
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as r:
            tab = next(t for t in json.load(r) if t["type"] == "page")
        cdp = _Cdp(tab["webSocketDebuggerUrl"])
        wait_for(lambda: cdp.eval("document.querySelector('#status')?.textContent.includes('packet 3')"))
        cdp.eval("document.querySelector('.node[data-block=rx] button.open:not(.code-toggle)').click()")
        wait_for(lambda: cdp.eval("!!Sub.graph()"))
        cdp.eval("Sub.pick('detect')")
        wait_for(lambda: cdp.eval("!!document.querySelector('#in-panels canvas')?.plotBox"))
        assert cdp.eval("document.querySelector('#in-name').textContent") == "Detection, packet 3"
        refreshed = cdp.call("Runtime.evaluate", awaitPromise=True, returnByValue=True, expression="""
          (async () => {
            const root = document.querySelector('#in-panels');
            const old = Array.from(root.querySelectorAll('canvas'));
            const gutter = old[0].plotBox.L, pixels = old[0].toDataURL();
            S.pick = 77;
            await Inside.pick('detect', true);
            const current = Array.from(root.querySelectorAll('canvas'));
            return {
              same: old.length === 3 && current.length === 3 && old.every((c, i) => c === current[i]),
              painted: current.every(c => c.width === Math.round(c.clientWidth * devicePixelRatio) && c.plotBox),
              changed: current[0].toDataURL() !== pixels,
              gutter: current[0].plotBox?.L === gutter,
              captions: root.querySelectorAll('.caption').length,
              packet: document.querySelector('#in-name').textContent,
            };
          })()
        """)["result"].get("value")
        assert refreshed == {"same": True, "painted": True, "changed": True, "gutter": True,
                             "captions": 2, "packet": "Detection, packet 77"}
        cdp.s.close()
    finally:
        proc.kill()
        proc.wait(10)
        srv.shutdown()
        srv.server_close()


def test_open_block_stage_knobs_follow_session_messages(tmp_path):
    """A non-rx block opened into its stage graph: a session message that moves one of its stage knobs re-renders
    the knob (the quiet view refreshes keep the panels and never call tuning(); review 2026-12-15, fix 4)."""
    exe = _chrome()
    if exe is None:
        pytest.skip("no Chrome or Chromium on PATH")
    knob = {"name": "gain", "label": "Gain", "type": "bool", "stage": "s1", "value": False, "default": False}
    graph = {"blocks": [{"name": "rx", "inside": True}, {"name": "tx", "inside": True, "knobs": [knob]}], "edges": []}

    def frames(backend):
        yield ("session", {"backend": "math", "backends": {"math": {}}, "graph": graph}, None)
        yield ("correlation", {"block": "rx", "basis": "model", "packet": 3, "shape": [4], "dtype": "f32"},
               np.arange(4, dtype=np.float32).tobytes())

    def api(method, path, query):
        if path == "/api/tx/graph":
            return 200, {"nodes": [{"id": "s1", "label": "Stage one", "function": "Scale"}], "edges": [],
                         "lease": "recorded", "traces": False}
        if path == "/api/tx/minis":
            return 200, {"minis": {}, "rtl": {}}
        if path == "/api/tx/view":
            return 200, {"lease": "recorded", "views": []}

    srv = server.make_server(frames, port=0, api=api, control=lambda _: {})
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    profile = tmp_path / "knob-profile"
    proc = subprocess.Popen([exe, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={profile}",
                             "--remote-debugging-port=0", f"http://127.0.0.1:{srv.server_port}/"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def wait_for(predicate, what):
        deadline = time.monotonic() + 12
        while not predicate():
            assert time.monotonic() < deadline, what
            time.sleep(0.05)

    switch = "document.querySelector('#in-knobs [data-knob=gain] .switch')?.getAttribute('aria-checked')"
    try:
        port_file = profile / "DevToolsActivePort"
        wait_for(port_file.is_file, "no DevTools port")
        port = int(port_file.read_text().splitlines()[0])
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as r:
            tab = next(t for t in json.load(r) if t["type"] == "page")
        cdp = _Cdp(tab["webSocketDebuggerUrl"])
        wait_for(lambda: cdp.eval("document.querySelector('#status')?.textContent.includes('packet 3')"), "no stream")
        cdp.eval("Inside.open('tx', 'TX')")
        wait_for(lambda: cdp.eval("!!Sub.graph()"), "no stage graph")
        cdp.eval("Sub.pick('s1')")
        wait_for(lambda: cdp.eval(switch) == "false", "the stage knob was not drawn")
        moved = {"backend": "math", "backends": {"math": {}},
                 "graph": {**graph, "blocks": [graph["blocks"][0], {**graph["blocks"][1], "knobs": [{**knob, "value": True}]}]}}
        same = {"backend": "math", "backends": {"math": {}}, "graph": graph}
        cdp.eval(f"onSession({json.dumps(same)})")      # the stream's next loop: the same values, nothing moves
        assert cdp.eval(switch) == "false"
        cdp.eval(f"onSession({json.dumps(moved)})")
        wait_for(lambda: cdp.eval(switch) is not None, "the stage knob vanished")
        assert cdp.eval(switch) == "true"
        cdp.s.close()
    finally:
        proc.kill()
        proc.wait(10)
        srv.shutdown()
        srv.server_close()


# Every legend swatch in a panel's caption is a colour its plot draws (review 3, finding 4: the L-LTF swatch was
# magenta while its line was orange): each swatch's computed colour is found on the panel's canvas.
LEGEND_DRAWN = """(() => { const bad = []; let checked = 0;
  for (const p of document.querySelectorAll('.panel')) {
    const keys = [...p.querySelectorAll('.caption i.key')], cv = p.querySelector('canvas');
    if (!keys.length) continue;
    if (!cv || !cv.width) { bad.push(`${p.dataset.block}/${p.dataset.view}: a legend and no plot`); continue; }
    const px = cv.getContext('2d').getImageData(0, 0, cv.width, cv.height).data;
    for (const k of keys) {
      const m = (getComputedStyle(k).backgroundColor.match(/[0-9.]+/g) || []).map(Number);
      let hit = 0;
      for (let i = 0; i < px.length && hit <= 20; i += 4)
        if (px[i + 3] > 200 && Math.abs(px[i] - m[0]) + Math.abs(px[i + 1] - m[1]) + Math.abs(px[i + 2] - m[2]) < 12) hit++;
      checked++;
      if (hit <= 20) bad.push(`${p.dataset.block}/${p.dataset.view}: swatch rgb(${m.slice(0, 3)}) not on its plot`);
    } }
  return {checked, bad}; })()"""


def test_legend_swatches_are_the_colours_their_lines_are_drawn_in(url, tmp_path):
    exe = _chrome()
    if exe is None:
        pytest.skip("no Chrome or Chromium on PATH")
    prof = tmp_path / "profile"
    proc = subprocess.Popen([exe, "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars",
                             f"--user-data-dir={prof}", "--window-size=1280,900", "--remote-debugging-port=0", url],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        port_file, deadline = prof / "DevToolsActivePort", time.monotonic() + 30
        while not port_file.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        port = int(port_file.read_text().split()[0])
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list") as r:
            page = next(t for t in json.load(r) if t["type"] == "page")
        cdp = _Cdp(page["webSocketDebuggerUrl"])
        deadline = time.monotonic() + 30
        while cdp.eval("document.querySelectorAll('#grid .cell').length") != 10 and time.monotonic() < deadline:
            time.sleep(0.2)
        time.sleep(0.5)  # let the last animation frame paint
        got = cdp.eval(LEGEND_DRAWN)
        assert got["checked"] >= 2 and not got["bad"], got
    finally:
        proc.kill()
        proc.wait(10)


def test_a_sideways_zoom_step_row_shows_more_lies_beyond(url, tmp_path):
    """Phone 390 (review 3, finding 5): the large view's zoom steps, one row wider than the screen, cue that more steps
    lie beyond (tests/ui_audit_layout.py STEPS_CUED), and scrolling reaches the last."""
    import sys
    sys.path.insert(0, str(Path(__file__).parent))
    from ui_audit_layout import STEPS_CUED
    exe = _chrome()
    if exe is None:
        pytest.skip("no Chrome or Chromium on PATH")
    prof = tmp_path / "profile"
    proc = subprocess.Popen([exe, "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars",
                             f"--user-data-dir={prof}", "--window-size=500,900", "--remote-debugging-port=0", url],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        port_file, deadline = prof / "DevToolsActivePort", time.monotonic() + 30
        while not port_file.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        port = int(port_file.read_text().split()[0])
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list") as r:
            page = next(t for t in json.load(r) if t["type"] == "page")
        cdp = _Cdp(page["webSocketDebuggerUrl"])
        cdp.call("Emulation.setDeviceMetricsOverride", width=390, height=844, deviceScaleFactor=2, mobile=True)
        deadline = time.monotonic() + 30
        while cdp.eval("document.querySelectorAll('#grid .cell').length") != 10 and time.monotonic() < deadline:
            time.sleep(0.2)
        names = ["L-STF", "L-LTF", "L-SIG", "HT-SIG", "HT-STF", "HT-LTF", "Data"]   # the fields of an HT-MF packet
        got = cdp.eval("(() => { Zoom.onSteps(() => %s.map((n, i) => ({name: n, x0: i / 7, x1: (i + 1) / 7})));"
                       " Zoom.open('rx', 'correlation'); const p = document.querySelector('.zoom-view');"
                       " const out = (%s)(p); Zoom.close(); return out; })()" % (json.dumps(names), STEPS_CUED))
        assert got is not None and got["last"] == "Data" and got["ok"], got
    finally:
        proc.kill()
        proc.wait(10)


def test_a_withheld_glance_falls_back_to_the_next_view_or_says_why(tmp_path):
    """Review 3, finding 1: a block whose glance view the backend withholds shows its next offered view (tx: the
    envelope withheld, the spectrum drawn), or, when it withholds every view, the reason in words (rx); the badges name
    what is shown (tests/ui_audit_glance.py DRAWN and BADGES, the public audit's per-backend check)."""
    import sys
    sys.path.insert(0, str(Path(__file__).parent))
    from ui_audit_glance import BADGES, DRAWN
    exe = _chrome()
    if exe is None:
        pytest.skip("no Chrome or Chromium on PATH")
    rng = np.random.default_rng(3)
    x = np.exp(2j * np.pi * 0.1 * np.arange(1600)) + 0.1 * rng.standard_normal(1600)
    s = compute.spectrum(x)

    def frames(backend=None):
        yield ("session", {"graph": {"blocks": [{"name": "tx", "views": ["envelope", "spectrum"]},
                                                {"name": "rx", "views": ["constellation"]}], "edges": []},
                           "backend": "board", "backends": {"board": {}}}, None)
        for i in range(3):
            base = {"packet": i, "t": i * 1600}
            yield ("envelope", {**base, "block": "tx", "basis": "model", "withheld": "the recording kept no samples"}, None)
            yield ("spectrum", {**base, "block": "tx", "basis": "model", "dtype": "f32", "shape": list(s.shape)}, s.tobytes())
            yield ("constellation", {**base, "block": "rx", "basis": "board", "withheld": "the board sends no symbols"}, None)

    srv = server.make_server(frames, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    prof = tmp_path / "profile"
    proc = subprocess.Popen([exe, "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars",
                             f"--user-data-dir={prof}", "--window-size=1280,900", "--remote-debugging-port=0",
                             f"http://127.0.0.1:{srv.server_port}/"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        port_file, deadline = prof / "DevToolsActivePort", time.monotonic() + 30
        while not port_file.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        port = int(port_file.read_text().split()[0])
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list") as r:
            page = next(t for t in json.load(r) if t["type"] == "page")
        cdp = _Cdp(page["webSocketDebuggerUrl"])
        deadline = time.monotonic() + 30
        while not cdp.eval("!!(S.blocks.tx && S.blocks.tx.views.spectrum)") and time.monotonic() < deadline:
            time.sleep(0.2)
        time.sleep(1.0)  # let the last animation frame paint
        blank, wrong = cdp.eval(DRAWN), cdp.eval(BADGES)
        assert blank == [] and wrong == [], (blank, wrong)
        assert cdp.eval("document.querySelector('.node[data-block=tx] canvas.mini').dataset.view") == "spectrum"
        assert "the board sends no symbols" in cdp.eval("document.querySelector('.node[data-block=rx]').textContent")
    finally:
        proc.kill()
        proc.wait(10)
        srv.shutdown()
        srv.server_close()


def test_an_all_unavailable_tiles_glance_says_why_and_the_tally_is_the_headers(tmp_path):
    """Review 4 (a), in the browser: a block whose every tile is ``unavailable`` shows its reason in words in the
    glance's place, never an empty grid; the packet grid's tally is the session header's count (``tally``) while the
    run's rows are still missing (2 of 6 arrived), never a smaller run."""
    exe = _chrome()
    if exe is None:
        pytest.skip("no Chrome or Chromium on PATH")
    why = "this backend sends the FCS verdicts only"
    tally = {"packets": 6, "counts": {"equal": 5, "missing": 1}, "vs": None}

    def frames(backend=None):
        yield ("session", {"graph": {"blocks": [{"name": "mac_rx", "views": ["tiles"]},
                                                {"name": "compare", "views": ["packets"]}], "edges": []},
                           "backend": "rtl", "backends": {"rtl": {}}, "tally": tally}, None)
        for i in range(2):
            base = {"packet": i, "t": i * 1600, "basis": "RTL"}
            yield ("tiles", {**base, "block": "mac_rx", "tile": {"index": i, "status": "unavailable", "why": why}}, None)
            row = compute.packet_row(i, {"mcs": 0, "length": 100}, b"\x01" * 100, b"\x01" * 100, True, "RTL")
            yield ("packets", {**base, "block": "compare", "row": row}, None)

    srv = server.make_server(frames, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    prof = tmp_path / "profile"
    proc = subprocess.Popen([exe, "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars",
                             f"--user-data-dir={prof}", "--window-size=1280,900", "--remote-debugging-port=0",
                             f"http://127.0.0.1:{srv.server_port}/"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        port_file, deadline = prof / "DevToolsActivePort", time.monotonic() + 30
        while not port_file.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        port = int(port_file.read_text().split()[0])
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list") as r:
            page = next(t for t in json.load(r) if t["type"] == "page")
        cdp = _Cdp(page["webSocketDebuggerUrl"])
        deadline = time.monotonic() + 30
        while not cdp.eval("S.rows.size >= 2 && !!(S.blocks.mac_rx && S.blocks.mac_rx.views.tiles)") \
                and time.monotonic() < deadline:
            time.sleep(0.2)
        time.sleep(1.0)  # let the last animation frame paint
        node = cdp.eval("(() => { const n = document.querySelector('.node[data-block=mac_rx] .mini-why');"
                        " return n && !n.hidden ? n.textContent : null; })()")
        assert node and why in node, f"an all-unavailable tiles glance drew a grid, not words: {node!r}"
        assert cdp.eval("S.rows.size") == 2
        cdp.eval("select('compare')")                # the packets panel, its grid filled from the rows played
        time.sleep(0.5)
        text = cdp.eval("document.querySelector('#tally').textContent")
        assert text.startswith("| 6 packets:") and "so far" not in text, text
    finally:
        proc.kill()
        proc.wait(10)
        srv.shutdown()
        srv.server_close()
