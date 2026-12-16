# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The page under its own Content-Security-Policy, for tests/ui_audit.py (kept apart so that file does not grow): the
server's answer carries the policy (a page served without one proves nothing), a listener on every new document
collects each ``securitypolicyviolation`` (an inline style, a script, a connection the policy refuses), and the audit
ends by failing on any one of them, after the sweep has opened every panel. Names no block, knob or demo."""
from __future__ import annotations

import json
import time
import urllib.request

LISTEN = ("window.__csp = []; document.addEventListener('securitypolicyviolation', (e) => window.__csp.push("
          "`${e.violatedDirective} blocked ${e.blockedURI || 'inline'} at ${e.sourceFile || ''}:${e.lineNumber || 0}`));")


def arm(call, url):
    """Before the page's own scripts run: the listener on every new document, then a reload so the first load is
    watched too. Returns the served policy ('' when the server sent none)."""
    with urllib.request.urlopen(url, timeout=30) as r:
        policy = r.headers.get("Content-Security-Policy", "")
    call("Page.enable")
    call("Page.addScriptToEvaluateOnNewDocument", source=LISTEN)
    call("Page.reload", ignoreCache=True)
    time.sleep(2)
    return policy


def check(E, ok, policy):
    """At the audit's end: the policy was served and nothing broke it."""
    seen = json.loads(E("JSON.stringify(window.__csp || null)"))
    ok("the page is served with a Content-Security-Policy", bool(policy), policy[:120])
    ok("no Content-Security-Policy violation (words, layout, legend, every panel the sweep opened)",
       bool(policy) and seen == [], "listener not armed" if seen is None else "; ".join(seen)[:300])
