# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Drive every control of a running Radio Lab page through the real UI (headless Chrome) and report what does not
work: every knob of every block under each backend (set through its control, then checked as refused or not and as
shown after the re-render; a locked knob must say why), the packet grid, Pause/Play, Speed, the code views, and
inside the RX the stage graph, its mini-plots, stage views, code cards, zoom, Fit and, under rtl, a trace; inside the
MAC TX and MAC RX (image run; tests/ui_audit_mac.py) their layer bands, stage views, header grid, timeline and
code card; the media panels over the runs (tests/ui_audit_media.py); last the chain editor (palette, a refused edge,
an I/Q imbalance block between channel and rx, Check, Apply or the hosted demo's 403, Reset to default) and its
round trip (a block dragged from the palette onto the canvas, Save, Load: the same chain JSON and, where Apply runs,
the same run digest); and the release panel (tests/ui_audit_release.py).
A backend switch passes only on the header of the run it triggered: a session header newer than the switch that
names the backend (S.header in app.js), never the select the audit itself set. --prove-stale-header proves that
check can fail: the page reconnects but drops every new session header (a stale header), runs only the switch checks, and exits 0 when each
switch FAILS the header check (printing the select-value form's verdict beside it), 1 otherwise.
Not a pytest file: it needs a server, and runs on its own by default (--own: a private instance on a free port, its
cache thrown away after), since every knob it sets would stay on a shared server for every viewer. A URL on a shared
service's port (8093, 8095) is refused unless --shared is given. A live rtl run spends gateway jobs (invitations cap at
20): give such an instance its own --rtl-origin, never the shared demo.
Exits 1 when any check fails (or none ran), 0 only when every check passes: its exit status is the gate's verdict.
usage: python tests/ui_audit.py [--prove-stale-header] (--own demo|public | URL [--shared]) BACKEND [BACKEND ...]"""
import json, subprocess, sys, time, urllib.request, tempfile, hashlib
from pathlib import Path
REPO = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(REPO / "tests")); sys.path.insert(0, str(REPO))
from test_ui import _chrome, _Cdp

from audit_instance import check_url, own
import ui_audit_mac as UM
import ui_audit_graph as UG
import ui_audit_presets as UP
import ui_audit_fit as UF
import ui_audit_refusals as UR
import ui_audit_release as UL
import ui_audit_touch as UT
import ui_audit_slots as US
import ui_audit_demos as UD
import ui_audit_glance as UGL
import ui_audit_layout as ULY
import ui_audit_media as UMD
import ui_audit_sweep as UW
import ui_audit_empty as UE
import ui_audit_words as UWD
import ui_audit_csp as UCSP
import ui_audit_canvas as UC

_args = sys.argv[1:]
PROVE_STALE = "--prove-stale-header" in _args
_args = [a for a in _args if a != "--prove-stale-header"]
if _args[:1] == ["--own"]:
    URL, _stop = own(_args[1])
    _tier = _args[1]
    BACKENDS = _args[2:]
    print(f"auditing a private {_args[1]} instance at {URL}", flush=True)
else:
    _shared = "--shared" in _args
    _args = [a for a in _args if a != "--shared"]
    URL, BACKENDS = check_url(_args[0], _shared), _args[1:]
    _tier = None
OUT = Path(tempfile.gettempdir())
fails, oks = [], []



def _num_eq(a, b) -> bool:
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return False


# Every knob through the control a user touches: a slider is dragged to the value and released (input + change), a
# button pressed, a list chosen, a box typed into; a knob's value is what its control shows.
KNOBS_JS = r"""
var __knobs = () => [...document.querySelectorAll('#knobs [data-knob]')].map(w => {
  const kind = w.dataset.kind, range = w.querySelector('input[type=range]'), sw = w.querySelector('.switch');
  const btns = [...w.querySelectorAll('.seg button')], sel = w.querySelector('select'), num = w.querySelector('input[type=number]');
  let value = null, choices = null, min = null, max = null, step = null;
  if (kind === 'switch') { value = sw.value; choices = ['true', 'false']; }
  else if (kind === 'buttons') { value = (btns.find(b => b.classList.contains('on')) || {}).value; choices = btns.filter(b => !b.disabled).map(b => b.value); }
  else if (kind === 'steps') { value = w.querySelector('.exact').value.replace(' (n/a)', '').split(' ')[0]; choices = null; }
  else if (kind === 'list') { value = sel.value; choices = [...sel.options].filter(o => !o.disabled).map(o => o.value); }
  else if (kind === 'slider') { value = range.value; min = range.min; max = range.max; step = range.step; }
  else if (kind === 'upload' || kind === 'camera') { value = null; }
  else { value = num.value; min = num.min; max = num.max; step = num.step; }
  return {name: w.dataset.knob, kind, group: w.closest('fieldset').dataset.group || w.closest('fieldset').querySelector('legend').textContent,
    disabled: w.classList.contains('locked'), reason: (w.querySelector('.reason') || {}).textContent || '',
    value, choices: kind === 'steps' ? __stepChoices(w) : choices, min, max, step,
    switch: sw && kind !== 'switch' ? sw.classList.contains('on') : null};
});
var __stepChoices = (w) => { const r = w.querySelector('input[type=range]'), out = [], keep = r.value;
  for (let i = +r.min; i <= +r.max; i++) { r.value = i; r.dispatchEvent(new Event('input'));
    const t = w.querySelector('.exact').value; if (!t.includes('(n/a)')) out.push(t.split(' ')[0]); }
  r.value = keep; r.dispatchEvent(new Event('input')); return out; };
var __find = (group, name) => [...document.querySelectorAll('#knobs fieldset')].find(f => (f.dataset.group || f.querySelector('legend').textContent) === group).querySelector(`[data-knob="${name}"]`);
var __set = (group, name, v) => { const w = __find(group, name), kind = w.dataset.kind;
  if (kind === 'switch') { const sw = w.querySelector('.switch'); return sw.value === v ? null : sw.click(); }
  if (kind === 'buttons') return [...w.querySelectorAll('.seg button')].find(b => b.value === v).click();
  if (kind === 'list') { const s = w.querySelector('select'); s.value = v; return s.dispatchEvent(new Event('change')); }
  if (kind === 'number') { const s = w.querySelector('input[type=number]'); s.value = v; return s.dispatchEvent(new Event('change')); }
  const r = w.querySelector('input[type=range]');
  if (kind === 'steps') { for (let i = +r.min; i <= +r.max; i++) { r.value = i; r.dispatchEvent(new Event('input'));
      if (w.querySelector('.exact').value.split(' ')[0] === v) break; } }
  else r.value = v;
  r.dispatchEvent(new Event('input')); r.dispatchEvent(new Event('change')); };
var __switch = (group, name) => __find(group, name).querySelector('.switch').click();
"""

# Drag a wire in the chain editor from an output port's dot to an input port's dot, as a pointer does; the editor's
# message after the drop.
WIRE_JS = r"""
var __wire = (src, dst) => { const q = (s) => document.querySelector(s);
  const a = q(`#ce-canvas .ce-port.out[data-ep="${src}"] .dot`), b = q(`#ce-canvas .ce-port.in[data-ep="${dst}"] .dot`);
  const at = (el) => { el.scrollIntoView({block: 'center', inline: 'center'}); const r = el.getBoundingClientRect();
    return {bubbles: true, button: 0, pointerId: 1, clientX: r.x + r.width / 2, clientY: r.y + r.height / 2}; };
  a.dispatchEvent(new PointerEvent('pointerdown', at(a)));
  const o = at(b); window.dispatchEvent(new PointerEvent('pointermove', o)); window.dispatchEvent(new PointerEvent('pointerup', o));
  return [q('#ce-msg').textContent, q('#ce-msg').classList.contains('err')]; };
"""

DRAG_JS = r"""
var __drag = (kind) => { const q = (s) => document.querySelector(s), cv = q('#ce-canvas');
  const b = q(`#ce-palette .ce-kind[data-kind="${kind}"]`), dt = new DataTransfer();
  b.dispatchEvent(new DragEvent('dragstart', {bubbles: true, dataTransfer: dt}));
  const r = cv.getBoundingClientRect();
  const o = {bubbles: true, cancelable: true, dataTransfer: dt, clientX: r.x + r.width - 140, clientY: r.y + r.height - 70};
  const over = new DragEvent('dragover', o); cv.dispatchEvent(over);
  const drop = new DragEvent('drop', o); cv.dispatchEvent(drop);
  return [over.defaultPrevented, drop.defaultPrevented, q('#ce-msg').textContent]; };
"""
SAVE_JS = r"""
var __save = () => { window.__saved = null; const mk = URL.createObjectURL, click = HTMLAnchorElement.prototype.click;
  URL.createObjectURL = (blob) => { blob.text().then((t) => { window.__saved = t; }); return mk.call(URL, blob); };
  HTMLAnchorElement.prototype.click = function () { if (!this.download) return click.call(this); };   // no file written
  try { document.querySelector('#ce-save').click(); } finally { URL.createObjectURL = mk; HTMLAnchorElement.prototype.click = click; } };
var __load = (text) => { const dt = new DataTransfer();
  dt.items.add(new File([text], 'radiolab-chain.json', {type: 'application/json'}));
  const i = document.querySelector('#ce-file'); i.files = dt.files; i.dispatchEvent(new Event('change', {bubbles: true})); };
"""

def ok(name, cond, detail=""):
    (oks if cond else fails).append(f"{name}: {detail}" if detail else name)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)


tmp = Path(tempfile.mkdtemp(dir=OUT)); prof = tmp / "profile"
ch = subprocess.Popen([_chrome(), "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={prof}",
                       "--window-size=1440,1000", "--remote-debugging-port=0",
                       "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", URL],   # a test camera
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    pf = prof / "DevToolsActivePort"
    while not pf.exists():
        time.sleep(0.1)
    port = int(pf.read_text().split()[0])
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list") as r:
        page = next(t for t in json.load(r) if t["type"] == "page")
    c = _Cdp(page["webSocketDebuggerUrl"])
    c.call("Emulation.setDeviceMetricsOverride", width=1440, height=1000, deviceScaleFactor=1, mobile=False)
    csp = UCSP.arm(c.call, URL)                              # every document watched for a policy violation
    c.eval("window.__errs=[]; window.addEventListener('error', e => window.__errs.push(String(e.message))); "
           "window.addEventListener('unhandledrejection', e => window.__errs.push('rejection: ' + String(e.reason)))")
    time.sleep(6)
    E = c.eval

    def msg():
        return E("[document.querySelector('#insp-msg').textContent, document.querySelector('#insp-msg').classList.contains('err')]")

    def panels_hash():
        return hashlib.sha1((E("[...document.querySelectorAll('#panels canvas')].map(k=>k.toDataURL()).join()") or "").encode()).hexdigest()[:8]

    def wait_msg(before, t=90):
        for _ in range(int(t / 0.5)):
            m = msg()
            if m[0] != before and not m[0].startswith("processing"):
                return m
            time.sleep(0.5)
        return msg()

    def settle(t=90):
        for _ in range(int(t / 0.5)):
            if E("document.querySelector('#status').textContent").startswith(("live", "computed", "replay")):
                return True
            time.sleep(0.5)
        return False

    def header():
        """[backend, seq] of the newest session header the page has shown (app.js onSession)."""
        return E("S.header ? [S.header.backend, S.header.seq] : [null, 0]")

    def wait_header(be, after, t=120):
        """True once a header newer than seq ``after`` names ``be``: the run the switch triggered, not the select."""
        for _ in range(int(t / 0.5)):
            h = header()
            if h[1] > after and h[0] == be:
                return True
            time.sleep(0.5)
        return False

    def switch_backend(be, t=120):
        """Switch to ``be`` through the select; (passed, detail) read from the header of the run it triggered."""
        h0 = header()
        if h0[0] == be and h0[1] > 0:
            return settle(t), f"already on {be} (header {h0[1]})"
        E(f"document.querySelector('#backend').value='{be}'; document.querySelector('#backend').dispatchEvent(new Event('change'))")
        good = wait_header(be, h0[1], t) and settle(t)
        h1 = header()
        return good, f"header {h0[1]}:{h0[0]} -> {h1[1]}:{h1[0]}"

    def set_knob(name, value, t=120, group="tx knobs"):
        # a knob is on screen only while its block is selected: a set that finds none is an error, never a silent no-op
        if not E(KNOBS_JS + f"(() => {{ try {{ return !!__find({json.dumps(group)}, {json.dumps(name)}); }} catch (e) {{ return false; }} }})()"):
            return (f"no knob {group}/{name} on screen (is its block selected?)", True)
        before = msg()[0]
        E(KNOBS_JS + f"__set({json.dumps(group)}, {json.dumps(name)}, {json.dumps(value)})")
        m = wait_msg(before, t); settle(t); time.sleep(2.5)
        return m

    def knob(name):
        return next((k for k in E(KNOBS_JS + "__knobs()") if k["name"] == name), None)

    def ce_msg():
        return E("[document.querySelector('#ce-msg').textContent, document.querySelector('#ce-msg').classList.contains('err')]")

    def ce_wait(t=180):
        """The editor's message once the server has answered (not 'checking' or 'applying')."""
        for _ in range(int(t / 0.5)):
            m = ce_msg()
            if not m[0].startswith(("checking", "applying")):
                return m
            time.sleep(0.5)
        return ce_msg()

    def graph_has(block, want, t=180):
        q = f"!!document.querySelector('#graphview .node[data-block=\"{block}\"]')"
        for _ in range(int(t / 0.5)):
            if E(q) == want:
                return True
            time.sleep(0.5)
        return False

    def chain_editor():
        """The chain editor: palette, canvas, a refused edge, the iq block between channel and rx, Check, Apply (the
        stream restarts on it; the hosted demo refuses with 403 and its message), Reset to default."""
        backends0 = E("[...document.querySelector('#backend').options].map(o => o.value)")
        E("document.querySelector('#chain-edit').click()"); time.sleep(2)
        ok("[chain] editor opens, the graph hides", not E("document.querySelector('#chainedit').hidden")
           and E("document.querySelector('section.graph').hidden"), ce_msg()[0])
        kinds = E("[...document.querySelectorAll('#ce-palette .ce-kind')].map(b => b.dataset.kind)")
        ok("[chain] palette lists every registered kind", kinds == E("ChainEdit.kinds().kinds.map(k => k.name)")
           and "iq_imbalance" in kinds, ", ".join(kinds))
        ok("[chain] canvas shows the running chain", E("document.querySelectorAll('#ce-canvas .ce-node').length") == 7
           and E("document.querySelectorAll('#ce-edges .ce-hit').length") == 8)
        ok("[chain] a required block cannot be deleted", E("document.querySelector('.ce-node[data-block=\"rx\"] .ce-del').disabled"))
        E("document.querySelector('#ce-palette .ce-kind[data-kind=\"iq_imbalance\"]').click()"); time.sleep(0.5)
        ok("[chain] a click on a kind adds a block", E("!!document.querySelector('.ce-node[data-block=\"iq_imbalance\"]')"), ce_msg()[0])
        m = E(WIRE_JS + "__wire('tx.payload', 'iq_imbalance.in')")
        ok("[chain] a dtype-mismatched edge is refused at the drop, with the reason", m[1] and "dtype mismatch" in m[0]
           and not E("!!document.querySelector('.ce-hit[data-edge=\"tx.payload->iq_imbalance.in\"]')"), m[0])
        E("document.querySelector('.ce-hit[data-edge=\"channel.out->rx.in\"]').dispatchEvent(new MouseEvent('click', {bubbles: true}))")
        E("document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Delete', bubbles: true}))"); time.sleep(0.3)
        ok("[chain] an edge is selected and deleted", not E("!!document.querySelector('.ce-hit[data-edge=\"channel.out->rx.in\"]')"), ce_msg()[0])
        m1 = E(WIRE_JS + "__wire('channel.out', 'iq_imbalance.in')")
        m2 = E(WIRE_JS + "__wire('iq_imbalance.out', 'rx.in')")
        ok("[chain] iq_imbalance wired between channel and rx", not m1[1] and not m2[1] and
           E("document.querySelectorAll('#ce-edges .ce-hit').length") == 9, f"{m1[0]} | {m2[0]}")
        E("document.querySelector('.ce-node[data-block=\"iq_imbalance\"]').click()"); time.sleep(0.3)
        E("{ const i = document.querySelector('#ce-params [data-param=\"gain_db\"] input'); i.value = '9'; i.dispatchEvent(new Event('change')) }")
        bad = ce_msg()
        E("{ const i = document.querySelector('#ce-params [data-param=\"gain_db\"] input'); i.value = '1'; i.dispatchEvent(new Event('change')) }")
        ok("[chain] a param outside its knob's range is refused, one inside is set", bad[1] and "outside" in bad[0] and
           E("ChainEdit.state().blocks.find(b => b.name === 'iq_imbalance').params.gain_db") == 1, bad[0])
        E("document.querySelector('#ce-check').click()"); m = ce_wait(60)
        ok("[chain] Check passes; rtl/board will not be offered", not m[1] and "good" in m[0] and "not be offered" in m[0]
           and E("document.querySelectorAll('#ce-faults li').length") == 0, m[0])
        E("document.querySelector('#ce-apply').click()"); time.sleep(1)
        m = ce_wait(240)
        if _tier == "public" or (m[1] and "own machine" in m[0]):
            ok("[chain] the hosted demo refuses Apply with its message (403)", m[1] and "own machine" in m[0]
               and not E("document.querySelector('#chainedit').hidden"), m[0][:120])
            E("document.querySelector('#ce-close').click()"); time.sleep(1)
            ok("[chain] Close without applying keeps the running chain", E("document.querySelector('#chainedit').hidden")
               and not E("document.querySelector('section.graph').hidden") and graph_has("iq_imbalance", False, 2))
            return
        ok("[chain] Apply: the stream restarts and the graph shows the iq block", graph_has("iq_imbalance", True) and settle(120)
           and E("document.querySelector('#chainedit').hidden"), E("document.querySelector('#insp-msg').textContent")[:160])
        b1 = E("[...document.querySelector('#backend').options].map(o => o.value)")
        ok("[chain] backends offered for the changed front", "math" in b1 and "rtl" not in b1 and "board" not in b1, ", ".join(b1))
        E("document.querySelector('#chain-edit').click()"); time.sleep(2)
        E("document.querySelector('#ce-reset').click()"); time.sleep(0.5)
        ok("[chain] Reset to default", E("document.querySelectorAll('#ce-canvas .ce-node').length") == 7, ce_msg()[0])
        E("document.querySelector('#ce-apply').click()"); time.sleep(1); ce_wait(240)
        ok("[chain] default applied: the iq block is gone, the backends are offered again",
           graph_has("iq_imbalance", False) and settle(120) and
           E("[...document.querySelector('#backend').options].map(o => o.value)") == backends0, ", ".join(backends0))

    def chain_roundtrip():
        """A block dragged from the palette onto the canvas; Save, Reset, Load: the same chain JSON; where Apply runs,
        the saved chain and the loaded one give the same run digest (channel.seed fixed in the chain)."""
        E("document.querySelector('#chain-edit').click()"); time.sleep(2)
        E("document.querySelector('#ce-reset').click()"); time.sleep(0.5)
        n0 = E("ChainEdit.state().blocks.length")
        acc, dropped, m = E(DRAG_JS + "__drag('iq_imbalance')"); time.sleep(0.5)
        names = E("ChainEdit.state().blocks.map(b => b.name)")
        new = [n for n in names if n.startswith("iq_imbalance")]
        ok("[chain] a kind dragged from the palette is added where it is dropped", acc and dropped and
           len(names) == n0 + 1 and len(new) == 1 and E(f"!!document.querySelector('.ce-node[data-block=\"{new[0] if new else ''}\"]')"), m)
        iq = new[0] if new else "iq_imbalance"
        E("document.querySelector('.ce-hit[data-edge=\"channel.out->rx.in\"]').dispatchEvent(new MouseEvent('click', {bubbles: true}))")
        E("document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Delete', bubbles: true}))"); time.sleep(0.3)
        m1 = E(WIRE_JS + f"__wire('channel.out', '{iq}.in')"); m2 = E(WIRE_JS + f"__wire('{iq}.out', 'rx.in')")
        E("document.querySelector('.ce-node[data-block=\"channel\"]').click()"); time.sleep(0.3)
        E("{ const i = document.querySelector('#ce-params [data-param=\"seed\"] input'); i.value = '7'; i.dispatchEvent(new Event('change')) }")
        built = E("ChainEdit.state()")
        ok("[chain] the dragged block wired between channel and rx, channel.seed 7", not m1[1] and not m2[1] and
           next(b for b in built["blocks"] if b["name"] == "channel").get("params", {}).get("seed") == 7, f"{m1[0]} | {m2[0]}")
        E(SAVE_JS + "__save()")
        for _ in range(20):
            if E("window.__saved") is not None:
                break
            time.sleep(0.25)
        saved = E("window.__saved")
        ok("[chain] Save writes the chain as JSON", saved is not None and json.loads(saved) == built,
           ce_msg()[0])
        E("document.querySelector('#ce-reset').click()"); time.sleep(0.5)
        E(SAVE_JS + f"__load({json.dumps(saved or '{}')})"); m = ce_wait(60)
        loaded = E("ChainEdit.state()")
        ok("[chain] Load after Reset: the same chain JSON, and it checks good", saved is not None and
           loaded == json.loads(saved) and not m[1], m[0][:120])
        if _tier == "public":
            E("document.querySelector('#ce-close').click()"); time.sleep(1)
            return
        digests = []
        for step in ("saved", "loaded"):
            if step == "loaded":
                E("document.querySelector('#chain-edit').click()"); time.sleep(2)
                E("document.querySelector('#ce-reset').click()"); time.sleep(0.3)
                E(SAVE_JS + f"__load({json.dumps(saved or '{}')})"); ce_wait(60)
            before = E("JSON.stringify(ChainEdit.lastApply())")   # under load the click is slow to start: wait for its answer
            E("document.querySelector('#ce-apply').click()"); UP._until(E, f"JSON.stringify(ChainEdit.lastApply()) !== {json.dumps(before)}", 240)
            r = E("ChainEdit.lastApply()") or {}
            digests.append(r.get("digest"))
            graph_has(iq, True); settle(120)
            if step == "saved":   # a different run in between: the default chain
                E("document.querySelector('#chain-edit').click()"); time.sleep(2)
                E("document.querySelector('#ce-reset').click()"); time.sleep(0.3)
                E("document.querySelector('#ce-apply').click()"); time.sleep(1); ce_wait(240); settle(120)
        ok("[chain] the loaded chain reproduces the saved chain's run (the same digest)", digests[0] is not None
           and digests[0] == digests[1], " vs ".join(str(d)[:12] for d in digests))
        E("document.querySelector('#chain-edit').click()"); time.sleep(2)
        E("document.querySelector('#ce-reset').click()"); time.sleep(0.3)
        E("document.querySelector('#ce-apply').click()"); time.sleep(1); ce_wait(240); settle(120)
        ok("[chain] back on the default chain", graph_has(iq, False, 60), ce_msg()[0][:100])

    def media_nodes(be):
        """Source, MAC TX, compare and MAC RX each show the frame in a panel and a mini (compare's mini its packet
        grid); MAC TX's strip has a cell per fragment (as many as MAC RX rebuilds); at the channel's lowest SNR compare
        and MAC RX mark a lost fragment (media.js records its counts on the canvas: data-cells, data-lost)."""
        frags = E("blk('mac_rx').views.media && blk('mac_rx').views.media.fragments.length") or 0
        def drawn(name):
            E(f"select('{name}')"); time.sleep(1.5)
            return E("(() => { const q = (s) => document.querySelector(s), "
                     f"c = q('.panel[data-block=\"{name}\"][data-view=\"media\"] canvas'), "
                     f"m = q('.node[data-block=\"{name}\"] canvas.mini'); "
                     "return {panel: c ? +c.dataset.cells : null, lost: c ? +c.dataset.lost : null, w: c ? c.width : 0, "
                     "mini: m && !m.hidden ? (m.dataset.cells !== undefined ? +m.dataset.cells : 'plot') : null}; })()")
        for name, cells in (("source", 0), ("mac", frags), ("compare", frags), ("mac_rx", frags)):
            d = drawn(name)
            mini = d["mini"] == ("plot" if name == "compare" else cells)
            ok(f"[{be}] {name} shows the image (panel + mini" + (", a cell per fragment)" if cells else ")"),
               frags > 0 and d["panel"] == cells and d["w"] > 0 and mini, f"fragments={frags} {d}")
        E("select('channel')"); time.sleep(0.8)
        snr = knob("snr_db") or {}
        if not snr or snr.get("disabled"):
            return ok(f"[{be}] channel.snr_db for a lost fragment", False, str(snr)[:80])
        m = set_knob("snr_db", str(snr["min"]), group="channel knobs")
        for name in ("compare", "mac_rx"):
            d = drawn(name)
            ok(f"[{be}] {name} marks a lost fragment at {snr['min']} dB", not m[1] and d["panel"] == frags and d["lost"] > 0,
               f"msg={m[0][:60]!r} {d}")
        E("select('channel')"); time.sleep(0.8)
        set_knob("snr_db", str(snr["value"]), group="channel knobs")

    def media_check(be):
        """The source and MAC slots: an image (the MAC moves to 802.11 (standard), the raw PSDU greyed), another one,
        an upload through the file control, then random data and the raw PSDU again; under rtl and board the slots are greyed with
        their reason."""
        E("select('source')"); time.sleep(0.8)
        src = knob("data")
        if src is None:
            return ok(f"[{be}] source.data present", False)
        if src["disabled"]:
            return ok(f"[{be}] source.data (locked, says why)", bool(src["reason"]), src["reason"][:80])
        m = set_knob("data", "image", group="source knobs")
        views = E("[blk('source').views.media && blk('source').views.media.data.length, blk('mac_rx').views.media "
                  "&& blk('mac_rx').views.media.fragments.length]")
        ok(f"[{be}] source.data -> image", not m[1] and all(views or [0]) and "-> 802.11 (standard)" in m[0],
           f"msg={m[0][:120]!r} media={views}")
        media_nodes(be)
        UMD.live(E, ok, be, set_knob)      # the panels follow the stream: pictures kept, tiles a history, video frames
        E("select('mac')"); time.sleep(0.8)
        fr = knob("framing") or {}
        ok(f"[{be}] mac.framing follows the image", fr.get("value") == "802.11 (standard)" and "raw PSDU (no MAC header)"
           not in (fr.get("choices") or ["raw PSDU (no MAC header)"]), str({k: fr.get(k) for k in ("value", "choices")}))
        UM.mac_insides(E, ok, be)
        E("select('source')"); time.sleep(0.8)
        names = knob("media")["choices"]
        m = set_knob("media", names[-1] if names[-1] != "upload" else names[0], group="source knobs")
        ok(f"[{be}] source.media -> {names[-1]}", not m[1], f"msg={m[0][:90]!r}")
        E("select('source')"); time.sleep(0.8)
        oid = c.call("Runtime.evaluate", expression="document.querySelector('#knobs input[type=file]')")
        oid = ((oid or {}).get("result") or {}).get("objectId")
        if oid:
            before = msg()[0]
            c.call("DOM.setFileInputFiles", files=[str(REPO / "vectors" / "media" / "rings.jpg")], objectId=oid)
            m = wait_msg(before, 120); settle(120); time.sleep(2.5)
            media = (knob("media") or {}).get("value")
            ok(f"[{be}] source.upload (an image through the file control)", not m[1] and "uploaded image" in m[0]
               and media == "upload", f"msg={m[0][:90]!r} media={media}")
        cam = E("!!document.querySelector('#knobs [data-knob=camera] button[name=camera]')")
        if cam:      # the webcam: one capture, then live (the next frame goes as the last one is received)
            before = msg()[0]
            E("document.querySelector('#knobs [data-knob=camera] button[name=camera]').click()")
            m = wait_msg(before, 120); settle(120); time.sleep(2.5)
            got = E("[(S.knobs.source || []).find(k => k.name === 'data').value, blk('mac_rx').views.media && blk('mac_rx').views.media.fragments.length]")
            ok(f"[{be}] source.camera (a capture from the test camera)", not m[1] and
               m[0].startswith("Source: uploaded webcam, 1 frame(s)") and got[0] == "webcam" and bool(got[1]),
               f"msg={m[0][:90]!r} got={got}")
            E("document.querySelector('#knobs [data-knob=camera] button[name=camera_live]').click()")
            seen, last, t0 = [], msg()[0], time.time()
            while len(seen) < 3 and time.time() - t0 < 180:
                cur = msg()[0]
                if cur != last and cur.startswith("Source: uploaded webcam"):
                    seen.append(cur)
                last = cur
                time.sleep(0.3)
            E("select('source')"); time.sleep(0.8)
            E("document.querySelector('#knobs [data-knob=camera] button[name=camera_live]').click()")
            ok(f"[{be}] source.camera live (each frame sent as the last is received)", len(seen) >= 3,
               f"{len(seen)} frames in {time.time() - t0:.0f} s")
            settle(120); time.sleep(2.5)
        m = set_knob("data", "random", group="source knobs")
        ok(f"[{be}] source.data -> random", not m[1] and not E("!!document.querySelector('.panel[data-view=\"media\"]')"),
           f"msg={m[0][:90]!r}")
        E("select('mac')"); time.sleep(0.8)
        m = set_knob("framing", "raw PSDU (no MAC header)", group="mac knobs")
        ok(f"[{be}] mac.framing -> raw PSDU", not m[1] and "re-ran Source, MAC TX, TX-PHY" in m[0], f"msg={m[0][:90]!r}")
        E("select('tx')"); time.sleep(0.8)

    if PROVE_STALE:
        # the page reconnects (the status reads "computed" again) but shows no new session header: the header stays the
        # first backend's run (a stale header), the select keeps what the audit set
        E("window.onSession = () => {}")
        verdicts = []
        for be in BACKENDS:
            h0 = header()
            if h0[0] == be:
                continue
            good, detail = switch_backend(be, t=20)
            old_form = settle(5) and E("document.querySelector('#backend').value") == be
            print(f"stale header, switch to {be}: header check {'PASS' if good else 'FAIL'} [{detail}]; "
                  f"the select-value form (before the fix) {'PASS' if old_form else 'FAIL'}", flush=True)
            verdicts.append(not good)
        print(f"PROVED: the header check fails on a stale header ({len(verdicts)} switches)" if verdicts and all(verdicts)
              else "NOT PROVED: a switch passed on a stale header (or no switch ran)", flush=True)
        raise SystemExit(0 if verdicts and all(verdicts) else 1)

    for be in BACKENDS:
        good, detail = switch_backend(be)
        ok(f"[{be}] backend switch", good, detail + "; " + E("document.querySelector('#throughput').textContent")[:100])
        time.sleep(2)
        UGL.shown(E, ok, f" [{be}]")
        for blk in ("tx", "channel", "rx", "compare"):
            E(f"select('{blk}')"); time.sleep(0.8)
            ok(f"[{be}] {blk}: panels render", E("document.querySelectorAll('#panels .panel').length") > 0,
               f"{E('document.querySelectorAll(\"#panels .panel\").length')} panels")
            empty = E("[...document.querySelectorAll('#panels .panel')].filter(p => !p.classList.contains('withheld')"
                      " && (p.querySelector('.basis') || {}).textContent === 'none').map(p => p.dataset.view)")
            ok(f"[{be}] {blk}: no panel stands empty (basis none, no withheld note)", not empty, f"empty: {empty}")
            knobs = E(KNOBS_JS + "__knobs()")
            for k in knobs:
                if k["group"] == "view settings" and blk != "tx":
                    continue                      # the view knobs are the same on every block: test them once
                if k["name"] in ("backend", "source", "media"):
                    continue                      # the backend switch and the source check cover these
                if k["kind"] == "upload":
                    ok(f"[{be}] {blk}.upload (file control)", bool(E("!!document.querySelector('#knobs input[type=file]')")))
                    continue
                label = f"[{be}] {blk}.{k['name']} ({k['kind']})"
                if k["disabled"]:
                    ok(label + " (locked, says why)", bool(k["reason"]), k["reason"][:80])
                    continue
                k = next(x for x in E(KNOBS_JS + "__knobs()") if x["name"] == k["name"] and x["group"] == k["group"])
                if k["choices"] is not None:
                    alts = [o for o in k["choices"] if o != k["value"]]
                    if not alts:
                        ok(label + " (one choice)", True); continue
                    new = alts[-1] if k["name"] not in ("format",) else alts[0]
                else:
                    lo, hi, st, v = float(k["min"]), float(k["max"]), float(k["step"] or 1), float(k["value"])
                    new = v + st if v + st <= hi else v - st
                    if k["name"] == "packets":
                        new = 3 if v != 3 else 2      # small runs: a live RTL run spends gateway jobs
                    if k["name"] == "snr_db":
                        new = 20 if v != 20 else 16
                    new = int(new) if float(new).is_integer() else new
                before_msg = msg()[0]
                E(KNOBS_JS + f"__set({json.dumps(k['group'])}, {json.dumps(k['name'])}, {json.dumps(str(new))})")
                m = wait_msg(before_msg)
                settle(60); time.sleep(2.5)
                now = next((x["value"] for x in E(KNOBS_JS + "__knobs()") if x["name"] == k["name"] and x["group"] == k["group"]), None)
                same = now is not None and (str(now) == str(new) or _num_eq(now, new))
                if k["name"] == "seed" and be == "math":   # the math loop moves the seed on by one batch a run
                    same = f" set to {new}:" in m[0] and int(now) >= int(new)
                ok(label + f" -> {new}", not m[1] and same, f"msg={m[0][:90]!r} shown={now}")
                if k["switch"] is not None:            # an on/off switch: off sends the off value, on brings it back
                    for want_on in (False, True):
                        before_msg = msg()[0]
                        E(KNOBS_JS + f"__switch({json.dumps(k['group'])}, {json.dumps(k['name'])})")
                        m = wait_msg(before_msg); settle(60); time.sleep(2.5)
                        x = next(x for x in E(KNOBS_JS + "__knobs()") if x["name"] == k["name"] and x["group"] == k["group"])
                        good = x["switch"] == want_on and (_num_eq(x["value"], new) if want_on else _num_eq(x["value"], 0))
                        ok(label + f" switch {'on' if want_on else 'off'}", not m[1] and good, f"msg={m[0][:80]!r} shown={x['value']}")
            if blk == "tx":
                media_check(be)
        # view knobs drive the plots: check the spectrum redraws
        # packets grid + detail
        E("select('compare')"); time.sleep(1)
        n = E("document.querySelectorAll('#grid .cell').length")
        ok(f"[{be}] packet grid", n > 0, f"{n} cells, tally {E('document.querySelector(\"#tally\").textContent')!r}")
        if n:
            E("document.querySelector('#grid .cell').click()"); time.sleep(1)
            ok(f"[{be}] packet cell click shows detail", "Hover or tap" not in E("document.querySelector('#detail').textContent"),
               E("document.querySelector('#detail').textContent")[:100])
            E("S.pick = null")
        # pause / play
        E("if (!window.__wrapped) { window.__n = 0; const h0 = handle; handle = (...a) => { window.__n++; return h0(...a); }; window.__wrapped = 1; }")
        E("document.querySelector('#play').click()"); time.sleep(2.5)
        for _ in range(30):   # the frames already in flight when Pause went (a loaded host queues many) land first:
            n0 = E("window.__n"); time.sleep(0.5)   # the hold is judged from the first quiet half-second, up to 15 s
            if E("window.__n") == n0:
                break
        n1 = E("window.__n"); time.sleep(3)
        n2 = E("window.__n")
        ok(f"[{be}] pause holds", n1 == n2, f"{n2 - n1} messages while paused, button {E('document.querySelector(\"#play\").textContent')!r}")
        E("document.querySelector('#play').click()"); time.sleep(3)
        ok(f"[{be}] play resumes", E("window.__n") > n2, f"{E('window.__n') - n2} messages in 3 s")
        # speed
        opts = E("[...document.querySelector('#speed').options].map(o=>o.value)")
        for sp in opts[-1:]:
            E(f"document.querySelector('#speed').value='{sp}'; document.querySelector('#speed').dispatchEvent(new Event('change'))")
            time.sleep(4)
            ok(f"[{be}] speed {sp}", settle(30), E("document.querySelector('#status').textContent"))
        E(f"document.querySelector('#speed').value='{opts[0] if '1' not in opts else '1'}'; document.querySelector('#speed').dispatchEvent(new Event('change'))")
        time.sleep(2)
        # code toggles
        for blk in ("tx", "channel", "rx", "compare"):
            E(f"document.querySelector('.node[data-block=\"{blk}\"] .code-toggle').click()"); time.sleep(1.5)
            files = E(f"document.querySelectorAll('.node[data-block=\"{blk}\"] .code-file').length")
            ok(f"[{be}] {blk} code view", files > 0, f"{files} functions")
            E(f"document.querySelector('.node[data-block=\"{blk}\"] .code-toggle').click()"); time.sleep(0.3)
        # inside the RX
        E("document.querySelector('.node[data-block=\"rx\"] .open:not(.code-toggle)').click()"); time.sleep(3)
        ok(f"[{be}] RX opens", not E("document.querySelector('#inside').hidden") and E("document.querySelectorAll('.sub-node').length") == 14)
        time.sleep(2)
        minis = E("[...document.querySelectorAll('.sub-mini')].filter(m => m.childElementCount > 1).length")
        ok(f"[{be}] stage mini-plots", minis >= 12, f"{minis}/14 drawn")
        for st in ("detect", "eq/pilot", "bcc", "output"):
            E("document.querySelector('#in-name').textContent = ''")
            E(f"Sub.pick('{st}')")
            for _ in range(40):      # the stage's views are computed on request: up to 20 s on a loaded host
                time.sleep(0.5)
                if E("document.querySelector('#in-name').textContent"):
                    break
            ok(f"[{be}] stage {st} views", E("document.querySelectorAll('#in-panels .panel').length") > 0,
               E("document.querySelector('#in-name').textContent"))
        # the stage knobs inside the RX: tagged on their nodes, shown beside the picked stage, settable under math only
        tags = E("[...document.querySelectorAll('.sub-node .sub-tune')].map(t => t.closest('.sub-node').dataset.name)")
        ok(f"[{be}] stage knob tags", sorted(tags) == ["cfo", "detect", "eq/pilot", "ofdm"], str(tags))
        E("Sub.pick('eq/pilot')"); time.sleep(2)
        sw = "document.querySelector('#in-knobs [data-knob=\"pilot_tracking\"] .switch')"
        for _ in range(20):                           # the knobs show at once on a pick: allow a moment, never skip
            if E(sw + " != null"):
                break
            time.sleep(0.25)
        ok(f"[{be}] stage knobs shown on a pick", E(sw + " != null"))
        if be == "math" and E(sw + " != null"):
            was, before = E(sw + ".value"), msg()[0]
            # wait on the set's own answer, never a fixed sleep: the private receiver re-runs in 4-6 s under load
            # (the knob sets above), longer than the 4 s this used to sleep, and settle() reads "live" mid-run
            E(sw + ".click()"); wait_msg(before); settle(60)
            for _ in range(60):                       # the server's answer comes before the session message that
                if E(sw + "?.value") not in (None, was):   # re-renders the switch: a loaded host lags it, up to 30 s
                    break
                time.sleep(0.5)
            now = E(sw + "?.value")
            ok(f"[{be}] stage knob inside the RX", now is not None and now != was and
               E("document.querySelector('.sub-node[data-name=\"eq/pilot\"] .sub-tune').classList.contains('moved')") == (now == "false"),
               f"pilot_tracking {was} -> {now}; {msg()[0][:60]!r}")
            before = msg()[0]; E(sw + ".click()"); wait_msg(before); settle(60)
        else:
            ok(f"[{be}] stage knob inside the RX (locked, says why)", E(sw + ".disabled") and
               bool(E("document.querySelector('#in-knobs [data-knob=\"pilot_tracking\"] .reason')?.textContent")))
        E("document.querySelector('.sub-node[data-name=\"cfo\"] .sub-code-btn').dispatchEvent(new MouseEvent('click', {bubbles: true}))"); time.sleep(1.5)
        ok(f"[{be}] stage code card", E("document.querySelectorAll('#sub-code pre').length") > 0)
        E("document.querySelector('#sub-code button').click()")
        k0 = E("document.querySelector('#sub-world').getAttribute('transform')")
        E("document.querySelector('#subsvg').dispatchEvent(new WheelEvent('wheel', {deltaY: -200, ctrlKey: true, clientX: 400, clientY: 300, bubbles: true, cancelable: true}))"); time.sleep(0.3)
        k1 = E("document.querySelector('#sub-world').getAttribute('transform')")
        ok(f"[{be}] stage graph ctrl+wheel zoom", k0 != k1)
        E("document.querySelector('#in-fit').click()"); time.sleep(0.3)
        ok(f"[{be}] Fit", E("document.querySelector('#sub-world').getAttribute('transform')") != k1)
        if be == "rtl" and not E("document.querySelector('#in-trace').hidden"):
            E("Sub.pick('demap')"); time.sleep(1)
            E("document.querySelector('#in-trace').click()")
            for _ in range(120):
                time.sleep(1)
                if E("document.querySelectorAll('.sub-node.rtl-mini').length"):
                    break
            ok(f"[{be}] trace this packet", E("document.querySelectorAll('.sub-node.rtl-mini').length") > 0,
               E("document.querySelector('#in-msg').textContent")[:120])
        E("document.querySelector('#in-close').click()"); time.sleep(0.5)
        ok(f"[{be}] RX closes", E("document.querySelector('#inside').hidden") and not E("document.querySelector('#graphview').closest('section,div').hidden"))
    chain_editor()
    chain_roundtrip()
    UG.graph_edit(E, ok, _tier, graph_has, settle)
    UP.presets(E, ok, _tier, settle)
    UF.fit(E, ok, _tier, settle)
    UR.public(E, ok, _tier)
    UL.release(E, ok, json.loads(urllib.request.urlopen(URL.rstrip('/') + '/api/release', timeout=30).read()), _args[:1] == ["--own"])
    UE.empty_refills(E, ok)     # an empty message refills a cleared accumulating view
    UGL.glances(E, ok)
    ULY.layout(E, c.call, ok)
    UD.demos(E, c.call, ok, json.loads(urllib.request.urlopen(URL.rstrip('/') + '/api/demos', timeout=30).read()))
    UT.touch(E, ok, c.call)
    US.slots(ok, port)
    UWD.words(E, ok, _tier)                                         # no code key a visitor reads
    UC.canvases(E, c.call, ok)                               # every canvas's backing store = CSS size x dpr, 1x and 2x
    UW.sweep(E, c.call, ok)                                  # every knob set once, seven invariants after each
    errs = json.loads(E("JSON.stringify(window.__errs || [])"))
    ok("no JavaScript errors", not errs, "; ".join(errs)[:300])
    UCSP.check(E, ok, csp)
finally:
    ch.kill(); ch.wait(10)
print(f"\n{len(oks)} pass, {len(fails)} fail")
for f in fails:
    print("  FAIL", f)
sys.exit(1 if fails or not oks else 0)   # a gate: a failing check (or none run) is a non-zero exit
