# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""While a new run's stream has not spoken, the page says that it is loading it (a visitor's finding, 25 Dec 2026): for 1 to 12 s
after a backend or preset change it said only "connected" over an empty panel, like a dead page."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
RUN = r"""
const vm = require("vm"), fs = require("fs"), app = fs.readFileSync(process.argv[1] + "/app.js", "utf8");
const cut = (head, end) => { const i = app.indexOf(head); if (i < 0) throw new Error("no " + head); return app.slice(i, app.indexOf(end, i) + end.length); };
const status = [], made = { textContent: "", get isConnected() { return panels.kids.includes(made); } }, panels = { style: {}, offsetHeight: 700, kids: ["the old run's panel"], replaceChildren(...k) { this.kids = k; } };
class WebSocket { constructor() { ctx.last = this; this.readyState = 0; } close() {} send() {} }
WebSocket.OPEN = 1;
const none = () => {}, S = { unsent: new Map(), sel: "a", spec: { a: {} } };
const ctx = { S, WebSocket, URLSearchParams, VISITOR: "v", location: { protocol: "http:", host: "h", pathname: "/", search: "" }, sock: null, queued: 0, send: none,
  $: (q) => (q === "#panels" ? panels : q === "#run-wait" ? (made.isConnected ? made : null) : q === "#status" ? { set textContent(t) { status.push(t); } } : { value: "1", hidden: false }), document: { createElement: () => made }, waits: none, adrift: none, heard: none, decode: (d) => [d], handle: () => ctx.select(),      // (the page's own: the first message builds the open block's panels)
  select: () => { panels.replaceChildren("the new run's panel"); }, reset: (keep) => { if (!keep) { S.sel = null; panels.replaceChildren(); } }, Presence: { say: none, opened: none, closed: () => true } };
vm.createContext(ctx); vm.runInContext(cut("function connect(", "\n}\n") + cut("function setStatus(", "}\n"), ctx);
const text = () => panels.kids.map((k) => (typeof k === "string" ? k : k.textContent)).join("");
const out = {}, now = () => [status[status.length - 1], text()];
ctx.connect("math"); out.asked = now(); ctx.last.onopen(); out.open = now(); ctx.last.onmessage({ data: { view: "session" } }); out.spoke = text();
S.sel = "a"; ctx.connect("math", true); ctx.last.onopen(); out.reopened = now();
S.sel = "a"; ctx.connect("math"); ctx.Presence.closed = () => { ctx.setStatus("waiting for a place"); return true; }; ctx.last.onclose({ code: 1013 }); out.full = now();
ctx.connect("math", true); out.again = text(); ctx.last.onmessage({ data: { view: "session" } }); out.came = text();
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(NODE is None, reason="no node here")
def test_the_page_says_it_is_loading_until_the_run_speaks_or_why_none_comes():
    out = subprocess.run([NODE, "-e", RUN, str(ROOT / "web")], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-1200:]
    got = json.loads(out.stdout)
    loading = ["loading the run", "Loading the run."]
    assert got["asked"] == got["open"] == loading and got["spoke"] == "the new run's panel"
    assert got["reopened"] == ["connected", "the new run's panel"]        # a lost link found again: what was on screen stays
    assert got["full"] == ["waiting for a place", "No run yet: waiting for a place."]      # no run is coming: the reason, not a promise
    assert got["again"] == "Loading the run." and got["came"] == "the new run's panel"


PLACE = r"""
const vm = require("vm"), fs = require("fs"), app = fs.readFileSync(process.argv[1] + "/app.js", "utf8");
const from = app.indexOf("const PLACE_S"), code = app.slice(from, app.indexOf("\n}\n", app.indexOf("function keepPlace(")) + 3), due = [];
let now = 0, waiting = true;
const ctx = { window: { scrollY: 900, innerHeight: 800 }, $: (q) => (q === "#run-wait" ? (waiting ? {} : null) : { getBoundingClientRect: () => ({ top: 60 }), children: [{ getBoundingClientRect: () => ({ height: 500, bottom: 600 }) }] }),
  setTimeout: (f, ms) => { due.push({ at: now + ms, f }); return due.length; }, clearTimeout: () => {} };
vm.createContext(ctx); vm.runInContext(code + ";globalThis.kept = () => place != null;", ctx);
const until = (t) => { for (;;) { due.sort((a, b) => a.at - b.at); if (!due.length || due[0].at > t) break; const d = due.shift(); now = d.at; d.f(); } now = t; return ctx.kept(); };
ctx.keepPlace(); const out = [until(4000), until(20000)]; waiting = false; out.push(until(23000), until(26500));
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(NODE is None, reason="no node here")
def test_a_readers_place_is_kept_until_the_run_is_there_however_slow():
    """It was kept for 5 s from the click: a run that took longer moved what was read by some 400 pixels on a phone."""
    out = subprocess.run([NODE, "-e", PLACE, str(ROOT / "web")], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-1200:]
    assert json.loads(out.stdout) == [True, True, True, False]        # 4 s and 20 s into a slow load; 3 s and 6.5 s after the run came
