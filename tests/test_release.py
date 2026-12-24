# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""radiolab.release: one release list, the series a profile names, and the updates a page may offer."""
import json
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import radiolab
from radiolab import release as R
from radiolab.flow import live
from radiolab.views.server import make_server

REPO = Path(__file__).resolve().parents[1]
H = "0" * 40


def rel(version, date="2026-12-12", breaking=(), **kw):
    return {"version": version, "date": date, "title": f"t {version}", "changes": [f"c {version}"], "breaking": list(breaking),
            "harness": H if date else None, "rtl_pins": {}, "references": {}} | kw


def test_one_version_everywhere():
    newest = R.current()
    assert newest["version"] == radiolab.__version__
    assert re.search(r'^version = "(.*)"$', (REPO / "pyproject.toml").read_text(), re.M).group(1) == radiolab.__version__
    readme = (REPO / "README.md").read_text()
    guide = REPO / "docs/INSTALL.md"
    text = guide.read_text() if guide.is_file() else readme
    if guide.is_file():
        assert "docs/INSTALL.md" in readme and radiolab.__version__ in readme
    assert text.split("held by tests/test_release.py -->\n")[1].split("<!-- /releases -->")[0] == R.notes(R.load())


def test_the_citation_names_the_newest_release():
    """CITATION.cff; an undated next release (a lab checkout) leaves its version and date to tools/release_cut.py."""
    newest = next(r for r in R.load() if r["date"])
    cite = dict(re.findall(r'^([\w-]+): "?(.*?)"?$', (REPO / "CITATION.cff").read_text(), re.M))
    assert (cite["version"], cite["date-released"]) == (newest["version"], newest["date"])
    assert cite["title"] == "RadioLab" and cite["license"] == "Apache-2.0" and "preferred-citation" not in cite


@pytest.mark.skipif((REPO / "open").is_dir(), reason="a lab checkout may hold the next release undated; the "
                    "published tree (which carries no open/ manifest) never does")
def test_a_published_tree_is_a_dated_release():
    """The release check runs this in a clone of the published repo: a push of an undated version fails it (0.2.0 was
    published saying 'not released yet', 2026-12-16)."""
    assert R.current()["date"] and re.fullmatch(r"[0-9a-f]{40}", R.current()["harness"] or "")
    assert "not released" not in (REPO / "README.md").read_text()


def test_the_newest_release_pins_the_stage_graph_it_ships():
    assert R.current()["rtl_pins"]["wifi_rx"] == json.loads((REPO / "radiolab/models/wifi/rx_stages.json").read_text())["rtl_pin"]


@pytest.mark.parametrize("bad, why", [
    ([], "non-empty"), ([rel("0.2")], "not a version"), ([rel("0.2.0"), rel("0.2.0")], "newest first"),
    ([rel("0.2.0"), rel("0.10.0")], "newest first"), ([rel("0.2.0"), rel("0.1.0", date=None)], "only the newest"),
    ([rel("0.2.1", breaking=["x"]), rel("0.2.0")], "starts a new one"), ([rel("0.2.0", harness=None)], "harness commit"),
    ([rel("0.2.0", changes=[])], "no change"), ([rel("0.2.0") | {"script": "x"}], "keys"), ([rel("0.2.0", changes=[1])], "texts")])
def test_a_list_that_does_not_hold_is_refused(bad, why):
    with pytest.raises(R.Refused, match=why):
        R.checked(bad)


def test_updates_are_the_series_patches_first_then_newer_series_with_all_that_breaks():
    """0.10 is newer than 0.9 (numbers, not text); an unreleased entry is never offered; a jump over two series lists
    what both break."""
    src = R.checked([rel("0.11.0", date=None), rel("0.10.0", breaking=["b10"]), rel("0.9.0", breaking=["b9"]), rel("0.8.2"),
                     rel("0.8.1"), rel("0.8.0")])
    got = R.updates("0.8.1", src)
    assert [(u["version"], u["kind"], u["breaking"]) for u in got] == [
        ("0.8.2", "patch", []), ("0.10.0", "series", ["b9", "b10"]), ("0.9.0", "series", ["b9"])]
    assert got[0]["tag"] == "v0.8.2" and "harness" not in got[0]
    assert R.updates("0.10.0", src) == []


def test_a_profile_of_another_series_is_refused():
    class Old(live.Live):
        SERIES = "0.0"
    with pytest.raises(R.Refused, match="names the flowgraph series 0.0; this core is"):
        Old(Path("."))
    with pytest.raises(R.Refused, match="names no flowgraph series"):
        live.Live(Path("."))
    R.require(R.series(radiolab.__version__), "x")


def test_a_source_is_a_file_a_checkout_or_a_safe_url(tmp_path):
    (tmp_path / "radiolab").mkdir()
    f = tmp_path / "radiolab/releases.json"
    f.write_text(json.dumps([rel("9.0.0")]))
    assert R.read(str(f)) == R.read(str(tmp_path)) == [rel("9.0.0")]
    for bad in ("http://example.org/releases.json", "file:///etc/passwd", "ftp://example.org/x"):
        with pytest.raises(R.Refused, match="https URL"):
            R.read(bad)
    f.write_text("not json")
    assert R.main(["updates", "--from", str(f)]) == 127


def get(base, path):
    try:
        with urllib.request.urlopen(base + path, timeout=30) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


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


def test_every_server_shows_its_release_and_reads_a_source_only_when_asked(served, tmp_path, monkeypatch):
    base = served()
    status, r = get(base, "/api/release")
    assert status == 200 and r["version"] == radiolab.__version__ and r["updates"] is False and "harness" not in r
    assert get(base, "/api/release/updates")[0] == 404
    reads, f = [], tmp_path / "releases.json"
    f.write_text(json.dumps([rel("99.0.0", title="<b>x</b>")]))
    real = R.read
    monkeypatch.setattr(R, "read", lambda s: reads.append(s) or real(s))
    base = served(updates=str(f))
    assert get(base, "/api/release")[1]["updates"] is True and reads == []
    for _ in range(3):
        status, u = get(base, "/api/release/updates")
        assert status == 200 and [x["version"] for x in u["updates"]] == ["99.0.0"]
    assert len(reads) == 1                                                     # kept: a reader cannot make it fetch at will


def test_the_release_names_the_commit_its_build_stamp_holds_never_one_from_git(served, tmp_path, monkeypatch):
    assert get(served(), "/api/release")[1]["commit"] is None                 # a checkout has no stamp
    stamp, sha = tmp_path / "build.json", "0123456789abcdef0123456789abcdef01234567"
    monkeypatch.setattr(R, "BUILD", stamp)
    for body, want in ((json.dumps({"lab_commit": sha, "bundle": "b"}), sha), (json.dumps({"lab_commit": "HEAD"}), None),
                       ("{not json", None), ("[]", None)):
        stamp.write_text(body)
        assert get(served(), "/api/release")[1]["commit"] == want, body


def test_a_source_that_fails_says_so_without_naming_its_place(served, tmp_path):
    status, u = get(served(updates=str(tmp_path / "gone.json")), "/api/release/updates")
    assert status == 502 and u["state"] == "could not run" and "gone" not in json.dumps(u)


def test_the_page_puts_release_words_in_as_text(served):
    js = (REPO / "web/release.js").read_text()
    assert "innerHTML" not in js and "insertAdjacentHTML" not in js and "textContent" in js
    with urllib.request.urlopen(served() + "/release.js", timeout=30) as r:
        assert r.read().decode() == js
