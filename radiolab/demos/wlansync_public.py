# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The public tier of the Wi-Fi sync demo, served at ``/wlansync/`` beside the Wi-Fi demo (``wifi_public``).

``math``   WLAN_Sync's own Python model, computed here for each visitor.
``rtl``    a recorded gallery: a fixed set of settings run once through the RTL generated from WLAN_Sync's HLS C++. The
           gallery keeps only what the RTL returned and the digest of its input; the model beside it, the limits and the
           verdicts are computed here on the same input. Another setting says it was not recorded and names the nearest.
``board``  none, and the page says so.

    python -m radiolab.demos.wlansync_public record --wlansync DIR --record FILE --rtl-build DIR --out gallery.json

``DATA`` names the files a served directory holds; ``mount`` gives the server its page, or None without that directory.
"""
from __future__ import annotations

import argparse
import copy
import datetime
import json
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np

from ..views import front, server
from ..views.visitors import Visitors
from . import catalogue
from . import wlansync_judge as J
from . import wlansync_local as L
from . import wlansync_rtl as R
from .wlansync import Wlansync

AT = "/wlansync"
DATA = {"model": "WLAN_Sync", "record": "sweep-record.json", "gallery": "gallery.json"}
SNR_DB, CFO_HZ = (3, 6, 10, 15, 20, 40), (-500e3, -200e3, 0.0, 200e3, 500e3)    # the sweep recorded beside the presets
RTL_KEEPS = ("index", "status", "status_text", "packet_rtl", "cfo_rtl_hz", "coarse_cfo_rtl_hz", "delay_clocks", "err_db",
             "err_db_whole", "samples_rtl")          # what came from the RTL's run; the model's side is computed here
NEAR = "recorded:"                               # a gallery setting's name on the presets' path
NO_UPLOAD = "this page takes no files: its input is made here from the settings"

FRONT = front.Front(
    name="RadioLab: Wi-Fi sync", title="RadioLab: how a Wi-Fi receiver finds a packet",
    sentence="A receiver must find where a packet starts and remove its carrier frequency offset (CFO). "
             "Open the Sync block to see each step, or change the noise and the offset.",
    note="On this page the model runs for you; the RTL results are recordings of a simulation. There is no FPGA board run.",
    description="How a Wi-Fi receiver finds a packet and removes its carrier offset, step by step, with the open source "
                "WLAN_Sync model and recorded results of the RTL built from it.",
    site="https://radiolab.algosilicon.com" + AT,
    picture=("/share.png", server.WEB / "share.png", "RadioLab: the blocks of a simulated Wi-Fi link, joined in a graph"),
    links=(("WLAN_Sync source code", "https://github.com/rockyco/WLAN_Sync"),
           ("RadioLab source code", "https://github.com/rockyco/RadioLab"),
           ("algosilicon.com", "https://algosilicon.com")))


def _norm(req: dict) -> dict:
    return {"captures": int(req["captures"]), "seed": int(req["seed"]), "start": int(req["start"]),
            "packet": bool(req["packet"]), "snr_db": float(req["snr_db"]), "cfo_hz": float(req["cfo_hz"])}


def _key(req: dict) -> str:
    return json.dumps(_norm(req), sort_keys=True)


def _said(req: dict) -> str:
    return (f"SNR {req['snr_db']:g} dB, CFO {req['cfo_hz'] / 1e3:g} kHz" + ("" if req["packet"] else ", no packet"))


class Recorded:
    """The rtl callable of the profile over a gallery: a recorded setting's RTL rows, or that it was not recorded."""

    words = "a recorded simulation of the RTL built from WLAN_Sync's HLS C++"
    timed, who, recorded = "the recorded RTL simulation, when it was run", "the recorded RTL", None

    def __init__(self, gallery: dict) -> None:
        self.date = str(gallery["recorded"])[:10]
        self.runs = {_key(r["request"]): r for r in gallery["runs"]}

    def nearest(self, req: dict, most: int = 3) -> list[dict]:
        far = lambda r: (r["packet"] != req["packet"], abs(r["snr_db"] - req["snr_db"]) / 5            # noqa: E731
                         + abs(r["cfo_hz"] - req["cfo_hz"]) / 100e3)
        return sorted((r["request"] for r in self.runs.values()), key=far)[:most]

    def __call__(self, req: dict) -> dict:
        req = _norm(req)
        run = self.runs.get(_key(req))
        out = {"rows": [], "input_sha256": None, "passed": None, "tolerance": None, "tolerance_source": None,
               "rtl_label_public": None, "wall_s": 0.0}
        if run is None:
            near = self.nearest(req)
            r = near[0]
            others = [f"{what} {r[k]}" for k, what in (("captures", "captures"), ("seed", "seed"), ("start", "packet position"))
                      if r[k] != req[k]]
            return {**out, "state": "not recorded", "nearest": near, "plain": "the RTL was not recorded at this setting. Nearest recorded: "
                    + "; ".join(_said(n) for n in near) + (f" (with {', '.join(others)})" if others else "")}
        return {**out, "rows": copy.deepcopy(run["rows"]), "input_sha256": run["input_sha256"], "wall_s": run["wall_s"],
                "state": "ok", "plain": None}


class PublicSync(Wlansync):
    """The sync demo as anyone may use it: no files, no error text, no build id; the RTL is the gallery's."""

    RELEASE_NOTES = "radiolab"                   # the page's version button, as the Wi-Fi demo's
    PRESET_KEEPS_BACKEND = True                  # every preset is in the gallery
    expose_errors = label_ids = False
    vetted_note = None

    asked: dict = {}                             # the recorded setting being run now (apply_preset), never listed

    def presets(self) -> dict[str, dict]:
        return {**super().presets(), **self.asked}

    def apply_preset(self, name):
        """A preset, or a recorded setting by the name ``header_extra`` gave it (the page's nearest-recorded buttons)."""
        req = {NEAR + _key(r["request"]): r["request"] for r in getattr(self.rtl, "runs", {}).values()}.get(name)
        if req is None:
            return super().apply_preset(name)
        self.asked = {name: {"title": f"recorded setting, {_said(req)}", "settings": {
            b: {k: req[k] for k in self.DEFAULTS[b] if k in req} for b in ("source", "channel")}}}
        try:
            return super().apply_preset(name)
        finally:
            self.asked = {}

    def header_extra(self, hdr: dict, backend: str) -> None:
        super().header_extra(hdr, backend)
        res = getattr(self.session, "rtl", None) if backend == "rtl" else None
        hdr["nearest"] = [{"name": NEAR + _key(r), "label": _said(r)} for r in (res or {}).get("nearest") or []]

    def recorded(self, backend: str) -> bool:
        return backend == "rtl" or super().recorded(backend)

    def _rtl_run(self, run, req: dict) -> None:
        """The recorded RTL rows beside the model computed here; rows of another input are never drawn."""
        res = self.rtl(req)
        res["same_input"] = None if res["input_sha256"] is None else res["input_sha256"] == self.V.request_sha256(req)
        if res["same_input"] is False:
            res.update(rows=[], state="another input", plain="the recording was made on another input, so it is not shown")
        run.rtl = res
        for cap, row in zip(run.caps, res["rows"]):
            t, truth = cap["taps"], cap["truth"]
            ok = t["refused"] is None
            row.update(model_status=J.model_code(self.record, t["refused"]), model_status_text=t["refused"] or "ok",
                       packet_model=t.get("packet") if ok else None, cfo_model_hz=t["fine_hz"] if ok else None,
                       start_true=truth["start"], packet_true=truth["packet"], cfo_true_hz=truth["cfo_hz"],
                       has_packet=truth["start"] is not None, complete=truth["complete"],
                       expected_status=J.expected_code(self.record, truth["start"]) if self.record else None,
                       samples_model=L._int16(np.asarray(t["out"]) / L.FULL_SCALE, self.gallery_frac)
                       if ok and len(t["out"]) >= R.SHOWN else None)
            cap["rtl"] = row
            cap["judge_rtl"] = J.judge_rtl(self.record, req["snr_db"], req["cfo_hz"], row, truth["start"])

    gallery_frac = 0


def recorded_live(cache: Path, gallery: Path, wlansync=None, record=None) -> PublicSync:
    """The same demo on one's own machine (``wlansync serve --rtl-gallery``): no public page, so no release panel."""
    held = json.loads(Path(gallery).read_text())
    live = PublicSync(cache, wlansync=wlansync, record=record, rtl=Recorded(held))
    live.gallery_frac, live.RELEASE_NOTES = int(held["out_frac"]), None
    return live


class PublicApp:
    """One visitor's sync session, with a cache of its own."""

    def __init__(self, root: Path, data: Path, gallery: dict) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="s-", dir=root))
        self.live = PublicSync(self.dir, wlansync=data / DATA["model"], record=data / DATA["record"], rtl=Recorded(gallery))
        self.live.gallery_frac = int(gallery["out_frac"])
        self.factory, self.next_run, self.cancel = self.live.factory, self.live.next_run, self.live.cancel

    def control(self, cmd: dict) -> dict:
        if cmd.get("cmd") != "set":
            return {"state": "refused", "message": NO_UPLOAD}
        return self.live.control(cmd)

    def api(self, method: str, path: str, query: dict):
        if method == "POST" and path != "/api/chain/preset":
            return 403, {"state": "refused", "message": NO_UPLOAD}
        return self.live.api(method, path, query)

    def close(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)


def mount(data: Path | None, root: Path, visitors: Visitors) -> dict[str, server.Mount]:
    """{AT: the sync demo's page} over ``visitors``' one registry; {} without a gallery in ``data`` (the open repository
    keeps other files of the same name there). A gallery whose model or record is broken stops the server."""
    if data is None or not (Path(data) / DATA["gallery"]).is_file():
        return {}
    data = Path(data)
    gallery = json.loads((data / DATA["gallery"]).read_text())
    probe = PublicApp(root, data, gallery)          # the model and the pinned record load, or the server says why
    try:
        if probe.live.missing or probe.live.no_record:
            raise RuntimeError(f"{data}: {probe.live.missing or probe.live.no_record}")
    finally:
        probe.close()
    return {AT: server.Mount(visitors.seat("wlansync", lambda vid: PublicApp(root, data, gallery)),
                             catalogue.Page("wlansync", [{"id": "wifi", "url": "../"}]), FRONT)}


# -- recording the gallery (operator side) ---------------------------------------------------------------------
def requests(record: dict) -> list[dict]:
    """The settings recorded, once each: every preset, SNR_DB at the start's CFO, CFO_HZ at the start's SNR."""
    from .wlansync_views import setting_presets
    d = Wlansync.DEFAULTS
    base = {**d["source"], **d["channel"]}
    sets = [{**base, **p["settings"].get("source", {}), **p["settings"].get("channel", {})}
            for p in setting_presets(record, d).values()]
    sets += [{**base, "snr_db": s} for s in SNR_DB] + [{**base, "cfo_hz": c} for c in CFO_HZ]
    return list({_key(s): _norm(s) for s in sets}.values())


def record_gallery(args) -> int:
    record = J.load(args.record)
    rtl = L.Local(args.wlansync, args.rtl_build, args.record)
    want = record["build"]["rtl"]
    if rtl.state != "active":
        raise SystemExit(f"nothing recorded: {L.plain(rtl.state)}")
    if L.rtl_digest(rtl.rtl) != (want["sha256"], want["files"]):
        raise SystemExit("nothing recorded: this RTL is not the build the sweep record names")
    runs = []
    rtl(requests(record)[0])                    # builds the simulator, so no recorded time holds a build
    for req in requests(record):
        got = rtl(req)
        print(json.dumps({"request": req, "state": got["state"], "passed": got["passed"]}), flush=True)
        if got["state"] != "ok":
            raise SystemExit(f"nothing written: {got['plain']}")
        runs.append({"request": req, "input_sha256": got["input_sha256"], "wall_s": got["wall_s"],
                     "rows": [{k: r[k] for k in RTL_KEEPS} for r in got["rows"]]})
    args.out.write_text(json.dumps({
        "what": "what the RTL generated from WLAN_Sync's HLS C++ returned in simulation, with the digest of each input",
        "recorded": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "rtl_sha256": want["sha256"], "wlansync_commit": record["build"]["wlansync_commit"],
        "out_frac": rtl.R.OUT_FRAC, "runs": runs}) + "\n")
    print(json.dumps({"runs": len(runs), "out": str(args.out)}))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m radiolab.demos.wlansync_public", description=__doc__.splitlines()[0])
    g = ap.add_subparsers(dest="cmd", required=True).add_parser("record")
    for name in ("--wlansync", "--record", "--rtl-build", "--out"):
        g.add_argument(name, type=Path, required=True)
    return record_gallery(ap.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
