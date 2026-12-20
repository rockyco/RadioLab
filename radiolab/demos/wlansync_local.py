# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The rtl backend of the Wi-Fi sync demo on this machine: WLAN_Sync's generated RTL in Verilator, no gateway, no lease.

WLAN_Sync (github.com/rockyco/WLAN_Sync) is open source and gives the RTL route itself: ``python -m
wlansync_tutorial.hls --out DIR`` (Vitis HLS writes the Verilog under ``DIR/hls/syn/verilog``) and its ``rtl`` module
(Verilator 5 on the checkout's ``tb/tb_wlansync.sv``; ``run`` builds and simulates, ``decode`` reads the estimates
back). ``Local`` is a callable with the result contract of ``wlansync_rtl.Client``: the request's words from the
checkout (``vectors.request_captures``), written as the vectors ``rtl.run`` reads, the RTL run on them, the model's
rows beside them on the same words, the rows checked by ``wlansync_rtl.check``, every verdict and tolerance by the one
judge (``wlansync_judge``) from the same ``--record``. Only RadioLab code and the checkout's public package are used.

What cannot run is a stated absence (``state`` and ``plain``), never an exception: no checkout, no Verilator on PATH,
no generated RTL in the build directory. Nothing expires: there is no invitation and no lease.

The record's tolerances were measured on one build, named in the record by ``build.rtl`` (its file count and a
digest); a visitor's own HLS run may write other Verilog. ``rtl_digest`` computes that digest of a build directory in
the record's form and ``Local.recorded`` says on the page whether the RTL generated here matches the recorded build
(the tolerances were measured on it) or differs from it (the tolerances belong to the recorded build).

The Verilator build is kept per (RTL set, testbench, words): the first run of a capture count builds it, every later
run writes the new stimulus and runs the kept simulator alone.

    rtl = Local(checkout, build_dir, record); rtl.state -> "active" or a code; rtl(request) -> dict
"""
from __future__ import annotations

import hashlib
import importlib
import json
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

from . import wlansync_judge as J
from . import wlansync_model as M
from . import wlansync_rtl as R

WORDS = "the RTL generated on this machine from WLAN_Sync's HLS C++"     # what ran, in words
TIMED = "the RTL simulation on this machine (Verilator), build included on a capture count's first run"
WHO = "the RTL"
RTL_UNDER = Path("hls", "syn", "verilog")      # where ``wlansync_tutorial.hls --out DIR`` puts the Verilog (its docstring)
FULL_SCALE = float(-np.iinfo(np.int16).min)   # the input words' full scale: the model's output over it is the RTL's unit
SIM_TIMEOUT_S = 600
ABSENT = {"no checkout": "the WLAN_Sync checkout is not configured or holds no RTL route (wlansync_tutorial.rtl)",
          "no verilator": "Verilator is not installed on this machine (no verilator on PATH)",
          "no generated rtl": "no RTL has been generated in the build directory (run python -m "
                              "wlansync_tutorial.hls --out DIR, then serve with --rtl-build DIR)",
          "build failed": "the Verilator build of the generated RTL failed on this machine",
          "simulation failed": "the RTL simulation failed on this machine"}


def plain(state: str) -> str:
    return ABSENT.get(state) or R.plain(state)


def rtl_dir(build: str | Path) -> Path:
    """The Verilog of a build directory as ``wlansync_tutorial.hls --out`` writes it."""
    return Path(build).expanduser().resolve() / RTL_UNDER


def rtl_digest(rtl: Path) -> tuple[str, int]:
    """(sha256, file count) of a Verilog directory in the form the sweep record names its build (``build.rtl``): sha256
    over one line per file, in name order, ``"<name> <sha256 of the file's bytes>\n"``."""
    files = sorted(p for p in Path(rtl).iterdir() if p.is_file())
    lines = "".join(f"{p.name} {hashlib.sha256(p.read_bytes()).hexdigest()}\n" for p in files)
    return hashlib.sha256(lines.encode()).hexdigest(), len(files)


def against_record(rtl: Path | None, record: dict | None) -> str | None:
    """The page's sentence on whether the RTL in ``rtl`` is the build the record's tolerances were measured on; None
    when there is no record (the Judge says so) or no generated RTL to compare."""
    want = ((record or {}).get("build") or {}).get("rtl") or {}
    if not want.get("sha256") or rtl is None or not Path(rtl).is_dir() or not any(Path(rtl).iterdir()):
        return None
    got, n = rtl_digest(rtl)
    commit = str(record["build"].get("wlansync_commit") or "")[:7]
    named = record["build"].get("rtl_label_public")
    recorded = f"the recorded build ({named + ', ' if named else ''}WLAN_Sync {commit}, {want.get('files')} files)"
    if (got, n) == (want["sha256"], want.get("files", n)):
        return f"The RTL generated here matches {recorded}: the Judge's limits were measured on this RTL."
    return (f"The RTL generated here ({n} files) differs from {recorded}: the Judge's limits belong to the recorded "
            "build, and were not measured on this RTL.")


def _int16(z: np.ndarray, frac: int) -> list[list[int]]:
    """The first SHOWN samples as the RTL's own output words: 16-bit I and Q with ``frac`` fractional bits."""
    s = 2.0 ** frac
    return [[int(np.clip(round(v.real * s), -32768, 32767)), int(np.clip(round(v.imag * s), -32768, 32767))]
            for v in z[:R.SHOWN]]


def _err_db(a: np.ndarray, m: np.ndarray) -> float:
    return float(10 * np.log10(np.mean(np.abs(a - m) ** 2) / np.mean(np.abs(m) ** 2)))


class Local:
    """(request) -> {state, plain, rows, input_sha256, passed, tolerance, tolerance_source, rtl_label_public, wall_s}."""

    words, timed, who = WORDS, TIMED, WHO

    def __init__(self, wlansync, build, record=None, work: str | Path | None = None) -> None:
        self.rtl = rtl_dir(build) if build else None
        self.work = Path(work) if work else Path(tempfile.mkdtemp(prefix="radiolab-wlansync-rtl-"))
        self.lock, self.built = threading.Lock(), {}
        try:
            self.V, self.l0 = M.find(wlansync)
            self.R = importlib.import_module(f"{M.PACKAGE}.rtl")
        except (M.Missing, ImportError):
            self.V = self.l0 = self.R = None
        try:
            self.record = J.load(record)
        except J.Refused:
            self.record = None
        self.recorded = against_record(self.rtl, self.record)
        self.state = self.activate()

    def activate(self) -> str:
        """"active", or why the RTL cannot run here (checked again on every run: a later install is taken up)."""
        if self.R is None or not hasattr(self.R, "run") or not hasattr(self.R, "decode"):
            return "no checkout"
        if shutil.which("verilator") is None:
            return "no verilator"
        if self.rtl is None or not (self.rtl / "wlansync.v").is_file():
            return "no generated rtl"
        return "active"

    def label(self) -> str:
        """The build that ran: the record's own label when the RTL here is the recorded build (its build.rtl digest),
        else this build's digest in the record's form, said to differ from the recorded one."""
        got, n = rtl_digest(self.rtl)
        b = (self.record or {}).get("build") or {}
        if b.get("rtl_label_public") and (got, n) == ((b.get("rtl") or {}).get("sha256"), (b.get("rtl") or {}).get("files")):
            return f"{b['rtl_label_public']} (the recorded build, generated here)"
        differs = f"; differs from the recorded {b['rtl_label_public']}" if b.get("rtl_label_public") else ""
        return f"WLAN_Sync RTL {got[:12]} (generated here{differs})"

    def _key(self, n_words: int) -> str:
        h = hashlib.sha256(str(n_words).encode())
        for p in sorted(self.rtl.glob("*")) + [Path(self.R.TB), Path(self.R.TB_MAIN)]:
            if p.is_file():
                h.update(p.name.encode() + b"\0" + p.read_bytes())
        return h.hexdigest()[:16]

    def _simulate(self, caps: list[dict]) -> list[dict]:
        """The RTL on ``caps``: the kept build when there is one, else ``rtl.run`` (build, then simulate)."""
        n_words = sum(len(c["words"]) for c in caps)
        key = self._key(n_words)
        job = self.work / key
        stim = self.V.stim_hex(caps)
        sim = job / "obj" / "sim"
        if key in self.built and sim.is_file():
            (job / "stim.hex").write_text(stim)
            subprocess.run([str(sim)], check=True, cwd=job, capture_output=True, timeout=SIM_TIMEOUT_S)
            return self.R.decode((job / "out.log").read_text(), [len(c["words"]) for c in caps])
        vec = job / "vectors"
        vec.mkdir(parents=True, exist_ok=True)
        (vec / "captures.json").write_text(json.dumps(caps))
        (vec / "stim.hex").write_text(stim)
        got = self.R.run(vec, job, self.rtl)
        self.built[key] = True
        return got

    def __call__(self, req: dict) -> dict:
        empty = {"rows": [], "input_sha256": None, "passed": None, "tolerance": None, "tolerance_source": None,
                 "rtl_label_public": None, "wall_s": 0.0}
        self.state = self.activate()
        if self.state != "active":
            return {**empty, "state": self.state, "plain": plain(self.state)}
        caps = self.V.request_captures(req)
        h = hashlib.sha256()
        for c in caps:
            h.update(np.asarray(c["words"], dtype="<u4").tobytes())
        t0 = time.monotonic()
        with self.lock:
            try:
                got = self._simulate(caps)
            except RuntimeError:
                state = "build failed"
            except (subprocess.SubprocessError, OSError, ValueError):
                state = "simulation failed"
            else:
                state = "ok"
        wall = round(time.monotonic() - t0, 3)
        if state != "ok" or len(got) != len(caps):
            state = state if state != "ok" else "simulation failed"
            return {**empty, "state": state, "plain": plain(state), "wall_s": wall}
        tol = J.tolerance(self.record, float(req["snr_db"]), float(req["cfo_hz"])) if self.record else None
        rows = [self._row(j, c, r, req) for j, (c, r) in enumerate(zip(caps, got))]
        verdicts = {r["verdict_rtl"] for r in rows}
        result = {"rows": rows, "input_sha256": h.hexdigest(),
                  "passed": None if "not_judged" in verdicts else verdicts == {"pass"}, "tolerance": tol,
                  "tolerance_source": ({"sha256": J.SHA256, "date": self.record.get("date")} if self.record else None),
                  "rtl_label_public": self.label()}
        wrong = R.check(result, len(caps))
        if wrong:
            return {**empty, "state": "refused: unexpected result", "plain": f"the local RTL's result was not drawn: "
                    f"{wrong}", "wall_s": wall}
        return {**result, "state": "ok", "plain": None, "wall_s": wall}

    def _row(self, j: int, c: dict, r: dict, req: dict) -> dict:
        """One capture: the RTL's decoded estimates beside the model's on the same words, judged by the one judge."""
        snr, cfo = float(req["snr_db"]), float(req["cfo_hz"])
        t = M.taps(self.l0, self.V.iq_of(c["words"]))
        delay = (len(self.l0.TAPS) - 1) // 2
        truth = {"start": c["start"], "packet": None if c["start"] is None else c["start"] + delay,
                 "cfo_hz": c["cfo_hz"], "complete": c["complete"]}
        ok_rtl, ok_model = r["status"] == 0, t["refused"] is None
        row = {"index": j, "status": r["status"], "status_text": r["status_text"],
               "model_status": J.model_code(self.record, t["refused"]),
               "model_status_text": t["refused"] or "ok", "start_true": c["start"], "packet_true": truth["packet"],
               "has_packet": c["start"] is not None, "complete": c["complete"],
               "packet_rtl": r["packet"], "packet_model": t.get("packet") if ok_model else None,
               "cfo_true_hz": c["cfo_hz"], "cfo_rtl_hz": r["cfo_hz"] if ok_rtl else None,
               "coarse_cfo_rtl_hz": r["coarse_cfo_hz"] if ok_rtl else None,
               "cfo_model_hz": t["fine_hz"] if ok_model else None, "delay_clocks": r.get("delay_clocks"),
               "err_db": None, "err_db_whole": None, "samples_rtl": None, "samples_model": None,
               "expected_status": J.expected_code(self.record, c["start"]) if self.record else None}
        if ok_rtl and ok_model:
            a, m = np.asarray(r["out"]), np.asarray(t["out"]) / FULL_SCALE
            n = min(a.size, m.size)
            # the arithmetic's error: the model turned by the RTL's own CFO estimate (the CFO row judges the estimate)
            mr = m[:n] * np.exp(-2j * np.pi * (r["cfo_hz"] - t["fine_hz"]) * np.arange(n) / self.R.FS)
            row["err_db"], row["err_db_whole"] = _err_db(a[:n], mr), _err_db(a[:n], m[:n])
            if n >= R.SHOWN:
                row["samples_rtl"], row["samples_model"] = _int16(a, self.R.OUT_FRAC), _int16(m, self.R.OUT_FRAC)
        row["verdict_rtl"] = J.judge_rtl(self.record, snr, cfo, row, c["start"])["verdict"]
        row["verdict_math"] = J.judge_math(self.record, snr, cfo, truth, t)["verdict"]
        return row
