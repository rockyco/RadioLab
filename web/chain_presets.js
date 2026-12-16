// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 AlgoSilicon Ltd
// Preset chains in the graph bar: the server's vetted chain files (GET api/chain/presets), listed by title with the
// description as the tooltip. Picking one runs it (ChainEdit.applyPreset: POST api/chain/preset, by name only; the
// hosted tier allows it, as it refuses an arbitrary chain). The list shows the running preset; the default chain
// shows as the preset that is the default chain itself (the listing's "default" mark: the start of the server, or
// Default chain applied); "custom" once the chain is the user's own (an edit pending on the graph, or another chain
// applied from the editor). Text by textContent only.
const ChainPresets = (() => {
  const $ = (s) => document.querySelector(s);
  const CUSTOM = "";
  const canon = (v) => Array.isArray(v) ? v.map(canon) : v && typeof v === "object"
    ? Object.fromEntries(Object.keys(v).sort().map((k) => [k, canon(v[k])])) : v;
  const same = (a, b) => ["blocks", "edges"].every((k) => JSON.stringify(canon(a[k])) === JSON.stringify(canon(b[k])));
  let list = null, asked = false, busy = false;

  function option(value, text, title) {
    const o = document.createElement("option");
    o.value = value; o.textContent = text;
    if (title) o.title = title;
    return o;
  }

  async function load() {
    asked = true;
    try {
      const r = await fetch(api("api/chain/presets"), { cache: "no-store" });
      list = r.ok ? ((await r.json()).presets || []) : [];
    } catch (e) { list = []; }
    const custom = option(CUSTOM, "custom", "a chain of your own: not one of the presets");
    custom.hidden = true;
    $("#ge-preset").replaceChildren(custom, ...list.map((p) => option(p.name, p.title, p.description)));
    $("#ge-preset-box").hidden = !list.length;
    sync();
  }

  function sync() {   // the running preset, or "custom" (graph_edit.js refresh calls this after each build)
    const sel = $("#ge-preset");
    if (!sel) return;
    if (!asked) { load(); return; }
    if (!list) return;
    const CE = typeof ChainEdit !== "undefined" ? ChainEdit : null;
    const dflt = list.find((x) => x.default);
    const name = (CE && CE.preset()) || (dflt && isDefault(CE) ? dflt.name : CUSTOM);
    sel.value = list.some((p) => p.name === name) ? name : CUSTOM;
    const p = list.find((x) => x.name === sel.value);
    sel.title = p ? p.description : "a chain of your own: pick a preset to run it";
    sel.disabled = busy;
    const m = $("#ge-msg");   // the bar names a preset only while the list shows that one
    if (!busy && m && m.textContent.startsWith("preset: ") && !(p && m.textContent.startsWith(`preset: ${p.title}`)))
      m.textContent = "";
  }

  function isDefault(CE) {   // the running chain is the default one, nothing pending
    if (!CE || CE.pending()) return false;
    const r = CE.running(), d = CE.defaultChain();
    return !!(r && d && same(r, d));
  }

  async function pick(name) {
    const m = $("#ge-msg");
    busy = true; sync();
    m.textContent = "running the preset ..."; m.classList.remove("err");
    const r = await ChainEdit.applyPreset(name);
    busy = false;
    const good = r && r.state === "ready";
    m.textContent = good ? `preset: ${r.title}` + (r.note ? ` (${r.note})` : "")
      : (r && r.message) || "the preset could not run";
    m.classList.toggle("err", !good);
    sync();
    return r;
  }

  function init() {
    const sel = $("#ge-preset");
    if (!sel) return;
    sel.addEventListener("change", () => { if (sel.value !== CUSTOM) pick(sel.value); });
  }

  init();
  return { load, sync, pick, list: () => (list ? list.map((p) => ({ ...p })) : null) };
})();
