# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The fault sweep, for tests/ui_audit.py and tests/ui_sweep.py: every knob of every block the session header names,
set through its own control, and after each set seven invariants of the page checked, each a named check
"[sweep] <block>/<knob> <invariant>: <what was seen>" (quick: the state is the knob, the value set in the detail;
full: "<block>/<knob>=<choice>"):

1. liveness   every visible view redraws over three packets; a view whose messages are byte-identical over them is
              static by its own data (said so by the data, never by a list of names), and passes
2. blank      no canvas all one colour or of size 0, no empty view body, no NaN/undefined/null/[object text on the page
3. counters   "<Word> k of N" has k <= N, k never falls within one run, "run r" never past the page's session counter
              and never falling, the status "packet p" never falling within a run, "1x = X packets/s" = 1 / packet_s
4. layout     at each width: no sideways page scroll, no element past its (unclipped) parent, every panel row full,
              no empty band between rows, no text clipped by its box
5. knob       the server echoes the set (not refused), the header's knob value and the widget show the new value, and
              some view's data moves past its own spread before the set; a knob whose effect needs a condition names
              it in the header, ``"effect_when": {"<block>/<knob>": value, ...}`` (``views/<knob>``: a view setting):
              the sweep sets those first, measures the before-window there, sets the knob, then puts them back.
              a view setting whose views keep an average (a knob's ``"memory"``) is judged on both sides once the
              average has settled, its length derived from the header's values (_settle)
              quick: a number that moves nothing at one step is measured again at its farther bound, then put back
6. console    no JavaScript error, unhandled rejection or console.error, attributed to the set that raised it
7. gallery    a PNG of the whole page after each set at each width, and index.html, a contact sheet, under ``out``

Nothing here names a block, knob, view or demo: they are read from the session header (S.spec, S.knobs, S.viewKnobs)
and the page, so another demo is swept unchanged. ``quick`` sets each knob once, to its first choice other than the
value it has; ``full`` sets every choice (a number: one step, its minimum and its maximum) under every backend the page
offers, restoring each knob after its choices."""
import base64, html, json, math, re, time
from pathlib import Path

from audit_instance import RESULTS

OPEN = Path(__file__).with_name("ui_sweep_open.json")   # known-open page faults: printed as FAIL, listed, not counted
WIDTHS = ((1280, 900, False), (390, 844, True))   # the first is the one liveness is sampled at
PIC_FLOOR, PIC_REL = 2.0, 0.15                       # a picture move: grey levels past twice its own spread; a texture change
PACKETS = 3                                         # the liveness window, in packets that arrived

PAGE_JS = r"""
window.__sw || (window.__sw = (() => {
  const fnv = (s, h = 2166136261) => { for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); } return h >>> 0; };
  const fnvb = (u, h = 2166136261) => { for (let i = 0; i < u.length; i++) { h ^= u[i]; h = Math.imul(h, 16777619); } return h >>> 0; };
  const msgs = [], statuses = [], last = {};
  const leaves = (o, p, num, str) => {
    if (o == null) return;
    if (typeof o === 'number') num[p] = o;
    else if (typeof o === 'string' || typeof o === 'boolean') str[p] = String(o);
    else if (Array.isArray(o)) { if (o.length <= 64) o.forEach((v, i) => leaves(v, p + '[' + i + ']', num, str)); else num[p + '.length'] = o.length; }
    else if (typeof o === 'object') for (const k in o) leaves(o[k], p ? p + '.' + k : k, num, str);
  };
  const h0 = handle;
  handle = function (h, body) {
    try {
      if (h.view === 'status') statuses.push({t: performance.now(), state: h.state, message: h.message || ''});
      else if (h.view !== 'session') {
        const {packet, ...rest} = h, num = {}, str = {};       // packet: the arrival counter, not the data
        const {t: stamp, ...data} = rest;                     // t: the stream time it was sent at, not the data
        leaves(data, '', num, str);                           // (a time that only grows would read as an accumulation)
        let dh = 0;
        if (body) {
          const u = new Uint8Array(body.buffer, body.byteOffset, body.byteLength); dh = fnvb(u);
          if (body instanceof Float32Array) { let s = 0, q = 0, n = 0; for (const v of body) if (Number.isFinite(v)) { s += v; q += v * v; n++; }
            num['body.mean'] = n ? s / n : 0; num['body.rms'] = n ? Math.sqrt(q / n) : 0; num['body.finite'] = n / body.length; }
          else { let s = 0; for (const v of u) s += v; num['body.mean'] = s / u.length; }
          num['body.length'] = body.length;
          const kv = (h.block || '?') + '/' + h.view + (h.series == null ? '' : '#' + h.series), prev = last[kv];   // a series against its own last
          if (body instanceof Float32Array) { let r = 0, d = 0;
            for (let i = 1; i < body.length; i++) { const x = Math.abs(body[i] - body[i - 1]); if (Number.isFinite(x)) r += x; }
            num['body.rough'] = r / Math.max(1, body.length - 1);
            if (prev && prev.length === body.length) { for (let i = 0; i < body.length; i++) { const x = Math.abs(body[i] - prev[i]); if (Number.isFinite(x)) d += x; } num['body.delta'] = d / body.length; }
            last[kv] = body.slice(); }
        }
        msgs.push({t: performance.now(), block: h.block == null ? '?' : h.block, view: h.view, series: h.series == null ? null : String(h.series), packet, key: (fnv(JSON.stringify(data)) ^ dh) >>> 0, num, str});
        if (msgs.length > 6000) msgs.splice(0, 2000);
      }
    } catch (e) { (window.__errs ||= []).push('sweep hook: ' + e); }
    return h0.apply(this, arguments);
  };
  const vis = (e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden'; };
  const panels = () => [...document.querySelectorAll('#panels .panel[data-view]')].filter(vis);
  const pid = (p) => (p.dataset.block || '?') + '.' + (p.dataset.view || '?');
  // a text panel (no canvas) rewritten by the page: its body's DOM replaced, though the text may read the same when its
  // data moved below what the panel shows (a value to 0.1 dB); counted per panel, the header not counted
  const rewritten = new WeakMap();
  new MutationObserver((rs) => { for (const r of rs) { const e = r.target.nodeType === 1 ? r.target : r.target.parentElement;
      const p = e && e.closest && e.closest('#panels .panel[data-view]');
      if (p && !e.closest('header')) rewritten.set(p, (rewritten.get(p) || 0) + 1); } })
    .observe(document.documentElement, {childList: true, subtree: true, characterData: true});
  const rewrites = () => Object.fromEntries(panels().filter((p) => !p.querySelector('canvas')).map((p) => [pid(p), rewritten.get(p) || 0]));
  const path = (e) => { const ps = []; for (let x = e; x && x !== document.body && ps.length < 4; x = x.parentElement)
    ps.unshift(x.id ? '#' + x.id : x.tagName.toLowerCase() + (x.classList[0] ? '.' + x.classList[0] : '') + (x.dataset && x.dataset.view ? `[${x.dataset.view}]` : ''));
    return ps.join('>'); };
  // a panel's body is its canvases when it has any (a caption that moves under a frozen picture is no redraw), else its text
  function sig() { return panels().map((p) => { const cs = [...p.querySelectorAll('canvas')];
    const txt = [...p.children].filter((e) => e.tagName !== 'HEADER').map((e) => e.innerText).join('|');   // what it says, caption too
    const s = cs.length ? cs.reduce((h, c) => fnv(c.width && c.height ? c.toDataURL() : 'empty', h), fnv(txt))
      : fnv(txt + '|' + p.querySelectorAll('*').length);
    return [pid(p), p.dataset.block || '?', p.dataset.view || '?', s >>> 0]; }); }
  // the shape of what each canvas shows, a view's or a node glance's: colour changes along its middle column and row
  function feats() { const out = {}, cvs = [...panels().flatMap((p) => [...p.querySelectorAll('canvas')].map((c, i) => [pid(p) + '#' + i, c])),
      ...[...document.querySelectorAll('#graphview .node')].flatMap((n) => [...n.querySelectorAll('canvas')].map((c, i) => ['node:' + n.dataset.block + '#' + i, c]))];
    for (const [id, c] of cvs) { if (!vis(c) || !c.width || !c.height) continue; const g = c.getContext('2d'); if (!g) continue;
      const run = (d) => { let n = 0; for (let i = 4; i < d.length; i += 4) if (d[i] !== d[i - 4] || d[i + 1] !== d[i - 3] || d[i + 2] !== d[i - 2]) n++; return n; };
      out[id] = [run(g.getImageData(c.width >> 1, 0, 1, c.height).data), run(g.getImageData(0, c.height >> 1, c.width, 1).data),
                 id.startsWith('node:') ? null : id.split('#')[0].split('.').slice(1).join('.'), pic(c)]; }
    return out; }
  // the whole picture, area-averaged down to PIC x PIC grey levels (over white where it is transparent): what it shows
  const PIC = 32, small = document.createElement('canvas'); small.width = small.height = PIC;
  function pic(c) { const g = small.getContext('2d', {willReadFrequently: true}); g.fillStyle = '#fff'; g.fillRect(0, 0, PIC, PIC);
    g.imageSmoothingEnabled = true; g.imageSmoothingQuality = 'high'; g.drawImage(c, 0, 0, PIC, PIC);
    const d = g.getImageData(0, 0, PIC, PIC).data, out = new Array(PIC * PIC);
    for (let i = 0; i < out.length; i++) out[i] = Math.round(0.299 * d[4 * i] + 0.587 * d[4 * i + 1] + 0.114 * d[4 * i + 2]);
    return out; }
  function blank() { const out = [];
    for (const p of panels()) { const id = pid(p), cs = [...p.querySelectorAll('canvas')].filter(vis);
      for (const c of cs) {
        if (!c.width || !c.height) { out.push(`${id}: a canvas of size ${c.width}x${c.height}`); continue; }
        const g = c.getContext('2d'); if (!g) continue;
        const d = g.getImageData(0, 0, c.width, c.height).data; let same = true;
        for (let i = 4; i < d.length; i += 4) if (d[i] !== d[0] || d[i + 1] !== d[1] || d[i + 2] !== d[2] || d[i + 3] !== d[3]) { same = false; break; }
        if (same) out.push(`${id}: canvas ${c.width}x${c.height} all one colour rgba(${d[0]},${d[1]},${d[2]},${d[3]})`);
      }
      const body = [...p.children].filter((e) => e.tagName !== 'HEADER');
      if (!cs.length && !body.some((e) => e.innerText.trim() || e.querySelector('img,svg,canvas,video'))) out.push(`${id}: an empty view body`);
    }
    const text = document.body.innerText + '\n' + [...document.querySelectorAll('svg text')].map((t) => t.textContent).join('\n');
    const bad = text.match(/[^\n]{0,30}(\bNaN\b|\bundefined\b|\bnull\b|\[object)[^\n]{0,30}/g);
    if (bad) out.push('text: ' + bad.slice(0, 3).map((s) => JSON.stringify(s.trim())).join(' | '));
    return out; }
  function counters() { const items = [];
    for (const p of panels()) { const t = p.innerText, run = (t.match(/\brun (\d+)/) || [])[1];
      for (const m of t.matchAll(/([A-Za-z]+) (\d+) of (\d+)/g)) items.push([pid(p), m[1], +m[2], +m[3], run == null ? null : +run]);
      if (run != null) items.push([pid(p), 'run', null, null, +run]); }
    const st = (document.querySelector('#status') || {}).textContent || '';
    return {items, seq: S.header ? S.header.seq : 0, packet_s: S.header ? S.header.packet_s : null,
            thr: (document.querySelector('#throughput') || {}).textContent || '', packet: +((st.match(/packet (\d+)/) || [])[1] ?? -1)}; }
  function layout() { const out = [], W = document.documentElement.clientWidth, past = [], clip = [];
    if (document.documentElement.scrollWidth > W + 1) out.push(`the page scrolls sideways: ${document.documentElement.scrollWidth} > ${W} px`);
    for (const e of document.body.querySelectorAll('*')) {
      if (e.closest('svg') || !vis(e)) continue;
      const cs = getComputedStyle(e), p = e.parentElement;
      if (cs.position === 'fixed' || cs.position === 'absolute' || !p || p === document.body) continue;
      const pc = getComputedStyle(p);
      const content = [...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim()) || /^(CANVAS|IMG|VIDEO|INPUT|SELECT|BUTTON|TEXTAREA)$/.test(e.tagName) || e.matches('.panel');
      let scrolled = pc.overflowX !== 'visible';   // the parent clips it, or a box above scrolls sideways: contained
      for (let a = p; a && a !== document.body && !scrolled; a = a.parentElement) scrolled = /auto|scroll/.test(getComputedStyle(a).overflowX);
      if (content && !scrolled && !/^inline|contents/.test(pc.display)) {
        const r = e.getBoundingClientRect(), pr = p.getBoundingClientRect();
        if (r.right > pr.right + 1 || r.left < pr.left - 1)
          past.push(`${path(e)} ${Math.round(r.left)}..${Math.round(r.right)} past its parent ${Math.round(pr.left)}..${Math.round(pr.right)}`);
      }
      const own = [...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
      if (own && (/hidden|clip/.test(cs.overflowX) || cs.textOverflow === 'ellipsis') && e.scrollWidth > e.clientWidth + 1)
        clip.push(`${path(e)} text clipped ${e.scrollWidth} > ${e.clientWidth} px: ${JSON.stringify(e.textContent.trim().slice(0, 40))}`);
    }
    if (past.length) out.push(`${past.length} element(s) past their parent: ` + past.slice(0, 3).join('; '));
    if (clip.length) out.push(`${clip.length} text box(es) clipped: ` + clip.slice(0, 3).join('; '));
    const box = document.querySelector('#panels');
    if (box && vis(box)) {
      const bs = getComputedStyle(box), cw = box.clientWidth - parseFloat(bs.paddingLeft) - parseFloat(bs.paddingRight);
      const cg = parseFloat(bs.columnGap) || 0, rg = parseFloat(bs.rowGap) || 0, rs = panels().map((p) => p.getBoundingClientRect());
      const tops = [...new Set(rs.map((r) => Math.round(r.top)))].sort((a, b) => a - b);
      tops.forEach((t, i) => {                     // a scan line through each row: the panels it crosses fill the box
        const on = rs.filter((r) => r.top <= t + 1 && r.bottom > t + 1), used = on.reduce((a, r) => a + r.width, 0) + cg * (on.length - 1);
        if (used < cw - Math.max(8, cg + 2)) out.push(`panel row ${i + 1} not full: ${Math.round(used)} of ${Math.round(cw)} px (${on.length} panel(s))`);
        const above = rs.filter((r) => r.bottom <= t + 1);
        if (above.length && t - Math.max(...above.map((r) => r.bottom)) > rg + 8)
          out.push(`an empty band of ${Math.round(t - Math.max(...above.map((r) => r.bottom)))} px above panel row ${i + 1}`);
      });
    }
    return out; }
  return {msgs, statuses, sig, rewrites, feats, blank, counters, layout, now: () => performance.now()};
})(), true);
if (!window.__swErr) { window.__swErr = 1; window.__errs ||= [];
  window.addEventListener('error', (e) => window.__errs.push(String(e.message)));
  window.addEventListener('unhandledrejection', (e) => window.__errs.push('rejection: ' + String(e.reason)));
  const ce = console.error; console.error = function (...a) { window.__errs.push('console.error: ' + a.map(String).join(' ')); return ce.apply(this, a); }; }
"""

# A knob's control, found by the fieldset the page draws it in (knobs.js: "<block> knobs", "<block> stage: <stage>",
# "view settings"), set as a hand does and read back as it shows
WIDGET_JS = r"""
var __w = (group, name) => { const f = [...document.querySelectorAll('#knobs fieldset')].find((f) => f.dataset.group === group);
  return f && f.querySelector(`[data-knob="${name}"]`); };
var __wget = (w) => { const kind = w.dataset.kind, q = (s) => w.querySelector(s);
  if (kind === 'switch') return q('.switch').value;
  if (kind === 'buttons') return (q('.seg button.on') || {}).value;
  if (kind === 'steps') return q('.exact').value.replace(' (n/a)', '').split(' ')[0];
  if (kind === 'list') return q('select').value;
  if (kind === 'slider') return q('input[type=range]').value;
  return (q('input[type=number]') || {}).value; };
var __wset = (w, v) => { const kind = w.dataset.kind, q = (s) => w.querySelector(s);
  if (kind === 'switch') { const s = q('.switch'); return s.value === v ? null : s.click(); }
  if (kind === 'buttons') return [...w.querySelectorAll('.seg button')].find((b) => b.value === v).click();
  if (kind === 'list') { const s = q('select'); s.value = v; return s.dispatchEvent(new Event('change')); }
  if (kind === 'number') { const s = q('input[type=number]'); s.value = v; return s.dispatchEvent(new Event('change')); }
  const r = q('input[type=range]');
  if (kind === 'steps') { for (let i = +r.min; i <= +r.max; i++) { r.value = i; r.dispatchEvent(new Event('input')); if (q('.exact').value.split(' ')[0] === v) break; } }
  else r.value = v;
  r.dispatchEvent(new Event('input')); r.dispatchEvent(new Event('change')); };
"""


# A select is a visitor's click: the page counts it as interaction (presence.js), so a sweep longer than the
# page's away time is never paused as a visitor who left.
SIGNAL_TRUTH_JS = r"""
window.__truth = async (block) => {
  const bad = [], ac = (v, k) => {
    const a = v.slice(0, -k), b = v.slice(k), m = (u) => u.reduce((s, x) => s + x, 0) / u.length;
    const ma = m(a), mb = m(b); let n = 0, da = 0, db = 0;
    for (let i = 0; i < a.length; i++) { n += (a[i] - ma) * (b[i] - mb); da += (a[i] - ma) ** 2; db += (b[i] - mb) ** 2; }
    return da && db ? n / Math.sqrt(da * db) : 0;
  };
  Zoom.open(block, "envelope");
  const p = document.querySelector(".zoom-view"), steps = [...p.querySelectorAll(".zoom-step")].filter((b) => b.textContent !== "all");
  const fields = blk(block).views.envelope.fields || [], periodic = fields.filter((f) => f.period);
  for (const f of fields) if (f.end > f.start && !steps.some((b) => b.textContent === f.name)) bad.push(`no zoom step reaches the ${f.name}`);
  // drawn, once the slice the zoom asked for (web/draw.js Fine) has come back; again when a new packet overtook it
  const settle = async () => {
    for (let k = 0; k < 4; k++) {
      draw(); await Fine.settled(); await new Promise((r) => setTimeout(r, 40)); draw();
      const d = p.querySelector("canvas").drawn;
      if (d && d.bin === 1) return d;
    }
    return p.querySelector("canvas").drawn;
  };
  for (const b of steps) {
    b.click();
    let d = await settle();
    const fl = fields.find((g) => g.name === b.textContent), f = periodic.find((g) => g.name === b.textContent);
    if (!d) { bad.push(`${b.textContent}: nothing drawn`); continue; }
    if (d.bin !== 1 && !(fl && fl.end - fl.start > Fine.CAP)) bad.push(`${b.textContent}: drawn in bins of ${d.bin} samples, not one per sample`);
    if (fl && d.bin !== 1) {   // a field longer than a slice (the Data): the wheel about its middle, to the deepest zoom
      const c = p.querySelector("canvas"), r = c.getBoundingClientRect();
      for (let k = 0; k < 12; k++) c.dispatchEvent(new WheelEvent("wheel", { deltaY: -800, clientX: r.left + r.width / 2, clientY: r.top + r.height / 2, bubbles: true, cancelable: true }));
      d = await settle();
      if (d.bin !== 1) bad.push(`${fl.name}: the deepest zoom draws bins of ${d.bin} samples, not one per sample${Fine.note(block) ? " (" + Fine.note(block) + ")" : ""}`);
      else if (d.x0 < fl.start || d.x1 > fl.end) bad.push(`${fl.name}: the deepest zoom left the field (samples ${d.x0} to ${d.x1})`);
      else if (d.lo.some((u, i) => u !== d.hi[i])) bad.push(`${fl.name}: the deepest zoom draws a band, not one value per sample`);
      else {   // held while new packets arrive: the last per-sample view stays until the new packet's slice comes
        const seen = [];
        for (let k = 0; k < 15; k++) { await new Promise((r) => setTimeout(r, 300)); seen.push(p.querySelector("canvas").drawn.bin); }
        if (seen.slice(1).some((w) => w !== 1)) bad.push(`${fl.name}: the deep zoom flickers to bins as packets arrive (drawn bins ${seen.join(", ")})`);
      }
    }
    if (!f) continue;
    const s = Math.max(0, f.start + (f.guard || 0) - d.x0), e = Math.min(d.hi.length, f.end - d.x0), v = d.hi.slice(s, e);
    const best = Math.max(...Array.from({ length: f.period }, (_, i) => ac(v, i + 1)));
    if (ac(v, f.period) < Math.max(0.95, best - 1e-3)) bad.push(`${f.name}: autocorrelation ${ac(v, f.period).toFixed(3)} at its period ${f.period}, best ${best.toFixed(3)}`);
    for (let q = s; q + f.period <= e; q += f.period) {
      const lo = Math.min(...d.lo.slice(q, q + f.period)), hi = Math.max(...d.hi.slice(q, q + f.period));
      if (!(lo < 0.9 * hi)) { bad.push(`${f.name}: no dip in the period at ${q + d.x0} (${lo.toFixed(3)} of ${hi.toFixed(3)})`); break; }
    }
  }
  Zoom.close();
  return bad;
};
window.__truthRun = (block) => {
  window.__truthOut = null;
  window.__truth(block).then((r) => { window.__truthOut = r; }, (e) => { window.__truthOut = [`the check threw: ${e}`]; });
};
"""


def signal_truth_of(js, block, wait_s=30.0):
    """SIGNAL_TRUTH_JS run on one block's envelope through ``js`` (a page evaluator), its problems once it settles:
    it awaits the slices its deep zooms ask for, so it is started, then read."""
    js(SIGNAL_TRUTH_JS + f"__truthRun({json.dumps(block)})")
    end = time.monotonic() + wait_s
    while time.monotonic() < end:
        got = js("window.__truthOut")
        if got is not None:
            return got
        time.sleep(0.2)
    return [f"{block}: the signal-truth check did not finish in {wait_s:.0f} s"]
VISIT = 'window.dispatchEvent(new PointerEvent("pointerdown")); '
# Why the page holds its stream closed, when it does (presence.js): a stall names it rather than guessing.
HELD_JS = '(() => { const b = document.getElementById("presence"); return b && b.dataset.state ? b.dataset.state + ": " + b.textContent : ""; })()'


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _same(a, b) -> bool:
    if str(a) == str(b):
        return True
    try:
        return math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-12)
    except (TypeError, ValueError):
        return str(a).lower() == str(b).lower()


def _choices(k, full: bool, backends):
    """The values to set ``k`` to: every allowed one but the current (quick: the first), a bool's other, a number one
    step on (full: and its minimum and maximum). None when the knob is not set by value."""
    t, v = k.get("type"), k.get("value")
    if t in ("upload", "camera") or k.get("locked"):
        return None
    off = set(map(str, (k.get("disabled") or {}))) if isinstance(k.get("disabled"), dict) else set()
    if k.get("allowed") is not None:
        allowed = [a for a in k["allowed"] if str(a) not in off]
        if backends and set(map(str, allowed)) <= set(backends):
            return None                               # the backend select: the backend loop sweeps it
        out = [a for a in allowed if not _same(a, v)]
    elif t == "bool":
        out = [not v]
    elif k.get("min") is not None and k.get("max") is not None:
        lo, hi, st = float(k["min"]), float(k["max"]), float(k.get("step") or 1)
        nd = max(0, -int(math.floor(math.log10(st)))) if st < 1 else 0
        one = round(v + st if v + st <= hi else v - st, nd)
        out = [one] + ([lo, hi] if full else [])
        out = [int(x) if float(x).is_integer() and t == "int" else x for x in out]
        out = [x for i, x in enumerate(out) if not _same(x, v) and all(not _same(x, y) for y in out[:i])]
    else:
        return None
    return out if full else out[:1]


def _echo_names(message, k, title):
    """The server's echo of a set names the knob by its label (from the header; its words when it has none) or its
    key, and its block by the header's title (``title`` None: not asked)."""
    names = {k["name"], k["name"].replace("_", " "), str(k.get("label") or "")} - {""}
    return any(n in message for n in names) and (title is None or title in message)


def _wval(v) -> str:
    return str(v).lower() if isinstance(v, bool) else str(v)


FAR = " at its far bound"   # quick's second look at a knob: the same state, measured farther, never one more state


def _state_label(tag, owner, knob, value, full):
    """A set's state name. Quick names it by the knob alone: its one step is taken from the value the page holds when
    the sweep reaches it (what earlier steps left), so a name with the value would differ between two sweeps of one
    head; the value goes in the check's detail. Full sweeps every choice, so the value is the state."""
    return f"{tag}{owner}/{knob}={value}" if full else f"{tag}{owner}/{knob}"


def _states(labels):
    """The distinct states a sweep visited (a far-bound look is a second look at its state, not another state): the
    set two sweeps of one head must share, so a smaller count is less coverage."""
    return sorted({l[:-len(FAR)] if l.endswith(FAR) else l for l in labels})


def _far(k):
    """A number's bound farther from its value (quick's second look at a knob one step moved nothing for)."""
    if k.get("type") not in ("int", "float") or k.get("min") is None or k.get("max") is None or k.get("allowed"):
        return None
    v, lo, hi = float(k["value"]), float(k["min"]), float(k["max"])
    x = lo if abs(v - lo) > abs(hi - v) else hi
    return int(x) if k["type"] == "int" else x


def _shift(x0, x1):
    """A mean moved past 3 standard deviations of both samples (a constant moved at all), or the two samples apart:
    every value after on one side of every value before, by more than their two standard deviations (a sample that
    alternates between two levels has a wide deviation, though a set moved all of it past its range)."""
    m0, m1 = sum(x0) / len(x0), sum(x1) / len(x1)
    sd = lambda xs, mu: math.sqrt(sum((x - mu) ** 2 for x in xs) / max(1, len(xs) - 1))
    s = sd(x0, m0) + sd(x1, m1)
    apart = max(min(x0) - max(x1), min(x1) - max(x0)) > s > 0
    return apart or abs(m1 - m0) > 3 * s + 1e-9 * max(1.0, abs(m0), abs(m1)), m0, m1


MEMORY = {"count": lambda v: v, "forgetting": lambda v: 1.0 / (1.0 - v) if v < 1 else math.inf}


def _value(spec, key):
    """The header ``spec``'s value of ``<block>/<knob>`` (``views/<knob>``: a view setting), or None."""
    blk, _, name = key.partition("/")
    ks = spec["views"] if blk == "views" else next((b["knobs"] for b in spec["blocks"] if b["name"] == blk), [])
    return next((x["value"] for x in ks if x["name"] == name), None)


def _settle(spec, views):
    """The packets the averages over ``views`` take to settle at the header ``spec``'s values: the largest of the
    knobs that declare a ``memory`` over any of them (MEMORY: ``count``, the packets averaged; ``forgetting``, about
    1/(1 - value) packets) and whose effect_when holds there; 0 when none does."""
    n = 0.0
    for k in spec["views"] + [x for b in spec["blocks"] for x in b["knobs"]]:
        f, v = MEMORY.get(k.get("memory")), _num(k.get("value"))
        if f is None or v is None or not set(k.get("views") or ()) & set(views):
            continue
        if all(_same(_value(spec, key), cv) for key, cv in (k.get("effect_when") or {}).items()):
            n = max(n, f(v))
    return math.ceil(n - 1e-9) if math.isfinite(n) else 0


def _runs(ms):
    """The packet counts of the complete runs in ``ms``: a run ends where the packet index falls back."""
    out, seen, last = [], set(), None
    for m in ms:
        p = m["packet"]
        if p is None:
            continue
        if last is not None and p < last and seen:
            out.append(len(seen)); seen = set()
        seen.add(p); last = p
    return out[1:]                                  # the first may have begun before the record did


def _pictures_moved(f0, f1, views=None, skip=()):
    """A canvas's whole picture (``f[cid][3]``: PIC x PIC grey levels) moved past its own spread before the set, or "".
    ``views``: the knob's declared views, the only canvases judged; else every canvas but those of ``skip`` (the
    "<block>.<view>" panels whose data accumulates, restarted by any set). Two measures, each against the before-window's own variation:
    where it is (the after picture nearest any before picture is farther from it than twice the before pictures lie
    apart, plus PIC_FLOOR grey levels) and its texture (the mean grey step between neighbours, down and across, moved
    past 3 standard deviations of both samples and by PIC_REL of its level: a smoothing that keeps the place)."""
    dist = lambda a, b: sum(abs(x - y) for x, y in zip(a, b)) / len(a)
    def texture(p):
        n = int(round(math.sqrt(len(p))))
        return (sum(abs(p[i + n] - p[i]) for i in range(len(p) - n)) / (len(p) - n),
                sum(abs(p[i + 1] - p[i]) for i in range(len(p) - 1) if (i + 1) % n) / (len(p) - n))
    for cid in sorted({k for f in f0 for k in f} & {k for f in f1 for k in f}):
        view = next(f[cid][2] for f in f0 + f1 if cid in f)
        if (view not in views) if views is not None else (cid.split("#")[0] in skip):
            continue
        p0 = [f[cid][3] for f in f0 if cid in f and f[cid][3]]
        p1 = [f[cid][3] for f in f1 if cid in f and f[cid][3]]
        if not p0 or not p1:
            continue
        own = max([dist(a, b) for i, a in enumerate(p0) for b in p0[i + 1:]] or [0.0])
        gap = min(dist(a, b) for a in p1 for b in p0)
        if gap > 2 * own + PIC_FLOOR:
            return f"{cid} picture: {gap:.1f} grey levels from the nearest before, which lie {own:.1f} apart"
        t0, t1 = [texture(p) for p in p0], [texture(p) for p in p1]
        for i, axis in enumerate(("down", "across")):
            moved, m0, m1 = _shift([t[i] for t in t0], [t[i] for t in t1])
            if moved and abs(m1 - m0) >= PIC_REL * max(m0, m1, 1.0):
                return f"{cid} picture texture {axis}: {m0:.2f} -> {m1:.2f} grey levels a step"
    return ""


def _spread_moved(w0, w1, f0=(), f1=(), views=None, settled=()):
    """What moved past its own spread from before a set to after it, or "": a view that came or went, a text field
    constant before taking a value it never had, a number's mean (its body's level, roughness, frame-to-frame change),
    a canvas's shape (``f0``, ``f1``: colour changes along its middle column and row, of views and node glances) or its
    whole picture (_pictures_moved). A knob that declares ``views`` (the header's) is judged on those views alone: a
    move elsewhere is not its effect. A view holding a count that only grows (an accumulation, restarted by every set)
    is not evidence by its numbers; its picture is, for a knob that names it. ``settled``: views an average the header
    declares (a ``memory`` knob over them, _settle) was waited out on: their level drifting one way is the average
    sliding (a running mean over 16 packets moves a little each packet, often in one direction for five or more), not
    a count, so they are judged on their numbers. Measured 2026-12-15, views/averaging=16 from 2: tx.spectrum's mean
    rose -22.079 .. -21.953 over 5 packets and hid its frame-to-frame change falling 2.28 -> 0.23. A view sending
    several series a packet (channel.spectrum: in, out) is judged per series on its numbers: mixed, the two levels
    made one wide spread that hid a move of either."""
    if views is not None:
        w0, w1 = [m for m in w0 if m["view"] in views], [m for m in w1 if m["view"] in views]
    def by_view(ms):
        d = {}
        for m in ms:
            d.setdefault((m["block"], m["view"]), []).append(m)
        return d

    def accumulates(ms):
        return any(len(xs) >= 3 and all(b > a for a, b in zip(xs, xs[1:]))
                   for p in {p for m in ms for p in m["num"]} for xs in [[m["num"][p] for m in ms if m["num"].get(p) is not None]])
    a, b = by_view(w0), by_view(w1)
    if set(a) != set(b):
        return f"views {sorted(set(a) ^ set(b))} came or went"
    skip = {kv for kv in a if kv[1] not in settled and (accumulates(a[kv]) or accumulates(b[kv]))}
    for kv in a:
        if kv in skip:
            continue
        s0 = {}
        for m in a[kv]:
            for p, x in m["str"].items():
                s0.setdefault(p, set()).add(x)
        for m in b[kv]:
            for p, x in m["str"].items():
                if len(s0.get(p, ())) == 1 and x not in s0[p]:
                    return f"{kv[0]}.{kv[1]} {p}: {sorted(s0[p])[0]!r} -> {x!r}"
        c0, c1 = ({}, {})                         # a field cycling a fixed set (each value at least twice) on both sides
        for ms_, c in ((a[kv], c0), (b[kv], c1)):
            for m in ms_:
                for p, x in m["str"].items():
                    c.setdefault(p, {}).setdefault(x, 0)
                    c[p][x] += 1
        for p in sorted(set(c0) & set(c1)):
            if min(c0[p].values()) >= 2 and min(c1[p].values()) >= 2 and set(c0[p]) != set(c1[p]):
                return f"{kv[0]}.{kv[1]} {p}: {sorted(c0[p])} -> {sorted(c1[p])}"
        series = lambda ms_, s: [m for m in ms_ if m.get("series") == s]    # numbers: each series against its own
        for s in sorted({m.get("series") for m in a[kv]} & {m.get("series") for m in b[kv]}, key=str):
            sa, sb, tag = series(a[kv], s), series(b[kv], s), "" if s is None else f"#{s}"
            for p in sorted({p for m in sa + sb for p in m["num"]}):
                x0 = [m["num"][p] for m in sa if m["num"].get(p) is not None]
                x1 = [m["num"][p] for m in sb if m["num"].get(p) is not None]
                if not x0 or not x1:
                    if p != "body.delta":                 # needs two same-length bodies in a row
                        return f"{kv[0]}.{kv[1]}{tag} {p} came or went"
                    continue
                moved, m0, m1 = _shift(x0, x1)
                if moved:
                    return f"{kv[0]}.{kv[1]}{tag} {p}: mean {m0:.4g} -> {m1:.4g}"
    for cid in sorted({k for f in f0 for k in f} & {k for f in f1 for k in f}):
        if views is not None and next(f[cid][2] for f in f0 if cid in f) not in views:
            continue
        for i, axis in enumerate(("column", "row")):
            x0, x1 = [f[cid][i] for f in f0 if cid in f], [f[cid][i] for f in f1 if cid in f]
            moved, m0, m1 = _shift(x0, x1)
            if moved and abs(m1 - m0) >= max(2, PIC_REL * max(m0, m1)):
                return f"{cid} colour changes along its middle {axis}: {m0:.1f} -> {m1:.1f}"
    return _pictures_moved(list(f0), list(f1), views, {f"{b}.{v}" for b, v in skip})


class Sweep:
    def __init__(self, E, call, ok, mode="quick", out=None, only=None):
        self.E, self.call, self.ok, self.full, self.only = E, call, ok, mode == "full", set(only or ())
        self.out = Path(out) if out else RESULTS / "ui_sweep" / time.strftime("%Y%m%d-%H%M%S")
        self.out.mkdir(parents=True, exist_ok=True)
        self.shots, self.n_fail, self.errs_seen = [], 0, 0
        self.open, self.open_hit, self.labels = (json.loads(OPEN.read_text()) if OPEN.exists() else []), set(), set()

    # -- the page --------------------------------------------------------------------------------------------------
    def js(self, expr):
        return self.E(expr)

    def check(self, label, inv, problems, detail_ok=""):
        self.labels.add(label); rest = []
        for p in problems:                            # a known-open fault: reported, listed at the end, not counted
            i = next((i for i, o in enumerate(self.open) if label.endswith(o["state"]) and o["invariant"] == inv
                      and o["match"] in p), None)
            if i is None:
                rest.append(p); continue
            self.open_hit.add(i)
            print(f"FAIL (known open, not counted) [sweep] {label} {inv}  [{p[:200]}]", flush=True)
            self.cur_findings.append(f"{inv} (known open): {p}")
        problems = rest
        good = not problems
        self.ok(f"[sweep] {label} {inv}", good, "; ".join(problems)[:400] if problems else detail_ok)
        self.n_fail += not good
        self.cur_findings.extend(f"{inv}: {p}" for p in problems)

    def live(self, t=120):
        end = time.monotonic() + t
        while time.monotonic() < end:
            if (self.js("(document.querySelector('#status') || {}).textContent || ''") or "").startswith(("live", "replay")):
                return True
            time.sleep(0.3)
        return False

    def metrics(self, w, h, mobile):
        self.call("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=mobile)
        time.sleep(0.5)

    def spec(self):
        return json.loads(self.js("JSON.stringify({blocks: Object.values(S.spec).map((b) => ({name: b.name, title: b.title || b.name, views: b.views || [], "
                                  "note: !!b.note, knobs: S.knobs[b.name] || []})), views: S.viewKnobs || [], "
                                  "backends: [...document.querySelectorAll('#backend option')].filter((o) => !o.disabled).map((o) => o.value), "
                                  "backend: S.header ? S.header.backend : null, sel: S.sel})"))

    def await_packets(self, n, t0):
        """Wait, bounded, until ``n`` packets arrived after page time ``t0``; the count that did."""
        ps = self.js("S.header && S.header.packet_s") or 0.25
        count = (f"(() => {{ let n = 0, p = null; for (const m of __sw.msgs) if (m.t >= {t0} && m.packet != null && "
                 f"m.packet !== p) {{ n++; p = m.packet; }} return n; }})()")
        end, got = time.monotonic() + 60 + 4 * n * ps, 0
        while time.monotonic() < end and (got := self.js(count)) < n:
            time.sleep(max(0.25, ps / 2))
        return got

    def msgs_since(self, t0):
        return json.loads(self.js(f"JSON.stringify(__sw.msgs.filter((m) => m.t >= {t0}))"))

    # -- one state: liveness, blank, counters, layout at each width, the gallery, the console ------------------------
    def window(self):
        """Samples of every visible panel over ``PACKETS`` packets that arrived; (t0, signatures, counters, msgs)."""
        t0 = self.js("__sw.now()")
        ps = self.js("S.header && S.header.packet_s") or 0.25
        first = f"__sw.msgs.some((m) => m.t >= {t0} && m.packet != null)"
        wait = time.monotonic() + 120             # a set re-runs the chain first (14 s here, longer on a loaded host):
        while time.monotonic() < wait and not self.js(first):     # the window opens with the run's first packet
            time.sleep(0.5)
        sigs, cnts, end = [self.js("__sw.sig()")], [self.js("__sw.counters()")], time.monotonic() + max(25.0, 12 * ps)
        fts = [self.js("__sw.feats()")]
        r0 = self.js("__sw.rewrites()")
        while time.monotonic() < end:
            time.sleep(max(0.25, ps / 2))
            sigs.append(self.js("__sw.sig()")); cnts.append(self.js("__sw.counters()")); fts.append(self.js("__sw.feats()"))
            got = self.js(f"new Set(__sw.msgs.filter((m) => m.t >= {t0} && m.packet != null).map((m) => m.packet)).size")
            if got > PACKETS:
                break
        time.sleep(max(0.3, ps)); sigs.append(self.js("__sw.sig()"))
        self.rewrites = (r0, self.js("__sw.rewrites()"))          # the text panels the page rewrote in the window
        return t0, sigs, cnts, self.msgs_since(t0), fts

    def liveness(self, label, sigs, ms):
        problems, static, n_pk = [], [], len({m["packet"] for m in ms if m["packet"] is not None})
        if n_pk < PACKETS:
            held = self.js(HELD_JS)
            problems.append(f"the stream stalled: {n_pk} packet(s) arrived in the window"
                            + (f" (the page holds it closed: {held})" if held else ""))
        for pid, blk, view, _ in sigs[0]:
            seen = {s[3] for sig in sigs for s in sig if s[0] == pid}
            if len(seen) > 1:
                continue
            mine = [m for m in ms if m["view"] == view and m["block"] in (blk, "?")]
            keys = {m["key"] for m in mine}
            empty = [m for m in mine[-2:] if m["num"].get("shape[0]") == 0]
            if len(keys) > 1 and len(empty) == 2 == len(mine[-2:]):
                static.append(f"{pid} static by its data (its last messages are empty)")
            elif len(keys) > 1 and (r := getattr(self, "rewrites", None)) and pid in r[1] and r[1][pid] > r[0].get(pid, 0):
                static.append(f"{pid} rewritten {r[1][pid] - r[0].get(pid, 0)} time(s) to the same text "
                              f"(its {len(keys)} messages differ below what it shows)")
            elif len(keys) > 1:
                lv = {k: (round(v, 4) if isinstance(v, float) else v) for k, v in list(mine[-1]["num"].items())[:6]}
                problems.append(f"{pid}: its data changed ({len(keys)} distinct messages, the last {lv}) but the panel never redrew")
            elif not mine and n_pk >= PACKETS:
                problems.append(f"{pid}: never redrew, and no message for it in {n_pk} packets")
            elif mine:
                static.append(f"{pid} static by its data ({len(mine)} identical messages)")
        self.check(label, "liveness", problems, "; ".join(static) or f"{len(sigs[0])} panel(s) redrew over {n_pk} packets")

    def counters(self, label, cnts):
        problems, last = [], {}
        for c in cnts:
            for pid, word, k, n, run in c["items"]:
                if k is not None and k > n:
                    problems.append(f"{pid}: '{word} {k} of {n}'")
                if run is not None and run > c["seq"]:
                    problems.append(f"{pid}: run {run} past the page's session counter {c['seq']}")
                key = (pid, word)
                if key in last:
                    k0, n0, r0 = last[key]
                    if run is not None and r0 is not None and run < r0:
                        problems.append(f"{pid}: run {r0} -> {run}")
                    if k is not None and run is not None and run == r0 and n == n0 and k < k0:
                        problems.append(f"{pid}: '{word} {k0} of {n0}' -> '{word} {k} of {n}' within run {run}")
                last[key] = (k, n, run)
            m = re.search(r"1x = ([0-9.e+-]+) packets/s", c["thr"])
            if m and c["packet_s"] and not math.isclose(float(m.group(1)), 1 / c["packet_s"], rel_tol=2e-3):
                problems.append(f"'1x = {m.group(1)} packets/s' but the header's packet_s is {c['packet_s']}")
        seqs = [(c["seq"], c["packet"]) for c in cnts if c["packet"] >= 0]
        for (s0, p0), (s1, p1) in zip(seqs, seqs[1:]):
            if s1 == s0 and p1 < p0 and p0 - p1 > 1:     # a run's packets arrive in order (one late by one is jitter)
                problems.append(f"the status packet {p0} -> {p1} within run {s0}")
        self.check(label, "counters", sorted(set(problems))[:6])

    def state(self, label):
        """Every check of the page as it is now; the PNG at each width; the console since the last state."""
        self.cur_findings, shots = [], []
        self.metrics(*WIDTHS[0])
        t0, sigs, cnts, ms, fts = self.window()
        self.liveness(label, sigs, ms)
        self.check(label, "blank", self.js("__sw.blank()"))
        self.counters(label, cnts)
        for w, h, mobile in WIDTHS:
            self.metrics(w, h, mobile)
            lay = self.js("__sw.layout()")
            self.check(label, f"layout@{w}", lay)
            if self.full or w == WIDTHS[0][0] or lay or label.endswith("=as loaded"):   # quick: the phone PNG when it says something
                shots.append(self.shot(label, w))
        self.metrics(*WIDTHS[0])
        errs = self.js("window.__errs || []")[self.errs_seen:]
        self.errs_seen += len(errs)
        self.check(label, "console", [e[:160] for e in errs])
        self.shots.append((label, shots, list(self.cur_findings)))
        return t0, ms, fts

    def shot(self, label, w):
        m = self.call("Page.getLayoutMetrics")
        size = m.get("cssContentSize") or m.get("contentSize")
        h = min(int(size["height"]), 6000)
        r = self.call("Page.captureScreenshot", format="png", captureBeyondViewport=True,
                      clip=dict(x=0, y=0, width=w, height=h, scale=1))
        name = re.sub(r"[^A-Za-z0-9._=-]+", "_", label).strip("_")[:120] + f"@{w}.png"
        p = self.out / name
        p.write_bytes(base64.b64decode(r.get("data", "")))
        return p.name

    # -- one set ----------------------------------------------------------------------------------------------------
    def put(self, block, group, name, value):
        """Set a knob through its control and wait for the server's answer, with no check (a condition, a restore)."""
        self.js(VISIT + f"select({json.dumps(block)})"); time.sleep(0.3)
        n = self.js("__sw.statuses.length")
        if not self.js(WIDGET_JS + f"(() => {{ const w = __w({json.dumps(group)}, {json.dumps(name)}); if (!w) return false;"
                       f" __wset(w, {json.dumps(_wval(value))}); return true; }})()"):
            return False
        end = time.monotonic() + 150
        while time.monotonic() < end and not self.js(f"__sw.statuses.slice({n}).some((s) => s.state !== 'processing')"):
            time.sleep(0.4)
        self.live(); time.sleep(0.5)
        return True

    def _title_of(self, block, group):
        """The block title the server's echo names: the header's, or None for a view setting (no block in the header)."""
        if group == "view settings":
            return None
        return next((b["title"] for b in self.spec()["blocks"] if b["name"] == block), block)

    def where(self, key, spec):
        """``<block>/<knob>`` (``views/<knob>``: a view setting): (the block to select, its control's group, the knob)."""
        blk, _, name = key.partition("/")
        if blk == "views":
            return self.plain, "view settings", next((x for x in spec["views"] if x["name"] == name), None)
        kk = next((x for b in spec["blocks"] if b["name"] == blk for x in b["knobs"] if x["name"] == name), None)
        return blk, (f"{blk} stage: {kk['stage']}" if kk and kk.get("stage") else f"{blk} knobs"), kk

    def set(self, block, group, k, value, w0, label, f0=(), far=None, fresh=True):
        """Set ``k`` to ``value`` through its control; the knob invariant, then the state's. A view setting whose views
        keep an average (_settle) is judged in the steady state on both sides: the before-window taken once the
        average at the values before has settled (``fresh``; the farther-bound look keeps the first look's), the
        after-window once the longer of the two settles has passed since the server's answer."""
        name = k["name"]
        n0 = _settle(self.spec(), k["views"]) if k.get("views") else 0
        if n0 and fresh:
            self.await_packets(n0, self.js("__sw.now()"))
            _, _, _, w0, f0 = self.window()
        n_st = self.js("__sw.statuses.length")
        found = self.js(WIDGET_JS + f"(() => {{ const w = __w({json.dumps(group)}, {json.dumps(name)}); if (!w) return false;"
                        f" __wset(w, {json.dumps(_wval(value))}); return true; }})()")
        if not found:
            self.cur_findings = []
            self.check(label, "knob", [f"no control for {group}/{name} on screen"])
            return None
        t_set, echo, end = self.js("__sw.now()"), None, time.monotonic() + 150
        while time.monotonic() < end:
            st = self.js(f"__sw.statuses.slice({n_st}).filter((s) => s.state !== 'processing')")
            if st:
                echo = st[-1]
                break
            time.sleep(0.4)
        self.live(); time.sleep(0.5)
        t_echo = self.js("__sw.now()")
        t0, ms, fts = self.state(label)
        problems = []
        if echo is None:
            problems.append("no answer from the server to the set")
        elif echo["state"] == "refused" or not _echo_names(echo["message"], k, self._title_of(block, group)):
            problems.append(f"the server's answer: {echo['state']} {echo['message'][:100]!r}")
        spec = self.spec()
        knobs = spec["views"] if group == "view settings" else next((b["knobs"] for b in spec["blocks"] if b["name"] == block), [])
        hk = next((x for x in knobs if x["name"] == name), None)
        loop = bool(hk and hk.get("loop"))           # the loop moves it on by itself each run: at or past the value set
        onward = lambda x: loop and _num(x) is not None and _num(value) is not None and _num(x) >= _num(value)
        if hk is None or not (_same(hk.get("value"), value) or onward(hk.get("value"))):
            problems.append(f"the header's {name} is {None if hk is None else hk.get('value')!r}, not {value!r}")
        shown = self.js(WIDGET_JS + f"(() => {{ const w = __w({json.dumps(group)}, {json.dumps(name)}); return w ? __wget(w) : null; }})()")
        if shown is None or not (_same(shown, value) or onward(shown)
                                 or (isinstance(value, bool) and str(shown).lower() == str(value).lower())):
            problems.append(f"the control shows {shown!r}, not {value!r}")
        views = (hk or k).get("views")                # the views it shapes: judged there alone
        settled = set(views) if views and _settle(spec, views) else set()     # an average over them, waited out
        n1 = max(n0, _settle(spec, views)) if views else 0
        if n1:                                        # an average: judged once it has settled at the values after
            got = self.await_packets(n1, t_echo)
            _, _, _, ms, fts = self.window()
        moved = (_spread_moved(w0, [m for m in ms if m["t"] >= t_echo], f0, fts, views, settled) if w0
                 else "no window before")
        if n1 and moved:
            moved = f"settled over {got} packets (>= {n1}): {moved}"
        if not moved and views is None:                                 # a run's shape (never for a view setting: an unrelated run change is no effect of it): wait out two run boundaries, then count its packets
            end = time.monotonic() + 60
            while time.monotonic() < end and len(_runs(self.msgs_since(t_echo))) < 1:
                time.sleep(1)
            r0, r1 = _runs(self.msgs_since(0)) , _runs(self.msgs_since(t_echo))
            r0 = _runs([m for m in self.msgs_since(0) if m["t"] < t_set])
            if r0 and r1 and r0[-1] != r1[-1]:
                moved = f"a run's packets: {r0[-1]} -> {r1[-1]}"
        if not moved and far is not None and not problems:   # one step below the noise: the farther bound decides
            self.check(label, "knob", [], f"echo {echo['message'][:60]!r}; nothing moved at one step: measured at {far}")
            self.set(block, group, {**k, "value": value}, far, w0, label + FAR, f0, fresh=False)
            self.put(block, group, name, value)
            _, _, _, ms2, ft2 = self.window()
            return ms2, ft2
        if not moved:
            problems.append(("no view's data moved past its spread before the set" if views is None else
                             f"nothing of its views {views} moved past its spread before the set") +
                            (f" (under its effect_when {k['effect_when']})" if k.get("effect_when") else ""))
        before = len(self.cur_findings)
        self.check(label, "knob", problems, f"set to {value}: " + (f"echo {echo['message'][:60]!r}; {moved}" if echo else str(moved)))
        self.shots[-1] = (self.shots[-1][0], self.shots[-1][1], self.shots[-1][2] + self.cur_findings[before:])
        return [m for m in ms if m["t"] >= t_echo], fts

    # -- the sweep --------------------------------------------------------------------------------------------------
    def switch(self, be):
        if self.js("S.header && S.header.backend") == be:
            return True
        seq = self.js("S.header ? S.header.seq : 0")
        self.js(f"document.querySelector('#backend').value = {json.dumps(be)}; document.querySelector('#backend').dispatchEvent(new Event('change'))")
        end = time.monotonic() + 150
        while time.monotonic() < end:
            if self.js(f"!!S.header && S.header.seq > {seq} && S.header.backend === {json.dumps(be)}"):
                return self.live()
            time.sleep(0.5)
        return False

    def run(self):
        t_start = time.monotonic()
        self.js(PAGE_JS)
        self.errs_seen = len(self.js("window.__errs || []"))
        was = self.js("[innerWidth, innerHeight, S.sel]")
        first = self.spec()
        backends = first["backends"] if self.full else [first["backend"]]
        try:
            for be in backends:
                if not self.switch(be):
                    self.cur_findings = []
                    self.check(f"{be}/backend={be}", "knob", [f"the switch to {be} never brought its header"])
                    continue
                self.one_backend(be)
                self.signal_truth(be)
        finally:
            self.call("Emulation.setDeviceMetricsOverride", width=was[0], height=was[1], deviceScaleFactor=1, mobile=False)
            if was[2]:
                self.js(VISIT + f"select({json.dumps(was[2])})")
            self.gallery()
        for i, o in enumerate(self.open):              # the known-open list, and an entry that no longer fires
            hit = i in self.open_hit
            print(f"[sweep] known open: {o['state']} {o['invariant']} ({o['match']!r}): {'still fails' if hit else 'did not fire'}"
                  f" -- {o['why']}", flush=True)
            if not hit and any(l.endswith(o["state"]) for l in self.labels):
                self.ok(f"[sweep] known open {o['state']} {o['invariant']} no longer fails", False,
                        f"remove it from {OPEN.name}")
                self.n_fail += 1
        states = _states(l for l, _, _ in self.shots)
        print(f"[sweep] {len(states)} state(s) ({len(self.shots) - len(states)} further look(s)), {self.n_fail} failing check(s), {time.monotonic() - t_start:.0f} s; "
              f"gallery {self.out / 'index.html'}", flush=True)
        return self.n_fail

    def signal_truth(self, be):
        """Signal truth (skill section 0d): every envelope panel opened large at each field-exact zoom step it offers
        is drawn one value per sample (a field longer than a slice, the Data, at the wheel's deepest zoom into it), keeps the field's period from the model's table (autocorrelation at the period
        the highest, past 0.95) and shows its dips (the band's minimum under its maximum in each period)."""
        for name in self.js("Object.keys(S.blocks).filter((b) => S.blocks[b].views.envelope)") or []:
            self.js(VISIT + f"select({json.dumps(name)})"); time.sleep(0.5)
            got = signal_truth_of(self.js, name)
            self.check(f"{be}/{name}/envelope", "signal truth", got or [], "every field, the Data too, sample by sample")

    def one_backend(self, be):
        spec = self.spec()
        tag = f"{be}:" if self.full else ""
        blocks = [b for b in spec["blocks"] if not self.only or b["name"] in self.only]
        plain = self.plain = next((b["name"] for b in spec["blocks"] if not b["note"]), None)
        for b in blocks + ([{"name": plain, "views_knobs": True}] if plain and (not self.only or "views" in self.only) else []):
            name = b["name"]
            self.js(VISIT + f"select({json.dumps(name)})"); time.sleep(0.8)
            if b.get("views_knobs"):
                knobs, group, owner = self.spec()["views"], "view settings", "views"
                _, w0, f0 = self.state(f"{tag}views/*=as loaded")
            else:
                _, w0, f0 = self.state(f"{tag}{name}/*=as loaded")
                knobs, owner = next((x["knobs"] for x in self.spec()["blocks"] if x["name"] == name), []), name
                group = None
            restore = []                              # quick: the block's knobs put back as loaded when it is done
            for k0 in knobs:
                now = self.spec()                         # the header as it is now: a set may take a knob away
                k0 = next((x for x in (now["views"] if group else next((y["knobs"] for y in now["blocks"] if y["name"] == name), []))
                           if x["name"] == k0["name"]), None)
                if k0 is None:
                    continue
                if group and k0.get("views"):             # a block lists only the settings of the views it draws
                    shows = next((y["name"] for y in now["blocks"] if set(y.get("views") or ()) & set(k0["views"])), name)
                    if shows != name:                     # the before-window is of the block the set is judged on
                        name = shows
                        self.js(VISIT + f"select({json.dumps(name)})"); time.sleep(0.8)
                        _, _, _, w0, f0 = self.window()
                g = group or (f"{name} stage: {k0['stage']}" if k0.get("stage") else f"{name} knobs")
                vals = _choices(k0, self.full, spec["backends"])
                if not vals:
                    continue
                if not self.full:
                    restore.append((name, g, k0["name"], k0["value"]))
                undo = []
                for key, cv in (k0.get("effect_when") or {}).items():     # the condition its effect needs, set first
                    cb, cg, ck = self.where(key, self.spec())
                    if ck is not None and _same(ck["value"], cv):     # it holds already: nothing to set
                        continue
                    if ck is None or not self.put(cb, cg, ck["name"], cv):
                        self.cur_findings = []
                        self.check(f"{tag}{owner}/{k0['name']}", "knob", [f"its effect_when names {key}, not on screen"])
                        continue
                    undo.append((cb, cg, ck["name"], ck["value"]))
                if undo:
                    self.js(VISIT + f"select({json.dumps(name)})"); time.sleep(0.3)
                    _, _, _, w0, f0 = self.window()
                for v in vals:
                    self.js(VISIT + f"select({json.dumps(name)})"); time.sleep(0.3)
                    got = self.set(name, g, k0, v, w0, _state_label(tag, owner, k0["name"], v, self.full), f0,
                                   None if self.full else _far(k0))
                    if got:
                        w0, f0 = got
                for cb, cg, ck, cv in reversed(undo):             # its condition put back: the next knob is judged alone
                    self.put(cb, cg, ck, cv)
                if undo:
                    self.js(VISIT + f"select({json.dumps(name)})"); time.sleep(0.3)
                    _, _, _, w0, f0 = self.window()
                if self.full:                         # back to where it was, so each knob is judged alone
                    self.js(WIDGET_JS + f"(() => {{ const w = __w({json.dumps(g)}, {json.dumps(k0['name'])}); if (w) __wset(w, "
                            f"{json.dumps(str(k0['value']).lower() if isinstance(k0['value'], bool) else str(k0['value']))}); }})()")
                    time.sleep(1.5); self.live(); time.sleep(1)
                    w0, f0 = self.msgs_since(self.js("__sw.now()") - 3000), ()
            for rb, rg, rk, rv in reversed(restore):  # the next block is judged on the chain as loaded, not as this one left it
                self.put(rb, rg, rk, rv)
            if restore:
                time.sleep(1.5); self.live(); time.sleep(1)

    def gallery(self):
        rows = []
        for label, shots, findings in self.shots:
            imgs = "".join(f'<a href="{html.escape(s)}"><img src="{html.escape(s)}" loading="lazy"></a>' for s in shots)
            notes = "".join(f"<li>{html.escape(f)}</li>" for f in findings) or "<li class=ok>no finding</li>"
            rows.append(f'<figure class="{"bad" if findings else "good"}"><figcaption><b>{html.escape(label)}</b><ul>{notes}</ul>'
                        f"</figcaption>{imgs}</figure>")
        (self.out / "index.html").write_text(
            "<!DOCTYPE html><meta charset=utf-8><title>UI sweep</title><style>body{font:13px sans-serif;margin:16px}"
            "figure{display:inline-block;vertical-align:top;margin:6px;padding:6px;border:1px solid #ccc;width:420px}"
            "figure.bad{border-color:#c33}img{max-width:300px;max-height:260px;margin:2px;border:1px solid #eee}"
            "img+img{max-width:100px}li.ok{color:#393}ul{padding-left:16px;margin:4px 0}</style>"
            f"<h1>UI sweep: {len(_states(l for l, _, _ in self.shots))} states, {sum(1 for s in self.shots if s[2])} with findings</h1>" + "".join(rows))
        (self.out / "findings.json").write_text(json.dumps([{"state": l, "shots": s, "findings": f} for l, s, f in self.shots], indent=1))


def sweep(E, call, ok, mode="quick", out=None, only=None):
    """Run the sweep on the page ``E`` evaluates in (``call``: its DevTools method call; ``ok(name, cond, detail)``:
    the audit's check); the number of failing checks."""
    return Sweep(E, call, ok, mode, out, only).run()
