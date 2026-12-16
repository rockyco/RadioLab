# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Every block of the main flowgraph in sight at the audit's viewport (1440 x 1000), for tests/ui_audit.py (kept apart so
that file does not grow): no block reaches past the graph view's right edge or below the window's first screen, the
view does not scroll sideways, no node's title is cut, no two nodes overlap. Checked on the default chain, on every
vetted preset (picked from the graph bar) and, where Apply runs (demo), on the longest chain the registry composes:
the default chain with its channel split into every channel block the registry has, in series. The check proves it can
fail on each run: one node moved past the right edge must be reported, and a relayout must bring it back; and a
relayout asked for while an inside view hides the graph must leave it laid out for its width once it shows again.
``E`` evaluates JavaScript in the page, ``ok`` records a check; ``settle`` is the audit's own wait."""
import json
import time

from ui_audit_presets import AGREES, SHOWN, _files, _pick, _until

# the boxes the check reads: each node against the graph view and the window, scrolled to the top first
GEOM = r"""(() => { scrollTo(0, 0); const view = document.querySelector('#graphview'), v = view.getBoundingClientRect();
  const right = v.left + view.clientWidth, ns = [...view.querySelectorAll('.node')].map(n => [n.dataset.block, n.getBoundingClientRect(), n]);
  const hit = (p, q) => p.left < q.right - 1 && p.right > q.left + 1 && p.top < q.bottom - 1 && p.bottom > q.top + 1;
  return {n: ns.length, scroll: view.scrollWidth - view.clientWidth,
    off: ns.filter(([, r]) => r.left < v.left || r.right > right + 0.5 || r.top < v.top || r.bottom > innerHeight)
           .map(([b, r]) => `${b} [${Math.round(r.left)},${Math.round(r.top)},${Math.round(r.right)},${Math.round(r.bottom)}]`),
    cut: ns.filter(([, , n]) => { const t = n.querySelector('header b'); return t.scrollWidth > t.clientWidth + 1; }).map(([b]) => b),
    overlap: ns.flatMap(([a, p], i) => ns.slice(i + 1).filter(([, q]) => hit(p, q)).map(([b]) => `${a}/${b}`)),
    view: [Math.round(v.left), Math.round(v.top), Math.round(right), innerHeight]}; })()"""


def _fits(E, ok, where):
    g = E(GEOM) or {}
    good = g.get("n", 0) > 0 and g.get("scroll", 1) <= 0 and not g.get("off") and not g.get("cut") and not g.get("overlap")
    ok(f"[fit] {where}: all {g.get('n')} blocks in sight, none cut or overlapping", good,
       f"off {g.get('off')} cut {g.get('cut')} overlap {g.get('overlap')} sideways {g.get('scroll')} view {g.get('view')}")
    return g


def longest_chain() -> dict:
    """The default chain with its channel replaced by every channel block of the registry (one c64 in, one c64 out of
    the channel's own rate), in series: the chain with the most blocks the profile composes."""
    from radiolab.demos.wifi_blocks import REGISTRY, default_chain
    chain, ch = default_chain(), REGISTRY.get("channel")
    sig = lambda k: ([(p.dtype, p.rate_hz) for p in k.inputs], [(p.dtype, p.rate_hz) for p in k.outputs])
    split = [k for k in REGISTRY.kinds if k.name != "channel" and sig(k) == sig(ch)]
    feed = next(e for e in chain["edges"] if e["dst"].split(".")[0] == "channel")
    out = [e for e in chain["edges"] if e["src"].split(".")[0] == "channel"]
    edges = [e for e in chain["edges"] if "channel" not in (e["src"].split(".")[0], e["dst"].split(".")[0])]
    prev = feed["src"]
    for k in split:
        edges.append({"src": prev, "dst": f"{k.name}.{k.inputs[0].name}"})
        prev = f"{k.name}.{k.outputs[0].name}"
    edges += [{"src": prev, "dst": e["dst"]} for e in out]
    blocks = [b for b in chain["blocks"] if b["name"] != "channel"] + [{"name": k.name, "kind": k.name} for k in split]
    return {**chain, "title": "every channel block", "blocks": blocks, "edges": edges}


def fit(E, ok, tier, settle):
    settle(120)
    g = _fits(E, ok, "the default chain")
    # the check can fail: a node moved past the right edge is reported, and a relayout brings it back
    # moved and measured in one evaluation: a session message between two calls may redraw the graph and put the node
    # back (seen under the open receiver, twice: [] -> []), and then the check proves nothing about itself
    bad = E("(() => { const v = document.querySelector('#graphview'), n = v.querySelector('.node'); "
            "n.style.left = v.clientWidth + 'px'; return " + GEOM + "; })()") or {}
    E("Graph.relayout(); Graph.rebuild(); Graph.edges()")
    again = E(GEOM) or {}
    ok("[fit] the check fails on a node moved off the canvas, and a relayout brings it back",
       len(bad.get("off") or []) == 1 and not again.get("off"), f"{bad.get('off')} -> {again.get('off')}")
    # laid out while hidden (an inside view open, the graph has no width): shown again, it is laid out for its width
    E("document.querySelector('.node[data-block=\"rx\"] .open:not(.code-toggle)').click()")
    _until(E, "!document.querySelector('#inside').hidden", 20)
    E("Graph.relayout(); Graph.rebuild()"); time.sleep(0.5)
    E("document.querySelector('#in-close').click()"); time.sleep(1)
    _fits(E, ok, "the default chain, laid out while an inside view hid it")
    for name in sorted(_files(), key=lambda n: _files()[n].get("order", 0)):
        ran = _pick(E, name) and settle(120)
        n = len(_files()[name]["blocks"])
        ran = ran and _until(E, f"document.querySelectorAll('#graphview .node').length === {n}", 60)
        time.sleep(2)   # the views and their badges arrive with the first packets: a node's height grows with them
        if not ran:
            ok(f"[fit] preset {name} ran", False, json.dumps(E("ChainEdit.lastApply()") or {})[:160])
            continue
        _fits(E, ok, f"preset {name} ({n} blocks)")
    if tier == "public":
        return
    chain = longest_chain()
    E(f"(() => {{ ChainEdit.adopt({json.dumps(chain)}, true); ChainEdit.apply(); }})()")
    ran = _until(E, f"document.querySelectorAll('#graphview .node').length === {len(chain['blocks'])}", 240) and settle(180)
    time.sleep(3)
    if ran:
        _fits(E, ok, f"the longest chain ({len(chain['blocks'])} blocks)")
        ok("[presets] a chain of one's own shows custom, and the bar names no preset",
           E("document.querySelector('#ge-preset').value") == "" and E(AGREES), str(E(SHOWN)))
    else:
        ok("[fit] the longest chain ran", False, str(E("document.querySelector('#ge-msg').textContent"))[:160])
    _pick(E, "clean_link") and settle(120)
