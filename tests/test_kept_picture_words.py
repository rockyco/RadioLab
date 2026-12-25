# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The caption of a picture kept from an earlier run says how much of it had arrived (a visitor's finding, 25 Dec 2026): a
picture drawn with grey gaps was called "the last that arrived whole"."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
RUN = r"""
const vm = require("vm"), fs = require("fs");
const ctx = { console, Plots: { keep: (f) => f }, Words: { say: (s) => s } }; vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[1] + "/media.js", "utf8"), ctx);
const at = (run, fragments) => ({ frame: 0, run, frames: 1, fragments, drawable: true, _bmp: null, say: "" });
const now = at(3, ["lost", "lost", "lost"]), cap = (shown) => { now._shown = shown; return vm.runInContext("Media", ctx).caption(now); };
console.log(JSON.stringify([cap(at(2, ["ok", "lost", "ok"])), cap(at(1, ["ok", "ok", "ok"]))]));
"""


@pytest.mark.skipif(NODE is None, reason="no node here")
def test_a_kept_picture_with_gaps_is_not_called_whole():
    out = subprocess.run([NODE, "-e", RUN, str(ROOT / "web")], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-800:]
    gaps, whole = json.loads(out.stdout)
    assert "whole" not in gaps and "run 2, the last that could be drawn, with 2 of its 3 fragments" in gaps
    assert "run 1, the last that arrived whole" in whole
