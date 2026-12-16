# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The measured throughput report (reports/throughput.json): one entry per backend, each from a run record.

The math entry sits at the top level (the file's original shape); other backends' entries (e.g. "rtl", written by
demos/wifi_rtl.py) are kept under their own key, so a math run never drops them."""
from __future__ import annotations

import datetime
import json
import platform
from pathlib import Path

import numpy as np

REPORT = Path(__file__).resolve().parents[2] / "reports" / "throughput.json"


def _cpu() -> str:
    try:
        lines = Path("/proc/cpuinfo").read_text().splitlines()
        return next(ln.split(":", 1)[1].strip() for ln in lines if ln.startswith("model name"))
    except (OSError, StopIteration):
        return platform.processor() or platform.uname().machine


def write_throughput(rec: dict, path: Path = REPORT) -> Path:
    """The run record's measured throughput, with the host it was measured on; other backends' entries kept."""
    u = platform.uname()
    out = {"backend": rec["backends"]["rx"], "packets": rec["packets"], "wall_s": rec["wall_s"],
           "packets_per_s": rec["packets_per_s"],
           "host": {"processor": _cpu(), "system": f"{u.system} {u.release}", "machine": u.machine},
           "python": platform.python_version(), "numpy": np.__version__,
           "date": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}
    path = Path(path)
    try:
        old = json.loads(path.read_text())
    except (OSError, ValueError):
        old = {}
    out.update({k: v for k, v in old.items() if k not in out and isinstance(v, dict) and "backend" in v})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=1) + "\n")
    return path
