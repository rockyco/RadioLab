# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""radiolab.demos.catalogue: one entry per demo, the profile that names it, and the Demo menu a server offers
(/api/demos): its own demo first, then only those a deployment's --demos file says where to find."""
import importlib.util
import json
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from radiolab.demos import catalogue as C
from radiolab.flow import live
from radiolab.views.server import make_server

REPO = Path(__file__).resolve().parents[1]
OTHER = {"id": "other", "title": "Another demo", "summary": "a second profile", "profile": "x:Live", "serve": "x"}


@pytest.fixture
def two(monkeypatch):
    """The catalogue with a second entry, as it will be once a second profile lands."""
    monkeypatch.setattr(C, "DEMOS", C.DEMOS + (OTHER,))


def write(tmp_path, found, name="demos.json"):
    f = tmp_path / name
    f.write_text(found if isinstance(found, str) else json.dumps(found))
    return f


def test_entries_are_well_formed_and_their_ids_unique():
    ids = [d["id"] for d in C.DEMOS]
    assert ids and len(ids) == len(set(ids))
    for d in C.DEMOS:
        assert set(d) == {"id", "title", "summary", "profile", "serve"}
        assert re.fullmatch(r"[a-z][a-z0-9_]*", d["id"]) and d["title"] and d["summary"]
        assert re.fullmatch(r"[\w.]+:\w+", d["profile"]) and importlib.util.find_spec(d["serve"]) is not None


def test_an_unknown_id_is_refused_by_name():
    with pytest.raises(C.Unknown, match="no demo named 'nope'"):
        C.entry("nope")
    with pytest.raises(C.Unknown):
        C.Page("nope")


def test_each_profile_names_its_own_entry():
    """The menu marks the server's demo by its profile's DEMO: a profile that names another entry, or none, is caught."""
    for d in C.DEMOS:
        cls = C.profile(d["id"])
        assert issubclass(cls, live.Live) and cls.DEMO == d["id"]
    assert live.Live.DEMO is None

    class Nameless(live.Live):
        SERIES = C.profile(C.DEMOS[0]["id"]).SERIES
    with pytest.raises(TypeError, match="names no demo"):
        Nameless(Path("."))


def test_a_demos_file_names_where_each_other_demo_runs(tmp_path, two):
    found = [{"id": "other", "url": "https://other.example.org/"}, {"id": "wifi", "url": "../wifi/"}]
    assert C.listed(write(tmp_path, found)) == found
    for url in ("https://a.example/x?y=1", "./", "../nr/", "/nr/", "nr"):
        assert C.checked([{"id": "other", "url": url}])


@pytest.mark.parametrize("found, why", [
    ({"id": "wifi"}, "JSON list"), ([["wifi", "./"]], "keys"), ([{"id": "wifi", "url": "./", "x": 1}], "keys"),
    ([{"id": "nope", "url": "./"}], "no demo named 'nope'"), ([{"id": ["wifi"], "url": "./"}], "no demo named"),
    ([{"id": "wifi", "url": "./"}, {"id": "wifi", "url": "/w/"}], "twice"),
    *[([{"id": "wifi", "url": u}], "neither https") for u in (
        "http://a.example/", "javascript:alert(1)", "//evil.example/", "/\\evil.example", "https://u:p@a.example/",
        "https:/a", "ftp://a.example/", "https://a.example/<b>", "https://a b", "", 7)]])
def test_a_demos_file_that_does_not_hold_is_refused(tmp_path, found, why):
    with pytest.raises(C.Refused, match=why):
        C.listed(write(tmp_path, found))


def test_a_file_unread_not_json_or_too_large_is_refused_naming_it(tmp_path):
    with pytest.raises(C.Refused, match="gone.json"):
        C.listed(tmp_path / "gone.json")
    with pytest.raises(C.Refused, match="bad.json"):
        C.listed(write(tmp_path, "not json", "bad.json"))
    big = [{"id": "wifi", "url": "/" + "x" * 1000}] * (C.MAX_BYTES // 1000)
    with pytest.raises(C.Refused, match=f"over {C.MAX_BYTES} bytes"):
        C.listed(write(tmp_path, big))


def test_a_command_line_stops_on_a_bad_file_with_one_line(tmp_path, capsys):
    import argparse
    ap = argparse.ArgumentParser(prog="demo")
    C.add_argument(ap)
    a = ap.parse_args(["--demos", str(write(tmp_path, [{"id": "nope", "url": "./"}]))])
    with pytest.raises(SystemExit) as e:
        C.page(ap, a.demos, "wifi")
    err = capsys.readouterr().err
    assert e.value.code == 2 and err.count("\n") == 1 and "--demos" in err and "nope" in err
    assert C.page(ap, None, "wifi").body["demos"][0]["url"] == "./"


@pytest.mark.parametrize("main", ["radiolab.demos.wifi:main", "radiolab.demos.wifi_public:main", "radiolab.desktop:main"])
def test_every_entry_point_refuses_a_bad_file_before_it_starts(tmp_path, capsys, main):
    module, name = main.split(":")
    argv = (["serve"] if module.endswith("wifi_public") else []) + ["--demos", str(write(tmp_path, [{"id": "x", "url": "./"}]))]
    with pytest.raises(SystemExit) as e:
        getattr(importlib.import_module(module), name)(argv)
    assert e.value.code == 2 and "--demos" in capsys.readouterr().err


def get(base, path):
    try:
        with urllib.request.urlopen(base + path, timeout=30) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, None


@pytest.fixture
def served():
    srvs = []

    def start(**kw):
        s = make_server(lambda backend: [], port=0, **kw)
        srvs.append(s)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{s.server_address[1]}"
    yield start
    for s in srvs:
        s.shutdown()
        s.server_close()


def test_the_server_lists_its_own_demo_first_and_only_demos_someone_serves(served, two):
    own = C.entry("wifi")
    status, r = get(served(demos=C.Page("wifi")), "/api/demos")
    assert status == 200 and r == {"current": "wifi", "demos": [
        {"id": "wifi", "title": own["title"], "summary": own["summary"], "url": "./"}]}   # "other" runs nowhere: unlisted
    shared = [{"id": "wifi", "url": "https://wifi.example.org/"}, {"id": "other", "url": "https://other.example.org/"}]
    r = get(served(demos=C.Page("wifi", shared)), "/api/demos")[1]        # one file for every server: its own id skipped
    assert [(d["id"], d["url"]) for d in r["demos"]] == [("wifi", "./"), ("other", "https://other.example.org/")]
    r = get(served(demos=C.Page("other", shared)), "/api/demos")[1]
    assert r["current"] == "other" and [d["id"] for d in r["demos"]] == ["other", "wifi"]
    assert get(served(), "/api/demos")[0] == 404                              # a server given no catalogue: no menu


def test_the_page_serves_the_menu_and_puts_its_words_in_as_text(served):
    js = (REPO / "web/demos.js").read_text()
    assert "innerHTML" not in js and "insertAdjacentHTML" not in js and "new Option(" in js
    assert not any(d["id"] in js or d["title"] in js for d in C.DEMOS)          # the page names no demo itself
    with urllib.request.urlopen(served() + "/demos.js", timeout=30) as r:
        assert r.read().decode() == js
    html = (REPO / "web/index.html").read_text()
    assert '<script src="demos.js"></script>' in html and html.index('id="demo"') < html.index('id="backend"')
    readme = (REPO / "README.md").read_text().split("\n## Demos\n")[1].split("\n## ")[0]
    assert "--demos" in readme and "catalogue.py" in readme
