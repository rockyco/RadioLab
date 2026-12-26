# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The public tier of the Wi-Fi demo: anyone may use it, and it never reaches a gateway or a board.

Three backends, one page:

``math``   the public models, live: every visitor drives the chain and the run loops on new packets.
``rtl``    a recorded RTL gallery: a fixed sweep that was run once through the hosted gateway. Each point keeps the
           gateway's per-packet verdicts, its input hash and its RTL label; the views and the model-vs-RTL verdicts
           are recomputed here on the same input from the public request recipe. A visitor picks a recorded point
           and cannot choose inputs; there are no RTL traces (those need an invitation and a lease).
``board``  a recorded board run replayed: the PS view server's own messages from that run, labelled recorded.

Each visitor (a random id the page keeps per tab) gets its own session (``views.visitors``): its knobs never
change another visitor's view. Two files carry the recorded data, both public-safe (verdicts, hashes, spectra):

    python -m radiolab.demos.wifi_public record-gallery --rtl-origin O --invitation I --out gallery.json
    python -m radiolab.demos.wifi_public render-board --leg DIR --build B --label L --out board.views
    python -m radiolab.demos.wifi_public serve --gallery gallery.json --board board.views --port 8095
"""
from __future__ import annotations

import argparse
import copy
import datetime
import json
import shutil
import struct
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

from .. import release
from ..views import curate
from . import catalogue
from ..views import protocol
from ..views import front
from ..views import server
from ..views.server import serve
from ..views.visitors import Visitors
from . import wifi as W
from .wifi_live import Live
from .wifi_request import case_cfg
from .wifi_source import PUBLIC_HIDES

GALLERY_SNR_DB = (2, 4, 6, 8, 10, 12, 16, 25)
GALLERY = {"case": "htmf_bcc_mcs3_l100", "packets": 12, "cfo_hz": 50e3, "seed": 12030}

FRONT = front.Front(
    name="RadioLab", title="RadioLab: a Wi-Fi link you can open and change",
    sentence="A Wi-Fi link simulated packet by packet. Open any block to see inside it, or change its settings.",
    note="On this page the RTL results and the FPGA board results are recordings.",
    description="A Wi-Fi link simulated packet by packet, from the data sent to the data received. Open any block to see its "
                "signals and its Python code, or change its settings. The RTL and FPGA board results are recordings.",
    site="https://radiolab.algosilicon.com",
    picture=("/share.png", server.WEB / "share.png", "RadioLab: the blocks of a simulated Wi-Fi link, joined in a graph"),
    links=(("Source code", "https://github.com/rockyco/RadioLab"),
           ("Recorded version", "https://rockyco.github.io/radiolab-replay/"),
           ("algosilicon.com", "https://algosilicon.com")))


def _key(req: dict) -> str:
    return json.dumps({k: req[k] for k in ("case", "packets", "snr_db", "cfo_hz", "seed")}, sort_keys=True,
                      default=float)


def _norm(req: dict) -> dict:
    return {"case": req["case"], "packets": int(req["packets"]), "snr_db": float(req["snr_db"]),
            "cfo_hz": float(req["cfo_hz"]), "seed": int(req["seed"])}


class RecordedGateway:
    """The gateway client's face over a recorded gallery: ``run`` answers a recorded request, nothing else."""

    def __init__(self, gallery: dict) -> None:
        self.gallery = gallery
        self.runs = {_key(_norm(r["request"])): r["result"] for r in gallery["runs"]}
        self.state = f"recorded {gallery['recorded'][:10]}"
        self.packets_per_s = gallery.get("packets_per_s")
        self.job_wall_s = sum(r["result"].get("wall_s", 0.0) for r in gallery["runs"])

    def run(self, req: dict) -> dict:
        r = self.runs.get(_key(_norm(req)))
        if r is None:
            return {"state": "not in the recorded gallery", "rows": [], "same_input": None, "input_sha256": None,
                    "rtl_label": None, "passed": None, "wall_s": 0.0}
        return copy.deepcopy(r)

    def session(self) -> dict:
        return {"state": self.state}

    def trace(self, req: dict, stages="all") -> dict:
        return {"state": "live RTL traces need an invitation"}

    def product(self) -> dict:
        return {**self.gallery["product"], "gallery": self.gallery["points"]}


def board_frames(path: Path):
    """The recorded board view messages, as the PS server sent them (4-byte LE length, then the message)."""
    data = Path(path).read_bytes()
    i = 0
    while i < len(data):
        (n,) = struct.unpack_from("<I", data, i)
        yield data[i + 4:i + 4 + n]
        i += 4 + n


REFERENCE_LOCAL_ONLY = ("the open-source reference receiver runs only on your own machine, where you install its "
                        "plugin; the hosted demo does not run it")


CHAIN_LOCAL_ONLY = ("composing a chain runs on your own machine (the desktop application or the demo you run "
                    "yourself); the hosted demo shows its chain and checks yours, as it refuses uploads")


class PublicApp:
    """One visitor's session: a Live over the recorded gallery (and the board replay), its own cache."""

    def __init__(self, root: Path, gallery: dict | None, board: Path | None, local: bool = False,
                 chain: dict | None = None) -> None:
        """``local``: the desktop application on the user's own machine, where uploads (an image, a video, the
        webcam) are safe and a reference receiver plugin installed there is offered; hosted, both are off."""
        self.dir = Path(tempfile.mkdtemp(prefix="v-", dir=root))
        rtl = None
        if gallery:
            gw = RecordedGateway(gallery)
            rtl = (gw, gw.product())
        self.live = Live(self.dir, {"tx": {"packets": GALLERY["packets"]}}, rtl=rtl,
                         board=(lambda: board_frames(board)) if board else None,
                         allow_upload=local,     # hosted, uploads wait for the public tier's hardened front
                         reference=local,        # an open-source plugin runs on the user's own machine only
                         chain=chain)            # the operator's --chain (default: the link's own)
        self.local = local
        if not local:   # the page lists it and shows why, as it does the other refusals
            self.live.refused_backends = {"reference": REFERENCE_LOCAL_ONLY}
            self.live.expose_errors = False      # hosted: an unexpected error's text stays in the log
            self.live.label_ids = False          # hosted: a build id is said in words, in the tooltip too
            self.live.vetted_note = None         # hosted: a preset says its title, never the server's settings
        self.factory, self.next_run, self.cancel = self.live.factory, self.live.next_run, self.live.cancel

    def control(self, cmd: dict) -> dict:
        if not self.local and (cmd.get("block"), cmd.get("param"), cmd.get("value")) == ("rx", "backend", "reference"):
            return {"state": "refused", "message": REFERENCE_LOCAL_ONLY}
        return self.live.control(cmd)

    def api(self, method: str, path: str, query: dict):
        if path == "/api/rx/trace":
            return 403, {"state": "refused", "message": "live RTL traces need an invitation"}
        if (method, path) == ("POST", "/api/chain") and not self.local:
            return 403, {"state": "refused", "message": CHAIN_LOCAL_ONLY}
        out = self.live.api(method, path, query)
        if path == "/api/source" and not self.local and out and out[0] == 200:
            return 200, curate.public(out[1], PUBLIC_HIDES)   # hosted: no comment, docstring, tuned number, qualname,
                                                              # path or request glue
        if path == "/api/rx/graph" and not self.local and out and out[0] == 200:
            return 200, {**out[1], "traces": False}   # hosted: no RTL trace is offered, so the page says no lease
        return out

    def close(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)


# -- recording the data (operator side) ---------------------------------------------------------------------
class _Recorder:
    def __init__(self, client) -> None:
        self.client, self.log = client, []

    def __getattr__(self, name):
        return getattr(self.client, name)

    def run(self, req: dict) -> dict:
        r = self.client.run(req)
        if r["state"] == "ok":
            self.log.append({"request": _norm(req), "result": r})
        return r


def record_gallery(args) -> int:
    try:
        from ..backends.rtl import GatewayClient
    except ImportError as e:   # the open edition carries no gateway client: AlgoSilicon's hosted RTL is reached with its invitation kit
        raise SystemExit(f"--rtl-origin needs AlgoSilicon's hosted-gateway client, which this edition does not carry ({e})")
    client = GatewayClient(args.rtl_origin, args.invitation)
    client.activate()
    product = client.product()
    rec = _Recorder(client)
    cfg = case_cfg(GALLERY["case"])
    tx = {k: cfg[k] for k in ("format", "mcs", "coding", "length")}
    snrs = list(args.snr_db or GALLERY_SNR_DB)
    with tempfile.TemporaryDirectory() as tmp:
        live = Live(Path(tmp), {"tx": {**tx, "packets": GALLERY["packets"]},
                                "channel": {"snr_db": snrs[0], "cfo_hz": GALLERY["cfo_hz"], "seed": GALLERY["seed"]},
                                "rx": {"backend": "rtl"}}, rtl=(rec, product))
        for snr in snrs[1:]:
            res = live.control({"cmd": "set", "block": "channel", "param": "snr_db", "value": snr})
            print(json.dumps({"snr_db": snr, "state": res["state"], "message": res["message"][:120]}), flush=True)
    label = W.label(cfg)
    out = {"what": "a recorded sweep of the hosted Wi-Fi RX gateway (RTL simulated in Verilator): per-packet verdicts "
                   "against the sent bytes, the input hash and the RTL label; no RTL, no traces",
           "recorded": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
           "product": product, "packets_per_s": client.packets_per_s,
           "points": {"tx": tx, "packets": GALLERY["packets"], "snr_db": snrs, "cfo_hz": GALLERY["cfo_hz"],
                      "seed": GALLERY["seed"], "label": f"{label}, {GALLERY['packets']} packets, CFO "
                                                         f"{GALLERY['cfo_hz'] / 1e3:g} kHz, seed {GALLERY['seed']}"},
           "runs": rec.log}
    missing = [s for s in snrs if not any(r["request"]["snr_db"] == float(s) for r in rec.log)]
    Path(args.out).write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps({"runs": len(rec.log), "missing_snr_db": missing, "out": str(args.out)}))
    return 1 if missing else 0


def render_board(args) -> int:
    try:
        from ..board import ps_server, records, replay
        from ..board.judge import load_payloads
        from .wifi_board import ModelViews, merge
    except ImportError as e:   # the open edition carries the rendered board run (board_run3.views), not the board code
        raise SystemExit(f"render-board needs the board's PS code, which this edition does not carry ({e})")
    leg = Path(args.leg)
    table = load_payloads(leg / "frames.json", replay._passes(leg, None))

    def board():
        for view, header, body in ps_server.messages(records.read_path(leg), table,
                                                     ps_server.recorded_label(leg, args.build)):
            yield protocol.encode(view, {**header, "label": args.label} if view == "session" else header, body)
    n = 0
    with open(args.out, "wb") as fh:          # with the model views of each matched frame (its own TX pass)
        for data in merge(board(), ModelViews(leg) if (leg / "stream.bin").exists() else None):
            fh.write(struct.pack("<I", len(data)) + data)
            n += 1
    print(json.dumps({"messages": n, "bytes": Path(args.out).stat().st_size, "out": str(args.out)}))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m radiolab.demos.wifi_public", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("record-gallery")
    g.add_argument("--rtl-origin", required=True)
    g.add_argument("--invitation", type=Path, required=True)
    g.add_argument("--snr-db", type=int, nargs="*", default=None)
    g.add_argument("--out", type=Path, required=True)
    b = sub.add_parser("render-board")
    b.add_argument("--leg", type=Path, required=True)
    b.add_argument("--build", required=True)
    b.add_argument("--label", required=True, help="the session label, with the run's date (the host's clock)")
    b.add_argument("--out", type=Path, required=True)
    s = sub.add_parser("serve")
    s.add_argument("--gallery", type=Path, default=None)
    s.add_argument("--board", type=Path, default=None)
    s.add_argument("--port", type=int, default=8095)
    release.add_argument(s)
    server.add_argument(s)
    catalogue.add_argument(s)
    s.add_argument("--rate", type=float, default=1.0)
    s.add_argument("--cache", type=Path, default=None, help="where visitor sessions keep their caches")
    s.add_argument("--max-visitors", type=int, default=8)
    s.add_argument("--session-lifetime", type=float, default=Visitors.SESSION_S,
                   help="a visitor session's lifetime in seconds, its age following its client (a private audit instance runs longer)")
    s.add_argument("--max-sets", type=int, default=Visitors.MAX_SETS,
                   help="a visitor's change limit per 10 s (a private audit instance sets faster; the deployed unit keeps it)")
    s.add_argument("--stream-idle-s", type=float, default=None,
                   help="a paused or silent stream's bound (default the server's IDLE_S; for a private audit instance)")
    s.add_argument("--chain", type=Path, default=None, help="a chain file (radiolab.chain/1) in place of the link's own")
    args = ap.parse_args(argv)
    if args.cmd == "record-gallery":
        return record_gallery(args)
    if args.cmd == "render-board":
        return render_board(args)
    gallery = json.loads(args.gallery.read_text()) if args.gallery else None
    root = args.cache or Path(tempfile.mkdtemp(prefix="radiolab-public-"))
    root.mkdir(parents=True, exist_ok=True)
    chain = W.chain_arg(ap, args.chain)
    visitors = Visitors(lambda vid: PublicApp(root, gallery, args.board, chain=chain), max_visitors=args.max_visitors,
                        session_s=args.session_lifetime, stream_idle_s=args.stream_idle_s,
                        max_sets=args.max_sets)
    mounts = {}
    # beside the gallery, with no option of its own: the unit's command stays one that the release before also takes
    beside = args.gallery.parent / "wlansync" if args.gallery else None
    if beside is not None and (beside / "gallery.json").is_file():
        from . import wlansync_public
        mounts = wlansync_public.mount(beside, root, visitors)
    from . import starlink_public
    mounts |= starlink_public.mount(root, visitors)        # {} without its wheel, so this too needs no option of the unit's
    where = {m.demos.body["current"]: at.strip("/") + "/" for at, m in mounts.items()}
    menu = [{"id": Live.DEMO, "url": "../"}, *({"id": d, "url": "../" + at} for d, at in where.items())]
    mounts = {at: replace(m, demos=catalogue.Page(m.demos.body["current"], menu)) for at, m in mounts.items()}      # every other page served here
    demos = (catalogue.page(s, args.demos, Live.DEMO) if args.demos or not mounts else      # a bad --demos stops here
             catalogue.Page(Live.DEMO, [{"id": d, "url": at} for d, at in where.items()]))
    print(json.dumps({"mounts": sorted(mounts), "gallery_points": len(gallery["runs"]) if gallery else 0, "board": bool(args.board)}),
          file=sys.stdout, flush=True)
    serve(None, "127.0.0.1", args.port, args.rate, loop=True, visitors=visitors, updates=args.updates_from,
          demos=demos, front=FRONT, moved=front.moved_from(FRONT.site), mounts=mounts, **server.options(args))
    return 0


if __name__ == "__main__":
    sys.exit(main())
