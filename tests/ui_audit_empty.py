# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""An empty message refills a cleared view, for tests/ui_audit.py: a run whose packets carry no elements (a receiver
that decodes no symbols sends the constellation as shape [0, 2]) must replace the view the setting change cleared, so
the panel says what it holds and never stays "Cleared ... filling again" while the stream runs. Names no block: for
every view that adds up over packets (app.js ACCUMULATED) on every block that shows it, it clears the views, sends
one empty message through the page's own decode and handle, and reads the view and its caption back."""
import json, sys, time

EMPTY = """(() => {
  const out = [];
  S.holdAccumulated = false;   // as a run's header does
  clearAccumulated();
  for (const [block, b] of Object.entries(S.blocks)) for (const view of ACCUMULATED) {
    if (!b.order.includes(view)) continue;
    const head = new TextEncoder().encode(JSON.stringify({ view, block, basis: b.basis[view], dtype: 'f32', shape: [0] }));
    const buf = new ArrayBuffer(4 + head.length);
    new DataView(buf).setUint32(0, head.length, true); new Uint8Array(buf, 4).set(head);
    const [h, body] = decode(buf);
    handle(h, body);
    out.push([block, view, view in b.views]);
  }
  draw();     // now, before the stream's next message: the captions as the empty messages left them
  return out.map(([block, view, held]) => {
    const p = document.querySelector(`.panel[data-block="${block}"][data-view="${view}"] .caption`);
    return [block + '/' + view, held, p ? p.textContent : null]; }); })()"""


SHOWN = """(() => { const e = ACCUMULATED.map((v) => Object.keys(S.blocks).find((n) => S.blocks[n].order.includes(v)))
  .find(Boolean); if (e && S.sel !== e) select(e); return e; })()"""


def empty_refills(E, ok):
    E(SHOWN); time.sleep(1)     # a block whose panels include an accumulating view, so its caption is on screen
    got = E(EMPTY) or []
    ok("[empty] an accumulating view is on a block to try", bool(got), "" if got else "no block shows one")
    for key, held, text in got:
        ok(f"[empty] {key}: an empty message replaces the cleared view", held)
        if text is not None:    # its panel is on screen: the caption says what it holds, not that it is refilling
            ok(f"[empty] {key}: the caption does not say Cleared after an empty message", not text.startswith(("Cleared", "Waiting for the first")),
               text[:90])


if __name__ == "__main__":     # standalone: one private demo instance
    import subprocess, tempfile, urllib.request
    from pathlib import Path
    from test_ui import _chrome, _Cdp
    from audit_instance import own
    url, stop = own("demo")
    prof = Path(tempfile.mkdtemp()) / "profile"
    ch = subprocess.Popen([_chrome(), "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={prof}",
                           "--window-size=1440,1000", "--remote-debugging-port=0", url],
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
            print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)
            if not cond:
                fails.append(name)
        empty_refills(c.eval, ok)
    finally:
        ch.terminate(); stop()
    sys.exit(1 if fails else 0)
