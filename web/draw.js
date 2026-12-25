// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 AlgoSilicon Ltd
// Radio Lab drawing schedule: on each animation frame, redraw what arrived since the last one (the "block/view"
// keys app.js marks dirty): the block's mini-plot in its graph node and, for the selected block, its panels.
// Also the header controls (play/pause, speed, backend) and the first connection. Loaded after app.js.
"use strict";

const SERIES = { out: 0, in: 1, out_max: 2, out_min: 3, metric: 0, lstf_autocorr: 0, lltf_xcorr: 1,
  lstf_metric: 0, flag: 2, trace: 0, trace_ref: 1 };
const SERIES_NAMES = { in: "channel input", out: "output", out_max: "max hold", out_min: "min hold",
  lstf_autocorr: "L-STF autocorrelation",
  lltf_xcorr: "L-LTF cross-correlation", metric: "detection metric",
  lstf_metric: "delay-and-correlate metric", flag: "per-sample decision (0/1)", trace: "sample magnitude", trace_ref: "reference magnitude" };
const STEPPED = ["flag"];   // a 0/1 decision bit: drawn as a step, never a ramp between samples
let framePending = false;

function sampleRate(block) {  // the block's c64 port rate (a TX/channel stream), 20 MS/s when none is given
  const b = S.spec[block] || {};
  const p = [...(b.outputs || []), ...(b.inputs || [])].find((q) => q.rate_hz);
  return p ? p.rate_hz : 20e6;
}

// A block's glance (review 3, finding 1): the first of its views (its mini, then its views in order) this backend does
// not withhold; when it withholds every one, the first, its reason said in words in the glance's place (glance()).
// A stated absence (this packet has none of the view) is no withholding: the glance stays on it and says its reason
// in the node, never moving on to a view that draws nothing (visitor review 4, finding 2: a blank grey box).
function miniView(block) {
  const spec = S.spec[block] || {}, held = blk(block).held || {}, stated = blk(block).absent || {};
  const list = [spec.mini, ...(spec.views || []), ...blk(block).order].filter(Boolean);
  return list.find((v) => !held[v] || stated[v]) || list[0];
}

// The glance's place: the canvas, or the reason in words when the backend withholds every view of the block; the
// canvas names the view it shows (data-view), which the badges put first.
function glance(block) {
  const c = Graph.mini(block);
  if (!c) return;
  // a passthrough's view (drawn over its upstream's data) whose mark this packet does not carry is a stated absence:
  // its node says the block's reason in words, never the upstream's curve alone (visitor review 7, finding 1)
  const view = miniView(block), v = view && blk(block).views[view], unmarked = (v && v.over && v.unmarked) || "";
  const why = view && ((blk(block).held || {})[view] || blankGrid(v) || unmarked);
  c.dataset.view = view || "";
  let n = c.parentElement.querySelector(".mini-why");
  if (why && !n) { n = document.createElement("p"); n.className = "mini-why"; c.after(n); }
  const absent = !!(why && ((blk(block).absent || {})[view] || why === unmarked));
  const note = c.parentElement.querySelector(".node-note:not(.code-reason)");
  c.hidden = !!why;
  if (n) { n.hidden = !why; n.textContent = !why ? "" : absent ? sayAbsent(why) : `No ${view} on this backend: ${why}.`; }
  if (note) note.style.display = absent ? "none" : "";   // a stated absence alone: the kind's note says what is not there
}

// A grid of per-packet cells none of which has a verdict (every one ``unavailable``: the backend withheld what decides
// it) is no glance, only an empty grid (review 4): its reason, said by its cells (``why``), takes the glance's place.
function blankGrid(v) {
  if (!(v instanceof Map) || !v.size) return "";
  const cells = [...v.values()];
  return cells.every((t) => t.status === "unavailable") ? (cells[cells.length - 1].why || "no verdict on this backend") : "";
}

// A series' colour: its line and its legend swatch both read it, so a legend never names a colour the plot does not
// draw (review 3, finding 4).
function seriesColor(k, i) {
  const colors = Plots.COLORS();
  return colors[(SERIES[k] ?? i) % colors.length];
}

function seriesList(obj) {
  return Object.entries(obj || {}).map(([k, data], i) => ({ name: k, data, color: seriesColor(k, i),
    width: HOLDS.includes(k) ? 1 : undefined, step: STEPPED.includes(k) || undefined }));
}

// A caption's legend: a swatch per series in its line's colour, then its name (painted through the CSSOM: the CSP
// has no inline style).
const htmlText = (t) => String(t).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
function legend(c, keys, before = "", names = {}) {   // names: a series' declared word, before the page's own
  c.innerHTML = before + keys.map((k, i) => `<span class="nowrap"><i class="key" data-c="${seriesColor(k, i)}"></i>` +
    `${htmlText(names[k] || SERIES_NAMES[k] || k)}</span>`).join(" ");
  for (const i of c.querySelectorAll("i.key[data-c]")) i.style.background = i.dataset.c;
}

// The spectrum's series the trace knob shows: a hold series left from a run with the holds on is not drawn.
const HOLDS = ["out_max", "out_min"];
function spectrumSeries(v) {
  const t = knob("trace") || "normal";
  const shown = { out_max: t !== "normal", out_min: t === "max and min hold" };
  return Object.fromEntries(Object.entries(v || {}).filter(([k]) => shown[k] ?? true));
}

function averageNote() {   // how the trace is averaged, in MATLAB's terms
  const n = knob("averaging") || 1;
  if ((knob("average") || "running") === "exponential") return `exponential average, forgetting factor ${knob("forgetting")}`;
  return Words.say(n > 1 ? `running average of ${n} packets` : "one packet, not averaged");
}

function freqLabels(block) {   // the frequency axis, labelled from its visible part (plots.js xTicks)
  const half = sampleRate(block) / 2e6;
  return { min: -half, max: half, unit: "MHz", plus: true };
}

// One view onto one canvas; mini drops the axes and labels.
const plot = Plots.keep(function plot(canvas, block, view, mini) {   // kept: drawn again on a resize (plots.js keep)
  const v = blk(block).views[view];
  const zv = mini ? Zoom.FULL : Zoom.viewOf(canvas, block, view);   // only a large view (zoom.js) is zoomed
  const opt = { axes: !mini, view: zv, large: !mini && !!canvas.closest(".zoom-view") };
  if (view === "spectrum") {
    const s = seriesList(spectrumSeries(v));
    if (s.length) Plots.line(canvas, s, null, freqLabels(block), { ...opt, yUnit: "dB" });
    else Plots.fit(canvas);
  } else if (view === "correlation") {
    const s = seriesList(v), m = v && v.marks;
    const n = s.length ? s[0].data.length : 0, a = m && m.window ? m.window[0] : 0;
    // the header's annotations (C3): a threshold line, the decision marker(s), at sample indices on the drawn axis
    const marks = m && { threshold: m.threshold, markers: m.markers.map((k) => ({ ...k, i: k.at - a })) };
    // the header's shaded spans (where the metric has no meaning), on the same drawn axis as the markers
    const spans = ((m && m.spans) || []).map((k) => ({ ...k, from: k.from - a, to: k.to - a }));
    if (s.length) Plots.line(canvas, s, null, { min: a, max: a + n - 1, unit: "samples" },
      { ...opt, span: Math.max(1, n - 1), spans, ...(marks ? { marks } : {}), ...(m && m.y_unit ? { yUnit: m.y_unit } : {}) });
    else Plots.fit(canvas);
  } else if (view === "decision") {
    // a passthrough block's marks over its upstream block's panel (0d2): that panel's series, never a copy sent here
    const up = v && blk(v.over).views.correlation, um = up && up.marks;
    const s = up ? seriesList(Object.assign({}, up, v.flag ? { flag: v.flag } : {})) : [];
    const n = s.length ? s[0].data.length : 0, a = um && um.window ? um.window[0] : 0;
    const mk = [v.marker, ...(v.markers || [])].filter(Boolean);
    const marks = { threshold: um ? um.threshold : undefined, markers: mk.map((k) => ({ ...k, i: k.at - a })) };
    if (s.length) Plots.line(canvas, s, null, { min: a, max: a + n - 1, unit: "samples" },
      { ...opt, span: Math.max(1, n - 1), marks });
    else Plots.fit(canvas);
  } else if (view === "waterfall") {
    Plots.waterfall(canvas, v || [], Math.min((v || []).length || 1, knob("depth") || 96), true, zv);   // rolls up
  } else if (CHARTS.includes(view)) {
    Plots.chart(canvas, v, opt);
  } else if (view === "persistence") {
    Plots.persistence(canvas, v, freqLabels(block), opt);
  } else if (view === "constellation") {
    if (v && v.grid) Plots.density(canvas, v, zv);
    else Plots.constellation(canvas, v, zv);
  } else if (view === "envelope") {
    if (!v) { Plots.fit(canvas); return; }
    let e = envelopeSamples(v), shown = v;
    const color = Plots.COLORS()[0];
    if (opt.large) Fine.overlay(block, v, e);
    // the visible samples and the finest bin among them (the sweep's sample-resolution check reads canvas.drawn)
    const a = Math.floor(zv.x0 * (e.n - 1)), z = Math.ceil(zv.x1 * (e.n - 1)) + 1;
    const finest = (x) => x.bin.slice(a, z).reduce((m, w) => Math.max(m, w), 1);
    const bin = finest(e);
    if (opt.large) {
      Fine.want(block, v, a, z, bin);
      // a new packet's band under a per-sample zoom: the last per-sample view stays until its slice arrives (no flicker)
      const held = bin > 1 && z - a <= Fine.CAP && v.sliced ? Fine.held(block) : null;
      if (held && held.e.n >= z && finest(held.e) === 1) ({ e, v: shown } = held);
      else if (bin === 1) Fine.hold(block, v, e);
    }
    const panelEl = canvas.closest(".panel");
    if (panelEl) { panelEl.dataset.samples = e.n; panelEl.dataset.fine = shown.fine.join(","); }
    Plots.line(canvas, [{ data: e.lo, color }, { data: e.hi, color }], null,
      { min: 0, max: e.n / sampleRate(block) * 1e6, unit: "µs" },
      { ...opt, bands: shown.fields, step: 1, span: Math.max(1, e.n - 1), fill: true, yUnit: "|x|",
        ...((v.markers || []).length ? { marks: { markers: v.markers.map((k) => ({ ...k, i: k.at })) } } : {}) });
    const drawnBin = finest(e);
    canvas.drawn = { x0: a, x1: z, bin: drawnBin, lo: Array.from(e.lo.slice(a, z)), hi: Array.from(e.hi.slice(a, z)), fields: shown.fields };
  } else if (view === "packets") {
    Plots.grid(canvas, S.rows);
  } else if (view === "tiles") {   // a block's own per-packet verdicts, drawn as the packet grid is
    Plots.grid(canvas, v || new Map());
  } else if (view === "segments") {
    Plots.segments(canvas, v, opt);
  } else if (view === "raster") {
    Plots.raster(canvas, v);
  } else if (view === "bytes") {
    miniBytes(canvas, v);
  } else if (view === "estimates" && mini) {
    miniEstimates(canvas, v);
  } else if (view === "media") {
    Media.draw(canvas, v, () => plot(canvas, block, view, mini));
  } else {
    Plots.fit(canvas);
  }
});

// an envelope message (compute.envelope) per sample: each bin's minimum and maximum held over its samples (a band; one
// line where a bin is one sample) and each sample's bin width. Bins are ``step`` samples, one each on ``fine``; an
// old single-row message (the maximum alone) draws as both rows.
function envelopeSamples(v) {
  const two = v.shape.length === 2, nb = two ? v.shape[1] : v.data.length;
  const lo = (k) => v.data[k], hi = (k) => v.data[two ? nb + k : k];
  const [s0, s1] = v.fine, c1 = Math.ceil(s0 / v.step), f = s1 - s0;
  const pos = (k) => (k < c1 ? k * v.step : k < c1 + f ? s0 + (k - c1) : s1 + (k - c1 - f) * v.step);
  const n = v.samples || (nb ? pos(nb - 1) + (nb - 1 >= c1 && nb - 1 < c1 + f ? 1 : v.step) : 0);
  const L = new Float32Array(n), H = new Float32Array(n), W = new Uint16Array(n);
  for (let k = 0; k < nb; k++) {
    const a = pos(k), z = Math.min(n, k + 1 < nb ? pos(k + 1) : n);
    for (let i = a; i < z; i++) { L[i] = lo(k); H[i] = hi(k); W[i] = z - a; }
  }
  return { lo: L, hi: H, bin: W, n };
}

// A zoom's per-sample slice of an envelope (views/slices.py). Where the large view's window is narrower than the
// message's bins resolve (and at most CAP samples), the page asks the server for the samples of the packet it shows
// (kept by the server for this session, never sent with the stream) and draws them one per sample over the band. A
// message without ``sliced`` (its backend kept none) or a packet no longer kept is said in the caption.
const Fine = (() => {
  const CAP = 4096, got = new Map(), say = new Map(), kept = new Map();   // kept: the last per-sample view drawn
  let inflight = null, timer = null;
  const waiters = [], idle = () => { if (!timer && !inflight) while (waiters.length) waiters.shift()(); };
  const covers = (s, v, a, z) => s && s.packet === v.packet && s.start <= a && s.start + s.values.length >= z;
  function overlay(block, v, e) {
    const s = got.get(block);
    if (!s || s.packet !== v.packet) return;
    for (let i = 0, j = s.start; i < s.values.length && j < e.n; i++, j++) { e.lo[j] = e.hi[j] = s.values[i]; e.bin[j] = 1; }
  }
  function want(block, v, a, z, bin) {
    if (bin <= 1 || z - a > CAP) { if (bin <= 1 || !covers(got.get(block), v, a, z)) say.delete(block); return; }
    if (!v.sliced) { say.set(block, "this backend sends no per-sample data: the band is the finest view it gives"); return; }
    const key = `${block}|${v.packet}|${a}|${z}`;
    if (inflight === key) return;
    clearTimeout(timer);
    timer = setTimeout(() => { timer = null; ask(block, v.packet, a, z, key); }, 120);   // once the zoom settles
  }
  async function ask(block, packet, a, z, key) {
    const start = Math.max(0, a - Math.floor((CAP - (z - a)) / 2));
    inflight = key;
    try {
      const r = await fetch(api(`api/slice?block=${encodeURIComponent(block)}&view=envelope&packet=${packet}&start=${start}&count=${CAP}`), { cache: "no-store" });
      const j = await r.json();
      if (r.ok && j.state === "ok") { got.set(block, { packet, start: j.start, values: Float32Array.from(j.values) }); say.delete(block); }
      else say.set(block, j.message || "the samples were refused");
    } catch (err) {
      say.set(block, "the samples could not be fetched");
    } finally {
      if (inflight === key) inflight = null;
      idle();
      dirty.add(block + "/envelope"); requestAnimationFrame(draw);
    }
  }
  // settled: no slice waits to be asked or answered (the sweep's sample-resolution check awaits it)
  return { overlay, want, hold: (block, v, e) => kept.set(block, { v, e }), held: (block) => kept.get(block), note: (block) => say.get(block) || "", settled: () => new Promise((r) => { waiters.push(r); idle(); }), CAP };
})();

function miniBytes(canvas, v) {  // a byte strip: one column per byte, shade by value, differing bytes red
  const [ctx, w, h] = Plots.fit(canvas);
  if (!v) return;
  const rows = v.rows, n = rows[0].length, cw = w / Math.max(n, 1);
  rows.forEach((row, r) => row.forEach((b, i) => {
    const bad = rows.length > 1 && rows[0][i] !== rows[1][i];
    ctx.fillStyle = bad ? getComputedStyle(document.documentElement).getPropertyValue("--missed") : Plots.PARULA(b / 255);
    ctx.fillRect(i * cw, (r * h) / rows.length, Math.max(1, cw - 0.5), h / rows.length - 1);
  }));
}

// An estimates glance (the node's mini): a stripe per row, coloured by its verdict as the table words it (pass,
// fail, and the rest muted: not judged, could not run, no tolerance); a key/value form (no rows) draws one muted stripe per item.
function miniEstimates(canvas, v) {
  const [ctx, w, h] = Plots.fit(canvas);
  if (!v) return;
  const css = (k) => getComputedStyle(document.documentElement).getPropertyValue(k);
  const rows = Array.isArray(v.rows) ? v.rows : Object.keys(v).map(() => ({}));
  const colour = { pass: css("--equal"), fail: css("--missed"), disagrees: css("--differs") };   // agrees: muted, no pass
  const n = Math.max(rows.length, 1), rh = h / n;
  const px = Math.min(11, Math.floor(rh - 3));       // a stripe's label (row name, verdict word) when it fits
  ctx.font = `${px}px sans-serif`; ctx.textBaseline = "middle";
  let labelled = 0;
  const tally = {};
  rows.forEach((r, i) => {
    const verdict = Array.isArray(v.rows) ? Plots.verdictOf(r) : "";
    // a row that says its verdict in its own words leads with the verdict word, "pass (reason)", or ends with it,
    // "(pass)": the glance says that word and colours the stripe by it, so one word is one colour (review 2 of
    // the sync demo, F5: RTL-vs-model rows said "pass" on grey beside the truth rows' "pass" on green)
    const ownText = typeof (r.words || {}).verdict === "string" ? r.words.verdict : "";
    const own = /^(pass|fail) \(/.exec(ownText) || /\((\w+)\)$/.exec(ownText);
    const said = own ? own[1] : Plots.verdictText({ ...r, why: "" }, verdict).replace(/ \(.*\)$/, "");
    ctx.fillStyle = colour[own ? own[1] : verdict] || css("--muted");
    ctx.fillRect(2, i * rh + 1, w - 4, Math.max(1, rh - 2));
    // a label too wide for the node (a phone's width) shortens the row name, never the verdict word: "packet start
    // (RT… · pass"; a stripe left unlabelled said nothing at 390 px (replay page, five green bars)
    const fits = (s) => ctx.measureText(s).width <= w - 10;
    let text = r.name ? `${r.name} · ${said}` : "";
    for (let k = (r.name || "").length - 1; text && !fits(text) && k > 0; k--) text = `${r.name.slice(0, k).trimEnd()}… · ${said}`;
    if (px >= 8 && text && fits(text)) {   // never a glance text under 8 px: none
      ctx.fillStyle = css("--bg") || "#fff";
      ctx.fillText(text, 6, i * rh + rh / 2);
      labelled++;
    }
    tally[said] = (tally[said] || 0) + 1;
  });
  canvas.dataset.labels = String(labelled);
  // stripes too thin for a label each (five rows on a phone's node): one line over them counts the verdict words,
  // "5 pass" or "3 pass · 2 fail", on the card's colour, so the glance is never bars with no words
  const sp = Math.min(11, Math.floor(h - 4)), words = Object.entries(tally).map(([k, m]) => `${m} ${k}`).join(" · ");
  canvas.dataset.summary = "";
  if (!labelled && rows.length > 1 && Array.isArray(v.rows) && sp >= 8) {
    ctx.font = `${sp}px sans-serif`;
    const tw = ctx.measureText(words).width;
    if (tw <= w - 10) {
      ctx.fillStyle = css("--card") || "#fff";
      ctx.fillRect((w - tw) / 2 - 4, h / 2 - sp / 2 - 3, tw + 8, sp + 6);
      ctx.fillStyle = css("--ink") || "#000";
      ctx.fillText(words, (w - tw) / 2, h / 2);
      canvas.dataset.summary = words;
    }
  }
}

// The raster's caption (review 3, item 2): a message that draws the first n_bytes of a longer packet says so ("of":
// the packet's whole length, a board run's tx bytes), never that the packet carries only what is drawn.
function rasterCaption(v) {
  const part = v.of > v.n_bytes ? `the first ${v.n_bytes} of its ${v.of} octets` : `${v.n_bytes} octets`;
  return `${Words.say("Packet")} ${v.packet}: ${part} of the source, a cell per octet, ${v.shape[1]} a row, shaded by value ` +
    "(dark 0x00, yellow 0xFF).";
}

// The tiles caption's count (review 5): the current run's tiles, out of the run's packets where the session header
// counts them (``tally``, the packet grid's count), so MAC RX and Compare never state two sizes of one run.
function tileCount(v, tally) {
  const n = v.total ?? v.size, seen = Object.entries(v.seen || {}).filter(([, m]) => m > 0);
  const kinds = seen.map(([k, m]) => `${m} ${k}`).join(", ");
  const of = tally && tally.packets;
  // the run's size first, as Compare's grid states it; a pass still playing says how far it is (a looping replay
  // starts each pass again while the tiles keep the earlier passes)
  return Words.say(of == null ? `${n} packets so far: ${kinds}` : n < of ? `${of} packets in the run, ${n} played this pass: ${kinds}`
    : `${of} packets: ${kinds}`);
}
// A correlation's annotations in words (C3): the threshold, the plateau's run length and where each marker sits.
const NORM_WORDS = { later: "Normalised by the later window's energy, so it can exceed 1 at a power edge" };
function marksNote(m) {
  if (!m) return "";
  const parts = [m.threshold != null ? `threshold ${m.threshold}` : "",
    m.plateau != null ? `needs ${Plots.qty(m.plateau, "samples")} in a row above the threshold` : "",
    ...m.markers.map((k) => k.said || `${k.label} at sample ${k.at}`),   // said: the header's words
    ...(m.spans || []).map((k) => `shaded from sample ${k.from} to ${k.to}: ${k.label}`), m.note || ""].filter(Boolean);
  // the declared normalisation in words (the header's norm, from the view's params)
  const norm = NORM_WORDS[m.norm] ? NORM_WORDS[m.norm] + ". " : "";
  const src = m.source ? m.source.replace(/\.?$/, ". ") : "";   // a series the core computed: where from
  return (parts.length ? parts.join("; ") + ". " : "") + norm + src;
}

// The run's flag rate under the tiles (C3), as the message states it: the page counts nothing of its own.
function rateLine(p, c, r) {
  let n = p.querySelector(".caption.rate");
  if (!r) { if (n) n.remove(); return; }
  if (!n) { n = document.createElement("p"); n.className = "caption rate"; c.after(n); }
  const pct = (x) => Plots.num(100 * x, 2, "%");
  n.textContent = `flagged ${r.flagged} of ${r.of} (${r.of ? pct(r.flagged / r.of) : "-"}), expected ${pct(r.expected)}`;
}

function caption(p, block, view) {
  const c = p.querySelector(".caption");
  if (!c) return;
  const own = (blk(block).captions || {})[view];   // a message's own caption (h.caption) wins over the kind's words
  if (own) { c.textContent = own; return; }
  const v = blk(block).views[view];
  if (view === "spectrum" && v) {
    const keys = Object.keys(spectrumSeries(v));
    const held = keys.some((k) => HOLDS.includes(k)) ? "; holds since the settings last changed" : "";
    legend(c, keys.length > 1 ? keys : [], `Welch power per bin, dB; centre is DC; ${averageNote()}${held}. `);
  } else if (view === "correlation" && v && Object.keys(v).length) {
    legend(c, Object.keys(v), marksNote(v.marks), v.names);
  } else if (view === "decision" && v) {
    const up = blk(v.over).views.correlation;
    legend(c, up ? Object.keys(Object.assign({}, up, v.flag ? { flag: v.flag } : {})) : [],
      `${v.label}. ` + marksNote({ markers: [v.marker, ...(v.markers || [])].filter(Boolean), note: v.note }),
      up && up.names);
  } else if (view === "envelope" && v) {
    const at = (v.fields || []).length ? "fields at the standard's durations (" +   // none declared: no clause
      v.fields.map((f) => `${f.name} ${Plots.num((f.end - f.start) / sampleRate(block) * 1e6, 1, "µs")}`).join(", ") + ")" : "";
    if (v.point) p.dataset.point = v.point;   // the tapped point's id: a data attribute, never visible text
    c.textContent = [v.label, at].filter(Boolean).join(": ") + (v.note ? `; ${v.note}` : "") +
      (p.classList.contains("zoom-view") && Fine.note(block) ? `; ${Fine.note(block)}.` : "");
  } else if (view === "segments" && v) {
    c.textContent = v.said ? v.said : `${Words.say("Packet")} ${v.packet}: ` + v.rows.map((r) => `${r.label}: ` + r.spans.map((s) => `${s.name} ${s.size}${s.mark ? Words.say(" (this packet)") : ""}`).join(" | ")
      + ` ${v.unit || ""}`).join("; ") + ".";
  } else if (view === "raster" && v) {
    c.textContent = rasterCaption(v);
  } else if (view === "tiles" && v) {   // the history across runs (app.js addTile): this run's tiles counted, the newest drawn
    const list = [...v.values()];
    c.textContent = `${tileCount(v, S.header && S.header.tally)}; the newest ${list.length} drawn, oldest first. ` +
      `Latest: ${list[list.length - 1].label}.`;
    rateLine(p, c, v.rate);
  } else if (CHARTS.includes(view) && v) {      // the panel's own words, what its axes are, and a legend of its named lines
    const named = [...new Map((v.lines || []).filter((l) => l.label).map((l) => [l.label, l])).entries()];
    const says = (((S.header || {}).panels || {})[`${block}/${view}`] || ["", ""])[1];
    const axes = [v.y.label && `up: ${v.y.label}`, v.x.label && `across: ${v.x.label}`].filter(Boolean).join(", ");
    c.innerHTML = htmlText([says, axes && `${axes[0].toUpperCase()}${axes.slice(1)}.`].filter(Boolean).join(" ")) + " " +
      named.map(([k, l]) => `<span class="nowrap"><i class="key" data-c="${Plots.COLORS()[(l.tone || 0) % Plots.COLORS().length]}"${l.dash ? " data-dash" : ""}></i>${htmlText(k)}</span>`).join(" ") +
      (Array.isArray(v.legend) ? v.legend : []).filter((k) => Array.isArray(k) && /^#[0-9a-f]{6}$/i.test(k[1]))     // the picture's own colours, in words
        .map(([k, colour]) => ` <span class="nowrap"><i class="key" data-c="${colour}"></i>${htmlText(k)}</span>`).join("");
    for (const i of c.querySelectorAll("i.key[data-c]")) i.style.background = "dash" in i.dataset ? `linear-gradient(90deg, ${i.dataset.c} 38%, transparent 38% 62%, ${i.dataset.c} 62%)` : i.dataset.c;
  } else if (view === "estimates" && blk(block).notes) {   // a profile's own wording, by its latest message, else none
    const own = (S.header && S.header.panels) || {};
    c.textContent = blk(block).notes.estimates || (own[`${block}/estimates`] || PANELS.estimates || [])[1] || "";
  } else if (view === "bytes" && v) {
    const where = v.first_diff == null ? "" : `; first differing byte ${v.first_diff}`;
    c.textContent = v.rows.length > 1
      ? `Packet ${v.packet}: sent and decoded bytes from offset ${v.offset} of ${v.n_bytes}${where}.`
      : `Payload of packet ${v.packet}: the first ${v.rows[0].length} of ${v.n_bytes} bytes.`;
  } else if (view === "waterfall") {
    const rows = knob("wf_averaging") || 1, avg = rows > 1 ? `, each row the average of ${rows}` : "";
    c.textContent = `${block === "channel" ? "Channel output, n" : "N"}ewest row at the bottom, rolling up${avg}; MATLAB's default colormap (${MATLAB.figure.colormap}), yellow is stronger (${knob("nfft") || 64}-point FFT).`;
  } else if (view === "persistence" && v) {
    c.textContent = `Persistence spectrum as MATLAB's pspectrum draws it: each short-time spectrum a trace; the share of the ${v.spectra || 0} spectra since the settings last changed passing each power level (dB, up) in each bin; yellow is more often, faint rarely, white never.`;
  } else if (view === "constellation" && v) {
    c.textContent = v.symbols === 0
      ? "No equalised data tones since the settings last changed: no packet has decoded as far as its data symbols."
      : v.grid
      ? `The ${v.symbols || 0} equalised data tones since the settings last changed, as a 2-D histogram; yellow is most often, faint rarely, white never.`
      : v.symbols != null
        ? `The ${v.symbols} equalised data tones since the settings last changed, every one drawn; a 2-D histogram once there are more than the point view can show.`
        : v.label || Words.say("Equalised data tones of the latest packet.");
    const from = (((S.header || {}).drawn_from || {})[block] || {})[view];      // what a model's plot beside another receiver was computed from
    if (from) c.textContent = `${from} ${c.textContent}`;
  } else if (view === "media" && v) {
    c.textContent = Media.caption(v);
  } else if (!v && (ACCUMULATED.includes(view) || DRAWN.includes(view))) {
    c.textContent = Words.say(S.cleared ? "Cleared: the settings changed; filling again from the new settings' first packet."
      : "Waiting for the first packet of this stream.");      // a new or returned link: no setting changed
  }
}

function drawPanel(block, view) {     // the page's panel and, when it is open, its large view (zoom.js)
  const v = blk(block).views[view];
  document.querySelectorAll(`.panel[data-block="${block}"][data-view="${view}"]`).forEach((p) => {
    if (view === "bytes") Plots.hex(p.querySelector(".hex"), v, "sent");
    else if (view === "estimates") Plots.estimates(p.querySelector(".est"), v);
    else if (view === "media") Media.draw(p.querySelector("canvas"), v, () => drawPanel(block, view));
    else if (view !== "packets") plot(p.querySelector("canvas"), block, view, false);
    caption(p, block, view);
  });
}

function draw() {
  framePending = false;
  if (document.hidden) return;   // a hidden tab draws nothing; what is dirty waits for it to be shown (presence.js)
  const keys = [...dirty];
  dirty = new Set();
  for (const key of keys) {
    const [block, view] = key.split("/");
    if (view === miniView(block)) {
      const c = Graph.mini(block);
      glance(block);
      if (c && !c.hidden) plot(c, block, view, true);
    }
    if (S.sel === block || document.querySelector(`.zoom-view[data-block="${block}"]`)) drawPanel(block, view);
  }
}

// app.js asks for a frame per message; collapse them to one draw per frame.
const rawRAF = window.requestAnimationFrame.bind(window);
window.requestAnimationFrame = (fn) => {
  if (fn !== draw) return rawRAF(fn);
  if (framePending) return 0;
  framePending = true;
  return rawRAF(draw);
};

function redrawAll() {
  for (const [name, b] of Object.entries(S.blocks)) {
    const mv = miniView(name);
    if (mv) dirty.add(name + "/" + mv);
    b.order.forEach((v) => dirty.add(name + "/" + v));
  }
  requestAnimationFrame(draw);
}

Zoom.onChange((block, view) => { dirty.add(block + "/" + view); requestAnimationFrame(draw); });

let resizeTimer = 0;
window.addEventListener("resize", () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => { Graph.edges(); redrawAll(); }, 120);
});

$("#play").addEventListener("click", (e) => {
  const pause = e.currentTarget.getAttribute("aria-pressed") !== "true";  // pressed = paused
  e.currentTarget.setAttribute("aria-pressed", String(pause));
  e.currentTarget.textContent = pause ? "Play" : "Pause";
  send({ cmd: pause ? "pause" : "play" });
  showStream();
});
$("#speed").addEventListener("change", (e) => { S.sped = S.paced = true; send({ cmd: "rate", value: Number(e.target.value) }); });
$("#backend").addEventListener("change", (e) => setKnob("rx", "backend", e.target.value));

// after the last script: a first message handled before inside.js was there threw (slow line, busy machine)
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => connect(null)); else connect(null);
// the large envelope's field-exact zoom steps: every field of the model's table, the view exactly that field's samples;
// one the message carries per sample (its ``fine`` span) or of at most Fine.CAP samples (a slice) is drawn sample by
// sample, a longer one as its band until a deeper zoom (wheel, double-click) asks for its samples
Zoom.onSteps((block, view) => {
  const v = view === "envelope" && blk(block).views.envelope;
  if (!v) return [];
  const n = envelopeSamples(v).n;
  return v.fields.filter((f) => f.end > f.start && f.end <= n)
    .map((f) => ({ name: f.name, x0: f.start / (n - 1), x1: (f.end - 1) / (n - 1), samples: n }));
});
