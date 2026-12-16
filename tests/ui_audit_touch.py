# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Block clicks and touch on the main graph, for tests/ui_audit.py (kept apart so that file does not grow). A click, or
Enter, selects a block and opens no popover; the editor's popover opens from the block's ⋯, a double-click or the "e"
key, and Escape closes it; the ⋯ shows on exactly the blocks the chain holds. Under phone emulation a one-finger swipe
that starts on a block scrolls the page and leaves the block where it lies, a tap selects without a popover, a long press
opens it; on an open stage diagram a tap selects a stage, one finger scrolls the page and leaves the diagram as it
was, two fingers zoom it.
The input is the browser's own (Input.dispatch*Event), so its gesture handling decides. ``E`` evaluates JavaScript in the
page, ``ok`` records a check, ``call`` sends a DevTools command; the desktop emulation is restored afterwards."""
import time

from ui_audit_presets import _until

NODE = "document.querySelector('#graphview .node[data-block=\"%s\"]')"
POP = "(() => { const p = document.querySelector('#ge-pop'); return p.hidden ? null : (p.dataset.block || ''); })()"
SEL = "(document.querySelector('#graphview .node.sel') || {dataset: {}}).dataset.block || null"
DOTS = ("[...document.querySelectorAll('#graphview .node')].filter((n) => { const b = n.querySelector('.edit-toggle');"
        " return b && !b.hidden; }).map((n) => n.dataset.block)")
SUB = ("[document.querySelector('#sub-world').getAttribute('transform'),"
       " [...document.querySelectorAll('#subsvg .sub-node')].map((g) => g.getAttribute('transform')).join(';')]")
KEYS = {"Escape": ("Escape", 27, ""), "Enter": ("Enter", 13, "\r"), "e": ("KeyE", 69, "e")}


def _at(E, el):
    """The viewport centre of the element the expression ``el`` names, scrolled to the middle of the view first."""
    return E(f"(() => {{ const el = {el}; if (!el) return null; el.scrollIntoView({{block: 'center', inline: 'center'}});"
             " const r = el.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")


def _click(call, xy, count=1):
    call("Input.dispatchMouseEvent", type="mouseMoved", x=xy[0], y=xy[1])
    for n in range(1, count + 1):   # a double-click is two presses, the second with clickCount 2
        call("Input.dispatchMouseEvent", type="mousePressed", x=xy[0], y=xy[1], button="left", buttons=1, clickCount=n)
        call("Input.dispatchMouseEvent", type="mouseReleased", x=xy[0], y=xy[1], button="left", buttons=0, clickCount=n)


def _key(call, key):
    code, vk, text = KEYS[key]
    call("Input.dispatchKeyEvent", type="keyDown", key=key, code=code, windowsVirtualKeyCode=vk, text=text)
    call("Input.dispatchKeyEvent", type="keyUp", key=key, code=code, windowsVirtualKeyCode=vk)


def _close(E, call):
    if E(POP) is not None:
        _key(call, "Escape")
    return _until(E, "document.querySelector('#ge-pop').hidden", 5)


def _gesture(call, frames, hold=0.0):
    """One touch gesture: ``frames`` are lists of (x, y) points, the first touches down, the rest move; then all lift."""
    pts = lambda f: [{"x": x, "y": y, "id": i, "radiusX": 4, "radiusY": 4, "force": 1} for i, (x, y) in enumerate(f)]
    call("Input.dispatchTouchEvent", type="touchStart", touchPoints=pts(frames[0]))
    time.sleep(hold)
    for f in frames[1:]:
        call("Input.dispatchTouchEvent", type="touchMove", touchPoints=pts(f))
        time.sleep(0.016)
    call("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])


def _swipe(E, call, xy):
    """A one-finger vertical swipe from ``xy``, the way the page has room to scroll; window.scrollY before and after."""
    y0, top = E("[window.scrollY, document.documentElement.scrollHeight - window.innerHeight]")
    d = -240 if y0 < top - 60 else 240   # the finger moves up: the page scrolls down
    _gesture(call, [[(xy[0], xy[1] + d * i / 12)] for i in range(13)])
    time.sleep(0.8)
    return y0, E("window.scrollY")


def desktop(E, ok, call, names, dots):
    bad = {k: [] for k in ("click", "dots", "esc", "dbl", "enter", "e")}
    for n in names:   # in order: each click moves the selection off the block before
        _close(E, call)
        _click(call, _at(E, NODE % n + ".querySelector('header b')")); time.sleep(0.5)
        if E(POP) is not None or E(SEL) != n:
            bad["click"].append(n)
        if n not in dots:
            continue
        _click(call, _at(E, NODE % n + ".querySelector('.edit-toggle')"))
        if not _until(E, f"{POP} === '{n}'", 10):
            bad["dots"].append(n)
        _key(call, "Escape")
        if not _until(E, "document.querySelector('#ge-pop').hidden", 5):
            bad["esc"].append(n)
        _click(call, _at(E, NODE % n + ".querySelector('header b')"), 2)
        if not _until(E, f"{POP} === '{n}'", 10):
            bad["dbl"].append(n)
    for n in reversed(names):   # the keys on the focused block, the selection again moving off the block before
        _close(E, call)
        E(NODE % n + ".focus()")
        _key(call, "Enter"); time.sleep(0.5)
        if E(POP) is not None or E(SEL) != n:
            bad["enter"].append(n)
        if n in dots:
            _key(call, "e")
            if not _until(E, f"{POP} === '{n}'", 10):
                bad["e"].append(n)
    _close(E, call)
    every = f"every block ({len(names)})"
    ok(f"[touch] a click selects {every} and opens no popover", names and not bad["click"], ", ".join(bad["click"]))
    ok("[touch] Enter on a focused block selects it, no popover", names and not bad["enter"], ", ".join(bad["enter"]))
    ok(f"[touch] the ⋯ of each chain block ({len(dots)}) opens its popover", dots and not bad["dots"], ", ".join(bad["dots"]))
    ok("[touch] Escape closes the popover", dots and not bad["esc"], ", ".join(bad["esc"]))
    ok("[touch] a double-click on a chain block opens its popover", dots and not bad["dbl"], ", ".join(bad["dbl"]))
    ok("[touch] the e key on a focused chain block opens its popover", dots and not bad["e"], ", ".join(bad["e"]))


def phone(E, ok, call, names, dots):
    moved, still = [], []
    for n in names:   # a swipe that starts on any block scrolls the page and never drags the block
        _close(E, call)
        xy = _at(E, NODE % n + ".querySelector('header b')")
        p0 = E(f"[{NODE % n}.style.left, {NODE % n}.style.top]")
        y0, y1 = _swipe(E, call, xy)
        if y1 == y0:
            still.append(n)
        if E(f"[{NODE % n}.style.left, {NODE % n}.style.top]") != p0 or E(POP) is not None:
            moved.append(n)
    ok(f"[touch] phone: a one-finger swipe on each block ({len(names)}) scrolls the page", names and not still, ", ".join(still))
    ok("[touch] phone: the swipe leaves every block where it lies, no popover", names and not moved, ", ".join(moved))
    _close(E, call)
    target = next((n for n in dots if n != E(SEL)), None)
    if target:
        _gesture(call, [[tuple(_at(E, NODE % target + ".querySelector('header b')"))]], hold=0.08); time.sleep(0.9)
    ok("[touch] phone: a tap selects a block, no popover", target and E(SEL) == target and E(POP) is None, str(target))
    if target:
        _gesture(call, [[tuple(_at(E, NODE % target + ".querySelector('header b')"))]], hold=0.9)
    ok("[touch] phone: a long press opens the block's popover", target and _until(E, f"{POP} === '{target}'", 5), str(target))
    _close(E, call)
    inside = E("(() => { const b = [...document.querySelectorAll('#graphview .node .acts .open')]"
               ".find((x) => !x.classList.contains('code-toggle') && !x.classList.contains('edit-toggle'));"
               " if (!b) return null; b.click(); return b.closest('.node').dataset.block; })()")
    ran = inside and _until(E, "!document.querySelector('#inside').hidden && !!document.querySelector('#sub-world')"
                               " && document.querySelectorAll('#subsvg .sub-node').length > 0", 30)
    if not ran:
        ok("[touch] phone: an inside view opens", False, str(inside))
        return
    time.sleep(1)
    stage = E("(() => { const g = [...document.querySelectorAll('#subsvg .sub-node')].find((n) => !n.classList.contains('sel'));"
              " return g ? g.dataset.name : null; })()")
    _gesture(call, [[tuple(_at(E, f"document.querySelector('#subsvg .sub-node[data-name=\"{stage}\"] rect')"))]], hold=0.08)
    ok("[touch] phone: a tap on a stage selects it", stage and _until(E, f"document.querySelector('#subsvg .sub-node.sel')?.dataset.name"
                                                                      f" === '{stage}'", 10), str(stage))
    time.sleep(1)
    # the check is who takes the gesture, the page or the diagram: room to scroll, however short the view's content
    E("document.body.style.paddingBottom = document.documentElement.scrollHeight < 2 * innerHeight ? '100vh' : ''")
    xy = _at(E, "document.querySelector('#subsvg')")
    s0 = E(SUB)
    y0, y1 = _swipe(E, call, xy)
    ok(f"[touch] phone: one finger on the {inside} stage diagram scrolls the page, the diagram unmoved",
       y1 != y0 and E(SUB) == s0, f"scrollY {y0} -> {y1}")
    xy = _at(E, "document.querySelector('#subsvg')"); y0 = E("window.scrollY")
    _gesture(call, [[(xy[0] - 30 - 9 * i, xy[1]), (xy[0] + 30 + 9 * i, xy[1])] for i in range(11)])
    time.sleep(0.5)
    s1 = E(SUB)
    scale = lambda t: (t or "").partition("scale(")[2]   # a zoom, not the pan a lone pointer makes
    ok("[touch] phone: two fingers zoom the stage diagram, the page stays", scale(s1[0]) != scale(s0[0]) and E("window.scrollY") == y0,
       f"{s0[0]} -> {s1[0]}")
    E("document.body.style.paddingBottom = ''; document.querySelector('#in-close').click()")
    _until(E, "document.querySelector('#inside').hidden", 10)


def touch(E, ok, call):
    """``call(method, **params)`` sends one DevTools command to the audited page."""
    if not E("document.querySelector('#inside').hidden"):
        E("document.querySelector('#in-close').click()")
    _until(E, "document.querySelectorAll('#graphview .node').length > 0", 30)
    names = E("[...document.querySelectorAll('#graphview .node')].map((n) => n.dataset.block)") or []
    chain = [b["name"] for b in (E("ChainEdit.state()") or {}).get("blocks", [])]
    dots = E(DOTS) or []
    ok("[touch] the ⋯ shows on exactly the blocks the chain holds", dots and sorted(dots) == sorted(n for n in names if n in chain),
       f"{', '.join(dots)} / chain {', '.join(chain)}")
    desktop(E, ok, call, names, dots)
    call("Emulation.setDeviceMetricsOverride", width=390, height=780, deviceScaleFactor=2, mobile=True)
    call("Emulation.setTouchEmulationEnabled", enabled=True, maxTouchPoints=5)
    time.sleep(1.5)
    try:
        phone(E, ok, call, E("[...document.querySelectorAll('#graphview .node')].map((n) => n.dataset.block)") or [],
              E(DOTS) or [])
    finally:
        call("Emulation.setTouchEmulationEnabled", enabled=False)
        call("Emulation.setDeviceMetricsOverride", width=1440, height=1000, deviceScaleFactor=1, mobile=False)
        E("window.scrollTo(0, 0)"); time.sleep(1)
