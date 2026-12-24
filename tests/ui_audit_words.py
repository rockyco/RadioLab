# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The words a visitor reads, for tests/ui_audit.py: no code key reaches the page. It collects every visible text on
the page -- each block's inspector, the status/echo line after a knob is set, each backend's header, every block's
editor popover, every opened block's stage graph and each stage's views, every code card's captions (the listing
itself is exempt) -- and fails on a block or knob key used where its title or label differs, a snake_case
identifier, a ``key=value`` form, a Python repr (True/False/None, <locals>, a .py path) and an ALL-CAPS constant
that is not an acronym the header's own titles and labels already use. Names no block, knob or demo: it reads the
session header the page holds (``S.spec``, ``S.knobs``) and the nodes the page drew.

The public tier (``words(E, ok, "public")``, review 4) also reads the code listings, the release panel and (review 5)
every visible tooltip and aria-label (``title:``, held to every rule a text is), and fails on
a module path (``radiolab/...``, ``radiolab.x``), a command (``python -m``), lease or trace wording (the private
evaluation's) and, in any text or listing, a name a profile declares hidden from the public tier (``PUBLIC_HIDES``,
read from the code: its request glue).

Run alone (a private instance of this checkout, or a URL): PY tests/ui_audit_words.py [--own demo|public | URL]."""
import json, os, re, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path

# every visible text node, with the id of its nearest identified ancestor; <pre>/<code> (a listing) are exempt
TEXTS = """(() => { const out = [], w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = w.nextNode(); n; n = w.nextNode()) {
    const t = n.textContent.replace(/\\s+/g, ' ').trim(), e = n.parentElement;
    if (!t || !e || e.closest('pre,code,script,style,option:not(:checked)')) continue;
    if (!e.getClientRects().length || getComputedStyle(e).visibility === 'hidden') continue;
    const at = e.closest('[id]');
    out.push([at ? at.id : 'body', t]); }
  return out; })()"""
# every visible element's tooltip and accessible name (``title``, ``aria-label``), where ``title:<id>``: the public tier
# reads them too (review 5: a build id and "gateway" sat in tooltips the visible-text walk never read)
ATTRS = """(() => { const out = [];
  for (const e of document.body.querySelectorAll('[title],[aria-label]')) {
    if (e.closest('script,style') || !e.getClientRects().length || getComputedStyle(e).visibility === 'hidden') continue;
    const at = e.closest('[id]');
    for (const a of ['title', 'aria-label']) { const t = (e.getAttribute(a) || '').replace(/\\s+/g, ' ').trim();
      if (t) out.push(['title:' + (at ? at.id : 'body'), t]); } }
  return out; })()"""
CODE = TEXTS.replace("if (!t || !e || e.closest('pre,code,script,style,option:not(:checked)')) continue;",
                     "if (!t || !e || !e.closest('pre,code') || e.closest('script,style')) continue;"
                     ).replace("out.push([at ? at.id : 'body', t])", "out.push(['code:' + (at ? at.id : 'body'), t])")
# the words and keys of a header object: the strings under its word fields, every key and every name
WALK = """((...roots) => { const text = [], keys = new Set(), WORDS = new Set(['title', 'label', 'note', 'what', 'locked',
    'description', 'allowed', 'function']);
  const walk = (o, at) => { if (typeof o === 'string') { if (WORDS.has(at)) text.push(o); return; }
    if (Array.isArray(o)) { o.forEach((v) => walk(v, at)); return; }
    if (o && typeof o === 'object') for (const [k, v] of Object.entries(o)) {
      keys.add(k); if ((k === 'name' || k === 'id') && typeof v === 'string') keys.add(v); walk(v, k); } };
  roots.forEach((r) => walk(r, '')); return {text, keys: [...keys]}; })"""
HEADER = """(() => ({blocks: Object.fromEntries(Object.entries(S.spec).map(([b, s]) => [b, s.title || b])),
  knobs: Object.fromEntries(Object.entries(S.knobs).map(([b, ks]) => [b, (ks || []).map((k) =>
    [k.name, k.label || k.name, k.what || '', (k.allowed || []).map(String).join(' '), String(k.value)])])),
  ...""" + WALK + """(S.spec, S.knobs,
    typeof ChainEdit !== 'undefined' && ChainEdit.kinds ? ChainEdit.kinds() : null)}))()"""
SNAKE = re.compile(r"(?<![\w./-])[a-z][a-z0-9]*(?:_[a-z0-9]+)+(?![\w-])")
# an id that mixes cases (a test-vector id: nonht_bcc_mcs6_psdu_L100_clean), which SNAKE and CAPS both miss
MIXED = re.compile(r"(?<![\w./-])(?=[A-Za-z0-9_]*[a-z])(?=[A-Za-z0-9_]*[A-Z])[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+(?![\w-])")
BUILD = re.compile(r"(?<![\w-])build\d+\w*(?![\w-])", re.I)   # a bitstream's build id (build72d): a tooltip's, never a text's
KEYVAL = re.compile(r"(?<![\w.])[A-Za-z_][\w.]*=(?!=)[^\s=,;)]")
REPR = re.compile(r"(?<![\w.])(?:True|False|None)(?![\w])|<locals>|[\w/.-]+\.py\b")
INTERNAL = re.compile(r"(?<![\w-])gateways?(?![\w-])|\bvetted run\b", re.I)   # the lab's internal names: a visitor
                                                   # reads "the RTL run" (review 3), never run provenance (review 5)
LISTED = re.compile(r"\(([^()]+)\)")    # a parenthesised list: block ids there are a key path (review 5's chain status)
CAPS = re.compile(r"(?<![\w-])[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+(?![\w-])|(?<![\w-])[A-Z]{3,}(?![\w])")

# real acronyms a visitor is given: the ones no header text spells out, and the ones the code also names a constant
# (FCS, MCS) that a header-derived word could not vouch for; never a header key
# acronyms a visitor is given that no header text spells out (a header word covers the rest); never a code name
ACRONYMS = {"RTL", "LSB", "MSB", "ASCII", "HTTPS", "JPEG", "MATLAB", "FPGA", "CRC", "FCS", "MAC", "PHY", "MCS", "FFT", "SNAP",
            "EDCA", "DCF", "PRBS", "QAM", "TID", "AIFSN", "BSSID"}


def _constants(root: Path | None = None) -> set:
    """The ALL-CAPS names the code assigns (``DEFAULTS = ...``, ``FCS_LEN: int = ...``): a code constant on the page
    is a leak even where a header text spells it."""
    root = root or Path(__file__).resolve().parents[1] / "radiolab"
    pat = re.compile(r"^\s*([A-Z][A-Z0-9_]*)\s*(?::[^=\n]*)?=(?!=)", re.M)
    return {m for f in root.rglob("*.py") for m in pat.findall(f.read_text(errors="replace"))}


def _hides(root: Path | None = None) -> set:
    """Every name a profile declares hidden from the public tier (``PUBLIC_HIDES = ("a", "W.b")``), read from the code,
    never typed here twice."""
    import ast
    root, out = root or Path(__file__).resolve().parents[1] / "radiolab", set()
    for f in root.rglob("*.py"):
        src = f.read_text(errors="replace")
        if "PUBLIC_HIDES" not in src:
            continue
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "PUBLIC_HIDES" for t in node.targets):
                out |= {v for v in ast.literal_eval(node.value)}
    return out


MODULE = re.compile(r"(?<![\w.])radiolab(?:/[\w./-]*|\.[a-z_]\w*)")
COMMAND = re.compile(r"\bpython3? -m\b")
PRIVATE = re.compile(r"\bleas(?:e|es|ed|ing)\b|\btraced\b|\b(?:RTL|stage|signal|live) traces?\b|"
                     r"\b(?:after|ask for|request) a trace\b|\btrace this packet\b", re.I)


def _acronyms(h: dict, consts: set) -> set:
    """The ALL-CAPS words the header's texts (titles, labels, notes, help, choices) already use, plus ACRONYMS;
    never a header key nor a code constant name (unless ACRONYMS vouches for it), never an underscored name."""
    text = " ".join(list(h["blocks"].values()) + [" ".join(k[1:4]) for ks in h["knobs"].values() for k in ks]
                    + list(h.get("text", [])))
    keys = set(h.get("keys", []))
    said = {w for w in re.findall(r"(?<![\w-])[A-Z][A-Z0-9]+(?![\w])", text) if w not in consts}
    return {w for w in said | ACRONYMS if w not in keys and "_" not in w}


def _keys(h: dict) -> list:
    """(key, pattern) for each block or knob key whose title or label does not hold it as a word, and every
    ``block.knob`` form (a key path is never words)."""
    out = []
    for b, title in h["blocks"].items():
        if b.lower() not in re.findall(r"[\w-]+", title.lower()):
            out.append((b, re.compile(rf"(?<![\w.-]){re.escape(b)}(?![\w-])")))
        out.append((f"{b}.<knob>", re.compile(rf"(?<![\w.-]){re.escape(b)}\.[a-z_]\w*")))
    for ks in h["knobs"].values():
        for k in ks:
            if "_" not in k[0] and k[0].lower() not in re.findall(r"[\w-]+", k[1].lower()):
                out.append((k[0], re.compile(rf"(?<![\w.-]){re.escape(k[0])}(?![\w-])")))
    return out


def _ids(listed: str, blocks: dict) -> bool:
    """A list of two or more items, each a block's key where its title reads otherwise ("source, mac_rx", never
    "Source, MAC RX")."""
    items = [i.strip() for i in listed.split(",")]
    return len(items) > 1 and all(i in blocks and blocks[i] != i for i in items)


def faults(texts, h: dict, consts: set | None = None, public: bool = False, hides: set | None = None) -> dict:
    """{rule: ["where: token in text", ...]} over [[where, text], ...]; a listing's text (where ``code:...``) is held
    to the public rules alone."""
    acr, keys = _acronyms(h, _constants() if consts is None else consts), _keys(h)
    out = {"key": [], "snake_case": [], "key=value": [], "repr": [], "CAPS": [], "id": [], "build id": [], "internal": [],
           "block ids": []}
    if public:
        out.update({"module path": [], "command": [], "lease or trace": [], "hidden name": []})
        glue = [(n, re.compile(r"(?<![\w.])" + re.escape(n) + r"(?!\w)")) for n in sorted(_hides() if hides is None else hides)]
    seen = set()
    for where, t in texts:
        if (where, t) in seen:
            continue
        seen.add((where, t))
        if public:
            pub = [("module path", m) for m in MODULE.findall(t)] + [("hidden name", n) for n, g in glue if g.search(t)]
            if not where.startswith("code:"):
                pub += [("command", m) for m in COMMAND.findall(t)] + [("lease or trace", m) for m in PRIVATE.findall(t)]
            for rule, tok in pub:
                out[rule].append(f"{where}: {tok} in {t[:70]!r}")
        if where.startswith("code:"):
            continue
        hits = [("key", k) for k, p in keys if p.search(t)]
        hits += [("snake_case", m) for m in SNAKE.findall(t)] + [("key=value", m) for m in KEYVAL.findall(t)]
        hits += [("repr", m) for m in REPR.findall(t)]
        hits += [("id", m) for m in MIXED.findall(t)] + [("build id", m) for m in BUILD.findall(t)]
        hits += [("internal", m) for m in INTERNAL.findall(t)]
        hits += [("block ids", m) for m in LISTED.findall(t) if _ids(m, h["blocks"])]
        hits += [("CAPS", m) for m in CAPS.findall(t) if m not in acr]
        for rule, tok in hits:
            out[rule].append(f"{where}: {tok} in {t[:70]!r}")
    return out


def _until(E, js, t):
    for _ in range(int(t / 0.25)):
        r = E(js)
        if r:
            return r
        time.sleep(0.25)
    return None


def collect(E, h: dict | None = None, code: bool = False, attrs: bool = False) -> list:
    """Every visible text of every place a visitor reaches: inspectors, the echo, backends, popovers, stages, code
    (``code``: each listing's own text too, tagged ``code:``; ``attrs``: every visible tooltip and aria-label too,
    tagged ``title:``); an opened block's stage header joins ``h``'s words and keys."""
    def seen():
        return (E(TEXTS) or []) + ((E(ATTRS) or []) if attrs else [])
    texts, blocks = [], E("[...document.querySelectorAll('#graphview .node')].map((n) => n.dataset.block)") or []
    was = E("S.sel")
    for b in blocks:
        E(f"select({json.dumps(b)})"); time.sleep(0.6)
        texts += seen()
    knob = E("""(() => { for (const [b, ks] of Object.entries(S.knobs)) for (const k of ks || [])
      if (typeof k.value === 'number' && !k.disabled && k.name !== 'backend') return [b, k.name, k.value]; return null; })()""")
    if knob:            # the echo of a knob set (to the value it holds: the run is the same)
        E("document.querySelector('#status').textContent = ''")
        E(f"setKnob({json.dumps(knob[0])}, {json.dumps(knob[1])}, {json.dumps(knob[2])})")
        _until(E, "document.querySelector('#status').textContent.length > 0", 120); time.sleep(2)
        texts += seen()
    back = E("""(() => { for (const [b, ks] of Object.entries(S.knobs)) for (const k of ks || [])
      if (k.name === 'backend') return [b, String(k.value), (k.allowed || []).filter((v) => !(k.disabled || {})[v])]; return null; })()""")
    for be in (back[2] if back else []):
        if be in (back[1], "board"):
            continue
        E(f"setKnob({json.dumps(back[0])}, 'backend', {json.dumps(be)})")
        _until(E, f"String((S.knobs[{json.dumps(back[0])}] || []).find((k) => k.name === 'backend')?.value) === {json.dumps(be)}"
                  " && /^(live|computed)/.test(document.querySelector('#status').textContent)", 180); time.sleep(5)
        texts += seen()
    if back and len(back[2]) > 1:
        E(f"setKnob({json.dumps(back[0])}, 'backend', {json.dumps(back[1])})")
        _until(E, "/^(live|computed)/.test(document.querySelector('#status').textContent)", 180); time.sleep(3)
    for b in E("[...document.querySelectorAll('#graphview .node .edit-toggle')].map((o) => o.closest('.node').dataset.block)") or []:
        E(f"document.querySelector('#graphview .node[data-block=\"{b}\"] .edit-toggle').click()")
        if _until(E, f"!document.querySelector('#ge-pop').hidden && document.querySelector('#ge-pop').dataset.block === {json.dumps(b)}", 10):
            texts += seen()
        E("document.querySelector('#ge-pop .ge-x')?.click()"); time.sleep(0.3)
    for b in E("[...document.querySelectorAll('#graphview .node .open:not(.code-toggle)')].map((o) => o.closest('.node').dataset.block)") or []:
        E(f"document.querySelector('.node[data-block=\"{b}\"] .open:not(.code-toggle)').click()"); time.sleep(3)
        texts += seen()
        inner = E(WALK + "(Sub.graph())") if h is not None else None
        if inner:
            h["text"] = h.get("text", []) + inner["text"]; h["keys"] = h.get("keys", []) + inner["keys"]
        for s in E("[...document.querySelectorAll('#subsvg .sub-node')].map((g) => g.dataset.name)") or []:
            E(f"Sub.pick({json.dumps(s)})"); time.sleep(1.2)
            texts += seen()
        E("document.querySelector('#in-close').click()"); time.sleep(0.5)
    for b in E("[...document.querySelectorAll('#graphview .node .code-toggle')].map((o) => o.closest('.node').dataset.block)") or []:
        E(f"document.querySelector('.node[data-block=\"{b}\"] .code-toggle').click()"); time.sleep(1.5)
        texts += seen() + ((E(CODE) or []) if code else [])
        E("document.querySelector('.node[data-block=\"%s\"] .code-toggle').click()" % b); time.sleep(0.3)
    if was:
        E(f"select({json.dumps(was)})")
    return texts


def release_panel(E, attrs: bool = False) -> list:
    """The release panel's texts, opened and closed again ([] on a server without one)."""
    if not E("!!document.querySelector('#release') && !document.querySelector('#release').hidden"):
        return []
    E("document.querySelector('#release').click()"); time.sleep(0.5)
    texts = (E(TEXTS) or []) + ((E(ATTRS) or []) if attrs else [])
    E("document.querySelector('#rel-close').click()")
    return texts


def words(E, ok, tier=None):
    public = tier == "public"
    h = E(HEADER)
    # every tier reads the tooltips and accessible names (a block id in a node's aria-label, video lane 2026-12-16)
    texts = collect(E, h, code=public, attrs=True) + (release_panel(E, attrs=True) if public else [])
    if os.environ.get("WORDS_DUMP"):          # [[where, text], ...] and the header, for a look at every hit
        Path(os.environ["WORDS_DUMP"]).write_text(json.dumps([texts, h]))
    found = faults(texts, h, public=public)
    for rule, hits in found.items():
        ok(f"[words] no {rule} on the page ({len(hits)} found)", not hits, "; ".join(hits[:6])[:600])


if __name__ == "__main__":
    REPO = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(REPO / "tests"), str(REPO)]
    from test_ui import _chrome, _Cdp
    from audit_instance import own
    a = sys.argv[1:]
    url = next(x for x in own(a[1]) if isinstance(x, str) and x.startswith("http")) if a[:1] == ["--own"] else a[0]
    prof = Path(tempfile.mkdtemp(prefix="words-audit-")) / "profile"
    ch = subprocess.Popen([_chrome(), "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={prof}",
                           "--window-size=1280,1000", "--remote-debugging-port=0", url],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    fails = []
    try:
        pf = prof / "DevToolsActivePort"
        while not pf.exists():
            time.sleep(0.1)
        with urllib.request.urlopen(f"http://127.0.0.1:{int(pf.read_text().split()[0])}/json/list") as r:
            c = _Cdp(next(t for t in json.load(r) if t["type"] == "page")["webSocketDebuggerUrl"])
        for _ in range(240):
            time.sleep(0.5)
            if (c.eval("document.querySelector('#status').textContent") or "").startswith(("live", "computed")):
                break
        time.sleep(4)

        def ok(name, cond, detail=""):
            fails.extend([] if cond else [name])
            print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)
        words(c.eval, ok, a[1] if a[:1] == ["--own"] else None)
    finally:
        ch.kill(); ch.wait(10)
    print(f"{len(fails)} fail")
    sys.exit(1 if fails else 0)
