# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The MAC insides for tests/ui_audit.py (kept apart so that file does not grow): on the image run, the MAC TX ("mac")
and the MAC RX ("mac_rx") each open into their stages in two labelled layer bands (high and low MAC), every stage
shows views, a header grid carries its layer column, the channel-access timeline draws its lanes, a code card opens,
and no RTL trace is offered. ``E`` evaluates JavaScript in the page, ``ok`` records a check."""
import time

# block -> (stage count, band order, the stage whose code card is checked, a name its card defines)
BLOCKS = {"mac": (8, ["high", "low"], "fragment_tx", "def fragment"),
          "mac_rx": (10, ["low", "high"], "defragment", "def app_check")}

# each band: its layer, label, and whether every stage of that layer sits inside its rectangle
BANDS_JS = """(() => {
  const out = [];
  for (const b of document.querySelectorAll('#sub-layers .sub-layer')) {
    const r = b.querySelector('rect'), y0 = +r.getAttribute('y'), y1 = y0 + +r.getAttribute('height');
    const mine = Sub.graph().nodes.filter((n) => n.layer === b.dataset.layer).map((n) => n.id);
    const inside = mine.every((id) => {
      const g = document.querySelector(`.sub-node[data-name="${id}"]`);
      const y = g && +g.getAttribute('transform').match(/,([-\\d.]+)\\)/)[1];
      return g && y >= y0 && y <= y1;
    });
    out.push({layer: b.dataset.layer, label: b.querySelector('text').textContent, n: mine.length, inside});
  }
  return out;
})()"""


def _pick(E, stage):
    E("document.querySelector('#in-name').textContent = ''")
    E(f"Sub.pick('{stage}')")
    for _ in range(30):
        time.sleep(0.5)
        if E("document.querySelector('#in-name').textContent"):
            return True
    return False


def mac_insides(E, ok, be):
    for block, (count, order, coded, defines) in BLOCKS.items():
        E(f"document.querySelector('.node[data-block=\"{block}\"] .open:not(.code-toggle)').click()"); time.sleep(3)
        ok(f"[{be}] {block} inside opens", not E("document.querySelector('#inside').hidden") and
           E("document.querySelectorAll('.sub-node').length") == count, E("document.querySelector('#in-title').textContent"))
        bands = E(BANDS_JS) or []
        ok(f"[{be}] {block}: two labelled layer bands, each stage inside its band",
           [b["layer"] for b in bands] == order and all(b["label"] and b["n"] and b["inside"] for b in bands),
           str(bands)[:200])
        stages = E("Sub.graph().nodes.map((n) => n.id)") or []
        empty = [s for s in stages if not (_pick(E, s) and E("document.querySelectorAll('#in-panels .panel').length"))]
        ok(f"[{be}] {block}: every stage shows its views", len(stages) == count and not empty, f"no views: {empty}")
        if block == "mac":
            _pick(E, "mpdu")
            cols = E("[...document.querySelectorAll('#in-panels table.grid')].map((t) => "
                     "[...t.querySelectorAll('thead th')].map((th) => th.textContent))") or []
            ok(f"[{be}] mac: the MAC header grid has a layer column",
               ["field", "value", "bits/octets", "layer"] in cols, str(cols)[:160])
            _pick(E, "access")
            time.sleep(0.5)
            tl = E("(() => { const c = [...document.querySelectorAll('#in-panels canvas')].find((c) => c.dataset.lanes);"
                   " return c ? {lanes: +c.dataset.lanes, segs: +c.dataset.segs, w: c.width} : null; })()")
            ok(f"[{be}] mac: the channel-access timeline draws its lanes",
               bool(tl) and tl["lanes"] == 3 and tl["segs"] > 0 and tl["w"] > 0, str(tl))
        E(f"document.querySelector('.sub-node[data-name=\"{coded}\"] .sub-code-btn')"
          ".dispatchEvent(new MouseEvent('click', {bubbles: true}))"); time.sleep(1.5)
        ok(f"[{be}] {block}: stage code card", defines in (E("document.querySelector('#sub-code').textContent") or ""))
        E("document.querySelector('#sub-code button').click()")
        ok(f"[{be}] {block} offers no trace", E("document.querySelector('#in-trace').hidden") and
           E("document.querySelector('#in-lease').hidden"))
        E("document.querySelector('#in-close').click()"); time.sleep(0.5)
        ok(f"[{be}] {block} inside closes", E("document.querySelector('#inside').hidden"))
