# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Chain edits on the main flowgraph for tests/ui_audit.py (kept apart so that file does not grow): a block's ⋯ on the graph
opens its popover (a plain click only selects: tests/ui_audit_touch.py), a required block's Delete is refused with the
reason, Configure refuses a value outside its knob's range and sets one inside, the Delete key removes a non-required block (its edges reconnected) and Undo brings it
back, an edge's label inserts a kind whose ports fit it, each edit is checked by the server and shown pending. Where
Apply runs (demo) the edited chain changes the run digest and the default chain brings the default digest back; on the
hosted public tier Apply is refused with the server's message and editing still checks. ``E`` evaluates JavaScript in
the page, ``ok`` records a check; ``graph_has`` and ``settle`` are the audit's own waits."""
import json
import time

CFG, REQ, EDGE, INS = "channel", "rx", "channel.out->rx.in", "iq_imbalance"   # this profile's blocks and edge


def _until(E, js, t=60):
    for _ in range(int(t / 0.25)):
        v = E(js)
        if v:
            return v
        time.sleep(0.25)
    return E(js)


def _msg(E):
    return E("[document.querySelector('#ge-msg').textContent, document.querySelector('#ge-msg').classList.contains('err')]")


def _do(E, js, t=120):
    """Run ``js`` (an edit) on a cleared bar message; the message once the server's check has answered."""
    E("document.querySelector('#ge-msg').textContent = ''")
    E(js)
    _until(E, "document.querySelector('#ge-msg').textContent.includes('check:')", t)
    return _msg(E)


def _pick(E, block):
    E(f"document.querySelector('#graphview .node[data-block=\"{block}\"] .edit-toggle').click()")
    return _until(E, f"!document.querySelector('#ge-pop').hidden && document.querySelector('#ge-pop').dataset.block === '{block}'", 20)


def _key(E, key):
    E(f"document.body.dispatchEvent(new KeyboardEvent('keydown', {{key: '{key}', bubbles: true}}))")


def graph_edit(E, ok, tier, graph_has, settle):
    ok("[graph-edit] the edit bar shows over the graph", _until(E, "!document.querySelector('#ge-bar').hidden", 60))
    d0 = (E("ChainEdit.lastApply()") or {}).get("digest")
    E("document.querySelector('#ge-reset').disabled || document.querySelector('#ge-reset').click()")

    ok("[graph-edit] a picked required block: Delete disabled, with the reason", _pick(E, REQ) and
       E("document.querySelector('#ge-pop .ge-del').disabled") and "stays" in (E("document.querySelector('#ge-pop .ge-err').textContent") or ""),
       E("document.querySelector('#ge-pop .ge-err')?.textContent") or "")
    _key(E, "Escape")
    ok("[graph-edit] Escape closes the popover", _until(E, "document.querySelector('#ge-pop').hidden", 5))

    _pick(E, CFG)
    E("[...document.querySelectorAll('#ge-pop .ge-row .ge-btn')].find((b) => b.textContent === 'Configure').click()")
    knob = E("(() => { const i = document.querySelector('#ge-pop .ge-knob input[type=number]'); return i && "
             "{name: i.closest('.ge-knob').dataset.param, min: +i.min, max: +i.max, cur: +i.value}; })()")
    before = E("ChainEdit.state()")
    if not knob:
        ok("[graph-edit] Configure shows a numeric knob", False, str(E("document.querySelector('#ge-pop').textContent"))[:160])
        return
    sel = f"#ge-pop .ge-knob[data-param=\"{knob['name']}\"] input"
    E(f"document.querySelector('{sel}').value = '{knob['max'] + 1}'; document.querySelector('#ge-pop .ge-set').click()")
    err = E("document.querySelector('#ge-pop .ge-cfg .ge-err').textContent") or ""
    ok("[graph-edit] Configure refuses a value outside the knob's range, before anything is sent",
       "outside" in err and E("ChainEdit.state()") == before and not E("ChainEdit.pending()"), err[:120])
    v = knob["min"] if knob["cur"] != knob["min"] else knob["max"]
    m = _do(E, f"document.querySelector('{sel}').value = '{v}'; document.querySelector('#ge-pop .ge-set').click()")
    params = (next((b for b in E("ChainEdit.state()")["blocks"] if b["name"] == CFG), {}) or {}).get("params", {})
    ok("[graph-edit] Configure sets the param: pending, marked on the node, checked by the server",
       params.get(knob["name"]) == v and E("ChainEdit.pending()") and "check: good" in m[0]
       and E(f"document.querySelector('#graphview .node[data-block=\"{CFG}\"]').classList.contains('pending-cfg')"), m[0][:140])
    E("document.querySelector('#ge-undo').click()")
    ok("[graph-edit] Undo takes the edit back: nothing pending", _until(E, "!ChainEdit.pending()", 10)
       and E("ChainEdit.state()") == before)

    _pick(E, CFG)
    m = _do(E, "document.body.dispatchEvent(new KeyboardEvent('keydown', {key: 'Delete', bubbles: true}))")
    st = E("ChainEdit.state()")
    ok("[graph-edit] the Delete key removes a non-required block, its edges reconnected where the types fit",
       CFG not in [b["name"] for b in st["blocks"]] and any(e["dst"] == "rx.in" for e in st["edges"])
       and graph_has(CFG, False, 20) and "check:" in m[0], m[0][:160])
    E("document.querySelector('#ge-undo').click()")
    ok("[graph-edit] Undo brings the block back", graph_has(CFG, True, 20) and E("ChainEdit.state()") == before)

    E(f"document.querySelector('#graphview .edge-label[data-edge=\"{EDGE}\"]').click()")
    opts = _until(E, f"document.querySelector('#ge-pop').dataset.edge === '{EDGE}' && "
                     "[...document.querySelectorAll('#ge-pop .ge-kind option')].map((o) => o.value)", 20) or []
    ok("[graph-edit] an edge's label offers the kinds whose ports fit it", INS in opts and "tx" not in opts, ", ".join(opts))
    m = _do(E, f"document.querySelector('#ge-pop .ge-kind').value = '{INS}';"
               "[...document.querySelectorAll('#ge-pop .ge-btn')].find((b) => b.textContent === 'Insert').click()")
    st = E("ChainEdit.state()")
    ok("[graph-edit] Insert splices the block into the edge, pending, and the server checks it good",
       {"src": "channel.out", "dst": f"{INS}.in"} in st["edges"] and {"src": f"{INS}.out", "dst": "rx.in"} in st["edges"]
       and graph_has(INS, True, 20) and E(f"document.querySelector('#graphview .node[data-block=\"{INS}\"]').classList.contains('pending-add')")
       and not m[1] and "check: good" in m[0], m[0][:160])

    E("document.querySelector('#ge-apply').click()"); time.sleep(1)
    m = _until(E, "(() => { const m = document.querySelector('#ge-msg').textContent; return !m.startsWith('applying') && m; })()", 240)
    if tier == "public":
        ok("[graph-edit] the hosted demo refuses Apply with the server's message", _msg(E)[1] and E("ChainEdit.pending()"), str(m)[:140])
        m = _do(E, "document.querySelector('#ge-check').click()")
        ok("[graph-edit] after the refusal editing still checks", "check: good" in m[0] and E("ChainEdit.pending()"), m[0][:120])
        E("document.querySelector('#ge-reset').click()")
        ok("[graph-edit] Reset: the running chain, nothing pending", graph_has(INS, False, 20) and not E("ChainEdit.pending()"))
        return
    d1 = (E("ChainEdit.lastApply()") or {}).get("digest")
    ok("[graph-edit] Apply runs the edited chain: the run digest changes", graph_has(INS, True) and settle(120) and d1
       and d1 != d0 and not E("ChainEdit.pending()"), f"{str(d0)[:12]} -> {str(d1)[:12]}")
    _do(E, "document.querySelector('#ge-default').click()")
    E("document.querySelector('#ge-apply').click()"); time.sleep(1)
    _until(E, "(() => { const m = document.querySelector('#ge-msg').textContent; return !m.startsWith('applying') && m; })()", 240)
    d2 = (E("ChainEdit.lastApply()") or {}).get("digest")
    ok("[graph-edit] the default chain applied: it runs, the inserted block is gone", graph_has(INS, False) and settle(120)
       and not E("ChainEdit.pending()") and json.dumps(E("ChainEdit.running()"), sort_keys=True)
       == json.dumps(E("ChainEdit.defaultChain()"), sort_keys=True))
    # the server's part: one chain at one set of values gives one run (radiolab/flow/live.py run_digest)
    ok("[graph-edit] the default chain's digest comes back", d2 is not None and d2 == d0, f"{str(d0)[:12]} / {str(d2)[:12]}")
