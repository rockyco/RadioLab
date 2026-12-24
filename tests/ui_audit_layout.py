# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The panel layout on the page, for tests/ui_audit.py: for every block of the graph, with random data and with a
picture, at a wide desktop, a narrow desktop and a phone, no row of #panels is left more than a quarter empty (a row
of natural-width panels, data-natural, keeps its gap), the page never scrolls sideways, a picture is at least half
the row wide on a desktop, and at 1280 px no panel that does not draw to its box (no canvas, no [data-fluid], not a
note nor a withheld view) is stretched: its content fills at least half of its width. Names no block: it reads the
nodes the page drew and finds the knob that offers a picture.

Run alone (a private instance of this checkout, or a URL): PY tests/ui_audit_layout.py [--own demo|public | URL]."""
import json, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path

EMPTY, FILLED = 0.25, 0.5
SIZES = (("1440", dict(width=1440, height=1000, deviceScaleFactor=1, mobile=False)),
         ("1280", dict(width=1280, height=900, deviceScaleFactor=1, mobile=False)),
         ("1024", dict(width=1024, height=800, deviceScaleFactor=1, mobile=False)),
         ("390", dict(width=390, height=844, deviceScaleFactor=3, mobile=True)))
DESKTOP = SIZES[0][1]
MEASURE = """(() => { const box = document.querySelector('#panels'), W = box.clientWidth;
  const gap = parseFloat(getComputedStyle(box).columnGap) || 0, rows = new Map(), thin = [];
  const body = (p) => [...p.children].filter((c) => c.tagName !== 'HEADER' && !c.classList.contains('caption'));
  [...box.children].filter((p) => p.offsetParent !== null).forEach((p) => {
    const r = p.getBoundingClientRect(), k = Math.round(r.top);
    if (!rows.has(k)) rows.set(k, []);
    rows.get(k).push([r.width, p.dataset.natural !== undefined]);
    const parts = body(p);       // a panel that does not draw to its box: its content at max-content against its width
    if (!parts.length || p.classList.contains('withheld') || p.querySelector('canvas, [data-fluid]')) return;
    const cs = getComputedStyle(p), inner = r.width - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
    let w = 0;
    for (const c of parts) { const was = c.style.width; c.style.width = 'max-content';
      w = Math.max(w, c.getBoundingClientRect().width); c.style.width = was; }
    thin.push([p.dataset.view || '?', w / inner]); });
  const empty = [...rows.values()].filter((ws) => !ws.every(([, n]) => n))
    .map((ws) => 1 - (ws.reduce((a, [w]) => a + w, 0) + gap * (ws.length - 1)) / W);
  const pics = [...box.querySelectorAll('.panel[data-view="media"] canvas')].map((c) => c.getBoundingClientRect().width / W);
  const d = document.documentElement;
  return {empty: Math.max(0, ...empty), rows: rows.size, pics, thin, over: d.scrollWidth - d.clientWidth}; })()"""
# a zoom-step row (review 3, finding 5): its last step is in view, or the row shows a cue (a faded edge) that more lies
# beyond; scrolled to its end, the last step is in view. ``p`` the large view; null when it has no steps.
STEPS_CUED = """((p) => { const bar = p.querySelector('.zoom-steps'); if (!bar || !bar.lastElementChild) return null;
  const inView = () => { const b = bar.getBoundingClientRect(), r = bar.lastElementChild.getBoundingClientRect();
    return r.left >= b.left - 1 && r.right <= b.right + 1 && r.right <= innerWidth + 1; };
  const cs = getComputedStyle(bar), mask = cs.maskImage || cs.webkitMaskImage || 'none';
  const shown = inView(), cued = mask !== 'none', was = bar.scrollLeft;
  bar.scrollLeft = bar.scrollWidth; const reached = inView(); bar.scrollLeft = was;
  return {last: bar.lastElementChild.textContent, shown, cued, reached, ok: (shown || cued) && reached}; })"""
# the large envelope on a phone (review 2, finding 5): its header's rows (the zoom steps one row) and its caption in view
ZOOM_HEADER = """(() => { const b = Object.keys(S.blocks).find((n) => (S.blocks[n].views || {}).envelope);
  if (!b) return null; Zoom.open(b, 'envelope'); const p = document.querySelector('.zoom-view');
  const kids = [...p.querySelector('header').children].filter((c) => c.offsetParent !== null);
  const boxes = kids.flatMap((c) => c.classList.contains('zoom-steps') ? [...c.children] : [c])   // a step that wraps is a row
    .map((c) => c.getBoundingClientRect()).filter((r) => r.width > 0).map((r) => (r.top + r.bottom) / 2).sort((x, y) => x - y);
  const tops = {size: boxes.filter((y, i) => !i || y - boxes[i - 1] > 8).length};   // rows: centres more than 8 px apart
  const cap = p.querySelector(':scope > .caption'), r = cap && cap.getBoundingClientRect();
  const out = {block: b, rows: tops.size, caption: !!r && r.height > 0 && r.bottom <= innerHeight && r.top >= 0,
               steps: (%s)(p)};
  Zoom.close(); return out; })()""" % STEPS_CUED.replace("%", "%%")
PICTURE = """Object.entries(S.knobs).map(([b, ks]) => [b, (ks || []).find((k) => (k.allowed || []).includes('image')
  && !(k.disabled || {}).image)]).filter(([, k]) => k).map(([b, k]) => [b, k.name, String(k.value)])[0] || null"""


def _set(E, block, name, value, t=120):
    E(f"setKnob({json.dumps(block)}, {json.dumps(name)}, {json.dumps(value)})")
    for _ in range(int(t / 0.5)):
        time.sleep(0.5)
        k = E(f"(S.knobs[{json.dumps(block)}] || []).find((k) => k.name === {json.dumps(name)})")
        if k and str(k.get("value")) == value and E("document.querySelector('#status').textContent").startswith(("live", "computed", "replay")):
            break
    time.sleep(4)   # the run's views arrive
    filled(E)


def filled(E, t=60, step=0.25):
    """Wait until the packet table holds every packet its run declares (the header's ``tally``): a run just started has
    one, and a table of one cell under its caption reads as an empty panel. A run without a tally is not waited for;
    one that never fills is measured as it is after ``t`` seconds. True when it filled."""
    for _ in range(int(t / step)):
        if E("!(S.header && S.header.tally) || S.rows.size >= S.header.tally.packets"):
            return True
        time.sleep(step)
    return False


def layout(E, call, ok):
    blocks = E("[...document.querySelectorAll('#graphview .node')].map((n) => n.dataset.block)") or []
    pic = E(PICTURE)
    was = E("S.sel")
    datas = ["random"] + (["image"] if pic else [])
    if not pic:
        ok("[layout] a knob offers a picture", False, "no knob allows 'image' here: the picture rows go unchecked")
    for data in datas:
        if pic:
            _set(E, pic[0], pic[1], data)
        for label, size in SIZES:
            call("Emulation.setDeviceMetricsOverride", **size)
            time.sleep(0.8)
            wide, over, small, thin, seen = [], [], [], [], 0
            for b in blocks:
                E(f"select({json.dumps(b)})")
                time.sleep(0.6)
                m = E(MEASURE)
                if m["empty"] > EMPTY:
                    wide.append(f"{b} {m['empty']:.0%}")
                if m["over"] > 1:
                    over.append(f"{b} +{m['over']}px")
                seen += len(m["pics"])
                small += [f"{b} {p:.0%}" for p in m["pics"] if p < 0.5]
                thin += [f"{b}/{v} {f:.0%}" for v, f in m["thin"] if f < FILLED]
            ok(f"[layout] {data} @{label}: no row more than {EMPTY:.0%} empty", not wide, ", ".join(wide))
            ok(f"[layout] {data} @{label}: no sideways scroll", not over, ", ".join(over))
            if label == "1280":
                ok(f"[layout] {data} @{label}: no panel's content under {FILLED:.0%} of its width", not thin,
                   ", ".join(thin))
            if label == "390" and data == "random":
                z = E(ZOOM_HEADER)
                ok(f"[layout] @{label}: the large envelope's header in <= 2 rows, its caption in view",
                   z is None or (z["rows"] <= 2 and z["caption"]), json.dumps(z))
                ok(f"[layout] @{label}: the zoom steps' last in view or cued, and reached by scrolling",
                   z is None or z["steps"] is None or z["steps"]["ok"], json.dumps(z))
            if data != "random" and label != "390":
                ok(f"[layout] {data} @{label}: a picture is at least half the row", seen and not small,
                   f"{seen} picture(s); " + ", ".join(small))
    call("Emulation.setDeviceMetricsOverride", **DESKTOP)
    if pic and pic[2] != datas[-1]:
        _set(E, pic[0], pic[1], pic[2])
    if was:
        E(f"select({json.dumps(was)})")
    time.sleep(0.5)


if __name__ == "__main__":
    REPO = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(REPO / "tests"), str(REPO)]
    from test_ui import _chrome, _Cdp
    from audit_instance import own
    a = sys.argv[1:]
    url = next(x for x in own(a[1]) if isinstance(x, str) and x.startswith("http")) if a[:1] == ["--own"] else a[0]
    prof = Path(tempfile.mkdtemp(prefix="layout-audit-")) / "profile"
    ch = subprocess.Popen([_chrome(), "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={prof}",
                           "--window-size=1440,1000", "--remote-debugging-port=0", url],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    fails = []
    try:
        pf = prof / "DevToolsActivePort"
        while not pf.exists():
            time.sleep(0.1)
        with urllib.request.urlopen(f"http://127.0.0.1:{int(pf.read_text().split()[0])}/json/list") as r:
            c = _Cdp(next(t for t in json.load(r) if t["type"] == "page")["webSocketDebuggerUrl"])
        c.call("Emulation.setDeviceMetricsOverride", **DESKTOP)
        for _ in range(120):
            time.sleep(0.5)
            if (c.eval("document.querySelector('#status').textContent") or "").startswith(("live", "computed", "replay")):
                break
        time.sleep(4)

        def ok(name, cond, detail=""):
            fails.extend([] if cond else [name])
            print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)
        layout(c.eval, c.call, ok)
    finally:
        ch.kill(); ch.wait(10)
    print(f"{len(fails)} fail")
    sys.exit(1 if fails else 0)
