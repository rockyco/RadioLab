# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The desktop application's entry point: loopback, a free port, the page served, stopped by a signal."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import urllib.request
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def test_serves_on_loopback_at_a_free_port_and_stops_on_a_signal(tmp_path):
    env = {**os.environ, "RADIOLAB_REF_RX": "none", "HOME": str(tmp_path)}
    p = subprocess.Popen([sys.executable, "-m", "radiolab.desktop", "--no-browser", "--data", str(tmp_path)],
                         cwd=REPO, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        info = json.loads(p.stdout.readline())
        assert info["url"].startswith("http://127.0.0.1:") and not info["url"].endswith(":0/")
        assert info["gallery"] is False and info["board"] is False   # an empty data directory: neither
        with urllib.request.urlopen(info["url"], timeout=30) as r:
            assert r.status == 200 and b"<html" in r.read().lower()
        p.send_signal(signal.SIGTERM)
        assert p.wait(timeout=30) == 0
    finally:
        if p.poll() is None:
            p.kill()


def test_a_bad_chain_stops_with_one_line_and_no_traceback(tmp_path):
    """--chain names a missing file, bad JSON or a chain with faults: one line on stderr, exit 2, nothing served."""
    bad_json, no_chain = tmp_path / "bad.json", tmp_path / "list.json"
    bad_json.write_text("{")
    no_chain.write_text("[]")
    env = {**os.environ, "RADIOLAB_REF_RX": "none", "HOME": str(tmp_path)}
    for path, says in ((tmp_path / "missing.json", "no such file"), (bad_json, "not JSON"),
                       (no_chain, "a chain is a JSON object")):
        r = subprocess.run([sys.executable, "-m", "radiolab.desktop", "--no-browser", "--data", str(tmp_path),
                            "--chain", str(path)], cwd=REPO, env=env, capture_output=True, text=True, timeout=60)
        assert r.returncode == 2 and not r.stdout, (path, r)
        assert "Traceback" not in r.stderr and f"--chain: {path}: {says}" in r.stderr, r.stderr


@pytest.mark.skipif(not (REPO / "data/rtl_gallery.json").is_file(), reason="the recorded data is in the published repository only")
def test_the_recorded_rtl_and_board_runs_are_offered(tmp_path):
    p = subprocess.Popen([sys.executable, "-m", "radiolab.desktop", "--data", "data", "--no-browser"], cwd=REPO,
                         env={**os.environ, "RADIOLAB_REF_RX": "none", "HOME": str(tmp_path)}, stdout=subprocess.PIPE, text=True)
    try:
        info = json.loads(p.stdout.readline())
        assert info["gallery"] is True and info["board"] is True
    finally:
        p.kill()
        p.wait(30)
