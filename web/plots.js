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

  // The x labels: an array is fixed text (left to right); an axis {min, max, unit, plus} is labelled at its visible
  // ends and middle, with as many decimals as the visible span needs ("0" bare, the ends with their unit).
  function xLabels(axis, view, n = 3) {
    if (Array.isArray(axis)) return axis;
    const a = part(axis.min, axis.max, view.x0), b = part(axis.min, axis.max, view.x1), span = Math.abs(b - a);
    const d = span >= 20 ? 0 : span >= 2 ? 1 : span >= 0.2 ? 2 : 3;
    return Array.from({ length: n }, (_, i) => {
      const v = part(a, b, i / (n - 1)), t = Math.abs(v) < 0.5 * 10 ** -d ? "0" : num(v, d);
      const sign = axis.plus && v > 0 && t !== "0" ? "+" : "";
      return t === "0" ? "0" : `${sign}${t}${(i === 0 || i === n - 1) && axis.unit ? " " + axis.unit : ""}`;
    });
  }
  function yTicks(lo, hi) {   // five labels top to bottom over [lo, hi]
    const d = hi - lo >= 4 ? 0 : hi - lo >= 0.4 ? 2 : 3;     // the full view's 0 or 2 decimals; more when zoomed in
    return [0, 1, 2, 3, 4].map((i) => num(hi - ((hi - lo) * i) / 4, d));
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
    const [lo0, hi0] = yRange || range(series.map((s) => s.data));
    const lo = part(lo0, hi0, view.y0), hi = part(lo0, hi0, view.y1);
    const ticks = yTicks(lo, hi);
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
      const labels = xLabels(xaxis, view);
      labels.forEach((t, i) => {
        const f = i / (labels.length - 1);
        ctx.fillText(t, L + pw * f - ctx.measureText(t).width * f, h - 3);
      });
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
      for (let i = first; i <= end; i++) { if (i > first) ctx.lineTo(X(i), Y(s.data[i])); else ctx.moveTo(X(i), Y(s.data[i])); }
      ctx.stroke();
    }
    ctx.restore();
    badge(ctx, L, T, pw, view);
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
    const labels = xLabels(xaxis, view);
    labels.forEach((t, i) => {
      const f = i / (labels.length - 1);
      ctx.fillText(t, L + pw * f - ctx.measureText(t).width * f, h - 3);
    });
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

  function estimates(el, e) {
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

  return { num, sig, fit: keep(fit), line: keep(line), waterfall: keep(waterfall), persistence: keep(persistence),
    constellation: keep(constellation), density: keep(density), grid: keep(grid), segments: keep(segments),
    raster: keep(raster), hex, estimates, keep, COLORS, PARULA };
})();
