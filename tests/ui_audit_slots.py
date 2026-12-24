# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The shared visitor places, for tests/ui_audit.py (kept apart so that file does not grow). On a private public
instance of its own with one place (``own("public", max_visitors=1)``): a tab is hidden and pauses its stream at once
(a pause sent, the stream still open), and after the grace (``?hidden_grace_s=``) closes it, freeing the place; a
newcomer refused meanwhile reads the cap the server sent and a retry countdown, and enters by itself once the place
frees; the hidden tab shown again resumes ("resumed"); a tab with no interaction (``?away_s=``) pauses, closes its
stream and offers Resume, which reopens it. Hidden is emulated: ``document.hidden`` overridden and the page's own
``visibilitychange`` dispatched. Each tab is a target of the audit's browser (``port``), driven over its own DevTools
connection. ``ok`` records a check."""
import json
import re
import time
import urllib.request

from audit_instance import own
from test_ui import _Cdp
from ui_audit_presets import _until

GRACE_S = 2
CAP = 1                  # the places its own instance is given: the page must name what the server sent
SENT = ("(() => { const o = WebSocket.prototype.send; window.__sent = [];"
        " WebSocket.prototype.send = function (d) { window.__sent.push(String(d)); return o.call(this, d); }; })()")
STATE = ("(() => { const p = document.querySelector('#presence') || {hidden: true, dataset: {}};"
         " return [document.querySelector('#status').textContent, sock ? sock.readyState : null,"
         " p.hidden ? '' : p.textContent, p.dataset.state || '']; })()")
LIVE = "(/^(live|computed)/.test(document.querySelector('#status').textContent) && sock && sock.readyState === 1)"


def _live(E, t=45):
    """Streaming, and still so a moment later (a refused visitor's stream opens only to say so, then closes)."""
    if not _until(E, LIVE, t):
        return False
    time.sleep(1.5)
    return bool(E(LIVE))


def _set_hidden(E, hidden: bool):
    v = "true" if hidden else "false"
    E("Object.defineProperty(document, 'hidden', {configurable: true, get: () => %s});"
      " Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => '%s'});"
      " document.dispatchEvent(new Event('visibilitychange'))" % (v, "hidden" if hidden else "visible"))


def slots(ok, port):
    url, stop = own("public", max_visitors=CAP)
    tabs = []

    def tab(query):
        made = json.loads(urllib.request.urlopen(urllib.request.Request(
            f"http://127.0.0.1:{port}/json/new?{url}?{query}", method="PUT"), timeout=30).read())
        c = _Cdp(made["webSocketDebuggerUrl"])
        tabs.append(made["id"])
        _until(c.eval, "document.readyState === 'complete' && typeof Presence === 'object'", 30)
        c.eval(SENT + "; window.__errs = []; window.addEventListener('error', e => window.__errs.push(String(e.message)))")
        return made["id"], c.eval

    def close(tid):
        urllib.request.urlopen(f"http://127.0.0.1:{port}/json/close/{tid}", timeout=30).read()
        tabs.remove(tid)

    try:
        a_id, A = tab(f"hidden_grace_s={GRACE_S}")
        ok("[slots] the first visitor takes the one place", _live(A, 60), str(A(STATE)))
        b_id, B = tab("")
        said = _until(B, "(() => { const t = document.querySelector('#presence').textContent;"
                         " return /in use; retrying in/.test(t) && t; })()", 30)
        ok("[slots] a newcomer is told every place is in use, with the cap, and a retry countdown",
           bool(said) and re.fullmatch(rf"All {CAP} places are in use; retrying in \d+ s", said) is not None, str(said))
        _set_hidden(A, True)
        time.sleep(0.3)
        st = A(STATE)
        ok("[slots] a hidden tab pauses its stream at once and keeps it open",
           '{"cmd":"pause"}' in A("window.__sent") and st[1] == 1 and A("document.querySelector('#play')"
                                                                         ".getAttribute('aria-pressed')") == "false",
           f"{st}; sent {A('window.__sent')}")
        freed = _until(A, "sock === null || sock.readyState === 3", GRACE_S + 5)
        ok(f"[slots] hidden past the grace ({GRACE_S} s), it closes its stream", bool(freed), str(A(STATE)))
        ok("[slots] the refused newcomer enters by itself once the place frees", _live(B), str(B(STATE)))
        ok("[slots] the newcomer's waiting note is gone", B(STATE)[2] == "", str(B(STATE)))
        close(b_id)
        time.sleep(1)
        _set_hidden(A, False)
        back = _until(A, f"{LIVE} && document.querySelector('#presence').textContent === 'resumed'", 45)
        ok("[slots] shown again, the hidden tab reconnects and says resumed", bool(back), str(A(STATE)))
        close(a_id)
        time.sleep(1)
        c_id, C = tab("away_s=20")
        ok("[slots] an away visitor's tab streams first", _live(C, 60), str(C(STATE)))
        away = _until(C, "document.querySelector('#presence').dataset.state === 'away'", 30)
        st = C(STATE)
        ok("[slots] with no interaction it pauses, closes its stream and offers Resume",
           bool(away) and st[1] is None and "Paused while you were away." in st[2] and
           C("document.querySelector('#presence button')?.textContent") == "Resume", str(st))
        C("document.querySelector('#presence button').click()")
        ok("[slots] Resume reconnects", _live(C), str(C(STATE)))
        errs = C("JSON.stringify(window.__errs || [])")
        ok("[slots] no JavaScript errors in the visitor tabs", errs in (None, "[]"), str(errs))
    finally:
        for tid in list(tabs):
            close(tid)
        stop()
