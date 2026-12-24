// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 AlgoSilicon Ltd
// A pointer that has already ended (a lifted finger, a synthetic event) has nothing to capture: the gesture
// carries on uncaptured, never an uncaught error.
function capturePointer(el, id) { try { el.setPointerCapture(id); } catch (_) { /* no active pointer */ } }
// Radio Lab graph: draws the graph the session message describes (blocks with named ports, edges), one node
// per block with its mini-plot and a basis badge per view. A click or tap selects a block; its editor opens only from
// its ⋯, a double-click, a long press or the e key; a mouse or pen drags a node for layout, a touch never does.
"use strict";

const Graph = (() => {
  const $ = (sel, root = document) => root.querySelector(sel);
  const pos = {};            // block -> {x, y}: survives a re-sent session, so a dragged layout stays
  // the auto layout (layout() below): block -> {row, col, stack}; a dragged block leaves it and keeps its pos
  const slot = {}, dragged = new Set();
  const PAD = 16, MINW = 150, MAXW = 230, LANE = 16, STACK = 14, ROWGAP = 22, FRAME = 14;
  let spec = { blocks: [], edges: [] }, onSelect = () => {}, selected = null;
  // on-graph chain edits (GraphEdit below): the graph drawn is xf(the session's graph), post() runs after each build,
  // picks hear a click on a block or an edge, selEdge is the picked edge ("src->dst")
  let xf = (g) => g, post = () => {}, pickable = () => false, raw = null, selEdge = null;
  const picks = [];
  const pickAll = (what, at) => picks.forEach((f) => f(what, at));
  const coded = new Set();   // blocks showing their code: kept across a re-sent session (the stream loops)

  function depths(blocks, edges) {
    const d = Object.fromEntries(blocks.map((b) => [b.name, 0]));
    for (let k = 0; k < blocks.length; k++) {
      for (const e of edges) {
        const s = e.src.split(".")[0], t = e.dst.split(".")[0];
        if (d[t] !== undefined && d[s] !== undefined) d[t] = Math.max(d[t], d[s] + 1);
      }
    }
    return d;
  }

  // columns by depth, wrapped into rows that fit the view's width, so every block shows without panning: as many
  // columns per row as fit at the narrowest node, the rows balanced (11 columns in 6 + 5, not 6 + 5 + 0)
  function geometry() {
    const view = $("#graphview"), n = Math.max(1, ...Object.values(depths(spec.blocks, spec.edges)).map((v) => v + 1));
    const W = view.clientWidth, gap = W < 600 ? 44 : 64;
    const fit = Math.max(1, Math.floor((W - 2 * PAD + gap) / (MINW + gap)));
    const per = Math.ceil(n / Math.ceil(n / fit));
    const w = Math.floor(Math.max(Math.min(MINW, W - 2 * PAD), Math.min(MAXW, (W - 2 * PAD - (per - 1) * gap) / per)));
    return { w, gap, per };
  }

  // a node's title without its parentheticals ("TX-PHY (802.11 a/n/ac)" shows "TX-PHY"; a pending mark stays); the
  // whole title is its tooltip and the inspector's heading
  const short = (t) => t.replace(/ \((?!pending\))[^)]*\)/g, "");

  // an edge drawn as one curve: into the next column of the same row; any other runs in its source row's lanes
  const neighbours = (s, t) => slot[s] && slot[t] && !dragged.has(s) && !dragged.has(t) &&
    slot[s].row === slot[t].row && slot[t].col === slot[s].col + 1;

  // a hidden graph (an inside view open) has no width: nothing is laid out then; the observer below lays it out
  // once it shows again
  const shown = () => $("#graphview").clientWidth > 0;

  function layout() {   // slots and widths of every block not dragged; place() sets their positions
    if (!shown()) return;
    const { w, per } = geometry(), d = depths(spec.blocks, spec.edges), stack = {};
    for (const b of spec.blocks) {
      const k = (stack[d[b.name]] = (stack[d[b.name]] ?? -1) + 1);   // blocks at one depth stack downwards
      if (dragged.has(b.name)) continue;
      slot[b.name] = { row: Math.floor(d[b.name] / per), col: d[b.name] % per, stack: k };
      const node = $(`#graphview .node[data-block="${b.name}"]`);
      if (node) node.style.width = w + "px";   // a node never widens: its code opens under the graph
      if (node) node.dataset.w = w + "px";
    }
    place();
  }

  function lanes(row) {   // the routed edges leaving a row: each runs in its own lane below that row
    return spec.edges.filter((e) => { const s = e.src.split(".")[0], t = e.dst.split(".")[0];
      return slot[s] && slot[s].row === row && !neighbours(s, t); }).length;
  }

  function place() {   // each row below the row above and its lanes; a column's stacked blocks one under another
    if (!shown()) return;
    const view = $("#graphview"), { w, gap } = geometry(), rows = {};
    for (const b of spec.blocks) if (slot[b.name] && !dragged.has(b.name)) (rows[slot[b.name].row] ||= []).push(b.name);
    const framed = spec.blocks.some((b) => b.group) ? FRAME : 0;   // room for a frame and its name above each row
    let top = PAD + framed;
    for (const r of Object.keys(rows).map(Number).sort((a, b) => a - b)) {
      const colY = {};
      let bottom = top;
      for (const name of rows[r].sort((a, b) => slot[a].stack - slot[b].stack)) {
        const node = $(`.node[data-block="${name}"]`, view), s = slot[name], y = colY[s.col] ?? top;
        pos[name] = { x: PAD + s.col * (w + gap), y };
        if (!node) continue;
        node.style.left = pos[name].x + "px"; node.style.top = y + "px";
        colY[s.col] = y + node.offsetHeight + STACK;
        bottom = Math.max(bottom, y + node.offsetHeight);
      }
      top = bottom + 18 + LANE * lanes(r) + ROWGAP + framed;
    }
    frames();
  }

  // the blocks of one design (the header's ``group``): a named frame around its neighbours in each row; a dragged block
  // leaves the frame, as it leaves its row
  function frames() {
    const view = $("#graphview"), boxes = {};
    view.querySelectorAll(".node-group").forEach((n) => n.remove());
    for (const b of spec.blocks) {
      const node = b.group && slot[b.name] && !dragged.has(b.name) && $(`.node[data-block="${b.name}"]`, view);
      if (!node) continue;
      const key = b.group + "/" + slot[b.name].row, p = pos[b.name], m = (boxes[key] ||= { name: b.group, x0: 1e9, y0: 1e9, x1: 0, y1: 0 });
      m.x0 = Math.min(m.x0, p.x); m.y0 = Math.min(m.y0, p.y);
      m.x1 = Math.max(m.x1, p.x + node.offsetWidth); m.y1 = Math.max(m.y1, p.y + node.offsetHeight);
    }
    const all = Object.values(boxes), parts = (name) => all.filter((x) => x.name === name);
    for (const m of all) {
      const f = document.createElement("div");
      f.className = "node-group";
      Object.assign(f.style, { left: m.x0 - 8 + "px", top: m.y0 - 20 + "px", width: m.x1 - m.x0 + 16 + "px", height: m.y1 - m.y0 + 28 + "px" });
      f.append(Object.assign(document.createElement("span"), { textContent: m.name + (parts(m.name).length > 1 ? ` (part ${parts(m.name).indexOf(m) + 1} of ${parts(m.name).length})` : "") }));
      view.prepend(f);
    }
  }

  // what a port carries, in words (Words.dtype): a port's tooltip reads its tag and this, never its key and dtype
  function portRow(p, side) {
    const r = document.createElement("div");
    r.className = "port " + side;
    r.dataset.port = p.name;
    r.innerHTML = '<i class="dot"></i><span></span>';
    r.lastChild.textContent = p.label || p.name.replace(/_/g, " ");
    r.title = `${r.lastChild.textContent}: ${Words.dtype(p.dtype)}${p.rate_hz ? ", " + p.rate_hz / 1e6 + " MS/s" : ""}`;
    return r;
  }

  // the glance's caption (flow.live): the note's first sentence under the mini-plot, the whole its tooltip
  function tell(n, note) {
    const first = note.split(". ")[0];
    n.textContent = first.endsWith(".") ? first : first + "."; n.title = note;
  }
  function retell() {   // the same graph on a new run: a caption that says something else now is written again
    for (const b of spec.blocks) {
      const n = $(`.node[data-block="${b.name}"] .node-note:not(.code-reason)`, $("#graphview"));
      if (n && b.note && n.title !== b.note) tell(n, b.note);
    }
  }

  let shape = "";
  function build(graph, select) {
    raw = graph;
    graph = xf(graph) || graph;
    // what the session header says the profile offers: its Python (/api/source) and an editor on its chain
    spec = { blocks: graph.blocks || [], edges: graph.edges || [], source: graph.source === true,
             editable: graph.chain_edit !== false };
    onSelect = select;
    const view = $("#graphview");
    // a re-sent session with the same structure (every loop of the stream) keeps the nodes as they are: their
    // plots, an open code view and its scroll position; knob values are not part of the structure
    const now = JSON.stringify([spec.blocks.map((b) => [b.name, b.title, b.inputs, b.outputs, b.views, b.group]),
      spec.edges.map((e) => [e.src, e.dst]), spec.source, spec.editable]);
    if (now === shape && view.querySelector(".node")) {   // kept: nothing moves, unless a relayout() asked for it
      if (spec.blocks.some((b) => !slot[b.name] && !dragged.has(b.name))) { layout(); edges(); }
      retell();
      spec.blocks.forEach((b) => made(b.name));     // the same chain, run by something else now
      mark(selected); post(); return false;
    }
    shape = now;
    view.querySelectorAll(".node").forEach((n) => n.remove());
    const { w } = geometry();
    for (const k in slot) if (!spec.blocks.some((b) => b.name === k)) delete slot[k];
    for (const b of spec.blocks) {
      if (!pos[b.name]) pos[b.name] = { x: PAD, y: PAD };   // layout() below places it
      const node = document.createElement("div");
      node.className = "node";
      node.dataset.block = b.name;
      node.style.width = w + "px";
      node.innerHTML = `<header><b></b><span class="busy-tag">processing</span><span class="acts"></span></header><p class="made" hidden></p>
        <div class="ports"><div class="ins"></div><div class="outs"></div></div>
        <canvas class="mini"></canvas><div class="badges"></div>`;
      $("header b", node).textContent = short(b.title || b.name);
      $("header b", node).title = b.title || b.name;
      $("canvas.mini", node).setAttribute("aria-label", `${b.title || b.name} view`);   // its label, never its id
      if (b.note) {
        const n = document.createElement("p");
        n.className = "node-note"; tell(n, b.note);
        $("canvas.mini", node).after(n);
      }
      if (b.code_reason) {   // no published code: the node says why, never a button that fails (0d2)
        const r = document.createElement("p");
        r.className = "node-note code-reason"; r.textContent = `Code: ${b.code_reason}`;
        $("header", node).after(r);
      } else if (spec.source) {   // the block's own Python, shown inside the node: only where the profile serves it
        const c = document.createElement("button");
        c.type = "button"; c.className = "open code-toggle"; c.textContent = "</>";
        c.title = "show this block's code (read-only)";
        c.addEventListener("pointerdown", (e) => e.stopPropagation());
        c.addEventListener("click", (e) => {
          e.stopPropagation();
          const loaded = code(b.name, !coded.has(b.name));
          if (!card().hidden) bringListing(card(), loaded);
        });
        $("header .acts", node).append(c);
      }
      if (b.inside) {  // a block that declares a stage graph opens into it (inside.js)
        const o = document.createElement("button");
        o.type = "button"; o.className = "open"; o.textContent = "open"; o.title = `open the ${b.title || b.name} processing stages`;
        o.addEventListener("pointerdown", (e) => e.stopPropagation());
        o.addEventListener("click", (e) => { e.stopPropagation(); Inside.open(b.name, b.title || b.name); });
        $("header .acts", node).append(o);
      }
      const x = document.createElement("button");   // the editor's popover (graph_edit.js): a click only selects
      x.type = "button"; x.className = "edit-toggle"; x.textContent = "⋯"; x.title = "configure or delete this block";
      x.setAttribute("aria-label", `configure or delete ${b.title || b.name}`);
      x.hidden = !picks.length;   // no editor on this page; the editor hides it on a block its chain does not hold
      x.addEventListener("pointerdown", (e) => e.stopPropagation());
      x.addEventListener("click", (e) => { e.stopPropagation(); pickAll({ block: b.name }, node); });
      if (spec.editable) $("header .acts", node).append(x);   // a chain the profile cannot edit: no ⋯
      (b.inputs || []).forEach((p) => $(".ins", node).append(portRow(p, "in")));
      (b.outputs || []).forEach((p) => $(".outs", node).append(portRow(p, "out")));
      node.style.left = pos[b.name].x + "px"; node.style.top = pos[b.name].y + "px";
      drag(node, b.name);
      view.append(node);
    }
    spec.blocks.forEach((b) => made(b.name));
    layout();
    mark(selected);
    edges();
    if (spec.source) coded.forEach((name) => code(name, true)); else coded.clear();
    post();
    return true;
  }

  // A block's code opens in one card under the graph, never inside its node: a node grown by its listing covered the
  // next node and its buttons, and the listing was cut at the node's edge (visitor review 5, finding 2). The card
  // names its block, scrolls with a visible scrollbar and closes by its own button or the block's </> again.
  function card() {
    let k = $("#graph-code");
    if (!k) {
      k = document.createElement("div");
      k.id = "graph-code"; k.className = "graph-code"; k.hidden = true;
      k.innerHTML = '<header><b></b><button type="button" class="open" aria-label="close the code">close</button></header>'
        + '<div class="node-code" tabindex="0"></div>';
      $("button", k).addEventListener("click", () => coded.forEach((n) => code(n, false)));
      $("#graphview").after(k);
    }
    return k;
  }

  function code(name, show) {
    const node = $(`.node[data-block="${name}"]`), k = card(), toggle = node && $(".code-toggle", node);
    if (!show) {
      coded.delete(name);
      if (toggle) toggle.setAttribute("aria-pressed", "false");
      if (!coded.size) { k.hidden = true; $(".node-code", k).replaceChildren(); }
      return;
    }
    if (!node) return;
    coded.forEach((n) => { if (n !== name) code(n, false); });   // one listing at a time
    const be = ($("#backend") || {}).value || "", fresh = !coded.has(name) || k.hidden || k.dataset.backend !== be;
    coded.add(name);
    if (toggle) toggle.setAttribute("aria-pressed", "true");
    if (fresh) { k.dataset.backend = be; k.dataset.whose = ""; }
    entitle(name);
    k.hidden = false;
    if (fresh) return Code.into($(".node-code", k), "block=" + encodeURIComponent(name)).then((d) => {
      if (d && coded.has(name) && k.dataset.backend === be) { k.dataset.whose = d.whose || ""; entitle(name); }
    });
  }

  // Esc closes the listing, but first what lies over it: heard before the large view and the editor's pop-up close, while
  // it can still be seen that one of them is open.
  document.addEventListener("keydown", (e) => {
    const k = $("#graph-code"), pop = $("#ge-pop"), name = [...coded][0];
    if (e.key !== "Escape" || !k || k.hidden || !name || $(".zoom-view") || (pop && !pop.hidden)) return;
    if (e.target.matches && e.target.matches("input, select, textarea")) return;
    code(name, false);
    const toggle = $(`.node[data-block="${name}"] .code-toggle`);
    if (toggle) toggle.focus();
  }, true);

  // A mouse or pen drags a block to rearrange the layout and a click selects it. A touch never moves a block: the
  // .node touch-action leaves a swipe to the browser (the page scrolls, and pointercancel ends the press here); a tap
  // selects, a long press opens the editor. A plain select never opens the editor: a popover on every click got in the way.
  const HOLD_MS = 500, HOLD_PX = 8;
  function drag(node, name) {
    let start = null, hold = 0;
    const edit = () => { if (spec.editable) pickAll({ block: name }, node); };   // no editor: a press edits nothing
    const end = () => { clearTimeout(hold); start = null; };
    const press = () => { if (start && start.touch) { end(); edit(); } };   // a long press: the editor, no select
    node.addEventListener("pointerdown", (e) => {
      if (!pos[name]) return;      // the chain was just replaced: this node has no place, and its successor is on its way
      start = { x: e.clientX, y: e.clientY, px: pos[name].x, py: pos[name].y, moved: false, touch: e.pointerType === "touch" };
      if (start.touch) hold = setTimeout(press, HOLD_MS);
      else capturePointer(node, e.pointerId);
    });
    node.addEventListener("pointermove", (e) => {
      if (!start) return;
      const dx = e.clientX - start.x, dy = e.clientY - start.y;
      if (start.touch) { if (Math.hypot(dx, dy) > HOLD_PX) end(); return; }
      if (!start.moved && Math.hypot(dx, dy) < 5) return;
      start.moved = true;
      dragged.add(name); frames();
      pos[name] = { x: Math.max(0, start.px + dx), y: Math.max(0, start.py + dy) };
      node.style.left = pos[name].x + "px"; node.style.top = pos[name].y + "px";
      edges();
    });
    node.addEventListener("pointerup", () => { const s = start; end(); if (s && !s.moved) onSelect(name); });
    node.addEventListener("pointercancel", end);
    // a platform that answers a long press with its own menu (Android): the editor instead
    node.addEventListener("contextmenu", (e) => { if (start && start.touch) { e.preventDefault(); press(); } });
    node.addEventListener("dblclick", (e) => { if (!e.target.closest("button")) edit(); });
    node.tabIndex = 0;
    node.addEventListener("keydown", (e) => {
      if (e.target !== node || e.ctrlKey || e.metaKey || e.altKey) return;   // a header button's keys stay its own
      if (e.key === "Enter" || e.key === " ") onSelect(name);
      else if (e.key === "e" || e.key === "E") edit();
    });
  }

  function anchor(endpoint, side) {  // the port dot's centre in graphview coordinates
    const [b, p] = endpoint.split(".");
    const node = $(`.node[data-block="${b}"]`);
    const dot = node && $(`.port.${side}[data-port="${p}"] .dot`, node);
    if (!dot) return null;
    return { x: node.offsetLeft + dot.offsetLeft + dot.offsetWidth / 2, y: node.offsetTop + dot.offsetTop + dot.offsetHeight / 2,
      bottom: node.offsetTop + node.offsetHeight };
  }

  let rate = null;           // the stream rate in packets/s (app.js), the same on every edge; null: not playing
  function edges(live = rate) {
    rate = live;
    if (!shown()) return;   // hidden: drawn when it shows again (the observer below)
    const view = $("#graphview"), svg = $("#edges");
    svg.replaceChildren();
    view.querySelectorAll(".edge-label").forEach((l) => l.remove());
    place();
    const rowLow = {}, used = {};   // a row's lowest node, and the lanes below it taken so far
    let low = 0;
    view.querySelectorAll(".node").forEach((n) => {
      const b = n.offsetTop + n.offsetHeight, s = slot[n.dataset.block];
      low = Math.max(low, b);
      if (s && !dragged.has(n.dataset.block)) rowLow[s.row] = Math.max(rowLow[s.row] ?? 0, b);
    });
    let deepest = low;
    spec.edges.forEach((e) => {
      const a = anchor(e.src, "out"), b = anchor(e.dst, "in");
      if (!a || !b) return;
      const s = e.src.split(".")[0], t = e.dst.split(".")[0];
      const g = geometry(), direct = neighbours(s, t) ||
        (!(slot[s] && slot[t]) || dragged.has(s) || dragged.has(t)) && b.x > a.x && b.x - a.x < 0.6 * g.w + g.gap;
      const key0 = slot[s] && !dragged.has(s) ? "r" + slot[s].row : "n" + s;   // the lanes under the source's row
      const base = slot[s] && !dragged.has(s) ? rowLow[slot[s].row] : a.bottom;
      const y = direct ? 0 : base + 18 + LANE * (used[key0] = (used[key0] ?? -1) + 1);
      if (!direct) deepest = Math.max(deepest, y);
      const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
      const dpath = direct ? `M${a.x},${a.y} C${a.x + 40},${a.y} ${b.x - 40},${b.y} ${b.x},${b.y}`
        : `M${a.x},${a.y} h14 V${y} H${b.x - 14} V${b.y} h14`;
      const key = `${e.src}->${e.dst}`, lab = document.createElement("span");
      path.setAttribute("d", dpath);
      path.setAttribute("class", "edge " + (e.dtype || "") + (key === selEdge ? " sel" : ""));
      path.dataset.edge = key;
      svg.append(path);
      lab.className = "edge-label" + (pickable() ? " pick" : "") + (key === selEdge ? " sel" : "");
      lab.dataset.edge = key;
      if (pickable()) {   // a wide transparent stroke and the label: a click picks the edge
        const hit = document.createElementNS("http://www.w3.org/2000/svg", "path");
        hit.setAttribute("d", dpath); hit.setAttribute("class", "edge-hit"); hit.dataset.edge = key;
        const pick = () => pickAll({ edge: { src: e.src, dst: e.dst } }, lab);
        hit.addEventListener("click", pick); lab.addEventListener("click", pick);
        svg.append(hit);
      }
      lab.textContent = [e.rate_hz ? `${e.rate_hz / 1e6} MS/s` : Words.dtype(e.dtype), rate ? Words.say(Plots.num(rate, 1, "pkt/s")) : ""]
        .filter(Boolean).join(direct ? "\n" : " · ");   // over a gap: two short lines, so it stays inside the gap
      lab.classList.toggle("two", direct);
      lab.title = "sample rate on this edge, and the stream's packets per second (the same on every edge; Speed sets it)" +
        (pickable() ? ". Click it to insert a block on this edge" : "");
      view.append(lab);
      // a curve over a gap: its label above the higher end, or on the curve's middle when it falls a row (rx to a
      // stacked block), so two edges from one port never share a label's place
      const h = lab.offsetHeight, fall = Math.abs(b.y - a.y) > 2 * h;
      const mx = (a.x + b.x) / 2, top = !direct ? y - 17 : fall ? (a.y + b.y - h) / 2 : Math.min(a.y, b.y) - h - 3;
      lab.style.left = Math.max(0, mx - lab.offsetWidth / 2) + "px"; lab.style.top = top + "px";
    });
    // the edges' own extent, never the view's scroll width: that counts this svg, so a width once grown (a node
    // widened by its code) would hold itself and leave the graph scrolling sideways after the code closed
    let right = view.clientWidth;
    view.querySelectorAll(".node").forEach((n) => { right = Math.max(right, n.offsetLeft + n.offsetWidth); });
    svg.setAttribute("width", right); svg.setAttribute("height", deepest + 20);
    view.style.height = (deepest + (deepest > low ? 14 : 18)) + "px";
  }

  function mark(name) {
    selected = name;
    document.querySelectorAll(".node").forEach((n) => n.classList.toggle("sel", n.dataset.block === name));
  }

  function busy(blocks) {
    document.querySelectorAll(".node").forEach((n) => n.classList.toggle("busy", blocks.includes(n.dataset.block)));
  }

  function downstream(...blocks) {
    const out = new Set(blocks);
    for (let k = 0; k < spec.blocks.length; k++) {
      for (const e of spec.edges) if (out.has(e.src.split(".")[0])) out.add(e.dst.split(".")[0]);
    }
    return [...out];
  }

  // basis: {view: "model" | "RTL" | "board"}; held: {view: reason} a view this backend withholds (its badge says so,
  // never a basis); shown: the glance's view, its badge first
  function badges(block, basis, held = {}, shown = null, titles = {}, absent = {}) {
    const el = $(`.node[data-block="${block}"] .badges`);
    if (!el) return;
    const list = Object.entries(basis).sort(([a], [b]) => (b === shown) - (a === shown));
    el.replaceChildren(...list.map(([v, b]) => {
      const s = document.createElement("span"), why = held[v];
      s.className = "badge" + (v === shown ? " glance" : "");
      const said = why ? (absent[v] ? "absent" : "withheld") : b;
      s.dataset.basis = said; s.dataset.view = v;
      s.textContent = `${titles[v] || v} · ${why ? said : Words.brief(said)}`;
      if (why) s.title = why;
      return s;
    }));
    drawn[block] = list.filter(([v]) => !held[v]).map(([, b]) => b);
    made(block);
    edges();  // a badge row can change the node's height: the routed edges run below the lowest node
  }

  // A block's mark: [its basis, the words]. ``own``: what made the block's output in the run on screen (the session header);
  // ``drawn``: the basis of each of its plots, from their messages. Plots of another basis than the block's are named, so a
  // block that ran as RTL never passes the model's plots off as the RTL's.
  function madeBy(own, drawn) {
    const parts = [...new Set(drawn.flatMap((x) => String(x).split("+")))], first = own || parts.join("+");
    if (!first) return ["", ""];
    const other = parts.filter((x) => !first.split("+").includes(x)), all = drawn.every((x) => !String(x).split("+").some((y) => first.split("+").includes(y)));
    return [first, Words.basis(first) + (other.length ? `; ${all ? "" : "some "}plots: ${Words.basis(other.join("+"))}` : "")];
  }

  // whose code a listing is, from the block's own mark: the Python is always the software model's, whatever ran the block
  // (a listing that is not the model's Python says whose it is: ``whose`` in /api/source)
  function whose(name) {
    const b = spec.blocks.find((x) => x.name === name), [made] = madeBy(b && b.basis, drawn[name] || []);
    const other = made.split("+").filter((x) => x && x !== "model");
    return "the software model's Python" + (other.length ? `, not the ${other.map((x) => Words.basis(x)).join(" or the ")}'s` : "") + " (read-only)";
  }
  function entitle(name) {
    const node = $(`.node[data-block="${name}"]`), k = $("#graph-code");
    if (node && k && coded.has(name)) $("header b", k).textContent = `${$("header b", node).title || name}: ${k.dataset.whose || whose(name)}`;
  }

  const drawn = {};   // {block: the basis of each plot it shows now}, from the messages (badges)
  function made(name) {   // the block's own mark, under its title: written again when its plots or the run changes
    const el = $(`.node[data-block="${name}"] .made`), b = spec.blocks.find((x) => x.name === name);
    if (!el || !b) return;
    if (coded.has(name)) code(name, true);        // another backend: its own listing; else only the heading
    const [basis, words] = madeBy(b.basis, drawn[name] || []);
    if (el.dataset.basis === basis && el.textContent === words) return;
    el.dataset.basis = basis; el.textContent = words; el.hidden = !words;
  }

  const mini = (block) => $(`.node[data-block="${block}"] canvas.mini`);
  // an applied chain (chain_edit.js): the next session's blocks are laid out afresh, not where the old chain put them
  const relayout = () => { for (const k in pos) delete pos[k]; for (const k in slot) delete slot[k]; dragged.clear(); };
  // a new width (a resized window, or the graph shown again after an inside view) lays the blocks out again for it;
  // a dragged block stays where it was put
  let wide = 0;
  // laid out in the next frame, never inside the observer's own callback (Chrome reports that as a ResizeObserver loop)
  new ResizeObserver(() => requestAnimationFrame(() => {
    const v = $("#graphview");
    if (!v.clientWidth) { wide = 0; return; }   // hidden: shown again, it is laid out afresh
    if (v.clientWidth !== wide && spec.blocks.length) { wide = v.clientWidth; layout(); edges(); }
  }))
    .observe($("#graphview"));
  const rebuild = () => (raw ? build(raw, onSelect) : false);
  const markEdge = (key) => { selEdge = key; edges(); };
  const hooks = (o) => { xf = o.transform || xf; post = o.post || post; pickable = o.pickable || pickable; if (o.pick) picks.push(o.pick); };
  return { build, edges, mark, busy, downstream, badges, whose, mini, relayout, rebuild, markEdge, hooks, spec: () => spec,
           editable: () => spec.editable };
})();
