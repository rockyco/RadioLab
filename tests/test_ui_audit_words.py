# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The words audit's rules on the texts a reviewer found on the page (tests/ui_audit_words.py): each is caught, and
the acronyms the header's own texts spell are not."""
import ui_audit_words as U

H = {"blocks": {"channel": "Channel", "mac": "MAC framer", "tx": "Transmitter", "source": "Source"},
     "knobs": {"channel": [["seed", "Noise seed", "", "", "135"]]},
     "text": ["The PSDU is the data and its CRC-32 (FCS), nothing else.", "Keeps a packet when its FCS passes",
              "the profile needs it (DEFAULTS)", "OFDM symbols at 20 MHz"],
     "keys": ["channel", "mac", "tx", "source", "seed", "title", "label"]}
CONSTS = {"DEFAULTS", "FCS", "FCS_LEN", "BACKEND_BLOCK"}


def _rules(text: str) -> set:
    return {rule for rule, hits in U.faults([["where", text]], H, CONSTS).items() if hits}


def test_reviewer_examples_are_caught():
    assert "snake_case" in _rules("input_sha256: 3f2a")
    assert {"key=value", "snake_case", "repr"} <= _rules("sig_crc_ok=True")
    assert "key=value" in _rules("format=HT-MF")
    assert "CAPS" in _rules("tx stays: the profile needs it (DEFAULTS)")
    assert "key" in _rules("channel.seed = 135: re-ran source, mac, tx")
    assert "CAPS" in _rules("block BACKEND_BLOCK")
    assert "id" in _rules("TX-PHY: nonht_bcc_mcs6_psdu_L100_clean")      # review 2: a mixed-case vector id
    assert "build id" in _rules("board (recorded 2026-12-08: build72d on the ZU67DR)")
    assert "internal" in _rules("under rtl the gateway sends its own random payloads")   # review 3: an internal term
    assert "internal" in _rules("the RTL Gateway returns a verdict per packet")


def test_acronyms_a_visitor_is_given_pass():
    for t in ("The PSDU and its CRC-32 (FCS) pass", "OFDM at 20 MHz", "the RTL reads the LSB first, in ASCII",
              "Channel: Noise seed set to 135; re-ran Channel, Transmitter",
              "the RTL run returns a verdict per packet (bytes equal, FCS)"):
        assert _rules(t) == set(), t


def test_a_header_key_or_constant_is_never_an_acronym():
    h = {**H, "text": H["text"] + ["SEED is a key"], "keys": H["keys"] + ["SEED"]}
    assert "SEED" not in U._acronyms(h, CONSTS)
    assert "DEFAULTS" not in U._acronyms(H, CONSTS) and "FCS" in U._acronyms(H, CONSTS)
    assert "DEFAULTS" in U._constants()          # read from the code, not typed in


def _public(texts, hides=None) -> set:
    return {rule for rule, hits in U.faults(texts, H, CONSTS, public=True, hides=hides).items() if hits}


def test_the_public_tier_names_no_module_command_glue_or_private_evaluation():
    """Review 4 (c): the public tier fails on a module path, a command, lease or trace wording and a declared hidden
    name, in a text or (for the names and paths) in a code listing; the private tier is held to none of these."""
    assert {"command", "module path"} <= _public([["rel-now", "python -m radiolab.release updates --from SOURCE"]])
    assert "module path" in _public([["code-card", "file radiolab/demos/wifi_rtl.py lines 38-52"]])
    assert "lease or trace" in _public([["in", "RTL (inside a lease, after a trace) no public view"]])
    assert "lease or trace" in _public([["in", "RTL traces available for this packet"]])
    assert _public([["code:card", "def tx_requests(frames, requests=(), gap=W.GAP, **_):"]]) == {"hidden name"}
    assert "hidden name" in _public([["code:card", "cfg = case_cfg(req)"]])
    assert _public([["code:card", "def tx(frames, packets=(), gap=GAP): return my_case_cfg(x)"]]) == set()
    for t in ("Persistence spectrum: each short-time spectrum a trace", "the internal stages are shown in a private "
              "evaluation", "0.2.0: released 2026-12-15", "added MAC framer between Source out and MAC framer in"):
        assert _public([["where", t]]) == set(), t
    assert not {"command", "module path", "lease or trace"} & _rules("python -m radiolab.release (inside a lease)")


def test_the_hidden_names_are_read_from_the_declared_list():
    from radiolab.demos.wifi_source import PUBLIC_HIDES
    assert U._hides() >= set(PUBLIC_HIDES) and "W.GAP" in U._hides()


def test_the_public_tier_reads_tooltips_and_aria_labels():
    """Review 5 (findings 1, 2): a build id and "gateway" sat in tooltips (the run label's, a knob's reason) that the
    visible-text walk never read. The public tier collects every visible ``title`` and ``aria-label`` (``ATTRS``,
    tagged ``title:``) and holds it to every rule a text is; the private tier reads visible text only."""
    import json, subprocess, time, urllib.parse, urllib.request
    import pytest
    from test_ui import _chrome, _Cdp
    assert {"build id", "internal"} <= _public([["title:run-label", "The FPGA build the run was recorded on: build72d"],
                                               ["title:tx", "sent as gateway requests of at most 8 packets"]])
    exe = _chrome()
    if exe is None:
        pytest.skip("no Chrome or Chromium on PATH")
    page = ('<body><span id="run-label" title="The FPGA build: build72d">RTL: an FPGA build</span>'
            '<button id="k" aria-label="sent as gateway requests">x</button>'
            '<span id="gone" title="hidden build9" style="display:none">h</span></body>')
    import tempfile
    from pathlib import Path
    prof = Path(tempfile.mkdtemp(prefix="attrs-")) / "p"
    ch = subprocess.Popen([exe, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={prof}",
                           "--remote-debugging-port=0", "data:text/html," + urllib.parse.quote(page)],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        pf, end = prof / "DevToolsActivePort", time.monotonic() + 30
        while not pf.exists() and time.monotonic() < end:
            time.sleep(0.1)
        with urllib.request.urlopen(f"http://127.0.0.1:{int(pf.read_text().split()[0])}/json/list") as r:
            c = _Cdp(next(t for t in json.load(r) if t["type"] == "page")["webSocketDebuggerUrl"])
        for _ in range(100):
            if c.eval("document.readyState === 'complete' && !!document.getElementById('gone')"):  # not Chrome's blank first page
                break
            time.sleep(0.1)
        got = c.eval(U.ATTRS)
        assert got == [["title:run-label", "The FPGA build: build72d"], ["title:k", "sent as gateway requests"]], got
        assert {"build id", "internal"} <= _public(got)
    finally:
        ch.kill(); ch.wait(10)

    def page_of_one_block(js):              # the walk over a page with one block: its texts and its tooltips
        return ([["x", "text"]] if js == U.TEXTS else [["title:x", "tip"]] if js == U.ATTRS else
                ["a"] if js.startswith("[...document.querySelectorAll('#graphview .node')]") else None)
    assert ["title:x", "tip"] in U.collect(page_of_one_block, None, attrs=True)   # the public tier's walk
    assert U.collect(page_of_one_block, None) == [["x", "text"]]                 # the private tier: text only


# the video tour's redaction list (review 5): text the private demo showed, which a recording must never need to hide
REDACT = (r" \| gateway active", r"the RTL gateway returns", r"sent as gateway requests of at most \d+ packets",
          r"\(inside a lease, after a trace\)", r"not the vetted run: ", r"under rtl the gateway sends its own random",
          r"runs on AlgoSilicon's gateway and is not shown", r"RTL\s+gateway\s+and the board recordings",
          r"chain: \d+ blocks \([^)]*\)")


def _source_text(root) -> str:
    """Every served source and page file as one text: implicit string concatenations joined, whitespace collapsed,
    so a phrase split across lines reads whole."""
    import re
    files = [*root.glob("radiolab/**/*.py"), *root.glob("web/*.js"), *root.glob("web/*.html")]
    return "\n".join(re.sub(r"\s+", " ", re.sub(r"[\"']\s*\n\s*f?[\"']", "", f.read_text(errors="replace")))
                     for f in sorted(files))


def test_no_tier_shows_what_the_video_tour_redacts(tmp_path):
    """Review 5 (the tour's redaction list): every tier, the private one included (the video records it), says none
    of the nine: the source text holds none of them, and the generic rule (``internal`` for the service and run
    provenance, ``block ids`` for a key list) catches each class; the chain status names blocks by their titles."""
    import re
    from pathlib import Path
    from radiolab.demos.wifi_live import Live
    text = _source_text(Path(U.__file__).resolve().parents[1])
    found = [p for p in REDACT if re.search(p, text)]
    assert not found, f"the source still says: {found}"
    for t in ("RTL: x | gateway active", "the RTL gateway returns a verdict", "not the vetted run: other settings"):
        assert "internal" in _rules(t), t
    assert "block ids" in _rules("chain: 4 blocks (source, mac, tx, channel), ran in 0.2 s")
    assert _rules("chain: four blocks (Source, MAC framer, Transmitter, Channel), ran in 0.2 s") == set()
    live = Live(tmp_path)
    res = live.set_chain(live.api("GET", "/api/chain", {})[1]["chain"])
    h = {**H, "blocks": {b.name: live._title(b.name) for b in live.graph.blocks}}
    said = [res["message"], live.vetted_note or ""]
    bad = {r: hits for r, hits in U.faults([["status", t] for t in said], h, CONSTS).items() if hits}
    assert res["state"] == "ready" and not bad, (said, bad)
    assert not re.search(r"chain: \d+ blocks", res["message"]), res["message"]


def test_every_tier_reads_aria_labels_and_titles_for_block_ids():
    """The private tier held tooltips and aria-labels to no rule: "mac_rx view" (a node's mini-plot) reached the
    video (lane 2026-12-16). Every tier now reads them; a block id where its title reads otherwise is a fault."""
    h = {"blocks": {"mac_rx": "MAC RX", "source": "Source"}, "knobs": {}, "text": [], "keys": ["mac_rx", "source"]}

    def page(js):
        return (h if js == U.HEADER else [] if js == U.TEXTS else [["title:graphview", "mac_rx view"]]
                if js == U.ATTRS else ["mac_rx"] if js.startswith("[...document.querySelectorAll('#graphview .node')]")
                else None)
    for tier in (None, "public"):
        failed = []
        U.words(page, lambda name, good, detail="": failed.append(name) if not good else None, tier)
        assert any("no key on the page" in f for f in failed), (tier, failed)


def test_no_page_script_puts_a_bare_block_id_in_a_tooltip_or_aria_label():
    """A tooltip or accessible name is built from a block's title (its label), never its id alone (``${b.name}``):
    generic, every block on every tier."""
    import re
    from pathlib import Path
    bare = re.compile(r"""(?:aria-label|title)\s*=\s*["'`][^"'`]*\$\{\s*(?:b|block)\.name\s*\}""")
    web = Path(__file__).resolve().parents[1] / "web"
    hits = [f"{p.name}:{i}" for p in sorted(web.glob("*.js")) for i, line in enumerate(p.read_text().splitlines(), 1)
            if bare.search(line)]
    assert not hits, hits
