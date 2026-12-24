# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The hosted tier's refused backend for tests/ui_audit.py (kept apart so that file does not grow): the reference
receiver is listed in the Backend list with its reason as the tooltip, and picking it shows that reason as a refusal
(the inspector's message in the error style; the status line says "refused" until the next packet), as the other
refusals do, while the stream stays on the backend it runs. The recorded board run, played to its end (at 16x), stops
there: the page says it ended and offers the live backends and a replay by button, and the stream stays on board (it
neither loops silently nor drops to another backend); a button switches. ``E`` evaluates JavaScript in the page,
``ok`` records a check."""
import time

OPTION = ("(() => { const o = [...document.querySelectorAll('#backend option')].find((x) => x.value === 'reference');"
          " return o ? [o.textContent, o.title] : null; })()")
AFTER = ("(() => { const m = document.querySelector('#insp-msg'); return [m.textContent, m.classList.contains('err'),"
         " document.querySelector('#backend').value, S.header && S.header.backend]; })()")


def reference(E, ok, tier):
    if tier != "public":
        return
    opt = E(OPTION)                 # the menu lists only what runs (review 2026-12-15, finding 9): never the refused
    why = E("S.refusedBackends && S.refusedBackends.reference")
    ok("[refusal] hosted: the reference backend is not offered, the session names its reason",
       opt is None and bool(why) and "own machine" in why, f"option {opt}, reason {why!r}")
    if not why:
        return
    be0 = E("[document.querySelector('#backend').value, S.header && S.header.backend]")
    E("setKnob('rx', 'backend', 'reference')")   # the set a URL or a script still makes
    time.sleep(1)
    got = E(AFTER)
    ok("[refusal] setting reference says why (the server's reason, as an error) and the stream stays on its backend",
       got[0] == why and got[1] and got[2:] == be0, str(got)[:200])


END = ("(() => { const b = document.querySelector('#replay-end'); return [!b.hidden,"
       " [...b.querySelectorAll('button')].map((x) => x.dataset.backend), document.querySelector('#status').textContent,"
       " S.header && S.header.backend, document.querySelector('#backend').value]; })()")


def _until(E, js, t):
    for _ in range(int(t / 0.5)):
        if E(js):
            return True
        time.sleep(0.5)
    return bool(E(js))


def replay_end(E, ok, tier):
    if tier != "public" or "board" not in E("[...document.querySelectorAll('#backend option')].map((o) => o.value)"):
        return
    E("(() => { const s = document.querySelector('#speed'); s.value = '16'; s.dispatchEvent(new Event('change'));"
      " const b = document.querySelector('#backend'); b.value = 'board'; b.dispatchEvent(new Event('change')); })()")
    ended = _until(E, "!document.querySelector('#replay-end').hidden", 240)
    time.sleep(4)   # past the end: a looping or dropping stream would show by now
    got = E(END)
    ok("[replay] the recorded board run stops at its end: says so, offers live backends and a replay, stays on board",
       ended and got[0] and got[1] == ["math", "rtl", "board"] and got[2] == "board replay ended"
       and got[3:] == ["board", "board"], str(got)[:200])
    E("document.querySelector('#replay-end button[data-backend=\"math\"]').click()")
    live = _until(E, "S.header && S.header.backend === 'math' && document.querySelector('#replay-end').hidden", 120)
    ok("[replay] switch to math switches the stream to math", live, str(E(END))[:160])
    E("(() => { const s = document.querySelector('#speed'); s.value = '1'; s.dispatchEvent(new Event('change')); })()")


def public(E, ok, tier):
    reference(E, ok, tier)
    replay_end(E, ok, tier)
