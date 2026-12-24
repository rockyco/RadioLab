# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The Wi-Fi graph tx -> channel -> rx -> compare on the math backend, its views, its throughput
record, and the fidelity of the math receiver on the exported gold vectors."""
import importlib
import json
from pathlib import Path

import numpy as np
import pytest

from radiolab.models import private
from radiolab.core.session import Session
from radiolab.demos import wifi
from radiolab.io.sigmf import read_sigmf
from radiolab.models import wifi as model
from radiolab.views import protocol

VECTORS = Path(__file__).resolve().parents[1] / "vectors" / "wifi"


def _run(tmp, snr_db=None):
    scenario = wifi.scenario() if snr_db is None else wifi.scenario(snr_db=snr_db)
    s = Session(wifi.wifi_graph(), {}, tmp, taps=wifi.TAPS)
    s.record(scenario)
    return s, s.process()


@pytest.fixture(scope="module")
def default_run(tmp_path_factory):
    return _run(tmp_path_factory.mktemp("wifi25"))


def test_default_scenario_mixes_formats_and_codings():
    sc = wifi.scenario()
    cfgs = [p["cfg"] for p in sc["tx"]["packets"]]
    assert len(cfgs) == 12
    assert {(c["format"], c["coding"]) for c in cfgs} == {
        ("Non-HT", "BCC"), ("HT-MF", "BCC"), ("HT-MF", "LDPC"), ("VHT", "BCC"), ("VHT", "LDPC")}
    assert all(c in model.GRID for c in cfgs)
    assert sc["channel"] == {"snr_db": 25.0, "cfo_hz": 30e3, "delay_spread_ns": 50.0, "seed": 1}


def test_recording_has_one_annotation_per_packet(default_run):
    s, _ = default_run
    samples, meta = read_sigmf(s.base)
    anns = meta["annotations"]
    assert meta["global"]["core:datatype"] == "cf32_le" and len(anns) == 12
    for a, p in zip(anns, wifi.scenario()["tx"]["packets"]):
        assert a["core:label"] == wifi.label(p["cfg"])
        assert len(a["algosilicon:psdu_sha256"]) == 64
        s0, n = a["core:sample_start"], a["core:sample_count"]
        assert not np.any(samples[s0:s0 + wifi.GAP // 2]) and not np.any(samples[s0 + n - wifi.GAP // 2:s0 + n])
        assert np.any(samples[s0 + wifi.GAP // 2])  # idle, the PPDU, idle: packets GAP apart in one recording


@pytest.mark.private
def test_default_scenario_every_packet_equal_with_fcs(default_run):
    _, rec = default_run
    assert rec["packets"] == 12
    assert [r["status"] for r in rec["per_packet"]] == ["equal"] * 12
    assert all(r["fcs_ok"] is True for r in rec["per_packet"])
    assert rec["backends"]["rx"] == "math" and rec["basis"]["rx"] == "model"


@pytest.mark.private
def test_compare_selects_at_low_snr(tmp_path):
    _, rec = _run(tmp_path, snr_db=-2.0)
    status = [r["status"] for r in rec["per_packet"]]
    assert any(s in ("differs", "missed") for s in status)
    assert all(r["fcs_ok"] is not True for r in rec["per_packet"] if r["status"] != "equal")


def test_fcs_by_crc32_residue():
    mpdu = model.mpdu_for(model.GRID[0])
    assert wifi.fcs_ok(mpdu) is True
    assert wifi.fcs_ok(bytes([mpdu[0] ^ 1]) + mpdu[1:]) is False
    assert wifi.fcs_ok(None) is None


@pytest.mark.private
def test_views_every_kind_basis_model_one_row_per_packet(default_run):
    s, _ = default_run
    msgs = list(s.views())
    assert msgs[0][0] == "session" and msgs[0][1]["throughput"]["packets"] == 12
    kinds = {}
    for view, hdr, body in msgs[1:]:
        protocol.decode(protocol.encode(view, hdr, body))  # every message is protocol-valid
        kinds.setdefault(view, []).append(hdr)
    assert set(kinds) == {"spectrum", "waterfall", "constellation", "correlation", "packets"}
    assert {h["basis"] for hs in kinds.values() for h in hs} == {"model"}
    assert sorted(h["packet"] for h in kinds["packets"]) == list(range(12))
    assert {h["series"] for h in kinds["correlation"]} == {"lstf_autocorr", "lltf_xcorr"}
    assert all(h["shape"][0] <= 2048 for h in kinds["constellation"])


def test_throughput_report_from_the_run_record(default_run, tmp_path):
    _, rec = default_run
    out = wifi.write_throughput(rec, tmp_path / "throughput.json")
    t = json.loads(out.read_text())
    assert t["backend"] == "math" and t["packets"] == 12 and t["wall_s"] == rec["wall_s"] > 0
    assert t["packets_per_s"] == pytest.approx(t["packets"] / t["wall_s"])
    assert {"host", "python", "numpy", "date"} <= set(t)


@pytest.mark.parametrize("rx", [pytest.param("private", marks=pytest.mark.private), "open"])
def test_gold_vectors_math_receive_fidelity(rx):
    """Math receive on the RTL bench's ci16 input words against the gold PSDU bytes: each receiver by name, whatever
    RADIOLAB_RX picks, so the open edition is held too."""
    receiver = private.wifi_rx() if rx == "private" else importlib.import_module("radiolab.models.wifi.rx_open")
    cases = sorted(VECTORS.glob("*.sigmf-data"))
    assert len(cases) == 6
    equal = 0
    for data in cases:
        base = data.with_suffix("")
        expected = json.loads(base.with_suffix(".expected.json").read_text())
        iq, _ = read_sigmf(base)
        got = wifi.decode_bytes(receiver.receive(iq[:, 0] + 1j * iq[:, 1].astype(np.float64)))
        equal += got == bytes.fromhex(expected["psdu_hex"])
    print(f"gold-vector fidelity (math receive vs RTL gold bytes): {equal}/{len(cases)}")
    assert equal == len(cases)


def test_a_math_run_keeps_the_other_backends_throughput(default_run, tmp_path):
    _, rec = default_run
    path = tmp_path / "throughput.json"
    path.write_text(json.dumps({"backend": "math", "rtl": {"backend": "rtl", "packets_per_s": 2.9}}))
    t = json.loads(wifi.write_throughput(rec, path).read_text())
    assert t["rtl"] == {"backend": "rtl", "packets_per_s": 2.9} and t["backend"] == "math"


def test_a_plain_run_changes_no_report_and_prints_its_speed(tmp_path, capsys):
    tracked = Path(__file__).resolve().parents[1] / "reports/throughput.json"
    before = tracked.read_bytes(), tracked.stat().st_mtime_ns
    assert wifi.main(["--packets", "1", "--cache", str(tmp_path / "a")]) == 0
    said = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert (tracked.read_bytes(), tracked.stat().st_mtime_ns) == before
    assert said["throughput"] is None and said["packets_per_s"] > 0
    assert wifi.main(["--packets", "1", "--cache", str(tmp_path / "b"), "--report", str(tmp_path / "t.json")]) == 0
    assert json.loads((tmp_path / "t.json").read_text())["packets"] == 1
