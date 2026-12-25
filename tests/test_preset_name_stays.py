# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""A chosen preset's name stays from the pick on (a visitor's finding, 24 Dec 2026): the server's answer unlocked the menu,
and until the next stream's header, seconds later on a busy machine, it named the old preset again."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
RUN = r"""
const vm = require("vm"), fs = require("fs");
const els = {}, el = (id) => els[id] ||= { id, value: "", textContent: "", title: "", hidden: false, kids: [], classList: { s: new Set(),
  toggle(c, on) { on ? this.s.add(c) : this.s.delete(c); }, add(c) { this.s.add(c); }, remove(c) { this.s.delete(c); }, contains(c) { return this.s.has(c); } },
  replaceChildren(...k) { this.kids = k; }, append(...k) { this.kids.push(...k); }, addEventListener() {}, setAttribute() {}, remove() {}, querySelector() { return null; } };
const server = { running: "old" }, seen = [], held = [];
const answer = () => ({ ok: true, json: async () => ({ presets: [{ name: "old", title: "Old", description: "the old one" }, { name: "new", title: "New", description: "the new one" }], running: server.running }) });
const ctx = { console, S: { header: { unit: "step" } }, $: (q) => el(q), api: (p) => p, setTimeout, clearTimeout,
  document: { createElement: (t) => el(t + Math.random()), querySelector: (q) => el(q) },
  fetch: async () => { const a = answer(); if (ctx.slow) await new Promise((r) => held.push(r)); return a; },
  ChainEdit: { applyPreset: async (name) => { const good = !ctx.refuse; if (good) server.running = name; return good ? { state: "ready", preset: name, title: name } : { state: "refused", message: "no" }; }, preset: () => null, pending: () => false } };
ctx.window = ctx; vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8") + "\n;globalThis.CP = ChainPresets;", ctx);
const look = (at) => seen.push([at, el("#ge-preset").value]), rest = () => new Promise((r) => setTimeout(r, 5));
(async () => {
  ctx.CP.standalone(true); await rest(); ctx.CP.sync(); await rest(); look("start");
  if (process.argv[2] === "late") { ctx.slow = true; ctx.CP.standalone(true); }        // a listing asked for before the pick, answered after it
  if (process.argv[2] === "refused") ctx.refuse = true;
  const p = ctx.CP.pick("new"); look("picked"); await p; look("answered");
  ctx.slow = false; held.forEach((r) => r()); await rest(); look("later");
  console.log(JSON.stringify(seen));
})();
"""


@pytest.mark.skipif(NODE is None, reason="no node here")
@pytest.mark.parametrize("case,after", [("plain", "new"), ("late", "new"), ("refused", "old")])
def test_the_menu_names_the_preset_that_was_picked(case, after):
    out = subprocess.run([NODE, "-e", RUN, str(ROOT / "web/chain_presets.js"), case], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-800:]
    assert json.loads(out.stdout) == [["start", "old"], ["picked", "new"], ["answered", after], ["later", after]]
