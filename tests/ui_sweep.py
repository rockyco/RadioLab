# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The UI fault sweep on its own (tests/ui_audit_sweep.py holds the checks; tests/ui_audit.py runs its --quick form):
a fresh headless Chrome on a Radio Lab page, every knob of every block set through its control and the page checked
after each set for liveness, blank panels, counters, layout at 1280 and 390 px, the knob's echo and effect and the
console; a PNG of each state at each width and an index.html contact sheet in --out. Exit 1 on a failing check, 127
when it could not run.
usage: python tests/ui_sweep.py [--quick|--full] [--out DIR] [--only BLOCK ...] (--own demo|public | URL [--shared])"""
import argparse, json, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(REPO / "tests")); sys.path.insert(0, str(REPO))
from test_ui import _chrome, _Cdp
from audit_instance import check_url, own
import ui_audit_sweep as UW

HOOKS = ("window.__errs = []; window.__swErr = 1;"
         "window.addEventListener('error', (e) => window.__errs.push(String(e.message)));"
         "window.addEventListener('unhandledrejection', (e) => window.__errs.push('rejection: ' + String(e.reason)));"
         "(() => { const ce = console.error; console.error = function (...a) {"
         " window.__errs.push('console.error: ' + a.map(String).join(' ')); return ce.apply(this, a); }; })();")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    m = ap.add_mutually_exclusive_group()
    m.add_argument("--quick", action="store_true", help="each knob once, at its first other choice (the default)")
    m.add_argument("--full", action="store_true", help="every choice of every knob under every backend")
    ap.add_argument("--own", choices=("demo", "public"), help="a private instance of this kind")
    ap.add_argument("--shared", action="store_true", help="allow a shared service's URL")
    ap.add_argument("--out", help="where the gallery goes (default: the results tree, stamped)")
    ap.add_argument("--only", nargs="*", default=[], help="sweep only these blocks (\"views\": the view settings)")
    ap.add_argument("url", nargs="?")
    a = ap.parse_args(argv)
    if a.own:
        url, stop = own(a.own)
    elif a.url:
        url, stop = check_url(a.url, a.shared), (lambda: None)
    else:
        ap.error("give --own demo|public or a URL")
    exe = _chrome()
    if not exe:
        print("could not run: no Chrome or Chromium on PATH"); return 127
    prof = Path(tempfile.mkdtemp(prefix="ui-sweep-")) / "profile"
    ch = subprocess.Popen([exe, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={prof}",
                           "--window-size=1280,900", "--remote-debugging-port=0", "about:blank"],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    fails, oks, t0 = [], [], time.monotonic()

    def ok(name, cond, detail=""):
        (oks if cond else fails).append(f"{name}: {detail}" if detail else name)
        print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)
    try:
        pf = prof / "DevToolsActivePort"
        for _ in range(300):
            if pf.exists():
                break
            time.sleep(0.1)
        port = int(pf.read_text().split()[0])
        page = next(t for t in json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list")) if t["type"] == "page")
        c = _Cdp(page["webSocketDebuggerUrl"])
        c.call("Page.enable")
        c.call("Page.addScriptToEvaluateOnNewDocument", source=HOOKS)    # errors from the first line of the page on
        c.call("Emulation.setDeviceMetricsOverride", width=1280, height=900, deviceScaleFactor=1, mobile=False)
        c.call("Page.navigate", url=url)
        for _ in range(240):
            time.sleep(0.5)
            if (c.eval("typeof S === 'object' && !!S.header && ((document.querySelector('#status') || {}).textContent || '').match(/^(live|computed|replay)/)")):
                break
        else:
            print("could not run: the page never went live"); return 127
        time.sleep(3)
        print(f"sweeping {url} ({'full' if a.full else 'quick'})", flush=True)
        UW.sweep(c.eval, c.call, ok, "full" if a.full else "quick", a.out, a.only)
        errs = c.eval("window.__errs || []")
        ok("[sweep] the whole sweep console", not errs, "; ".join(errs)[:300])
    finally:
        ch.kill(); ch.wait(10); stop()
    print(f"\n{len(oks)} pass, {len(fails)} fail, {time.monotonic() - t0:.0f} s")
    for f in fails:
        print("  FAIL", f)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
