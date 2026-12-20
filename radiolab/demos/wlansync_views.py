# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The wlansync profile's own views, code listings and presets (beside ``wlansync``, which runs the profile).

    tones(z, at)                  the long training field's 52 tones from ``at`` (two 64-sample FFTs), unit RMS
    turn_deg(cfo_hz)              the turn a carrier offset gives between the field's two symbols, in degrees
    listing(block, backend, V, l0, root)   a block's Code: the functions it runs, read at run time with file and lines
    setting_presets(record, defaults)      the named settings sets, every value read from the sweep record
"""
from __future__ import annotations

import inspect
import re
from pathlib import Path

import numpy as np

FS = 20e6
NFFT = 64
LTF_SYMBOLS = (192, 256)        # the long field's two symbols, from the packet's first sample (L-LTF at 160, GI 32)
USED = [k for k in range(-26, 27) if k]          # its 52 tones (IEEE 802.11-2020, 17.3.3)
NEVER = re.compile(r"bit[- ]?exact|fixed[- ]?point|stream\s+model", re.I)    # what a listing never shows


def tones(z, at: int) -> np.ndarray | None:
    """(52 x 2, 2) float32 I/Q of the long field's tones (each symbol's FFT at the used tones), 1 = their RMS; None
    when the samples end before the field does."""
    z = np.asarray(z)
    if at is None or at < 0 or at + LTF_SYMBOLS[-1] + NFFT > z.size:
        return None
    bins = np.concatenate([np.fft.fft(z[at + s: at + s + NFFT])[np.array(USED) % NFFT] for s in LTF_SYMBOLS])
    rms = np.sqrt(np.mean(np.abs(bins) ** 2)) or 1.0
    bins = bins / rms
    return np.ascontiguousarray(np.stack([bins.real, bins.imag], axis=1), dtype=np.float32)


def turn_deg(cfo_hz: float) -> float:
    return 360.0 * cfo_hz * (LTF_SYMBOLS[1] - LTF_SYMBOLS[0]) / FS


def tones_msg(block: str, n: int, basis: str, pts, absent: str, **words):
    """The long field's tones as a constellation's points (or why there are none)."""
    h = {"block": block, "packet": n, "basis": basis, "t": n, **words}
    if pts is None:
        return ("constellation", {**h, "withheld": absent, "absent": True}, None)
    return ("constellation", {**h, "dtype": "f32", "shape": list(pts.shape), "symbols": int(pts.shape[0])},
            pts.tobytes())

def sync_tones(n: int, t: dict, cap: dict, rtl):
    """The Sync's own work on the long field: its tones from the Sync's output (the model's, or the RTL's)."""
    if rtl is None:
        z, who, basis = t.get("out"), "the Sync's output", "model"
        why = f"refused: {t['refused']}"
    else:
        row = cap.get("rtl") or {}
        z = np.array([complex(i, q) for i, q in row["samples_rtl"]]) if row.get("samples_rtl") else None
        who, basis = "the RTL's output", "RTL"
        why = rtl.get("plain") or "the RTL found no packet"
    pts = None if z is None else tones(z, 0)
    return tones_msg("sync", n, basis, pts, why if z is None else "the output ends inside the long field",
                       title="L-LTF tones, CFO removed",
                       caption=f"The same 52 tones from {who} (from its packet start, its CFO estimate removed), "
                               "1 = their RMS: both symbols fall on one pair of points. The turn left is the "
                               "carrier's phase, which the sync does not remove.")


# -- Code ------------------------------------------------------------------------------------------------------------
MATH = {"source": ("vectors", ("packet",)),
        "channel": ("vectors", ("request_captures", "channel", "quantise")),
        "sync": ("l0", ("prefilter", "find_packet_start", "estimate_coarse_offset", "locate_long_field",
                        "estimate_fine_offset", "_derotate"))}
HLS_TOP = "hls/src/wlansync.cpp"     # the RTL's HLS C++ top function (the generated Verilog is never shown)
OWN = {"judge": ("judge_math", "judge_rtl")}


def _part(fn, root: Path) -> dict | None:
    lines, start = inspect.getsourcelines(fn)
    code = "".join(lines)
    if NEVER.search(code):
        return None
    f = Path(inspect.getsourcefile(fn)).resolve()
    try:
        rel = str(f.relative_to(root.resolve()))
    except ValueError:
        rel = f.name
    return {"name": fn.__name__, "file": rel, "start": start, "end": start + len(lines) - 1, "code": code}


def listing(block: str, backend: str, V, l0, root) -> dict | None:
    """The Code of ``block``: Source and Channel the WLAN_Sync checkout's packet and channel functions, Sync its math
    functions (math) or its HLS C++ top (rtl), Judge this profile's judge; a stated absence without a checkout."""
    from . import wlansync_judge as J
    if block == "judge":
        here = Path(__file__).resolve().parents[2]
        return {"title": "Judge: the Python it runs", "parts": [p for p in (_part(getattr(J, n), here)
                                                                           for n in OWN["judge"]) if p]}
    if block not in MATH:
        return None
    if V is None:
        return {"title": f"{block}: no code here", "parts": [],
                "absent": "no WLAN_Sync checkout is configured for this page (--wlansync DIR): its code cannot be read"}
    root = Path(root)
    if block == "sync" and backend == "rtl":
        f = root / HLS_TOP
        if not f.is_file():
            return {"title": "Sync: no HLS C++ here", "parts": [], "absent": f"{HLS_TOP} is not in the checkout"}
        text = f.read_text()
        return {"title": "Sync: the HLS C++ top function the RTL is built from", "parts": [
            {"name": "wlansync", "file": HLS_TOP, "start": 1, "end": text.count("\n"), "code": text}]}
    mod = {"vectors": V, "l0": l0}[MATH[block][0]]
    parts = [p for p in (_part(getattr(mod, n), root) for n in MATH[block][1] if hasattr(mod, n)) if p]
    return {"title": f"{block.capitalize()}: the WLAN_Sync Python it runs", "parts": parts}


# -- presets ---------------------------------------------------------------------------------------------------------
def setting_presets(record: dict | None, defaults: dict) -> dict[str, dict]:
    """{name: {title, description, settings, order}}: every SNR and CFO one the sweep record swept (its buckets with
    points, its CFO grid), so each preset runs inside the offered grid; no record, only the two that need none."""
    out = {"default": {"title": "default", "order": 0, "settings": {},
                       "description": "the page's start: "
                                      f"{defaults['channel']['snr_db']:g} dB, {defaults['channel']['cfo_hz'] / 1e3:g} kHz"},
           "no_packet": {"title": "no packet", "order": 4, "settings": {"source": {"packet": False}},
                         "description": "noise alone: the sync must find nothing"}}
    if record is None:
        return out
    snrs = sorted(float(k) for k, b in record["buckets"].items() if b["points"])
    cfos = sorted(float(c) for c in record["grid"]["cfo_hz"])
    small = min(cfos, key=lambda c: (abs(c), -c))
    edge = max(cfos, key=lambda c: (abs(c), c))
    out["clean"] = {"title": "clean", "order": 1, "settings": {"channel": {"snr_db": snrs[-1], "cfo_hz": small}},
                    "description": f"the highest swept SNR ({snrs[-1]:g} dB) and the smallest swept CFO "
                                   f"({small / 1e3:g} kHz)"}
    out["large_cfo"] = {"title": "large CFO", "order": 2, "settings": {"channel": {"cfo_hz": edge}},
                        "description": f"the swept grid's edge: {edge / 1e3:g} kHz, the field's symbols "
                                       f"{turn_deg(edge):.0f} degrees apart before the sync removes it"}
    out["low_snr"] = {"title": "low SNR", "order": 3, "settings": {"channel": {"snr_db": snrs[0]}},
                      "description": f"the lowest swept SNR ({snrs[0]:g} dB): the sync may refuse a packet, and the "
                                     "Judge judges what it reports"}
    return out
