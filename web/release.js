// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 AlgoSilicon Ltd
// Radio Lab release panel: which release this server runs, what it changed and, where the server was given an update
// source, which newer releases it can be updated to (/api/release, /api/release/updates). The releases' words come from a
// list elsewhere: they go in as text, never as HTML. A server without the API keeps the button hidden.
"use strict";

(() => {
  const $ = (id) => document.getElementById(id);
  const el = (tag, text, cls) => {
    const n = document.createElement(tag);
    if (text) n.textContent = text;
    if (cls) n.className = cls;
    return n;
  };
  const list = (items) => { const u = el("ul"); u.append(...items.map((t) => el("li", t))); return u; };

  function entry(r) {
    const out = el("article", "", "rel-entry");
    out.append(el("h3", r.title ? `${r.version}: ${r.title}` : r.version),   // a public server's: version, date, plain words
      el("p", r.date ? `released ${r.date}` : "not released yet", "caption"));
    out.append(list(r.changes || []));
    if ((r.breaking || []).length) out.append(el("p", "Breaks for a profile of this series:", "caption"), list(r.breaking));
    if (r.tag) out.append(el("code", `git fetch --tags && git checkout ${r.tag}`));
    return out;
  }

  async function ask(path) {
    const r = await fetch(path, { cache: "no-store" });
    return [r.status, await r.json()];
  }

  async function updates() {
    const box = $("rel-updates");
    $("rel-check").disabled = true;
    box.replaceChildren(el("p", "asking the update source", "caption"));
    try {
      const [status, data] = await ask("api/release/updates");
      if (status !== 200) box.replaceChildren(el("p", data.message, "caption"));
      else if (!data.updates.length) box.replaceChildren(el("p", "This is the newest release.", "caption"));
      else for (const [kind, head] of [["patch", "Same series: nothing a profile uses breaks"], ["series", "A newer series"]]) {
        const found = data.updates.filter((u) => u.kind === kind);
        if (kind === "patch") box.replaceChildren();
        if (found.length) box.append(el("h3", head, "rel-kind"), ...found.map(entry));
      }
    } catch (e) {
      box.replaceChildren(el("p", "the server did not answer", "caption"));
    }
    $("rel-check").disabled = false;
  }

  async function start() {
    let status, r;
    try { [status, r] = await ask("api/release"); } catch (e) { return; }
    if (status !== 200) return;
    const button = $("release");
    button.textContent = `v${r.version}`;
    button.hidden = false;
    $("rel-now").replaceChildren(entry(r));
    $("rel-check").hidden = !r.updates;
    const show = (on) => { $("rel-panel").hidden = !on; button.setAttribute("aria-expanded", String(on)); };
    button.addEventListener("click", () => show($("rel-panel").hidden));
    $("rel-close").addEventListener("click", () => { show(false); button.focus(); });
    $("rel-check").addEventListener("click", updates);
  }
  start();
})();
