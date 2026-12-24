# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The Wi-Fi graph: tx -> channel -> rx -> compare, on the exported 802.11a/g/n/ac math models.

tx sends, per packet, the PPDU of ``mpdu_for(cfg)`` (a PSDU with a valid FCS) with ``GAP // 2`` zero
samples before and after it (the receiver needs samples past the PPDU's end), so packets sit ``GAP``
idle samples apart; the session records all of them as ONE SigMF recording, one annotation a packet.
channel runs the math channel (multipath, CFO, AWGN) over the whole recording at once; rx decodes
each packet's window (detection inside the window) through its selected backend; compare checks
the decoded bytes against the transmitted MPDU and the FCS by its CRC-32 residue.

rx backends plug in through ``RX_DECODERS``: ``name -> decode(window) -> (psdu bytes | None, taps |
None)``, with ``RX_BASIS[name]`` the basis of its bytes. Only ``math`` exists here; a decoder that
returns no taps (RTL, board) gets its constellation and correlation from the math receiver on the
same window, so those two views are ``model`` in every backend.

The receiver model runs on AlgoSilicon's server (``models.private``). In a clone without it (``wifi_stages.AVAILABLE``
False) tx and channel run as ever; rx emits nothing (no bytes, no model views) and compare marks every packet
``NO_RX``, a state of its own that is never a decode failure, and the run reports no throughput (it would time no
receiver).

    python -m radiolab.demos.wifi                     # record, process, print each status and the speed
    python -m radiolab.demos.wifi --report FILE       # ... and write the measured throughput to FILE
    python -m radiolab.demos.wifi --serve --port 8091 # ... then animate at http://127.0.0.1:8091/
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import zlib
from pathlib import Path

import numpy as np

from .. import cli, release
from ..core import Block, Frame, Graph, Port
from ..core.session import Session
from ..models import wifi as model
from ..models.wifi.tx_model import lltf
from ..views import compute
from . import catalogue, wifi_stages
from .wifi_kinds import LABELS
from .throughput import REPORT, write_throughput  # noqa: F401  (re-exported)

RATE_HZ = 20e6
GAP = 400  # idle zero samples between packets, half before and half after each PPDU
WITHHELD = "withheld"       # compare's status for a packet whose format the receiver here does not decode (meta withheld)
NO_RX = "rx not available"  # compare's status for every packet when the receiver model is not installed
FCS_RESIDUE = 0x2144DF1C  # CRC-32 over data + its FCS (sent LSB first) leaves this constant
LLTF_REF = lltf()[-64:]
CORR_PRE, CORR_POST = 64, 448  # the correlation views span the detect: L-STF and L-LTF
TAPS = {"spectrum": "channel.out", "constellation": "rx.constellation", "correlation": "rx.correlation",
        "packets": "compare.result"}
KINDS = (("Non-HT", "BCC"), ("HT-MF", "BCC"), ("HT-MF", "LDPC"), ("VHT", "BCC"), ("VHT", "LDPC"))
MCS = (0, 2, 4, 1, 3, 5, 6, 3, 4, 2, 7, 1)


def _cfg(fmt: str, mcs: int, coding: str, length: int = 100) -> dict:
    return next(c for c in model.GRID if (c["format"], c["mcs"], c["coding"], c["length"]) == (fmt, mcs, coding, length))


def scenario(packets: int = 12, snr_db: float = 25.0, cfo_hz: float = 30e3, delay_spread_ns: float = 50.0,
             seed: int = 1) -> dict:
    """``packets`` cycling the five format x coding kinds at the mixed MCS of ``MCS``."""
    kinds = [KINDS[i % len(KINDS)] for i in range(packets)]
    cfgs = [_cfg(fmt, MCS[i % len(MCS)], coding) for i, (fmt, coding) in enumerate(kinds)]
    return {"tx": {"packets": [{"cfg": c} for c in cfgs], "gap": GAP},
            "channel": {"snr_db": float(snr_db), "cfo_hz": float(cfo_hz), "delay_spread_ns": float(delay_spread_ns),
                        "seed": int(seed)}}


def label(cfg: dict) -> str:
    return f"{cfg['format']} MCS{cfg['mcs']} {cfg['coding']} {cfg['length']}B"


def fcs_ok(psdu: bytes | None) -> bool | None:
    """The 802.11 FCS by the CRC-32 residue over the received bytes; None when nothing was decoded."""
    if psdu is None:
        return None
    return len(psdu) > 4 and zlib.crc32(psdu) == FCS_RESIDUE


def decode_bytes(taps: dict) -> bytes | None:
    """The receiver's PSDU (bits, LSB first) as bytes; None when a stage failed or nothing came out."""
    bits = taps.get("psdu")
    if taps.get("stage_failed") or bits is None or len(bits) == 0:
        return None
    return np.packbits(np.asarray(bits, np.uint8), bitorder="little").tobytes()


def estimates(taps: dict) -> dict:
    """The math receiver's own outputs: CFO (coarse + fine), SNR from its L-LTF channel and noise estimates, the
    decoded L-SIG rate and length and the detected format; a stage it did not reach is absent."""
    out = {k: taps[k] for k in ("format", "detect_offset") if taps.get(k) is not None}
    if "coarse_cfo_hz" in taps:
        out["cfo_hz"] = float(taps["coarse_cfo_hz"] + taps.get("fine_cfo_hz", 0.0))
    if taps.get("noise_var_est") and taps.get("chanest") is not None:
        out["snr_db"] = float(10 * np.log10(np.mean(np.abs(taps["chanest"]) ** 2) / taps["noise_var_est"]))
    if isinstance(taps.get("lsig"), dict):
        out["lsig_mbps"], out["lsig_length"] = taps["lsig"].get("mbps"), taps["lsig"].get("length")
    out["stage_failed"] = LABELS.get(taps.get("stage_failed"), taps.get("stage_failed")) or None    # the name a visitor reads
    return out


# -- blocks ------------------------------------------------------------------------------------
def tx(frames, packets=(), gap=GAP, cfg=None):
    """The PHY TX: one PPDU per PSDU, ``gap`` idle samples around each. The PSDUs are the MAC's (``frames``, in the
    link graph, each with its cfg), the source's own in a chain without a MAC (each at ``cfg``) or, alone in the PHY
    graph, ``packets``' own."""
    out = []
    from .wifi_request import payload
    if frames:
        packets = [{"cfg": f.meta.get("cfg", cfg), "mpdu": bytes(np.asarray(f.data, np.uint8)).hex()}
                   for f in sorted(frames, key=lambda f: f.meta["packet"])]
    for i, p in enumerate(packets):      # a packet with a seed sends its own random payload (wifi_request.payload)
        cfg = p["cfg"]
        mpdu = (bytes.fromhex(p["mpdu"]) if "mpdu" in p        # a PSDU given whole (the MAC's)
                else payload(cfg, p["seed"]) if "seed" in p else model.mpdu_for(cfg))
        pad = np.zeros(int(gap) // 2)
        x = np.concatenate([pad, model.transmit(cfg, mpdu), pad]).astype(np.complex64)
        meta = {"packet": i, "cfg": cfg, "label": label(cfg)}
        out.append(Frame(x, {**meta, "port": "samples"}))
        out.append(Frame(np.frombuffer(mpdu, np.uint8).copy(), {**meta, "port": "payload"}))
    return out


def channel(frames, snr_db=25.0, cfo_hz=30e3, delay_spread_ns=50.0, seed=1):
    """The math channel over the whole recording (one CFO phase, one noise draw), split back per packet."""
    frames = sorted(frames, key=lambda f: f.meta["sample_start"])
    whole = np.concatenate([np.asarray(f.data, np.complex128) for f in frames])
    y = model.apply(whole, snr_db=snr_db, cfo_hz=cfo_hz, delay_spread_ns=delay_spread_ns, seed=int(seed))
    s0 = frames[0].meta["sample_start"]
    return [Frame(y[f.meta["sample_start"] - s0:f.meta["sample_start"] - s0 + f.data.size].astype(np.complex64),
                  dict(f.meta)) for f in frames]


def _receive(x: np.ndarray, stages: dict | None = None) -> dict:
    """The public model (names its failing stage in stage_failed), at the RX stage knobs ``stages`` (wifi_stages)."""
    return wifi_stages.receive(x, stages=stages)


def _decode_math(x: np.ndarray, stages: dict | None = None) -> tuple[bytes | None, dict]:
    taps = _receive(x, stages)
    return decode_bytes(taps), taps


RX_DECODERS = {"math": _decode_math}
RX_BASIS = {"math": "model", "rtl": "RTL", "board": "board"}


def _rx(name: str):
    decode = RX_DECODERS[name]

    def rx(frames, **params):
        if not wifi_stages.AVAILABLE:     # no receiver here: compare marks every packet NO_RX
            return []
        stages = {k: v for k, v in params.items() if k in wifi_stages.DEFAULTS}   # the RX stage knobs
        out = []
        for f in frames:
            x = np.asarray(f.data, np.complex128)
            psdu, taps = decode(x, stages)
            taps = taps if taps is not None and "eq_data" in taps else _receive(x, stages)
            meta = {**f.meta, "rx_format": taps.get("format"), "stage_failed": taps.get("stage_failed") or None}
            if psdu is not None:
                out.append(Frame(np.frombuffer(psdu, np.uint8).copy(), {**meta, "port": "bytes", "basis": RX_BASIS[name]}))
            elif taps.get("withheld"):    # a format this receiver does not decode: no bytes, and why (wifi_rtl's form)
                out.append(Frame(np.zeros(0, np.uint8), {**meta, "port": "bytes", "basis": RX_BASIS[name],
                                                         "withheld": taps["withheld"]}))
            eq = np.asarray(taps.get("eq_data", np.zeros((0, 0))))
            out.append(Frame(eq.T.ravel().astype(np.complex64), {**meta, "port": "constellation", "basis": "model",
                                                                 "estimates": estimates(taps)}))
            d = int(taps.get("detect_offset", 0) or 0)
            w = x[max(0, d - CORR_PRE):d + CORR_POST]
            out.append(Frame(compute.lstf_autocorr(w), {**meta, "port": "correlation", "series": "lstf_autocorr",
                                                        "basis": "model"}))
            out.append(Frame(compute.lltf_xcorr(w, LLTF_REF), {**meta, "port": "correlation", "series": "lltf_xcorr",
                                                               "basis": "model"}))
        return out
    return rx


def compare(frames):
    rx = {f.meta["packet"]: f for f in frames if f.meta.get("port") == "rx"}
    out = []
    for f in sorted((f for f in frames if f.meta.get("port") == "tx"), key=lambda f: f.meta["packet"]):
        i, got = f.meta["packet"], rx.get(f.meta["packet"])
        held = got.meta.get("withheld") if got is not None and not np.asarray(got.data).size else None
        psdu = None if got is None or held else bytes(np.asarray(got.data, np.uint8))
        basis = got.meta["basis"] if got is not None else f.meta["basis"]
        row = compute.packet_row(i, f.meta.get("cfg", {}), bytes(np.asarray(f.data, np.uint8)), psdu, fcs_ok(psdu),
                                 basis)
        if got is None and not wifi_stages.AVAILABLE:
            row.update(status=NO_RX, fcs_ok=None)
        elif held:                        # the receiver does not decode this format: never counted as missed
            row.update(status=WITHHELD, fcs_ok=None, withheld=held)
        row["label"] = f.meta.get("label", "")
        out.append(Frame(np.array([row["bytes_equal"]], np.float32), {"packet": i, "row": row}))
    return out


def wifi_graph() -> Graph:
    g = Graph()
    g.add(Block("tx", [], [Port("samples", "c64", RATE_HZ), Port("payload", "u8")], {"math": tx},
                {"packets": scenario()["tx"]["packets"], "gap": GAP}))
    g.add(Block("channel", [Port("in", "c64", RATE_HZ)], [Port("out", "c64", RATE_HZ)], {"math": channel},
                dict(scenario()["channel"])))
    g.add(Block("rx", [Port("in", "c64", RATE_HZ)],
                [Port("bytes", "u8"), Port("constellation", "c64"), Port("correlation", "f32")],
                {name: _rx(name) for name in RX_DECODERS}))
    g.add(Block("compare", [Port("tx", "u8", label="sent"), Port("rx", "u8", label="received")], [Port("result", "f32")], {"math": compare}))
    g.connect("tx.samples", "channel.in")
    g.connect("channel.out", "rx.in")
    g.connect("tx.payload", "compare.tx")
    g.connect("rx.bytes", "compare.rx")
    return g


# -- the link: source -> mac -> (the PHY graph) -> mac_rx --------------------------------------------------------
RAW, STD = "raw PSDU (no MAC header)", "802.11 (standard)"
MACS = (RAW, STD)                         # the MAC slot's components, as the knob names them
# the run names: the earlier labels stay the names a chain and the run record carry (the default run's digest is
# unchanged) and are accepted wherever a framing is given
KIND = {RAW: "FCS only", STD: "802.11 data", "FCS only": "FCS only", "802.11 data": "802.11 data"}
LABEL = {"FCS only": RAW, "802.11 data": STD}          # an earlier knob value -> the label the knob shows now
MEDIA_SOURCES = ("image", "video", "webcam")      # JPEG frames, carried in 802.11 fragments (webcam: the page's camera)
GENERATED = ("random", "prbs", "pattern", "text")  # octets made per packet, ``packets`` [{seed, size}] long
SOURCES = GENERATED + MEDIA_SOURCES               # the source slot's kinds
# PRBS name -> (degree, tap): s[n] = s[n - degree] ^ s[n - tap], primitive, period 2^degree - 1
PRBS = {"PRBS-9 (x^9+x^5+1)": (9, 5), "PRBS-7 (x^7+x^4+1, the 802.11 scrambler)": (7, 4)}
PRBS_SEED_MAX = 127                                # a nonzero register state of either polynomial
PATTERNS = ("0x00", "0xFF", "0x55", "counter")
TEXT = ("The quick brown fox jumps over the lazy dog. 0123456789. "
        "AlgoSilicon radio lab: an 802.11 a/n/ac link from source to sink.\n").encode("ascii")


def prbs_bits(n: int, name: str, seed: int) -> np.ndarray:
    """n bits of the PRBS ``name``: s[0 .. degree-1] the seed's bits (LSB first), then s[k] = s[k-degree] ^ s[k-tap];
    one period is generated and repeated."""
    degree, tap = PRBS[name]
    state = int(seed) & ((1 << degree) - 1)
    if not state:
        raise ValueError(f"PRBS seed {seed}: the register state must be nonzero in its {degree} bits")
    s = [(state >> k) & 1 for k in range(degree)]
    for k in range(degree, (1 << degree) - 1):
        s.append(s[k - degree] ^ s[k - tap])
    return np.resize(np.array(s, np.uint8), n)


def generated(kind: str, size: int, at: int, pattern="0x55", prbs=next(iter(PRBS)), prbs_seed=PRBS_SEED_MAX):
    """``size`` octets of a generated stream from octet ``at`` on: ``prbs`` its bits packed LSB first (one stream
    across the packets), ``pattern`` a fixed byte or a counter (octet k = k mod 256), ``text`` the ASCII sample."""
    k = np.arange(at, at + size)
    if kind == "prbs":
        bits = prbs_bits(8 * (at + size), prbs, prbs_seed)[8 * at:].reshape(-1, 8)
        return np.packbits(bits, axis=1, bitorder="little").ravel()
    if kind == "pattern":
        return (k % 256).astype(np.uint8) if pattern == "counter" else np.full(size, int(pattern, 16), np.uint8)
    if kind == "text":
        return np.frombuffer(TEXT, np.uint8)[k % len(TEXT)].copy()
    raise ValueError(f"source kind {kind!r}: one of {SOURCES}")


def source(frames, kind="random", packets=(), media=(), pattern="0x55", prbs=next(iter(PRBS)),
           prbs_seed=PRBS_SEED_MAX):
    """The data the link sends: ``random`` one frame of random octets per packet (``packets`` [{seed, size}], the
    stream of wifi_request.payload, so FCS only over it is that payload); ``prbs``, ``pattern``, ``text`` one frame
    per packet of that stream (``generated``); ``image``/``video``/``webcam`` its JPEG frames (a webcam's are the
    frames the page last captured)."""
    if kind == "random":
        return [Frame(np.random.default_rng([int(p["seed"]), 1]).integers(0, 256, int(p["size"]), dtype=np.uint8),
                      {"packet": i, "frame": i, "basis": "model"}) for i, p in enumerate(packets)]
    if kind in GENERATED:
        at = np.cumsum([0] + [int(p["size"]) for p in packets])
        return [Frame(generated(kind, int(p["size"]), int(at[i]), pattern, prbs, prbs_seed),
                      {"packet": i, "frame": i, "basis": "model"}) for i, p in enumerate(packets)]
    return [Frame(np.frombuffer(bytes.fromhex(h), np.uint8).copy(), {"frame": k, "basis": "model"})
            for k, h in enumerate(media)]


def mac(frames, kind="FCS only", cfg=None):
    """The PSDUs, one per packet: raw PSDU (``FCS only``) the data and its CRC-32, no MAC header (what the RTL
    run and the board recordings carry); ``802.11 (standard)`` standard QoS Data MPDUs (wifi_media over
    radiolab.mac80211), each packet at its own cfg (its PSDU length the MPDU's)."""
    kind = KIND[kind]
    if not frames:
        return []
    frames = sorted(frames, key=lambda f: f.meta["frame"])
    blobs = [bytes(np.asarray(f.data, np.uint8)) for f in frames]
    if kind == "FCS only":
        psdus = [(b + zlib.crc32(b).to_bytes(4, "little"), cfg) for b in blobs]
    else:
        from . import wifi_media as M
        psdus = M.mpdus(blobs, cfg, "raw" if "packet" in frames[0].meta else "image")
    return [Frame(np.frombuffer(b, np.uint8).copy(), {"packet": i, "cfg": c, "basis": "model"})
            for i, (b, c) in enumerate(psdus)]


def mac_rx(frames, kind="FCS only"):
    """What the receiving side keeps of each packet: raw PSDU (``FCS only``) the data when the FCS passes;
    ``802.11 (standard)`` the app payload at the packet that completed its MSDU (FCS, duplicates, defragmentation,
    LLC/SNAP, IPv4, UDP and the image_link CRC passed); an empty frame otherwise."""
    kind = KIND[kind]
    sent = {f.meta["packet"]: f for f in frames if f.meta.get("port") == "sent"}
    got = {f.meta["packet"]: f for f in frames if f.meta.get("port") == "rx"}
    out = []
    keys = sorted(sent)
    psdus = {i: None if got.get(i) is None or not got[i].data.size else bytes(np.asarray(got[i].data, np.uint8))
             for i in keys}
    if kind != "FCS only":
        from . import wifi_media as M
        image = M.Reassembly([bytes(np.asarray(sent[i].data, np.uint8)) for i in keys]).image
        rows = dict(zip(keys, M.receive([psdus[i] for i in keys], image)))
    for i in keys:
        r, psdu = got.get(i), psdus[i]
        if kind == "FCS only":
            ok = fcs_ok(psdu) is True
            data, info = (psdu[:-4] if ok else b""), {"fcs_ok": ok}
        else:
            row = rows[i]
            data = row["delivered"]
            info = {"fcs_ok": row["fcs"] is None, "msdu": row["msdu"], "step": row["step"], "why": row["why"],
                    "frame": (row["app"] or {}).get("frame"),
                    "fragment": [row["app"][k] for k in ("seq", "total", "len")] if row["app"] and "seq" in row["app"]
                    else None}
        out.append(Frame(np.frombuffer(data, np.uint8).copy(),
                         {"packet": i, "basis": r.meta["basis"] if r is not None else "model", "mac": info}))
    return out


def link_graph(chain: dict | None = None) -> Graph:
    """The PHY graph with the link's slots around it: source -> mac -> tx, and mac_rx after the rx; built from a chain
    file (``chain``, default: chains/wifi_link.json) over the registered kinds (wifi_blocks)."""
    from . import wifi_blocks
    return wifi_blocks.graph(chain)


def with_board(views, board_url):
    """The session's views, the board offered in its session message when a PS server is attached."""
    for view, *rest in views:
        if view == "session" and board_url:
            rest[0] = {**rest[0], "backends": {**rest[0]["backends"], "board": {"packets_per_s": None}}}
        yield (view, *rest)


def board_kwargs(args) -> dict:
    """``Live``'s board arguments from the command line: with ``--board-url`` the PS view server, followed live (the
    board is "off" between sessions), each connection's counts in ``--board-log`` (default: the cache's
    board_sessions.jsonl)."""
    if not args.board_url:
        return {}
    try:
        from .wifi_board import relay_args
    except ImportError as e:   # the open edition carries no board path
        raise SystemExit(f"--board-url needs the board path, which this edition does not carry ({e})")
    log = args.board_log or (Path(args.cache) / "board_sessions.jsonl" if args.cache else None)
    return {"board": lambda: relay_args(args, RX_DECODERS), "board_live": True, "board_log": log}


def load_chain(path: Path | None) -> dict | None:
    """A ``--chain FILE``'s content, or None (the link's own chain), checked as the Live that uses it checks it:
    ChainError names a missing or unreadable file, bad JSON, or the chain's faults."""
    if path is None:
        return None
    from ..flow import chain as CH
    from .wifi_live import chain_faults
    chain = CH.load(path)
    found = chain_faults(chain)
    if found:
        raise CH.ChainError([f"{path}: {f}" for f in found])
    return chain


def chain_arg(ap: argparse.ArgumentParser, path: Path | None) -> dict | None:
    """``load_chain`` for a command line: a bad ``--chain`` stops the program with one line (exit 2), no traceback."""
    from ..flow.chain import ChainError
    try:
        return load_chain(path)
    except ChainError as e:
        ap.error(f"--chain: {e}")


RECORDED_CHANNEL = {"cfo_hz": 50e3, "seed": 12030}   # the hosted RTL and board runs' channel unless the flags name one


def recorded_channel(args) -> dict:
    """``--cfo-hz`` and ``--seed`` for the hosted RTL and board runs: each flag given, else RECORDED_CHANNEL's."""
    return {k: type(d)(d if getattr(args, k) is None else getattr(args, k)) for k, d in RECORDED_CHANNEL.items()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m radiolab.demos.wifi", description=__doc__.splitlines()[0])
    ap.add_argument("--packets", type=int, default=12)
    ap.add_argument("--snr-db", type=float, default=25.0)
    ap.add_argument("--cache", type=Path, default=None, help="cache directory (default: a new temporary one)")
    ap.add_argument("--report", type=Path, default=None, metavar="FILE",
                    help="write the measured throughput to FILE (default: no file)")
    ap.add_argument("--rtl-origin", default=None, help="a hosted Wi-Fi RX gateway origin: adds the rtl backend")
    ap.add_argument("--invitation", type=Path, default=None, help="the gateway invitation file you were given")
    ap.add_argument("--rtl-case", default="htmf_bcc_mcs3_l100", help="the gateway request's configuration id")
    ap.add_argument("--cfo-hz", type=float, default=None, help="the channel's carrier offset in Hz (default: the "
                    "chain's 30 kHz; with --rtl-origin or --board-url, RECORDED_CHANNEL's 50 kHz)")
    ap.add_argument("--seed", type=int, default=None, help="the channel's seed (default: the chain's; with "
                    "--rtl-origin or --board-url, RECORDED_CHANNEL's 12030)")
    ap.add_argument("--rx-backend", default="math", help="rx backend to start on (math | rtl)")
    ap.add_argument("--serve", action="store_true", help="animate the session in the browser")
    ap.add_argument("--port", type=int, default=8091)
    release.add_argument(ap)
    catalogue.add_argument(ap)
    ap.add_argument("--chain", type=Path, default=None,
                    help="with --serve: a chain file (radiolab.chain/1) in place of the link's own")
    ap.add_argument("--rate", type=float, default=1.0, help="playback rate (packets per 0.25 s at 1)")
    ap.add_argument("--board-url", default=None, help="a PS view server (ws://host:port/ws): adds the board backend")
    ap.add_argument("--board-feed", type=Path, default=None, help="the board session's TX pass (tx_feed): model views")
    ap.add_argument("--board-log", type=Path, default=None, help="each board connection's counts, one JSON line each")
    args = ap.parse_args(argv)
    if args.chain is not None and not args.serve:
        ap.error("--chain needs --serve: the run without it is the Wi-Fi graph alone, which no chain file changes")
    cli.needs(ap, args, {"port": ("serve", "rtl_origin"), "rate": ("serve", "rtl_origin"), "demos": ("serve", "rtl_origin"),
                         "rx_backend": ("rtl_origin",), "invitation": ("rtl_origin",), "rtl_case": ("rtl_origin",),
                         "board_url": ("serve",), "board_feed": ("board_url",), "board_log": ("board_url",),
                         "updates_from": ("serve",)})
    if args.rtl_origin and args.invitation is None:
        ap.error("--rtl-origin needs --invitation: the gateway admits a run only with the invitation you were given")
    chain = chain_arg(ap, args.chain)
    from .wifi_live import Live
    demos = catalogue.page(ap, args.demos, Live.DEMO)          # a bad --demos stops here, before any run
    if args.rtl_origin:
        try:
            from .wifi_rtl import run as run_rtl
        except ImportError as e:   # the open edition: AlgoSilicon's hosted RTL is reached with its invitation kit
            raise SystemExit(f"--rtl-origin needs AlgoSilicon's hosted-gateway client, which this edition does not "
                             f"carry ({e})")
        return run_rtl(args, demos)
    cache = args.cache or Path(tempfile.mkdtemp(prefix="radiolab-wifi-"))
    session = Session(wifi_graph(), {}, cache, taps=TAPS)
    channel = {k: v for k, v in (("cfo_hz", args.cfo_hz), ("seed", args.seed)) if v is not None}
    session.record(scenario(args.packets, args.snr_db, **channel))
    rec = session.process()
    tally: dict[str, int] = {}
    for r in rec["per_packet"]:
        tally[r["status"]] = tally.get(r["status"], 0) + 1
    report = write_throughput(rec, args.report) if args.report and wifi_stages.AVAILABLE else None
    print(json.dumps({"packets": rec["packets"], "status": tally, "wall_s": rec["wall_s"],
                      "packets_per_s": rec["packets_per_s"] if wifi_stages.AVAILABLE else None, "run_record": str(cache / "run.json"),
                      "throughput": report and str(report)}), file=sys.stdout)
    if not wifi_stages.AVAILABLE:
        print(f"rx: {wifi_stages.NOTE}", file=sys.stderr)
    if not args.serve:
        return 0
    from ..views.server import serve
    live = Live(cache, {"tx": {"packets": args.packets}, "channel": {"snr_db": args.snr_db, **channel}},
                **board_kwargs(args), chain=chain)
    serve(live.factory, "127.0.0.1", args.port, args.rate, control=live.control, api=live.api,
          loop=True, next_run=live.next_run, updates=args.updates_from, demos=demos)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
