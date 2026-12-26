# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Backend, preset and speed, chosen in every order and each before, during or after the others load: the page ends on what was
chosen last of each, in the menus and in the stream. The same kind of fault came back once after a fix of one order (visitors'
findings, 24 and 25 Dec 2026), so the class is held here. The page's own code runs against a small model of the server: a
stream speaks, and a preset answers, some time after it was asked for, and either may be the slower. The time is the
test's own (each play has its clock), so a busy machine changes nothing."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
RUN = r"""
const vm = require("vm"), fs = require("fs"), web = process.argv[1], read = (f) => fs.readFileSync(web + "/" + f, "utf8");
const cut = (src, head, end) => { const i = src.indexOf(head); if (i < 0) throw new Error("no " + head); return src.slice(i, src.indexOf(end, i) + end.length); };
const app = read("app.js"), draw = read("draw.js");
const code = [read("chain_presets.js"), cut(app, "function connect(", "\n}\n"), cut(app, "function setKnob(", "\n}\n"), cut(app, "function send(", "}\n"),
  cut(read("chain_edit.js"), "  async function change(", "\n  }\n"), cut(read("chain_edit.js"), "  async function applyPreset(", "\n  }\n"),
  "function menu(h, names) { const sel = $('#backend'), backends = names;\n" + (app.includes("const shown = ChainPresets.wanted()") ? cut(app, "  const shown = ChainPresets.wanted()", "\n") : "") + cut(app, "  sel.value = names.includes(", "\n") + "}",
  cut(draw, '$("#speed").addEventListener("change"', "\n"), cut(draw, '$("#backend").addEventListener("change"', "\n"), "globalThis.CP = ChainPresets;"].join("\n");

function clock() {      // the next timer runs once everything the last one set off has settled
  let now = 0, n = 0; const due = [];
  const later = (f, ms) => { due.push({ at: now + ms, n: n++, f }); };
  return { later, wait: (ms) => new Promise((r) => later(r, ms)), run: async (p) => {
    let over = false, failed = null; p.then(() => { over = true; }, (e) => { over = true; failed = e; });
    for (;;) { await new Promise((r) => setImmediate(r)); if (over) break;
      due.sort((a, b) => a.at - b.at || a.n - b.n); const d = due.shift(); if (!d) throw new Error("nothing left to wait for"); now = d.at; d.f(); }
    if (failed) throw failed; return p; } };
}

async function play(steps, slow, address, { later, wait }) {
  const els = {}, el = (id) => els[id] ||= { id, style: {}, offsetHeight: 0, value: "", textContent: "", title: "", options: [], on: {}, classList: { toggle() {}, add() {}, remove() {}, contains() { return false; } },
    replaceChildren() {}, append() {}, addEventListener(t, f) { this.on[t] = f; }, setAttribute() {}, remove() {} };
  const server = { backend: "math", preset: "old", stream: null }, STREAM = slow === "stream" ? 30 : 8, PRESET = slow === "stream" ? 8 : 30;
  class WebSocket {
    constructor(url) {
      const q = new URL(url).searchParams, me = this;
      Object.assign(this, { readyState: 0, rate: Number(q.get("rate")), backend: q.get("backend") });
      later(() => { if (me.readyState === 3) return; me.readyState = 1; me.onopen && me.onopen();
        later(() => { server.backend = me.backend = me.backend || server.backend; if (me.readyState !== 1) return; server.stream = me; me.onmessage && me.onmessage({ data: { view: "session", backend: me.backend } }); }, STREAM); }, 6);
    }
    send(t) { const c = JSON.parse(t); if (this.readyState === 1 && c.cmd === "rate") this.rate = c.value; }
    close() { this.readyState = 3; }
  }
  WebSocket.OPEN = 1;
  const none = () => {}, S = { header: { backend: "math" }, streaming: true, refusedBackends: {}, unsent: new Map(), sent: new Map(), spec: {}, knobs: {} };
  const ctx = { console, S, $: el, WebSocket, URLSearchParams, URL, VISITOR: "v", api: (p) => p, location: { protocol: "http:", host: "h", pathname: "/", search: address }, sock: null, queued: 0, lastApply: null, preset: null,
    reset: none, waits: none, adrift: none, heard: none, unsay: none, note: none, setStatus: none, giveUp: () => { S.changing = null; }, resend: none, asking: (f) => f(), decode: (d) => [d, null],
    Presence: { say: none, opened: none, closed: () => true }, document: { createElement: () => el("made"), querySelector: el },
    call: async () => { await wait(PRESET); server.preset = "new"; return [200, { state: "ready", preset: "new", title: "New", backend: server.backend, not_on: {}, backends: ["math", "rtl"] }]; },
    fetch: async () => { await wait(2); return { ok: true, json: async () => ({ presets: [{ name: "old", title: "Old" }, { name: "new", title: "New" }], running: server.preset }) }; },
    handle: (h) => { if (h.view !== "session") return; S.header = { backend: h.backend }; ctx.menu(h, ["math", "rtl"]); ctx.CP.sync(); } };
  el("#backend").value = "math"; el("#backend").options = [{ value: "math" }, { value: "rtl" }]; el("#speed").value = address ? "4" : "1";
  ctx.window = ctx; vm.createContext(ctx);
  ctx.ChainEdit = { preset: () => null, pending: () => false, applyPreset: (n) => ctx.applyPreset(n) };
  vm.runInContext(code, ctx);
  ctx.connect(null); await ctx.CP.load(); ctx.CP.standalone(true); await wait(60);
  const choose = (id, v) => { const e = el(id); if (e.disabled) throw new Error(id + " is locked"); e.value = v; e.on.change({ target: e }); };
  const act = { rtl: () => choose("#backend", "rtl"), math: () => choose("#backend", "math"), preset: () => ctx.CP.pick("new"), speed: () => choose("#speed", "2") };
  for (const [what, gap] of steps) { await wait(gap); act[what](); }
  await wait(200);
  return { backend: [el("#backend").value, server.stream.backend], speed: [Number(el("#speed").value), server.stream.rate], preset: [el("#ge-preset").value, server.preset] };
}

(async () => {
  const orders = [["rtl", "preset", "speed"], ["rtl", "speed", "preset"], ["preset", "rtl", "speed"], ["preset", "speed", "rtl"], ["speed", "rtl", "preset"], ["speed", "preset", "rtl"],
    ["rtl", "preset", "math"], ["rtl", "math", "preset"], ["preset", "rtl", "math"]], gaps = [0, 3, 15, 90], all = [];
  for (const o of orders) for (const a of gaps) for (const b of gaps) for (const slow of ["stream", "preset"]) for (const address of ["", "?rate=4"]) all.push([o, a, b, slow, address]);
  const wrong = [];
  let next = 0;
  while (next < all.length) {
    const [o, a, b, slow, address] = all[next++], time = clock(), got = await time.run(play([[o[0], 0], [o[1], a], [o[2], b]], slow, address, time));
    const be = o.filter((x) => x === "rtl" || x === "math").pop(), rate = o.includes("speed") ? 2 : address ? 4 : 1, want = { backend: [be, be], speed: [rate, rate], preset: ["new", "new"] };
    for (const k in want) if (JSON.stringify(got[k]) !== JSON.stringify(want[k])) wrong.push(`${k}: menu, stream ${got[k]} and not ${want[k][0]}; ${o} gaps ${a}, ${b} ms, slow ${slow} ${address}`);
  }
  console.log(JSON.stringify({ tried: all.length, wrong }));
})();
"""


@pytest.mark.skipif(NODE is None, reason="no node here")
def test_every_order_of_backend_preset_and_speed_ends_on_what_was_chosen():
    out = subprocess.run([NODE, "-e", RUN, str(ROOT / "web")], capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-1500:]
    got = json.loads(out.stdout)
    assert got["tried"] == 9 * 4 * 4 * 2 * 2 and not got["wrong"], f"{len(got['wrong'])} wrong: " + "\n".join(got["wrong"][:12])
