// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 AlgoSilicon Ltd
// Radio Lab Code tab: the Python a block or an RX stage runs (/api/source), read-only, from the public models only.
// A block's listing shows in one card under the graph (graph.js), a stage's in a card beside it (subgraph.js). Highlighting is a small tokenizer: every token is escaped
// before it is wrapped, so the page never inserts the code as HTML.
"use strict";

const Code = (() => {
  const KW = new Set(("False None True and as assert break class continue def del elif else except finally for " +
    "from global if import in is lambda nonlocal not or pass raise return try while with yield").split(" "));
  const TOKEN = /("""[\s\S]*?"""|'''[\s\S]*?'''|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|#[^\n]*|\b\d+(?:\.\d+)?(?:e[+-]?\d+)?\b|\b[A-Za-z_]\w*\b)/g;
  const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

  function highlight(src) {
    let out = "", at = 0;
    for (const m of src.matchAll(TOKEN)) {
      out += esc(src.slice(at, m.index));
      const t = m[0];
      const cls = t[0] === "#" ? "c" : /^["']/.test(t) ? "s" : /^\d/.test(t) ? "n" : KW.has(t) ? "k" : null;
      out += cls ? `<span class="py-${cls}">${esc(t)}</span>` : esc(t);
      at = m.index + t.length;
    }
    return out + esc(src.slice(at));
  }

  function render(body, data) {
    body.replaceChildren();
    if (data.note) {
      const n = document.createElement("p");
      n.className = "caption code-note"; n.textContent = data.note;
      body.append(n);
    }
    if (data.description) {
      const d = document.createElement("p");
      d.className = "code-desc"; d.textContent = data.description;
      body.append(d);
    }
    for (const p of data.parts || []) {
      const h = document.createElement("p");
      h.className = "code-file";
      // an identifier (the function, its file) is code and reads as code (<code>); the rest is words
      const code = (t) => { const c = document.createElement("code"); c.textContent = t; return c; };
      h.append(code(p.name), ...(p.curated ? [": curated from the receiver on AlgoSilicon's server"]
        : p.file ? [`: lines ${p.start}-${p.end} of `, code(p.file)] : []));
      const pre = document.createElement("pre");
      pre.className = "code";
      pre.innerHTML = /\.(cpp|h)$/.test(p.file || "") ? esc(p.code) : highlight(p.code);      // the colours are Python's
      body.append(h, pre);
    }
  }

  const cache = new Map();   // query + backend -> listing (a looping stream rebuilds the nodes every run)
  async function load(query) {
    const key = query + "|" + (document.getElementById("backend") || {}).value;
    if (!cache.has(key)) {
      const r = await fetch(api("api/source?" + query), { cache: "no-store" });
      let data = null;   // a body that is not JSON (a bare 404) is no listing: never its parse error
      try { data = JSON.parse(await r.text()); } catch (e) { data = null; }
      if (!r.ok || !data || typeof data !== "object") throw new Error((data && (data.error || data.message)) || "");
      cache.set(key, data);
    }
    return cache.get(key);
  }

  // into(el, query): the listing rendered into el (the node's own code view)
  async function into(el, query) {
    const mine = el.asked = {};      // a listing asked for later (another backend's) is not drawn over by this one
    el.innerHTML = '<p class="caption">loading ...</p>';
    try { const data = await load(query); if (el.asked !== mine) return null; render(el, data); return data; } catch (e) {
      if (el.asked !== mine) return null;
      el.innerHTML = '<p class="caption err"></p>';
      el.firstChild.textContent = "code not available" + (e.message ? ": " + e.message : "");
      return null;
    }
  }

  return { into, highlight };
})();
