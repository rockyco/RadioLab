# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The Wi-Fi graph's knobs: a spec per block (type, range or allowed values, default, value) and its validation.

The ranges come from the models where they can: the formats, MCS ranges, codings and PSDU lengths from the
configuration grid (``configs.FORMATS``, ``configs.LENGTHS``); the CFO bound from the receiver's coarse
estimator (lag 16 at 20 MS/s: |f| < fs / 32 is unambiguous). A knob a backend cannot honour is greyed with
its reason: under ``rtl`` the TX combinations the gateway does not offer, under ``board`` (a recorded run)
every TX and channel knob.

    spec(values, backends, offer=None, locked=None) -> {block: [knob, ...]}
    validate(knobs, param, value) -> the value coerced, or ValueError naming the refusal
"""
from __future__ import annotations

from ..models.wifi import configs, tx_model
from ..models.wifi.channel import FS
from ..views import compute
from . import wifi_stages
from .wifi import KIND, LABEL, MACS, MEDIA_SOURCES, PATTERNS, PRBS, PRBS_SEED_MAX, SOURCES
from .wifi_request import case_id
from ..flow.knobs import (LIVE_BOARD, LIVE_BOARD_BUILD, RECORDED, _enum, _num,  # noqa: F401
                           _same_number, validate)

FORMATS = {fmt: (list(mcs), list(codings)) for fmt, mcs, codings in configs.FORMATS}
CFO_MAX_HZ = FS / 32                       # coarse CFO: angle of a lag-16 correlation, unambiguous below fs/32
DELAY_SPREADS_NS = (0.0, 50.0, 100.0, 200.0)   # channel.py's exponential profile at these RMS spreads; 0 = flat
DEFAULTS = {"source": {"data": "random", "media": "test card", "pattern": "0x55", "prbs": next(iter(PRBS)),
                       "prbs_seed": PRBS_SEED_MAX}, "mac": {"framing": "raw PSDU (no MAC header)"},
            "tx": {"format": "HT-MF", "mcs": 3, "coding": "BCC", "length": 100, "packets": 12, "gap": 400},
            "channel": {"snr_db": 25.0, "cfo_hz": 30e3, "delay_spread_ns": 50.0, "seed": 1},
            "rx": {"backend": "math", **wifi_stages.DEFAULTS},
            "views": {"nfft": 64, "depth": 96, "averaging": 1, "average": "running", "forgetting": 0.9,
                      "trace": "normal", "wf_averaging": 1, "constellation": "density"}}
RTL_FIXED = ("the RTL build fixes this setting; the model run beside the RTL stays at the default, so model vs RTL "
             "compares the same receiver")
REFERENCE_FIXED = ("the open-source reference receiver has no stage settings; AlgoSilicon's receiver beside it runs at "
                   "the default, so reference vs model compares the default receiver")


def stage_knobs(rx: dict) -> list[dict]:
    """The RX stage knobs (wifi_stages.KNOBS) at ``rx``'s values; tunable under math only (the RTL build and the
    board's recording fix them)."""
    from .wifi_inside import STAGES          # the stage graph's own labels: a visitor never reads a stage id
    names = {n["id"]: n["label"] for n in STAGES["nodes"]}
    out = []
    for k in wifi_stages.KNOBS:
        value = rx.get(k["name"], k["default"])
        knob = ({"name": k["name"], "label": k["label"], "type": "bool", "value": bool(value), "unit": ""}
                if k["type"] == "bool" else _num(k["name"], k["label"], k["type"], k["min"], k["max"], k["step"],
                                                 value, k["unit"]))
        knob.update(stage=k["stage"], stage_label=names[k["stage"]], default=k["default"], what=k["what"])
        if k.get("effect_when"):
            knob["effect_when"] = k["effect_when"]
        if rx.get("backend", "math") != "math":
            knob["locked"] = {"board": RECORDED, "reference": REFERENCE_FIXED}.get(rx["backend"], RTL_FIXED)
        out.append(knob)
    return out


def tx_cfg(tx: dict) -> dict:
    return {"format": tx["format"], "mcs": int(tx["mcs"]), "coding": tx["coding"], "length": int(tx["length"]),
            "scrambler_seed": configs.SCRAMBLER_SEED}


def rtl_reasons(tx: dict, offer: dict) -> dict:
    """Per TX knob, {value: reason} for the values whose combination (with the other knobs held) the gateway
    does not offer; ``offer`` is ``{"cases": {case id: per-request packet bound}}``."""
    cases = offer.get("cases", {})

    def why(**change):
        cfg = {**tx_cfg(tx), **change}     # a visitor reads the case in words, never its id (review 5)
        return None if case_id(cfg) in cases else (f"the RTL run offers no {cfg['format']} MCS {cfg['mcs']} "
                                                   f"{cfg['coding']} case of {cfg['length']} octets")
    out = {"format": {}, "mcs": {}, "coding": {}, "length": {}}
    for fmt, (mcs, codings) in FORMATS.items():
        ok = [why(format=fmt, mcs=m, coding=c) is None for m in mcs for c in codings]
        if not any(ok):
            out["format"][fmt] = f"the RTL run offers no {fmt} case of {tx['length']} octets"
    for m in FORMATS[tx["format"]][0]:
        if why(mcs=m):
            out["mcs"][m] = why(mcs=m)
    for c in FORMATS[tx["format"]][1]:
        if why(coding=c):
            out["coding"][c] = why(coding=c)
    for n in configs.LENGTHS:
        if why(length=n):
            out["length"][n] = why(length=n)
    return out


WEBCAM_WAITS = "press capture on the camera control below: the page sends its camera's frames"
WEBCAM_OFF = "camera frames travel as an upload, and uploads are off on this server"
MEDIA_NEEDS_MAC = "an image or a video travels in standard 802.11 frames (image-link fragments in UDP/IPv4)"


def framing_label(v: str) -> str:
    """The framing knob's label for ``v``, an earlier name ("FCS only", "802.11 data") or a label."""
    return LABEL.get(KIND.get(v, v), v)


def mac_knobs(values: dict) -> list[dict]:
    """The MAC slot: its framing (wifi.MACS); FCS only is greyed under an image or a video source."""
    media = values["source"]["data"] in MEDIA_SOURCES
    values["mac"]["framing"] = framing_label(values["mac"]["framing"])
    k = _enum("framing", "framing", MACS, values["mac"]["framing"], {MACS[0]: MEDIA_NEEDS_MAC} if media else None)
    k["aliases"] = dict(LABEL)            # a chain or a page saved with the earlier names still sets the knob
    k["note"] = ("raw PSDU (no MAC header): the data and its CRC-32 (what the RTL run "
                 "carries); 802.11 (standard): QoS Data MPDUs carrying UDP/IPv4 (LLC/SNAP), an image in P2V image-link "
                 "v2 fragments (app layer)")
    return [k]


def media_knobs(src: dict, media: dict) -> list[dict]:
    """The source knobs: ``data`` (random octets, an image, a video or the page's webcam), the media of that kind
    (the built-in set, and "upload" once one was sent), and the upload and camera controls where uploads are
    allowed; the webcam is greyed until the camera has sent frames. ``media`` is
    {"image": [names], "video": [names], "upload": kind or None, "allow_upload": bool, "packets": n or None,
    "why": reason or None}."""
    camera = None if media.get("upload") == "webcam" else WEBCAM_WAITS if media.get("allow_upload") else WEBCAM_OFF
    greyed = {**({"webcam": camera} if camera else {}), **{k: media["no_mac"] for k in MEDIA_SOURCES
                                                           if media.get("no_mac")}}
    out = [_enum("data", "data", SOURCES, src["data"], greyed or None)]
    out[0]["note"] = ("random: octets from the channel seed + the packet's index; prbs: a pseudo-random bit sequence "
                      "(its polynomial and register seed below), one stream across the packets, LSB first; pattern: "
                      "a fixed byte or a counter; text: an ASCII sample, repeated")
    kind = src["data"]
    if kind == "prbs":
        out.append(_enum("prbs", "polynomial", list(PRBS), src.get("prbs", next(iter(PRBS)))))
        out.append(_num("prbs_seed", "register seed", "int", 1, PRBS_SEED_MAX, 1, src.get("prbs_seed", PRBS_SEED_MAX)))
        out[-1]["note"] = "the register's first bits, LSB first; nonzero"
    if kind == "pattern":
        out.append(_enum("pattern", "pattern", PATTERNS, src.get("pattern", "0x55")))
    if kind in ("image", "video"):            # a webcam has one choice: the frames the page last captured
        names = list(media.get(kind, [])) + (["upload"] if media.get("upload") == kind else [])
        out.append(_enum("media", kind, names, src["media"] if src["media"] in names else names[0]))
        if media.get("why"):
            out[-1]["note"] = media["why"]
    if media.get("allow_upload"):
        out.append({"name": "upload", "label": "your image or video", "type": "upload", "value": None, "unit": "",
                    "accept": "image/*,video/*", "max_bytes": media["max_bytes"], "max_frames": media["max_frames"],
                    "note": "encoded to JPEG in this page; at most "
                            f"{media['max_frames']} video frames, {media['max_bytes'] // 1000} kB"})
        out.append({"name": "camera", "label": "your camera", "type": "camera", "value": None, "unit": "",
                    "max_bytes": media["max_bytes"],
                    "note": "this page's camera, one JPEG per capture; live sends the next frame when the last one "
                            "has been received (the browser allows a camera on localhost or HTTPS only)"})
    return out


def spec(values: dict, backends: list[str], offer: dict | None = None, locked: str | None = None,
         media: dict | None = None) -> dict:
    """The knob spec of every block at ``values``; ``offer`` greys the TX under ``rtl``, ``locked`` greys the
    TX and channel (the board's recorded run)."""
    tx, ch, vw = values["tx"], values["channel"], values["views"]
    mcs, codings = FORMATS[tx["format"]]
    rtl = offer if values["rx"]["backend"] == "rtl" and offer is not None else None
    why = rtl_reasons(tx, rtl) if rtl else {}
    bound = (rtl or {}).get("cases", {}).get(case_id(tx_cfg(tx)))
    out = {
        "tx": [_enum("format", "format", FORMATS, tx["format"], why.get("format")),
               _enum("mcs", "MCS", mcs, tx["mcs"], why.get("mcs")),
               _enum("coding", "coding", codings, tx["coding"], why.get("coding")),
               _enum("length", "PSDU length", configs.LENGTHS, tx["length"], why.get("length"), "B"),
               _num("packets", "packets", "int", 1, 64, 1, tx["packets"]),
               _num("gap", "gap", "int", 200, 4000, 2, tx["gap"], "samples")],
        "channel": [_num("snr_db", "SNR", "float", -5.0, 40.0, 0.5, ch["snr_db"], "dB"),
                    _num("cfo_hz", "CFO", "float", -CFO_MAX_HZ, CFO_MAX_HZ, 1000.0, ch["cfo_hz"], "Hz"),
                    _enum("delay_spread_ns", "multipath (RMS)", DELAY_SPREADS_NS, ch["delay_spread_ns"], unit="ns"),
                    _num("seed", "seed", "int", 0, 2 ** 31 - 1, 1, ch["seed"])],
        "rx": [_enum("backend", "backend", backends, values["rx"]["backend"]), *stage_knobs(values["rx"])],
        "views": [_enum("nfft", "FFT size", (64, 128, 256, 512), vw["nfft"]),
                  _enum("depth", "waterfall depth", (16, 32, 64, 96, 128), vw["depth"], unit="rows"),
                  _enum("trace", "spectrum trace", compute.TRACES, vw["trace"]),
                  _enum("average", "averaging method", compute.AVERAGES, vw["average"]),
                  _num("averaging", "averaging", "int", 1, 16, 1, vw["averaging"], "packets"),
                  _num("forgetting", "forgetting factor", "float", 0.5, 0.99, 0.01, vw["forgetting"]),
                  _num("wf_averaging", "waterfall averaging", "int", 1, 8, 1, vw["wf_averaging"], "rows"),
                  _enum("constellation", "constellation", compute.CONSTELLATION_MODES, vw["constellation"])],
    }
    vk = {k["name"]: k for k in out["views"]}          # by name: an index drifts when a knob is added
    shapes = {"nfft": ("spectrum", "waterfall", "persistence"), "depth": ("waterfall",), "trace": ("spectrum",),
              "average": ("spectrum",), "averaging": ("spectrum",), "forgetting": ("spectrum",),
              "wf_averaging": ("waterfall",), "constellation": ("constellation",)}     # the views each view setting shapes
    assert set(shapes) == set(vk), sorted(set(shapes) ^ set(vk))
    for name, views in shapes.items():
        vk[name]["views"] = list(views)
    vk["averaging"]["note"] = "the running average's length (MATLAB's SpectralAverages)"
    vk["forgetting"]["note"] = "the exponential average's weight on the past (MATLAB's ForgettingFactor)"
    # each acts under its own method only, and on the plain trace: a max/min hold keeps the extremes since the settings
    # last changed, which an average's length or weight barely moves
    vk["average"]["effect_when"] = {"views/trace": "normal"}
    vk["averaging"]["effect_when"] = {"views/trace": "normal", "views/average": "running"}
    vk["forgetting"]["effect_when"] = {"views/trace": "normal", "views/average": "exponential"}
    vk["averaging"]["memory"] = "count"                 # how long each average takes to settle, in packets
    vk["forgetting"]["memory"] = "forgetting"
    # density draws every symbol as points until they outnumber compute.SCATTER_POINTS (compute.Density.scatter), so
    # below that it shows what points shows: its effect needs one packet past it, the shortest PSDU length that gives
    # it at this format and MCS (BCC: N_SYM = ceil((16 + 8 L + 6) / N_DBPS), N_SD = N_CBPS / N_BPSC data tones a symbol)
    nbpsc, _, ncbps, ndbps = tx_model._geometry(tx_cfg(tx))
    tones = lambda n: -(-(16 + 8 * n + 6) // ndbps) * (ncbps // nbpsc)
    vk["constellation"]["effect_when"] = {"tx/length": next((n for n in configs.LENGTHS if tones(n) > compute.SCATTER_POINTS),
                                                            max(configs.LENGTHS))}
    out["views"][2]["note"] = ("max and min hold the averaged trace since the settings last changed "
                               "(MATLAB's MaxHoldTrace, MinHoldTrace)")
    out["views"][6]["note"] = "each row the running average of the last rows, in linear power: steadier, less sharp in time"
    out["views"][7]["note"] = "density: every symbol since the settings last changed, a 2-D histogram; points: the latest packet's"
    out["channel"][2]["note"] = "illustrative exponential profiles at these RMS spreads, 0 = flat (a demo choice)"
    # an impairment with a neutral value carries an on/off switch: off sends ``off``, on brings back ``on``
    # (the browser restores the value it had before it was switched off, when it knows it)
    out["channel"][1]["enable"] = {"off": 0.0, "on": DEFAULTS["channel"]["cfo_hz"]}
    out["channel"][2]["enable"] = {"off": 0.0, "on": DEFAULTS["channel"]["delay_spread_ns"]}
    if bound:
        out["tx"][4]["note"] = f"sent to the RTL run in batches of at most {bound} packets"
    src = values["source"]
    out["source"] = media_knobs(src, media or {})
    out["mac"] = mac_knobs(values)
    if src["data"] in MEDIA_SOURCES and (media or {}).get("packets") is not None:
        out["tx"][4]["locked"] = f"set by the {src['data']}: {media['packets']} packets"
    if locked:
        for k in out["source"] + out["mac"] + out["tx"] + out["channel"]:
            k["locked"] = locked
    return out


def settle(values: dict) -> list[str]:
    """After a TX, source or MAC change: bring MCS and coding into the format's range, and the PSDU length and the
    framing to what an image or a video needs; the adjustments made."""
    tx, notes = values["tx"], []
    mcs, codings = FORMATS[tx["format"]]
    if tx["mcs"] not in mcs:
        notes.append(f"MCS {tx['mcs']} -> {mcs[-1]} ({tx['format']} has MCS {mcs[0]}-{mcs[-1]})")
        tx["mcs"] = mcs[-1]
    if tx["coding"] not in codings:
        notes.append(f"coding {tx['coding']} -> {codings[0]} ({tx['format']} codes {'/'.join(codings)})")
        tx["coding"] = codings[0]
    if values["source"]["data"] in MEDIA_SOURCES:
        if int(tx["length"]) < max(configs.LENGTHS):
            notes.append(f"PSDU length {tx['length']} -> {max(configs.LENGTHS)} B (an image needs room in each packet)")
            tx["length"] = max(configs.LENGTHS)
        if framing_label(values["mac"]["framing"]) != MACS[1]:
            notes.append(f"framing {framing_label(values['mac']['framing'])} -> {MACS[1]} ({MEDIA_NEEDS_MAC})")
            values["mac"]["framing"] = MACS[1]
    return notes
