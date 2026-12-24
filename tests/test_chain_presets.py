# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The vetted preset chains (radiolab/demos/chains/wifi_preset_*.json, radiolab.flow.presets): each checks against
the registry and runs on Live to the digest its file records; GET api/chain/presets lists the files; POST
api/chain/preset runs one by name alone (an unknown or path-like name refused) and is allowed on the hosted tier,
where an arbitrary POST api/chain stays 403; the presets show what they say under EVERY receiver the demo can run
(each description's one behavioural claim, ``CLAIMS``, measured on its vetted run: under the receiver this run
selects, and in a checkout holding AlgoSilicon's receiver also under the open one, in a child run; the MAC stress:
several fragments an MSDU); the default and the image runs are unchanged."""
import os
import collections
import json
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from radiolab.demos import wifi_blocks as WB
from radiolab.demos import wifi_media as M
from radiolab.demos import wifi_public as P
from radiolab.demos.wifi_live import Live
from radiolab.flow import presets as PR
from radiolab.models import private
from radiolab.views.server import make_server

FILES = sorted(WB.CHAINS.glob("wifi_preset_*.json"))
NAMES = ["clean_link", "multipath_cfo", "iq_imbalance", "interferer", "mac_fragmentation", "low_snr"]


def _body(obj) -> dict:
    return {"body": [json.dumps(obj)]}


def _loss(live) -> int:
    return sum(not r["fcs_ok"] for r in live.session.run["per_packet"])


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    """{name: (live, status, answer)}: each preset applied once on a fresh Live at the start values."""
    out = {}
    for name in NAMES:
        live = Live(tmp_path_factory.mktemp(name))
        out[name] = (live, *live.api("POST", "/api/chain/preset", _body({"name": name})))
    return out


def test_the_six_files_are_the_presets():
    assert sorted(f.stem.removeprefix("wifi_preset_") for f in FILES) == sorted(NAMES)
    for f in FILES:
        p = json.loads(f.read_text())
        assert p["title"] and p["description"] and "\n" not in p["description"] and len(p["digest"]) == 64, f.name


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.private   # needs the receiver model: skipped in a clone without it
def test_each_preset_checks_runs_and_reproduces_its_digest(runs, name):
    live, st, res = runs[name]
    preset = PR.load(WB.CHAINS / f"wifi_preset_{name}.json")
    assert live.chain_faults(PR.chain_of(preset)) == []
    assert st == 200 and res["state"] == "ready" and res["preset"] == name and res["vetted"], res
    assert res["digest"] == live.run_digest() == PR.expected(preset, "model", live.edition), live.edition
    assert live.api("GET", "/api/chain", {})[1]["preset"] == name


def test_the_list_matches_the_files(tmp_path):
    st, res = Live(tmp_path).api("GET", "/api/chain/presets", {})
    assert st == 200 and [p["name"] for p in res["presets"]] == NAMES          # in the files' order
    for p in res["presets"]:
        f = json.loads((WB.CHAINS / f"wifi_preset_{p['name']}.json").read_text())
        assert p == {"name": p["name"], "title": f["title"], "description": f["description"], "digest": f["digest"],
                     "default": p["name"] == "clean_link"}    # the one preset that is the default chain itself


@pytest.mark.parametrize("name", ["nope", "../wifi_link", "wifi_link", "/etc/passwd", "clean_link.json", "", None, 3])
def test_an_unknown_or_path_like_name_is_refused(tmp_path, name):
    live = Live(tmp_path)
    before = live.run_digest()
    st, res = live.api("POST", "/api/chain/preset", _body({"name": name}))
    assert st == 404 and res["state"] == "refused" and "no preset" in res["message"]
    assert live.run_digest() == before and live.preset is None
    assert live.api("POST", "/api/chain/preset", {"body": ["[1]"]})[0] == 400


@pytest.mark.private   # needs the receiver model: skipped in a clone without it
def test_a_preset_runs_from_the_start_values_and_an_applied_chain_is_custom(tmp_path):
    """A knob the user moved does not leak into a preset's run; a chain applied after it is the user's own."""
    live = Live(tmp_path)
    live.api("POST", "/api/chain/preset", _body({"name": "low_snr"}))
    assert live.control({"cmd": "set", "block": "tx", "param": "mcs", "value": 5})["state"] == "ready"
    st, res = live.api("POST", "/api/chain/preset", _body({"name": "clean_link"}))
    assert res["vetted"] and live.values["channel"]["snr_db"] == 25.0 and live.values["tx"]["mcs"] == 3
    assert live.api("POST", "/api/chain", _body(WB.default_chain()))[0] == 200
    assert live.api("GET", "/api/chain", {})[1]["preset"] is None


@pytest.mark.private   # needs the receiver model: skipped in a clone without it
def test_the_header_says_when_a_setting_left_the_preset(tmp_path):
    """Visitor review, 2026-12-24: the menu still read the default's name at -5 dB."""
    live = Live(tmp_path)
    moved = lambda: live.session_header("math").get("settings_moved", False)       # noqa: E731
    put = lambda b, k, v: live.control({"cmd": "set", "block": b, "param": k, "value": v})     # noqa: E731
    live.start() if hasattr(live, "start") else None
    assert not moved()
    was = live.values["channel"]["snr_db"]
    assert put("channel", "snr_db", 12.0)["state"] == "ready" and moved()
    assert put("channel", "snr_db", was)["state"] == "ready" and not moved(), "back at its own value it is the preset again"
    assert put("views", "nfft", next(k for k in live.knobs("math")["views"] if k["name"] == "nfft")["allowed"][0])["state"] == "ready" and not moved()
    put("channel", "snr_db", 12.0)
    assert live.apply_preset("low_snr")[0] == 200 and not moved() and live.values["channel"]["snr_db"] == 14.0


@pytest.mark.private   # needs the receiver model: skipped in a clone without it
def test_public_allows_the_preset_and_still_refuses_a_chain(tmp_path):
    app = P.PublicApp(tmp_path, None, None)
    try:
        assert [p["name"] for p in app.api("GET", "/api/chain/presets", {})[1]["presets"]] == NAMES
        st, res = app.api("POST", "/api/chain/preset", _body({"name": "low_snr"}))
        assert st == 200 and res["state"] == "ready" and res["vetted"], res
        st, res = app.api("POST", "/api/chain", _body(WB.default_chain()))
        assert st == 403 and res["message"] == P.CHAIN_LOCAL_ONLY
        assert app.api("POST", "/api/chain/preset", _body({"name": "../wifi_link"}))[0] == 404
    finally:
        app.close()


def test_the_server_carries_the_preset_body(tmp_path):
    """POST api/chain/preset is a body path (BODY_PATHS, BODY_MAX); the page script is served."""
    live = Live(tmp_path)
    srv = make_server(live.factory, "127.0.0.1", 0, control=live.control, api=live.api)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        req = urllib.request.Request(base + "/api/chain/preset", json.dumps({"name": "iq_imbalance"}).encode(),
                                     {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as r:
            assert r.status == 200 and json.loads(r.read())["preset"] == "iq_imbalance"
        with urllib.request.urlopen(base + "/api/chain/presets", timeout=30) as r:
            assert len(json.loads(r.read())["presets"]) == len(NAMES)
        with urllib.request.urlopen(base + "/chain_presets.js", timeout=30) as r:
            assert b"applyPreset" in r.read()
        big = urllib.request.Request(base + "/api/chain/preset", b" " * ((64 << 10) + 1))
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(big, timeout=30)
        assert e.value.code == 413
    finally:
        srv.shutdown()
        srv.server_close()


# A preset description's behavioural claim, as the page shows it, and what one vetted run (lost, packets) must show
# for it to be true: every description carries exactly one (a new kind of claim is added here with its measure). The
# 0.2.0 low_snr words ("some packets are lost") were true of AlgoSilicon's receiver only (2026-12-17).
CLAIMS = {
    "every packet decodes": lambda lost, n: lost == 0,
    "nearly all packets": lambda lost, n: lost <= n // 4,      # one run cannot show "every": over 73 runs of 12, 6 lost some (2026-12-24)
    "defragmented at the receiver": lambda lost, n: lost == 0,
    "are lost": lambda lost, n: lost > 0,
    "may lose one or two": lambda lost, n: lost <= n // 4,      # 19 of 45 runs lost one or two (2026-12-24), so not "occasional"
}
NEEDS_RX = pytest.mark.skipif(private.receiver() is None, reason="RADIOLAB_RX=none: no receiver runs")


def test_each_description_makes_exactly_one_known_claim():
    for f in FILES:
        text = json.loads(f.read_text())["description"]
        assert len([c for c in CLAIMS if c in text]) == 1, (f.name, text)


@NEEDS_RX
@pytest.mark.parametrize("name", NAMES)
def test_each_preset_shows_its_claim_under_this_receiver(runs, name):
    live = runs[name][0]
    text = json.loads(live.presets()[name].read_text())["description"]
    claim = next(c for c in CLAIMS if c in text)
    n = len(live.session.run["per_packet"])
    assert CLAIMS[claim](_loss(live), n), f"{name} under the {Live.edition or 'private'} receiver: {_loss(live)}/{n} " \
                                          f"lost, but its words say '{claim}'"


@pytest.mark.skipif(not private.available() or private.receiver() == private.OPEN,
                    reason="the open receiver is this run's own (or AlgoSilicon's is not installed)")
def test_each_preset_shows_its_claim_under_the_open_receiver_too():
    """Where this run selects AlgoSilicon's receiver, the claims are measured again under the open one, which every
    clone runs: a description true of one receiver only fails here."""
    env = {**os.environ, "RADIOLAB_RX": "open", "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"{__file__}",
                        "-k", "shows_its_claim_under_this_receiver"], env=env, capture_output=True, text=True,
                       timeout=900, cwd=Path(__file__).resolve().parents[1])
    assert r.returncode == 0, r.stdout[-2000:]      # 5 (nothing collected) fails too


@pytest.mark.private   # needs the receiver model: skipped in a clone without it
def test_the_presets_show_what_they_say(runs):
    live = runs["mac_fragmentation"][0]
    assert live.values["mac"]["framing"] == "802.11 (standard)" and live.values["source"]["data"] == "image"
    per_msdu = collections.Counter(p["seq"] for p in (M.parse(bytes(f.data)) for f in live.session._outputs["tx.payload"])
                                   if p)
    assert per_msdu and all(n > 1 for n in per_msdu.values()), per_msdu


@pytest.mark.private   # needs the receiver model: skipped in a clone without it
def test_run_digests_unchanged(tmp_path):
    assert Live(tmp_path / "a", {"tx": {"packets": 3}}).run_digest()[:16] == "6b3cc3efd9e1c1b1"
    live = Live(tmp_path / "b")
    assert live.control({"cmd": "set", "block": "source", "param": "data", "value": "image"})["state"] == "ready"
    assert live.run_digest()[:16] == "c57791b8d78a9533"   # 192.0.2.x since the open export (RFC 5737)


@pytest.mark.private   # needs the receiver model: skipped in a clone without it
def test_a_preset_runs_on_math_whatever_backend_was_selected(tmp_path):
    """A preset's vetted digest is of the model's run: picked while another backend is selected, it still runs on math
    and tells the page so (``backend``), and its digest is the file's."""
    live = Live(tmp_path)
    bb = live.BACKEND_BLOCK
    live.backends = lambda: ["math", "rtl"]       # as where the rtl gateway is offered (hosted public, desktop)
    live.values[bb]["backend"] = "rtl"
    st, r = live.api("POST", "/api/chain/preset", _body({"name": "low_snr"}))
    assert st == 200 and r["backend"] == "math" and r["vetted"]


GALLERY = Path(os.environ.get("RADIOLAB_DATA") or Path(__file__).resolve().parents[1] / "data") / "rtl_gallery.json"   # RADIOLAB_DATA, as radiolab.desktop reads it


@pytest.mark.skipif(not GALLERY.exists(), reason="the public tier's recorded RTL gallery is not on this machine")
@pytest.mark.parametrize("name", NAMES)
@pytest.mark.private   # needs the receiver model: skipped in a clone without it
def test_each_preset_reproduces_its_digest_under_the_public_gateway_recipe(tmp_path, name):
    """With the recorded RTL gallery (the hosted public tier), random data with its FCS follows the gateway's request
    recipe, so the model's run is another run; the file records that run's digest too (digest_gateway), and a
    preset under the model recipe there is still its model digest."""
    app = P.PublicApp(tmp_path, json.loads(GALLERY.read_text()), None)
    try:
        st, res = app.api("POST", "/api/chain/preset", _body({"name": name}))
        preset = json.loads((WB.CHAINS / f"wifi_preset_{name}.json").read_text())
        want = PR.expected(preset, res["recipe"], res["edition"])
        assert st == 200 and res["vetted"] and res["digest"] == res["expected"] == want, (name, res["recipe"])
    finally:
        app.close()


def test_no_presets_name_promises_what_its_settings_do_not_do():
    """Found 2026-12-24: "Clean link" ran at 25 dB with 50 ns of multipath and a 30 kHz offset."""
    from radiolab.demos import wifi_knobs
    start = wifi_knobs.DEFAULTS["channel"]
    for name in NAMES:
        p = json.loads((WB.CHAINS / f"wifi_preset_{name}.json").read_text())
        ch = {**start, **p.get("settings", {}).get("channel", {}), **{k: v for b in p["blocks"] for k, v in b.get("params", {}).items()}}
        if any(w in p["title"].lower() for w in ("clean", "ideal", "perfect", "no noise")):
            assert ch["delay_spread_ns"] == 0 and ch["cfo_hz"] == 0, p["title"]
        if "low snr" in p["title"].lower():
            assert ch["snr_db"] < start["snr_db"]
        if "multipath" in p["title"].lower():
            assert ch["delay_spread_ns"] > start["delay_spread_ns"] and ch["cfo_hz"] > start["cfo_hz"]
