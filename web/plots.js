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

  // The x ticks [{t, f}] (f the fraction of the visible width): an array is fixed text spread end to end; an axis
  // {min, max, unit, plus} is ticked at a nice step (1, 2 or 5 x 10^k) inside its visible part, at most ``most``
  // ticks, with the decimals that step needs ("0" bare) and the unit on the last (the second review of 2026-12-18:
  // ticks such as 0/1847/3694 or 0/92/184 read as noise).
  function xTicks(axis, view, most = 5) {
    if (Array.isArray(axis)) return axis.map((t, i) => ({ t, f: axis.length > 1 ? i / (axis.length - 1) : 0 }));
    const a = part(axis.min, axis.max, view.x0), b = part(axis.min, axis.max, view.x1);
    const lo = Math.min(a, b), hi = Math.max(a, b);
    if (!(hi > lo) || !Number.isFinite(lo) || !Number.isFinite(hi)) return [];
    let s = null;
    for (let k = Math.floor(Math.log10((hi - lo) / most)); s === null && k < 400; k++) {
      for (const m of [1, 2, 5]) {
        const st = m * 10 ** k;
        if (Math.floor(hi / st + 1e-9) - Math.ceil(lo / st - 1e-9) + 1 <= most) { s = st; break; }
      }
    }
    if (s === null) return [];
    const d = Math.max(0, -Math.floor(Math.log10(s) + 1e-9)), j0 = Math.ceil(lo / s - 1e-9), j1 = Math.floor(hi / s + 1e-9);
    const out = [];
    for (let j = j0; j <= j1; j++) {
      const v = j * s, t = Math.abs(v) < 0.5 * 10 ** -d ? "0" : num(v, d);
      out.push({ t: `${axis.plus && v > 0 && t !== "0" ? "+" : ""}${t}`, f: (v - a) / (b - a), v });
    }
    if (out.length && axis.unit) out[out.length - 1].t += " " + axis.unit;
    return out;
  }
  // The x axis's ticks drawn under the plot box: each centred on its place, kept inside the box, and one that would
  // touch the next is left out (the last, which carries the unit, always kept). canvas.xTicks: the ticks drawn.
  function xAxis(ctx, xaxis, view, L, pw, h) {
    const ticks = xTicks(xaxis, view, Math.max(2, Math.min(5, Math.floor(pw / 64))));
    const fixed = Array.isArray(xaxis), boxes = ticks.map(({ t, f, v }) => {
      const w = ctx.measureText(t).width, x = fixed ? L + pw * f - w * f : Math.min(Math.max(L, L + pw * f - w / 2), L + pw - w);
      return { t, x, w, v };
    });
    const kept = [];
    for (let i = boxes.length - 1; i >= 0; i--) if (!kept.length || boxes[i].x + boxes[i].w + 4 <= kept[0].x) kept.unshift(boxes[i]);
    kept.forEach((k) => ctx.fillText(k.t, k.x, h - 3));
    ctx.canvas.xTicks = kept.map((k) => ({ t: k.t, x: k.x, v: k.v }));
  }
  // The full view's y range widened to four equal steps of a nice size (1, 2, 2.5 or 5 x 10^k) and the decimals that
  // step needs (review 2026-12-18: ticks such as 0.071 or 1847 read as noise); a degenerate range is left as it is.
  function niceRange(lo, hi) {
    if (!(hi > lo) || !Number.isFinite(lo) || !Number.isFinite(hi)) return [lo, hi, null];
    for (let k = Math.floor(Math.log10((hi - lo) / 4)); k < 400; k++) {
      for (const m of [1, 2, 2.5, 5]) {
        const s = m * 10 ** k, a = Math.floor(lo / s + 1e-9) * s;
        if (a + 4 * s >= hi - 1e-9 * s) return [a, a + 4 * s, Math.max(0, -k + (m === 2.5 ? 1 : 0))];
      }
    }
    return [lo, hi, null];
  }
  function yTicks(lo, hi, d0, unit) {   // five labels top to bottom over [lo, hi], the top one with the axis's unit
    const d = d0 ?? (hi - lo >= 4 ? 0 : hi - lo >= 0.4 ? 2 : 3);     // a nice step's decimals; more when zoomed in
    return [0, 1, 2, 3, 4].map((i) => { const v = hi - ((hi - lo) * i) / 4, t = Math.abs(v) < 0.5 * 10 ** -d ? num(0, d) : num(v, d);
      return i === 0 && unit ? `${t} ${unit}` : t; });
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
    let dn = null;
    if (!yRange) [lo0, hi0, dn] = niceRange(lo0, hi0);
    const lo = part(lo0, hi0, view.y0), hi = part(lo0, hi0, view.y1);
    const ticks = yTicks(lo, hi, view.y0 === 0 && view.y1 === 1 ? dn : null, opt.yUnit);
    const L = axes ? opt.leftGutter ?? Math.max(40, 6 + Math.max(...ticks.map((t) => ctx.measureText(t).width))) : 2;
    const B = axes ? 16 : 2, T = opt.bands && axes ? 18 : (axes ? 6 : 2);
    const pw = w - L - (axes ? 6 : 2), ph = h - B - T;
    canvas.plotBox = { L, T, pw, ph };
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
    if (axes) {
      ctx.fillStyle = FIG.axis;
      for (let i = 0; i <= 4; i++) {
        const y = T + (ph * i) / 4;
        gridLine(ctx, L, y, L + pw, y);
        ctx.fillText(ticks[i], 2, y + 4, L - 6);
      }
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
      const x0 = X(k.i), x = x0 >= L - 0.5 && x0 < L + 1 ? L + 1 : x0 <= L + pw + 0.5 && x0 > L + pw - 1 ? L + pw - 1 : x0;
      ctx.strokeStyle = colors[n % colors.length]; ctx.beginPath(); ctx.moveTo(x, T); ctx.lineTo(x, T + ph); ctx.stroke();
      const w = ctx.measureText(k.label).width, lx = Math.min(x + 3, L + pw - w);
      let line = 0;
      while (placed.some((q) => q.line === line && lx < q.lx + q.w + 4 && q.lx < lx + w + 4)) line++;
      placed.push({ line, lx, w });
      const ly = T + lh + lh * line;
      if (axes) { ctx.fillStyle = ctx.strokeStyle; ctx.fillText(k.label, lx, ly); }
      drawn.markers.push({ x, label: k.label, lx, ly, w, h: lh });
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
  // window's part of it otherwise; toPx maps an (I, Q) value to the canvas.
  function iqSquare(canvas, w, h, view) {
    const A = MATLAB.constellation.axesLimits[1], side = Math.min(w, h), bx = (w - side) / 2, by = (h - side) / 2;
    const ix0 = part(-A, A, view.x0), ix1 = part(-A, A, view.x1), qy0 = part(-A, A, view.y0), qy1 = part(-A, A, view.y1);
    canvas.plotBox = { L: bx, T: by, pw: side, ph: side };
    return { bx, by, side, toPx: (i, q) => [bx + ((i - ix0) / (ix1 - ix0)) * side, by + ((qy1 - q) / (qy1 - qy0)) * side] };
  }
  function iqAxes(ctx, sq) {   // the I = 0 and Q = 0 lines, where they are in view
    const [x, y] = sq.toPx(0, 0);
    if (x >= sq.bx && x <= sq.bx + sq.side) gridLine(ctx, x, sq.by, x, sq.by + sq.side);
    if (y >= sq.by && y <= sq.by + sq.side) gridLine(ctx, sq.bx, y, sq.bx + sq.side, y);
  }

  function constellation(canvas, p, view = FULL) {   // comm.ConstellationDiagram's axes limits, the first line colour
    const [ctx, w, h] = fit(canvas);
    frame(ctx, w, h, 0, 0, w, h);
    const sq = iqSquare(canvas, w, h, view);
    iqAxes(ctx, sq);
    if (!p) return;
    const r = w < 160 ? 1 : 1.5 * Math.min(3, Math.sqrt(1 / (view.x1 - view.x0)));
    clipTo(ctx, sq.bx, sq.by, sq.side, sq.side);
    ctx.fillStyle = MATLAB.plot.order[0]; ctx.globalAlpha = 0.6;
    for (let i = 0; i + 1 < p.length; i += 2) {
      const [x, y] = sq.toPx(p[i], p[i + 1]);
      ctx.fillRect(x - r, y - r, 2 * r, 2 * r);
    }
    ctx.restore();
    badge(ctx, sq.bx, sq.by, sq.side, view);
  }

  // A cell map drawn into the axes box: values[r][c] (row 0 at the top), 0 left as the white axes, the rest by
  // MATLAB's default colormap on the square root of the share of the largest value; a rarely hit cell is drawn
  // faint (its opacity rises with the same root), so stray hits never read as boldly as the dense core.
  function cells(ctx, rows, cols, value, x, y, pw, ph, view = FULL, smooth = false) {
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
    ctx.drawImage(off, view.x0 * cols, (1 - view.y1) * rows, (view.x1 - view.x0) * cols, (view.y1 - view.y0) * rows,
      x, y, pw, ph);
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
    const lo = part(v.lo, v.hi, view.y0), hi = part(v.lo, v.hi, view.y1), ticks = yTicks(lo, hi);
    ctx.fillStyle = FIG.axis;
    for (let i = 0; i <= 4; i++) {
      const y = T + (ph * i) / 4;
      gridLine(ctx, L, y, L + pw, y);
      ctx.fillText(ticks[i], 2, y + 4);
    }
    xAxis(ctx, xaxis, view, L, pw, h);
  }

  // The constellation as a 2-D histogram: v = {data: grid x grid (row 0 the top), grid, limit}; the axes and the
  // grid lines of the point view, so the two modes read alike.
  function density(canvas, v, view = FULL) {
    const [ctx, w, h] = fit(canvas);
    frame(ctx, w, h, 0, 0, w, h);
    const sq = iqSquare(canvas, w, h, view);
    if (v) {     // the grid spans +-limit; at full view that is the axes' +-A square
      const A = MATLAB.constellation.axesLimits[1], f = (q) => (q + A) / (2 * A);
      const g = { x0: f(part(-A, A, view.x0) * A / v.limit), x1: f(part(-A, A, view.x1) * A / v.limit),
                  y0: f(part(-A, A, view.y0) * A / v.limit), y1: f(part(-A, A, view.y1) * A / v.limit) };
      cells(ctx, v.grid, v.grid, (r, c) => v.data[r * v.grid + c], sq.bx, sq.by, sq.side, sq.side, g);
    }
    iqAxes(ctx, sq);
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
  // the rest. Any segmentation draws with it: frame fields, fragments, transport or code blocks, a slot's symbols.
  function segments(canvas, v, opt = {}) {
    const [ctx, w, h] = fit(canvas), rows = (v && v.rows) || [];
    if (!rows.length) return;
    const colors = COLORS(), px = opt.axes ? 11 : 9, head = opt.axes ? px + 6 : 0, rh = h / rows.length;
    ctx.font = `${px}px ${getComputedStyle(document.body).fontFamily}`; ctx.textBaseline = "middle";
    rows.forEach((row, r) => {
      const y = r * rh, total = row.spans.reduce((a, s) => a + s.size, 0) || 1, marked = row.spans.some((s) => s.mark);
      if (head) { ctx.fillStyle = css("--muted"); ctx.fillText(`${row.label}: ${total} ${v.unit || ""}`, 2, y + head / 2); }
      let x = 0;
      row.spans.forEach((s, k) => {
        const sw = (s.size / total) * w;
        ctx.globalAlpha = !marked || s.mark ? 0.9 : 0.35;
        ctx.fillStyle = colors[k % colors.length];
        ctx.fillRect(x, y + head, Math.max(1, sw - 1), rh - head - 2);
        ctx.globalAlpha = 1;
        const t = head ? `${s.name} ${s.size}` : s.name;
        if (ctx.measureText(t).width < sw - 4) { ctx.fillStyle = "#fff"; ctx.fillText(t, x + 2, y + head + (rh - head - 2) / 2); }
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
  function estimateRows(el, rows) {
    const t = document.createElement("table"), cell = (tr, tag, text) => {
      const c = document.createElement(tag); c.textContent = text; tr.append(c); return c;
    };
    const head = document.createElement("tr");
    ["name", "value", "reference", "difference", "verdict"].forEach((k) => cell(head, "th", k));
    t.append(head);
    for (const r of rows) {
      const tr = document.createElement("tr"), u = r.unit || "", v = verdictOf(r);
      const said = r.labels || {}, [val, ref, diff] = row(r.value, r.reference, u);   // a declared label beside its code
      cell(tr, "td", r.name);
      [[val, said.value], [ref, said.reference], [diff]].forEach(([x, l]) => cell(tr, "td", l ? `${x} (${l})` : x));
      const c = cell(tr, "td", verdictText(r, v));
      c.dataset.verdict = v;
      const tol = typeof r.tolerance === "number" ? `tolerance ${r.tolerance === 0 ? "0 (exact)" : "±" + qty(r.tolerance, u)}` : "";
      c.title = r.why || tol;
      t.append(tr);
    }
    el.classList.add("rows");
    el.replaceChildren(t);
  }

  function estimates(el, e) {
    if (e && Array.isArray(e.rows)) return estimateRows(el, e.rows);
    const why = e && e.stage_failed ? `failed at ${e.stage_failed}` : "";   // nothing measured: say where it stopped
    const fmt = (v, d, u) => num(v, d, u, why);
    const items = e ? [["format", e.format || "-"], ["CFO", fmt(e.cfo_hz == null ? null : e.cfo_hz / 1e3, 2, "kHz")],
      ["SNR (est.)", fmt(e.snr_db, 1, "dB")], ["L-SIG rate", e.lsig_mbps ? `${e.lsig_mbps} Mb/s` : "-"],
      ["L-SIG length", e.lsig_length ?? "-"], ["failed stage", e.stage_failed || "none"]] : [];
    el.replaceChildren(...items.map(([k, v]) => {
      const d = document.createElement("div");
      d.innerHTML = "<span></span><b></b>";
      d.firstChild.textContent = k; d.lastChild.textContent = v;
      return d;
    }));
  }

  return { num, sig, qty, row, verdictOf, verdictText, fit: keep(fit), line: keep(line), waterfall: keep(waterfall), persistence: keep(persistence),
    constellation: keep(constellation), density: keep(density), grid: keep(grid), segments: keep(segments),
    raster: keep(raster), hex, estimates, keep, COLORS, PARULA };
})();
