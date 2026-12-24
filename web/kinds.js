// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 AlgoSilicon Ltd
// Radio Lab stage views: one panel per view of a block's stage, drawn by its kind (series, iq, bins,
// subcarriers, constellation, histogram, bits, table, grid, fragmap, media, timeline; RTL data and strobe ports), each with
// its basis badge. Pure drawing: the data comes from /api/<block>/view as the server sent it; nothing is computed
// for show.
"use strict";

const Kinds = (() => {
  const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  const C = () => Plots.COLORS();

  function shell(v, wide) {
    const p = document.createElement("section");
    p.className = "panel" + (wide ? " wide" : "");
    p.innerHTML = `<header><b></b><span class="tag"><b class="basis"></b></span></header>`;
    p.querySelector("header > b").textContent = v.title || v.port || v.kind;
    const badge = p.querySelector(".basis");
    badge.dataset.basis = v.basis; badge.textContent = v.basis === "none" ? "no view" : Words.basis(v.basis);
    return p;
  }

  function canvas(p, h = 150) {
    const c = document.createElement("canvas");
    c.className = "plot"; c.style.height = h + "px";
    p.append(c);
    return c;
  }

  function caption(p, text) {
    let c = p.querySelector(":scope > .caption");
    if (!text) { c?.remove(); return; }
    if (!c) {
      c = document.createElement("p");
      c.className = "caption";
      p.append(c);
    }
    if (c.textContent !== text) c.textContent = text;
  }

  const line = (cv, series, range, labels, opt = {}) => Plots.line(cv, series, range, labels, { leftGutter: 64, ...opt });

  const bars = Plots.keep(function bars(cv, counts, lo, hi) {
    const [ctx, w, h] = Plots.fit(cv), m = Math.max(1, ...counts), bw = (w - 8) / counts.length;
    ctx.fillStyle = css("--accent");
    counts.forEach((n, i) => { const bh = ((h - 18) * n) / m; ctx.fillRect(4 + i * bw, h - 14 - bh, Math.max(1, bw - 1), bh); });
    ctx.fillStyle = css("--muted");
    ctx.fillText(Plots.num(lo, 1), 4, h - 2);
    const t = Plots.num(hi, 1); ctx.fillText(t, w - 4 - ctx.measureText(t).width, h - 2);
  });

  const bitStrip = Plots.keep(function bitStrip(cv, bits) {
    const per = 64, s = (cv.clientWidth - 4) / per;
    cv.style.height = Math.max(14, Math.ceil(bits.length / per) * s + 4) + "px";
    const [ctx] = Plots.fit(cv);
    bits.forEach((b, i) => {
      ctx.fillStyle = b ? css("--ink") : css("--line");
      ctx.fillRect(2 + (i % per) * s, 2 + Math.floor(i / per) * s, Math.max(1, s - 1), Math.max(1, s - 1));
    });
  });

  const strobes = Plots.keep(function strobes(cv, ports) {  // logic analyser: one lane per strobe port, high runs filled by duty
    cv.style.height = 22 * ports.length + 20 + "px";
    const [ctx, w, h] = Plots.fit(cv), L = 120;
    let t0 = Infinity, t1 = -Infinity;
    ports.forEach((p) => p.runs.forEach(([a, b]) => { t0 = Math.min(t0, a); t1 = Math.max(t1, b); }));
    if (!(t1 > t0)) { t0 = 0; t1 = 1; }
    const X = (t) => L + ((w - L - 6) * (t - t0)) / (t1 - t0);
    ports.forEach((p, i) => {
      const y = 6 + i * 22;
      ctx.fillStyle = css("--ink"); ctx.fillText(p.port, 2, y + 13);
      ctx.strokeStyle = css("--rtl"); ctx.fillStyle = css("--rtl"); ctx.beginPath();
      p.runs.forEach(([a, b, high]) => {
        const duty = Math.min(1, high / Math.max(1, b - a)), yy = duty > 0 ? y + 2 : y + 16;
        ctx.moveTo(X(a), yy); ctx.lineTo(X(b), yy);
        if (duty > 0) { ctx.globalAlpha = 0.15 + 0.6 * duty; ctx.fillRect(X(a), y + 2, Math.max(1, X(b) - X(a)), 14); ctx.globalAlpha = 1; }
      });
      ctx.stroke();
    });
    ctx.fillStyle = css("--muted");
    ctx.fillText(`clock ${t0}`, L, h - 2);
    const t = `clock ${t1}`; ctx.fillText(t, w - 4 - ctx.measureText(t).width, h - 2);
  });

  // lanes of [t0, t1, label] segments on one time axis (v.unit): a filled bar per segment, its label inside when it
  // fits; every segment is listed in the canvas tooltip; a lane with no segments says so
  const timeline = Plots.keep(function timeline(cv, v) {
    cv.style.height = 26 * v.lanes.length + 24 + "px";
    const [ctx, w, h] = Plots.fit(cv), L = 120, col = C();
    let t0 = Infinity, t1 = -Infinity;
    v.lanes.forEach((l) => l.segs.forEach(([a, b]) => { t0 = Math.min(t0, a); t1 = Math.max(t1, b); }));
    if (!(t1 > t0)) { t0 = 0; t1 = 1; }
    const X = (t) => L + ((w - L - 6) * (t - t0)) / (t1 - t0);
    v.lanes.forEach((l, i) => {
      const y = 6 + i * 26;
      ctx.fillStyle = css("--ink"); ctx.fillText(l.lane, 2, y + 13);
      ctx.strokeStyle = css("--line"); ctx.beginPath(); ctx.moveTo(L, y + 18); ctx.lineTo(w - 6, y + 18); ctx.stroke();
      if (!l.segs.length) { ctx.fillStyle = css("--muted"); ctx.fillText("none", L + 4, y + 13); }
      l.segs.forEach(([a, b, label], j) => {
        const x = X(a), sw = Math.max(1, X(b) - x);
        ctx.globalAlpha = 0.35; ctx.fillStyle = col[(i + j) % col.length]; ctx.fillRect(x, y + 2, sw, 16); ctx.globalAlpha = 1;
        ctx.strokeStyle = col[(i + j) % col.length]; ctx.strokeRect(x + 0.5, y + 2.5, sw - 1, 15);
        if (ctx.measureText(label).width + 6 <= sw) { ctx.fillStyle = css("--ink"); ctx.fillText(label, x + 3, y + 14); }
      });
    });
    ctx.fillStyle = css("--muted");
    const ticks = 5;
    for (let k = 0; k <= ticks; k++) {
      const t = t0 + ((t1 - t0) * k) / ticks, s = Plots.num(t, 0, v.unit), x = X(t);
      ctx.fillRect(x, h - 14, 1, 4);
      ctx.fillText(s, Math.min(w - 4 - ctx.measureText(s).width, Math.max(L, x - ctx.measureText(s).width / 2)), h - 2);
    }
    return v.lanes.flatMap((l) => l.segs.map(([a, b, label]) => `${l.lane}: ${label} (${Plots.num(a, 1)}-${Plots.num(b, 1, v.unit)})`));
  });

  function table(p, rows) {
    const t = document.createElement("table");
    t.className = "kv";
    for (const [k, v] of rows) {
      const tr = t.insertRow();
      tr.insertCell().textContent = k;
      tr.insertCell().textContent = typeof v === "object" && v !== null ? JSON.stringify(v) : String(v);
    }
    p.append(t);
  }

  // a table with a header row; ``status`` per row ("fail" rows marked), ``mark`` the picked row
  function grid(p, v) {
    const box = document.createElement("div"), t = document.createElement("table");
    box.className = "grid-box"; t.className = "grid";
    const h = t.createTHead().insertRow();
    v.columns.forEach((c) => { const th = document.createElement("th"); th.textContent = c; h.append(th); });
    const tb = t.createTBody();
    v.rows.forEach((r, i) => {
      const tr = tb.insertRow();
      tr.className = ((v.status || [])[i] || "") + (i === v.mark ? " mark" : "");
      r.forEach((c) => { tr.insertCell().textContent = String(c); });
    });
    box.append(t); p.append(box);
    const m = tb.rows[v.mark];
    return () => { if (m) box.scrollTop = Math.max(0, m.offsetTop - box.clientHeight / 2); };
  }

  // one row of cells per frame: a cell per fragment, arrived or lost; ``mark`` the picked frame
  function fragmap(p, v) {
    const box = document.createElement("div");
    box.className = "fragmap";
    for (const f of v.frames) {
      const row = document.createElement("div");
      row.className = "frag-row" + (f.frame === v.mark ? " mark" : "");
      const b = document.createElement("span"); b.className = "frag-name"; b.textContent = `frame ${f.frame}`;
      row.append(b);
      f.cells.forEach((c, i) => { const s = document.createElement("span"); s.className = "frag " + c; s.title = `fragment ${i}: ${c}`; row.append(s); });
      box.append(row);
    }
    p.append(box);
    caption(p, "one cell per fragment: green arrived, grey lost (filled with 0x80).");
  }

  const every = (v) => (v.step > 1 ? `one value in ${v.step} of ${v.n} shown` : "");
  // a sample-index axis: the core's nice ticks over the samples drawn (a thinned series's point i is sample i x step),
  // never only its two ends
  // ``x_unit``: the axis's unit, said on its last tick (a caption says where x = 0 is)
  const index = (data, v) => ({ min: v.x_min ?? 0, max: v.x_max ?? Math.max(1, (data.length - 1) * (v.step || 1)), ...(v.x_unit ? { unit: v.x_unit } : {}) });

  // Existing plot panels keep their canvases. The caller attaches any new panels before drawing.
  function panel(v, existing) {
    if (v.kind === "none" || v.kind === "note") {
      const p = existing || shell(v); caption(p, v.text); return [p, () => {}];
    }
    if (v.kind === "table") { const p = shell(v); table(p, v.rows); return [p, () => {}]; }
    if (v.kind === "grid") { const p = shell(v, true); return [p, grid(p, v)]; }
    if (v.kind === "fragmap") { const p = shell(v, true); fragmap(p, v); return [p, () => {}]; }
    if (v.kind === "media") {   // a JPEG frame (base64), drawn as the chain's media view draws it (media.js)
      const p = existing || shell(v), cv = p.querySelector("canvas") || canvas(p, 200);
      const m = Media.follow(cv.stageMedia, { data: Uint8Array.from(atob(v.data), (c) => c.charCodeAt(0)), fragments: v.fragments });
      cv.stageMedia = m;
      const draw = () => { if (cv.isConnected && cv.stageMedia === m) Media.draw(cv, m, draw); };
      return [p, draw];
    }
    const wide = ["iq", "bins", "bits", "strobes", "timeline"].includes(v.kind);
    const p = existing || shell(v, wide), cv = p.querySelector("canvas") || canvas(p, v.kind === "constellation" ? 220 : 150);
    if (v.square) { cv.classList.add("square"); cv.style.height = ""; }
    const draws = {
      // spans [{from, to, label}] in samples, shaded on the drawn axis (point i is sample i x step); note: its words
      series: () => { line(cv, [{ data: v.data, color: C()[0] }], null, index(v.data, v),
        { spans: (v.spans || []).map((k) => ({ ...k, from: k.from / (v.step || 1), to: k.to / (v.step || 1) })),
          marks: v.marks && { ...v.marks, markers: (v.marks.markers || []).map((k) => ({ ...k, i: k.at / (v.step || 1) })) } });
        caption(p, [every(v), v.note].filter(Boolean).join(". ")); },
      // named lines on one axis, each named in the caption by the colour it is drawn in
      lines: () => { line(cv, v.lines.map((l, i) => ({ data: l.data, color: C()[i] })), null, index(v.lines[0].data, v));
        caption(p, v.lines.map((l, i) => `${l.label} (${Plots.colorName(C()[i])})`).join(", ") + ". " + (v.note || "")); },
      iq: () => { line(cv, [{ data: v.re, color: C()[0] }, { data: v.im, color: C()[1] }], null, index(v.re, v));
        caption(p, `I (${Plots.colorName(C()[0])}) and Q (${Plots.colorName(C()[1])}), samples. ` + every(v)); },
      bins: () => { if (v.rows.length > 1) Plots.waterfall(cv, v.rows, v.rows.length);
        else line(cv, [{ data: v.rows[0], color: C()[0] }], null, ["tone 0", String(v.rows[0].length - 1)]);
        caption(p, `${v.symbols} symbol(s) x ${v.rows[0].length} ${v.tones || "active tones"}; rows are symbols, yellow is stronger.` + (v.note ? ` ${v.note}` : "")); },
      subcarriers: () => { line(cv, [{ data: v.mag, color: C()[0] }], null, ["tone 0", String(v.mag.length - 1)]);
        const c2 = p.querySelectorAll("canvas")[1] || canvas(p, 90);
        line(c2, [{ data: v.phase, color: C()[1] }], [-Math.PI, Math.PI], ["", ""]);
        caption(p, v.note || "|H| per active tone (top), phase in rad (bottom)."); },
      constellation: () => { Plots.constellation(cv, v.points); caption(p, "fixed scale: a unit-power QAM fits. " + every(v)); },
      histogram: () => { bars(cv, v.counts, v.lo, v.hi); caption(p, `${v.n} values, ${v.counts.length} bins.`); },
      bits: () => { bitStrip(cv, v.bits); caption(p, `${v.n} bits` + (v.n > v.bits.length ? `, first ${v.bits.length} shown` : "") + "; dark is 1."
        + (v.note ? " " + v.note + "." : "")); },
      data: () => { if (v.values.length) line(cv, [{ data: v.values, color: css("--rtl") }], null,
        [`clock ${v.clocks[0]}`, `clock ${v.clocks[v.clocks.length - 1]}`]);
        else Plots.fit(cv);
        caption(p, (v.values.length ? `${v.values.length} samples. ` : "no samples in this packet. ") + v.note); },
      timeline: () => { const segs = timeline(cv, v); cv.dataset.lanes = v.lanes.length; cv.dataset.segs = segs.length;
        cv.title = segs.join("\n"); caption(p, `${v.lanes.length} lanes on one ${v.unit} axis; hover for every segment.`); },
      strobes: () => { strobes(cv, v.ports); caption(p, "1-bit ports, logic-analyser view: high where the port was high in a window; darker shade, higher duty."); },
    };
    return [p, draws[v.kind] || (() => caption(p, "unknown view kind " + v.kind))];
  }

  // RTL strobe signals of one stage go into one logic-analyser panel
  function group(views) {
    const st = views.filter((v) => v.kind === "strobe");
    const rest = views.filter((v) => v.kind !== "strobe");
    if (st.length) rest.push({ kind: "strobes", basis: "RTL", title: "strobes (RTL trace)", ports: st });
    return rest;
  }

  return { panel, group };
})();
