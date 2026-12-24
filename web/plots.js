// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 AlgoSilicon Ltd
// Radio Lab plots: canvas 2D drawing of every view (line, waterfall, constellation, envelope with fields,
// packet grid) and the HTML views (bytes as hex, receiver estimates). Pure drawing: no state, no socket.
// Colours are MATLAB's own (matlab_colors.js, read from MATLAB by the harness): the signal plots wear its figure style
// (white axes, its axis colour and grid alpha, its line colour order), the waterfall its default colormap (parula, as
// spectrogram draws), the constellation comm.ConstellationDiagram's axes limits.
"use strict";

const Plots = (() => {
  // -- the one number formatter of the page: a value a visitor reads. A missing or non-finite number reads "—",
  // with the reason when the caller knows one; never "NaN". num: d decimals; sig: p significant digits, trailing 0s off.
  const finite = (v) => (v == null || v === "" || typeof v === "boolean" ? NaN : Number(v));
  const absent = (why) => "—" + (why ? ` (${why})` : "");
  const unitOf = (t, unit) => (unit ? `${t} ${unit}` : t);
  function num(v, d, unit, why) { const n = finite(v); return Number.isFinite(n) ? unitOf(n.toFixed(d), unit) : absent(why); }
  function sig(v, p, unit, why) { const n = finite(v); return Number.isFinite(n) ? unitOf(String(+n.toPrecision(p)), unit) : absent(why); }
  // qty: a quantity by its unit (review 2026-12-18): a count whole, its noun plural but for 1; Hz to 0.1 Hz below 1 kHz;
  // a bare integer as it is; anything else to 4 significant digits
  const COUNT_NOUNS = { sample: "sample", samples: "sample", symbol: "symbol", symbols: "symbol", packet: "packet",
    packets: "packet", bit: "bit", bits: "bit", byte: "byte", bytes: "byte" };
  // ``d``: an absolute resolution (decimals) the caller fixes, so that numbers read side by side agree (``row``)
  function qty(v, unit, why, d) {
    const n = finite(v), u = unit || "";
    if (!Number.isFinite(n)) return absent(why);
    if (u in COUNT_NOUNS) { const k = Math.round(n); return `${k} ${COUNT_NOUNS[u]}${Math.abs(k) === 1 ? "" : "s"}`; }
    if (Number.isInteger(d)) return unitOf(String(+n.toFixed(d)), u);
    if (u === "Hz" && Math.abs(n) < 1000) return unitOf(String(+n.toFixed(1)), u);
    if (!u && Number.isInteger(n)) return String(n);
    return unitOf(String(+n.toPrecision(4)), u);
  }
  // row: [value, reference, difference] of one row at ONE absolute resolution, chosen from the difference's magnitude
  // (a count whole; Hz to 0.1 Hz below 1 kHz, else 1 Hz; else 4 significant digits of the difference), the
  // difference that of the two numbers as shown, so value - reference reads as the difference on the page
  function row(v, ref, unit) {
    const a = finite(v), b = finite(ref), u = unit || "", diff = Math.abs(a - b);
    if (!Number.isFinite(diff)) return [qty(v, u), qty(ref, u), qty(null, u)];
    const d = u in COUNT_NOUNS ? 0 : u === "Hz" ? (diff < 1000 ? 1 : 0)
      : diff === 0 ? (Number.isInteger(a) ? 0 : undefined) : Math.max(0, 3 - Math.floor(Math.log10(diff)));
    if (d === undefined) return [qty(a, u), qty(b, u), qty(0, u)];
    const at = (x) => +x.toFixed(d);
    return [qty(a, u, "", d), qty(b, u, "", d), qty(+(at(a) - at(b)).toFixed(d), u, "", d)];
  }
  // -- end of the number formatter
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const FIG = MATLAB.figure;
  const COLORS = () => MATLAB.plot.order;
  // A colour's name from its hue (and grey for an unsaturated one): a caption names a line by the colour it is drawn
  // in, read from the palette, never typed in (review 2026-12-19: "Q (pink)" was drawn orange).
  const HUES = [[15, "red"], [40, "orange"], [70, "yellow"], [160, "green"], [200, "cyan"], [255, "blue"], [290, "purple"],
    [335, "magenta"], [361, "red"]];
  function colorName(hex) {
    const n = parseInt(String(hex).replace("#", ""), 16), [r, g, b] = [16, 8, 0].map((s) => ((n >> s) & 255) / 255);
    const mx = Math.max(r, g, b), d = mx - Math.min(r, g, b);
    if (d < 0.1) return mx > 0.85 ? "white" : mx < 0.15 ? "black" : "grey";
    const h = ((mx === r ? ((g - b) / d) % 6 : mx === g ? (b - r) / d + 2 : (r - g) / d + 4) * 60 + 360) % 360;
    return HUES.find(([t]) => h < t)[1];
  }
  const FIELD_TINTS = MATLAB.plot.order.map((c) => c + "26");          // the plot colour order, translucent
  const root = document.documentElement.style;                          // the same colours for the SVG mini-plots
  [["--plot-bg", FIG.background], ["--plot-axes", FIG.axes], ["--plot-ink", FIG.axis],
   ["--trace-1", MATLAB.plot.order[0]], ["--trace-2", MATLAB.plot.order[1]]].forEach(([k, v]) => root.setProperty(k, v));

  // a MATLAB axes: the figure around it, the white axes area and its box in the axis colour
  function frame(ctx, w, h, x, y, pw, ph) {
    ctx.fillStyle = FIG.background; ctx.fillRect(0, 0, w, h);
    ctx.fillStyle = FIG.axes; ctx.fillRect(x, y, pw, ph);
    ctx.save(); ctx.strokeStyle = FIG.axis; ctx.lineWidth = 0.6; ctx.strokeRect(x + 0.5, y + 0.5, pw - 1, ph - 1);
    ctx.restore();
  }
  function gridLine(ctx, x0, y0, x1, y1) {   // the grid at MATLAB's grid alpha
    ctx.save(); ctx.strokeStyle = FIG.axis; ctx.globalAlpha = MATLAB.plot.gridAlpha;
    ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(x0, y0); ctx.lineTo(x1, y1); ctx.stroke(); ctx.restore();
  }

  function fit(canvas) {
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    ctx.font = "11px system-ui, sans-serif";
    return [ctx, w, h];
  }

  // Every canvas drawn through keep() remembers how it was last drawn (canvas._redraw: the outermost call, so a
  // drawer's inner fit is not what is kept), and one ResizeObserver draws it again, at the next frame, whenever its
  // backing store is no longer round(client size x devicePixelRatio): a canvas drawn detached, or while its panel was
  // still tiny, is drawn again at its real size instead of being stretched by the browser.
  const stale = (c) => { const d = window.devicePixelRatio || 1;
    return c.width !== Math.round(c.clientWidth * d) || c.height !== Math.round(c.clientHeight * d); };
  const due = new Set();
  const refit = () => { const cs = [...due]; due.clear(); cs.forEach((c) => { if (c.isConnected && c._redraw && stale(c)) c._redraw(); }); };
  const soon = (cs) => { if (!due.size) requestAnimationFrame(refit); cs.forEach((c) => due.add(c)); };
  const watch = typeof ResizeObserver === "function" ? new ResizeObserver((es) => soon(es.map((e) => e.target))) : null;
  (function dprWatch() {   // a devicePixelRatio change (zoom, another screen) resizes no element: check every kept canvas
    const q = typeof matchMedia === "function" && matchMedia(`(resolution: ${window.devicePixelRatio || 1}dppx)`);
    if (q && q.addEventListener) q.addEventListener("change", () => { soon([...document.querySelectorAll("canvas")]); dprWatch(); }, { once: true });
  })();
  let depth = 0;
  function keep(fn) {
    const kept = function (canvas, ...rest) {
      if (depth === 0 && typeof HTMLCanvasElement === "function" && canvas instanceof HTMLCanvasElement) {
        if (!canvas._redraw && watch) watch.observe(canvas);
        canvas._redraw = () => kept(canvas, ...rest);
      }
      depth++;
      try { return fn.call(this, canvas, ...rest); } finally { depth--; }
    };
    return kept;
  }

  function range(arrays) {
    let lo = Infinity, hi = -Infinity;
    for (const a of arrays) for (const v of a) if (Number.isFinite(v)) { lo = Math.min(lo, v); hi = Math.max(hi, v); }
    if (!(hi > lo)) { lo = (lo === Infinity ? 0 : lo) - 1; hi = lo + 2; }
    return [lo, hi];
  }

  // The zoom window (zoom.js): fractions of the full extent shown, {x0, x1, y0, y1} in [0, 1], y0 the bottom.
  const FULL = { x0: 0, x1: 1, y0: 0, y1: 1 };
  const zoomed = (v) => v.x0 > 0 || v.x1 < 1 || v.y0 > 0 || v.y1 < 1;
  const part = (lo, hi, f) => lo + (hi - lo) * f;          // the value at fraction f of [lo, hi]

  // The one rounded-tick routine of every axis (visitor review 3, finding 4: ticks such as 0/1847/3694, 0.81/1.62/
  // 2.43/3.24 or 0.021..0.151 read as noise): a step of 1, 2 or 5 x 10^k with at most ``most`` ticks over [lo, hi],
  // the decimals that step needs, and the tick values. ``widen`` rounds the ends out to the step (a y axis whose ends
  // are ticks) and starts a non-negative range at 0. null for a degenerate range.
  // A widened end past a nice one by no more than NICE_SLACK of the range (under a line's width at any panel height)
  // keeps the nice end: a peak of 1.001 reads on 0..1, never on 0..1.5 with the trace in part of the box (review 2 of
  // the sync demo, F2).
  const NICE_SLACK = 0.005;
  function niceTicks(lo, hi, most, widen) {
    if (!(hi > lo) || !Number.isFinite(lo) || !Number.isFinite(hi)) return null;
    if (widen && lo >= 0) lo = 0;
    const e = widen ? NICE_SLACK * (hi - lo) : 0;
    for (let k = Math.floor(Math.log10((hi - lo) / most)); k < 400; k++) {
      for (const m of [1, 2, 5]) {
        const s = m * 10 ** k, j0 = widen ? Math.floor((lo + e) / s + 1e-9) : Math.ceil(lo / s - 1e-9);
        const j1 = widen ? Math.ceil((hi - e) / s - 1e-9) : Math.floor(hi / s + 1e-9);
        if (j1 - j0 + 1 > most) continue;
        const vals = [];
        for (let j = j0; j <= j1; j++) vals.push(j * s);
        return { lo: widen ? j0 * s : lo, hi: widen ? j1 * s : hi, step: s, d: Math.max(0, -Math.floor(Math.log10(s) + 1e-9)), vals };
      }
    }
    return null;
  }
  const tickText = (v, d) => (Math.abs(v) < 0.5 * 10 ** -d ? "0" : num(v, d));

  // The x ticks [{t, f, v}] (f the fraction of the visible width): an array is fixed text spread end to end; an axis
  // {min, max, unit, plus} is ticked by niceTicks inside its visible part, at most ``most`` ticks, the unit on the last.
  function xTicks(axis, view, most = 5) {
    if (Array.isArray(axis)) return axis.map((t, i) => ({ t, f: axis.length > 1 ? i / (axis.length - 1) : 0 }));
    const a = part(axis.min, axis.max, view.x0), b = part(axis.min, axis.max, view.x1);
    const n = niceTicks(Math.min(a, b), Math.max(a, b), most, false);
    if (!n) return [];
    const out = n.vals.map((v) => { const t = tickText(v, n.d); return { t: `${axis.plus && v > 0 && t !== "0" ? "+" : ""}${t}`, f: (v - a) / (b - a), v }; });
    if (out.length && axis.unit) out[out.length - 1].t += " " + axis.unit;
    return out;
  }
  // The x axis's ticks drawn under the plot box: each centred on its place, kept inside the box, and one that would
  // touch the next is left out (the last, which carries the unit, always kept). canvas.xTicks: the ticks drawn.
  function xAxis(ctx, xaxis, view, L, pw, h, given) {
    const ticks = given || xTicks(xaxis, view, Math.max(2, Math.min(5, Math.floor(pw / 64))));
    const fixed = Array.isArray(xaxis), boxes = ticks.map(({ t, f, v }) => {
      const w = ctx.measureText(t).width, x = fixed ? L + pw * f - w * f : Math.min(Math.max(L, L + pw * f - w / 2), L + pw - w);
      return { t, x, w, v };
    });
    const kept = [];
    for (let i = boxes.length - 1; i >= 0; i--) if (!kept.length || boxes[i].x + boxes[i].w + 4 <= kept[0].x) kept.unshift(boxes[i]);
    kept.forEach((k) => ctx.fillText(k.t, k.x, h - 3));
    ctx.canvas.xTicks = kept.map((k) => ({ t: k.t, x: k.x, v: k.v }));
  }
  // a magnitude of 10^4 or more reads with an SI prefix (4G, never 4000000000; review 2 of the sync demo, F5)
  const SI = [[1e12, "T"], [1e9, "G"], [1e6, "M"], [1e3, "k"]];
  // The y ticks [{t, v}] top to bottom over the visible [lo, hi], by niceTicks (the full view's ends are ticks: line
  // widens its range by the same routine), the top one with the axis's unit when one is declared. A tick of an SI
  // axis takes the decimals its step needs in that prefix's unit; a zero tick reads "0", never "0k" (F5).
  function yTicks(lo, hi, unit) {
    const n = niceTicks(lo, hi, 6, false), big = Math.max(Math.abs(lo), Math.abs(hi));
    const [k, pre] = big >= 1e4 ? SI.find(([s]) => big >= s) : [1, ""];
    const d = n ? Math.max(0, -Math.floor(Math.log10(n.step / k) + 1e-9)) : 2;
    const out = (n ? n.vals : [lo, hi]).map((v) => { const t = tickText(v / k, d); return { v, t: t === "0" ? t : t + pre }; }).reverse();
    if (out.length && unit) out[0].t += " " + unit;
    return out;
  }
  // The ticks of an axis with ``log: true`` ([{t, v}] upwards): the powers of ten, with 2 and 5 times them where fewer
  // than three show, thinned to ``most``; a linear axis's ticks where the range is too short for two of those.
  function logTicks(lo, hi, most) {
    const at = (ms) => { const out = []; for (let k = Math.floor(Math.log10(lo)); k <= Math.log10(hi) + 1; k++) for (const m of ms) { const v = m * 10 ** k; if (v >= lo * (1 - 1e-9) && v <= hi * (1 + 1e-9)) out.push(v); } return out; };
    let vals = at([1]);
    if (vals.length < 3) vals = at([1, 2, 5]);
    if (vals.length < 2) { const n = niceTicks(lo, hi, most, false); return n ? n.vals.filter((v) => v > 0).map((v) => ({ v, t: tickText(v, n.d) })) : []; }
    const by = Math.ceil(vals.length / most);
    return vals.filter((_, i) => i % by === 0).map((v) => {
      const [k, pre] = v >= 1e4 ? SI.find(([s]) => v >= s * (1 - 1e-9)) : [1, ""];
      return { v, t: num(v / k, Math.max(0, -Math.floor(Math.log10(v / k) + 1e-9))) + pre };
    });
  }
  // The y ticks' grid lines and labels at their values; canvas.yTicks: the ticks drawn.
  function yAxis(ctx, ticks, lo, hi, L, T, pw, ph, Y = (v) => T + ph * (1 - (v - lo) / (hi - lo))) {
    ctx.fillStyle = FIG.axis;
    for (const { t, v } of ticks) {
      const y = Y(v);
      gridLine(ctx, L, y, L + pw, y);
      ctx.fillText(t, 2, y + 4, L - 6);
    }
    ctx.canvas.yTicks = ticks.map((k) => ({ t: k.t, v: k.v }));
  }
  function clipTo(ctx, x, y, pw, ph) { ctx.save(); ctx.beginPath(); ctx.rect(x, y, pw, ph); ctx.clip(); }
  function badge(ctx, x, y, pw, view) {   // a zoomed plot says by how much; a click on it goes back (zoom.js)
    ctx.canvas.badgeBox = null;
    if (!zoomed(view)) return;
    const k = Math.max(1 / (view.x1 - view.x0), 1 / (view.y1 - view.y0));
    const t = `×${k < 10 ? num(k, 1) : Math.round(k)}  ⟲ reset`;
    ctx.save(); ctx.font = "10px system-ui, sans-serif";
    const tw = ctx.measureText(t).width, bx = x + pw - tw - 8, by = y + 2;
    ctx.fillStyle = "rgba(255,255,255,0.9)"; ctx.fillRect(bx, by, tw + 6, 14);
    ctx.strokeStyle = FIG.axis; ctx.lineWidth = 0.6; ctx.strokeRect(bx + 0.5, by + 0.5, tw + 5, 13);
    ctx.fillStyle = FIG.axis; ctx.fillText(t, bx + 3, by + 11); ctx.restore();
    ctx.canvas.badgeBox = { x: bx, y: by, w: tw + 6, h: 14 };
  }

  // series: [{data, color}], axes false for a mini plot; bands: [{start, end, name}] in sample units; xaxis an
  // axis {min, max, unit, plus} or fixed labels; opt.view the zoom window
  function line(canvas, series, yRange, xaxis, opt = {}) {
    const [ctx, w, h] = fit(canvas);
    const axes = opt.axes !== false, view = opt.view || FULL;
    let [lo0, hi0] = yRange || range(series.map((s) => s.data));
    const marks = opt.marks;   // a threshold line and markers (C3), drawn over the series
    // the threshold and its label inside the range: the top at least threshold x 1.1 (review 2026-12-18)
    if (marks && marks.threshold != null && !yRange) [lo0, hi0] = [Math.min(lo0, marks.threshold),
      Math.max(hi0, marks.threshold + 0.1 * Math.abs(marks.threshold))];
    const nice = yRange ? null : niceTicks(lo0, hi0, 6, true);
    if (nice) [lo0, hi0] = [nice.lo, nice.hi];
    // a stepped 0/1 decision is drawn off the axis frame, so a bit that stays 0 is seen (visitor review 6, finding 1)
    if (!yRange && series.some((s) => s.step)) lo0 -= 0.06 * (hi0 - lo0);
    const lo = part(lo0, hi0, view.y0), hi = part(lo0, hi0, view.y1);
    const ticks = yTicks(lo, hi, opt.yUnit);
    const L = axes ? opt.leftGutter ?? Math.max(40, 6 + Math.max(...ticks.map((t) => ctx.measureText(t.t).width))) : 2;
    const B = axes ? 16 : 2, T = opt.bands && axes ? 18 : (axes ? 6 : 2);
    const pw = w - L - (axes ? 6 : 2), ph = h - B - T;
    canvas.plotBox = { L, T, pw, ph };
    canvas.yTicks = ticks.map((k) => ({ t: k.t, v: k.v }));   // the y labels top to bottom, as drawn (a check reads them)
    const span = opt.span || Math.max(1, ...series.map((s) => s.data.length - 1));
    const i0 = view.x0 * span, i1 = view.x1 * span;
    const X = (i) => L + (pw * (i - i0)) / (i1 - i0), Y = (v) => T + ph * (1 - (v - lo) / (hi - lo));
    frame(ctx, w, h, L, T, pw, ph);
    (opt.bands || []).forEach((b, k) => {
      const x0 = Math.max(L, X(b.start / opt.step)), x1 = Math.min(L + pw, X(b.end / opt.step));
      if (x1 <= x0) return;
      ctx.fillStyle = FIELD_TINTS[k % FIELD_TINTS.length]; ctx.fillRect(x0, T, x1 - x0, ph);
      if (X(b.start / opt.step) >= L) gridLine(ctx, x0, T, x0, T + ph);
      if (!axes) return;
      ctx.fillStyle = FIG.axis;
      const tw = ctx.measureText(b.name).width, lvl = k % 2;
      if (tw < x1 - x0 + 8) ctx.fillText(b.name, Math.max(L, (x0 + x1 - tw) / 2), lvl ? T - 2 : 11 - 2);
    });
    canvas.spans = shade(ctx, opt.spans, X, L, T, pw, ph, axes);
    if (axes) {
      yAxis(ctx, ticks, lo, hi, L, T, pw, ph);
      ctx.fillStyle = FIG.axis;
      xAxis(ctx, xaxis, view, L, pw, h);
    }
    clipTo(ctx, L, T, pw, ph);
    const first = Math.max(0, Math.floor(i0) - 1), last = Math.ceil(i1) + 1;
    if (opt.fill && series.length === 2) {   // a band: the region between series 0 (minimum) and 1 (maximum)
      const [a, b] = series, end = Math.min(a.data.length - 1, b.data.length - 1, last);
      ctx.beginPath();
      for (let i = first; i <= end; i++) ctx.lineTo(X(i), Y(b.data[i]));
      for (let i = end; i >= first; i--) ctx.lineTo(X(i), Y(a.data[i]));
      ctx.closePath(); ctx.globalAlpha = 0.35; ctx.fillStyle = a.color; ctx.fill(); ctx.globalAlpha = 1;
    }
    for (const s of series) {
      ctx.strokeStyle = s.color; ctx.lineWidth = s.width || (axes ? 1.6 : 1.2); ctx.beginPath();
      const end = Math.min(s.data.length - 1, last);
      let pen = false;   // a non-finite sample (NaN: the series is absent there) lifts the pen: a gap, never a 0
      for (let i = first; i <= end; i++) {
        if (!Number.isFinite(s.data[i])) { pen = false; continue; }
        if (!pen) ctx.moveTo(X(i), Y(s.data[i]));
        else { if (s.step) ctx.lineTo(X(i), Y(s.data[i - 1])); ctx.lineTo(X(i), Y(s.data[i])); }
        pen = true;
      }
      ctx.stroke();
    }
    canvas.marks = marks ? annotate(ctx, marks, X, Y, L, T, pw, ph, axes) : null;
    ctx.restore();
    badge(ctx, L, T, pw, view);
  }

  // Shaded regions [{from, to, label}] in the drawn index (a span where the series has no meaning, e.g. a window past
  // the signal's end): a hatched grey under the series, never hiding it, its label inside at the top when it fits.
  // Returns where each was drawn, in CSS pixels (a span outside the view: none).
  function shade(ctx, spans, X, L, T, pw, ph, axes) {
    const drawn = [];
    for (const s of spans || []) {
      const x0 = Math.max(L, X(s.from)), x1 = Math.min(L + pw, X(s.to));
      if (!(x1 > x0)) continue;
      ctx.save(); ctx.beginPath(); ctx.rect(x0, T, x1 - x0, ph); ctx.clip();
      ctx.fillStyle = FIG.axis + "14"; ctx.fillRect(x0, T, x1 - x0, ph);
      ctx.strokeStyle = FIG.axis + "33"; ctx.lineWidth = 1; ctx.beginPath();
      for (let x = x0 - ph; x < x1; x += 7) { ctx.moveTo(x, T + ph); ctx.lineTo(x + ph, T); }
      ctx.stroke(); ctx.restore();
      gridLine(ctx, x0, T, x0, T + ph);
      const tw = s.label ? ctx.measureText(s.label).width : 0, shown = axes && tw && tw + 6 < x1 - x0;
      if (shown) { ctx.fillStyle = FIG.axis; ctx.fillText(s.label, x1 - tw - 3, T + ph - 4); }
      drawn.push({ x0, x1, label: s.label || "", labelled: !!shown });
    }
    return drawn;
  }

  // A threshold (a dashed horizontal line labelled with its value) and markers (a vertical line each, in the plot
  // colour order: the design's first, the referee's second, labelled); returns where each was drawn, in CSS pixels.
  function annotate(ctx, marks, X, Y, L, T, pw, ph, axes) {
    const drawn = { threshold: null, markers: [] }, colors = COLORS();
    ctx.save(); ctx.lineWidth = 1.2; ctx.setLineDash([5, 3]);
    if (marks.threshold != null) {
      const y = Y(marks.threshold), label = `threshold ${marks.threshold}`;
      ctx.strokeStyle = FIG.axis; ctx.beginPath(); ctx.moveTo(L, y); ctx.lineTo(L + pw, y); ctx.stroke();
      // its label at the left end, above the line, on a box of the plot's colour: the trace and a decision bit near
      // the right edge never draw over it (the second review of 2026-12-18)
      const tx = L + 4, tw = ctx.measureText(label).width;
      if (axes) {
        ctx.fillStyle = FIG.axes; ctx.fillRect(tx - 2, y - 13, tw + 4, 12);
        ctx.fillStyle = FIG.axis; ctx.fillText(label, tx, y - 3);
      }
      drawn.threshold = { y, label, x: tx, w: tw, box: axes ? String(FIG.axes) : null };
    }
    // a label's line height from the font drawn (a phone's font is larger than 11 px); each label takes the first
    // line where it overlaps no label already placed, so labels close together are staggered, never drawn over
    const lh = Number((/(\d+(?:\.\d+)?)px/.exec(ctx.font) || [0, 10])[1]) + 2, placed = [];
    (marks.markers || []).forEach((k, n) => {
      // a marker on the frame's edge (the window's first or last sample) is drawn 1 px inside it, where it shows
      const x0 = X(k.i);
      if (x0 < L - 0.5 || x0 > L + pw + 0.5) return;      // outside the visible range: neither its line nor its label
      const x = x0 >= L - 0.5 && x0 < L + 1 ? L + 1 : x0 <= L + pw + 0.5 && x0 > L + pw - 1 ? L + pw - 1 : x0;
      const kind = marks.markers.findIndex((o) => o.label === k.label);   // markers of one name share a colour
      ctx.strokeStyle = colors[kind % colors.length]; ctx.beginPath(); ctx.moveTo(x, T); ctx.lineTo(x, T + ph); ctx.stroke();
      // a label wider than the plot (a phone's) reads as its marker's name and sample ("trigger 401": the words up to
      // its first ':' or ';'), the sentence left to the caption; only a name still too wide is cut, so no label is
      // wider than its plot and none ends mid-sentence (visitor review 7, finding 2)
      const fits = (t) => ctx.measureText(t).width <= pw - 2, head = String(k.label).split(/[:;]/)[0].trim();
      let text = [k.label, k.at != null && `${head} ${k.at}`, head].filter(Boolean).find(fits) || head;
      while (text.length > 1 && !fits(text)) text = text.slice(0, -2) + "\u2026";
      const w = ctx.measureText(text).width, lx = Math.max(L + 1, Math.min(x + 3, L + pw - w));
      let line = 0;
      while (placed.some((q) => q.line === line && lx < q.lx + q.w + 4 && q.lx < lx + w + 4)) line++;
      placed.push({ line, lx, w });
      const ly = T + lh + lh * line;
      if (axes) {      // on a box of the plot's colour, as the threshold's: a dense trace never runs through the letters
        ctx.fillStyle = FIG.axes; ctx.fillRect(lx - 1, ly - lh + 3, w + 2, lh);
        const c = /^#(..)(..)(..)$/.exec(ctx.strokeStyle) || [0, 0, 0, 0], v = (i) => parseInt(c[i], 16);
        const pale = 0.3 * v(1) + 0.59 * v(2) + 0.11 * v(3) > 140;        // MATLAB's yellow, too pale for letters
        ctx.fillStyle = pale ? FIG.axis : ctx.strokeStyle; ctx.fillText(text, lx, ly);
      }
      drawn.markers.push({ x, label: k.label, shown: text, lx, ly, w, h: lh });
    });
    ctx.restore();
    return drawn;
  }

  function heat(t) {  // MATLAB's default colormap (the one spectrogram draws with), interpolated
    const map = MATLAB.colormaps[FIG.colormap] || MATLAB.colormaps.parula;
    const x = Math.min(1, Math.max(0, t)) * (map.length - 1), i = Math.min(map.length - 2, Math.floor(x)), f = x - i;
    const rgb = (c) => [1, 3, 5].map((k) => parseInt(c.slice(k, k + 2), 16));
    const [a, b] = [rgb(map[i]), rgb(map[i + 1])];
    return a.map((c, k) => Math.round(c + (b[k] - c) * f));
  }
  const PARULA = (t) => {   // MATLAB's default colormap, for data that is not a spectrum (byte values)
    const map = MATLAB.colormaps.parula, i = Math.round(Math.min(1, Math.max(0, t)) * (map.length - 1));
    return map[i];
  };

  // rows[0] is the newest; up: it is drawn at the bottom and the history rolls up, else at the top (a table)
  const SILENT_DB = -190;   // compute.SILENT_DB: the -200 dB floor of an all-zero slice, plus 10 dB

  function waterfall(canvas, rows, depth, up = false, view = FULL) {
    const [ctx, w, h] = fit(canvas);
    frame(ctx, w, h, 0, 0, w, h);
    canvas.plotBox = { L: 0, T: 0, pw: w, ph: h };
    if (!rows.length) return;
    // a silent row (zero samples: every bin under SILENT_DB, compute.SILENT_DB) is left white and kept out of the
    // colour range, else a gap's -200 dB floor would flatten every real row to one colour
    const nfft = rows[0].length, n = Math.max(depth, 1);
    const shown = rows.slice(0, n), live = shown.filter((row) => row.some((v) => v > SILENT_DB));
    if (!live.length) return;
    const [lo, hi] = range(live);
    const img = new ImageData(nfft, n);
    shown.forEach((row, r) => {
      if (!row.some((v) => v > SILENT_DB)) return;
      row.forEach((v, c) => {
        const [R, G, B] = heat((v - lo) / (hi - lo)), o = ((up ? n - 1 - r : r) * nfft + c) * 4;
        img.data[o] = R; img.data[o + 1] = G; img.data[o + 2] = B; img.data[o + 3] = 255;
      });
    });
    const off = document.createElement("canvas");
    off.width = nfft; off.height = n;
    off.getContext("2d").putImageData(img, 0, 0);
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(off, view.x0 * nfft, (1 - view.y1) * n, (view.x1 - view.x0) * nfft, (view.y1 - view.y0) * n, 0, 0, w, h);
    badge(ctx, 0, 0, w, view);
  }

  // The I/Q square of the constellation views: comm.ConstellationDiagram's axes limits (+-A) at full view, the zoom
  // window's part of it otherwise; toPx maps an (I, Q) value to the canvas. A large canvas (the inspector, 160 px or
  // more) keeps a margin left and below for the I and Q ticks (iqAxes); a glance spans the whole square.
  function iqSquare(canvas, w, h, view, extent) {   // extent: the message's own limit, where its points pass MATLAB's
    const A = Math.max(MATLAB.constellation.axesLimits[1], extent || 0), ticks = Math.min(w, h) >= 160, L = ticks ? 34 : 0, B = ticks ? 16 : 0;
    const side = Math.min(w - L, h - B), bx = L + (w - L - side) / 2, by = (h - B - side) / 2;
    const ix0 = part(-A, A, view.x0), ix1 = part(-A, A, view.x1), qy0 = part(-A, A, view.y0), qy1 = part(-A, A, view.y1);
    canvas.plotBox = { L: bx, T: by, pw: side, ph: side };
    return { bx, by, side, ticks, ix0, ix1, qy0, qy1,
      toPx: (i, q) => [bx + ((i - ix0) / (ix1 - ix0)) * side, by + ((qy1 - q) / (qy1 - qy0)) * side] };
  }
  // The I = 0 and Q = 0 lines, where they are in view; on a large square the I ticks below and the Q ticks left, by
  // the one tick routine (niceTicks) over the visible part, each with its grid line (canvas.xTicks, canvas.yTicks).
  function iqAxes(ctx, sq) {
    const [x, y] = sq.toPx(0, 0);
    if (x >= sq.bx && x <= sq.bx + sq.side) gridLine(ctx, x, sq.by, x, sq.by + sq.side);
    if (y >= sq.by && y <= sq.by + sq.side) gridLine(ctx, sq.bx, y, sq.bx + sq.side, y);
    if (!sq.ticks) return;
    const ti = niceTicks(sq.ix0, sq.ix1, 5, false), tq = niceTicks(sq.qy0, sq.qy1, 5, false);
    ctx.save(); ctx.fillStyle = FIG.axis; ctx.font = "10px system-ui, sans-serif";
    const xt = (ti ? ti.vals : []).map((v) => ({ v, t: tickText(v, ti.d) }));
    const yt = (tq ? tq.vals : []).map((v) => ({ v, t: tickText(v, tq.d) }));
    for (const k of xt) {
      const [px] = sq.toPx(k.v, 0), tw = ctx.measureText(k.t).width;
      gridLine(ctx, px, sq.by, px, sq.by + sq.side);
      ctx.fillText(k.t, Math.min(Math.max(sq.bx, px - tw / 2), sq.bx + sq.side - tw), sq.by + sq.side + 12);
    }
    for (const k of yt) {
      const [, py] = sq.toPx(0, k.v);
      gridLine(ctx, sq.bx, py, sq.bx + sq.side, py);
      ctx.fillText(k.t, 2, Math.min(Math.max(sq.by + 8, py + 4), sq.by + sq.side), sq.bx - 6);
    }
    ctx.restore();
    ctx.canvas.xTicks = xt; ctx.canvas.yTicks = yt.slice().reverse();
  }
  // The reference constellation the tones sit on (comm.ConstellationDiagram's reference points): of the unit-power
  // BPSK, QPSK and square 16/64/256-QAM, the lowest order whose nearest point lies, on the weighted RMS, within a
  // quarter of its spacing of every [I, Q, weight] given; null when none does (a noisy cloud names no reference).
  function iqReference(pts) {
    let W = 0;
    for (const p of pts) W += p[2];
    if (!W) return null;
    const square = (m) => { const k = Math.sqrt(m), s = Math.sqrt((2 * (m - 1)) / 3), a = [];
      for (let i = 0; i < k; i++) for (let j = 0; j < k; j++) a.push([(2 * i - k + 1) / s, (2 * j - k + 1) / s]);
      return { pts: a, d: 2 / s }; };
    const sets = [{ pts: [[-1, 0], [1, 0]], d: 2 }, square(4), square(16), square(64), square(256)];
    for (const ref of sets) {
      let e = 0;
      for (const [i, q, w] of pts) {
        let best = Infinity;
        for (const [a, b] of ref.pts) best = Math.min(best, (i - a) ** 2 + (q - b) ** 2);
        e += w * best;
      }
      if (Math.sqrt(e / W) <= ref.d / 4) return ref.pts;
    }
    return null;
  }
  function iqMarks(ctx, sq, ref) {   // the reference points, MATLAB's referenceMarker (+) in its referenceColor
    if (!ref) return;
    const r = sq.side >= 160 ? 5 : 3;
    ctx.save(); ctx.strokeStyle = MATLAB.constellation.referenceColor; ctx.lineWidth = 1; ctx.beginPath();
    for (const [i, q] of ref) {
      const [x, y] = sq.toPx(i, q);
      ctx.moveTo(x - r, y); ctx.lineTo(x + r, y); ctx.moveTo(x, y - r); ctx.lineTo(x, y + r);
    }
    ctx.stroke(); ctx.restore();
    ctx.canvas.reference = ref.length;
  }

  function constellation(canvas, p, view = FULL) {   // comm.ConstellationDiagram's axes limits, the first line colour
    const [ctx, w, h] = fit(canvas);
    frame(ctx, w, h, 0, 0, w, h);
    const sq = iqSquare(canvas, w, h, view, p && p.extent);
    iqAxes(ctx, sq);
    canvas.reference = 0;
    if (!p) return;
    // a visible point at any size: 2 px on a glance at the least, larger the fewer the points (visitor review 4). The
    // count is of the places the points fall (cells of 1/64 of the square), not of the points: a training field's
    // tones (two clusters of 104 points) sized by 104 drew as two 2-px dots on a glance.
    const cells = new Set();
    for (let i = 0; i + 1 < p.length; i += 2) {
      const [x, y] = sq.toPx(p[i], p[i + 1]);
      cells.add(`${Math.round((x - sq.bx) * 64 / sq.side)},${Math.round((y - sq.by) * 64 / sq.side)}`);
    }
    const n = Math.max(1, cells.size), glance = sq.side < 160;   // a glance (~60 px): up to 1/20 of its side, 3 px at least
    const r = Math.max(glance ? 1.5 : 1.5 * Math.min(3, Math.sqrt(1 / (view.x1 - view.x0))),
      Math.min(sq.side / (8 * Math.sqrt(n)), sq.side / (glance ? 20 : 32)));
    clipTo(ctx, sq.bx, sq.by, sq.side, sq.side);
    ctx.fillStyle = MATLAB.plot.order[0]; ctx.globalAlpha = 0.6;
    const pts = [];
    for (let i = 0; i + 1 < p.length; i += 2) {
      const [x, y] = sq.toPx(p[i], p[i + 1]);
      ctx.fillRect(x - r, y - r, 2 * r, 2 * r);
      pts.push([p[i], p[i + 1], 1]);
    }
    ctx.globalAlpha = 1;
    iqMarks(ctx, sq, iqReference(pts));
    ctx.restore();
    badge(ctx, sq.bx, sq.by, sq.side, view);
  }

  // A cell map drawn into the axes box: values[r][c] (row 0 at the top), 0 left as the white axes, the rest by
  // MATLAB's default colormap on the square root of the share of the largest value; a rarely hit cell is drawn
  // faint (its opacity rises with the same root), so stray hits never read as boldly as the dense core.
  function cells(ctx, rows, cols, value, x, y, pw, ph, view = FULL, smooth = false) {
    // a grid finer than the pixels it lands on is binned first, k x k cells summed into one: drawn unsmoothed, a
    // down-scale drops whole cells, and RX-PHY's 16-point constellation (128 x 128 cells on a 60 px glance) drew as
    // an empty square with its crosshair (visitor review 3). The source window is then counted in binned cells.
    const dpr = (typeof window !== "undefined" && window.devicePixelRatio) || 1;
    const k = smooth ? 1 : Math.max(1, Math.ceil(Math.max(((view.x1 - view.x0) * cols) / (pw * dpr),
      ((view.y1 - view.y0) * rows) / (ph * dpr)) - 1e-9));
    const sx = (view.x0 * cols) / k, sy = ((1 - view.y1) * rows) / k, sw = ((view.x1 - view.x0) * cols) / k, sh = ((view.y1 - view.y0) * rows) / k;
    if (k > 1) {
      const R = Math.ceil(rows / k), C = Math.ceil(cols / k), sum = new Float64Array(R * C);
      for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) { const v = value(r, c); if (v) sum[Math.floor(r / k) * C + Math.floor(c / k)] += v; }
      [rows, cols, value] = [R, C, (r, c) => sum[r * C + c]];
    }
    let top = 0;
    for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) top = Math.max(top, value(r, c));
    if (!top) return;
    const img = new ImageData(cols, rows);
    for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) {
      const v = value(r, c), o = (r * cols + c) * 4;
      if (!v) continue;
      const t = Math.sqrt(v / top), [R, G, B] = heat(t);
      img.data[o] = R; img.data[o + 1] = G; img.data[o + 2] = B; img.data[o + 3] = Math.round(255 * (0.25 + 0.75 * t));
    }
    const off = document.createElement("canvas");
    off.width = cols; off.height = rows;
    off.getContext("2d").putImageData(img, 0, 0);
    ctx.imageSmoothingEnabled = smooth;
    ctx.drawImage(off, sx, sy, sw, sh, x, y, pw, ph);
  }

  // MATLAB's persistence spectrum (pspectrum 'persistence'): v = {data: levels x nfft percentages, row 0 the lowest
  // level, lo, hi (dB)}; frequency across, power up.
  function persistence(canvas, v, xaxis, opt = {}) {
    const [ctx, w, h] = fit(canvas);
    const axes = opt.axes !== false, view = opt.view || FULL;
    const L = axes ? 40 : 2, B = axes ? 16 : 2, T = axes ? 6 : 2;
    const pw = w - L - (axes ? 6 : 2), ph = h - B - T;
    canvas.plotBox = { L, T, pw, ph };
    frame(ctx, w, h, L, T, pw, ph);
    if (!v) return;
    const levels = v.levels, cols = v.data.length / levels;
    // drawn smooth in a large view (zoom.js), where a cell spans many pixels: a trace stays a line, not a staircase
    cells(ctx, levels, cols, (r, c) => v.data[(levels - 1 - r) * cols + c], L, T, pw, ph, view, !!opt.large);
    badge(ctx, L, T, pw, view);
    if (!axes) return;
    const lo = part(v.lo, v.hi, view.y0), hi = part(v.lo, v.hi, view.y1);
    yAxis(ctx, yTicks(lo, hi), lo, hi, L, T, pw, ph);
    ctx.fillStyle = FIG.axis;
    xAxis(ctx, xaxis, view, L, pw, h);
  }

  // The constellation as a 2-D histogram: v = {data: grid x grid (row 0 the top), grid, limit}; the axes and the
  // grid lines of the point view, so the two modes read alike. Each occupied cell is drawn at its place, its colour
  // and opacity by its count (cells' scale), at a visible least size: a cell's own size when the cloud is dense,
  // larger the fewer cells are occupied (visitor review 4: at high SNR the 1664 tones of RX-PHY fill 16 of 128 x 128
  // cells, and drawn one cell each they inked 1.3 % of the glance). The reference points are marked over them.
  // A chart with two axes (v.x, v.y: {min, max, unit, label}): an image of bytes (v.data, v.shape [rows from y's minimum up, cols]) or none, lines
  // ({points, tone, label, dash}) and marks ({x, y, label, tone, shape: dot | ring | square | triangle}) on top; v.equal: a metre is as long both ways;
  // v.cursor: the time now. Optional: v.palette, the image's colours (paletteOf), its pixels then not smoothed; v.bare: no axis numbers;
  // v.blank: words in place of a picture that has nothing in it.
  const HEX = /^#[0-9a-f]{6}$/i;
  const NAMED = { grey: ["#000000", "#ffffff"], signed: ["#6aabf1", "#257de0", "#383838", "#dc3c3d", "#f7a08f"] };   // signed: less, none (128), more
  // The 256 colours of a palette: a name above or a list of 2 to 256 "#rrggbb", blended evenly between them; a list of 256 is
  // a colour a byte value. null for anything else: the picture then wears the page's own colours.
  function paletteOf(p) {
    const list = Array.isArray(p) ? p : Object.hasOwn(NAMED, p) ? NAMED[p] : null;
    if (!list || list.length < 2 || list.length > 256 || !list.every((c) => HEX.test(c))) return null;
    const rgb = list.map((c) => [1, 3, 5].map((k) => parseInt(c.slice(k, k + 2), 16))), n = rgb.length - 1;
    // byte 128 is the middle stop of an odd list: 0..128 spans its first half, 128..255 its second
    const at = (k) => (list.length === 256 ? k : n % 2 ? (k / 255) * n : k <= 128 ? (k / 128) * (n / 2) : n / 2 + ((k - 128) / 127) * (n / 2));
    return Array.from({ length: 256 }, (_, k) => {
      const x = at(k), i = Math.min(Math.floor(x), n - 1), f = x - i;
      return rgb[i].map((c, j) => Math.round(c + (rgb[i + 1][j] - c) * f));
    });
  }
  function blankWords(ctx, words, L, T, pw, ph) {    // centred, a line as wide as the plot takes
    ctx.save();
    ctx.font = "15px system-ui, sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillStyle = "#ffffff";
    const lines = [""];
    for (const w of String(words).split(/\s+/)) {
      const longer = `${lines[lines.length - 1]} ${w}`.trim();
      if (ctx.measureText(longer).width <= pw - 16 || !lines[lines.length - 1]) lines[lines.length - 1] = longer; else lines.push(w);
    }
    lines.forEach((s, i) => ctx.fillText(s, L + pw / 2, T + ph / 2 + (i - (lines.length - 1) / 2) * 20, pw - 8));
    ctx.restore();
  }
  function chart(canvas, v, opt = {}) {
    const [ctx, w, h] = fit(canvas);
    const axes = opt.axes !== false, colors = COLORS();
    let L = axes ? 46 : 2, T = axes ? 6 : 2, pw = w - L - (axes ? 6 : 2), ph = h - T - (axes ? 16 : 2);
    frame(ctx, w, h, L, T, pw, ph);
    canvas.plotBox = { L, T, pw, ph };
    if (!v) return;
    let { min: x0, max: x1 } = v.x, { min: y0, max: y1 } = v.y;
    const logX = v.x.log === true && x0 > 0 && x1 > x0, logY = v.y.log === true && y0 > 0 && y1 > y0;   // a range with a zero in it stays linear
    if (v.equal && !logX && !logY) {                 // widen the axis with room to spare
      const m = Math.max((x1 - x0) / pw, (y1 - y0) / ph), cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
      [x0, x1, y0, y1] = [cx - m * pw / 2, cx + m * pw / 2, cy - m * ph / 2, cy + m * ph / 2];
    }
    const X = logX ? (x) => L + pw * Math.log(x / x0) / Math.log(x1 / x0) : (x) => L + pw * (x - x0) / (x1 - x0);
    const Y = logY ? (y) => T + ph * (1 - Math.log(y / y0) / Math.log(y1 / y0)) : (y) => T + ph * (1 - (y - y0) / (y1 - y0));
    const on = ([x, y]) => (!logX || x > 0) && (!logY || y > 0);          // zero and below have no place on a log axis
    const image = v.data && v.shape, palette = image ? paletteOf(v.palette) : null;
    if (v.blank && !image) { ctx.fillStyle = "#191919"; ctx.fillRect(L, T, pw, ph); }
    if (image) {
      const [rows, cols] = v.shape, img = new ImageData(cols, rows);
      const lut = palette || Array.from({ length: 256 }, (_, k) => heat(k / 255));
      for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) {
        const [R, G, B] = lut[v.data[(rows - 1 - r) * cols + c]], o = (r * cols + c) * 4;
        img.data[o] = R; img.data[o + 1] = G; img.data[o + 2] = B; img.data[o + 3] = 255;
      }
      const off = document.createElement("canvas");
      off.width = cols; off.height = rows;
      off.getContext("2d").putImageData(img, 0, 0);
      ctx.imageSmoothingEnabled = !palette;
      const [px, py, qx, qy] = [X(v.x.min), Y(v.y.max), X(v.x.max), Y(v.y.min)];   // on its own range: an axis widened by v.equal is wider than it
      ctx.drawImage(off, px, py, qx - px, qy - py);
    }
    if (axes && !v.bare) {
      const yt = logY ? logTicks(y0, y1, 6).reverse() : yTicks(y0, y1, v.y.unit), xt = logX ? logTicks(x0, x1, Math.max(2, Math.min(5, Math.floor(pw / 64)))) : null;
      if (logY && yt.length && v.y.unit) yt[0].t += " " + v.y.unit;
      if (xt && xt.length && v.x.unit) xt[xt.length - 1].t += " " + v.x.unit;
      yAxis(ctx, yt, y0, y1, L, T, pw, ph, Y);
      ctx.fillStyle = FIG.axis;
      xAxis(ctx, { min: x0, max: x1, unit: v.x.unit }, FULL, L, pw, h, xt && xt.map((k) => ({ ...k, f: (X(k.v) - L) / pw })));
    }
    const tone = (k) => (image && !k ? "#ffffff" : colors[(k || 0) % colors.length]);
    clipTo(ctx, L, T, pw, ph);
    for (const l of v.lines || []) {
      ctx.strokeStyle = tone(l.tone); ctx.lineWidth = axes ? 1.8 : 1.4; ctx.setLineDash(l.dash ? [5, 3] : []);
      ctx.beginPath();
      l.points.forEach(([x, y], k) => { if (on([x, y])) (k && on(l.points[k - 1]) ? ctx.lineTo(X(x), Y(y)) : ctx.moveTo(X(x), Y(y))); });
      ctx.stroke();
    }
    ctx.setLineDash([]);
    if (v.cursor != null) { ctx.strokeStyle = image ? "#ffffff" : FIG.axis; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(X(v.cursor), T); ctx.lineTo(X(v.cursor), T + ph); ctx.stroke(); }
    const r = axes ? 5 : 3, marks = (v.marks || []).filter((m) => on([m.x, m.y])), placed = marks.map((m) => ({ lx: X(m.x) - r, ly: Y(m.y) + 4, tw: 2 * r }));   // no label over a mark
    for (const m of marks) {
      const x = X(m.x), y = Y(m.y);
      ctx.fillStyle = ctx.strokeStyle = m.shape === "ring" ? (image && !(palette && m.tone) ? "#ffffff" : tone(m.tone)) : tone(m.tone);
      ctx.lineWidth = 1.6; ctx.beginPath();
      if (m.shape === "square") ctx.rect(x - r, y - r, 2 * r, 2 * r);
      else if (m.shape === "triangle") { ctx.moveTo(x, y - r - 1); ctx.lineTo(x + r + 1, y + r); ctx.lineTo(x - r - 1, y + r); ctx.closePath(); }
      else ctx.arc(x, y, m.shape === "ring" ? r + 3 : r, 0, 2 * Math.PI);
      if (m.shape === "ring") ctx.stroke(); else ctx.fill();
      if (!axes || !m.label) continue;
      const tw = ctx.measureText(m.label).width, lx = x + r + 4 + tw > L + pw ? x - r - 4 - tw : x + r + 4;
      let ly = Math.min(Math.max(y + 4, T + 12), T + ph - 4);
      // the nearest free line, below first: a fixed list of places, so a full plot ends the search (labels may then meet)
      const taken = (at) => placed.some((q) => Math.abs(q.ly - at) < 12 && lx < q.lx + q.tw + 4 && q.lx < lx + tw + 4);
      const free = Array.from({ length: 17 }, (_, k) => ly + 12 * (k % 2 ? (k + 1) / 2 : -k / 2)).find((at) => at >= T + 12 && at <= T + ph - 4 && !taken(at));
      if (free != null) ly = free;
      placed.push({ lx, ly, tw });
      ctx.fillStyle = palette ? "#ffffff" : FIG.axis; ctx.fillText(m.label, lx, ly);
    }
    ctx.restore();
    if (axes && v.blank && !image) blankWords(ctx, v.blank, L, T, pw, ph);
    canvas.chart = { lines: (v.lines || []).length, marks: (v.marks || []).length, image: !!image };
  }
  function density(canvas, v, view = FULL) {
    const [ctx, w, h] = fit(canvas);
    frame(ctx, w, h, 0, 0, w, h);
    const sq = iqSquare(canvas, w, h, view);
    iqAxes(ctx, sq);
    canvas.reference = 0;
    if (v) {
      const G = v.grid, step = (2 * v.limit) / G, on = [];
      let top = 0;
      for (let r = 0; r < G; r++) for (let c = 0; c < G; c++) {
        const n = v.data[r * G + c];
        if (n) { on.push([-v.limit + (c + 0.5) * step, v.limit - (r + 0.5) * step, n]); top = Math.max(top, n); }
      }
      const cell = (step / (sq.ix1 - sq.ix0)) * sq.side;
      const m = Math.max(cell, 2, Math.min(sq.side / (4 * Math.sqrt(on.length || 1)), sq.side / 16));
      clipTo(ctx, sq.bx, sq.by, sq.side, sq.side);
      for (const [i, q, n] of on.sort((a, b) => a[2] - b[2])) {   // the densest drawn last, on top
        const [x, y] = sq.toPx(i, q), t = Math.sqrt(n / top), [R, G2, B] = heat(t);
        ctx.fillStyle = `rgba(${R},${G2},${B},${Math.round(250 + 750 * t) / 1000})`;   // a colour's alpha, no shown number
        ctx.fillRect(x - m / 2, y - m / 2, m, m);
      }
      iqMarks(ctx, sq, iqReference(on));
      ctx.restore();
    }
    badge(ctx, sq.bx, sq.by, sq.side, view);
  }

  function grid(canvas, rows) {  // the mini packet grid
    const [ctx, w, h] = fit(canvas);
    const list = [...rows.values()], n = Math.max(list.length, 1);
    const cols = Math.ceil(Math.sqrt((n * w) / h)), size = Math.min(w / cols, h / Math.ceil(n / cols));
    list.forEach((r, i) => {
      ctx.fillStyle = css("--" + (r.status || "line")) || css("--line");
      ctx.fillRect((i % cols) * size + 1, Math.floor(i / cols) * size + 1, size - 2, size - 2);
    });
  }

  // a labelled strip of named spans with sizes, one row each (v.rows [{label, spans [{name, size, mark}]}], v.unit):
  // a span's width its size; its name (and size, in a panel) inside it where it fits; a row with a marked span dims
  // the rest. Any segmentation draws with it: frame fields, fragments, a packet's parts.
  const TONES = { ok: "#2ca02c", fail: "#c27a00", idle: "#dfe3e8" };   // passed, failed, waiting: the tiles' colours
  function segments(canvas, v, opt = {}) {
    const [ctx, w, h] = fit(canvas), rows = (v && v.rows) || [];
    if (!rows.length) return;
    const colors = COLORS(), px = opt.axes ? 11 : 9, head = opt.axes ? px + 6 : 0, rh = h / rows.length;
    ctx.font = `${px}px ${getComputedStyle(document.body).fontFamily}`; ctx.textBaseline = "middle";
    rows.forEach((row, r) => {
      const y = r * rh, total = row.spans.reduce((a, s) => a + s.size, 0) || 1, marked = row.spans.some((s) => s.mark);
      if (head) { ctx.fillStyle = css("--muted"); ctx.fillText(row.bare ? row.label : `${row.label}: ${qty(total, v.unit || "")}`, 2, y + head / 2); }
      let x = 0;
      row.spans.forEach((s, k) => {
        const sw = (s.size / total) * w;
        ctx.globalAlpha = !marked || s.mark ? 0.9 : 0.35;
        ctx.fillStyle = TONES[s.tone] || colors[(s.tone ?? k) % colors.length];   // tone: spans of one kind share a colour; a word: an outcome's
        ctx.fillRect(x, y + head, Math.max(1, sw - 1), rh - head - 2);
        ctx.globalAlpha = 1;
        const says = s.text != null ? (head ? [s.text, s.short || ""] : [""]) : [head ? `${s.name} ${s.size}` : s.name];   // text: the span's own words; short: where they do not fit
        const t = says.find((q) => q && ctx.measureText(q).width < sw - 4);
        if (t) { ctx.fillStyle = s.tone === "idle" ? "#444" : "#fff"; ctx.fillText(t, x + 2, y + head + (rh - head - 2) / 2); }
        x += sw;
      });
    });
  }

  function raster(canvas, v) {   // octets in rows (v.data, v.shape [rows, cols], v.n_bytes): a cell each, by value
    const [ctx, w, h] = fit(canvas);
    if (!v) return;
    const [rows, cols] = v.shape, cw = w / cols, ch = h / rows;
    for (let i = 0; i < Math.min(v.n_bytes ?? v.data.length, v.data.length); i++) {
      ctx.fillStyle = PARULA(v.data[i] / 255);
      ctx.fillRect((i % cols) * cw, Math.floor(i / cols) * ch, Math.ceil(cw), Math.ceil(ch));
    }
  }

  // bytes per hex row: 16, 8 or 4, the most whose whole row fits the panel's width (a phone's panel shows every
  // byte of each row, never 12 of 16 under offsets stepping 0x10); 16 while the panel is not laid out
  function hexPer(el, prefix) {
    const w = el.clientWidth;
    if (!w) return 16;
    const probe = document.createElement("span");
    probe.textContent = "0".repeat(32);
    el.append(probe);
    const ch = probe.getBoundingClientRect().width / 32;
    probe.remove();
    el.dataset.full = String(Math.ceil((prefix + 3 * 16) * ch));
    return [16, 8, 4].find((n) => (prefix + 3 * n) * ch <= w) || 4;
  }

  // a hex dump's natural width (data-full, read by layout.js) is a whole 16-byte row's, whatever count it shows: sized
  // by the rows it shows, the panel would shrink to the rows and the rows to the panel (a phone's Bytes row 278 of
  // 374 px, ui sweep 2026-12-15). One ResizeObserver lays a dump out again, at the next frame, when its width now
  // takes another count of bytes a row.
  const hexSized = typeof ResizeObserver === "function" ? new ResizeObserver((es) => requestAnimationFrame(() =>
    es.forEach(({ target: el }) => { const h = el._hex;
      if (el.isConnected && h && hexPer(el, h.prefix) !== h.per) hex(el, h.v, h.caption); }))) : null;

  function hex(el, v, caption) {  // bytes: row 0 sent, row 1 decoded (differing bytes marked)
    el.replaceChildren();
    if (!v) return;
    const rows = v.rows, names = rows.length > 1 ? ["sent", "got "] : [caption || "    "];
    const per = hexPer(el, names[0].length + 7);    // "<name> 0000  " then "xx " a byte
    if (hexSized && !el._hex) hexSized.observe(el);
    el._hex = { v, caption, per, prefix: names[0].length + 7 };
    for (let a = 0; a < rows[0].length; a += per) {
      rows.forEach((row, k) => {
        const line = document.createElement("div");
        line.className = "hexline";
        line.append(`${names[k]} ${(v.offset + a).toString(16).padStart(4, "0")}  `);
        for (let i = a; i < Math.min(a + per, row.length); i++) {
          const s = document.createElement("span");
          s.textContent = row[i].toString(16).padStart(2, "0") + " ";
          if (rows.length > 1 && rows[0][i] !== rows[1][i]) s.className = "bad";
          line.append(s);
        }
        el.append(line);
      });
    }
  }

  // Declared rows (C3): name | value | reference | difference | verdict. The verdict is the message's; the page
  // computes no tolerance: a missing value, reference or tolerance reads "could not run" (its why as the tooltip), a
  // null tolerance "no tolerance", never a pass.
  // A row judged against an estimate (its reference_kind) agrees or disagrees with its referee, never passes or fails.
  // "not judged": a value is there (or its record says why the packet was refused by design) but nothing judges it.
  const VERDICT_WORDS = { could_not_run: "could not run", no_tolerance: "no tolerance", not_judged: "not judged",
    pass: "pass", fail: "fail", agrees: "agrees", disagrees: "disagrees" };
  function verdictOf(r) {
    if (r.verdict === "not_judged") return "not_judged";        // the message's own: its why says the cause
    if (r.value == null || r.reference == null || !("tolerance" in r)) return "could_not_run";
    if (r.tolerance === null) return "no_tolerance";
    return r.verdict in VERDICT_WORDS ? r.verdict : "could_not_run";
  }
  // The verdict cell says its reason in the row: a judged row its tolerance, an unjudged one its why.
  function verdictText(r, v = verdictOf(r)) {
    const t = r.tolerance, band = typeof t === "number" ? (t === 0 ? "exact" : "±" + qty(t, r.unit)) : "";
    if (v === "pass") return band ? `pass (${band})` : "pass";
    if (v === "fail") return band ? `fail (${t === 0 ? "not exact" : `outside ${band}`})` : "fail";
    const who = r.referee ? ` with ${r.referee}` : "";
    if (v === "agrees") return `agrees${who}` + (band ? ` (${band})` : "");
    if (v === "disagrees") return `disagrees${who}` + (band ? ` (${t === 0 ? "not exact" : `outside ${band}`})` : "");
    return r.why ? `${VERDICT_WORDS[v]}: ${r.why}` : VERDICT_WORDS[v];
  }
  // A row may say a cell in its own words (``words``: {value, reference, difference, verdict}): an outcome reads as
  // words, never as a code and a difference of codes; "" leaves the cell empty, and a column every row leaves empty is
  // not drawn. ``note``: one line under the table (what holds for every row, said once).
  function estimateRows(el, rows, note) {
    const t = document.createElement("table"), cell = (tr, tag, text) => {
      const c = document.createElement(tag); c.textContent = text; tr.append(c); return c;
    };
    const keys = ["name", "value", "reference", "difference", "verdict"];
    const cells = rows.map((r) => {
      const u = r.unit || "", v = verdictOf(r), w = r.words || {};
      const said = r.labels || {}, [val, ref, diff] = row(r.value, r.reference, u);   // a declared label in its code's place
      // a difference is only for numbers: a value or reference said in words has none (visitor review 5)
      const out = { name: r.name, value: said.value || val, reference: said.reference || ref,
        difference: said.value || said.reference ? "—" : diff, verdict: verdictText(r, v) };
      const code = { value: said.value ? val : "", reference: said.reference ? ref : "" };   // the code behind its words
      for (const k of keys) if (typeof w[k] === "string") { out[k] = w[k]; code[k] = ""; }
      if (typeof w.value === "string" || typeof w.reference === "string") out.difference = w.difference ?? "";
      return [r, v, out, code];
    });
    // a column that says "—" in every row of a table without references says nothing: it is not drawn
    const bare = (k) => (k === "reference" || k === "difference") && cells.every(([r, , o]) => (r.words || {}).reference === "—" && o[k] === "—");
    const shown = keys.filter((k) => k === "name" || (!bare(k) && cells.some(([, , o]) => o[k] !== "")));
    const head = document.createElement("tr");
    // Narrow panels keep the displayed data columns together; only a verdict gets its own line.
    const columns = shown.filter((k) => k !== "verdict").map((k) => k === "name" ? "minmax(0, 1.3fr)" : "minmax(0, 1fr)");
    t.style.setProperty("--estimate-columns", columns.join(" "));
    shown.forEach((k) => { cell(head, "th", k).className = "est-" + k; });   // a cell names its column (style.css)
    t.append(head);
    for (const [r, v, out, code] of cells) {
      const tr = document.createElement("tr");
      for (const k of shown) {
        const c = cell(tr, "td", out[k]);                    // the words, never the bare code (visitor review 4)
        c.className = "est-" + k;
        if (code[k]) c.title = `code ${code[k]}`;
        if (k === "value" || k === "reference" || k === "difference") {   // a sentence wraps; a number and its unit never
          if (!/^[-+±~≈]?\d/.test(c.textContent) && c.textContent.includes(" ")) c.classList.add("say");
          continue;
        }
        if (k !== "verdict") continue;
        c.dataset.verdict = v;
        const tol = typeof r.tolerance === "number" ? `tolerance ${r.tolerance === 0 ? "0 (exact)" : "±" + qty(r.tolerance, r.unit || "")}` : "";
        c.title = r.why || tol;
      }
      t.append(tr);
    }
    el.classList.add("rows");
    const parts = [t];
    if (note) { const n = document.createElement("p"); n.className = "est-note"; n.textContent = note; parts.push(n); }
    el.replaceChildren(...parts);
  }

  function estimates(el, e) {
    if (e && Array.isArray(e.rows)) return estimateRows(el, e.rows, e.note);
    // a missing number reads "—" with its reason, by the one formatter: where the receiver stopped when it stopped,
    // else the quantity's own absence (visitor review 4: "SNR (est.) —" said nothing)
    const failed = e && e.stage_failed ? `failed at ${String(e.stage_failed).replace(/_/g, " ")}` : "";
    const fmt = (v, d, u, own) => num(v, d, u, failed || own), lsig = failed || "no L-SIG decoded in this packet";
    const items = e ? [["format", e.format || absent(failed || "no format detected")],
      ["CFO", fmt(e.cfo_hz == null ? null : e.cfo_hz / 1e3, 2, "kHz", "no CFO estimate in this packet")],
      ["SNR (est.)", fmt(e.snr_db, 1, "dB", "no noise measured in this packet")],
      ["L-SIG rate", qty(e.lsig_mbps || null, "Mb/s", lsig)], ["L-SIG length", qty(e.lsig_length, "", lsig)],
      ["failed stage", e.stage_failed || "none"]] : [];
    el.replaceChildren(...items.map(([k, v]) => {
      const d = document.createElement("div");
      d.innerHTML = "<span></span><b></b>";
      d.firstChild.textContent = k; d.lastChild.textContent = v;
      return d;
    }));
  }

  return { num, sig, qty, row, verdictOf, verdictText, fit: keep(fit), line: keep(line), waterfall: keep(waterfall), persistence: keep(persistence), chart: keep(chart),
    constellation: keep(constellation), density: keep(density), grid: keep(grid), segments: keep(segments),
    raster: keep(raster), hex, estimates, keep, COLORS, colorName, PARULA, niceTicks, xTicks, yTicks, cells };
})();
