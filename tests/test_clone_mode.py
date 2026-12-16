# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""A clone of this repository, without AlgoSilicon's receiver model: the Wi-Fi demo runs and says where the receiver is.

Each test runs the demo in a child process with ``RADIOLAB_PRIVATE`` naming an empty directory, so it is a clone
whether or not the model is installed on this host. The TX and channel and their views are live; the RX and the
compare carry ``wifi_stages.NOTE`` instead of views, every packet is ``NO_RX`` (never a decode failure), and the RX
stage knobs are absent.
"""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from radiolab.demos.wifi import NO_RX
from radiolab.demos.wifi_stages import NOTE
from radiolab.views import protocol

from test_ws import _handshake, _read_frame  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
TX_CHANNEL = {("tx", "envelope"), ("tx", "spectrum"), ("tx", "bytes"), ("channel", "spectrum"),
              ("channel", "waterfall"), ("channel", "persistence")}


def _env(tmp_path):
    # RADIOLAB_RX=none: no receiver at all (a clone otherwise decodes with the open textbook receiver)
    return {**os.environ, "RADIOLAB_PRIVATE": str(tmp_path / "no-model"), "RADIOLAB_RX": "none", "PYTHONPATH": str(REPO)}


def test_the_demo_runs_and_marks_every_packet_rx_not_available(tmp_path):
    report = tmp_path / "throughput.json"
    r = subprocess.run([sys.executable, "-m", "radiolab.demos.wifi", "--packets", "3", "--report", str(report),
                        "--cache", str(tmp_path / "cache")], cwd=REPO, env=_env(tmp_path), capture_output=True,
                       text=True, timeout=300)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.splitlines()[-1])
    assert out["status"] == {NO_RX: 3} and out["throughput"] is None and not report.exists()  # no receiver timed
    assert NOTE in r.stderr


def _first_run(s, secs=60.0):
    """The stream's messages up to the looping run's next session header (or the stream going quiet)."""
    out, t0 = [], time.monotonic()
    s.settimeout(5.0)
    try:
        while time.monotonic() - t0 < secs:
            op, data = _read_frame(s)
            if op == 8:
                break
            if op == 9:          # a public stream's ping: no message
                continue
            h, body = protocol.decode(data)
            if h["view"] == "session" and out:
                break
            out.append((h, body))
    except socket.timeout:
        pass
    return out


def test_the_view_server_streams_tx_and_channel_and_the_rx_note(tmp_path):
    p = subprocess.Popen([sys.executable, "-m", "radiolab.demos.wifi", "--serve", "--port", "0", "--packets", "3",
                          "--report", str(tmp_path / "throughput.json"), "--cache", str(tmp_path / "cache")],
                         cwd=REPO, env=_env(tmp_path), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        url, t0 = None, time.monotonic()
        while url is None and time.monotonic() - t0 < 120:
            line = p.stdout.readline()
            assert line, p.stderr.read()
            if line.startswith("radiolab views: "):
                url = line.split(": ", 1)[1].strip()
        with urllib.request.urlopen(url, timeout=10) as page:
            assert page.status == 200
        with urllib.request.urlopen(url + "api/rx/view?packet=0&stage=detect", timeout=30) as r:
            views = json.loads(r.read())["views"]
        assert [(v["kind"], v["text"]) for v in views] == [("note", NOTE)]
        host, port = url.split("//")[1].rstrip("/").split(":")
        with socket.create_connection((host, int(port)), timeout=10) as s:
            _handshake(s, "/ws?rate=1000&backend=math")
            msgs = _first_run(s)
    finally:
        p.kill()
        p.wait(10)
    head = msgs[0][0]
    assert head["view"] == "session"
    blocks = {b["name"]: b for b in head["graph"]["blocks"]}
    assert blocks["tx"]["views"] and blocks["channel"]["views"] and "note" not in blocks["tx"]
    for name in ("rx", "compare"):
        assert blocks[name]["note"] == NOTE and blocks[name]["mini"] == blocks[name]["views"][0]
    assert [k["name"] for k in blocks["rx"]["knobs"]] == ["backend"]          # no stage knobs without the model
    # the math run timed the TX and channel only: no compute speed is claimed for a receiver that did not run
    assert head["backends"]["math"]["packets_per_s"] is None and head["throughput"]["packets_per_s"] is None
    seen = {(h.get("block"), h["view"]) for h, _ in msgs[1:]}
    assert TX_CHANNEL <= seen
    assert {(b, v) for b, v in seen if b in ("rx", "compare")} == {("rx", "envelope"), ("compare", "bytes")}
