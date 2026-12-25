# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""A backend chosen while a preset is still loading is kept (a visitor's finding, 25 Dec 2026): the preset's answer reopened the
stream on the old backend and the menu jumped back, without a word. The choice now waits for the preset and then runs. So
does a backend chosen just before the preset, while its own stream has not spoken yet: the server still names the old one."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
RUN = r"""
const vm = require("vm"), fs = require("fs");
const web = process.argv[1], els = {}, opened = [];
const el = (id) => els[id] ||= { id, value: "", textContent: "", title: "", options: [], classList: { toggle() {}, add() {}, remove() {}, contains() { return false; } },
  replaceChildren() {}, append() {}, addEventListener() {}, setAttribute() {}, remove() {} };
el("#backend").value = "math"; el("#backend").options = [{ value: "math" }, { value: "rtl" }];
let answer;
const ctx = { console, S: { header: { backend: "math" }, streaming: true, refusedBackends: {} }, $: (q) => el(q), api: (p) => p, unsay() {}, setStatus() {}, note() {},
  connect: (b) => { opened.push(b); }, document: { createElement: () => el("made"), querySelector: (q) => el(q) },
  fetch: async () => ({ ok: true, json: async () => ({ presets: [{ name: "old", title: "Old" }, { name: "new", title: "New" }], running: "old" }) }),
  ChainEdit: { preset: () => null, pending: () => false, applyPreset: async (name) => { const good = await new Promise((r) => { answer = r; });
    const be = process.argv[5] ? "math" : ctx.S.server || "math"; if (good) { el("#backend").value = be; ctx.connect(be); }          // as chain_edit.js: the stream reopens on the backend the preset began with
    return good ? { state: "ready", preset: name, title: name, backend: be, keeps_backend: !process.argv[5] } : { state: "refused", message: "no" }; } } };
ctx.window = ctx; vm.createContext(ctx);
const app = fs.readFileSync(web + "/app.js", "utf8"), from = app.indexOf("function setKnob(");
vm.runInContext(fs.readFileSync(web + "/chain_presets.js", "utf8") + "\n" + app.slice(from, app.indexOf("\n}\n", from) + 3) + "\n;globalThis.CP = ChainPresets;", ctx);
const rest = () => new Promise((r) => setTimeout(r, 5));
(async () => {
  await ctx.CP.load(); await rest();
  if (process.argv[4] === "before") { ctx.S.asked = "rtl"; el("#backend").value = "rtl"; }      // connect("rtl") was called; the header on screen is still math's
  const p = ctx.CP.pick("new"); await rest();
  for (const b of process.argv[3].split(",").filter(Boolean)) ctx.setKnob("rx", "backend", b);
  const during = [...opened]; answer(process.argv[2] === "good"); await p; await rest();
  ctx.S.server = ctx.S.header.backend = ctx.S.asked = opened[opened.length - 1] || "math";      // the page and the server agree again
  const once = opened.length; const q = ctx.CP.pick("old"); await rest(); answer(true); await q; await rest();      // the choice is spent: a later preset does not repeat it
  console.log(JSON.stringify({ during, after: opened.slice(0, once), menu: el("#backend").value, next: opened.slice(once) }));
})();
"""


@pytest.mark.skipif(NODE is None, reason="no node here")
@pytest.mark.parametrize("answer,chosen,after", [("good", "rtl", ["math", "rtl"]), ("good", "rtl,math", ["math", "math"]), ("good", "", ["math"]), ("refused", "rtl", ["rtl"])])
def test_a_backend_chosen_while_a_preset_loads_runs_after_it(answer, chosen, after):
    out = subprocess.run([NODE, "-e", RUN, str(ROOT / "web"), answer, chosen], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-800:]
    got = json.loads(out.stdout)
    assert got["during"] == [] and got["after"] == after and got["next"] == [after[-1]]


@pytest.mark.skipif(NODE is None, reason="no node here")
@pytest.mark.parametrize("names,after", [("", ["math", "rtl"]), ("own", ["math"])])      # a preset that names its backend itself (a chain, or one that starts on the model)
def test_a_backend_chosen_just_before_a_preset_is_kept(names, after):
    out = subprocess.run([NODE, "-e", RUN, str(ROOT / "web"), "good", "", "before", names], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-800:]
    assert json.loads(out.stdout)["after"] == after
