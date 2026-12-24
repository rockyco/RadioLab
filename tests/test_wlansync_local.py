# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The Wi-Fi sync demo's LOCAL rtl backend: WLAN_Sync's generated RTL in Verilator on this machine, no gateway, no lease.

The checkout, the sweep record and the build directory ``wlansync_tutorial.hls --out`` wrote are read through their
configured paths ($RADIOLAB_WLANSYNC, $RADIOLAB_WLANSYNC_RECORD, $RADIOLAB_WLANSYNC_RTL_BUILD); a test that runs the
RTL is skipped, by name, where the checkout, Verilator or the generated RTL is absent. The absence tests run anywhere.
"""
import importlib
import json
import os
import re
import shutil
import time
from pathlib import Path

import pytest

from radiolab.demos import wlansync_judge as J, wlansync_model as M

BUILD_ENV = "RADIOLAB_WLANSYNC_RTL_BUILD"
REQ = {"source": {"captures": 1, "seed": 3, "start": 300, "packet": True}, "channel": {"snr_db": 30.0, "cfo_hz": 50e3}}
NEVER = re.compile(r"fixed[- ]?point|bit[- ]?exact|stream\s+model", re.I)     # words the public text never uses


def _why_not() -> str | None:
    if not os.environ.get(M.ENV):
        return f"${M.ENV} not set: no WLAN_Sync checkout"
    if not os.environ.get(J.ENV):
        return f"${J.ENV} not set: no sweep record"
    if shutil.which("verilator") is None:
        return "no verilator on PATH"
    build = os.environ.get(BUILD_ENV)
    if not build or not (Path(build) / "hls" / "syn" / "verilog" / "wlansync.v").is_file():
        return f"${BUILD_ENV} not set or holds no generated RTL (python -m wlansync_tutorial.hls --out DIR)"
    return None


needs_rtl = pytest.mark.skipif(_why_not() is not None, reason=_why_not() or "")


def _demo():
    return importlib.import_module("radiolab.demos.wlansync")


def _local():
    return importlib.import_module("radiolab.demos.wlansync_local")


def _note(live, backend):
    return next(b for b in next(iter(live.factory(backend)))[1]["graph"]["blocks"] if b["name"] == "sync")["note"]


# -- (1) the RTL runs here, with no gateway ------------------------------------------------------------------------
@needs_rtl
def test_rtl_local_offers_rtl_and_runs_it_with_no_gateway(tmp_path):
    W = _demo()
    from radiolab.demos import wlansync_rtl as R
    rtl, no_rtl = W.local_rtl(os.environ[M.ENV], os.environ[BUILD_ENV], os.environ[J.ENV], tmp_path / "rtl")
    assert rtl is not None, no_rtl
    assert not hasattr(rtl, "gateway")                       # nothing hosted: no gateway, no invitation, no lease
    live = W.Wlansync(tmp_path / "c", REQ, wlansync=os.environ[M.ENV], record=os.environ[J.ENV], rtl=rtl)
    assert "rtl" in live.backends()
    msgs = list(live.factory("rtl"))
    res = live.session.rtl
    assert res["state"] == "ok", res["plain"]
    assert R.check({k: res[k] for k in R.RESULT_KEYS}, 1) is None          # the gateway Client's contract
    assert set(R.RESULT_KEYS) | {"state", "plain", "wall_s"} <= set(res)
    row = res["rows"][0]
    assert row["status"] == 0 and row["packet_rtl"] == row["packet_model"]  # clean 30 dB: the model's packet start
    assert res["same_input"] is True and res["passed"] is True
    assert res["tolerance"] == J.tolerance(live.record, 30.0, 50e3)        # the judge's record, the judge's rule
    head = msgs[0][1]
    sync = next(b for b in head["graph"]["blocks"] if b["name"] == "sync")
    assert "the RTL generated on this machine from WLAN_Sync's HLS C++" in sync["note"]
    assert "was given exactly the input" in sync["note"] and f"Board: {W.NO_BOARD}." in sync["note"]
    said = json.dumps([h for _, h, _ in msgs], default=str).lower()
    assert not NEVER.findall(said)
    judged = [h for _, h, _ in msgs[1:] if h.get("basis") == "RTL" and h.get("block") == "judge"]
    assert judged and judged[0]["verdict"] == "pass"


# -- (2) what cannot run is a stated absence, never an exception ------------------------------------------------------
def test_a_missing_build_is_a_stated_absence_on_the_page(tmp_path):
    W = _demo()
    rtl, no_rtl = W.local_rtl(os.environ.get(M.ENV), tmp_path / "no-build", os.environ.get(J.ENV), tmp_path / "rtl")
    assert rtl is None and no_rtl.startswith("the RTL on this machine could not run: ")
    live = W.Wlansync(tmp_path / "c", REQ, wlansync=os.environ.get(M.ENV), rtl=rtl, no_rtl=no_rtl)
    assert "rtl" not in live.backends()
    note = _note(live, "math")
    assert f"RTL: {no_rtl}." in note and f"Board: {W.NO_BOARD}." in note
    assert any(no_rtl.endswith(v) for v in _local().ABSENT.values())
    if os.environ.get(M.ENV) and shutil.which("verilator"):
        assert "no RTL has been generated" in no_rtl


def test_no_verilator_is_a_stated_absence_and_a_run_says_it(tmp_path, monkeypatch):
    L = _local()
    monkeypatch.setenv("PATH", str(tmp_path))                 # nothing on PATH: no verilator
    rtl = L.Local(os.environ.get(M.ENV), os.environ.get(BUILD_ENV) or tmp_path, None, tmp_path / "rtl")
    want = "no verilator" if os.environ.get(M.ENV) else "no checkout"
    assert rtl.state == want
    res = rtl({"captures": 1, "seed": 1, "start": 300, "packet": True, "snr_db": 30.0, "cfo_hz": 0.0})
    assert res["state"] == want and res["plain"] == L.ABSENT[want] and res["rows"] == []


def test_the_serve_flags_refuse_both_rtls_and_a_local_without_a_build(capsys):
    W = _demo()
    for argv, said in ((["serve", "--rtl-local", "--rtl-build", "x", "--rtl-origin", "http://origin.invalid",
                         "--invitation", "i"], "refused together"),
                       (["serve", "--rtl-local"], "--rtl-local needs --rtl-build"),
                       (["serve", "--rtl-build", "x"], "--rtl-build needs --rtl-local")):
        with pytest.raises(SystemExit) as e:
            W.main(argv)
        assert e.value.code == 2 and said in capsys.readouterr().err, argv


# -- (3) nothing expires ------------------------------------------------------------------------------------------
@needs_rtl
def test_nothing_expires_two_runs_an_hour_apart_both_run(tmp_path, monkeypatch):
    L = _local()
    rtl = L.Local(os.environ[M.ENV], os.environ[BUILD_ENV], os.environ[J.ENV], tmp_path / "rtl")
    shift = [0.0]
    mono, wall = time.monotonic, time.time
    monkeypatch.setattr(time, "monotonic", lambda: mono() + shift[0])
    monkeypatch.setattr(time, "time", lambda: wall() + shift[0])
    req = {"captures": 1, "seed": 3, "start": 300, "packet": True, "snr_db": 30.0, "cfo_hz": 50e3}
    first = rtl(req)
    shift[0] += 3601.0                                         # past the hosted RTL's 60-minute invitation
    second = rtl(req)
    assert first["state"] == second["state"] == "ok", (first["plain"], second["plain"])
    assert first["rows"][0]["packet_rtl"] == second["rows"][0]["packet_rtl"]
    assert second["wall_s"] < first["wall_s"]                  # the kept Verilator build: the simulator alone


# -- (3) whether the RTL generated here is the RTL the record's tolerances were measured on ---------------------------
def _build(root: Path, files: dict[str, bytes]) -> Path:
    v = root / "hls" / "syn" / "verilog"
    v.mkdir(parents=True)
    for name, data in files.items():
        (v / name).write_bytes(data)
    return root


def _record_of(files: dict[str, bytes]) -> dict:
    """A record naming ``files`` as its RTL the way the sweep record names its build (build.rtl): sha256 over one line
    per file in name order, '<name> <sha256 of the file>'."""
    import hashlib
    lines = "".join(f"{n} {hashlib.sha256(files[n]).hexdigest()}\n" for n in sorted(files))
    return {"build": {"wlansync_commit": "8ab20739527981143ae6b9d8e7352e5e32c36a3c", "rtl_label_public": "wlansync RTL x1",
                      "rtl": {"files": len(files), "sha256": hashlib.sha256(lines.encode()).hexdigest()}}}


def test_the_page_says_whether_the_rtl_generated_here_is_the_recorded_build(tmp_path, monkeypatch):
    """The record's tolerances were measured on one build (build.rtl); a visitor's own HLS run may give another. The
    page says which: 'matches the recorded build' or 'differs from the recorded build', never silently the same."""
    L, W = _local(), _demo()
    monkeypatch.delenv(M.ENV, raising=False)                  # no checkout: the statement is made all the same
    files = {"wlansync.v": b"module wlansync; endmodule\n", "wlansync_rom.dat": b"0001\n"}
    record = _record_of(files)
    assert L.rtl_digest(L.rtl_dir(_build(tmp_path / "same", files))) == (record["build"]["rtl"]["sha256"], 2)
    monkeypatch.setattr(L.J, "load", lambda path=None: record)
    same = L.Local(None, tmp_path / "same", "pinned", tmp_path / "w1")
    assert "matches the recorded build (wlansync RTL x1, WLAN_Sync 8ab2073, 2 files)" in same.recorded
    assert same.label() == "wlansync RTL x1 (the recorded build, generated here)"          # the record's own label
    other = _build(tmp_path / "other", {**files, "wlansync.v": b"module wlansync; wire w; endmodule\n"})
    differs = L.Local(None, other, "pinned", tmp_path / "w2")
    assert "differs from the recorded build" in differs.recorded and "belong to the recorded build" in differs.recorded
    assert differs.label().endswith("(generated here; differs from the recorded wlansync RTL x1)")
    rtl, no_rtl = W.local_rtl(None, other, "pinned", tmp_path / "w3")    # no checkout: the statement still made
    assert rtl is None and no_rtl.startswith("the RTL on this machine could not run: ")
    assert "differs from the recorded build" in no_rtl
    assert L.Local(None, tmp_path / "none", "pinned", tmp_path / "w4").recorded is None     # no RTL: nothing to compare
    monkeypatch.setattr(L.J, "load", lambda path=None: (_ for _ in ()).throw(J.Refused("no record")))
    assert L.Local(None, tmp_path / "same", None, tmp_path / "w5").recorded is None          # no record: the Judge says it
    assert not NEVER.findall(same.recorded + differs.recorded)


@pytest.mark.skipif(not (os.environ.get(J.ENV) and os.environ.get(BUILD_ENV)),
                    reason=f"${J.ENV} or ${BUILD_ENV} not set: no record or no generated RTL to compare")
def test_the_record_names_its_build_by_the_digest_the_page_computes():
    """On a real build: the page's digest has the record's form (64 hex, its file count named), and its verdict is the
    digest's equality with the record's build.rtl, so a visitor's own build is said to match only when it does."""
    L = _local()
    rec = J.load()["build"]
    got, n = L.rtl_digest(L.rtl_dir(os.environ[BUILD_ENV]))
    said = L.against_record(L.rtl_dir(os.environ[BUILD_ENV]), J.load())
    assert ("matches the recorded build" in said) == (got == rec["rtl"]["sha256"] and n == rec["rtl"]["files"])
