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
LTF_AT = 160                    # the long field's first sample, from the packet's first
LTF_SYMBOLS = (192, 256)        # the long field's two symbols, from the packet's first sample (L-LTF at 160, GI 32)
CLEAN_PAIR = 0.25               # a spread under a quarter of the pair's distance reads as two points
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


def extent(*clouds) -> float:
    """The axes' limit that holds every point of ``clouds`` (None: none), in steps of 0.5; never under the core's 1.5."""
    top = max([float(np.max(np.abs(c))) for c in clouds if c is not None and len(c)] or [0.0])
    return max(1.5, float(np.ceil(top * 1.05 / 0.5) * 0.5))


def pair_spread(pts) -> float:
    """How far the tones lie from ONE pair of opposite points (the axis and distance that fit them best), as the RMS
    distance over the pair's distance from the centre: near 0 on two clean points."""
    z = np.asarray(pts, float) @ np.array([1, 1j])
    z = z * np.exp(-0.5j * np.angle(np.mean(z ** 2)))
    d = float(np.mean(np.abs(z.real))) or 1.0
    return float(np.sqrt(np.mean(np.abs(z - np.where(z.real < 0, -d, d)) ** 2)) / d)


def seen(pts) -> str:
    """What the two symbols' tones show, measured on the points drawn, never promised."""
    s = pair_spread(pts)
    if s < CLEAN_PAIR:
        return "both symbols fall on one pair of points"
    return (f"the points spread around one pair of points, {100 * s:.0f} % of its distance from the centre (RMS), "
            "so no clean pair is seen here")


def filter_view(taps, x, y, nfft: int = 256) -> dict:
    """The prefilter's own work: the power spectrum of its input ``x`` and of its output ``y`` (Hann windows of ``nfft``
    samples, half overlapped, averaged; 0 dB = the input's highest bin) and its taps' own response (0 dB = its highest)."""
    w = np.hanning(nfft)

    def psd(z):
        z = np.asarray(z)
        return np.mean([np.abs(np.fft.fftshift(np.fft.fft(z[i: i + nfft] * w))) ** 2
                        for i in range(0, max(1, z.size - nfft + 1), nfft // 2) if z[i: i + nfft].size == nfft], axis=0)

    def db(p, ref):
        return [round(float(v), 2) for v in 10 * np.log10(np.maximum(p / ref, 1e-8))]
    a, b = psd(x), psd(y)
    h = np.abs(np.fft.fftshift(np.fft.fft(np.asarray(taps, float), nfft))) ** 2
    top = float(a.max()) or 1.0
    f = np.fft.fftshift(np.fft.fftfreq(nfft, 1 / FS)) / 1e6
    return {"kind": "lines", "basis": "model", "title": "spectrum before and after the filter, and the filter's response",
            "x_min": float(f[0]), "x_max": float(f[-1]), "x_unit": "MHz", "n": nfft, "step": 1,
            "lines": [{"label": "before the filter", "data": db(a, top)}, {"label": "after the filter", "data": db(b, top)},
                      {"label": f"response of the {len(taps)} taps", "data": db(h, float(h.max()))}],
            "note": "Up: dB; across: frequency from the centre. What the response holds down is what the filter removes "
                    "from this window."}


def turn_deg(cfo_hz: float) -> float:
    return 360.0 * cfo_hz * (LTF_SYMBOLS[1] - LTF_SYMBOLS[0]) / FS


def cfo_words(cfo_hz: float) -> str:
    """What the carrier offset does to the field's tones as the Channel delivers them: nothing without one, else the
    turn between the two symbols and how much of each tone's amplitude one symbol's FFT moves into its neighbour."""
    if not cfo_hz:
        return ("There is no CFO: the second symbol is not turned from the first and no tone leaks into its neighbours; "
                "any spread is the noise's.")
    e, turn = cfo_hz * NFFT / FS, turn_deg(cfo_hz)
    leak = 100 * abs(np.sin(np.pi * e) / (NFFT * np.sin(np.pi * (1 - abs(e)) / NFFT)))
    return (f"The CFO ({cfo_hz / 1e3:g} kHz) turns the second symbol "
            + (f"{turn:.0f}" if abs(turn) >= 10 else f"{turn:.1f}" if abs(turn) >= 0.1 else "less than 0.1")
            + " degrees from the first and leaks "
            + (f"{leak:.0f} %" if leak >= 1 else "less than 1 %") + " of each tone's amplitude into its nearest neighbour.")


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
    drawn = {} if pts is None else {"extent": extent(pts)}
    return tones_msg("sync", n, basis, pts, why if z is None else "the output ends inside the long field",
                       title="L-LTF tones, CFO removed", **drawn,
                       caption=f"The same 52 tones from {who} (from its packet start, its CFO estimate removed), "
                               f"1 = their RMS{'' if pts is None else ': ' + seen(pts)}. The turn left is the "
                               "carrier's phase, which the sync does not remove.")


# -- Code ------------------------------------------------------------------------------------------------------------
MATH = {"source": ("vectors", ("packet",)),
        "channel": ("vectors", ("request_captures", "channel", "quantise")),
        "sync": ("l0", ("prefilter", "find_packet_start", "estimate_coarse_offset", "locate_long_field",
                        "estimate_fine_offset", "_derotate"))}
HLS_TOP = "hls/src/wlansync.cpp"     # the RTL's HLS C++ top function (the generated Verilog is never shown)
STAGE_HLS = {"prefilter": ("prefilter:sync_prefilter",), "detect": ("metric:sync_metric", "detect:sync_detect"),   # sync_FILE.cpp:function
             "estimate": ("estimate:sync_estimate", "dsp:cordic_angle", "dsp:nco_rotate"),
             "output": ("output:sync_output", "dsp:nco_rotate")}
STAGE_CODE = {"prefilter": ("prefilter",), "detect": ("find_packet_start",),       # inside the Sync: each stage's own
              "estimate": ("estimate_coarse_offset", "locate_long_field", "estimate_fine_offset"), "output": ("_derotate",)}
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


def _hls_part(root: Path, file: str, name: str) -> dict | None:
    """One function of the HLS C++ as the file has it: from the comment above it to its closing brace; None when the
    checkout has no such file or function."""
    f = root / file
    lines = f.read_text().splitlines(keepends=True) if f.is_file() else []
    at = next((i for i, ln in enumerate(lines) if re.match(rf"[a-z]\S* {name}\(", ln)), None)
    if at is None:
        return None
    end = next(i for i in range(at, len(lines)) if lines[i].startswith("}")) + 1
    while at and lines[at - 1].startswith("//"):
        at -= 1
    return {"name": name, "file": file, "start": at + 1, "end": end, "code": "".join(lines[at:end])}


def listing(block: str, backend: str, V, l0, root, stage: str | None = None) -> dict | None:
    """The Code of ``block``: Source and Channel the WLAN_Sync checkout's packet and channel functions, Sync its math
    functions (math) or its HLS C++ top (rtl), Judge this profile's judge; a stated absence without a checkout."""
    from . import wlansync_judge as J
    if block == "judge":
        here = Path(__file__).resolve().parents[2]
        return {"title": "Judge: the Python it runs", "parts": [p for p in (_part(getattr(J, n), here)
                                                                           for n in OWN["judge"]) if p]}
    if block not in MATH or (stage is not None and (block != "sync" or stage not in STAGE_CODE)):
        return None
    if V is None:
        return {"title": f"{block}: no code here", "parts": [],
                "absent": "no WLAN_Sync checkout is configured for this page (--wlansync DIR): its code cannot be read"}
    root = Path(root)
    if stage is not None and backend == "rtl":
        parts = [_hls_part(root, f"hls/src/sync_{f}.cpp", name) for f, name in (s.split(":") for s in STAGE_HLS[stage])]
        if all(parts):
            return {"title": f"{stage}: the HLS C++ the RTL is built from",
                    "whose": "the HLS C++ the RTL is built from (read-only)", "parts": parts}
        said = (f"The C++ of the RTL's {stage} stage is not in this WLAN_Sync checkout. "
                "Choose the math backend for this stage's Python.")
        return {"title": f"{stage}: no C++ here", "parts": [], "absent": said, "note": said}
    if block == "sync" and backend == "rtl":
        f = root / HLS_TOP
        if not f.is_file():
            return {"title": "Sync: no HLS C++ here", "parts": [], "absent": f"{HLS_TOP} is not in the checkout"}
        text = f.read_text()
        return {"title": "Sync: the HLS C++ top function the RTL is built from",
                "whose": "the HLS C++ top function the RTL is built from (read-only)", "parts": [
            {"name": "wlansync", "file": HLS_TOP, "start": 1, "end": text.count("\n"), "code": text}]}
    mod = {"vectors": V, "l0": l0}[MATH[block][0]]
    parts = [p for p in (_part(getattr(mod, n), root) for n in (STAGE_CODE[stage] if stage else MATH[block][1]) if hasattr(mod, n)) if p]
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
                                   f"({small / 1e3:g} kHz){'' if small else ': no offset'}"}
    out["large_cfo"] = {"title": "large CFO", "order": 2, "settings": {"channel": {"cfo_hz": edge}},
                        "description": f"the swept grid's edge: {edge / 1e3:g} kHz, the field's symbols "
                                       f"{turn_deg(edge):.0f} degrees apart before the sync removes it"}
    out["low_snr"] = {"title": "low SNR", "order": 3, "settings": {"channel": {"snr_db": snrs[0]}},
                      "description": f"the lowest swept SNR ({snrs[0]:g} dB): the sync may refuse a packet, and the "
                                     "Judge judges what it reports"}
    return out
