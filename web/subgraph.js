// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 AlgoSilicon Ltd
// A pointer that has already ended (a lifted finger, a synthetic event) has nothing to capture: the gesture
// carries on uncaptured, never an uncaught error.
function capturePointer(el, id) { try { el.setPointerCapture(id); } catch (_) { /* no active pointer */ } }
// Radio Lab stage graph: a block opened into its coarse processing stages (/api/<block>/graph; the RX's rx_stages.json).
// The stages sit in their receive order, wrapped into rows; the control stage is a band below. A graph with
// "layers" (the MAC's high and low MAC) instead gets one labelled band per layer, each stage in its n.layer. Edges carry
// direction only; control's edges are drawn faint. A mouse drags a stage to move it and the background to pan, Ctrl/Cmd
// + wheel to zoom, a plain wheel scrolls the page; on a touch screen one finger scrolls the page (.subsvg touch-action)
// and two fingers pan and pinch-zoom; a click or tap opens the stage's views.
"use strict";

const Sub = (() => {
  const NS = "http://www.w3.org/2000/svg";
  const PER_ROW = 7, COLW = 178, NODEW = 162, NODEH = 108, ROWH = 150, TOP = 14, BAND = "control", LAYER_HEAD = 26;
  const MINI = { x: 8, y: 62, w: 146, h: 38 };
  // the smallest scale a stage is drawn at (its 10 px text at 9 px): a narrow frame wraps the stages into fewer
  // columns, never shrinks them to unreadable text; columns = min(PER_ROW, the stages, what the frame holds at MIN_K)
  const MIN_K = 0.9;
  const perRow = (count, frame) => Math.max(1, Math.min(PER_ROW, count, Math.floor((frame / MIN_K - 8) / COLW)));   // each stage's live mini-plot, as each block of the chain has one
  let minis = {}, rtlMinis = {}, made = {};     // made: the bases of a stage's views, where the profile says them
  let G = null, pos = {}, view = { x: 0, y: 0, k: 1 }, onPick = () => {}, picked = null, traced = new Set();
  let coded = null;          // the stage whose code card is open: the card sits beside that stage and follows it
  let block = null;          // the block opened
  let openRequest = 0;

  const el = (tag, attrs = {}, parent) => {
    const e = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    if (parent) parent.append(e);
    return e;
  };

  function layout(g, frame) {  // receive order wrapped at perRow; the control band, when there is one, under the rows
    if (g.layers && g.layers.length) return layered(g, frame);
    const p = {}, main = g.nodes.filter((n) => n.id !== BAND), cols = perRow(main.length, frame);
    main.forEach((n, i) => { p[n.id] = { x: 8 + (i % cols) * COLW, y: TOP + Math.floor(i / cols) * ROWH }; });
    const rows = Math.ceil(main.length / cols), bandY = TOP + rows * ROWH + 10, band = g.nodes.some((n) => n.id === BAND);
    if (band) p[BAND] = { x: 8 + ((cols - 1) * COLW) / 2, y: bandY };
    return { pos: p, width: 8 + cols * COLW, height: band ? bandY + NODEH + 12 : TOP + (rows - 1) * ROWH + NODEH + 12 };
  }

  // one band per layer, in g.layers order: its stages in graph order, wrapped at PER_ROW inside the band, under a
  // labelled rectangle (n.layer names the band)
  function layered(g, frame) {
    const p = {}, bands = [], widest = Math.max(1, ...g.layers.map((L) => g.nodes.filter((n) => n.layer === L.id).length));
    const cols = perRow(widest, frame);
    let y = TOP;
    for (const L of g.layers) {
      const mine = g.nodes.filter((n) => n.layer === L.id), rows = Math.max(1, Math.ceil(mine.length / cols));
      mine.forEach((n, i) => { p[n.id] = { x: 8 + (i % cols) * COLW, y: y + LAYER_HEAD + Math.floor(i / cols) * ROWH }; });
      const h = LAYER_HEAD + (rows - 1) * ROWH + NODEH + 10;
      bands.push({ id: L.id, label: L.label, y, h });
      y += h + 14;
    }
    return { pos: p, bands, width: 8 + cols * COLW, height: y };
  }

  function drawBands(bands, world, width) {
    const layer = el("g", { id: "sub-layers" }, world);
    for (const b of bands) {
      const g = el("g", { class: "sub-layer" }, layer);
      g.dataset.layer = b.id;
      el("rect", { x: 0, y: b.y, width: width - 8, height: b.h, rx: 8 }, g);
      el("text", { x: 10, y: b.y + 16, class: "sub-layer-label" }, g).textContent = b.label;
    }
  }

  function bases(n) {
    const b = [];
    if (made[n.id]) return made[n.id];
    if (n.model && n.model.length) b.push("model");
    if (traced.has(n.id)) b.push("RTL");
    return b.length ? b : ["none"];
  }

  function edgePath(e) {
    const a = pos[e.src], b = pos[e.dst];
    if (!a || !b) return "";
    if (e.src === BAND || e.dst === BAND) {  // control: vertical, centre to centre
      const down = a.y < b.y, x1 = a.x + NODEW / 2, y1 = a.y + (down ? NODEH : 0), x2 = b.x + NODEW / 2, y2 = b.y + (down ? 0 : NODEH);
      return `M${x1},${y1} C${x1},${(y1 + y2) / 2} ${x2},${(y1 + y2) / 2} ${x2},${y2}`;
    }
    if (Math.abs(a.y - b.y) > 1) {  // across rows: bottom of one to top of the other
      const down = a.y < b.y, x1 = a.x + NODEW / 2, y1 = a.y + (down ? NODEH : 0), x2 = b.x + NODEW / 2, y2 = b.y + (down ? 0 : NODEH);
      return `M${x1},${y1} C${x1},${(y1 + y2) / 2} ${x2},${(y1 + y2) / 2} ${x2},${y2}`;
    }
    const x1 = a.x + NODEW, y1 = a.y + NODEH / 2, x2 = b.x, y2 = b.y + NODEH / 2;
    const dx = Math.max(30, Math.abs(x2 - x1) / 2);
    return `M${x1},${y1} C${x1 + dx},${y1} ${x2 - dx},${y2} ${x2},${y2}`;
  }

  const label = (id) => (G.nodes.find((n) => n.id === id) || { label: id }).label;

  function drawEdges() {
    const layer = document.getElementById("sub-edges");
    layer.replaceChildren();
    const order = G.nodes.map((n) => n.id);
    for (const e of G.edges) {
      const ctl = e.src === BAND || e.dst === BAND, i = order.indexOf(e.src), j = order.indexOf(e.dst);
      const p = el("path", { d: edgePath(e), class: "sub-edge" + (ctl ? " ctl" : j === i + 1 ? "" : " skip"), "marker-end": "url(#sub-arrow)" }, layer);
      p.dataset.src = e.src; p.dataset.dst = e.dst;
      el("title", {}, p).textContent = `${label(e.src)} -> ${label(e.dst)}`;
    }
  }

  // at most three lines, each measured at the node text's own font so none runs past the node's box; the third
  // ends in an ellipsis when the text goes on
  let pen = null;
  const width = (s) => {
    if (!pen) { pen = document.createElement("canvas").getContext("2d"); pen.font = `10px ${getComputedStyle(document.body).fontFamily}`; }
    return pen.measureText(s).width;
  };
  // one line cut to ``px`` at ``font`` with an ellipsis (the whole text stays in the node's tooltip)
  function fit(text, px, font) {
    const f = pen && pen.font; width("");
    pen.font = `${font} ${getComputedStyle(document.body).fontFamily}`;
    let t = String(text);
    while (t && pen.measureText(t === String(text) ? t : t + "…").width > px) t = t.slice(0, -1);
    pen.font = f || `10px ${getComputedStyle(document.body).fontFamily}`;
    return t === String(text) ? t : t.trimEnd() + "…";
  }

  // a stage's title: the whole name, its font stepped down from 11 px to 9 px until it fits; cut with an ellipsis
  // only past that (a name such as "OFDM demodulation" read "OFDM demodulati…" at 11 px, review 2026-12-15)
  const TITLE_PX = NODEW - 50;   // left of the </> badge
  function titleFit(text, px = TITLE_PX) {
    for (const size of [11, 10.5, 10, 9.5, 9]) {
      const t = fit(text, px, `600 ${size}px`);
      if (t === String(text) || size === 9) return { text: t, size };
    }
  }

  function wrap(text, px) {
    const fits = (s) => width(s) <= px, lines = [""];
    const words = text.split(" ");
    let k = 0;
    for (; k < words.length; k++) {
      const next = (lines[lines.length - 1] + " " + words[k]).trim();
      if (fits(next) || !lines[lines.length - 1]) { lines[lines.length - 1] = next; continue; }
      if (lines.length === 3) break;
      lines.push(words[k]);
    }
    let last = lines[lines.length - 1];
    if (k < words.length || !fits(last)) {
      while (last && !fits(last + "…")) last = last.slice(0, -1);
      lines[lines.length - 1] = last.trimEnd() + "…";
    }
    return lines;
  }

  function node(n, layer) {
    const g = el("g", { class: "sub-node stage" + (n.id === BAND ? " band" : ""), tabindex: 0, role: "button", "aria-label": n.label }, layer);
    g.dataset.name = n.id;
    el("rect", { width: NODEW, height: NODEH, rx: 6 }, g);
    const tf = titleFit(n.label), name = el("text", { x: 16, y: 17, class: "sub-name" }, g);   // left of </>
    name.textContent = tf.text;
    if (tf.size !== 11) name.style.fontSize = `${tf.size}px`;
    wrap(n.function, NODEW - 22).forEach((line, i) => { el("text", { x: 16, y: 32 + i * 12, class: "sub-prim" }, g).textContent = line; });
    el("g", { class: "sub-mini", transform: `translate(${MINI.x},${MINI.y})` }, g);
    const b = bases(n);
    b.forEach((basis, i) => el("circle", { cx: 8, cy: 12 + i * 9, r: 3.5, class: "sub-dot", "data-basis": basis }, g));
    el("title", {}, g).textContent = `${n.label}: ${n.function}${b[0] === "none" ? "" : `\nviews: ${b.join(", ")}`}` +
      (n.model && n.model.length ? `\nmodel taps: ${n.model.join(", ")}` : "");
    const c = el("g", { class: "sub-code-btn" + (coded === n.id ? " on" : ""), role: "button", tabindex: 0,
      "aria-label": `${n.label}: show its code` }, g);
    el("rect", { x: NODEW - 30, y: 5, width: 25, height: 14, rx: 3 }, c);
    el("rect", { x: 0, y: 0, width: 0, height: 0, class: "hit" }, c);      // a finger's own area (reach)
    el("text", { x: NODEW - 17.5, y: 15, "text-anchor": "middle" }, c).textContent = "</>";
    c.addEventListener("pointerdown", (e) => e.stopPropagation());
    c.addEventListener("click", (e) => { e.stopPropagation(); code(coded === n.id ? null : n.id); });
    c.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.stopPropagation(); code(coded === n.id ? null : n.id); } });
    g.setAttribute("transform", `translate(${pos[n.id].x},${pos[n.id].y})`);
    drag(g, n.id);
  }

  // the stages with RX knobs: a "knobs" tag on the node, filled when a knob is away from its default
  function setTuned(map) {
    document.querySelectorAll("#subsvg .sub-node.stage").forEach((g) => {
      g.querySelector(".sub-tune")?.remove();
      const st = map[g.dataset.name];
      if (!st) return;
      const t = el("g", { class: "sub-tune" + (st === "moved" ? " moved" : "") }, g);
      // a tab on the node's top edge, clear of the title row (the rows' gap above holds it)
      el("rect", { x: NODEW - 72, y: -7, width: 38, height: 14, rx: 3 }, t);
      el("text", { x: NODEW - 53, y: 3, "text-anchor": "middle" }, t).textContent = "knobs";
      el("title", {}, t).textContent = st === "moved" ? "a knob of this stage is away from its default" : "this stage has knobs";
    });
  }

  // the minis for one packet: {stage: {kind: line | dots | bars | bits | text, ...} | null}, drawn into the nodes
  // rtl: the stages of a held RTL trace of this packet (inside a lease): drawn under the model's, in the RTL colour
  function setMinis(m, rtl, by) {
    minis = m || {}; rtlMinis = rtl || {};
    const was = JSON.stringify(made);
    made = by || {};
    entitle();
    if (G && JSON.stringify(made) !== was) render();      // the dots say what made the stage's plots
    document.querySelectorAll(".sub-node").forEach((g) => drawMini(g));
  }

  function drawMini(g) {
    const box = g.querySelector(".sub-mini");
    if (!box) return;
    const m = minis[g.dataset.name], r = rtlMinis[g.dataset.name], snapshot = JSON.stringify([m, r]);
    if (box.miniSnapshot === snapshot) return;
    box.miniSnapshot = snapshot;
    box.replaceChildren();
    g.classList.toggle("rtl-mini", !!r);
    g.classList.toggle("unused", !!m?.unused);
    if (!r) return plot(box, m, MINI.w, MINI.h, "");
    const half = (MINI.h - 2) / 2;
    plot(el("g", {}, box), m, MINI.w, half, "");
    plot(el("g", { transform: `translate(0,${half + 2})` }, box), r, MINI.w, half, " rtl");
    el("text", { x: MINI.w - 3, y: half + 10, "text-anchor": "end", class: "mini-tag" }, box).textContent = "RTL";
  }

  function plot(box, m, w, h, cls) {
    if (m && m.unused) {   // a stage this run does not exercise: a grey chip, the profile's reason its tooltip
      const c = el("g", { class: "mini-unused" }, box);
      el("rect", { x: 8, y: h / 2 - 8, width: w - 16, height: 16, rx: 8 }, c);
      el("text", { x: w / 2, y: h / 2 + 3, "text-anchor": "middle" }, c).textContent = "not used in this run";
      el("title", {}, c).textContent = m.unused;
      return;
    }
    el("rect", { width: w, height: h, rx: 3, class: "mini-bg" + cls }, box);
    if (!m) { el("text", { x: w / 2, y: h / 2 + 3, "text-anchor": "middle", class: "mini-none" }, box).textContent = "no view on this packet"; return; }
    if (m.kind === "text") {   // one line cut to the tile with an ellipsis; the whole text its tooltip
      let t = String(m.t);
      while (t && width(t + (t === String(m.t) ? "" : "…")) > w - 8) t = t.slice(0, -1);
      const line = el("text", { x: 4, y: h / 2 + 3, class: "mini-text" }, box);
      line.textContent = t === String(m.t) ? t : t.trimEnd() + "…";
      el("title", {}, line).textContent = m.t;
      return;
    }
    if (m.kind === "line" || m.kind === "bars") {
      const y = m.y, lo = Math.min(...y), hi = Math.max(...y), span = hi - lo || 1;
      const X = (i) => 2 + (i * (w - 4)) / Math.max(1, y.length - 1), Y = (v) => h - 3 - ((v - lo) / span) * (h - 6);
      if (m.kind === "line") el("polyline", { points: y.map((v, i) => `${Math.round(X(i) * 10) / 10},${Math.round(Y(v) * 10) / 10}`).join(" "), class: "mini-line" + cls }, box);
      else { const bw = (w - 4) / y.length; y.forEach((v, i) => el("rect", { x: 2 + i * bw, y: Y(v), width: Math.max(1, bw - 0.5), height: h - 3 - Y(v), class: "mini-bar" + cls }, box)); }
      return;
    }
    if (m.kind === "dots") {   // fixed scale, as the constellation panel: a unit-power QAM fits
      const s = (h - 6) / 3;
      for (let i = 0; i < m.xy.length; i += 2) el("circle", { cx: w / 2 + m.xy[i] * s, cy: h / 2 - m.xy[i + 1] * s, r: 1.1, class: "mini-dot" }, box);
      return;
    }
    if (m.kind === "bits") {
      const cols = 48, c = (w - 4) / cols, rh = (h - 6) / Math.ceil(m.b.length / cols);
      m.b.forEach((b, i) => { if (b) el("rect", { x: 2 + (i % cols) * c, y: 3 + Math.floor(i / cols) * rh, width: c, height: rh, class: "mini-bit" + cls }, box); });
      return;
    }
    if (m.kind === "runs") {   // strobes: one lane each, a run's shade is its duty
      const lh = (h - 4) / m.lanes.length;
      m.lanes.forEach((lane, i) => lane.forEach(([a, b, d]) => el("rect", { x: 2 + a * (w - 4), y: 2 + i * lh,
        width: Math.max(0.8, (b - a) * (w - 4)), height: Math.max(1, lh - 1), class: "mini-bar" + cls, opacity: Math.round((0.15 + 0.85 * d) * 100) / 100 }, box)));
    }
  }

  function card() {
    let k = document.getElementById("sub-code");
    if (!k) {
      k = document.createElement("div");
      k.id = "sub-code"; k.className = "sub-code"; k.hidden = true;
      k.innerHTML = '<header><b></b><button type="button" class="open" aria-label="close the code">close</button></header><div class="node-code"></div>';
      k.querySelector("button").addEventListener("click", () => code(null));
      document.getElementById("subsvg").parentElement.append(k);
    }
    return k;
  }

  function code(id) {     // open (id) or close (null) the stage's code card
    coded = id;
    document.querySelectorAll(".sub-code-btn").forEach((b) => b.classList.toggle("on", b.parentNode.dataset.name === id));
    const k = card();
    k.hidden = !id;
    k.dataset.backend = (document.getElementById("backend") || {}).value || "";
    if (!id) return;
    k.dataset.whose = "";
    entitle();
    Code.into(k.querySelector(".node-code"), "stage=" + encodeURIComponent(id) + "&block=" + encodeURIComponent(block)).then((d) => {
      if (d && coded === id) { k.dataset.whose = d.whose || ""; entitle(); }
      place();
    });
    place();
  }

  function entitle() {   // whose code it is; again with each run's plots, which decide the block's own words
    const k = document.getElementById("sub-code");
    if (coded && k) k.querySelector("header b").textContent = `${label(coded)}: ${k.dataset.whose || Graph.whose(block)}`;
  }

  // the page switched the backend: an open listing is the old one's, so the new one's is fetched (as a block's is)
  function recode() {
    const k = document.getElementById("sub-code");
    if (coded && k && k.dataset.backend !== document.getElementById("backend").value) code(coded);
  }

  function place() {      // beside the stage: right of it if there is room, else left; inside the view
    const k = document.getElementById("sub-code"), svg = document.getElementById("subsvg");
    const n = coded && svg.querySelector(`.sub-node[data-name="${CSS.escape(coded)}"] rect`);
    if (!k || k.hidden || !n) return;
    const w = svg.parentElement.getBoundingClientRect(), r = n.getBoundingClientRect();
    const cw = k.offsetWidth, ch = k.offsetHeight;
    let x = r.right - w.left + 8;
    if (x + cw > w.width) x = r.left - w.left - cw - 8;
    k.style.left = Math.max(0, Math.min(x, w.width - cw)) + "px";
    k.style.top = Math.max(0, Math.min(r.top - w.top, w.height - ch)) + "px";
  }

  function render() {
    const svg = document.getElementById("subsvg");
    svg.replaceChildren();
    const defs = el("defs", {}, svg);
    const m = el("marker", { id: "sub-arrow", viewBox: "0 0 8 8", refX: 7, refY: 4, markerWidth: 7, markerHeight: 7, orient: "auto" }, defs);
    el("path", { d: "M0,0 L8,4 L0,8 z", class: "sub-arrowhead" }, m);
    const L = layout(G, svg.getBoundingClientRect().width || 8 + PER_ROW * COLW), world = el("g", { id: "sub-world" }, svg);
    for (const [k, v] of Object.entries(L.pos)) pos[k] ||= v;
    if (L.bands) drawBands(L.bands, world, L.width);
    el("g", { id: "sub-edges" }, world);
    const nodes = el("g", {}, world);
    G.nodes.forEach((n) => node(n, nodes));
    document.querySelectorAll(".sub-node").forEach((g) => drawMini(g));
    drawEdges();
    if (!view.fitted) {   // the frame as tall as the graph at the width's scale: no empty band below it; a tall graph
      // (a phone's wrapped rows) up to most of the screen before it scales down
      const k = Math.min(1.4, svg.getBoundingClientRect().width / L.width);
      const top = Math.max(500, Math.round(0.85 * window.innerHeight));
      svg.style.height = Math.round(Math.min(top, Math.max(120, L.height * k + 8))) + "px";
      view = { x: 0, y: 0, k: Math.min(k, svg.getBoundingClientRect().height / L.height), fitted: true };
    }
    apply();
    mark(picked);
  }

  function apply() {
    const w = document.getElementById("sub-world");
    if (w) w.setAttribute("transform", `translate(${view.x},${view.y}) scale(${view.k})`);
    if (matchMedia("(pointer: coarse)").matches) {     // </> is drawn small: under a finger 32 screen pixels answer, at most half the tile
      const s = Math.min(NODEW / 2, Math.max(32, 32 / view.k));
      document.querySelectorAll(".sub-code-btn .hit").forEach((r) => { r.setAttribute("x", NODEW - s); r.setAttribute("width", s); r.setAttribute("height", s); });
    }
    place();
  }

  function drag(g, name) {
    let start = null;
    g.addEventListener("pointerdown", (e) => {   // a touch never moves a stage: a swipe is the browser's (it scrolls)
      e.stopPropagation();
      start = { x: e.clientX, y: e.clientY, px: pos[name].x, py: pos[name].y, moved: false, touch: e.pointerType === "touch" };
      if (!start.touch) capturePointer(g, e.pointerId);
    });
    g.addEventListener("pointermove", (e) => {
      if (!start) return;
      const dx = (e.clientX - start.x) / view.k, dy = (e.clientY - start.y) / view.k;
      if (Math.abs(dx) + Math.abs(dy) > 3) start.moved = true;
      if (!start.moved || start.touch) return;
      pos[name] = { ...pos[name], x: start.px + dx, y: start.py + dy };
      g.setAttribute("transform", `translate(${pos[name].x},${pos[name].y})`);
      place();
      document.querySelectorAll(`#sub-edges path`).forEach((p) => {
        if (p.dataset.src === name || p.dataset.dst === name) p.setAttribute("d", edgePath({ src: p.dataset.src, dst: p.dataset.dst }));
      });
    });
    g.addEventListener("pointerup", () => { if (start && !start.moved) pick(name); start = null; });
    g.addEventListener("pointercancel", () => { start = null; });
    g.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") pick(name); });
  }

  function panzoom(svg) {
    let start = null;
    svg.addEventListener("pointerdown", (e) => {   // a mouse or pen pans; one finger is the page's (touch() below)
      if (e.pointerType === "touch") return;
      start = { x: e.clientX, y: e.clientY, vx: view.x, vy: view.y }; capturePointer(svg, e.pointerId);
    });
    svg.addEventListener("pointermove", (e) => { if (start) { view.x = start.vx + e.clientX - start.x; view.y = start.vy + e.clientY - start.y; apply(); } });
    svg.addEventListener("pointerup", () => { start = null; });
    svg.addEventListener("pointercancel", () => { start = null; });
    touch(svg);
    svg.addEventListener("wheel", (e) => {   // a plain wheel scrolls the page; Ctrl/Cmd + wheel (or a pinch) zooms
      if (!(e.ctrlKey || e.metaKey)) return;
      e.preventDefault();
      const r = svg.getBoundingClientRect(), mx = e.clientX - r.left, my = e.clientY - r.top;
      const k = Math.min(4, Math.max(0.3, view.k * Math.exp(-e.deltaY / 400)));
      view.x = mx - ((mx - view.x) * k) / view.k; view.y = my - ((my - view.y) * k) / view.k; view.k = k;
      apply();
    }, { passive: false });
  }

  // Two fingers pan and pinch-zoom the diagram, the point between them kept under them; one finger is left to the
  // browser, which scrolls the page. A gesture the browser already scrolls is uncancelable and stays its own.
  function touch(svg) {
    let t0 = null;
    const mid = (ts, r) => ({ x: (ts[0].clientX + ts[1].clientX) / 2 - r.left, y: (ts[0].clientY + ts[1].clientY) / 2 - r.top });
    const gap = (ts) => Math.hypot(ts[0].clientX - ts[1].clientX, ts[0].clientY - ts[1].clientY) || 1;
    svg.addEventListener("touchstart", (e) => {
      if (e.touches.length !== 2) { t0 = null; return; }
      const m = mid(e.touches, svg.getBoundingClientRect());
      t0 = { d: gap(e.touches), wx: (m.x - view.x) / view.k, wy: (m.y - view.y) / view.k, k: view.k };
    }, { passive: true });
    svg.addEventListener("touchmove", (e) => {
      if (!t0 || e.touches.length !== 2 || !e.cancelable) return;
      e.preventDefault();
      const m = mid(e.touches, svg.getBoundingClientRect());
      view.k = Math.min(4, Math.max(0.3, (t0.k * gap(e.touches)) / t0.d));
      view.x = m.x - t0.wx * view.k; view.y = m.y - t0.wy * view.k;
      apply();
    }, { passive: false });
    const lift = (e) => { if (e.touches.length < 2) t0 = null; };
    svg.addEventListener("touchend", lift);
    svg.addEventListener("touchcancel", lift);
  }

  function mark(name) {
    document.querySelectorAll(".sub-node").forEach((n) => n.classList.toggle("sel", n.dataset.name === name));
    document.querySelectorAll("#sub-edges path").forEach((p) =>
      p.classList.toggle("hot", !!name && (p.dataset.src === name || p.dataset.dst === name)));
  }

  function pick(name) { picked = name; mark(name); onPick(name); }

  async function open(pickCb, name = "rx") {
    onPick = pickCb;
    const request = ++openRequest;
    const r = await fetch(api(`api/${name}/graph`), { cache: "no-store" });
    const g = await r.json();
    if (request !== openRequest) return null;
    if (block !== name) { pos = {}; picked = null; view = { x: 0, y: 0, k: 1 }; traced = new Set(); minis = {}; rtlMinis = {}; made = {}; code(null); }
    block = name; G = g;
    const svg = document.getElementById("subsvg");
    if (!svg.dataset.wired) { panzoom(svg); svg.dataset.wired = "1"; }
    render();
    return G;
  }

  function setTraced(names) { traced = new Set(names); if (G) render(); }

  return { open, render, setTraced, pick, code, recode, setMinis, setTuned, titleFit, graph: () => G, label: (id) => (G ? label(id) : id), fit: () => { view.fitted = false; render(); } };
})();
