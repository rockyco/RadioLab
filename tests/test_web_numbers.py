# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The page formats every number a visitor reads through one formatter (web/plots.js), and a missing or non-finite
number reads as a dash with its reason, never "NaN".

The sweep found "NaN kHz" in a panel when nothing was detected (an estimate absent from the message). The class is
every number the page formats: the static check holds that no other site in web/ calls toFixed/toPrecision; the
behavioural checks run the formatter and the estimates panel in node on an absent estimate.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "web"
BEGIN, END = "// -- the one number formatter", "// -- end of the number formatter"

NODE = shutil.which("node")


def test_every_number_goes_through_the_one_formatter():
    stray = []
    for f in sorted(WEB.glob("*.js")):
        lines = f.read_text().splitlines()
        inside = False
        for i, line in enumerate(lines, 1):
            inside = (inside or BEGIN in line) and END not in line
            if re.search(r"\.to(Fixed|Precision)\(", line) and not inside:
                stray.append(f"{f.name}:{i}")
    assert not stray, f"numbers formatted outside Plots.num/Plots.sig: {stray}"


_RUN = r"""
const vm = require("vm"), fs = require("fs"), path = require("path");
const web = process.argv[1];
const made = [];
const ctx = { console, getComputedStyle: () => ({ getPropertyValue: () => "" }),
  document: { documentElement: { style: { setProperty() {} } }, createElement: () => { const d = { set innerHTML(_) { d.firstChild = {}; d.lastChild = {}; } };
    made.push(d); return d; } } };
vm.createContext(ctx);
for (const f of ["matlab_colors.js", "plots.js"]) vm.runInContext(fs.readFileSync(path.join(web, f), "utf8"), ctx, { filename: f });
const P = vm.runInContext("Plots", ctx);
const out = { num: [P.num(NaN, 2, "kHz"), P.num(undefined, 1, "dB"), P.num(null, 1), P.num(1.234, 2, "kHz"),
                    P.num(NaN, 2, "kHz", "failed at detect"), P.sig(Infinity, 3, "packets/s"), P.sig(12345.6, 4, "kHz")] };
const panel = { replaceChildren: (...k) => { panel.kids = k; } };
P.estimates(panel, { stage_failed: "detect", format: "non-HT" });     // nothing estimated: CFO and SNR absent
out.estimates = panel.kids.map((d) => `${d.firstChild.textContent}: ${d.lastChild.textContent}`);
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_an_absent_number_reads_as_a_dash_with_its_reason():
    got = json.loads(subprocess.run([NODE, "-e", _RUN, str(WEB)], capture_output=True, text=True, timeout=30,
                                    check=True).stdout)
    assert got["num"] == ["—", "—", "—", "1.23 kHz", "— (failed at detect)", "—",
                          "12350 kHz"]
    text = " | ".join(got["estimates"])
    assert not re.search(r"\bNaN\b|\bundefined\b|\bnull\b", text), text
    assert "CFO: — (failed at detect)" in got["estimates"], text


def test_a_failed_stage_reads_by_its_name():
    from radiolab.demos.wifi import estimates
    assert estimates({"stage_failed": "lsig"})["stage_failed"] == "L-SIG"
    assert estimates({"stage_failed": "packet_detect"})["stage_failed"] == "packet_detect" and estimates({})["stage_failed"] is None
