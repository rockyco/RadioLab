// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 AlgoSilicon Ltd
// A pointer that has already ended (a lifted finger, a synthetic event) has nothing to capture: the gesture
// carries on uncaptured, never an uncaught error.
function capturePointer(el, id) { try { el.setPointerCapture(id); } catch (_) { /* no active pointer */ } }
// Radio Lab zoom: a plot panel opens large, and there zooms and pans its view as a MATLAB figure's zoom and pan do.
//   double-click a plot      open it large, over the page (the page's own panels never take the wheel, so the page
//                            scrolls as ever)
//   in the large view:
//     wheel                  zoom in or out about the pointer (Shift: the vertical axis instead)
//     double-click           zoom in 2x about the pointer (Shift: out)
//     drag                   move the visible region
//     the xN badge, or 0     back to the full view
//     Esc, the x, outside    close (its zoom goes with it)
// A view is the visible fraction of the plot's full extent, {x0, x1, y0, y1} in [0, 1] (y0 the bottom); plots.js draws
// it and relabels the axes from it. The large view is a copy of the panel (app.js panel()), so draw.js draws it with
// the same data as the page's own.
"use strict";

const Zoom = (() => {
  const FULL = { x0: 0, x1: 1, y0: 0, y1: 1 };
  const MAX = 64;                         // the deepest zoom: 1/64 of the full extent
  // which axes a panel zooms: the spectra along frequency (Shift: power), the waterfall along frequency only (its rows
  // are time history), the I/Q plane in both at once (it stays square)
  const AXES = { spectrum: "x", correlation: "x", decision: "x", envelope: "x", persistence: "x", waterfall: "x", constellation: "xy" };
  const views = new Map();
  let changed = () => {};

  const key = (p) => p.dataset.block + "/" + p.dataset.view;
  const get = (block, view) => views.get(block + "/" + view) || FULL;
  const plotPanel = (t) => {               // the panel of a zoomable plot canvas, large or not
    const p = t && t.tagName === "CANVAS" && t.closest(".panel[data-block][data-view]");
    return p && (AXES[p.dataset.view] || CHARTS.includes(p.dataset.view)) ? p : null;   // a chart opens large; its axes are fixed
  };
  const panelOf = (t) => { const p = plotPanel(t); return p && AXES[p.dataset.view] && p.classList.contains("zoom-view") ? p : null; };

  // field-exact zoom steps: a button per field the panel's data carries at sample resolution (an envelope's ``fine``
  // span, from the model's field table), each setting the view to exactly that field; "all" back to the full view
  let stepsOf = () => [];
  function steps(p, block, view) {
    const list = stepsOf(block, view);
    if (!list.length) return;
    const bar = document.createElement("span");
    bar.className = "zoom-steps";
    for (const s of [{ name: "all", x0: 0, x1: 1 }, ...list]) {
      const b = document.createElement("button");
      b.type = "button"; b.className = "zoom-step"; b.textContent = s.name; b.dataset.x0 = s.x0; b.dataset.x1 = s.x1;
      b.title = s.name === "all" ? "the whole packet" : `zoom to the ${s.name}; zoom further for its samples`;
      b.addEventListener("click", (e) => {   // the panel's extent in samples, before its first large draw has set it
        e.stopPropagation();
        if (s.samples) p.dataset.samples = s.samples;
        set(p, { ...FULL, x0: s.x0, x1: s.x1 });
      });
      bar.appendChild(b);
    }
    p.querySelector("header").insertBefore(bar, p.querySelector("header .zoom-close"));
    // a row that scrolls sideways (a phone) says so: its edge fades where more steps lie beyond (review 3, finding 5)
    const cue = () => {
      const end = bar.scrollWidth - bar.clientWidth - bar.scrollLeft > 1;
      bar.classList.toggle("more-end", end);
      bar.classList.toggle("more-start", bar.scrollLeft > 1);
    };
    bar.addEventListener("scroll", cue, { passive: true });
    if (window.ResizeObserver) new ResizeObserver(cue).observe(bar);
    bar.cue = cue;                         // open() runs it once the view is in the page
  }
  let shade = null;                        // the backdrop holding the large view, while one is open
  function open(block, view) {
    close();
    const p = panel(block, view);          // app.js: the same panel as the page's, drawn by draw.js the same way
    p.classList.add("zoom-view");
    p.querySelector("header").insertAdjacentHTML("beforeend",
      '<button class="zoom-close" type="button" aria-label="close" title="close (Esc)">×</button>');
    steps(p, block, view);
    shade = document.createElement("div");
    shade.className = "zoom-shade";
    shade.appendChild(p);
    shade.addEventListener("click", (e) => { if (e.target === shade || e.target.closest(".zoom-close")) close(); });
    document.body.appendChild(shade);
    markOld();
    p.querySelector(".zoom-steps")?.cue();
    changed(block, view);
  }
  function close() {
    if (!shade) return;
    const p = shade.querySelector(".zoom-view");
    views.delete(key(p));
    shade.remove(); shade = null;
  }
  // the deepest zoom: 1/MAX, or deeper on a panel of more samples, down to FINEST samples across (sample resolution)
  const FINEST = 8;
  const least = (p) => Math.min(1 / MAX, p && +p.dataset.samples > 1 ? FINEST / (+p.dataset.samples - 1) : 1 / MAX);
  const clamp = (a, b, min = 1 / MAX) => {  // keep [a, b] inside [0, 1], its width at least min
    const w = Math.min(1, Math.max(min, b - a));
    a = Math.min(Math.max(0, a), 1 - w);
    return [a, a + w];
  };
  function set(p, v) {
    const [x0, x1] = clamp(v.x0, v.x1, least(p)), [y0, y1] = clamp(v.y0, v.y1);
    const full = x0 <= 0 && x1 >= 1 && y0 <= 0 && y1 >= 1;
    if (full) views.delete(key(p)); else views.set(key(p), { x0, x1, y0, y1 });
    changed(p.dataset.block, p.dataset.view);
  }
  function at(canvas, e) {                 // the pointer as a fraction of the full extent, and as one of the plot box
    const r = canvas.getBoundingClientRect(), b = canvas.plotBox || { L: 0, T: 0, pw: r.width, ph: r.height };
    const fx = (e.clientX - r.left - b.L) / b.pw, fy = 1 - (e.clientY - r.top - b.T) / b.ph;
    return { fx, fy, px: e.clientX - r.left, py: e.clientY - r.top, b };
  }
  function scale(p, canvas, e, k, vertical) {   // zoom by k (> 1 in) about the pointer
    const v = get(p.dataset.block, p.dataset.view), axes = AXES[p.dataset.view], { fx, fy } = at(canvas, e);
    const out = { ...v };
    const about = (a, b, f) => { const c = a + (b - a) * f, w = (b - a) / k; return [c - w * f, c - w * f + w]; };
    if (axes === "xy" || !vertical) [out.x0, out.x1] = about(v.x0, v.x1, Math.min(1, Math.max(0, fx)));
    if (axes === "xy" || (vertical && p.dataset.view !== "waterfall")) [out.y0, out.y1] = about(v.y0, v.y1, Math.min(1, Math.max(0, fy)));
    set(p, out);
  }
  const onBadge = (canvas, e) => {
    const bb = canvas.badgeBox, { px, py } = at(canvas, e);
    return bb && px >= bb.x - 4 && px <= bb.x + bb.w + 4 && py >= bb.y - 4 && py <= bb.y + bb.h + 4;   // a little slack
  };

  let drag = null;
  document.addEventListener("wheel", (e) => {
    const p = panelOf(e.target);
    if (!p) return;
    e.preventDefault();
    scale(p, e.target, e, Math.exp(-e.deltaY * (e.deltaMode ? 0.05 : 0.0015)), e.shiftKey);
  }, { passive: false });
  document.addEventListener("dblclick", (e) => {
    const p = plotPanel(e.target);
    if (!p || onBadge(e.target, e)) return;
    e.preventDefault();
    if (!p.classList.contains("zoom-view")) open(p.dataset.block, p.dataset.view);
    else if (AXES[p.dataset.view]) scale(p, e.target, e, e.shiftKey ? 0.5 : 2, false);
  });
  document.addEventListener("pointerdown", (e) => {
    const p = panelOf(e.target);
    if (!p || e.button !== 0) return;
    if (onBadge(e.target, e)) { set(p, FULL); return; }
    drag = { p, canvas: e.target, x: e.clientX, y: e.clientY, v: get(p.dataset.block, p.dataset.view) };
    capturePointer(e.target, e.pointerId);
  });
  document.addEventListener("pointermove", (e) => {
    const t = e.target, p = panelOf(t);
    const small = !p && !t.closest?.(".zoom-view") && plotPanel(t);
    if (small) t.title = "double-click to open large";
    if (p && !drag) t.style.cursor = onBadge(t, e) ? "pointer" : get(p.dataset.block, p.dataset.view) !== FULL ? "grab" : "zoom-in";
    if (!drag) return;
    const { b } = at(drag.canvas, e), v = drag.v;
    const dx = ((e.clientX - drag.x) / b.pw) * (v.x1 - v.x0), dy = ((e.clientY - drag.y) / b.ph) * (v.y1 - v.y0);
    if (v === FULL && Math.abs(dx) + Math.abs(dy) > 0) return;   // nothing to move at the full view
    drag.canvas.style.cursor = "grabbing";
    set(drag.p, { x0: v.x0 - dx, x1: v.x1 - dx, y0: v.y0 + dy, y1: v.y1 + dy });
  });
  const end = () => { drag = null; };
  document.addEventListener("pointerup", end);
  document.addEventListener("pointercancel", end);
  document.addEventListener("keydown", (e) => {
    if (!shade) return;
    if (e.key === "Escape") close();
    else if (e.key === "0") set(shade.querySelector(".zoom-view"), FULL);
  });

  // a large view's view; the page's own panels are always drawn at the full view
  const viewOf = (canvas, block, view) => (canvas.closest(".zoom-view") ? get(block, view) : FULL);
  return { get, viewOf, open, close, onChange: (fn) => { changed = fn; }, onSteps: (fn) => { stepsOf = fn; }, FULL, AXES };
})();
