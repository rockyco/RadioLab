# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The release panel of the page, for tests/ui_audit.py (kept apart so that file does not grow): the version button says
what /api/release says, the panel opens and closes, and the updates of the source the audit gave its own server
(audit_instance.UPDATES: one patch, one newer series whose title holds markup) show in their groups, as text. On a
server with no source the check button must stay hidden. The public tier (its /api/release has no ``title``) shows each
update's version, date and plain words only: no title (the planted markup never reaches it) and no command."""
import json

from ui_audit_presets import _until

PANEL = r"""(() => { const t = (s) => [...document.querySelectorAll(s)].map(n => n.textContent);
  return {open: !document.querySelector('#rel-panel').hidden, version: document.querySelector('#release').textContent,
    shown: !document.querySelector('#release').hidden, check: !document.querySelector('#rel-check').hidden,
    now: t('#rel-now h3'), kinds: t('#rel-updates .rel-kind'), updates: t('#rel-updates article h3'),
    markup: document.querySelectorAll('#rel-panel img, #rel-panel b').length,
    text: document.querySelector('#rel-updates').textContent, commands: document.querySelectorAll('#rel-updates code').length,
    dates: t('#rel-updates article p.caption'),
    wide: document.documentElement.scrollWidth > document.documentElement.clientWidth}; })()"""


def release(E, ok, served: dict, planted: bool):
    """``served``: the server's /api/release; ``planted``: the server reads audit_instance.UPDATES."""
    p = E(PANEL)
    ok("[release] the button names the served version", p["shown"] and p["version"] == f"v{served['version']}", f"{p['version']}")
    E("document.querySelector('#release').click()")
    p = E(PANEL)
    ok("[release] the panel opens on this release", p["open"] and p["now"] == [f"{served['version']}: {served['title']}" if served.get("title") else served["version"]] and not p["wide"],
       json.dumps(p))
    if planted:
        E("document.querySelector('#rel-check').click()")
        _until(E, "document.querySelectorAll('#rel-updates article').length > 0", 20)
        p = E(PANEL)
        words = len(p["kinds"]) == 2 and len(p["updates"]) == 2 and p["markup"] == 0 and not p["wide"]
        if served.get("title"):     # the private tier: each update's title, as text
            words = words and "<img" in p["updates"][1]
        else:                       # the public tier: version, date and plain words; no title, no command
            words = (words and all(":" not in u for u in p["updates"]) and "<img" not in p["text"]
                     and p["commands"] == 0 and len(p["dates"]) == 2 and all(d.startswith("released ") for d in p["dates"]))
        ok("[release] the source's updates show by kind, their words as text", words, json.dumps(p))
    else:
        ok("[release] no update source: no check button", p["check"] is bool(served["updates"]), json.dumps(p))
    E("document.querySelector('#rel-close').click()")
    ok("[release] the panel closes", not E(PANEL)["open"])
