# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The Demo menu of the page, for tests/ui_audit.py (kept apart so that file does not grow): it lists exactly what
/api/demos says, in its order, with the server's own demo selected, and it stays in view with no sideways scroll at the
desktop width and at a phone's (390 px); the desktop emulation is restored after."""
import json
import time

MENU = r"""(() => { const s = document.querySelector('#demo'), l = s && s.closest('label');
  const r = l ? l.getBoundingClientRect() : null, h = document.querySelector('header.top'), W = innerWidth;
  return {ids: s ? [...s.options].map(o => o.value) : [], titles: s ? [...s.options].map(o => o.textContent) : [],
    value: s ? s.value : null, label: s ? s.getAttribute('aria-label') : null,
    shown: !!(r && !l.hidden && r.width > 0 && r.height > 0), inside: !!r && r.left >= 0 && r.right <= W,
    header: h.scrollWidth <= h.clientWidth && [...h.querySelectorAll('.controls > *:not([hidden])')]
      .every(n => n.getBoundingClientRect().right <= W),
    wide: document.documentElement.scrollWidth > document.documentElement.clientWidth}; })()"""
DESKTOP = {"width": 1440, "height": 1000, "deviceScaleFactor": 1, "mobile": False}   # ui_audit.py's own emulation
PHONE = {"width": 390, "height": 844, "deviceScaleFactor": 3, "mobile": True}


def demos(E, call, ok, served: dict):
    """``served``: the server's /api/demos; ``call``: the page's CDP call (the viewport is emulated)."""
    m = E(MENU)
    ok("[demos] the menu lists exactly /api/demos's demos, in order",
       m["ids"] == [d["id"] for d in served["demos"]] and m["titles"] == [d["title"] for d in served["demos"]]
       and m["label"] == "demo", json.dumps(m))
    ok("[demos] the server's own demo is selected", m["value"] == served["current"] == served["demos"][0]["id"]
       and served["demos"][0]["url"] == "./", f"{m['value']} of {served['current']}")
    try:
        for name, size in (("desktop", DESKTOP), ("phone", PHONE)):
            call("Emulation.setDeviceMetricsOverride", **size)
            time.sleep(1.0)                                          # the header re-wraps, the graph re-fits
            m = E(MENU)
            ok(f"[demos] the menu in view at {name} width ({size['width']} px), the header without overflow",
               m["shown"] and m["inside"] and m["header"] and not m["wide"], json.dumps(m))
    finally:
        call("Emulation.setDeviceMetricsOverride", **DESKTOP)
        time.sleep(1.0)
