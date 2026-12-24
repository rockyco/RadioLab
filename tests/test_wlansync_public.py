# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The sync demo on the public server: its path, the limits it shares with the Wi-Fi demo, its gallery, its refusals."""
import json
import os
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from radiolab.demos import wlansync_judge as J, wlansync_public as P
from radiolab.views import server
from radiolab.views.visitors import Visitors

CLONE, RECORD = os.environ.get("RADIOLAB_WLANSYNC"), os.environ.get(J.ENV)
needs = pytest.mark.skipif(not (CLONE and RECORD), reason="needs RADIOLAB_WLANSYNC and the sweep record")
REQ = {"captures": 4, "seed": 1, "start": 300, "packet": True, "snr_db": 20.0, "cfo_hz": 100e3}


class App:
    def __init__(self, name):
        self.name, self.stopped, self.closed = name, 0, 0
    def api(self, method, path, query):
        return 200, {"app": self.name}
    def cancel(self):
        self.stopped += 1
    def close(self):
        self.closed += 1


def registry(**kw):
    v = Visitors(lambda vid: App("wifi"), **kw)
    return v, v.seat("wlansync", lambda vid: App("sync"))


def test_one_visitor_holds_one_place_and_one_share_over_both_demos():
    wifi, sync = registry(max_visitors=2, max_sets=2)
    a, b = wifi.acquire("visitor-a"), sync.acquire("visitor-a")
    assert (a.name, b.name, len(wifi.apps)) == ("wifi", "sync", 1)
    assert wifi.apps["visitor-a"]["streams"] == 2 == wifi.max_streams           # the two demos share the stream limit
    assert sync.ends("visitor-a") == wifi.ends("visitor-a")
    ok = lambda cmd: {"state": "ready"}                                                             # noqa: E731
    a.control = b.control = ok
    assert [r["state"] for r in (wifi.control("visitor-a", a, {}), sync.control("visitor-a", b, {}),
                                 sync.control("visitor-a", b, {}))] == ["ready", "ready", "refused"]
    assert sync.acquire("visitor-b").name == "sync" and wifi.acquire("visitor-c") is None      # places are the server's
    sync.release("visitor-a")
    assert (a.stopped, b.stopped) == (0, 1)                                     # the demo left stops, the other plays on
    wifi.release("visitor-a")
    assert wifi.acquire("visitor-c") is not None and (a.closed, b.closed) == (1, 1)


def test_one_address_is_counted_over_both_demos():
    wifi, sync = registry(max_per_peer=2)
    assert wifi.acquire("visitor-a", "1.2.3.4") and sync.acquire("visitor-b", "1.2.3.4")
    assert sync.acquire("visitor-c", "1.2.3.4") is None and wifi.acquire("visitor-c", "1.2.3.4") is None


@pytest.fixture
def site():
    from radiolab.demos import catalogue, wifi_public
    wifi, sync = registry()
    srv = server.make_server(None, port=0, visitors=wifi, front=wifi_public.FRONT,
                             demos=catalogue.Page("wifi", [{"id": "wlansync", "url": "wlansync/"}]),
                             mounts={P.AT: server.Mount(sync, catalogue.Page("wlansync", [{"id": "wifi", "url": "../"}]), P.FRONT)})
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    wifi.acquire("visitor-a"), sync.acquire("visitor-a")
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def get(url, **headers):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=5) as r:
            return r.status, r.read().decode(), r.url
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(), url


def test_each_path_serves_its_own_page_menu_and_api(site):
    from radiolab.demos import wifi_public
    assert f"<h1>{wifi_public.FRONT.name}</h1>" in get(site + "/")[1]
    status, page, url = get(site + "/wlansync")                                 # the bare name goes on to its page
    assert status == 200 and url == site + "/wlansync/" and f"<h1>{P.FRONT.name}</h1>" in page
    assert f'<link rel="canonical" href="{P.FRONT.site}/">' in page
    assert get(site + "/wlansync/app.js")[0] == 200
    for at, current, other in (("", "wifi", "wlansync/"), ("/wlansync", "wlansync", "../")):
        menu = json.loads(get(f"{site}{at}/api/demos")[1])
        assert menu["current"] == current and [d["url"] for d in menu["demos"]] == ["./", other]
        assert json.loads(get(f"{site}{at}/api/x?v=visitor-a")[1]) == {"app": "sync" if at else "wifi"}
    assert get(site + "/wlansyncx/")[0] == 404 and get(site + "/wlansync/../x")[0] == 404


def test_a_foreign_origin_is_refused_on_both_paths(site):
    for at in ("", "/wlansync"):
        assert get(f"{site}{at}/ws?v=visitor-a", Origin="https://evil.example")[0] == 403


def test_a_mount_needs_a_public_server_and_a_plain_name():
    with pytest.raises(ValueError, match="mount"):
        server.make_server(lambda b: [], port=0, mounts={P.AT: server.Mount(None)})


def test_a_folder_without_a_gallery_mounts_nothing(tmp_path):
    (tmp_path / "sweep-record.json").write_text("{}")                 # the open repository's own data/wlansync
    assert P.mount(tmp_path, tmp_path, None) == {} == P.mount(tmp_path / "none", tmp_path, None) == P.mount(None, tmp_path, None)


def test_the_gallery_answers_a_recorded_setting_and_names_the_nearest_otherwise():
    runs = [{"request": {**REQ, "snr_db": s}, "rows": [{"index": 0}], "input_sha256": "0" * 64, "wall_s": 1.0} for s in (3.0, 20.0)]
    rtl = P.Recorded({"recorded": "2026-12-24", "runs": runs})
    assert rtl(REQ)["state"] == "ok" and rtl(REQ)["rtl_label_public"] is None
    for other in ({"snr_db": 19.0}, {"seed": 2}):
        got = rtl({**REQ, **other})
        assert got["state"] == "not recorded" and got["rows"] == [] and "Nearest recorded: SNR 20 dB" in got["plain"]
    assert "seed 1" in rtl({**REQ, "seed": 2})["plain"]


@needs
def test_a_recording_of_another_input_is_never_drawn(tmp_path):
    gallery = {"recorded": "2026-12-24", "out_frac": 14, "runs": [
        {"request": REQ, "rows": [{"index": 0}], "input_sha256": "0" * 64, "wall_s": 1.0}]}
    live = P.PublicSync(tmp_path, wlansync=CLONE, record=RECORD, rtl=P.Recorded(gallery))
    live.control({"cmd": "set", "block": "sync", "param": "backend", "value": "rtl"})
    list(live.factory("rtl"))
    assert live.session.rtl["state"] == "another input" and live.session.rtl["rows"] == []


@needs
def test_every_preset_is_in_the_set_that_is_recorded(tmp_path):
    record = J.load(RECORD)
    keys = {P._key(r) for r in P.requests(record)}
    live = P.PublicSync(tmp_path, wlansync=CLONE, record=RECORD)
    for name in live.presets():
        assert live.apply_preset(name)[0] == 200
        assert P._key(live.request()) in keys, name


@needs
def test_the_rtls_listing_says_it_is_the_hls_and_the_models_does_not(tmp_path):
    live = P.PublicSync(tmp_path, wlansync=CLONE, record=RECORD)
    said = {be: live.api("GET", "/api/source", {"block": ["sync"]})[1] for be in ("math", "rtl")
            if live.values["sync"].update(backend=be) is None}
    assert "HLS C++" in said["rtl"]["whose"] and "whose" not in said["math"]
    assert said["rtl"]["parts"][0]["file"].endswith(".cpp") and said["math"]["parts"][0]["file"].endswith("l0.py")


def test_recorded_runs_are_served_without_a_clone_too_and_never_beside_another_rtl(tmp_path, capsys, monkeypatch):
    from radiolab.demos import wlansync as W
    monkeypatch.delenv("RADIOLAB_WLANSYNC", raising=False)
    held = tmp_path / "rtl-gallery.json"
    held.write_text(json.dumps({"recorded": "2026-12-24", "out_frac": 13, "runs": [
        {"request": REQ, "rows": [], "input_sha256": "0" * 64, "wall_s": 1.0}]}))
    live = P.recorded_live(tmp_path, held)
    assert live.missing and "rtl" in live.backends() and live.gallery_frac == 13 and live.RELEASE_NOTES is None
    with pytest.raises(SystemExit):
        W.main(["serve", "--rtl-gallery", str(held), "--rtl-local", "--rtl-build", str(tmp_path)])
    assert "refused together" in capsys.readouterr().err
