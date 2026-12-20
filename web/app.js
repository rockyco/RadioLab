// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 AlgoSilicon Ltd
// Radio Lab view client: decodes view messages (4-byte LE header length, JSON header, body) from /ws, keeps
// each block's latest views, draws the graph (graph.js), the selected block's panel and knobs (knobs.js) with
// canvas 2D (plots.js; draw.js schedules). Backends differ only by the basis each message carries.
"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const PANELS = {
  envelope: ["Time envelope |x|", "Fields from the receiver model's own offsets; shaded per field."],
  spectrum: ["Spectrum", "Welch power per bin, dB; centre is DC."],
  waterfall: ["Waterfall", "Newest row at the bottom, rolling up; darker is stronger."],
  persistence: ["Persistence spectrum", "How often each power level is reached in each bin, since the settings last changed."],
  constellation: ["Constellation", "Equalised data tones."],
  correlation: ["Correlation", "L-STF autocorrelation and L-LTF cross-correlation."],
  packets: ["Packets", ""],
  bytes: ["Bytes", ""],
  estimates: ["Receiver estimates", "Each estimate of the packet shown."],
  decision: ["Decision", "The block's decision marks, drawn over its upstream block's panel (it passes those samples on)."],
  raster: ["Payload", "The octets of the source a packet carries."],
  segments: ["Segments", "The packet as built, a span per field or piece by its size."],
  tiles: ["Packets as received", "A tile per packet: green kept (and acknowledged), amber failed its check, red nothing decoded."],
  media: ["Image / video", "The JPEG frame as sent (Source), as the MAC cuts it into fragments, one MPDU each (MAC TX: a cell per fragment, labelled sequence/fragment number), or as reassembled from the packets that arrived (Compare, MAC RX): grey where a fragment was lost and filled with 0x80, as the webcam link does."],
};
const S = { blocks: {}, rows: new Map(), diffs: new Map(), sel: null, pick: null, knobs: {}, viewKnobs: [], spec: {} };
let sock = null, dirty = new Set(), lastEdges = 0;
// A random id per tab: a public server keeps each visitor's own session under it (a private one ignores it).
const VISITOR = (() => {
  let v = sessionStorage.getItem("radiolab-v");
  if (!v) { v = Array.from(crypto.getRandomValues(new Uint8Array(12)), (b) => b.toString(16).padStart(2, "0")).join(""); sessionStorage.setItem("radiolab-v", v); }
  return v;
})();
const api = (path) => path + (path.includes("?") ? "&" : "?") + "v=" + VISITOR;   // paths are page-relative

const blk = (n) => (S.blocks[n] ||= { views: {}, basis: {}, order: [] });
const knob = (name) => (S.viewKnobs.find((k) => k.name === name) || {}).value;

function reset(keepSel) {
  S.blocks = {}; S.rows = new Map(); S.diffs = new Map(); S.pick = null;
  for (const k in rolls) delete rolls[k];   // rows still queued belong to the old stream
  if (!keepSel) { S.sel = null; $("#panels").replaceChildren(); }
  document.querySelectorAll(".badges").forEach((b) => b.replaceChildren());
}

function decode(buf) {
  const n = new DataView(buf).getUint32(0, true);
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, n)));
  const rest = buf.slice(4 + n, buf.byteLength - 4 * (header.keep || 0));   // kept samples (protocol.strip): never data
  // A shaped message is data even with no elements (a run whose packets decode no symbols: shape [0, 2]): an empty
  // array, never null, so it replaces a cleared accumulating view and says "none" instead of leaving it "Cleared".
  let body = null;
  if (rest.byteLength || header.shape) body = header.dtype === "f32" ? new Float32Array(rest) : new Uint8Array(rest);
  return [header, body];
}

function connect(backend) {
  if (sock) { sock.onclose = null; sock.onmessage = null; sock.close(); }
  $("#replay-end").hidden = true; note("");   // a new stream: the last one's messages (a refusal) are done
  reset(false);
  S.epoch = NaN;                              // a new connection counts its runs from 1
  S.asked = backend;                          // what the page reopens when it resumes (presence.js)
  const q = new URLSearchParams();
  q.set("rate", new URLSearchParams(location.search).get("rate") || $("#speed").value);
  if (backend) q.set("backend", backend);
  q.set("v", VISITOR);
  const scheme = location.protocol === "https:" ? "wss://" : "ws://";
  // relative to the page, so the lab also works mounted under a path (e.g. https://host/radio-lab/)
  const base = location.pathname.endsWith("/") ? location.pathname : location.pathname.replace(/[^/]*$/, "");
  sock = new WebSocket(scheme + location.host + base + "ws?" + q);
  sock.binaryType = "arraybuffer";
  let opened = false;
  sock.onopen = () => { opened = true; setStatus("connected"); Presence.opened(); };
  sock.onclose = (event) => {
    if (event.code === 4001) return Presence.expired();
    if (!Presence.closed()) setStatus(opened ? "stream ended" : "could not connect: the demo may be at its visitor limit, try again shortly");
  };
  sock.onmessage = (e) => { if (typeof e.data !== "string") handle(...decode(e.data)); };
}

function send(cmd) { if (sock && sock.readyState === WebSocket.OPEN) sock.send(JSON.stringify(cmd)); }
function setStatus(text) { $("#status").textContent = text; }
// The status word: the backend's own basis as its session header states it ("live" or "replay": a recorded run is
// never "live"), "paused" while the visitor or a hidden tab holds the stream; the last packet beside it.
function streamStatus() {
  const word = Presence.paused() || (S.header && S.header.stream) || "connected";
  // the run count (the stream loops its run: a run of one packet otherwise reads "packet 0" for ever)
  const run = S.run > 1 ? `, run ${S.run}` : "";
  return S.lastPacket != null ? `${word}, packet ${S.lastPacket}${run}` : word;
}
function showStream() { setStatus(streamStatus()); }
function note(text, err) { const m = $("#insp-msg"); m.textContent = text || ""; m.classList.toggle("err", !!err); }

function onSession(h) {
  if (window.Release) Release.session(h);   // which release notes apply to this profile, or none (release.js)
  // which run of the stream this is: counted from 1 again when the backend or a setting (views_epoch) changes
  const same = S.header && S.header.backend === h.backend && S.epoch === h.views_epoch;
  S.run = same ? (S.run || 1) + 1 : 1; S.epoch = h.views_epoch;
  // which run's header the page shows: a backend switch is done when a newer header names that backend
  S.header = { backend: h.backend, seq: (S.header ? S.header.seq : 0) + 1, stream: h.stream, tally: h.tally,
    packet_s: h.packet_s || (S.header && S.header.packet_s),   // the packet interval at Speed 1x
    inside_refresh_s: h.inside_refresh_s };                    // the profile's stage re-fetch interval, if declared
  S.lastPacket = null;
  const backends = h.backends || {};
  const names = Array.isArray(backends) ? backends : Object.keys(backends);
  const sel = $("#backend");
  // a backend this server refuses is listed too, with its reason: picking it says why (setKnob), as other refusals do
  S.refusedBackends = h.refused_backends || {};
  // the menu lists only what runs here: a backend this host refuses is not offered (a set of it still gets its sentence)
  sel.replaceChildren(...names.map((n) => new Option(n, n)));
  sel.value = names.includes(h.backend) ? h.backend : names[0] || "";
  sel.disabled = names.length < 2;
  // how fast each backend computed its last run (not the stream rate on the edges, which the Speed sets)
  // only what was measured: the header carries the current backend's run (a replayed board run computes nothing here)
  const rates = names.flatMap((n) => {
    const r = Array.isArray(backends) ? null : backends[n] && backends[n].packets_per_s;
    const timed = !Array.isArray(backends) && backends[n] && backends[n].timed;   // what the rate measured, if not the run
    return r == null ? [] : [`${n} ${Plots.sig(r, 3, "packets/s")}` + (timed ? ` (${timed})` : "")];
  });
  const speed = rates.length ? "Compute speed: " + rates.join(", ") : h.backend === "board" ? (h.board && h.board.note) || "Board: a recorded run, replayed" : "";
  $("#throughput").textContent = speed;
  const run = $("#run-label");   // the run's label, a build id in it said in words on hover
  run.textContent = h.label ? (speed ? " | " : "") + h.label : "";
  // a private server sends the build ids (``label_ids``); a public one says the build in words only
  run.title = !h.label ? "" : h.label_title ? h.label_title : (h.label_ids || []).length ? `The FPGA build (the bitstream) the run was recorded on: ${h.label_ids.join(", ")}`
    : /FPGA build/.test(h.label) ? "The FPGA build (the bitstream) the run was recorded on."
    : "The run shown: a board label names the FPGA build (the bitstream) the run was recorded on.";
  const perS = S.header.packet_s ? ` (1x = ${Plots.sig(1 / S.header.packet_s, 3, "packets/s")})` : "";
  $("#throughput").title = "How fast each receiver computed its last run. The pkt/s on the edges is the stream: " +
    `the packets played per second, set by Speed${perS}, and no faster than the receiver computes them: ` +
    "a run computed slower than it plays waits for the next.";
  // what the profile offers, as its header says: its Python (the </>), an editor on its chain, the bases it draws on
  const graph = { ...(h.graph || { blocks: [] }), source: h.source, chain_edit: h.chain_edit };
  guide(h);
  S.spec = Object.fromEntries((graph.blocks || []).map((b) => [b.name, b]));
  S.knobs = Object.fromEntries((graph.blocks || []).map((b) => [b.name, b.knobs || []]));
  S.viewKnobs = (h.knobs && h.knobs.views) || [];
  Graph.busy([]);
  const epoch = h.views_epoch, fresh = S.viewsEpoch != null && epoch != null && epoch !== S.viewsEpoch;
  S.viewsEpoch = epoch; S.holdAccumulated = false;     // the next run's views, whatever came before, are its own
  if (Graph.build(graph, select)) {   // a new structure: start the views afresh
    reset(true);
    if (S.sel) select(S.sel);
    return;
  }
  // the same structure again (every loop of the stream, a knob change): the badges, panels and plots stay and are
  // redrawn in place as the run's views arrive, so nothing on the page changes height between runs
  nextRun();
  if (fresh) clearAccumulated();
  const k = JSON.stringify([S.knobs[S.sel], S.viewKnobs]);
  if (S.sel && k !== S.knobKey && !editing()) renderKnobs();
  // the open block's stage knobs (any block with a stage graph, not only the RX) and the nodes' tags: re-rendered when
  // a session message changes them, since the quiet view refreshes keep the panels and leave the knobs alone
  const rk = JSON.stringify([Inside.block(), S.knobs[Inside.block()]]);
  if (rk !== S.rxKey) { S.rxKey = rk; Inside.tuning(); }
}

// The views that add up over packets (the constellation, the persistence spectrum, the spectrum's holds) restart on the
// server when a setting changes (wifi_live.views_state, its views_epoch in the session header); the page clears them at
// that run's header, before its first packet, so the old settings' picture (another MCS's grid) never lingers.
// A setting sent from this page clears them at once (the new run takes the server a second or so to compute), and the
// old run's messages still in flight are dropped until the next run's header arrives (S.holdAccumulated). A refused or
// unchanged setting restarts nothing on the server; its next messages carry the whole accumulated view again.
const ACCUMULATED = ["constellation", "persistence", "spectrum"];
function clearAccumulated(hold = false) {
  S.holdAccumulated = S.holdAccumulated || hold;
  for (const [name, b] of Object.entries(S.blocks)) {
    ACCUMULATED.forEach((v) => { if (v in b.views) { delete b.views[v]; dirty.add(name + "/" + v); } });
  }
  requestAnimationFrame(draw);
}

function nextRun() {   // packet cells of the last run stay (dimmed) until this run's row for them arrives
  S.rows = new Map(); S.diffs = new Map();
  tally();
  const grid = $("#grid");
  if (!grid) return;
  grid.querySelectorAll(".cell.stale").forEach((c) => c.remove());   // not refreshed for a whole run: gone
  grid.querySelectorAll(".cell").forEach((c) => c.classList.add("stale"));
}

function replayEnded(h) {   // a recorded board run ended: its last packet stays; go live, or replay it, by a button
  const box = $("#replay-end"), live = (h.live || []).filter((n) => [...$("#backend").options].some((o) => o.value === n));
  const button = (text, be, title) => { const b = document.createElement("button"); b.type = "button";
    b.textContent = text; b.title = title; b.dataset.backend = be; b.addEventListener("click", () => setKnob("rx", "backend", be)); return b; };
  const msg = document.createElement("span"); msg.textContent = h.message || "the recorded board run ended";
  box.replaceChildren(msg, ...live.map((n) => button(`go live: ${n}`, n, `stream the ${n} backend`)),
                      button("replay the recording", "board", "play the recorded board run again from its start"));
  box.hidden = false;
  setStatus("board replay ended");
}

// The graph's guide says what this page offers (the session header): the editor's sentences only where the chain
// can be edited, and only the badges of the bases its views draw on (``bases``; every one where the header names none).
function guide(h) {
  const off = h.chain_edit === false, bases = Array.isArray(h.bases) ? h.bases : null;
  document.querySelectorAll(".graph-guide [data-guide=edit]").forEach((e) => { e.style.display = off ? "none" : ""; });
  document.querySelectorAll(".graph-guide [data-basis]").forEach((e) => {
    e.style.display = bases && !bases.includes(e.dataset.basis) ? "none" : "";
  });
  const ce = $("#chain-edit");
  if (ce) ce.style.display = off ? "none" : "";
  if (typeof ChainPresets !== "undefined") ChainPresets.standalone(off);   // presets reachable without the editor
}

// A set the profile pins its loop on (``hold``, flow.Live.LOOP_PINS): the server paused the stream there, so the
// page's Play/Pause says paused, and Play goes on from that packet.
function held() {
  const b = $("#play");
  b.setAttribute("aria-pressed", "true"); b.textContent = "Play";
}

function onStatus(h) {
  if (h.state === "ended") return replayEnded(h);
  if (h.state === "busy") return Presence.busy(h);     // every place is taken: the close that follows retries
  if (h.state === "expired") return;                   // the session's time is up: the close (4001) that follows says so
  if (h.state === "idle") return Presence.idle(h);     // the server closed a long-paused stream: offer Resume
  const what = h.block ? `${Words.block(h.block)}: ${Words.knob(h.block, h.param)}` : "";
  // a set recomputes the whole run before its first packet plays: say so, the old run's views are already cleared
  if (h.state === "processing") { setStatus(`processing ${what}`); note(`processing ${what}: computing the new run, it plays when done ...`); return; }
  if (h.state === "board") { setStatus(h.message.startsWith("Board: off") ? "board off: no session running" : h.message); return; }
  Graph.busy([]);
  if (h.state === "ready" && h.hold) held();
  if (h.state === "refused") setStatus("refused"); else showStream();
  if (h.state === "refused") S.holdAccumulated = false;   // nothing restarts: the views fill again from the same run
  note(h.message, h.state === "refused");
  if (h.state === "refused" && S.sel) renderKnobs();
}

function setKnob(block, param, value) {
  if (value === "" || value == null) return;   // a select re-rendered under the pointer sends no choice: nothing to set
  if (block === "rx" && param === "backend" && !value) {   // no such backend in the list: nothing to switch to
    if (S.header) $("#backend").value = S.header.backend;
    return;
  }
  if (block === "rx" && param === "backend" && S.refusedBackends && S.refusedBackends[value]) {
    $("#backend").value = S.header ? S.header.backend : "math";   // the stream stays on the backend it runs
    setStatus("refused"); note(S.refusedBackends[value], true);
    return;
  }
  if (block === "rx" && param === "backend") { $("#backend").value = value; return connect(value); }
  Graph.busy(block === "views" ? [] : Graph.downstream(block));
  clearAccumulated(true);      // before the transition: the old settings' picture goes now, not when the new run lands
  send({ cmd: "set", block, param, value });
}

// A knob being dragged or typed into is never redrawn under the hand; a pressed button or switch is (it shows
// the value the server took), and the keyboard focus comes back to the same knob's control.
function editing() {
  const a = document.activeElement;
  return S.dragging || !!(a && $("#knobs").contains(a) && a.matches("input[type=number], input[type=text], select"));
}
document.addEventListener("pointerdown", (e) => { if (e.target.matches && e.target.matches("#knobs input[type=range]")) S.dragging = true; });
document.addEventListener("pointerup", () => { S.dragging = false; });

function renderKnobs() {
  S.knobKey = JSON.stringify([S.knobs[S.sel], S.viewKnobs]);
  const a = document.activeElement, kn = a && $("#knobs").contains(a) && a.closest("[data-knob]");
  const where = kn && [kn.closest("fieldset").querySelector("legend").textContent, kn.dataset.knob,
    a.matches(".switch") ? ".switch" : a.matches("input[type=range]") ? "input[type=range]" : "button.on, button"];
  // a block with a note (what it does to the data, or a model absent here) has no view settings of its own
  // and a block lists only the settings of the views it draws (a setting's ``views``; one naming none shapes all)
  const drawn = new Set([...((S.spec[S.sel] || {}).views || []), ...blk(S.sel).order]);
  const viewKnobs = (S.spec[S.sel] || {}).note ? []
    : S.viewKnobs.filter((k) => !k.views || k.views.some((v) => drawn.has(v)));
  Knobs.render($("#knobs"), S.sel, S.knobs[S.sel], viewKnobs, setKnob, (S.spec[S.sel] || {}).title);
  if (where) {
    const f = [...document.querySelectorAll("#knobs fieldset")].find((x) => x.querySelector("legend").textContent === where[0]);
    const k = f && f.querySelector(`[data-knob="${where[1]}"]`);
    const el = k && k.querySelector(where[2]);
    if (el) el.focus({ preventScroll: true });
  }
}

function select(name) {
  S.sel = name;
  Graph.mark(name);
  const b = blk(name), spec = S.spec[name] || {};
  $("#insp-title").textContent = spec.title || name;
  renderKnobs();
  const views = spec.views && spec.views.length ? spec.views : b.order;
  $("#panels").replaceChildren(...(spec.note ? [notePanel(spec.note)] : []), ...views.map((v) => panel(name, v)));
  if (views.includes("packets")) for (const r of S.rows.values()) addCell(r);
  views.forEach((v) => dirty.add(name + "/" + v));
  fold();
  requestAnimationFrame(draw);
}

// A block whose views need the receiver model, in a clone without it (wifi_live.session_header): the server's note,
// its e-mail address a link
function notePanel(text) {
  const p = document.createElement("section"), c = document.createElement("p");
  p.className = "panel wide rx-note"; c.className = "caption";
  text.split(/(\S+@\S+\.[a-z]+)/).forEach((t, i) => {
    if (i % 2) { const a = document.createElement("a"); a.href = "mailto:" + t; a.textContent = t; c.append(a); }
    else if (t) { const n = document.createElement("span"); n.className = "note-text"; n.textContent = t; c.append(n); }
  });
  p.append(c);
  return p;
}

function panel(block, view) {
  const [kindTitle, kindCaption] = PANELS[view] || [view, ""], title = (blk(block).titles || {})[view] || kindTitle;
  const caption = (blk(block).captions || {})[view] || kindCaption;   // a message's own caption (h.caption) wins
  const p = document.createElement("section");
  // a strip takes the row, a picture two columns at least; layout.js places the rest so that every row is full
  p.className = "panel" + (["envelope", "bytes", "segments"].includes(view) ? " wide" : view === "media" ? " picture" : "");
  p.dataset.view = view; p.dataset.block = block;
  const basis = blk(block).basis[view];
  p.innerHTML = `<header><h2></h2><span class="tag">basis <b class="basis">${basis || "none"}</b></span></header>`;
  if (basis) $(".basis", p).dataset.basis = basis;
  $("h2", p).textContent = title;
  if (view === "packets") {
    p.insertAdjacentHTML("beforeend", `<div id="grid" class="grid" role="list"></div>
      <p id="detail" class="caption">Hover or tap a cell for the packet.</p><p class="caption legend">
      <i class="cell equal"></i>equal <i class="cell differs"></i>differs <i class="cell missed"></i>missed
      <span id="tally"></span></p>`);
    return p;
  }
  const body = view === "bytes" ? '<div class="hex"></div>' : view === "estimates" ? '<div class="est" data-fluid></div>'
    : `<canvas class="${view === "constellation" ? "square" : ""}" aria-label="${view}"></canvas>`;
  p.insertAdjacentHTML("beforeend", body + '<p class="caption"></p>');
  $(".caption", p).innerHTML = caption;
  const why = (blk(block).held || {})[view];
  if (why) withhold(block, view, why, p, (blk(block).absent || {})[view]);
  return p;
}

// A knob declared ``loop`` is the packet the run is on: it reads the packet shown, never the value the session was
// sent with (visitor review 3, finding 5: at packet 5 the capture's "packet" still read 0); an open panel re-renders.
function followLoop(packet) {
  let moved = false;
  for (const ks of Object.values(S.knobs || {})) for (const k of ks) {
    if (k.loop && k.value !== packet && (k.allowed || []).includes(packet)) { k.value = packet; moved = true; }
  }
  if (moved && S.sel && !editing()) renderKnobs();
}
function handle(h, body) {
  if (h.view === "session") return onSession(h);
  if (h.view === "status") return onStatus(h);
  const name = h.block || "rx", b = blk(name);
  if (b.basis[h.view] !== h.basis) { b.basis[h.view] = h.basis; badges(name); setBasis(name, h.view, h.basis); }
  if (!b.order.includes(h.view)) { b.order.push(h.view); if (S.sel === name && !(S.spec[name] || {}).views) select(name); }
  if (S.sel == null) select(name);
  if (h.packet != null) {
    S.lastPacket = h.packet;
    followLoop(h.packet);
    showStream();
    arrive(name, h.packet);
    if (name === "rx" || name === Inside.block()) Inside.refresh();   // an open block follows the RX's packets
  }
  if (h.caption && (b.captions ||= {})[h.view] !== h.caption) {   // the profile's words for what this panel draws
    b.captions[h.view] = h.caption;
    const c = $(`.panel[data-block="${name}"][data-view="${h.view}"] .caption`);
    if (c) c.textContent = h.caption;
  }
  if (h.title) {                          // a declared title (draft 5) names the panel in place of its view kind's
    if ((b.titles ||= {})[h.view] !== h.title) { b.titles[h.view] = h.title; badges(name); }   // and its badge
    const t = $(`.panel[data-block="${name}"][data-view="${h.view}"] h2`);
    if (t) t.textContent = h.title;
  }
  if (((b.decided ||= {})[h.view] || "") !== (h.decided || "")) { b.decided[h.view] = h.decided || ""; badges(name); }
  if (h.withheld || (b.held || {})[h.view]) withhold(name, h.view, h.withheld, undefined, h.absent);
  if (h.withheld && h.view === "correlation" && b.views.correlation) delete b.views.correlation.marks;   // no stale marker words
  if (h.withheld) return;                                                              // no data here: the reason shows
  if (h.view === "packets") addRow(h.row || {});
  else if (h.view === "estimates") {                                                  // rows (C3) or the key/value form
    b.views.estimates = h.rows ? { rows: h.rows } : h.estimates;
    (b.notes ||= {}).estimates = h.note || "";        // a message without a note clears the last one
  }
  else if (h.view === "decision") b.views.decision = { ...h, flag: body || null };   // its marks; the data is the upstream's
  else if (h.view === "segments") b.views.segments = h;                              // header-only: the spans
  else if (h.view === "tiles") addTile(b, h);                                         // a tile a packet
  else if (S.holdAccumulated && ACCUMULATED.includes(h.view)) return;   // the old settings' run, still in flight
  else if (body) store(b, h, body);
  dirty.add(name + "/" + h.view);
  requestAnimationFrame(draw);
}

const run = () => (S.header ? S.header.seq : 0);    // the run a message belongs to: the page's session counter

// A block's per-packet tiles, a rolling history across the runs: keyed by (run, packet), the newest TILES kept (and
// drawn); the caption counts the current run's (``seen`` per status, ``total``), so a replay that loops never counts
// a packet twice and agrees with the packet grid's count of the run (review 5).
const TILES = 64;
function addTile(b, h) {
  const t = (b.views.tiles ||= Object.assign(new Map(), { seen: {}, total: 0, run: run() }));
  if (t.run !== run()) Object.assign(t, { seen: {}, total: 0, run: run() });
  const key = `${run()}/${h.packet}`, old = t.get(key), s = h.tile.status;
  if (old) { t.seen[old.status]--; t.delete(key); } else t.total++;
  t.seen[s] = (t.seen[s] || 0) + 1;
  t.set(key, h.tile);
  if (h.rate) t.rate = h.rate;                                       // the run's flag rate, as the message states it
  while (t.size > TILES) t.delete(t.keys().next().value);
}

const MARK_KEYS = ["threshold", "plateau", "norm", "marker", "markers", "window", "y_unit", "source", "spans"];
function store(b, h, body) {
  const v = h.view;
  if (v === "spectrum" || v === "correlation") {
    (b.views[v] ||= {})[h.series || "metric"] = body;
    if (v === "correlation" && h.series_name) {   // the series' declared word (its legend), never a drawn series
      const names = { ...(b.views.correlation.names || {}), [h.series]: h.series_name };
      Object.defineProperty(b.views.correlation, "names", { value: names, writable: true, configurable: true });
    }
    if (v === "correlation" && MARK_KEYS.some((k) => h[k] != null)) {   // its annotations (C3), beside the series:
      const old = b.views.correlation.marks || { markers: [] }, marks = { ...old };   // each key the message carries
      for (const k of ["threshold", "plateau", "norm", "window", "y_unit", "source"]) if (h[k] != null) marks[k] = h[k];
      if (h.marker || h.markers) marks.markers = [h.marker, ...(h.markers || [])].filter(Boolean);
      marks.note = h.note || "";   // a marker outside the drawn window, in words in its own point's frame
      marks.spans = h.spans || [];   // shaded spans are this packet's alone, as its note is
      Object.defineProperty(b.views.correlation, "marks", { value: marks, writable: true, configurable: true });
    }
  } else if (v === "waterfall") {
    const nfft = h.shape[h.shape.length - 1], rows = (b.views.waterfall ||= []);
    if (rows.length && rows[0].length !== nfft) rows.length = 0;
    const fresh = [];
    for (let r = 0; r < body.length / nfft; r++) fresh.push(body.subarray(r * nfft, (r + 1) * nfft));
    roll(h.block || "rx", fresh);
  } else if (v === "bytes") {
    const n = h.shape[h.shape.length - 1], rows = [];
    for (let r = 0; r < body.length / n; r++) rows.push(body.subarray(r * n, (r + 1) * n));
    if (!rows.length) { delete b.views.bytes; return; }   // no bytes this packet: nothing to show, not the last packet's
    const val = { rows, offset: h.offset || 0, n_bytes: h.n_bytes, first_diff: h.first_diff, packet: h.packet };
    if (h.block === "compare") S.diffs.set(h.packet, val);
    b.views.bytes = val;
  } else if (v === "persistence") {
    b.views.persistence = { data: body, levels: h.shape[0], lo: h.lo, hi: h.hi, spectra: h.spectra };
  } else if (v === "constellation" && h.grid) {
    b.views.constellation = { data: body, grid: h.grid, limit: h.limit, symbols: h.symbols };
  } else if (v === "constellation") {
    b.views.constellation = Object.assign(body, { symbols: h.symbols });   // points: the array, its count beside
  } else if (v === "media") {
    b.views.media = Media.follow(b.views.media, { data: body, frame: h.frame, frames: h.frames, fragments: h.fragments,
      arrived: h.arrived, cut: h.cut, seqs: h.seqs, frags: h.frags, mpdu: h.mpdu, say: h.say, run: run(),
      over: h.over, label: h.label });
    if (h.done) Media.received();   // the run's last packet: a live camera sends its next frame
  } else if (v === "raster") {
    b.views.raster = { data: body, shape: h.shape, n_bytes: h.n_bytes, packet: h.packet };
  } else if (v === "envelope") b.views.envelope = { data: body, shape: h.shape || [body.length], fields: h.fields || [],
    step: h.step || 1, fine: h.fine || [0, 0], samples: h.samples, label: h.label, point: h.point, packet: h.packet, sliced: !!h.sliced,
    markers: h.markers || [], note: h.note || "" };   // a declared marker (draft 7), in its frame or in words
  else b.views[v] = body;
}

// The waterfall rolls up a row at a time, as a receiver's would: a packet's rows are released evenly over one
// packet interval (the measured stream interval, else the Speed's), so the picture moves on continuously between
// packets instead of jumping a packet's rows at once. Rows still queued when the next packet's arrive go in at once.
const rolls = {};
function roll(block, fresh) {
  const r = (rolls[block] ||= { q: [], t0: 0, step: 0, out: 0 });
  push(block, r.q.splice(0));
  const rate = streamRate() || (Number($("#speed").value) || 1) / ((S.header && S.header.packet_s) || 1);
  Object.assign(r, { q: fresh, t0: performance.now(), step: 1000 / rate / Math.max(fresh.length, 1), out: 0 });
  tick();
}
function push(block, list) {
  if (!list.length) return;
  const rows = (blk(block).views.waterfall ||= []);
  for (const row of list) rows.unshift(row);
  rows.length = Math.min(rows.length, knob("depth") || 96);
  dirty.add(block + "/waterfall");
}
let ticking = false;
function tick() {
  if (ticking) return;
  ticking = true;
  requestAnimationFrame(function step(now) {
    let left = 0;
    for (const [block, r] of Object.entries(rolls)) {
      const due = Math.min(r.q.length, Math.floor((now - r.t0) / r.step) + 1 - r.out);   // rows due since arrival, less those out
      if (due > 0) { push(block, r.q.splice(0, due)); r.out += due; }
      left += r.q.length;
    }
    draw();
    if (left) requestAnimationFrame(step); else ticking = false;
  });
}

// A view this backend gives no data for (the message's ``withheld``): the panel says so, with the reason, in the
// place of its plot; the next message with data takes the place back. An absence the profile states (``absent``: no
// aligned output in this packet) is no withholding: its reason is said plainly, never "on this backend".
const sayAbsent = (why) => why[0].toUpperCase() + why.slice(1) + ".";
function withhold(block, view, why, p = $(`.panel[data-block="${block}"][data-view="${view}"]`), absent = false) {
  const held = (blk(block).held ||= {}), stated = (blk(block).absent ||= {}), is = !!(why && absent);
  const moved = (held[view] || "") !== (why || "") || !!stated[view] !== is;
  if (why) held[view] = why; else delete held[view];
  if (is) stated[view] = true; else delete stated[view];
  if (moved) {   // the glance moves to the next view offered (draw.js miniView), the badges say what is shown
    badges(block);
    dirty.add(block + "/" + miniView(block));
    requestAnimationFrame(draw);
  }
  const tag = p && $(".basis", p), basis = is ? "" : blk(block).basis[view] || "";   // an absence has no basis
  if (tag) { tag.textContent = basis || "none"; if (basis) tag.dataset.basis = basis; else delete tag.dataset.basis; }
  if (!p || ((p.dataset.withheld || "") === (why || "") && p.classList.contains("absent") === is)) return;
  p.classList.toggle("withheld", !!why);
  p.classList.toggle("absent", is);
  if (why) p.dataset.withheld = why; else delete p.dataset.withheld;
  let n = $(".withheld-note", p);
  if (why && !n) { n = document.createElement("p"); n.className = "caption withheld-note"; p.append(n); }
  if (n) n.textContent = !why ? "" : is ? sayAbsent(why) : `Not available on this backend: ${why}.`;
  fold();
}

// A block every view of which is withheld reads as one panel of one line (review 2026-12-18): its note, when the
// server gives one, then each reason, the view panels hidden; without a note, each panel its reason alone.
function fold() {
  const views = [...document.querySelectorAll("#panels .panel[data-view]")], note = $("#panels .rx-note .caption");
  const all = views.length > 0 && views.every((p) => p.classList.contains("withheld"));
  const absent = all && views.every((p) => p.classList.contains("absent"));   // stated absences: the reasons alone
  if (note) note.querySelectorAll(".note-text, a").forEach((t) => { t.hidden = absent; });
  views.forEach((p) => {
    p.style.display = all && note ? "none" : "";
    p.querySelectorAll(".caption:not(.withheld-note)").forEach((c) => { c.style.display = all ? "none" : ""; });
  });
  if (!note) return;
  let s = $(".folded", note);
  if (all && !s) { s = document.createElement("span"); s.className = "folded"; note.append(s); }
  if (s) s.textContent = all ? (absent ? "" : " ") + views.map((p) => $(".withheld-note", p).textContent).join(" ") : "";
}

// A block's badges: a view's basis, or "withheld" for a view this backend gives no data for ("absent" for one the
// profile states is absent); the glance's view first, each named by its declared title when it has one.
// A block's badge names: each view's declared title, or, on a packet that carries none of the view's mark, what the
// block decided ('decided', visitor review 8: never "marks on ..." over marks that are not drawn)
const badgeTitles = (b) => ({ ...(b.titles || {}),
  ...Object.fromEntries(Object.entries(b.decided || {}).filter(([, w]) => w)) });
function badges(block) {
  const b = blk(block);
  Graph.badges(block, b.basis, b.held || {}, miniView(block), badgeTitles(b), b.absent || {});
}

function setBasis(block, view, basis) {
  const el = $(`.panel[data-block="${block}"][data-view="${view}"] .basis`);
  if (el) { el.textContent = basis; el.dataset.basis = basis; }
}

// The stream rate: every packet passes through every block, so one rate holds on every edge. It is measured on
// the stream (a packet counts when its first message arrives, from whichever block) as 1 / the median interval
// between packets over the last 5 s: the median ignores the pause between two runs of the loop.
const stream = [];
function arrive(block, packet) {
  const now = performance.now();
  if (!stream.length || stream[stream.length - 1].p !== packet) stream.push({ t: now, p: packet });
  while (stream.length && now - stream[0].t > 5000) stream.shift();
  if (now - lastEdges > 800) { lastEdges = now; showRate(streamRate()); }
}

// The edges' rate and the line under the header say the same number, and the line names its basis: the packets
// played per second (the Speed setting, no faster than the run computed), beside each backend's compute speed.
function showRate(r) {
  Graph.edges(r);
  const el = $("#pace");
  if (el) el.textContent = r ? `${$("#throughput").textContent || $("#run-label").textContent ? " | " : ""}Played on the edges: ${Plots.num(r, 1, "pkt/s")} (the Speed setting)` : "";
}

function streamRate() {
  const now = performance.now();
  if (stream.length < 3 || now - stream[stream.length - 1].t > 2500) return null;   // too few, or paused
  const dt = stream.slice(1).map((s, i) => s.t - stream[i].t).sort((a, b) => a - b);
  return 1000 / dt[Math.floor(dt.length / 2)];
}
setInterval(() => { if (!streamRate()) showRate(null); }, 1000);   // a paused stream drops its rate

function describe(r) {
  const c = r.cfg || {};
  const cfg = ["format", "mcs", "coding", "length"].filter((k) => k in c).map((k) => `${k} ${c[k]}`).join(", ");
  const where = r.status === "differs" ? `first differing byte ${r.first_diff}` : r.status;
  const fcs = r.fcs_note ? ` | FCS ${r.fcs_note}` : r.fcs_ok == null ? "" : ` | FCS ${r.fcs_ok ? "pass" : "fail"}`;
  const head = `Packet ${r.index}${cfg ? " (" + cfg + ")" : ""}: ${r.vs_model ? r.basis + " " : ""}${where}` +
    (r.withheld ? ` | ${r.withheld}` : ` | ${r.bytes_equal}/${r.n_bytes} bytes equal${fcs}`);
  if (!r.vs_model) return head;
  const m = r.model || {};
  const mw = m.status === "differs" ? `first differing byte ${m.first_diff}` : m.status;
  const mf = m.fcs_ok == null ? "" : `, FCS ${m.fcs_ok ? "pass" : "fail"}`;
  return `${head} || model on the same input: ${mw}${mf} || ${vsName(r.basis)}: ${r.vs_model}`;
}

// the second receiver's row beside the model's: the RTL, or an open-source reference receiver beside ours
const vsName = (basis) => basis === "reference" ? "reference vs ours" : `model vs ${basis}`;

function addRow(r) { S.rows.set(r.index, r); addCell(r); }

function addCell(r) {
  const grid = $("#grid");
  if (!grid) return;
  let cell = $(`[data-index="${r.index}"]`, grid);
  if (!cell) {
    cell = document.createElement("button");
    cell.type = "button"; cell.setAttribute("role", "listitem"); cell.dataset.index = r.index;
    const show = () => { $("#detail").textContent = describe(S.rows.get(r.index)); };
    cell.addEventListener("mouseenter", show);
    cell.addEventListener("focus", show);
    cell.addEventListener("click", () => {
      show(); S.pick = r.index;
      grid.querySelectorAll(".sel").forEach((c) => c.classList.remove("sel")); cell.classList.add("sel");
      if (S.diffs.has(r.index)) blk("compare").views.bytes = S.diffs.get(r.index);
      dirty.add("compare/bytes"); requestAnimationFrame(draw);
    });
    grid.append(cell);
  }
  cell.className = "cell " + r.status + (r.vs_model === "differs" ? " vsdiff" : "") + (S.pick === r.index ? " sel" : "");
  cell.title = describe(r); cell.setAttribute("aria-label", cell.title);
  tally();
}

// The packet grid's counts (review 4): the run's own, from the session header (``tally``, every row the run sends,
// the same set the header's label counts), so the grid filling as the run plays never reads as a smaller run; a
// stream whose header has none (a board's) counts the rows played so far, and says so.
function tally() {
  const el = $("#tally");
  if (!el) return;
  const t = S.header && S.header.tally, rows = [...S.rows.values()];
  let n = rows.length, counts = {}, vs = null;
  if (t) ({ packets: n, counts, vs } = t);
  else {
    for (const row of rows) counts[row.status] = (counts[row.status] || 0) + 1;
    const m = rows.filter((row) => row.vs_model);
    if (m.length) vs = { basis: m[0].basis, of: m.length, differs: m.filter((row) => row.vs_model === "differs").length };
  }
  if (!t && !n) { el.textContent = ""; return; }
  el.textContent = `| ${n} packets${t ? "" : " so far"}: ` + Object.entries(counts).map(([k, v]) => `${v} ${k}`).join(", ")
    + (vs ? ` | ${vsName(vs.basis)}: ${vs.of - vs.differs}/${vs.of} agree` + (vs.differs ? ` (${vs.differs} ringed)` : "") : "");
}
