// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 AlgoSilicon Ltd
// Radio Lab panel placement, for every panel container (.panels): no row is left mostly empty, and no view is
//   stretched past its content. The container's width gives n natural columns (a panel is at least MIN px). A fluid
//   panel (a canvas draws to its box, or an element declares [data-fluid], or a note or a withheld view) spans 1, 2 for
//   a picture (.picture), n for a strip (.wide). Any other panel has a natural width (a packet grid, a hex dump, a
//   table: its content at max-content, or the width an element that re-flows to its box declares in data-full, the
//   larger) and spans that width, a fraction of a column, whatever its class. Panels
//   between strips are packed into the fewest rows, balanced (four panels in three columns go 2 + 2, never 3 + 1);
//   a row's free width goes to its fluid panels, else to its natural ones only while their content still fills
//   FILL of their width, and the rest stays a gap (the panels say data-natural). The grid has lcm(1..n) x SUB
//   tracks so that any row of up to n panels divides it evenly. Re-run whenever a container's panels or their
//   content change, or its width does; names no block, view or demo: it reads the classes and the content.
const Layout = (() => {
  const MIN = 340, SUB = 4, FILL = 0.6;
  const gcd = (a, b) => (b ? gcd(b, a % b) : a);
  const lcm = (n) => { let t = 1; for (let k = 2; k <= n; k++) t = (t * k) / gcd(t, k); return t; };

  // the greedy rows of spans (each <= cap) as index lists
  function pack(spans, cap) {
    const rows = []; let row = [], used = 0;
    spans.forEach((s, i) => {
      if (row.length && used + s > cap) { rows.push(row); row = []; used = 0; }
      row.push(i); used += s;
    });
    if (row.length) rows.push(row);
    return rows;
  }

  // the fewest rows of capacity n, then the smallest capacity that still needs no more rows: balanced rows
  function balance(spans, n) {
    const fewest = pack(spans, n).length, total = spans.reduce((a, s) => a + s, 0);
    for (let cap = Math.max(Math.ceil(total / fewest), ...spans); cap < n; cap++) {
      const rows = pack(spans, cap);
      if (rows.length === fewest) return rows;
    }
    return pack(spans, n);
  }

  const body = (p) => [...p.children].filter((c) => c.tagName !== "HEADER" && !c.classList.contains("caption"));
  // a panel's natural width (its content at max-content, with its padding), or null when it is fluid
  function natural(p) {
    if (p.classList.contains("withheld") || p.querySelector("canvas, [data-fluid]")) return null;
    const parts = body(p);
    if (!parts.length) return null;
    const cs = getComputedStyle(p), pad = parseFloat(cs.paddingLeft) + parseFloat(cs.paddingRight) +
      parseFloat(cs.borderLeftWidth) + parseFloat(cs.borderRightWidth);
    let w = 0;
    const head = p.querySelector(":scope > header");      // never narrower than its own heading (the title at its longest word)
    if (head) { const was = head.style.width; head.style.width = "min-content"; w = head.getBoundingClientRect().width; head.style.width = was; }
    for (const c of parts) {
      const was = c.style.width; c.style.width = "max-content";
      w = Math.max(w, c.getBoundingClientRect().width, parseFloat(c.dataset.full) || 0); c.style.width = was;
    }
    return w + pad + 1;
  }

  function flow(box) {
    const items = [...box.children].filter((p) => !p.hidden && getComputedStyle(p).display !== "none");
    const gap = parseFloat(getComputedStyle(box).columnGap) || 0, w = box.clientWidth;
    if (!w) return;
    const n = Math.max(1, Math.floor((w + gap) / (MIN + gap))), T = lcm(n) * SUB, per = T / n;
    const track = (w + gap) / T;                  // one track's width, its gap included
    box.style.gridTemplateColumns = `repeat(${T}, minmax(0, 1fr))`;
    box.dataset.columns = n;
    let run = [];
    const place = () => {
      const nat = run.map(natural);
      const spans = run.map((p, i) => (nat[i] != null ? Math.min(n, (nat[i] + gap) / (track * per))
        : p.classList.contains("picture") ? Math.min(2, n) : 1));
      for (const row of balance(spans, n)) {
        const t = row.map((i) => Math.min(T, Math.ceil(spans[i] * per - 1e-6)));
        let free = T - t.reduce((a, x) => a + x, 0);
        const fluid = row.filter((i) => nat[i] == null);
        if (fluid.length) {
          const sum = fluid.reduce((a, i) => a + spans[i], 0);
          let left = free;
          fluid.forEach((i, j) => { const k = row.indexOf(i), add = j === fluid.length - 1 ? left : Math.floor((free * spans[i]) / sum);
            t[k] += add; left -= add; });
        } else {
          row.forEach((i, k) => { const most = Math.max(t[k], Math.floor(nat[i] / FILL / track));
            const add = Math.min(most - t[k], Math.floor(free / (row.length - k))); t[k] += add; free -= add; });
        }
        row.forEach((i, k) => { run[i].style.gridColumn = `${k ? "auto" : 1} / span ${t[k]}`;
          if (nat[i] != null) run[i].dataset.natural = ""; else delete run[i].dataset.natural; });
      }
      run = [];
    };
    for (const p of items) {
      if (p.classList.contains("wide") && natural(p) == null) { place(); p.style.gridColumn = "1 / -1"; delete p.dataset.natural; }
      else run.push(p);
    }
    place();
  }

  const seen = new WeakSet(), queued = new Set();
  const later = (box) => {
    if (!queued.size) requestAnimationFrame(() => { queued.forEach(flow); queued.clear(); });
    queued.add(box);
  };
  const sized = new ResizeObserver((es) => es.forEach((e) => later(e.target)));
  // a mutation deep in a panel names its node: re-flow the container it sits in
  const changed = new MutationObserver((ms) => ms.forEach((m) => {
    const at = m.target.nodeType === 1 ? m.target : m.target.parentElement, box = at && at.closest(".panels");
    if (box && seen.has(box)) later(box); }));
  function watch(box) {
    if (seen.has(box)) return;
    seen.add(box);
    sized.observe(box);
    changed.observe(box, { childList: true, subtree: true, characterData: true });   // a panel's content too
    flow(box);
  }
  document.querySelectorAll(".panels").forEach(watch);
  return { flow, watch, balance };
})();
