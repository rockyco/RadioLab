// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 AlgoSilicon Ltd
// Radio Lab chain editor: composes a chain file (radiolab.chain/1) over the block kinds the server registers
// (GET api/chain/kinds). A palette of kinds, the chain's blocks with their typed ports, edges dragged from an output to
// an input and refused at the drop for the reasons the server's check names (radiolab/flow/chain.py: an unknown port,
// a dtype or rate mismatch, an input driven twice, a cycle), each block's params from its kind's knobs. Check and
// Apply post the chain (api/chain/check, api/chain); an applied chain reopens the stream (app.js connect) as a backend
// switch does. Closing the editor without applying keeps the running chain.
"use strict";

const ChainEdit = (() => {
  const $ = (sel, root = document) => root.querySelector(sel);
  const W = 156, GAP = 36, ROW = 132, H = 112;   // a node's width, the column gap, the row pitch, a node's height
  const kinds = {};          // kind name -> its registry entry
  let K = null;              // GET api/chain/kinds
  let chain = null, defaultChain = null;
  const pos = {};            // block name -> {x, y} on the canvas
  let sel = null;            // {block: name} | {edge: index} | null
  let lastApply = null;      // the server's answer to the last Apply (its run digest: the audit's save/load round trip)
  let wire = null;           // the edge being dragged: {src, path}
  let before = null;         // the page's sections as they were when the editor opened
  let running = null;        // the chain the server runs (GET api/chain, then each good Apply)
  let pending = false;       // an on-graph edit (graph.js GraphEdit) waits in `chain`: the editor opens on it
  let preset = null;         // the vetted preset (api/chain/presets) the running chain came from; null: the user's own

  const clone = (o) => JSON.parse(JSON.stringify(o));
  const split = (ep) => { const i = String(ep).indexOf("."); return i < 0 ? [String(ep), ""] : [ep.slice(0, i), ep.slice(i + 1)]; };
  const blocks = () => (Array.isArray(chain.blocks) ? chain.blocks : []);
  const edgesOf = () => (Array.isArray(chain.edges) ? chain.edges : []);
  const block = (n) => blocks().find((b) => b && b.name === n);
  const kindOf = (n) => { const b = block(n); return b ? kinds[b.kind] : undefined; };
  const isOpen = () => !$("#chainedit").hidden;
  const rate = (p) => (p.rate_hz ? ` · ${p.rate_hz / 1e6} MS/s` : "");

  function msg(text, err) { const m = $("#ce-msg"); m.textContent = text || ""; m.classList.toggle("err", !!err); }
  function faultList(list) {
    $("#ce-faults").replaceChildren(...(list || []).map((f) => { const li = document.createElement("li"); li.textContent = f; return li; }));
  }

  async function call(path, body) {
    const init = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
    let r;
    try { r = await fetch(api(path), { cache: "no-store", ...init }); }
    catch (e) { return [0, { offline: true, message: "no answer from the server: try it again once the page is connected" }]; }
    let j;
    try { j = await r.json(); } catch (e) { j = { message: `${path}: HTTP ${r.status}` }; }
    return [r.status, j];
  }

  // -- the checks the server makes, at the drop ----------------------------------------------------------------
  function reaches(from, to) {   // does block `from` feed block `to` (or is it `to`)?
    const seen = new Set([from]), stack = [from];
    while (stack.length) {
      const n = stack.pop();
      if (n === to) return true;
      for (const e of edgesOf()) {
        const [s, d] = [split(e.src)[0], split(e.dst)[0]];
        if (s === n && !seen.has(d)) { seen.add(d); stack.push(d); }
      }
    }
    return false;
  }

  function edgeFault(src, dst) {   // the reason the server's check refuses src -> dst, or null
    const [sb, sp] = split(src), [db, dp] = split(dst), sk = kindOf(sb), dk = kindOf(db);
    if (!sk || !dk) return `edge ${src} -> ${dst}: unknown block '${sk ? db : sb}'`;
    const op = sk.outputs.find((p) => p.name === sp), ip = dk.inputs.find((p) => p.name === dp);
    if (!op) return `edge ${src} -> ${dst}: unknown port ${src} (outputs of ${sk.name}: ${sk.outputs.map((p) => p.name).join(", ")})`;
    if (!ip) return `edge ${src} -> ${dst}: unknown port ${dst} (inputs of ${dk.name}: ${dk.inputs.map((p) => p.name).join(", ")})`;
    if (op.dtype !== ip.dtype) return `edge ${src} -> ${dst}: dtype mismatch (${src} is ${op.dtype}, ${dst} is ${ip.dtype})`;
    if (op.rate_hz != null && ip.rate_hz != null && op.rate_hz !== ip.rate_hz)
      return `edge ${src} -> ${dst}: rate mismatch (${src} at ${op.rate_hz} Hz, ${dst} at ${ip.rate_hz} Hz)`;
    const from = edgesOf().find((e) => e.dst === dst);
    if (from) return `input ${dst} is connected twice (from ${from.src} and ${src})`;
    if (reaches(db, sb)) return `edge ${src} -> ${dst}: a cycle (${db} already feeds ${sb})`;
    return null;
  }

  function outOfRange(knob, v) {   // radiolab/flow/registry.py out_of_range
    if (knob.type === "enum" || knob.allowed) return knob.allowed.some((a) => a === v) ? null : `not one of ${knob.allowed.join(", ")}`;
    if (typeof v !== "number" || !Number.isFinite(v)) return "not a number";
    if (knob.type === "int" && !Number.isInteger(v)) return "not an integer";
    if (v < knob.min || v > knob.max) return `outside [${knob.min}, ${knob.max}]`;
    return null;
  }

  function unconnected() {
    const driven = new Set(edgesOf().map((e) => e.dst));
    return blocks().flatMap((b) => ((kinds[b.kind] || {}).inputs || []).map((p) => `${b.name}.${p.name}`)).filter((ep) => !driven.has(ep));
  }

  // -- layout -----------------------------------------------------------------------------------------------------
  function layout() {   // columns by depth from the sources, as graph.js lays out the running chain
    for (const k in pos) delete pos[k];
    const d = Object.fromEntries(blocks().map((b) => [b.name, 0]));
    for (let k = 0; k < blocks().length; k++) {
      for (const e of edgesOf()) {
        const s = split(e.src)[0], t = split(e.dst)[0];
        if (d[s] !== undefined && d[t] !== undefined) d[t] = Math.max(d[t], d[s] + 1);
      }
    }
    const rank = {};
    for (const b of blocks()) {
      const r = (rank[d[b.name]] = (rank[d[b.name]] ?? -1) + 1);
      pos[b.name] = { x: 12 + d[b.name] * (W + GAP), y: 12 + r * ROW };
    }
  }

  function freeSpot() {   // the first grid cell no block covers, row by row
    for (let r = 0; ; r++) {
      for (let c = 0; c < 8; c++) {
        const x = 12 + c * (W + GAP), y = 12 + r * ROW;
        if (!Object.values(pos).some((p) => Math.abs(p.x - x) < W + GAP / 2 && Math.abs(p.y - y) < H)) return { x, y };
      }
    }
  }

  // -- edits --------------------------------------------------------------------------------------------------
  function add(kindName, at) {
    if (blocks().length >= K.max_blocks) return msg(`a chain has at most ${K.max_blocks} blocks`, true);
    let name = kindName;
    for (let i = 2; block(name); i++) name = `${kindName}_${i}`;
    chain.blocks.push({ name, kind: kindName });
    pos[name] = at || freeSpot();
    sel = { block: name };
    draw();
    msg(`added ${name} (${kinds[kindName].title}): connect its ports`);
  }

  function removeBlock(name) {
    if (K.required[name]) return msg(`${Words.block(name)} stays: ${Words.needs(K, name)}`, true);
    chain.blocks = blocks().filter((b) => b.name !== name);
    chain.edges = edgesOf().filter((e) => split(e.src)[0] !== name && split(e.dst)[0] !== name);
    delete pos[name];
    sel = null; draw(); msg(`removed ${name} and its edges`);
  }

  function removeEdge(i) {
    const e = edgesOf()[i];
    if (!e) return;
    chain.edges.splice(i, 1);
    sel = null; draw(); msg(`removed ${e.src} -> ${e.dst}`);
  }

  function connectPorts(src, dst) {
    const why = edgeFault(src, dst);
    if (why) {
      const t = $(`#ce-canvas .ce-port.in[data-ep="${CSS.escape(dst)}"]`);
      if (t) { t.classList.add("refused"); setTimeout(() => t.classList.remove("refused"), 1500); }
      return msg(`refused: ${why}`, true);
    }
    chain.edges.push({ src, dst });
    sel = null; draw(); msg(`connected ${src} -> ${dst}`);
  }

  // -- drawing ------------------------------------------------------------------------------------------------
  // a param as a visitor reads it: its kind's label, else the session header's, else its key's words
  const knobWords = (b, kn) => kn.label || Words.knob(b.name, kn.name);

  function portRow(b, p, side) {
    const r = document.createElement("div");
    r.className = "ce-port " + side;
    r.dataset.ep = `${b.name}.${p.name}`;
    r.innerHTML = '<i class="dot"></i><span></span><small></small>';
    r.children[1].textContent = p.name;
    r.children[2].textContent = p.dtype + rate(p);
    r.title = `${Words.port(`${b.name}.${p.name}`)}: ${p.dtype}${rate(p)}` + (side === "out" ? " (drag to an input to connect)" : "");
    if (side === "out") r.addEventListener("pointerdown", (e) => startWire(e, r.dataset.ep));
    return r;
  }

  function node(b) {
    const k = kinds[b.kind], n = document.createElement("div");
    n.className = "ce-node" + (k ? "" : " unknown") + (sel && sel.block === b.name ? " sel" : "");
    n.dataset.block = b.name;
    n.style.left = pos[b.name].x + "px"; n.style.top = pos[b.name].y + "px"; n.style.width = W + "px";
    n.innerHTML = '<header><b></b><span class="tag"></span><button type="button" class="ce-del">&times;</button></header>' +
      '<div class="ce-ports"><div class="ins"></div><div class="outs"></div></div>';
    n.querySelector("b").textContent = b.name;
    n.querySelector(".tag").textContent = k ? k.title : `unknown kind ${b.kind}`;
    const del = n.querySelector(".ce-del");
    del.disabled = !!K.required[b.name];
    del.title = del.disabled ? `${Words.block(b.name)} stays: ${Words.needs(K, b.name)}` : `remove ${Words.block(b.name)}`;
    del.setAttribute("aria-label", del.title);
    del.addEventListener("click", (e) => { e.stopPropagation(); removeBlock(b.name); });
    if (k) {
      n.querySelector(".ins").append(...k.inputs.map((p) => portRow(b, p, "in")));
      n.querySelector(".outs").append(...k.outputs.map((p) => portRow(b, p, "out")));
    }
    n.querySelector("header").addEventListener("pointerdown", (e) => moveNode(e, n, b.name));
    n.addEventListener("click", () => { if (!n.moved) { sel = { block: b.name }; draw(); } n.moved = false; });
    return n;
  }

  function anchor(ep, side) {   // a port dot's centre in canvas coordinates
    const cv = $("#ce-canvas"), dot = $(`.ce-port.${side}[data-ep="${CSS.escape(ep)}"] .dot`, cv);
    if (!dot) return null;
    const c = cv.getBoundingClientRect(), r = dot.getBoundingClientRect();
    return { x: r.left + r.width / 2 - c.left + cv.scrollLeft, y: r.top + r.height / 2 - c.top + cv.scrollTop };
  }
  const curve = (a, b) => `M${a.x},${a.y} C${a.x + 50},${a.y} ${b.x - 50},${b.y} ${b.x},${b.y}`;

  function drawEdges() {
    const cv = $("#ce-canvas"), svg = $("#ce-edges"), NS = "http://www.w3.org/2000/svg";
    svg.replaceChildren();
    let w = 0, h = 0;
    cv.querySelectorAll(".ce-node").forEach((n) => { w = Math.max(w, n.offsetLeft + n.offsetWidth); h = Math.max(h, n.offsetTop + n.offsetHeight); });
    edgesOf().forEach((e, i) => {
      const a = anchor(e.src, "out"), b = anchor(e.dst, "in");
      if (!a || !b) return;
      const k = kindOf(split(e.src)[0]), op = k && k.outputs.find((p) => p.name === split(e.src)[1]);
      const d = curve(a, b), path = document.createElementNS(NS, "path"), hit = document.createElementNS(NS, "path");
      path.setAttribute("d", d);
      path.setAttribute("class", "ce-edge " + ((op && op.dtype) || "") + (sel && sel.edge === i ? " sel" : ""));
      hit.setAttribute("d", d); hit.setAttribute("class", "ce-hit"); hit.dataset.edge = `${e.src}->${e.dst}`;
      const t = document.createElementNS(NS, "title"); t.textContent = `${Words.edge(e)} (click, then Delete)`; hit.append(t);
      hit.addEventListener("click", () => { sel = { edge: i }; draw(); msg(`${e.src} -> ${e.dst}: Delete (or the button below) removes it`); });
      svg.append(path, hit);
    });
    svg.setAttribute("width", w + 40); svg.setAttribute("height", h + 30);
    cv.style.height = Math.max(280, h + 30) + "px";
  }

  function draw() {
    const cv = $("#ce-canvas");
    cv.querySelectorAll(".ce-node").forEach((n) => n.remove());
    cv.append(...blocks().filter((b) => b && pos[b.name]).map(node));
    drawEdges();
    palette();
    params();
    const open = unconnected();
    $("#ce-count").textContent = `${blocks().length}/${K.max_blocks} blocks, ${edgesOf().length} edges` +
      (open.length ? `; not connected: ${open.join(", ")}` : "");
  }

  function palette() {
    const full = blocks().length >= K.max_blocks;
    $("#ce-palette").replaceChildren(...K.kinds.map((k) => {
      const b = document.createElement("button");
      b.type = "button"; b.className = "ce-kind"; b.dataset.kind = k.name; b.draggable = !full; b.disabled = full;
      b.setAttribute("role", "listitem");
      b.innerHTML = "<b></b><span></span>";
      b.firstChild.textContent = `${k.title} (${k.name})`;
      b.lastChild.textContent = k.note;
      b.title = full ? `a chain has at most ${K.max_blocks} blocks` : `${k.note}\nclick, or drag onto the canvas, to add one`;
      b.addEventListener("click", () => add(k.name));
      b.addEventListener("dragstart", (e) => { e.dataTransfer.setData("text/x-radiolab-kind", k.name); e.dataTransfer.effectAllowed = "copy"; });
      return b;
    }));
  }

  function params() {
    const box = $("#ce-params");
    box.replaceChildren();
    if (sel && sel.edge !== undefined && edgesOf()[sel.edge]) {
      const e = edgesOf()[sel.edge], b = document.createElement("button");
      b.type = "button"; b.className = "ce-btn"; b.textContent = `Delete edge ${e.src} -> ${e.dst}`;
      b.addEventListener("click", () => removeEdge(sel.edge));
      return box.append(b);
    }
    const b = sel && sel.block && block(sel.block), k = b && kinds[b.kind];
    if (!k) return;
    const fs = document.createElement("fieldset"), lg = document.createElement("legend");
    fs.className = "knobgroup"; lg.textContent = `${Words.block(b.name)} params`; fs.append(lg);
    const about = document.createElement("p");
    about.className = "reason"; about.textContent = `${k.title}: ${k.note}` + (k.knobs.length ? "" : ". No params a chain sets.");
    fs.append(about);
    for (const kn of k.knobs) {
      const lab = document.createElement("label"), cur = (b.params || {})[kn.name] ?? k.params[kn.name];
      lab.className = "knob"; lab.dataset.param = kn.name;
      lab.innerHTML = "<span></span>";
      lab.firstChild.textContent = knobWords(b, kn);
      let ctl;
      if (kn.type === "enum" || kn.allowed) {
        ctl = document.createElement("select");
        kn.allowed.forEach((a, i) => ctl.append(new Option(String(a), String(i))));
        ctl.value = String(kn.allowed.findIndex((a) => a === cur));
      } else {
        ctl = document.createElement("input");
        ctl.type = "number"; ctl.min = kn.min; ctl.max = kn.max; ctl.step = kn.type === "int" ? 1 : "any"; ctl.value = cur;
      }
      const why = document.createElement("span");
      why.className = "reason";
      why.textContent = kn.allowed ? `one of ${kn.allowed.join(", ")}` : `${kn.min} to ${kn.max}` + (kn.type === "int" ? ", an integer" : "");
      ctl.addEventListener("change", () => {
        const raw = ctl.value, v = kn.allowed ? kn.allowed[+raw] : raw === "" ? NaN : Number(raw), bad = outOfRange(kn, v);
        if (bad) { ctl.value = kn.allowed ? String(kn.allowed.findIndex((a) => a === cur)) : cur; return msg(`${Words.block(b.name)}: ${knobWords(b, kn)} ${raw === "" ? "(empty)" : raw}: ${bad}; kept ${cur}`, true); }
        b.params = { ...(b.params || {}), [kn.name]: v };
        msg(`${Words.block(b.name)}: ${knobWords(b, kn)} set to ${(kn.labels || {})[v] ?? v} (Apply runs it)`);   // its label
      });
      lab.append(ctl, why);
      fs.append(lab);
    }
    box.append(fs);
  }

  // -- pointer: move a node, drag a wire --------------------------------------------------------------------------
  function moveNode(e, n, name) {
    // a touch never moves a block (a swipe scrolls the page, as on the running graph); a mouse or pen does
    if (e.pointerType === "touch" || e.button !== 0 || e.target.closest(".ce-del")) return;
    const x0 = e.clientX, y0 = e.clientY, p0 = { ...pos[name] };
    n.moved = false;
    const move = (ev) => {
      const dx = ev.clientX - x0, dy = ev.clientY - y0;
      if (Math.abs(dx) + Math.abs(dy) > 3) n.moved = true;
      pos[name] = { x: Math.max(0, p0.x + dx), y: Math.max(0, p0.y + dy) };
      n.style.left = pos[name].x + "px"; n.style.top = pos[name].y + "px";
      drawEdges();
    };
    const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  }

  function startWire(e, src) {
    if (e.button !== 0) return;
    e.preventDefault(); e.stopPropagation();
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("class", "ce-wire");
    $("#ce-edges").append(path);
    $("#ce-canvas").classList.add("ce-wiring");
    wire = { src, path };
    const move = (ev) => {
      const a = anchor(src, "out"), cv = $("#ce-canvas"), c = cv.getBoundingClientRect();
      if (a) path.setAttribute("d", curve(a, { x: ev.clientX - c.left + cv.scrollLeft, y: ev.clientY - c.top + cv.scrollTop }));
    };
    const up = (ev) => {
      window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up);
      path.remove(); $("#ce-canvas").classList.remove("ce-wiring"); wire = null;
      const el = document.elementFromPoint(ev.clientX, ev.clientY), port = el && el.closest("#ce-canvas .ce-port");
      if (!port) return msg("");
      if (port.classList.contains("out")) return msg(`refused: ${port.dataset.ep} is an output; connect an output to an input`, true);
      connectPorts(src, port.dataset.ep);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  }

  // -- the server ---------------------------------------------------------------------------------------------
  const fixedFront = () => (K.fixed_front || []).join("/") || "the fixed-front backends";

  async function check() {
    faultList([]); msg("checking ...");
    const [st, r] = await call("api/chain/check", chain);
    faultList(r.faults);
    if (st !== 200) msg(r.message || `check: HTTP ${st}`, true);
    else if (!r.ok) msg(`${r.faults.length} fault(s): the server would refuse this chain`, true);
    else msg(r.front_default ? "the chain is good; every backend stays offered"
      : `the chain is good; it changes the blocks in front of the receiver, so ${fixedFront()} will not be offered`);
    return r;
  }

  // A chain or a preset runs once the settings picked before it are answered: asked while the server still ran one, it was refused, or that
  // setting landed on top of it. One the server puts off (a change still running, its limit of changes in a while) is asked again.
  async function change(path, body) {
    const rest = (ms) => new Promise((r) => setTimeout(r, ms));
    S.changing = new Set([...S.unsent.values(), ...S.sent.values(), S.resending]);
    while (S.streaming && S.sent.size) await rest(50);
    const got = await asking(async () => {
      for (;;) {
        const now = await call(path, body);
        if (now[0] !== 429 || !now[1].later) return now;
        await rest(1000);
      }
    });
    if (got[0] !== 200 || got[1].state !== "ready") { S.changing = null; resend(); }      // else the new run's giveUp ends it
    return got;
  }

  async function apply() {
    faultList([]); msg("applying: the server runs the chain ...");
    const [st, r] = await change("api/chain", chain);
    lastApply = r;
    if (st === 200 && r.state === "ready") return ran(r, chain, null);
    faultList(r.faults);
    msg(r.message || `apply: HTTP ${st}`, true);
    return r;
  }

  function ran(r, c, name) {   // a chain the server ran: it is the running one, the stream reopens on its session
    const be = $("#backend").value, names = r.backends || [];
    running = clone(c); chain = clone(c); pending = false; preset = name;
    close();
    Graph.relayout();
    giveUp();
    connect(names.includes(be) ? be : null);   // a new session: the stream reopens, as for a backend switch
    note(r.message);
    return r;
  }

  async function applyPreset(name) {   // a vetted preset by name (the server's own file): it runs as Apply runs a chain
    const [st, r] = await change("api/chain/preset", { name });
    lastApply = r;
    if (st === 200 && r.state === "ready" && r.chain) {   // a preset runs on the backend its vetted digest is of
      if (r.backend && [...$("#backend").options].some((o) => o.value === r.backend)) $("#backend").value = r.backend;
      return ran(r, r.chain, r.preset);
    }
    if (st === 200 && r.state === "ready") {   // a settings preset (flow/setting_presets.py): one fixed graph, its new
      const names = r.backends || [];        // values run on a new session, so the stream reopens as for a backend switch
      if (r.backend && [...$("#backend").options].some((o) => o.value === r.backend)) $("#backend").value = r.backend;
      preset = r.preset || null;
      giveUp();
      connect(names.includes($("#backend").value) ? $("#backend").value : null);
      return r;
    }
    note(r.message || `preset: HTTP ${st}`, true);
    return r;
  }

  function reset() {
    chain = clone(defaultChain); sel = null; layout(); draw(); faultList([]);
    msg("the default chain, not applied yet: Apply runs it");
  }

  function save() {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([JSON.stringify(chain, null, 1) + "\n"], { type: "application/json" }));
    a.download = "radiolab-chain.json";
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    msg(`saved ${a.download} (${blocks().length} blocks, ${edgesOf().length} edges)`);
  }

  async function load(file) {
    let c;
    try { c = JSON.parse(await file.text()); } catch (e) { faultList([]); return msg(`${file.name}: not JSON (${e.message})`, true); }
    if (!c || !Array.isArray(c.blocks) || !Array.isArray(c.edges)) {
      faultList([]); return msg(`${file.name}: a chain has a 'blocks' list and an 'edges' list`, true);
    }
    chain = c; sel = null; layout(); draw();
    await check();
  }

  // -- open and close -----------------------------------------------------------------------------------------
  async function open() {
    const [st, r] = await call("api/chain");
    if (st !== 200 || !r.chain) return note(r.message || "the chain could not be read", true);
    defaultChain = r.default_chain || r.chain; running = clone(r.chain); preset = r.preset || null;
    if (!pending) chain = clone(r.chain);
    sel = null;
    const secs = [$("section.graph"), $("#inspector"), $("#inside")];
    before = secs.map((s) => [s, s.hidden]);
    secs.forEach((s) => { s.hidden = true; });
    $("#chainedit").hidden = false;
    $("#chain-edit").setAttribute("aria-pressed", "true"); $("#chain-edit").textContent = "Close editor";
    layout(); draw(); faultList([]);
    msg((pending ? "the pending chain edited on the graph" : r.default ? "the default chain" : "the running chain (not the default)")
      + ": edit it, Check, then Apply");
  }

  function close() {   // the running chain stays as it is: nothing is sent
    if (!isOpen()) return;
    $("#chainedit").hidden = true;
    (before || []).forEach(([s, h]) => { s.hidden = h; });
    $("#chain-edit").setAttribute("aria-pressed", "false"); $("#chain-edit").textContent = "Edit chain";
    if (wire) { wire.path.remove(); wire = null; }
  }

  // The registry, once the server answers for this visitor: a public server makes the visitor's session when its
  // stream opens, so the first asks may come too early (tried again, 1 s to 8 s apart). A 200 without kinds is a
  // profile without a registry: no editor.
  let early = 0;
  async function kindsOnce(tries = 0) {
    if (typeof S !== "undefined" && S.header && S.header.chain_edit === false) return;   // the header says: no editor
    // before the session header there is no session to ask: a public server would answer 404 (a page whose stream does
    // not open asks after 10 s all the same)
    if (typeof S !== "undefined" && !S.header && early++ < 40) { setTimeout(() => kindsOnce(tries), 250); return; }
    let st = 0, r = {};
    try { [st, r] = await call("api/chain/kinds"); } catch (e) { st = 0; }
    if (st === 200) {
      if (!r.kinds || !r.kinds.length) return;
      K = r;
      r.kinds.forEach((k) => { kinds[k.name] = k; });
      $("#chain-edit").hidden = false;
      Graph.rebuild();   // the graph's edit bar and its pickable edges (graph.js GraphEdit) once the registry is here
      return;
    }
    if (tries < 8) setTimeout(() => kindsOnce(tries + 1), Math.min(8000, 1000 * 2 ** tries));
  }

  function init() {
    kindsOnce();
    $("#chain-edit").addEventListener("click", () => (isOpen() ? close() : open()));
    $("#ce-check").addEventListener("click", check);
    $("#ce-apply").addEventListener("click", apply);
    $("#ce-reset").addEventListener("click", reset);
    $("#ce-save").addEventListener("click", save);
    $("#ce-load").addEventListener("click", () => $("#ce-file").click());
    $("#ce-file").addEventListener("change", (e) => { const f = e.target.files[0]; e.target.value = ""; if (f) load(f); });
    $("#ce-close").addEventListener("click", close);
    const cv = $("#ce-canvas");
    cv.addEventListener("dragover", (e) => { if (e.dataTransfer.types.includes("text/x-radiolab-kind")) { e.preventDefault(); cv.classList.add("drop"); } });
    cv.addEventListener("dragleave", () => cv.classList.remove("drop"));
    cv.addEventListener("drop", (e) => {
      const k = e.dataTransfer.getData("text/x-radiolab-kind");
      cv.classList.remove("drop");
      if (!kinds[k]) return;
      e.preventDefault();
      const c = cv.getBoundingClientRect();
      add(k, { x: Math.max(0, e.clientX - c.left + cv.scrollLeft - W / 2), y: Math.max(0, e.clientY - c.top + cv.scrollTop - 12) });
    });
    document.addEventListener("keydown", (e) => {
      if (!isOpen() || !sel || (e.key !== "Delete" && e.key !== "Backspace")) return;
      if (e.target.matches && e.target.matches("input, select, textarea")) return;
      e.preventDefault();
      if (sel.block) removeBlock(sel.block); else if (sel.edge !== undefined) removeEdge(sel.edge);
    });
    window.addEventListener("resize", () => { if (isOpen()) drawEdges(); });
  }

  // -- the one chain state, shared with the on-graph edits (graph.js GraphEdit) ------------------------------------
  async function ensure() {   // the chain, the running one and the default, read once without opening the editor
    if (!K) return null;
    if (!running) {
      const [st, r] = await call("api/chain");
      if (st !== 200 || !r.chain) return null;
      defaultChain = r.default_chain || r.chain; running = clone(r.chain); preset = r.preset || null;
    }
    if (!pending || !chain) chain = clone(running);
    return clone(chain);
  }

  function adopt(c, isPending) {   // an on-graph edit, an undo or a reset: the chain the editor and the graph show
    chain = clone(c); pending = !!isPending;
    if (isOpen()) { sel = null; layout(); draw(); }
  }

  init();
  return { open, close, check, apply, applyPreset, reset, edgeFault, outOfRange, ensure, adopt, state: () => chain && clone(chain),
           preset: () => (pending ? null : preset),
           lastApply: () => lastApply && clone(lastApply), kinds: () => K, pending: () => pending,
           running: () => running && clone(running), defaultChain: () => defaultChain && clone(defaultChain) };
})();
