# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The preset list in the graph bar for tests/ui_audit.py (kept apart so that file does not grow): it lists the six
vetted presets by title (each description its tooltip); picking one runs it, and the run's digest (ChainEdit.lastApply,
the audit's digest helper) is the one its file records; an edit pending on the graph shows "custom", Reset the preset
again; picking the clean link (the default chain) brings the default chain's digest back. The default chain is named
by the preset that is it (the listing's "default" mark), never "custom", and the bar names a preset only while the
list shows that one (AGREES). On the hosted public tier a preset runs while an arbitrary chain (POST api/chain) is
still refused. ``E`` evaluates JavaScript in the page, ``ok``
records a check; ``settle`` is the audit's own wait."""
import json
import time
from pathlib import Path

CHAINS = Path(__file__).resolve().parents[1] / "radiolab" / "demos" / "chains"
PICKS = ("low_snr", "mac_fragmentation")       # two presets whose runs differ from the default chain's
DEFAULT = "clean_link"                         # the default chain itself


# the bar's "preset: X" is the preset the list shows, or the bar names none
AGREES = ("(() => { const m = document.querySelector('#ge-msg').textContent, s = document.querySelector('#ge-preset');"
          " const o = s.selectedOptions[0]; return !m.startsWith('preset: ')"
          " || (s.value !== '' && !!o && m.startsWith('preset: ' + o.textContent)); })()")
SHOWN = ("(() => { const s = document.querySelector('#ge-preset'), o = s.selectedOptions[0];"
         " return [s.value, o ? o.textContent : null, document.querySelector('#ge-msg').textContent.slice(0, 60)]; })()")
IS_DEFAULT = ("(() => { const r = ChainEdit.running(), d = ChainEdit.defaultChain();"
              " return !!r && !!d && JSON.stringify(r.blocks) === JSON.stringify(d.blocks) && !ChainEdit.pending(); })()")


def default_named(E, ok, where):
    """On the default chain the list shows the preset that is it (the clean link), not custom; the bar agrees."""
    got = _until(E, f"(() => {{ const v = {SHOWN}; return v[0] === '{DEFAULT}' && v; }})()", 20) or E(SHOWN)
    ok(f"[presets] {where}: the default chain is named {DEFAULT}, not custom; the bar agrees",
       E(IS_DEFAULT) and got[0] == DEFAULT and got[1] == _files()[DEFAULT]["title"] and E(AGREES), str(got))


def _until(E, js, t=60):
    for _ in range(int(t / 0.25)):
        v = E(js)
        if v:
            return v
        time.sleep(0.25)
    return E(js)


def _files() -> dict:
    return {f.stem.removeprefix("wifi_preset_"): json.loads(f.read_text()) for f in sorted(CHAINS.glob("wifi_preset_*.json"))}


def _want(preset: dict, recipe, edition=None) -> str | None:
    """The digest a preset file records for the run's input recipe and model edition (radiolab.flow.presets.expected:
    model: "digest"; another recipe "digest_<recipe>"; an edition's own pin where the file records one)."""
    from radiolab.flow import presets as PR
    return PR.expected(preset, recipe or "model", edition)


def _pick(E, name, t=240):
    E(f"(() => {{ const s = document.querySelector('#ge-preset'); s.value = '{name}'; s.dispatchEvent(new Event('change')); }})()")
    return _until(E, f"(() => {{ const r = ChainEdit.lastApply(); return !!r && r.preset === '{name}' && "
                     f"!document.querySelector('#ge-preset').disabled; }})()", t)


def presets(E, ok, tier, settle):
    files = _files()
    marked = E("(() => { const x = new XMLHttpRequest(); x.open('GET', api('api/chain/presets'), false); x.send();"
               " return JSON.parse(x.responseText).presets.filter((p) => p.default).map((p) => p.name); })()")
    ok("[presets] the listing marks the one preset that is the default chain", marked == [DEFAULT], str(marked))
    default_named(E, ok, "at the start")
    shown = _until(E, "(() => { const o = [...document.querySelectorAll('#ge-preset option')].filter((x) => !x.hidden);"
                      " return o.length && o.map((x) => [x.value, x.textContent, x.title]); })()", 60) or []
    ok("[presets] the graph bar lists the six presets by title, each description its tooltip",
       len(shown) == 6 and sorted(v for v, _, _ in shown) == sorted(files)
       and all(files[v]["title"] == t and files[v]["description"] == d for v, t, d in shown), str(shown)[:200])
    for name in PICKS:
        ran = _pick(E, name) and settle(120)
        r = E("ChainEdit.lastApply()") or {}
        got, want = r.get("digest"), _want(files[name], r.get("recipe"), r.get("edition"))
        ok(f"[presets] picking {name} runs it: the run digest is the file's (for the run's input recipe)",
           ran and got == want and r.get("vetted") is True and E("document.querySelector('#ge-preset').value") == name,
           f"{str(got)[:12]} / {str(want)[:12]} ({r.get('recipe')}, edition {r.get('edition')})")
        ok(f"[presets] {name}: the bar names the preset the list shows", E(AGREES), str(E(SHOWN)))
    E("(() => { const c = ChainEdit.running(); c.blocks.find((b) => b.name === 'channel').params = {snr_db: 20};"
      " ChainEdit.adopt(c, true); ChainPresets.sync(); })()")
    ok("[presets] an edit pending on the graph shows custom", E("document.querySelector('#ge-preset').value") == ""
       and E("document.querySelector('#ge-preset').selectedOptions[0].textContent") == "custom")
    E("(() => { ChainEdit.adopt(ChainEdit.running(), false); ChainPresets.sync(); })()")
    ok("[presets] back to the running chain: the preset shows again", E("document.querySelector('#ge-preset').value") == PICKS[-1])
    if tier != "public":   # Apply runs here: the default chain applied (not picked) is named, the old preset's name goes
        E("(() => { ChainEdit.adopt(ChainEdit.defaultChain(), true); ChainEdit.apply(); })()")
        _until(E, "(() => { const r = ChainEdit.lastApply(); return !!r && r.state === 'ready' && !r.preset"
                  " && !ChainEdit.pending(); })()", 240) and settle(120)
        default_named(E, ok, "Default chain applied after a preset")
    ran = _pick(E, DEFAULT) and settle(120)
    r = E("ChainEdit.lastApply()") or {}
    got = r.get("digest")
    ok("[presets] the clean link (the default chain) brings the default chain's digest back",
       ran and got == _want(files[DEFAULT], r.get("recipe")) and json.dumps(E("ChainEdit.running()")["blocks"], sort_keys=True)
       == json.dumps(E("ChainEdit.defaultChain()")["blocks"], sort_keys=True), f"{str(got)[:12]}")
    if tier == "public":
        st = E("(() => { const x = new XMLHttpRequest(); x.open('POST', api('api/chain'), false);"
               " x.setRequestHeader('Content-Type', 'application/json'); x.send(JSON.stringify(ChainEdit.running()));"
               " return [x.status, JSON.parse(x.responseText).state]; })()")
        ok("[presets] hosted: an arbitrary chain is still refused (403)", st == [403, "refused"], str(st))
