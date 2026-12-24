// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 AlgoSilicon Ltd
"use strict";

// Chain edits on the graph itself: a block or an edge picked on the flowgraph opens a small popover -- Configure (the
// kind's knobs, checked against their ranges before anything is sent), Delete (refused with the profile's reason for a
// required block; the edges across a removed block offered back where the port types fit) and, on an edge, Insert (a
// kind whose ports carry the edge's types, spliced in). Every edit goes into the one chain ChainEdit holds (adopt,
// state), is checked by the server (api/chain/check) and drawn as a pending change until Apply (ChainEdit.apply; a
// hosted public server refuses it with its message), Undo or Reset. Generic over the kinds API: no block is named here.
const GraphEdit = (() => {
  const $ = (sel, root = document) => root.querySelector(sel);
  const clone = (o) => JSON.parse(JSON.stringify(o));
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  const split = (ep) => { const i = String(ep).indexOf("."); return i < 0 ? [String(ep), ""] : [ep.slice(0, i), ep.slice(i + 1)]; };
  const undo = [];           // the chains before each pending edit, newest last
  let pick = null;           // {block: name} | {edge: {src, dst}} | null: what the popover is about
  let seq = 0, faults = [], asked = false, ranAs = null;

  const CE = () => (typeof ChainEdit === "undefined" ? null : ChainEdit);
  const K = () => (CE() ? CE().kinds() : null);
  const kind = (k) => (K() && K().kinds.find((x) => x.name === k)) || null;
  const blockOf = (c, n) => (c ? c.blocks.find((b) => b && b.name === n) : undefined);
  const pending = () => !!(CE() && CE().pending());
  const fits = (a, b) => !!a && !!b && a.dtype === b.dtype && (a.rate_hz == null || b.rate_hz == null || a.rate_hz === b.rate_hz);
  function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function button(text, fn, cls = "ge-btn") { const b = el("button", cls, text); b.type = "button"; b.addEventListener("click", fn); return b; }
  function port(c, ep, side) {   // the port an endpoint names, from its block's kind
    const [b, p] = split(ep), blk = blockOf(c, b), k = blk && kind(blk.kind);
    return (k && (side === "out" ? k.outputs : k.inputs).find((x) => x.name === p)) || null;
  }
  function say(text, err) { const m = $("#ge-msg"); m.textContent = text || ""; m.classList.toggle("err", !!err); }

  // -- what differs from the running chain ---------------------------------------------------------------------------
  function changes(c = CE().state(), r = CE().running()) {
    const rb = Object.fromEntries(((r && r.blocks) || []).map((b) => [b.name, b]));
    const cb = Object.fromEntries(((c && c.blocks) || []).map((b) => [b.name, b]));
    const added = Object.keys(cb).filter((n) => !rb[n] || rb[n].kind !== cb[n].kind);
    const removed = Object.keys(rb).filter((n) => !cb[n] || rb[n].kind !== cb[n].kind);
    const configured = Object.keys(cb).filter((n) => rb[n] && rb[n].kind === cb[n].kind && !same(cb[n].params || {}, rb[n].params || {}));
    const key = (e) => `${e.src}->${e.dst}`, re = new Set(((r && r.edges) || []).map(key)), ce = new Set(((c && c.edges) || []).map(key));
    const edges = [...ce].filter((k) => !re.has(k)).length + [...re].filter((k) => !ce.has(k)).length;
    return { added, removed, configured, edges };
  }

  // -- the graph drawn while an edit is pending: the chain's blocks, a running block as it runs --------------------------
  function view(g) {
    if (!pending()) return g;
    const c = CE().state(), r = CE().running() || { blocks: [] };
    const ran = Object.fromEntries(r.blocks.map((b) => [b.name, b])), gb = Object.fromEntries((g.blocks || []).map((b) => [b.name, b]));
    const own = (g.blocks || []).filter((b) => !ran[b.name]);   // blocks the chain does not hold stay as they run
    const blocks = c.blocks.flatMap((b) => {
      const k = kind(b.kind);
      if (gb[b.name] && ran[b.name] && ran[b.name].kind === b.kind) return [gb[b.name]];
      return k ? [{ name: b.name, title: `${k.title} (pending)`, inputs: k.inputs, outputs: k.outputs, note: `Not applied yet. ${k.note}` }] : [];
    }).concat(own);
    const names = new Set(blocks.map((b) => b.name)), ownNames = new Set(own.map((b) => b.name));
    const edges = c.edges.map((e) => (g.edges || []).find((x) => x.src === e.src && x.dst === e.dst)
      || { src: e.src, dst: e.dst, dtype: (port(c, e.src, "out") || {}).dtype, rate_hz: (port(c, e.src, "out") || {}).rate_hz })
      .concat((g.edges || []).filter((e) => ownNames.has(split(e.src)[0]) || ownNames.has(split(e.dst)[0])))
      .filter((e) => names.has(split(e.src)[0]) && names.has(split(e.dst)[0]));
    return { ...g, blocks, edges };
  }

  function decorate() {   // after each build: the pending marks on the nodes, the editor's ⋯ (graph.js), the bar
    const ch = pending() ? changes() : { added: [], configured: [] }, c = K() && CE().state();
    document.querySelectorAll("#graphview .node").forEach((n) => {
      n.classList.toggle("pending-add", ch.added.includes(n.dataset.block));
      n.classList.toggle("pending-cfg", ch.configured.includes(n.dataset.block));
      const dots = n.querySelector(".edit-toggle");   // only where open() has something to edit; unknown yet: kept
      if (dots && c) dots.hidden = !blockOf(c, n.dataset.block);
    });
    refresh();
  }

  function refresh() {
    const bar = $("#ge-bar");
    if (!K() || !Graph.editable()) { bar.hidden = true; return; }   // no editor, or a chain it may not edit
    if (!asked && !CE().running()) { asked = true; CE().ensure().then(refresh); }
    bar.hidden = false;
    const rj = JSON.stringify(CE().running());   // a chain applied from the editor panel: the undo list is of another chain
    if (rj !== ranAs) { if (ranAs !== null) undo.length = 0; ranAs = rj; }
    const p = pending(), d = p && changes(), dflt = CE().defaultChain();
    $("#ge-state").textContent = !p ? "The running chain: a block's ⋯ (or a double-click, a long press), or an edge's label, edits it here."
      : "Pending, not applied: " + ([d.added.length && `added ${d.added.join(", ")}`, d.removed.length && `removed ${d.removed.join(", ")}`,
        d.configured.length && `configured ${d.configured.join(", ")}`, d.edges && `${d.edges} edge change(s)`].filter(Boolean).join("; ")
        || "the same blocks and edges");
    $("#ge-undo").disabled = !undo.length;
    $("#ge-reset").disabled = $("#ge-apply").disabled = $("#ge-check").disabled = !p;
    $("#ge-default").disabled = !dflt || same(dflt, CE().state());
    $("#ge-faults").replaceChildren(...faults.map((f) => el("li", "", f)));
    $("section.graph").classList.toggle("pending", p);
    if (typeof ChainPresets !== "undefined") ChainPresets.sync();   // the preset list: the running preset, or "custom"
  }

  // -- edits ---------------------------------------------------------------------------------------------------------
  function show(next) {   // the chain the graph and the editor show; a change of blocks lays the graph out afresh
    const before = CE().state(), r = CE().running();
    CE().adopt(next, !same(next, r));
    if (!same((before.blocks || []).map((b) => b.name), next.blocks.map((b) => b.name))) Graph.relayout();
    Graph.rebuild();
  }

  async function edit(fn) {   // fn changes a copy of the chain and returns what it did, or {refused}
    if (!(await CE().ensure())) return say("the chain could not be read", true);
    const before = CE().state(), next = clone(before), r = fn(next);
    if (r.refused) return say(r.refused, true);
    undo.push(before);
    closePop();
    show(next);
    say(r.did);
    return pending() ? check() : (faults = [], refresh());
  }

  async function check() {
    const my = ++seq;
    faults = []; refresh();
    let r;
    try { r = await CE().check(); } catch (e) { r = { faults: [], message: String(e) }; }
    if (my !== seq) return r;
    faults = r.faults || [];
    const head = $("#ge-msg").textContent.split(" | check")[0];
    if (r.ok) say(`${head} | check: good` + (r.front_default ? "" : "; the changed front offers the model backend only"));
    else say(`${head} | check: ` + (r.message && !faults.length ? r.message : `${faults.length} fault(s)`), true);
    refresh();
    return r;
  }

  async function apply() {
    say("applying: the server runs the chain ...");
    let r;
    try { r = await CE().apply(); } catch (e) { r = { message: String(e) }; }
    if (r && r.state === "ready") { undo.length = 0; faults = []; say(r.message || "applied: the stream restarts"); }
    else { faults = (r && r.faults) || []; say((r && r.message) || "the server refused the chain", true); }
    refresh();
    return r;
  }

  function back(c, did) { closePop(); show(c); faults = []; say(did); refresh(); if (pending()) check(); }
  const undoLast = () => undo.length && back(undo.pop(), "undid the last edit");
  const reset = () => { undo.length = 0; back(CE().running(), "reset to the running chain"); };
  const toDefault = () => edit((c) => { const d = CE().defaultChain(); Object.keys(c).forEach((k) => delete c[k]); Object.assign(c, d);
    return { did: "the default chain (Apply runs it)" }; });

  function bridges(c, name) {   // the edges a removed block leaves behind, reconnected where the port types fit
    const ins = c.edges.filter((e) => split(e.dst)[0] === name && split(e.src)[0] !== name);
    return c.edges.filter((e) => split(e.src)[0] === name && split(e.dst)[0] !== name).flatMap((o) => {
      const i = ins.find((e) => fits(port(c, e.src, "out"), port(c, o.dst, "in")));
      return i ? [{ src: i.src, dst: o.dst }] : [];
    });
  }

  function remove(name, links) {
    const why = (K().required || {})[name];
    if (why) return say(`${Words.block(name)} stays: ${Words.needs(K(), name)}`, true);
    return edit((c) => {
      c.blocks = c.blocks.filter((b) => b.name !== name);
      c.edges = c.edges.filter((e) => split(e.src)[0] !== name && split(e.dst)[0] !== name).concat(links);
      pick = null; Graph.markEdge(null);
      return { did: `removed ${Words.block(name)}` + (links.length ? `; reconnected ${links.map(Words.edge).join(", ")}` : "") };
    });
  }

  function fitting(c, e) {   // [kind, its input, its output] for each kind whose ports carry the edge's types
    const a = port(c, e.src, "out"), b = port(c, e.dst, "in");
    return K().kinds.flatMap((k) => {
      const i = k.inputs.find((p) => fits(a, p)), o = k.outputs.find((p) => fits(p, b));
      return i && o ? [[k, i, o]] : [];
    });
  }

  function insert(e, kname) {
    return edit((c) => {
      if (c.blocks.length >= K().max_blocks) return { refused: `a chain has at most ${K().max_blocks} blocks` };
      const f = fitting(c, e).find(([k]) => k.name === kname), at = c.edges.findIndex((x) => x.src === e.src && x.dst === e.dst);
      if (!f || at < 0) return { refused: `${kname} does not fit ${e.src} -> ${e.dst}` };
      let name = kname;
      for (let i = 2; blockOf(c, name); i++) name = `${kname}_${i}`;
      c.blocks.push({ name, kind: kname });
      c.edges.splice(at, 1, { src: e.src, dst: `${name}.${f[1].name}` }, { src: `${name}.${f[2].name}`, dst: e.dst });
      pick = { block: name }; Graph.markEdge(null);
      return { did: `added ${f[0].title || Words.block(name)} between ${Words.port(e.src)} and ${Words.port(e.dst)}` };
    });
  }

  function configure(name, box) {   // the kind's knobs, every value checked before the chain changes
    const c = CE().state(), b = blockOf(c, name), k = kind(b.kind), err = el("p", "ge-err");
    const form = el("form", "ge-cfg");
    form.noValidate = true;   // the ranges are checked here, with the reason, not by the browser's bubble
    const ctls = k.knobs.map((kn) => {
      const cur = (b.params || {})[kn.name] ?? k.params[kn.name], lab = el("label", "ge-knob");
      lab.dataset.param = kn.name;
      let ctl;
      if (kn.type === "enum" || kn.allowed) {
        ctl = el("select");
        kn.allowed.forEach((a, i) => ctl.append(new Option(String(a), String(i))));
        ctl.value = String(kn.allowed.findIndex((a) => a === cur));
      } else {
        ctl = el("input"); ctl.type = "number"; ctl.min = kn.min; ctl.max = kn.max; ctl.step = kn.type === "int" ? 1 : "any"; ctl.value = cur ?? "";
      }
      lab.append(el("span", "", kn.name), ctl,
        el("small", "", kn.allowed ? `one of ${kn.allowed.join(", ")}` : `${kn.min} to ${kn.max}` + (kn.type === "int" ? ", an integer" : "")));
      form.append(lab);
      return [kn, ctl, cur];
    });
    if (!ctls.length) form.append(el("p", "", `${k.title}: no params a chain sets.`));
    else form.append(el("button", "ge-btn ge-set", "Set"));
    form.append(err);
    form.addEventListener("submit", (ev) => {
      ev.preventDefault();
      const vals = {}, bad = [];
      for (const [kn, ctl, cur] of ctls) {
        const raw = ctl.value, v = kn.allowed ? kn.allowed[+raw] : raw === "" ? NaN : Number(raw), why = CE().outOfRange(kn, v);
        if (why) bad.push(`${kn.name} = ${raw === "" ? "(empty)" : raw}: ${why}`);
        else if (v !== cur) vals[kn.name] = v;
      }
      if (bad.length) { err.textContent = bad.join("; ") + " (nothing changed)"; return; }
      if (!Object.keys(vals).length) { err.textContent = "nothing changed"; return; }
      edit((c2) => { const t = blockOf(c2, name); t.params = { ...(t.params || {}), ...vals };
        return { did: `configured ${Words.block(name)}: ` + Object.entries(vals).map(([n, v]) => `${n.replace(/_/g, " ")} ${v}`).join(", ") }; });
    });
    box.replaceChildren(form);
  }

  // -- the popover -----------------------------------------------------------------------------------------------------
  function closePop() { $("#ge-pop").hidden = true; }

  function place(pop, at) {
    // marking an edge draws the labels anew: the one that was clicked is gone, its successor stands in its place
    if (!at.isConnected && at.dataset.edge) at = document.querySelector(`.edge-label[data-edge="${CSS.escape(at.dataset.edge)}"]`) || at;
    const s = $("section.graph").getBoundingClientRect(), r = at.getBoundingClientRect();
    pop.style.left = Math.max(0, Math.min(r.left - s.left, s.width - 310)) + "px";
    pop.style.top = (Math.min(r.bottom, r.top + 60) - s.top + 6) + "px";
  }

  async function open(what, at) {
    if (!K() || !(await CE().ensure())) return;
    const c = CE().state(), pop = $("#ge-pop");
    if (what.block && !blockOf(c, what.block)) { closePop(); return; }   // not a block of the chain: nothing to edit
    pick = what;
    Graph.markEdge(what.edge ? `${what.edge.src}->${what.edge.dst}` : null);
    pop.innerHTML = '<header><b></b><button type="button" class="ge-x" title="close (Esc)">&times;</button></header>' +
      '<p class="ge-sub"></p><div class="ge-row"></div><div class="ge-box"></div>';
    $(".ge-x", pop).addEventListener("click", closePop);
    const row = $(".ge-row", pop), box = $(".ge-box", pop);
    if (what.block) {
      const name = what.block, b = blockOf(c, name), k = kind(b.kind), why = (K().required || {})[name];
      pop.dataset.block = name; delete pop.dataset.edge;
      $("header b", pop).textContent = Words.block(name);
      $(".ge-sub", pop).textContent = k ? `${k.title}: ${k.note}` : `kind ${b.kind}`;
      const del = button("Delete", () => {
        const links = bridges(CE().state(), name);
        if (!links.length) return remove(name, []);
        const checks = links.map((l) => { const lab = el("label", "ge-link"), cb = el("input"); cb.type = "checkbox"; cb.checked = true;
          lab.append(cb, document.createTextNode(` reconnect ${Words.edge(l)}`)); return [lab, cb, l]; });
        box.replaceChildren(...checks.map(([lab]) => lab),
          button(`Delete ${Words.block(name)}`, () => remove(name, checks.filter(([, cb]) => cb.checked).map(([, , l]) => l)), "ge-btn ge-del"));
      }, "ge-btn ge-del");
      del.disabled = !!why;
      if (why) { const say = `${Words.block(name)} stays: ${Words.needs(K(), name)}`; del.title = say; box.append(el("p", "ge-err", say)); }
      row.append(button("Configure", () => configure(name, box)), del);
    } else {
      const e = what.edge, fit = fitting(c, e);
      pop.dataset.edge = `${e.src}->${e.dst}`; delete pop.dataset.block;
      $("header b", pop).textContent = Words.edge(e);
      const p = port(c, e.src, "out");
      $(".ge-sub", pop).textContent = p ? `carries ${p.dtype}${p.rate_hz ? ` at ${p.rate_hz / 1e6} MS/s` : ""}` : "";
      if (!fit.length) row.append(el("p", "ge-err", "no kind has ports that fit this edge"));
      else {
        const s = el("select", "ge-kind");
        fit.forEach(([k]) => s.append(new Option(`${k.title} (${k.name})`, k.name)));
        row.append(s, button("Insert", () => insert(e, s.value)));
      }
    }
    pop.hidden = false;
    place(pop, at);
  }

  function init() {
    Graph.hooks({ transform: view, post: decorate, pickable: () => !!K() && Graph.editable(), pick: (what, at) => { open(what, at); } });
    $("#ge-undo").addEventListener("click", undoLast);
    $("#ge-reset").addEventListener("click", reset);
    $("#ge-default").addEventListener("click", toDefault);
    $("#ge-check").addEventListener("click", check);
    $("#ge-apply").addEventListener("click", apply);
    document.addEventListener("keydown", (e) => {
      if ($("section.graph").hidden) return;
      if (e.key === "Escape" && !$("#ge-pop").hidden) { closePop(); return; }
      if (e.target.matches && e.target.matches("input, select, textarea")) return;
      if (e.key === "Delete" && pick && pick.block && K()) { e.preventDefault(); remove(pick.block, bridges(CE().state(), pick.block)); }
    });
  }

  init();
  return { check, apply, undo: undoLast, reset, toDefault, pick: () => pick && clone(pick), changes };
})();
