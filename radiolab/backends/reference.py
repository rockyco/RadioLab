# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The ``reference`` backend: an open-source receiver the user installs on their own machine, run as a separate process.

The plugin is not part of this repository and is under its own licence (the one its ``--about`` states, e.g.
AGPL-3.0); this module only runs it as a command and reads what it prints. It is found as the command named by
``RADIOLAB_REF_RX`` (split like a shell line; ``none`` turns the backend off, as the hosted services do), else as
``radiolab-ref-rx`` on PATH. The contract:

    radiolab-ref-rx --about                      -> one JSON line {receiver, author, licence, source, commit, ...}
    radiolab-ref-rx DECODE FILE.cfile --rate R   -> JSON lines {start, psdu_hex, fcs_ok, format, mcs}, one per decoded
                                                    packet (start: the sample index in FILE where its L-STF begins),
                                                    then {"done": true, "packets": n, "seconds": s}

FILE is complex64 interleaved. A non-zero exit, a missing ``done`` line or a timeout is a refusal with its reason
(``ReferenceFailed``), never a decode failure of the packets.
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np

NAME = "reference"
BASIS = "reference"
COMMAND = "radiolab-ref-rx"
TIMEOUT_S = 600
_about: dict[tuple, dict] = {}


class ReferenceFailed(RuntimeError):
    pass


def command() -> list[str] | None:
    """The plugin's command, or None where it is not installed (or turned off with RADIOLAB_REF_RX=none)."""
    named = os.environ.get("RADIOLAB_REF_RX")
    if named is not None:
        if named.strip().lower() in ("", "none", "off"):
            return None
        cmd = shlex.split(named)
        return cmd if cmd and shutil.which(cmd[0]) else None
    found = shutil.which(COMMAND)
    return [found] if found else None


def _run(cmd: list[str], args: list[str], timeout: float) -> list[dict]:
    try:
        r = subprocess.run(cmd + args, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ReferenceFailed(f"the reference receiver did not finish in {timeout:.0f} s") from None
    except OSError as e:
        raise ReferenceFailed(f"the reference receiver could not start: {e}") from None
    if r.returncode != 0:
        tail = (r.stderr.strip().splitlines() or ["no message"])[-1]
        raise ReferenceFailed(f"the reference receiver exited {r.returncode}: {tail[:300]}")
    try:
        return [json.loads(line) for line in r.stdout.splitlines() if line.strip()]
    except json.JSONDecodeError as e:
        raise ReferenceFailed(f"the reference receiver printed a line that is not JSON ({e})") from None


def about(cmd: list[str] | None = None) -> dict:
    """What the plugin says it is: receiver, author, licence, source URL and commit (cached per command)."""
    cmd = cmd or command()
    if cmd is None:
        raise ReferenceFailed("no reference receiver is installed here")
    key = tuple(cmd)
    if key not in _about:
        lines = _run(cmd, ["--about"], 60)
        if not lines or not {"receiver", "licence", "source"} <= set(lines[0]):
            raise ReferenceFailed("the reference receiver's --about names no receiver, licence and source")
        _about[key] = lines[0]
    return _about[key]


def label(info: dict) -> str:
    """The page's one-line statement of the plugin's source and licence."""
    who = f" ({info['author']})" if info.get("author") else ""
    commit = f" @ {str(info['commit'])[:12]}" if info.get("commit") else ""
    return (f"open-source reference receiver: {info['receiver']}{who}, {info['licence']}, {info['source']}{commit}; "
            f"installed on this machine, run as a separate process, not part of this repository")


def decode(x: np.ndarray, rate_hz: float, cmd: list[str] | None = None, timeout: float = TIMEOUT_S) -> dict:
    """Run the plugin over the complex stream ``x``: {"packets": [{start, psdu, fcs_ok, format, mcs}], "seconds"}."""
    cmd = cmd or command()
    if cmd is None:
        raise ReferenceFailed("no reference receiver is installed here")
    with tempfile.TemporaryDirectory(prefix="radiolab-ref-") as d:
        path = Path(d) / "stream.cfile"
        np.asarray(x, np.complex64).tofile(path)
        t0 = time.perf_counter()
        lines = _run(cmd, ["DECODE", str(path), "--rate", repr(float(rate_hz))], timeout)
        wall = time.perf_counter() - t0
    if not lines or not lines[-1].get("done"):
        raise ReferenceFailed("the reference receiver ended without its done line")
    packets = []
    for p in lines[:-1]:
        try:
            packets.append({"start": None if p.get("start") is None else int(p["start"]),
                            "psdu": bytes.fromhex(p["psdu_hex"]), "fcs_ok": p.get("fcs_ok"),
                            "format": p.get("format"), "mcs": p.get("mcs")})
        except (KeyError, ValueError, TypeError) as e:
            raise ReferenceFailed(f"the reference receiver printed a packet line out of contract ({e})") from None
    return {"packets": packets, "seconds": wall}


def assign(packets: list[dict], spans: list[tuple[int, int, int]]) -> dict[int, dict]:
    """{packet index: the decoded packet} by position: a decoded packet belongs to the span [start, start + count)
    that holds its start; a second one in the same span (a false detection) or one outside every span is dropped,
    and so is one without a start."""
    out: dict[int, dict] = {}
    for p in packets:
        s = p["start"]
        if s is None:
            continue
        for index, start, count in spans:
            if start <= s < start + count:
                out.setdefault(index, p)
                break
    return out
