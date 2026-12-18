# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The Code tab: read-only listings of the public models, held to the public boundary."""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from radiolab.demos import wifi_source as S
from radiolab.demos.wifi_mac_inside import CODE as MAC_CODE
from radiolab.demos.wifi_mac_tx_inside import CODE as MAC_TX_CODE
from radiolab.demos.wifi_live import Live

sys.path.insert(0, str(Path(__file__).resolve().parent))
import boundary  # noqa: E402

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    return Live(tmp_path_factory.mktemp("src"), {"tx": {"packets": 2}})


def test_every_listing_is_an_exact_slice_of_a_public_file_that_passes_the_boundary(live):
    """A public part is an exact slice of a file here; a curated part is the export's rx_code.json entry, and carries
    no docstring, comment or number but 0, 1, 2 (the receiver itself is not in this repository)."""
    listings = S.every_listing(live)
    assert len(listings) == len(live.graph.order()) * 3 + len(S.STAGES) + len(MAC_CODE) + len(MAC_TX_CODE)   # + the MAC RX, MAC TX stages
    files = set()
    curated = [c["code"] for cs in S.CURATED.values() for c in cs]
    for item in listings:
        for p in item["parts"]:
            if p.get("curated"):
                assert p["code"] in curated and p["file"] == "AlgoSilicon server (curated)"
                assert '"""' not in p["code"] and "#" not in p["code"]
                assert not [n for n in re.findall(r"(?<![\w.])\d+\.?\d*", p["code"]) if float(n) not in (0, 1, 2)]
                continue
            f = REPO / p["file"]
            assert p["file"].startswith("radiolab/") and f.is_file() and f.resolve().is_relative_to(REPO / "radiolab")
            lines = f.read_text().splitlines(keepends=True)
            assert "".join(lines[p["start"] - 1:p["end"]]) == p["code"]
            files.add(f)
    assert all(boundary.check(REPO, f) == [] for f in files)          # the same check the tree scan runs
    assert {p["name"] for s in ("detect", "cfo") for p in S.stage_listing(s)["parts"]} >= {
        "packet_detect", "coarse_cfo"}


def test_the_api_serves_only_named_blocks_and_stages(live):
    api = live.inside.api
    status, out = api("GET", "/api/source", {"block": ["rx"]})
    assert status == 200 and out["parts"][0]["file"] == "radiolab/demos/wifi.py"
    assert api("GET", "/api/source", {"stage": ["eq/pilot"]})[0] == 200
    for bad in ({"block": ["../../etc/passwd"]}, {"block": ["os"]}, {"stage": ["__init__"]}, {"stage": ["rx_model"]}):
        assert api("GET", "/api/source", bad)[0] == 404
    assert api("GET", "/api/source", {})[0] == 400
    assert api("POST", "/api/source", {"block": ["rx"]}) is None


def test_the_six_configured_stages_show_their_description_only(live, monkeypatch):
    """Not under the open receiver (the next test): RADIOLAB_RX=none takes the path AlgoSilicon's receiver takes."""
    monkeypatch.setenv("RADIOLAB_RX", "none")
    assert S.DESCRIBED_ONLY == {"demap", "deinterleave", "bcc", "ldpc", "fcs", "control"}
    for s in S.DESCRIBED_ONLY:
        out = S.stage_listing(s)
        assert out["parts"] == [] and out["description"] and "not shown" in out["note"]
    served = "".join(p["code"] for item in S.every_listing(live) for p in item["parts"])
    for word in ("METRIC_W", "INIT_METRIC", "SOFT_W", "PUNCT_MASKS", "maxlog_exact", "ldpc_decode", "viterbi_dec"):
        assert word not in served, word


def test_under_the_open_receiver_no_code_view_comes_from_rx_code_json(live, monkeypatch):
    """RADIOLAB_RX=open: every rx listing is the open receiver's own source (an exact slice of rx_open.py), none is
    curated or carries a line of rx_code.json; the hosted public tier strips it like any other listing."""
    from radiolab.views import curate
    monkeypatch.setenv("RADIOLAB_RX", "open")
    curated = [c["code"] for cs in S.CURATED.values() for c in cs]
    curated_lines = {ln.strip() for c in curated for ln in c.splitlines() if len(ln.strip()) > 12}
    parts = [p for item in S.every_listing(live) for p in item["parts"]]
    assert parts and not [p for p in parts if p.get("curated") or p["code"] in curated]
    open_files = {"radiolab/models/wifi/rx_open.py", "radiolab/models/wifi/rx_open_codes.py"}
    open_lines = [ln.strip() for p in parts if p["file"] in open_files for ln in p["code"].splitlines()]
    assert not curated_lines & set(open_lines)
    assert S.DESCRIBED_ONLY <= set(S.OPEN_STAGES)       # the six show the open receiver's code, not "not shown"
    for stage, names in S.OPEN_STAGES.items():
        out = S.stage_listing(stage) if stage != "output" else S.block_listing(live, "rx", "math")
        own = [p for p in out["parts"] if p["file"].startswith("radiolab/models/wifi/")]
        assert [p["name"] for p in own] == [n.rsplit(".", 1)[-1] for n in names], stage
        assert all(p["code"].lstrip().startswith("def ") for p in own), stage
        assert out["note"] == S.OPEN_NOTE and "not shown" not in out["note"], stage
    hosted = curate.public(S.stage_listing("cfo"))
    assert [p["name"] for p in hosted["parts"]] == S.OPEN_STAGES["cfo"]
    assert all("file" not in p and '"""' not in p["code"] for p in hosted["parts"])


def _modes():
    from radiolab.models import private
    return ["open", "none"] + (["private"] if private.available() else [])


@pytest.mark.parametrize("mode", _modes())
def test_every_code_button_shows_the_code_that_runs_where_it_is_in_this_tree(live, monkeypatch, mode):
    """For every receiver the demo can select and every backend: each block's button lists its math function (always in
    this tree; the RTL and the board run elsewhere and say so); each stage's button, where the code that runs is in this
    tree (the open receiver's stages, the MAC's), lists that code from this tree, never a description or a curated
    copy (0.2.0's open edition showed 'not shown' for six stages whose open code it carried). A stage listing takes no
    backend (wifi_inside serves it by stage alone), so it holds for every backend. Only AlgoSilicon's receiver, whose
    code is not here, may show curated code or a description."""
    from radiolab.demos.wifi_inside import STAGES as GRAPH
    from radiolab.models import private
    monkeypatch.setenv("RADIOLAB_RX", mode)
    here = private.receiver() == private.OPEN
    for b in live.graph.order():
        for backend in ("math", "rtl", "board"):
            out = S.block_listing(live, b.name, backend)
            assert out and out["parts"] and out["parts"][0]["file"].startswith("radiolab/"), (b.name, backend)
    for node in GRAPH["nodes"]:
        out = S.stage_listing(node["id"])
        assert out is not None, node["id"]
        if here and node["id"] not in S.NOTES:
            assert out["parts"] and all(p["file"].startswith("radiolab/") and not p.get("curated") for p in out["parts"]), \
                node["id"]
            assert "description" not in out and "not shown" not in out.get("note", ""), node["id"]
        else:
            assert out["parts"] or out.get("description") or node["id"] in S.NOTES, node["id"]
    for block, code in S.MAC_INSIDES.items():
        for stage in code():
            out = S.stage_listing(stage, block)
            assert out["parts"] and all(p["file"].startswith("radiolab/") for p in out["parts"]), (block, stage)


def test_a_stage_with_no_code_here_says_why_never_an_empty_card(monkeypatch):
    """The clone with no receiver (RADIOLAB_RX=none) and no curated code (the open edition carries no rx_code.json):
    no stage's button may open an empty card. Every stage then lists code, or says what it does and why its code is
    not shown (4fa61ac's open edition opened 'detect: the receiver model's functions' with nothing in it)."""
    from radiolab.demos.wifi_inside import STAGES as GRAPH
    monkeypatch.setenv("RADIOLAB_RX", "none")
    monkeypatch.setattr(S, "STAGES", {k: [] for k in S.STAGES})     # the open edition's: no curated code
    for node in GRAPH["nodes"]:
        out = S.stage_listing(node["id"])
        assert out["parts"] or (out.get("description") and out.get("note")) or (
            node["id"] in S.NOTES and out.get("note") == S.NOTES[node["id"]]), node["id"]


def test_under_rtl_the_code_is_the_model_with_a_note(live):
    out = S.block_listing(live, "rx", "rtl")
    assert "not shown" in out["note"] and all(p["file"].startswith("radiolab/") or p.get("curated")
                                              for p in out["parts"])


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_highlighter_escapes_every_token():
    js = (REPO / "web/code.js").read_text()
    src = 'x = "<script>alert(1)</script>"  # </pre><img src=x onerror=1>\nif a < b and c > d: pass\n'
    run = js + f"\nprocess.stdout.write(Code.highlight({json.dumps(src)}));"
    out = subprocess.run(["node", "-e", run], capture_output=True, text=True, timeout=30, check=True).stdout
    assert "<script>" not in out and "<img" not in out and "</pre>" not in out
    assert '<span class="py-s">&quot;' not in out and "&lt;script&gt;" in out and '<span class="py-k">if</span>' in out


def test_the_receiver_model_is_not_in_this_repository():
    """User ruling 2026-12-09: the real receiver runs on AlgoSilicon's server (models.private); this repository
    carries no module of it, and its Code tab serves the curated listing only."""
    names = {p.name for p in (REPO / "radiolab").rglob("*.py")}
    assert not [n for n in names if "wifi_rx" in n or n in ("rx_public.py", "rx_model.py")], names


@pytest.mark.private
def test_the_views_field_layout_is_the_receivers():
    """wifi_views states the PPDU field boundaries from the standard; they equal the receiver model's offsets.

    Private-only, whatever RADIOLAB_RX picks: AlgoSilicon's model names its offsets as constants; the open receiver
    (rx_open) names none, so under it wifi_views is the one statement of the layout and there is nothing to equal."""
    from radiolab.demos import wifi_views as V
    from radiolab.models import private
    rm = private.wifi_rx_model()
    for k in ("SYM", "LSTF_LEN", "LSIG_START", "SIG2_START", "DATA_START", "LTF2_START", "HT_DATA_START",
              "SIGB_START", "VHT_DATA_START"):
        assert getattr(V, k) == getattr(rm, k), k
