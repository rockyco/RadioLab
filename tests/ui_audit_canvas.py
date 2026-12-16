# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Every canvas's backing store matches its displayed size, for tests/ui_audit.py (kept apart so that file does not
grow); runs on its own too: ``python tests/ui_audit_canvas.py --own demo|public | URL [--shot PNG [BLOCK]]``. Read from the
page: at 1x and 2x (DevTools ``deviceScaleFactor``), every block of the main graph selected in turn, then every
inside view opened and each of its stages picked; after each, every shown canvas's ``width x height`` must be its
``clientWidth x clientHeight`` x devicePixelRatio (+-1 px). A canvas drawn while its panel was tiny or detached and
never drawn again at its real size is stretched by the browser (blurred); this is that check (check a of
lab/ui5-visual-20261213 tests/ui_audit_visual.py). A check that ranged over nothing fails. Names no block or demo."""
from __future__ import annotations

import base64
import json
import time

READ = r"""(() => {
  const dpr = window.devicePixelRatio || 1, out = [];
  document.querySelectorAll("canvas").forEach((c) => {
    if (!c.getClientRects().length || !(c.clientWidth > 0) || !(c.clientHeight > 0)) return;
    const p = c.closest(".panel");
    out.push({ id: p ? (p.dataset.block || "") + "/" + (p.dataset.view || p.querySelector("header > b")?.textContent || "")
      : c.className, cw: c.clientWidth, ch: c.clientHeight, w: c.width, h: c.height });
  });
  return JSON.stringify({ dpr, canvases: out });
})()"""


def _measure(snap):
    d = snap["dpr"]
    bad = [f"{c['id']} {c['w']}x{c['h']} for {c['cw']}x{c['ch']}@{d}" for c in snap["canvases"]
           if abs(c["w"] - c["cw"] * d) > 1 or abs(c["h"] - c["ch"] * d) > 1]
    return len(snap["canvases"]), bad


def _select_all(E):
    """Each block of the main graph selected in turn (a press and release on its title)."""
    n = E("document.querySelectorAll('#graphview .node').length") or 0
    for i in range(n):
        E(f"""(() => {{ const n = document.querySelectorAll('#graphview .node')[{i}]; if (!n) return;
          const r = n.getBoundingClientRect(), o = {{ bubbles: true, clientX: r.x + 12, clientY: r.y + 10, pointerId: 7,
          pointerType: 'mouse', button: 0, isPrimary: true }};
          try {{ n.dispatchEvent(new PointerEvent('pointerdown', o)); n.dispatchEvent(new PointerEvent('pointerup', o)); }} catch (e) {{}}
          n.dispatchEvent(new MouseEvent('click', o)); }})()""")
        yield


def _opens(E):
    return E("[...document.querySelectorAll('#graphview .node')].filter(n => n.querySelector('button.open:not(.code-toggle)'))"
             ".map(n => n.dataset.block)") or []


def _open(E, b):
    E(f"document.querySelector('#graphview .node[data-block=\"{b}\"] button.open:not(.code-toggle)').click()")
    time.sleep(4)


def _pick(E, st):
    E("document.querySelector('#in-name') && (document.querySelector('#in-name').textContent = '')")
    E(f"Sub.pick({json.dumps(st)})")
    for _ in range(30):
        time.sleep(0.5)
        if E("document.querySelector('#in-name') && document.querySelector('#in-name').textContent"):
            break
    time.sleep(1.5)


def _close(E):
    E("document.querySelector('#in-close') && document.querySelector('#in-close').click()")
    time.sleep(1)


def snapshots(E, call, width=1440):
    """(canvases checked, the failing ones) over 1x then 2x."""
    seen, bad = 0, []

    def take():
        nonlocal seen
        n, b = _measure(json.loads(E(READ)))
        seen += n
        bad.extend(x for x in b if x not in bad)
    for dpr in (1, 1.25, 1.5, 2):     # 1x, the laptop scalings (125 %, 150 %), 2x
        call("Emulation.setDeviceMetricsOverride", width=width, height=1000, deviceScaleFactor=dpr, mobile=False)
        E("window.dispatchEvent(new Event('resize'))")
        time.sleep(2.5)
        for _ in _select_all(E):
            time.sleep(2.0)
            take()
        for b in _opens(E):
            _open(E, b)
            take()
            for st in E("[...document.querySelectorAll('.sub-node')].map(g => g.dataset.name)") or []:
                _pick(E, st)
                take()
            _close(E)
    call("Emulation.setDeviceMetricsOverride", width=width, height=1000, deviceScaleFactor=1, mobile=False)
    return seen, bad


def canvases(E, call, ok):
    """The check, recorded through ``ok``."""
    seen, bad = snapshots(E, call)
    ok(f"[canvas] every canvas's backing store is its CSS size x devicePixelRatio, at 1x, 1.25x, 1.5x and 2x ({seen} checked, "
       f"{len(bad)} failing)", seen > 0 and not bad, "ranged over nothing" if not seen else "; ".join(bad)[:600])
    return seen, bad


def shot(E, call, path, block=None, width=1440):
    """An inside view (``block``, else the first), opened at 2x with its first plotted stage picked, saved as a PNG."""
    call("Emulation.setDeviceMetricsOverride", width=width, height=1000, deviceScaleFactor=2, mobile=False)
    time.sleep(2)
    opens = _opens(E)
    b = block if block in opens else (opens or [None])[0]
    if b:
        _open(E, b)
        for st in E("[...document.querySelectorAll('.sub-node')].map(g => g.dataset.name)") or []:
            _pick(E, st)     # the first stage whose panels draw a canvas, scrolled into view
            if E("!!document.querySelector('#in-panels canvas')"):
                E("document.querySelector('#in-name').scrollIntoView()")
                time.sleep(1)
                break
    png = call("Page.captureScreenshot", format="png")["data"]
    with open(path, "wb") as f:
        f.write(base64.b64decode(png))
    _close(E)
    call("Emulation.setDeviceMetricsOverride", width=width, height=1000, deviceScaleFactor=1, mobile=False)


if __name__ == "__main__":
    import subprocess
    import sys
    import tempfile
    import urllib.request
    from pathlib import Path
    sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
    from audit_instance import own
    from test_ui import _chrome, _Cdp
    args = sys.argv[1:]
    png = args[args.index("--shot") + 1] if "--shot" in args else None
    url, stop = own(args[1]) if args[:1] == ["--own"] else (args[0], lambda: None)
    url = url if isinstance(url, str) else next(x for x in url if str(x).startswith("http"))
    prof = Path(tempfile.mkdtemp(prefix="radiolab-canvas-"))
    ch = subprocess.Popen([_chrome(), "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars",
                           f"--user-data-dir={prof}", "--window-size=1440,1000", "--remote-debugging-port=0", url],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    fails = []
    try:
        pf = prof / "DevToolsActivePort"
        while not pf.exists():
            time.sleep(0.1)
        port = int(pf.read_text().split()[0])
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list") as r:
            page = next(t for t in json.load(r) if t["type"] == "page")
        c = _Cdp(page["webSocketDebuggerUrl"])
        time.sleep(8)

        def ok(name, cond, detail=""):
            print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  -- {detail}"))
            if not cond:
                fails.append(name)
        if png:     # the screenshot alone
            shot(c.eval, c.call, png, args[args.index("--shot") + 2] if len(args) > args.index("--shot") + 2 else None)
        else:
            canvases(c.eval, c.call, ok)
    finally:
        ch.kill(); ch.wait(10); stop()
    sys.exit(1 if fails else 0)
