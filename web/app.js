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
  waterfall: ["Waterfall", "Newest row at the bottom, rolling up; yellow is stronger."],
  map: ["Map", ""],
  plan: ["Plan", ""],
  profile: ["Profile", ""],
  timeline: ["Over time", ""],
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
const S = { blocks: {}, rows: new Map(), diffs: new Map(), sel: null, pick: null, knobs: {}, viewKnobs: [], spec: {},
  unanswered: 0, restarting: false, renewed: new Set(), before: null, old: new Set(), asking: false, streaming: false, closed: false, sent: new Map(), unsent: new Map(), resending: null, changing: null, gaveUp: null, lost: [], words: {} };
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
  Object.assign(S, { unanswered: 0, restarting: false, holdAccumulated: false, renewed: new Set(), before: null, old: new Set(), asking: false, cleared: false });
  for (const k in rolls) delete rolls[k];   // rows still queued belong to the old stream
  if (!keepSel) {   // the emptied page keeps its height until the visitor's next pick: a shorter page would jump
    document.body.style.minHeight = document.body.offsetHeight + "px"; document.documentElement.style.overflowAnchor = "none";
    S.sel = null; $("#panels").replaceChildren();
    keepPlace();
  }
  document.querySelectorAll(".badges").forEach((b) => b.replaceChildren());
}

// A visitor reading below the graph keeps their place when a new stream's graph is taller or shorter: until PLACE_S after the run came the page
// moves by as much as the block's heading did. Never a page at its top; a scroll, a pick, a key or a press ends it. Where the new run's
// panels, once still for a second, end above the upper quarter of the screen, the reader is left with nothing: the block's heading comes up.
const PLACE_S = 5;
const panelsEnd = () => Math.max(...[...$("#panels").children].map((p) => p.getBoundingClientRect()).filter((r) => r.height).map((r) => Math.round(r.bottom)));   // none: -Infinity
let place = null, placed = 0;      // the heading's height on the page while it is followed
const headingAt = () => $(".insp-head").getBoundingClientRect().top + window.scrollY;
function keepPlace() {
  place = window.scrollY > 0 && headingAt() - window.scrollY < window.innerHeight / 2 ? headingAt() : null;
  clearTimeout(placed);
  let left = 2 * PLACE_S;            // half seconds, counted from when the run is there: a slow one moves the graph late
  let end = null, held = 0;
  const follow = () => {
    const waits = $("#run-wait"), now = waits || place == null ? null : panelsEnd();
    held = now != null && now === end ? held + 1 : 0; end = now;
    if (held >= 2 && now < window.innerHeight / 4) { goTo(wayBack($(".insp-head"))); return; }
    left = waits ? 2 * PLACE_S : left - 1;
    if (left > 0) placed = setTimeout(follow, 500); else place = null;
  };
  placed = setTimeout(follow, 500);
}
for (const ev of ["pointerdown", "keydown"]) document.addEventListener(ev, () => { place = null; }, { capture: true, passive: true });
if (typeof ResizeObserver === "function") new ResizeObserver(() => {
  if (place == null || !window.scrollY) return;
  const at = headingAt(), by = at - place;
  place = at;
  if (by) window.scrollBy({ top: by, behavior: "instant" });
}).observe($("section.graph"));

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

// ``kept``: a stream reopened by the page (a lost link, a return) leaves what it shows until the new one speaks.
function connect(backend, kept = false) {
  if (sock) { sock.onclose = null; sock.onmessage = null; sock.close(); }
  const fresh = () => { kept = false; S.back = S.sel || S.back; const tall = $("#panels").offsetHeight; reset(false); S.epoch = NaN;
    $("#panels").style.minHeight = tall + "px";    // the line goes down it with the reader (style.css), until a block's panels come (select)
    const m = document.createElement("p");      // until the run speaks (setStatus words it): an empty page reads as a dead one
    m.id = "run-wait"; m.className = "ge-msg"; $("#panels").replaceChildren(m); };   // (a try that found no stream chose none) the block a visitor reads stays open over a preset or backend change, where the new run has it
  $("#replay-end").hidden = true; S.refused = null;
  if (!kept || S.unsent.size) waits();        // a new stream: the last one's messages (a refusal) are done; a reopen leaves
                                              // them where they are: a line that goes moves what is read
  adrift();
  S.closed = false;
  if (!kept) fresh();                         // a new connection counts its runs from 1
  if ($("#run-wait")) setStatus("loading the run");
  Presence.say("");
  S.asked = backend;                          // what the page reopens when it resumes (presence.js)
  const q = new URLSearchParams();
  const rate = (!S.paced && new URLSearchParams(location.search).get("rate")) || $("#speed").value;   // the address names it until the visitor does
  q.set("rate", rate);
  if (backend) q.set("backend", backend);
  q.set("v", VISITOR);
  const scheme = location.protocol === "https:" ? "wss://" : "ws://";
  // relative to the page, so the lab also works mounted under a path (e.g. https://host/radio-lab/)
  const base = location.pathname.endsWith("/") ? location.pathname : location.pathname.replace(/[^/]*$/, "");
  sock = new WebSocket(scheme + location.host + base + "ws?" + q);
  sock.binaryType = "arraybuffer";
  let opened = false;
  heard(); queued = 0;
  sock.onopen = () => { opened = true; setStatus($("#run-wait") ? "loading the run" : "connected"); Presence.opened();
    if (S.paced && $("#speed").value !== rate) send({ cmd: "rate", value: Number($("#speed").value) }); };   // chosen while it opened
  sock.onclose = (event) => {
    adrift();
    S.closed = true;
    if (event.code === 4001) return Presence.expired();
    if (event.code === 4002) return Presence.replaced();
    const busy = opened && !event.silent && ChainPresets.busy();       // a preset being run reopens the stream itself
    if (!Presence.closed(busy || event.code === 1000 ? null : opened ? "The connection was lost" : "Could not connect"))
      setStatus(busy ? "computing the new run" : "stream ended");
  };
  sock.onmessage = (e) => { heard(); if (typeof e.data === "string") return; const m = decode(e.data); const first = kept && m[0].view === "session";
    if (first) fresh();
    handle(...m);
    if (first && S.sel == null && S.spec[S.back]) select(S.back);      // its panels at once, also while a run is still computed
  };
}

// A link that dies without closing (a phone that changes networks) says nothing at all: after QUIET_S without a message
// the page asks, the server's reader answers at once even while a run is computed, and one that does not is a lost connection.
const QUIET_S = 10, OPEN_S = 20;
let last = 0, asked = 0, queued = 0;
function heard() { last = performance.now(); asked = 0; }
function ask() { if (!asked && sock && sock.readyState === WebSocket.OPEN) { asked = performance.now(); sock.send('{"cmd": "alive"}'); } }
function watch() {
  if (!sock || document.hidden || sock.readyState > WebSocket.OPEN) return;
  const now = performance.now(), waits = (sock.readyState === WebSocket.OPEN ? asked && now - asked > QUIET_S * 1000 : now - last > OPEN_S * 1000);
  const left = queued;
  queued = sock.bufferedAmount;
  if (queued < left) return heard();            // an upload still going out
  if (waits) {
    const end = sock.onclose;
    sock.onclose = null; sock.onmessage = null; sock.close();
    return end && end({ code: 1006, silent: true });
  }
  if (now - last > QUIET_S * 1000) ask();
}
setInterval(watch, 1000);
window.addEventListener("online", ask);
if (navigator.connection && navigator.connection.addEventListener) navigator.connection.addEventListener("change", ask);

// The stream is gone: a setting it had not answered yet stops with it on the server, so it is set again on the next one.
function adrift() {
  S.streaming = false;
  if (S.unanswered) for (const [k, v] of S.sent) if (!S.unsent.has(k)) S.unsent.set(k, v);
  S.sent.clear(); S.resending = null;
}
// The heading says so while one waits, over every try too.
function waits() {
  const last = [...S.unsent.values()].pop();
  note(last ? `${words(last[0], last[1])} is ${S.changing ? "set as soon as the new run is there" : "sent as soon as the page is connected"}` : "");
}
// A reload keeps them too, for a while: the page that comes back sets them (its tab alone, and once).
const KEPT_S = 600, KEPT = "radiolab-unsent:" + location.pathname;
window.addEventListener("pagehide", () => {
  adrift();
  if (S.unsent.size) try { sessionStorage.setItem(KEPT, JSON.stringify({ at: Date.now(), sets: [...S.unsent] })); } catch (e) { /* too large to keep: an upload */ }
});
function keptOver() {
  const kept = sessionStorage.getItem(KEPT);
  sessionStorage.removeItem(KEPT);
  const { at, sets } = kept ? JSON.parse(kept) : { at: 0, sets: [] };
  if (Date.now() - at < KEPT_S * 1000) for (const [k, v] of sets) S.unsent.set(k, v);
}
keptOver();
// Whichever was picked last stands. A chain or preset (chain_edit.js ``change``: S.changing holds the settings picked before it) gives up
// one of those that never ran, and names it; a setting picked while it loads is set on its run.
function giveUp() {
  adrift();
  const old = [...S.unsent].filter(([, v]) => !S.changing || S.changing.has(v));
  for (const [k] of old) S.unsent.delete(k);
  S.changing = null;
  S.gaveUp = old.length ? `not set, a preset or chain was picked after it: ${old.map(([, [b, p]]) => words(b, p)).join(", ")}` : null;
  S.lost = [];
}
// One at a time, each when the last is answered; one the server puts off (its limit of changes in a while) goes again later.
// One that the run on the page has no box for (a preset or chain of other blocks) cannot be set: it is named, never dropped unsaid.
const LATER_S = 3;
const words = (b, p) => S.words[`${b}/${p}`] || `${Words.block(b)}: ${Words.knob(b, p)}`;      // as its box named it, also once that is gone
const boxed = (b, p) => ((b === "views" ? S.viewKnobs : S.knobs[b]) || []).some((k) => k.name === p);
function resend() {
  if (!S.streaming || S.resending || S.changing) return;
  for (const [key, [b, p]] of [...S.unsent]) if (!boxed(b, p)) {
    S.unsent.delete(key);
    if (!S.lost.includes(words(b, p))) S.lost.push(words(b, p));
    if (!S.unsent.size) note("");                 // "is set as soon as ..." is over
  }
  const [next] = S.unsent, told = [S.gaveUp, S.lost];
  if (next) {
    S.unsent.delete(next[0]);
    setKnob(...next[1]);                          // (it takes older messages off, as a visitor's own change does)
    S.resending = next[1];
    [S.gaveUp, S.lost] = told;
  }
  const text = [S.gaveUp, S.lost.length && `not set, the chain now running has no such setting: ${S.lost.join(", ")}`].filter(Boolean).join("; ");
  if (text && $("#presence").textContent !== text) Presence.say(text);      // it stands until the visitor's next change
}
// The answers come in the order sent: a value put off goes again only where no newer one of its setting was sent after it.
function resent(h) {      // the answer to one setting: true where it is put off
  const again = S.resending && `${S.resending[0]}/${S.resending[1]}`, mine = !!again && (h.param == null || again === `${h.block}/${h.param}`);
  const key = mine ? again : `${h.block}/${h.param}`, last = S.sent.get(key), newer = !!last && --last.asks > 0;
  const off = !!h.later && (mine || !!last);
  if (off && !newer && !S.unsent.has(key)) S.unsent.set(key, last || S.resending);
  if (mine) S.resending = null;
  if (mine || off) setTimeout(resend, h.later ? LATER_S * 1000 : 0);
  return off;
}

function send(cmd) { if (sock && sock.readyState === WebSocket.OPEN) sock.send(JSON.stringify(cmd)); }
function setStatus(text) { $("#status").textContent = text; const m = $("#run-wait"); if (m) m.textContent = S.closed ? `No run yet: ${text}.` : "Loading the run."; }
// The status word: the backend's own basis as its session header states it ("live": a board session as it runs;
// "computed": a run computed first, then played; "replay": a recording), with what made it when the profile says so
// (``stream_of``: the model, the RTL), "paused" while the visitor or a hidden tab holds the stream; the last packet beside it.
function streamStatus() {
  const word = Presence.paused() || (S.header && S.header.stream && S.header.stream + (S.header.stream_of ? ` (${S.header.stream_of})` : "")) || "connected";
  // the run count (the stream loops its run: a run of one packet otherwise reads "packet 0" for ever)
  const run = S.run > 1 ? `, run ${S.run}` : "";
  return S.lastPacket != null ? `${word}, ${Words.unit()} ${S.lastPacket}${run}` : word;
}
function showStream() { if (!S.closed) setStatus(S.asking ? "processing: computing the new run" : streamStatus()); }
function note(text, err) { const m = $("#insp-msg"); m.textContent = text || ""; m.classList.toggle("err", !!err); }

function onSession(h) {
  if (window.Release) Release.session(h);   // which release notes apply to this profile, or none (release.js)
  // which run of the stream this is: counted from 1 again when the backend or a setting (views_epoch) changes
  const same = S.header && S.header.backend === h.backend && S.epoch === h.views_epoch;
  S.run = same ? (S.run || 1) + 1 : 1; S.epoch = h.views_epoch;
  // which run's header the page shows: a backend switch is done when a newer header names that backend
  const worded = (S.header || {}).panels;
  S.header = { backend: h.backend, seq: (S.header ? S.header.seq : 0) + 1, stream: h.stream, stream_of: h.stream_of, tally: h.tally, unit: h.unit, moved: h.settings_moved, own_run: h.own_run, drawn_from: h.drawn_from, panels: h.panels, note_knobs: h.note_knobs,
    packet_s: h.packet_s || (S.header && S.header.packet_s),   // the packet interval at Speed 1x
    inside_refresh_s: h.inside_refresh_s };                    // the profile's stage re-fetch interval, if declared
  if (typeof ChainPresets !== "undefined") { ChainPresets.ran(h); ChainPresets.sync(); ChainPresets.nearest(h.nearest); }     // the menu names a preset only while its settings run
  S.lastPacket = null;
  if (h.top_rate) topSpeed(h.top_rate);
  if (h.speed && !S.sped) {      // the profile's own playing speed, until the visitor (or the address) names one
    S.sped = true;
    if (!new URLSearchParams(location.search).get("rate")) { $("#speed").value = String(h.speed); send({ cmd: "rate", value: h.speed }); }
  }
  const backends = h.backends || {};
  const names = Array.isArray(backends) ? backends : Object.keys(backends);
  const sel = $("#backend");
  // a backend this server refuses is listed too, with its reason: picking it says why (setKnob), as other refusals do
  S.refusedBackends = h.refused_backends || {};
  // the menu lists only what runs here: a backend this host refuses is not offered (a set of it still gets its sentence)
  sel.replaceChildren(...names.map((n) => new Option((!Array.isArray(backends) && backends[n] && backends[n].title) || n, n)));   // the profile's words for it, else its name
  const shown = ChainPresets.wanted() || h.backend;            // a choice waiting for a preset stays in the menu
  sel.value = names.includes(shown) ? shown : names[0] || "";
  Sub.recode();
  sel.disabled = names.length < 2;
  if (h.backend_title) sel.title = h.backend_title;
  // how fast each backend computed its last run (not the stream rate on the edges, which the Speed sets)
  // only what was measured: the header carries the current backend's run (a replayed board run computes nothing here)
  const rates = names.flatMap((n) => {
    const r = Array.isArray(backends) ? null : backends[n] && backends[n].packets_per_s;
    const timed = !Array.isArray(backends) && backends[n] && backends[n].timed;   // what the rate measured, if not the run
    return r == null ? [] : [`${n} ${Words.say(Plots.sig(r, 3, "packets/s"))}` + (timed ? ` (${timed})` : "")];
  });
  const speed = rates.length ? "Compute speed: " + rates.join(", ") : h.backend === "board" ? (h.board && h.board.note) || "Board: a recorded run, replayed" : "";
  $("#throughput").textContent = speed;
  const run = $("#run-label");   // the run's label, a build id in it said in words on hover
  run.textContent = h.label ? (speed ? " | " : "") + h.label : "";
  // a private server sends the build ids (``label_ids``); a public one says the build in words only
  run.title = !h.label ? "" : h.label_title ? h.label_title : h.backend === "rtl" ? "The run shown: the RTL in simulation. No FPGA took part." : (h.label_ids || []).length ? `The FPGA build (the bitstream) the run was recorded on: ${h.label_ids.join(", ")}`
    : /FPGA build/.test(h.label) ? "The FPGA build (the bitstream) the run was recorded on."
    : "The run shown: a board label names the FPGA build (the bitstream) the run was recorded on.";
  const perS = S.header.packet_s ? ` (1x = ${Plots.sig(1 / S.header.packet_s, 3, "packets/s")})` : "";
  $("#throughput").title = Words.say("How fast each receiver computed its last run. The pkt/s on the edges is the stream: " +
    `the packets played per second, set by Speed${perS}, and no faster than the receiver computes them: ` +
    "a run computed slower than it plays waits for the next.");
  // what the profile offers, as its header says: its Python (the </>), an editor on its chain, the bases it draws on
  const graph = { ...(h.graph || { blocks: [] }), source: h.source, chain_edit: h.chain_edit };
  guide(h);
  S.spec = Object.fromEntries((graph.blocks || []).map((b) => [b.name, b]));
  S.knobs = Object.fromEntries((graph.blocks || []).map((b) => [b.name, b.knobs || []]));
  S.viewKnobs = (h.knobs && h.knobs.views) || [];
  for (const [b, ks] of Object.entries({ ...S.knobs, views: S.viewKnobs })) for (const k of ks) S.words[`${b}/${k.name}`] = `${Words.block(b)}: ${Words.knob(b, k.name)}`;
  waiting();
  const epoch = h.views_epoch, fresh = S.viewsEpoch != null && epoch != null && epoch !== S.viewsEpoch;
  S.viewsEpoch = epoch;
  const changed = changedBlocks();      // whose settings moved since the last header (this page's change or another's)
  if (!S.unanswered) {                  // else this header is still the old run's loop: its views stay out
    if (S.renewed.size) Inside.renew([...S.renewed]);   // what an open block fetched while the server worked was the old run's
    S.holdAccumulated = S.restarting = false; S.renewed.clear(); S.before = null;
    waiting(); markOld();
  }
  if (Graph.build(graph, picked)) {   // a new structure: start the views afresh
    reset(true);
    if (S.sel) select(S.spec[S.sel] ? S.sel : h.graph.blocks[0].name);
    return;
  }
  // the same structure again (every loop of the stream, a knob change): the badges, panels and plots stay and are
  // redrawn in place as the run's views arrive, so nothing on the page changes height between runs
  nextRun();
  reword(worded);
  if (fresh) {
    clearAccumulated();
    // where the profile names its own unit, the picture and tiles belong to one setting's run: none is carried into the next setting's, not even
    // before the changed block (the Wi-Fi link keeps those); a panel that says a new picture is on its way keeps saying it
    if (h.unit) for (const [name, b] of Object.entries(S.blocks)) for (const v of ["media", "tiles"]) if (v in b.views && !b.views[v].pending) { delete b.views[v]; dirty.add(name + "/" + v); }
  }
  if (changed.length) renew(Graph.downstream(...changed));
  for (const [name, b] of Object.entries(S.blocks))      // the new run draws no picture here: none is on its way
    if (b.views.media && b.views.media.pending && !((S.spec[name] || {}).views || []).includes("media")) delete b.views.media;
  const told = $("#panels .rx-note"), now = (S.spec[S.sel] || {}).note;
  if (told && now && told.dataset.note !== now) { told.replaceWith(notePanel(now)); fold(); }
  const k = JSON.stringify([S.knobs[S.sel], S.viewKnobs]);
  if (S.sel && k !== S.knobKey && !S.dragging) renderKnobs();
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
const CHARTS = ["map", "plan", "profile", "timeline"];   // views drawn by Plots.chart
const ACCUMULATED = ["constellation", "persistence", "spectrum"];
function clearAccumulated(hold = false) {
  S.holdAccumulated = S.holdAccumulated || hold; S.cleared = true;
  for (const [name, b] of Object.entries(S.blocks)) {
    ACCUMULATED.forEach((v) => { if (v in b.views) { delete b.views[v]; dirty.add(name + "/" + v); } });
  }
  requestAnimationFrame(draw);
}

// A picture, and the tiles and bytes of the packets it came in, stay on screen from run to run of the same settings; a changed
// setting makes them another experiment's. They go at once in the changed block and every block after it, and the panel
// says that a new picture is being received: at settings where none ever arrives, nothing else would replace the old one.
// The old run's messages still on their way are dropped until the server has answered every change sent (S.unanswered)
// and the run it then starts has sent its header: the old run may loop, header and all, before the server gets there.
// A refused change leaves the run as it was: what went comes back (S.before).
const DRAWN = ["tiles", "bytes", ...CHARTS];      // a map, a plan or a timeline is a picture of the run too
const RENEWED = ["media", ...DRAWN, "packets"];
function renew(blocks, hold = false) {
  S.cleared = true;
  if (hold && !S.before) S.before = { views: {}, rows: S.rows, diffs: S.diffs, cells: [...($("#grid") || {}).children || []] };
  for (const name of blocks) {
    if (hold) S.renewed.add(name);
    const b = S.blocks[name];
    if (!b) continue;
    if (hold) S.before.views[name] ||= Object.fromEntries(["media", ...DRAWN].map((v) => [v, b.views[v]]));
    if (b.views.media) b.views.media = { pending: true };
    DRAWN.forEach((v) => delete b.views[v]);
    for (const v of Object.keys(b.views)) if (!(b.views[v] || {}).pending && !ACCUMULATED.includes(v)) S.old.add(name + "/" + v);   // left up: marked as the last run's
    if (b.order.includes("packets")) {
      S.rows = new Map(); S.diffs = new Map();
      const grid = $("#grid");
      if (grid) { grid.replaceChildren(); $("#detail").textContent = "Hover or tap a cell for the packet."; }
      tally();
    }
    RENEWED.forEach((v) => dirty.add(name + "/" + v));
  }
  markOld();
  Inside.renew(blocks, hold);
  requestAnimationFrame(draw);
}
function unrenew() {
  const was = S.before;
  S.holdAccumulated = false; S.renewed.clear(); S.before = null; S.old.clear();
  markOld();
  Inside.restore();
  if (!was) return;
  for (const [name, views] of Object.entries(was.views)) {
    for (const [v, old] of Object.entries(views)) if (old !== undefined) { blk(name).views[v] = old; dirty.add(name + "/" + v); }
    if (!blk(name).order.includes("packets")) continue;
    S.rows = was.rows; S.diffs = was.diffs; dirty.add(name + "/packets");
    const grid = $("#grid");      // open now but not then: its rows make its cells
    if (grid && was.cells.length) grid.replaceChildren(...was.cells); else for (const r of S.rows.values()) addCell(r);
    tally();
  }
  requestAnimationFrame(draw);
}
// What a changed setting leaves on screen (a table, a timing plot, a level) is dimmed until the new run's own message
// replaces it (S.old, "block/view"); so are the block's note, until the new run's header, and a node's small picture.
function markOld() {
  document.querySelectorAll("#panels .panel, .panel.zoom-view").forEach((p) => p.classList.toggle("old",
    p.dataset.view ? S.old.has(p.dataset.block + "/" + p.dataset.view) : S.renewed.has(S.sel)));
  document.querySelectorAll(".node[data-block]").forEach((n) => n.classList.toggle("old", S.old.has(n.dataset.block + "/" + miniView(n.dataset.block))));
}
// The nodes the server still works for: every block after a change not answered yet (one answer of two leaves the rest).
const waiting = () => Graph.busy(S.unanswered ? [...S.renewed] : []);
// A preset or an applied chain runs on the server while the old run plays on: all of it is the old run's from here.
// ``ask`` waits for the server's answer; a refusal puts the page back as it was, a new run reopens the stream (connect).
async function asking(ask) {
  const at = sock;
  S.unanswered++; S.asking = true;
  renew(Object.keys(S.spec), true); clearAccumulated(true); waiting(); showStream();
  try { return await ask(); } finally {
    if (sock === at && S.asking) {
      S.asking = false; S.unanswered = Math.max(0, S.unanswered - 1);
      if (!S.unanswered && !S.restarting) unrenew();
      waiting(); showStream();
    }
  }
}
// The blocks whose settings differ from the last header's: not the loop's own knob, nor a camera's or a file's frames
// (a live camera sends one after another; each is the next picture, not a new setting).
function changedBlocks() {
  const was = S.settings, now = S.settings = Object.fromEntries(Object.entries(S.knobs).map(([b, ks]) =>
    [b, JSON.stringify(ks.filter((k) => !k.loop && !["camera", "upload"].includes(k.type)).map((k) => [k.name, k.value]))]));
  return was ? Object.keys(now).filter((b) => b in was && was[b] !== now[b]) : [];
}

function nextRun() {   // packet cells of the last run stay (dimmed) until this run's row for them arrives
  S.rows = new Map(); S.diffs = new Map();
  tally();
  const grid = $("#grid");
  if (!grid) return;
  grid.querySelectorAll(".cell.stale").forEach((c) => c.remove());   // not refreshed for a whole run: gone
  grid.querySelectorAll(".cell").forEach((c) => c.classList.add("stale"));
}

function replayEnded(h) {   // a recorded board run ended: its last packet stays; another backend, or the replay again, by a button
  const box = $("#replay-end"), live = (h.live || []).filter((n) => [...$("#backend").options].some((o) => o.value === n));
  const button = (text, be, title) => { const b = document.createElement("button"); b.type = "button";
    b.textContent = text; b.title = title; b.dataset.backend = be; b.addEventListener("click", () => setKnob("rx", "backend", be)); return b; };
  const msg = document.createElement("span"); msg.textContent = h.message || "the recorded board run ended";
  box.replaceChildren(msg, ...live.map((n) => button(`switch to ${n}`, n, `play the ${n} backend's run`)),
                      button("replay the recording", "board", "play the recorded board run again from its start"));
  box.hidden = false;
  setStatus("board replay ended");
}

// The graph's guide says what this page offers (the session header): the editor's sentences only where the chain
// can be edited, and only the badges of the bases its views draw on (``bases``; every one where the header names none).
// Until a header came (a visitor waiting for a place) it says nothing: it would describe what the page may not have.
document.querySelectorAll(".graph-guide").forEach((e) => { e.hidden = true; });
function guide(h) {
  document.querySelectorAll(".graph-guide").forEach((e) => { e.hidden = false; });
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
  const later = h.state !== "processing" && resent(h);
  // a set recomputes the whole run before its first packet plays: say so, the old run's views are already cleared
  if (h.state === "processing") { setStatus(`processing ${what}`); note(`processing ${what}: computing the new run, it plays when done ...`); return; }
  if (h.state === "board") { setStatus(h.message.startsWith("Board: off") ? "board off: no session running" : h.message); return; }
  if (h.state === "ready" && h.hold) held();
  if (h.state === "refused") setStatus("refused"); else showStream();
  if (h.switch) {                                         // a refused backend is not asked for again on a reopen
    S.asked = S.header ? S.header.backend : null;
    if (S.header) { ChainPresets.ran(S.header); ChainPresets.sync(); }      // the refusal says why itself
  }
  S.unanswered = Math.max(0, S.unanswered - 1);           // ready or refused: the answer to one change
  if (!S.unanswered) S.sent.clear();
  if (h.state !== "refused") S.restarting = true;         // the run at the new settings follows, from its header
  else if (!S.unanswered && !S.restarting) unrenew();   // the same run goes on
  waiting();
  if (later) return note(`${what} is set in a few seconds: ${h.message}`);
  note(h.message, h.state === "refused");
  if (h.switch) Presence.say(h.message);               // beside the Backend menu, where it was asked for
  if (h.state === "refused") S.refused = { block: h.block, param: h.param, text: h.message };
  if (h.state === "refused" && S.sel) renderKnobs();
}

function unsay() {
  if (S.refused) note("");
  S.refused = S.gaveUp = null; S.lost = []; Presence.say("");
  document.querySelectorAll("#knobs .said").forEach((e) => e.remove());
}
// Enter on the value already in force changes nothing and sends nothing, but a refusal of the value before it is over
document.addEventListener("keydown", (e) => {
  const k = e.key === "Enter" && e.target.matches && e.target.matches("#knobs input") && e.target.closest("[data-knob]");
  const said = k && k.querySelector(".said");
  if (said) setTimeout(() => { if (said.isConnected) unsay(); }, 0);      // a change answered by itself has taken it off
});

// ``again``: the value the control already showed. In force it changes nothing; while a preset or another run loads it does.
function inForce(block, param, value) {
  const k = ((block === "views" ? S.viewKnobs : S.knobs[block]) || []).find((x) => x.name === param);
  return !!k && S.streaming && !S.changing && !onItsWay(block, param) && String(k.value) === String(value);
}

const onItsWay = (block, param) => [S.sent, S.unsent].some((m) => m.has(`${block}/${param}`));      // set here, not yet in the run's header

function setKnob(block, param, value, again = false) {
  if (again && inForce(block, param, value)) return;
  if (!(block === "rx" && param === "backend") && S.streaming && !S.changing && !boxed(block, param) && value !== "" && value != null) {      // typed into a box of the last chain as the new one came
    S.unsent.set(`${block}/${param}`, [block, param, value]);
    return resend();
  }
  unsay();                                       // an older refusal is no answer to this, nor to an emptied box: it goes
  if (value === "" || value == null) return;   // a select re-rendered under the pointer sends no choice: nothing to set
  if (block === "rx" && param === "backend" && !value) {   // no such backend in the list: nothing to switch to
    if (S.header) $("#backend").value = S.header.backend;
    return;
  }
  if (block === "rx" && param === "backend" && S.refusedBackends && S.refusedBackends[value]) {
    $("#backend").value = S.header ? S.header.backend : "math";   // the stream stays on the backend it runs
    setStatus("refused"); note(S.refusedBackends[value], true); Presence.say(S.refusedBackends[value]);
    return;
  }
  if (block === "rx" && param === "backend") { $("#backend").value = value; return ChainPresets.later(value) ? undefined : connect(value); }
  S.unsent.delete(`${block}/${param}`);          // a newer value of a setting still to be sent
  if (S.changing && Media.isLive() && (S.knobs[block] || []).some((x) => x.name === param && x.type === "camera")) return;   // its next frame follows the new run's
  if (!S.streaming || S.changing) {   // no stream takes it now: kept, the last value of each, and set on the next one
    S.unsent.set(`${block}/${param}`, [block, param, value]);
    return waits();
  }
  const after = block === "views" ? [] : Graph.downstream(block);
  Graph.busy([...S.renewed, ...after]);
  const k = (S.knobs[block] || []).find((x) => x.name === param);
  S.unanswered++;
  if (!(k && k.type === "camera")) {      // ``asks``: how many of this setting are not answered yet
    const was = S.sent.get(`${block}/${param}`);
    S.sent.set(`${block}/${param}`, Object.assign([block, param, value], { asks: (was ? Math.max(0, was.asks) : 0) + 1 }));
  }
  // a live camera's next frame follows its last, and the value it already has is no change
  const same = k && !["camera", "upload"].includes(k.type) && JSON.stringify(k.value) === JSON.stringify(value);
  if (!same && !(k && k.type === "camera" && Media.isLive())) renew(after, true);
  clearAccumulated(true);      // before the transition: the old settings' picture goes now, not when the new run lands
  send({ cmd: "set", block, param, value });
}

// A knob being dragged is never redrawn under the hand; one being typed into stays and the others are drawn around it
// (knobs.js swap); a pressed button or switch is redrawn (it shows the value the server took), and the keyboard focus
// comes back to the same knob's control. The packet that plays (followLoop) redraws nothing while a box is in use.
function editing() {
  const a = document.activeElement;
  return S.dragging || !!(a && $("#knobs").contains(a) && a.matches("input[type=number], input[type=text], select"));
}
document.addEventListener("pointerdown", (e) => { if (e.target.matches && e.target.matches("#knobs input[type=range]")) S.dragging = true; });
for (const ev of ["pointerup", "pointercancel"]) document.addEventListener(ev, () => { S.dragging = false; });

function renderKnobs() {
  S.knobKey = JSON.stringify([S.knobs[S.sel], S.viewKnobs]);
  const a = document.activeElement, kn = a && $("#knobs").contains(a) && a.closest("[data-knob]");
  const where = kn && [kn.closest("fieldset").querySelector("legend").textContent, kn.dataset.knob,
    a.matches(".switch") ? ".switch" : a.matches("input[type=range]") ? "input[type=range]" : "button.on, button"];
  // a block with a note (what it does to the data, or a model absent here) has no view settings of its own
  // and a block lists only the settings of the views it draws (a setting's ``views``; one naming none shapes all)
  const drawn = new Set([...((S.spec[S.sel] || {}).views || []), ...blk(S.sel).order]);
  // (but in a profile whose every block has a note: ``note_knobs``)
  const viewKnobs = (S.spec[S.sel] || {}).note && !(S.header || {}).note_knobs ? []
    : S.viewKnobs.filter((k) => !k.blocks || k.blocks.includes(S.sel)).filter((k) => !k.views || k.views.some((v) => drawn.has(v)));
  Knobs.render($("#knobs"), S.sel, S.knobs[S.sel], viewKnobs, setKnob, (S.spec[S.sel] || {}).title, onItsWay);
  // the refusal also beside the setting it is about: the heading's line may lie above the screen
  if (S.refused && [S.sel, "views"].includes(S.refused.block)) Knobs.say($(`#knobs [data-knob="${S.refused.param}"]`), S.refused.text);
  if (where && document.activeElement !== a) {
    const f = [...document.querySelectorAll("#knobs fieldset")].find((x) => x.querySelector("legend").textContent === where[0]);
    const k = f && f.querySelector(`[data-knob="${where[1]}"]`);
    const el = k && k.querySelector(where[2]);
    if (el) el.focus({ preventScroll: true });
  }
}

// The server plays no faster than its session header's ``top_rate``: the Speed list ends there.
function topSpeed(top) {
  const s = $("#speed"), over = Number(s.value) > top;
  for (const o of [...s.options]) if (Number(o.value) > top) o.remove();
  if (![...s.options].some((o) => Number(o.value) === top)) s.add(new Option(`${top}x`, String(top)));
  if (over) s.value = String(top);
  s.title = `This page plays at up to ${top}x.`;
}

function select(name) {
  S.sel = name;
  Graph.mark(name);
  const b = blk(name), spec = S.spec[name] || {};
  $("#insp-title").textContent = spec.title || name;
  renderKnobs();
  const views = spec.views && spec.views.length ? spec.views : b.order;
  $("#panels").style.minHeight = "";
  $("#panels").replaceChildren(...(spec.note ? [notePanel(spec.note)] : []), ...views.map((v) => panel(name, v)));
  $("#panels").style.gridTemplateColumns = "";     // the last panels' columns are not theirs: for a frame they were wider than a phone
  Layout.flow($("#panels"));
  if (views.includes("packets")) for (const r of S.rows.values()) addCell(r);
  views.forEach((v) => dirty.add(name + "/" + v));
  markOld();
  fold();
  requestAnimationFrame(draw);
}

// Only a visitor's own pick of a block comes here (a click, a tap, Enter), never a run or a packet. Its views lie below the
// graph: where none of them is on the screen the page goes to them, with a way back. It waits as long as a second click
// may take (a double-click edits the block), and a visitor who starts to scroll meanwhile is left alone.
const SECOND_CLICK_MS = 450;
let bringing = 0;
const seenEnough = (el) => { const r = el.getBoundingClientRect(); return r.bottom > 0 && r.top < window.innerHeight - Math.min(window.innerHeight * 0.35, r.height); };   // whole, or a third of the screen of it
const goTo = (el, below = 0) => { place = null; window.scrollTo({ top: window.scrollY + el.getBoundingClientRect().top - below,
  behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" }); };
// The way back to the graph, shown beside what was brought up: on a phone it stands in the page before ``el``, where it
// covers neither a plot nor code (style.css); a wider screen keeps it in the corner. The element to scroll to.
function wayBack(el) {
  const b = $("#insp-back"), phone = matchMedia("(max-width: 700px)").matches;
  if (phone) el.before(b); else document.body.append(b);
  b.hidden = false;
  return phone ? b : el;
}
function picked(name) {
  document.body.style.minHeight = ""; place = null;
  select(name);
  clearTimeout(bringing);
  bringing = setTimeout(() => {
    // the first view, not the note above it: a note on the screen shows nothing of the block's work (folded views: the note is all)
    const first = [...document.querySelectorAll("#panels .panel[data-view]")].find((p) => p.offsetHeight) || $("#panels .panel"), pop = $("#ge-pop");
    if (S.sel !== name || !first || seenEnough(first) || (pop && !pop.hidden) || $(".zoom-view")) return;
    // from the block's title where its settings leave the first view on the screen, else down to that view
    const head = $(".insp-head"), gap = first.getBoundingClientRect().top - head.getBoundingClientRect().top;
    if (gap < window.innerHeight * 0.6) goTo(wayBack(head)); else { wayBack($("#panels")); goTo(first, window.innerHeight * 0.4); }
  }, SECOND_CLICK_MS);
}
// The listing opens under the graph (graph.js) and grows when its text has come: brought up at once and again then, unless
// its top is already in the upper half or the visitor has begun to scroll.
let scrolledBy = 0;
function bringListing(k, loaded) {
  const mine = scrolledBy, up = () => {
    const r = k.getBoundingClientRect();
    if (k.hidden || mine !== scrolledBy || (r.top >= 0 && r.top < window.innerHeight / 2)) return;
    goTo(wayBack(k), 8);
  };
  up();
  if (loaded) loaded.then(() => requestAnimationFrame(up));
}
for (const ev of ["wheel", "touchmove"]) document.addEventListener(ev, () => { clearTimeout(bringing); scrolledBy++; place = null; document.documentElement.style.overflowAnchor = ""; }, { passive: true });
// back at the block by the visitor's own scrolling: the way back has nothing left to do
document.addEventListener("scrollend", () => {
  const n = $(`.node[data-block="${S.sel}"]`), r = n && n.getBoundingClientRect(), k = $("#graph-code");
  if (r && r.top >= 0 && r.bottom <= window.innerHeight && !(k && !k.hidden && k.getBoundingClientRect().top < window.innerHeight)) $("#insp-back").hidden = true;
});
$("#insp-back").addEventListener("click", () => {
  $("#insp-back").hidden = true;
  const graph = $("section.graph"), node = $(`.node[data-block="${S.sel}"]`), n = node && node.getBoundingClientRect();
  // the graph from its top, unless the block left lies below the screen then
  if (n && n.bottom - graph.getBoundingClientRect().top > window.innerHeight) goTo(node, Math.max(8, (window.innerHeight - n.height) / 2));
  else goTo(graph);
  if (node) node.focus({ preventScroll: true });
});

// A block whose views need the receiver model, in a clone without it (wifi_live.session_header): the server's note,
// its e-mail address a link
function notePanel(text) {
  const p = document.createElement("section"), c = document.createElement("p");
  p.className = "panel wide rx-note"; c.className = "caption"; p.dataset.note = text;
  text.split(/(\S+@\S+\.[a-z]+)/).forEach((t, i) => {
    if (i % 2) { const a = document.createElement("a"); a.href = "mailto:" + t; a.textContent = t; c.append(a); }
    else if (t) { const n = document.createElement("span"); n.className = "note-text"; n.textContent = t; c.append(n); }
  });
  p.append(c);
  return p;
}

// A panel's title and caption: the message's own first, then the profile's words in this run's header, then the kind's.
function panelWords(block, view) {
  const own = (S.header && S.header.panels) || {}, b = blk(block);
  const [title, caption] = own[`${block}/${view}`] || own[view] || PANELS[view] || [view, ""];
  return [(b.titles || {})[view] || title, (b.captions || {})[view] || caption];
}
// A panel is kept from run to run, and the header may name it anew: its words follow, and the badges on the nodes.
function reword(before) {
  if (JSON.stringify(before) === JSON.stringify(S.header.panels)) return;
  Object.keys(S.spec).forEach(badges);
  document.querySelectorAll("#panels .panel[data-view], .panel.zoom-view").forEach((p) => {
    const { block, view } = p.dataset, [title, caption] = panelWords(block, view);
    $("h2", p).textContent = title;
    if (view !== "packets") $(".caption", p).innerHTML = caption;     // (the packet table's first caption is its own detail line)
    dirty.add(block + "/" + view);                                    // a caption made from the data is written again over it
  });
  requestAnimationFrame(draw);
}

function panel(block, view) {
  const [title, caption] = panelWords(block, view);
  const p = document.createElement("section");
  // a strip takes the row, a picture two columns at least; layout.js places the rest so that every row is full
  p.className = "panel" + (["envelope", "bytes", "segments"].includes(view) ? " wide" : view === "media" ? " picture" : "");
  p.dataset.view = view; p.dataset.block = block;
  const basis = blk(block).basis[view];
  p.innerHTML = `<header><h2></h2><span class="tag"><b class="basis">${basis ? Words.basis(basis) : "none"}</b></span></header>`;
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
  if (h.view === "session") { onSession(h); S.streaming = true; Presence.running(); ChainPresets.streaming(); return resend(); }
  if (h.view === "status") return onStatus(h);
  const name = h.block || "rx", b = blk(name);
  const basis = h.bases ? h.bases.join("+") : h.basis;     // a drawing from two sources names both
  if (b.basis[h.view] !== basis) { b.basis[h.view] = basis; badges(name); setBasis(name, h.view, basis); }
  if (!b.order.includes(h.view)) { b.order.push(h.view); if (S.sel === name && !(S.spec[name] || {}).views) select(name); }
  if (S.sel == null) select(S.back && S.spec[S.back] ? S.back : name);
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
  if (!S.renewed.has(name) && S.old.delete(name + "/" + h.view)) markOld();
  if (h.withheld) return;                                                              // no data here: the reason shows
  if (S.renewed.has(name) && RENEWED.includes(h.view)) return;    // the old settings' picture or packet, still in flight
  if (h.view === "packets") addRow(h.row || {});
  else if (h.view === "estimates") {                                                  // rows (C3) or the key/value form
    b.views.estimates = h.rows ? { rows: h.rows } : h.estimates;
    (b.notes ||= {}).estimates = h.note || "";        // a message without a note clears the last one
  }
  else if (h.view === "decision") b.views.decision = { ...h, flag: body || null };   // its marks; the data is the upstream's
  else if (h.view === "segments") b.views.segments = h;                              // header-only: the spans
  else if (CHARTS.includes(h.view)) b.views[h.view] = { ...h, data: body };           // axes, lines and marks; an image or none
  else if (h.view === "tiles") addTile(b, h);                                         // a tile a packet
  else if (S.holdAccumulated && ACCUMULATED.includes(h.view)) return;   // the old settings' run, still in flight
  else if (body) store(b, h, body);
  dirty.add(name + "/" + h.view);
  requestAnimationFrame(draw);
}

// the run a message belongs to: the page's session counter, or where the profile names its own unit the run its status line counts
const run = () => (!S.header ? 0 : S.header.unit ? S.run : S.header.seq);

// A block's per-packet tiles, a rolling history across the runs: keyed by (run, packet), the newest TILES kept (and
// drawn); the caption counts the current run's (``seen`` per status, ``total``), so a replay that loops never counts
// a packet twice and agrees with the packet grid's count of the run (review 5).
const TILES = 64;
function addTile(b, h) {
  const t = (b.views.tiles ||= Object.assign(new Map(), { seen: {}, total: 0, run: run() }));
  if (h.tile.first) t.clear();        // a profile whose tiles are one run's, not a history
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
    b.views.constellation = Object.assign(body, { symbols: h.symbols, label: h.label, extent: h.extent });   // points: the array, its count beside
  } else if (v === "media") {
    b.views.media = Media.follow(b.views.media, { data: body, frame: h.frame, frames: h.frames, fragments: h.fragments,
      arrived: h.arrived, drawable: h.drawable, cut: h.cut, seqs: h.seqs, frags: h.frags, mpdu: h.mpdu, say: h.say, run: run(),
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
  if (tag) { tag.textContent = basis ? Words.basis(basis) : "none"; if (basis) tag.dataset.basis = basis; else delete tag.dataset.basis; }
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
  if (s) s.textContent = all ? (absent ? "" : " ") + [...new Set(views.map((p) => $(".withheld-note", p).textContent))].join(" ") : "";
}

// A block's badges: a view's basis, or "withheld" for a view this backend gives no data for ("absent" for one the
// profile states is absent); the glance's view first, each named by its declared title when it has one.
// A block's badge names: each view's declared title, or, on a packet that carries none of the view's mark, what the
// block decided ('decided', visitor review 8: never "marks on ..." over marks that are not drawn)
// (the profile's own words for its panels first: the session header's ``panels``)
const badgeTitles = (b, block) => ({
  ...Object.fromEntries(Object.entries((S.header && S.header.panels) || {}).filter(([k]) => !k.includes("/") || k.startsWith(`${block}/`))
    .sort(([k], [l]) => k.includes("/") - l.includes("/")).map(([k, w]) => [k.split("/").pop(), w[0]])), ...(b.titles || {}),
  ...Object.fromEntries(Object.entries(b.decided || {}).filter(([, w]) => w)) });
function badges(block) {
  const b = blk(block);
  Graph.badges(block, b.basis, b.held || {}, miniView(block), badgeTitles(b, block), b.absent || {});
}

function setBasis(block, view, basis) {
  const el = $(`.panel[data-block="${block}"][data-view="${view}"] .basis`);
  if (el) { el.textContent = Words.basis(basis); el.dataset.basis = basis; }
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
  if (!el) return;
  el.style.visibility = r ? "" : "hidden";         // without packets it says nothing and keeps its room: what is read below stays put
  if (r) el.textContent = `${$("#throughput").textContent || $("#run-label").textContent ? " | " : ""}Played on the edges: ${Words.say(Plots.num(r, 1, "pkt/s"))} (the Speed setting)`;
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
  if ([...S.renewed].some((n) => blk(n).order.includes("packets"))) { el.textContent = "| the settings changed: waiting for the new run"; return; }
  const t = S.header && S.header.tally, rows = [...S.rows.values()];
  let n = rows.length, counts = {}, vs = null;
  if (t) ({ packets: n, counts, vs } = t);
  else {
    for (const row of rows) counts[row.status] = (counts[row.status] || 0) + 1;
    const m = rows.filter((row) => row.vs_model);
    if (m.length) vs = { basis: m[0].basis, of: m.length, differs: m.filter((row) => row.vs_model === "differs").length };
  }
  if (!t && !n) { el.textContent = ""; return; }
  el.textContent = `| ${n} ${Words.unit()}${n === 1 ? "" : "s"}${t ? "" : " so far"}: ` + Object.entries(counts).map(([k, v]) => `${v} ${k}`).join(", ")
    + (vs ? ` | ${vsName(vs.basis)}: ${vs.of - vs.differs}/${vs.of} agree` + (vs.differs ? ` (${vs.differs} ringed)` : "") : "");
}
