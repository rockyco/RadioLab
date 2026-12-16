# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The glance contract on the page (radiolab.flow.live), for tests/ui_audit.py: every graph node draws its glance
(a canvas with drawn pixels), none shows a note in its place, and no tile text of an open block's stage graph runs
past its tile. Names no block: it reads the nodes the page drew."""
import time

# a glance is drawn when its canvas holds at least two opaque colours, or one colour drawn as marks (opaque on more
# than none and less than nearly all of it: a clean link's all-pass packet tiles are one green), or when the node says
# in words why the backend gives none (review 3, finding 1: a withheld view left a grey box); a blank canvas or a flat
# fill of one colour is not a glance
DRAWN = """[...document.querySelectorAll('#graphview .node')].filter((n) => {
  const why = n.querySelector('.mini-why');
  if (why && !why.hidden && why.textContent.trim()) return false;
  const c = n.querySelector('canvas.mini');
  if (!c || c.hidden || !c.width || !c.height) return true;
  const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data, seen = new Set();
  let opaque = 0;
  for (let i = 0; i < d.length; i += 4) if (d[i + 3] > 128) { opaque++; if (seen.size < 2) seen.add((d[i] << 16) | (d[i + 1] << 8) | d[i + 2]); }
  const marks = opaque > 0 && opaque < 0.97 * c.width * c.height;
  return !(seen.size >= 2 || (seen.size === 1 && marks)); }).map((n) => n.dataset.block)"""
# the badges name what is shown: no badge claims a basis for a view the backend withholds, and the glance's badge is
# the view its canvas draws
BADGES = """[...document.querySelectorAll('#graphview .node')].flatMap((n) => {
  const b = n.dataset.block, held = (S.blocks[b] || {}).held || {}, c = n.querySelector('canvas.mini'), out = [];
  for (const s of n.querySelectorAll('.badge')) {
    const v = s.dataset.view || s.textContent.split(' · ')[0];
    if (held[v] && !s.textContent.endsWith('withheld')) out.push(`${b}: ${s.textContent} (withheld: ${held[v]})`); }
  const first = n.querySelector('.badge'), fv = first && (first.dataset.view || first.textContent.split(' · ')[0]);
  if (c && !c.hidden && fv && c.dataset.view !== fv) out.push(`${b}: glance ${c.dataset.view || '?'}, first badge ${fv}`);
  return out; })"""
NOTE_FIRST = """[...document.querySelectorAll('#graphview .node')].filter((n) => {
  const p = n.querySelector('.node-note'), c = n.querySelector('canvas.mini');
  return p && (!c || c.hidden || !(c.compareDocumentPosition(p) & Node.DOCUMENT_POSITION_FOLLOWING)); })
  .map((n) => n.dataset.block)"""
OVERFLOW = """[...document.querySelectorAll('#subsvg .sub-node')].flatMap((g) => {
  const box = (t) => (t.closest('.sub-mini') ? t.closest('.sub-mini').querySelector('rect') : g.querySelector('rect'));
  return [...g.querySelectorAll('text')].filter((t) => {
    if (t.closest('.sub-code-btn,.sub-tune') || !t.textContent) return false;
    const a = t.getBoundingClientRect(), b = (t.closest('.mini-unused') || box(t)).getBoundingClientRect();
    return a.left < b.left - 0.5 || a.right > b.right + 0.5; }).map((t) => g.dataset.name + ': ' + t.textContent); })"""


def shown(E, ok, where=""):
    """Every node shows a glance or its reason, and its badges name what is shown (run under each backend)."""
    blank = E(DRAWN) or []
    ok(f"[glance]{where} every node draws its glance or says why not", not blank, ", ".join(blank))
    wrong = E(BADGES) or []
    ok(f"[glance]{where} the badges name what each glance shows", not wrong, "; ".join(wrong)[:300])


def glances(E, ok):
    time.sleep(2)
    shown(E, ok)
    noted = E(NOTE_FIRST) or []
    ok("[glance] no node shows a note in place of its glance", not noted, ", ".join(noted))
    for block in E("[...document.querySelectorAll('#graphview .node .open:not(.code-toggle)')].map((o) => o.closest('.node').dataset.block)") or []:
        E(f"document.querySelector('.node[data-block=\"{block}\"] .open:not(.code-toggle)').click()"); time.sleep(3)
        over = E(OVERFLOW) or []
        ok(f"[glance] {block}: no stage tile text overflows its tile", not over, "; ".join(over)[:200])
        E("document.querySelector('#in-close').click()"); time.sleep(0.5)
