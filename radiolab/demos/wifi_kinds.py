# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""How each view of an RX stage is drawn: the model taps by kind, the RTL trace ports as plots or timelines.

``model_views(tap, value)`` turns one rx_public tap into view dicts (``kind``: series, iq, bins, subcarriers,
constellation, histogram, bits, table), every one with basis ``model``. A view shows the tap's own values; long
series are shown every k-th value and say so. ``rtl_views(stage_trace)`` turns one stage of a gateway trace
into ``data`` (qualified samples, hex decoded by width as two's complement: raw integers, since the trace documents
no I/Q packing; a 1-bit port is a ``bits`` strip, unsigned) and ``strobe`` (logic-analyser runs) views with basis ``RTL``.
"""
from __future__ import annotations

import numpy as np

from ..flow import words as W

MAX_POINTS, MAX_BITS, MAX_CONST, BINS = 2048, 4096, 4000, 41
KINDS = {
    "detect.autocorr": ("series", "|C(n)|: lag-16 autocorrelation, window 48"),
    "detect.power": ("series", "P(n): window power"),
    "cfo.coarse_derotated": ("iq", "the received signal derotated by the coarse CFO"),
    "cfo.data_derotated": ("iq", "derotated by coarse + fine CFO (the FFT's input)"),
    "ofdm.lltf_tones": ("bins", "L-LTF active tones, |X| dB per symbol"),
    "ofdm.data_tones": ("bins", "data symbols' active tones, |X| dB per symbol"),
    "chest.lltf": ("subcarriers", "L-LTF channel estimate"),
    "chest.htltf": ("subcarriers", "HT/VHT-LTF channel estimate"),
    "eq/pilot.pilot_phase": ("series", "common phase per data symbol, rad"),
    "eq/pilot.pilot_polarity": ("bits", "pilot polarity (+1 shown 0, -1 shown 1)"),
    "eq/pilot.eq_data": ("constellation", "equalised data tones, all symbols"),
    "demap.llr": ("histogram", "LLRs before deinterleaving"),
    "deinterleave.llr": ("histogram", "deinterleaved LLRs"),
    "bcc.depunctured": ("histogram", "depunctured soft values (erasures 0)"),
    "ldpc.codewords": ("histogram", "recovered LDPC codeword LLRs"),
    "bcc.sig_bits": ("bits", "decoded SIG field bits"),
    "bcc.data_bits": ("bits", "Viterbi-decoded data bits"),
    "ldpc.data_bits": ("bits", "LDPC-decoded data bits"),
    "descramble.bits": ("bits", "descrambled bits"),
    "output.psdu": ("bits", "PSDU bits (LSB first)"),
}

# the labels of the table taps' keys and the words of their values, as a visitor reads them (radiolab.flow.words)
LABELS = {"detect_offset": "detected at sample", "timing_offset": "timing offset (samples)", "coarse_hz": "coarse CFO (Hz)",
          "fine_hz": "fine CFO (Hz)", "noise_var": "noise variance", "status": "decoder status",
          "sig_crc_ok": "SIG CRC", "sigb_crc_ok": "SIG-B CRC", "format": "format", "lsig": "L-SIG", "htsig": "HT-SIG",
          "vhtsiga": "VHT-SIG-A", "vhtsigb": "VHT-SIG-B", "stage_failed": "stopped at stage", "mcs": "MCS",
          "length": "length", "rate": "rate", "parity": "parity", "crc": "CRC", "cbw": "bandwidth"}
VALUES = {"sig_crc_ok": {True: "ok", False: "failed", None: "not in this format"},
          "sigb_crc_ok": {True: "ok", False: "failed", None: "not in this format"},
          "stage_failed": dict.fromkeys((None, ""), "none"),
          "*": {"HT-MF": "HT mixed", "Non-HT": "non-HT", "VHT": "VHT"}}


def _py(v):
    if isinstance(v, (np.generic,)):
        return v.item()
    if isinstance(v, (bool, int, float, str)) or v is None:
        return v
    if isinstance(v, dict):
        return {str(k): _py(x) for k, x in v.items()}
    a = np.asarray(v)
    if a.size > 16:
        return f"{a.size} values"
    return [_py(x) for x in a.ravel().tolist()] if not np.iscomplexobj(a) else [str(x) for x in a.ravel()]


def _flat(v) -> np.ndarray:
    try:
        return np.asarray(v).ravel()
    except ValueError:
        return np.concatenate([np.asarray(p).ravel() for p in v])


def _every(a: np.ndarray, cap: int):
    step = max(1, -(-a.size // cap))
    return a[::step], step


def model_views(tap: str, value) -> list[dict]:
    kind, title = KINDS.get(tap, ("table", W.phrase(tap.rsplit(".", 1)[-1], LABELS)))
    base = {"basis": "model", "tap": tap, "title": title, "kind": kind}
    if kind == "bits" and isinstance(value, dict):
        return [{**v, "title": f"{title}: {W.phrase(k, LABELS)}"} for k, bits in value.items() for v in model_views(tap, bits)]
    if kind == "table":
        rows = list(value.items()) if isinstance(value, dict) else [(tap.rsplit(".", 1)[1], value)]
        return [{**base, "rows": W.labelled([(k, _py(v)) for k, v in rows], LABELS, VALUES)}]
    a = _flat(value)
    if kind in ("series", "iq"):
        a, step = _every(a, MAX_POINTS)
        out = {**base, "step": step, "n": int(_flat(value).size)}
        if kind == "iq":
            return [{**out, "re": a.real.tolist(), "im": a.imag.tolist()}]
        return [{**out, "data": (np.abs(a) if np.iscomplexobj(a) else a.astype(float)).tolist()}]
    if kind == "bins":
        rows = np.atleast_2d(np.asarray(value))
        db = 20 * np.log10(np.maximum(np.abs(rows), 1e-12))
        return [{**base, "rows": np.round(db, 2).tolist(), "symbols": int(rows.shape[0])}]
    if kind == "subcarriers":
        return [{**base, "mag": np.abs(a).tolist(), "phase": np.angle(a).tolist()}]
    if kind == "constellation":
        a, step = _every(a, MAX_CONST)
        return [{**base, "points": np.column_stack([a.real, a.imag]).ravel().round(4).tolist(), "step": step}]
    if kind == "histogram":
        a = a.astype(float)
        counts, edges = np.histogram(a, BINS)
        return [{**base, "counts": counts.tolist(), "lo": float(edges[0]), "hi": float(edges[-1]), "n": int(a.size)}]
    bits = (a < 0).astype(int) if tap.endswith("polarity") else a.astype(int)
    return [{**base, "bits": bits[:MAX_BITS].tolist(), "n": int(bits.size)}]


def signed(hexval: str, width: int) -> int:
    v = int(hexval, 16) & ((1 << width) - 1)
    return v - (1 << width) if width and v >> (width - 1) else v


def rtl_views(inst: dict) -> list[dict]:
    if "reason" in inst:
        return [{"kind": "note", "basis": "RTL", "text": f"{inst.get('module', '')}: {inst['reason']}"}]
    out = []
    for port, p in inst.get("ports", {}).items():
        base = {"basis": "RTL", "port": port, "title": f"{inst.get('module', '')}.{port}"}
        if p.get("kind") == "strobe":
            out.append({**base, "kind": "strobe", "runs": p.get("runs", [])})
            continue
        w = int(p.get("width") or 0)
        q = p.get("qualifier") or ""
        s = p.get("samples", [])
        if w == 1:      # a 1-bit data port is a bit, never a signed number: drawn as a bit strip
            bits = [int(v, 16) & 1 for _, v in s]
            out.append({**base, "kind": "bits", "width": 1, "qualifier": q, "bits": bits[:MAX_BITS], "n": len(bits),
                        "note": f"{len(bits)} qualified samples of the 1-bit port, clocks {s[0][0]} to {s[-1][0]}; "
                                f"{p.get('valid_cycles')} valid cycles" if s else "no samples in this packet"})
            continue
        notes = [f"raw integers: hex decoded as {w}-bit two's complement; the trace documents no I/Q packing"]
        if q.startswith("none"):
            notes.append("qualifier none (sampled by window): values at window boundaries, not qualified samples")
        else:
            notes.append(f"qualified by {q}; {p.get('valid_cycles')} valid cycles")
        out.append({**base, "kind": "data", "width": w, "qualifier": q, "clocks": [c for c, _ in s],
                    "values": [signed(v, w) for _, v in s], "note": "; ".join(notes)})
    return out
