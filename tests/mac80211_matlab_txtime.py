# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Cross-validate timing.ofdm_airtime_us against MATLAB's WLAN Toolbox: the non-HT PPDU duration (wlanNonHTConfig,
transmitTime) for every 20 MHz rate and a set of PSDU lengths, an Ack's 14 octets among them.

Not collected by pytest (no test_ prefix): it needs MATLAB. Run

    python tests/mac80211_matlab_txtime.py [--matlab /opt/MATLAB/R2026a/bin/matlab]

Writes tests/data/mac80211_matlab_txtime.json (MATLAB's durations; tests/test_mac80211.py replays them)."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from radiolab.mac80211 import timing as T  # noqa: E402

FIXTURE = ROOT / "tests" / "data" / "mac80211_matlab_txtime.json"
LENGTHS = (14, 20, 100, 1000, 1500, 4095)
SCRIPT = """cases = jsondecode(fileread('%(IN)s'));
out = zeros(numel(cases), 1);
for k = 1:numel(cases)
    cfg = wlanNonHTConfig('MCS', cases(k).mcs, 'PSDULength', cases(k).length);
    out(k) = transmitTime(cfg) * 1e6;
end
fid = fopen('%(OUT)s', 'w'); fwrite(fid, jsonencode(out)); fclose(fid);
"""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--matlab", default="/opt/MATLAB/R2026a/bin/matlab")
    a = ap.parse_args(argv)
    rates = sorted(T.N_DBPS)
    cases = [{"mcs": m, "rate_mbps": r, "length": n} for m, r in enumerate(rates) for n in LENGTHS]
    with tempfile.TemporaryDirectory(prefix="mac80211_txtime_") as d:
        i, o, m = Path(d) / "in.json", Path(d) / "out.json", Path(d) / "txtime.m"
        i.write_text(json.dumps(cases))
        m.write_text(SCRIPT % {"IN": i, "OUT": o})
        r = subprocess.run([a.matlab, "-batch", f"run('{m}')"], capture_output=True, text=True, timeout=1800)
        if not o.exists():
            raise SystemExit(f"MATLAB could not run: {r.stdout[-2000:]} {r.stderr[-2000:]}")
        us = json.loads(o.read_text())
    for c, t in zip(cases, us if isinstance(us, list) else [us]):
        if abs(t - round(t)) > 1e-6:                 # a PPDU lasts whole microseconds; MATLAB's s x 1e6 is a float
            raise SystemExit(f"MATLAB gives {t} us for {c}: not a whole microsecond")
        c["matlab_us"] = round(t)
    bad = [c for c in cases if c["matlab_us"] != T.ofdm_airtime_us(c["length"], c["rate_mbps"])]
    FIXTURE.parent.mkdir(exist_ok=True)
    FIXTURE.write_text(json.dumps({"source": "MATLAB R2026a WLAN Toolbox wlanNonHTConfig transmitTime "
                                             "(tests/mac80211_matlab_txtime.py)", "cases": cases}, indent=1) + "\n")
    print(json.dumps({"cases": len(cases), "equal": len(cases) - len(bad), "differ": bad[:5]}))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
