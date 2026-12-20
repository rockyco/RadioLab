# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The Wi-Fi sync demo's judge: ONE rule, read from the RTL-vs-model sweep record, the same rule as the RTL run's.

The record is read by path (``RADIOLAB_WLANSYNC_RECORD`` or the path passed), never copied into this tree, and only
at the pinned sha256: any other content is refused by name. The one record serves every edition: the sweep record
with its private build paths removed (its measurements unchanged), shipped by the open edition as
``data/wlansync/sweep-record.json``. Every number the judge uses comes from it:

    tolerance(record, snr, cfo)   per SNR bucket (the LOWER bucket between grid points, as the record's rule says):
                                  CFO ceil(margin x max) Hz; err max + 10 log10(margin) dB rounded up to 0.1 dB;
                                  None off the swept SNR/CFO ranges or on a bucket with no points
    start_code(record, start)     the code every swept cell agrees on at both swept starts around ``start``
                                  (0 a whole packet, else a refusal code); None where they disagree
    expected_code(record, start)  the refusal the record expects: 1 without a packet, else start_code when it is a
                                  refusal code, None elsewhere (not judged)
    offered(record)               the start bands [lo, hi, code] the record offers
    judge_math(...)               the math verdict of one capture: start by equality and the CFO against truth for
                                  a whole packet; a refusal against expected_code; not_judged off the offered cells
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path

ENV = "RADIOLAB_WLANSYNC_RECORD"
# P2H d2a8a13's record (c1f9a24c retired: the same record with build.rtl's private paths; 421a9d30 retired)
SHA256 = "ef608ab94c903a3565ef0d866e8b99fec2aa748b3ebfc31602f8538bda0ef68a"
SCHEMA = "wlansync-gateway-sweep/1"
NO_RECORD = "no sweep record configured: nothing is judged"
OFF_GRID = "off the swept SNR and CFO ranges"
OFF_START = "the swept packet positions around this one disagree"
MISSED = "a missed packet: the record expects a whole packet found here"


class Refused(ValueError):
    pass


def load(path: str | Path | None = None) -> dict:
    """The record at ``path`` (default $RADIOLAB_WLANSYNC_RECORD), refused unless its sha256 is the pinned one."""
    path = path or os.environ.get(ENV)
    if not path:
        raise Refused(NO_RECORD)
    try:
        body = Path(path).expanduser().read_bytes()
    except OSError as e:
        raise Refused(f"the sweep record could not be read ({e.strerror or e})") from None
    got = hashlib.sha256(body).hexdigest()
    if got != SHA256:
        raise Refused(f"the sweep record's sha256 {got[:12]}... is not the pinned {SHA256[:12]}...")
    record = json.loads(body)
    if record.get("schema") != SCHEMA:
        raise Refused(f"the sweep record's schema {record.get('schema')!r} is not {SCHEMA}")
    return record


def tolerance(record: dict, snr_db: float, cfo_hz: float) -> dict | None:
    snrs = sorted(float(s) for s in record["buckets"])
    cfos = record["grid"]["cfo_hz"]
    if not (snrs and snrs[0] <= snr_db <= snrs[-1] and min(cfos) <= cfo_hz <= max(cfos)):
        return None
    key = max(s for s in snrs if s <= snr_db)                 # between grid points: the lower SNR bucket
    st = record["buckets"][f"{key:g}"]
    if st["points"] == 0:
        return None
    margin = record["rule"]["margin"]
    return {"bucket_snr_db": key, "margin": margin,
            "cfo_rtl_model_hz": math.ceil(margin * st["max_cfo_rtl_model_hz"]),
            "cfo_model_true_hz": math.ceil(margin * st["max_cfo_model_true_hz"]),
            "err_db": math.ceil((st["max_err_db"] + 10 * math.log10(margin)) * 10) / 10}


def _uniform(record: dict) -> dict:
    """{swept start: the one code both sides agree on there, or None}."""
    grid = record["grid"]["start"]["grid"]
    by = {}
    for c in record["cells"]:
        if c["packet"] and c["start"] in grid:
            by.setdefault(c["start"], set()).update(tuple(o) for o in c["outcomes"])
    return {s: (next(iter(o))[0] if len(o) == 1 and next(iter(o))[0] == next(iter(o))[1] else None)
            for s, o in by.items()}


def start_code(record: dict, start: int) -> int | None:
    u = _uniform(record)
    lo = max((s for s in u if s <= start), default=None)
    hi = min((s for s in u if s >= start), default=None)
    if lo is None or hi is None or u[lo] is None or u[lo] != u[hi]:
        return None
    return u[lo]


def expected_code(record: dict, start: int | None) -> int | None:
    if start is None:
        return 1
    return start_code(record, start)          # 0: the packet is found; 1 or 2: that refusal; None: not judged


def offered(record: dict) -> list[list[int]]:
    """[[lo, hi, code], ...]: the contiguous start ranges whose swept ends agree on one code."""
    u = sorted(_uniform(record).items())
    bands = []
    for (a, ca), (b, cb) in zip(u, u[1:]):
        if ca is None or ca != cb:
            continue
        if bands and bands[-1][1] == a and bands[-1][2] == ca:
            bands[-1][1] = b
        else:
            bands.append([a, b, ca])
    last = record["grid"]["start"]["window"] - 1
    if u and u[-1][0] == last and u[-1][1] is not None and not (bands and bands[-1][1] == last):
        bands.append([last, last, u[-1][1]])
    return bands


def model_code(record: dict | None, refused: str | None) -> int | None:
    if refused is None:
        return 0
    return (record or {}).get("model_status", {}).get(refused)


# an outcome in words, by the code the record's ``model_status`` maps the model's refusals onto (0: none)
OUTCOME = {0: "packet found", 1: "no packet found", 2: "the packet runs past the end of the window",
           3: "the packet starts before the window"}


def outcome(code) -> str:
    return OUTCOME.get(code, f"outcome {code}")


def db(x) -> str:
    """A level in dB as the page writes it (a true minus sign), or a dash when there is none."""
    return "—" if x is None else f"{x:.1f} dB".replace("-", "\u2212")


def said(ok: bool, yes: str, no: str) -> str:
    """Every judge row's verdict words by one rule (review 2, F4): the verdict first, its reason in brackets, as the
    core says a row it words itself ("pass (±3373 Hz)"): "pass (within ±245 Hz)", "fail (a different sample)"."""
    return f"pass ({yes})" if ok else f"fail ({no})"


def outcome_words(who: str, got, ref, want="same") -> dict:
    """A judged outcome in words (never a code, never a difference of codes): ``who`` reports ``got`` beside ``ref``
    (the expected outcome under math, the model's under rtl, where ``want`` is the record's expectation)."""
    want = ref if want == "same" else want
    if got == ref:
        both = f"{who} and the model both report" if who != "the model" else "the model reports"
        tail = ", as expected" if got == want else (f"; the record expects: {outcome(want)}" if want is not None else "")
        return {"value": outcome(got), "reference": outcome(ref), "difference": "",
                "verdict": f"pass ({both}: {outcome(got)}{tail})"}
    other = "expected" if who == "the model" else "the model reports"
    return {"value": outcome(got), "reference": outcome(ref), "difference": "",
            "verdict": f"fail ({who} reports: {outcome(got)}; {other}: {outcome(ref)})"}


def true_start(truth: dict) -> str:
    """The true packet start where the sync sees it, with how it is reached: the packet's first sample plus the
    prefilter's delay (derived from the two, never typed in)."""
    return (f"{truth['packet']} = the packet's first sample {truth['start']} + the prefilter's "
            f"{truth['packet'] - truth['start']}-sample delay")


def judge_math(record: dict | None, snr_db: float, cfo_hz: float, truth: dict, model: dict) -> dict:
    """One capture under math: {verdict, why, tolerance, rows}. ``truth`` {start, packet, cfo_hz} (start None
    without a packet); ``model`` the stage taps (``refused`` its text, else packet and fine_hz)."""
    status = model_code(record, model.get("refused"))
    rows, tol = [], None
    if record is None:
        verdict, why = "not_judged", NO_RECORD
    elif (tol := tolerance(record, snr_db, cfo_hz)) is None:
        verdict, why = "not_judged", OFF_GRID
    elif (want := expected_code(record, truth["start"])) is None:
        verdict, why = "not_judged", OFF_START
    elif model.get("refused") is not None:      # with 0 expected, a refusal is a missed packet
        rows.append({"name": "outcome", "unit": "", "value": status, "reference": want, "tolerance": 0,
                     "words": outcome_words("the model", status, want)})
        verdict, why = ("pass" if status == want else "fail"), (MISSED if want == 0 and status != 0 else None)
    elif want != 0:
        verdict = "fail"
        why = "a packet found where none was sent" if truth["start"] is None else f"a packet found where refusal {want} is expected"
    else:
        dstart = model["packet"] == truth["packet"]
        dcfo = abs(model["fine_hz"] - truth["cfo_hz"]) <= tol["cfo_model_true_hz"]
        d = model["packet"] - truth["packet"]
        rows += [{"name": "packet start", "unit": "sample", "value": model["packet"], "reference": truth["packet"],
                  "tolerance": 0, "verdict": "pass" if dstart else "fail",
                  "words": {"reference": true_start(truth), "difference": f"{d} sample{'' if abs(d) == 1 else 's'}",
                            "verdict": said(dstart, "same sample", "a different sample")}},
                 {"name": "CFO", "unit": "Hz", "value": round(model["fine_hz"], 1), "reference": truth["cfo_hz"],
                  "tolerance": tol["cfo_model_true_hz"], "verdict": "pass" if dcfo else "fail",
                  "words": {"verdict": said(dcfo, f"within ±{tol['cfo_model_true_hz']:g} Hz",
                                            f"outside ±{tol['cfo_model_true_hz']:g} Hz")}}]
        verdict, why = ("pass" if dstart and dcfo else "fail"), None
    for r in rows:
        r.setdefault("verdict", verdict)
        if r["value"] is not None and r["reference"] is not None:
            r["difference"] = r["value"] - r["reference"]
        if why and r["verdict"] == "not_judged":
            r["why"] = why
    return {"verdict": verdict, "why": why, "tolerance": tol, "status": status, "rows": rows}


def judge_rtl(record: dict | None, snr_db: float, cfo_hz: float, row: dict, start: int | None) -> dict:
    """One capture under rtl, from the hosted RTL's result ``row``: {verdict, why, tolerance, rows}. The RTL is judged
    against the model on the same input (an estimate: its rows agree or disagree), with the record's tolerances:
    a refusal by its code; a whole packet by the packet start (equal), the CFO (within ``cfo_rtl_model_hz``) and the
    output error power against the model (at most ``err_db``). ``reported`` is the hosted check's own verdict."""
    rows, tol = [], None
    reported = row.get("verdict_rtl")
    if record is None:
        verdict, why = "not_judged", NO_RECORD
    elif (tol := tolerance(record, snr_db, cfo_hz)) is None:
        verdict, why = "not_judged", OFF_GRID
    elif expected_code(record, start) is None:  # ``start`` None without a packet
        verdict, why = "not_judged", OFF_START
    elif row["status"] != 0 or row["model_status"] != 0:
        same = row["status"] == row["model_status"]
        rows.append({"name": "outcome (RTL vs model)", "unit": "", "value": row["status"],
                     "reference": row["model_status"], "tolerance": 0, "verdict": "agrees" if same else "disagrees",
                     "words": outcome_words("the RTL", row["status"], row["model_status"],
                                            expected_code(record, start))})
        verdict, why = ("pass" if same else "fail"), None
    else:
        dpk = row["packet_rtl"] == row["packet_model"]
        dcfo = abs(row["cfo_rtl_hz"] - row["cfo_model_hz"]) <= tol["cfo_rtl_model_hz"]
        derr = row["err_db"] is not None and row["err_db"] <= tol["err_db"]
        band = f"±{tol['cfo_rtl_model_hz']:g} Hz"
        rows += [{"name": "packet start (RTL vs model)", "unit": "sample", "value": row["packet_rtl"],
                  "reference": row["packet_model"], "tolerance": 0, "verdict": "agrees" if dpk else "disagrees",
                  "words": {"verdict": said(dpk, "same sample", "different samples")}},
                 {"name": "CFO (RTL vs model)", "unit": "Hz", "value": round(row["cfo_rtl_hz"], 1),
                  "reference": round(row["cfo_model_hz"], 1), "tolerance": tol["cfo_rtl_model_hz"],
                  "verdict": "agrees" if dcfo else "disagrees",
                  "words": {"verdict": said(dcfo, f"within {band}", f"outside {band}")}},
                 {"name": "output error power vs the model", "unit": "dB", "value": row["err_db"],
                  "reference": tol["err_db"], "tolerance": 0, "verdict": "agrees" if derr else "disagrees",
                  "words": {"value": db(row["err_db"]), "reference": f"limit {db(tol['err_db'])}", "difference": "",
                            "verdict": said(derr, "within the limit", "above the limit")}}]
        verdict, why = ("pass" if dpk and dcfo and derr else "fail"), None
    for r in rows:
        r["reference_kind"] = "estimate"
        if r["value"] is not None and r["reference"] is not None:
            r["difference"] = r["value"] - r["reference"]
    if reported in ("pass", "fail") and verdict in ("pass", "fail") and reported != verdict:
        why = f"the hosted check reported {reported}; judged here {verdict}"
    return {"verdict": verdict, "why": why, "tolerance": tol, "status": row["status"], "rows": rows,
            "reported": reported}
