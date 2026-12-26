# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Satellite internet downlink: a satellite passes overhead at 27,000 km/h, and a receiver finds, follows and reads its signal.

    python -m radiolab.demos.starlink serve [--port 8131]        (RADIOLAB_STARLINK names the checkout with the models)
"""
from __future__ import annotations

import os

os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")

import copy
import inspect
import shutil
import tempfile
import time
from pathlib import Path

from ..core import Block, Graph, Port
from ..flow import analyzer, jpeg_repair, media
from ..flow.knobs import _num
from ..flow.live import Live
from ..flow.setting_presets import SettingPresets
from ..models import starlink as SAT
from . import starlink_rtl as RTL
from . import starlink_views as V

ROOT = Path(__file__).resolve().parents[1]
PICTURE = ROOT.parent / "vectors" / "starlink" / "station_large.jpg"      # its source and terms: SOURCE.json there
WORD, WORDS = 1024, 36                     # bytes a codeword, codewords a frame
STEP_S, SAMPLE_HZ = 10, 480e6
FILLER = 0x55


def frame_data(blob: bytes) -> tuple[list[bytes], bytes]:
    """The picture's pieces, and the frame's bytes: one piece a codeword with its number and check, filler after them."""
    pieces = media.fragments(blob, WORD - media.OVERHEAD)
    if len(pieces) > WORDS:
        raise ValueError(f"the picture needs {len(pieces)} codewords; a frame holds {WORDS}")
    data = b"".join((media.lab_header(0) + p).ljust(WORD, bytes([FILLER])) for p in pieces)
    return [p[media.HDR_LEN:-media.CRC_LEN] for p in pieces], data.ljust(WORD * WORDS, bytes([FILLER]))


def computed(link, data: bytes, s: dict, geometry: dict, snr: float) -> tuple[dict, dict]:
    """The frame as it reaches the receiver, and what the receiver makes of it: fixed by the settings ``s`` alone."""
    channel = link.through(link.build(data), geometry, snr, s["clock_ppm"], 1000 * s["seed"] + s["at"], s["on"])
    return channel, link.receive(channel["y"])


class Run:
    """One frame at one moment of the pass; the core reads ``graph``, ``backends`` and ``run`` of it."""

    def __init__(self, graph, wall_s: float, backend: str = "math", **facts) -> None:
        self.graph, self.backends, self.facts = graph, {"find": backend}, facts
        self.run = {"packets": 1, "wall_s": wall_s, "packets_per_s": 1 / wall_s if wall_s else None}

    def set_backend(self, block: str, backend: str) -> None:
        self.backends[block] = backend

    def process(self) -> None:
        """Computed at construction."""


def _none(frames, **params):
    return []


class Starlink(SettingPresets, Live):
    """A satellite internet downlink in the Ku band: the demo in the browser."""
    SERIES, DEMO = "0.3", "starlink_ku"
    SOURCE, CHAIN_EDIT, FIXED_FRONT = True, False, ()
    PRESET_KEEPS, INSIDES, BACKEND_BLOCK, CAPTURE_BLOCK, LOOP_PARAM = ("views",), (), "find", "sky", ("sky", "at")
    TITLES = {"picture": "Picture", "frame": "Frame builder", "sky": "Satellite pass", "find": "Find the frame", "follow": "Follow the signal", "symbols": "Data symbols",
              "headers": "Header check", "words": "Error correction", "shown": "Picture received", "arrival": "Arrival and shift"}
    VIEWS = {"picture": ["media"], "frame": ["segments"], "sky": ["plan", "timeline", "estimates", *analyzer.VIEWS], "find": ["profile", "estimates"], "follow": ["profile", "estimates"],
             "symbols": ["constellation", "estimates"], "headers": ["segments", "estimates"], "words": ["segments", "profile", "estimates"], "shown": ["media", "estimates"], "arrival": ["timeline", "estimates"]}
    GROUPS = {b: "Receiver" for b in ("find", "follow", "symbols", "headers", "words")}
    DEFAULTS = {**{b: {} for b in TITLES}, "sky": {"at": -160, "altitude_km": 550, "snr_db": 9.0, "clock_ppm": 0, "on": True, "seed": 1}, "find": {"backend": "math"},
                "views": {**analyzer.DEFAULTS, "nfft": 256}}
    STORY = "A satellite passes overhead at 27,000 km/h with a picture on board; watch how much of it arrives as it climbs and sinks"
    RTL_LABEL = "The RTL's results come from a simulation of the RTL made beforehand on these 37 frames, not from a board and not from a satellite; replayed, not real time"
    ELSEWHERE = "The whole demo runs at radiolab.algosilicon.com/starlink. Independent work, not affiliated with SpaceX"      # said where the models are absent
    LABEL = "Computed on the model, then replayed; not real time"

    def __init__(self, cache_dir: Path, values: dict | None = None, board=None) -> None:
        self.link = SAT.link()
        self.kept = RTL.stored() if self.link else None
        self.blob = PICTURE.read_bytes()
        self.pieces, self.data = frame_data(self.blob)
        values = {b: {k: v for k, v in kv.items() if k in self.DEFAULTS[b]} for b, kv in (values or {}).items() if b in self.DEFAULTS}
        super().__init__(cache_dir, values, board)
        self._build()

    # -- the run ------------------------------------------------------------------------------------------------
    def _compute(self, values: dict, session=None, name: str = "session"):
        t0, s = time.perf_counter(), values["sky"]
        geometry = SAT.pass_at(s["altitude_km"], s["at"])
        snr = s["snr_db"] - geometry["loss_db"]
        channel, received = self._frame(s, geometry, snr, name) if self.link else (None, None)
        backend, asked = values["find"]["backend"], None
        if backend == "rtl":
            entry, why = RTL.look_up(self.kept, s, channel["y"])
            asked = {"why": why}
            received = received if why else RTL.overlay(self.kept, entry, received)
        g = self._graph()
        took = (channel or {}).get("took_s") or time.perf_counter() - t0      # a frame kept from before says what computing it took
        return g, Run(g, took, backend, rtl=asked, geometry=geometry, snr_db=snr, on=s["on"], clock_ppm=s["clock_ppm"], channel=channel, received=received, blob=self.blob, data=self.data,
                      pieces=self.pieces, spare=WORDS - len(self.pieces), curve=V.curve(s["altitude_km"]), views=self.VIEWS, threshold=self.link.THRESHOLD if self.link else None)

    def _frame(self, s: dict, geometry: dict, snr: float, name: str) -> tuple[dict, dict]:
        return computed(self.link, self.data, s, geometry, snr)

    def _graph(self) -> Graph:
        g, chain = Graph(), ["picture", "frame", "sky", "find", "follow", "symbols", "headers", "words", "shown"]
        port = lambda k, b: Port(k, "c64", SAMPLE_HZ) if b in ("frame", "sky") else Port(k, "f32" if b in ("find", "follow", "symbols") else "u8")      # noqa: E731
        for a, b in zip([None] + chain, chain):
            g.add(Block(b, [port("in", a)] if a else [], [port("out", b)] if b != "shown" else [], {"math": _none}, {}))
        g.add(Block("arrival", [port("in", "follow")], [], {"math": _none}, {}))
        for a, b in [*zip(chain, chain[1:]), ("follow", "arrival")]:
            g.connect(f"{a}.out", f"{b}.in")
        return g

    def declared(self) -> dict:
        """The received picture's job is to equal the sent one: equality is success, never a copied panel."""
        return {"shown": {"reproduces": ["picture"]}}

    def running_preset(self) -> str | None:
        """The preset the settings are; the moment of the pass, which moves by itself, is not one of them."""
        core = lambda vals: {k: v for k, v in vals["sky"].items() if k != "at"}      # noqa: E731
        now = core(self.values)
        return next((n for n, p in self.presets().items() if {**core(self.start_values), **p["settings"].get("sky", {})} == now), None)

    def next_values(self) -> dict:
        """The satellite moves on by 10 s with every frame, and comes round again after the pass."""
        values = copy.deepcopy(self.values)
        at = values["sky"]["at"] + STEP_S
        values["sky"]["at"] = at if at <= V.SPAN_S else -V.SPAN_S
        return values

    def extra_backends(self) -> list[str]:
        return ["rtl"] if self.kept else []

    def recorded(self, backend: str) -> bool:
        """The RTL's results are stored ones, also before a frame has been looked up; one with no stored result is computed."""
        return backend == "rtl" and not (self.session.facts["rtl"] or {}).get("why")

    def timed(self, run: dict, backend: str):
        return None if backend == "rtl" or not self.link else super().timed(run, backend)      # how fast this page looks a result up says nothing of the RTL

    def rebuild_for(self, backend: str) -> bool:
        return True                        # the results shown are looked up when the frame is computed

    def next_run(self, backend: str | None = None):
        """The pass moves on under rtl as it does under math; the frames there have their results already."""
        with self.lock:
            if (backend or self.session.backends["find"]) == "rtl" == self.session.backends["find"] and time.monotonic() - self._advanced >= 1.0:
                self._advanced = time.monotonic()
                self.advance(self.next_values())
        return super().next_run(backend)

    # -- the knobs ----------------------------------------------------------------------------------------------
    def knobs(self, backend: str) -> dict:
        s = self.values["sky"]
        snr = _num("snr_db", "signal to noise, 550 km overhead", "float", 0, 20, 0.5, s["snr_db"], "dB")
        snr["note"] = "for a satellite 550 km straight above; more distance lowers it, less raises it"
        clock = _num("clock_ppm", "receiver clock error", "int", -100, 100, 1, s["clock_ppm"], "ppm")
        clock["note"] = "+ : the clock runs slow, so every frequency reads high, 11 kHz for each ppm, and the frame seems shorter"
        sky = [_num("at", "moment of the pass", "int", -V.SPAN_S, V.SPAN_S, STEP_S, s["at"], "s from overhead"), snr, _num("altitude_km", "orbit height", "int", 340, 1200, 10, s["altitude_km"], "km"),
               clock, {"name": "on", "label": "satellite sends", "type": "bool", "value": s["on"]}, _num("seed", "noise pattern", "int", 1, 99, 1, s["seed"])]
        views = [{**k, "unit": "steps"} if k.get("unit") == "packets" else k for k in analyzer.knobs(self.values["views"])]
        return {**{b: [] for b in self.TITLES}, "views": views, "sky": sky}

    def _apply(self, block: str, param: str, value) -> list[str]:
        if block == "views":
            return []
        self._build()
        names = list(self.TITLES)
        return names[names.index(block):]

    def setting_presets(self) -> dict[str, dict]:
        sets = [("overhead", "a pass overhead", {}, "no picture while the satellite is low over the horizon; it comes in as the satellite climbs and stays whole for most of the pass. Open Satellite pass to change the signal, the orbit or the clock"),
                ("strong", "strong signal", {"snr_db": 18.0}, "enough to spare for the whole pass"),
                ("weak", "weak signal", {"snr_db": 4.0}, "the frame is still found and followed for longer, but data gets through only for about a minute on each side of overhead"),
                ("lost", "too weak for data", {"snr_db": 1.0}, "near the top of the pass the frame is found and followed, but every codeword is lost"),
                ("clock", "receiver clock far off", {"clock_ppm": 80, "snr_db": 14.0}, "with the satellite's own shift added, the frequency is outside what the receiver can measure: nothing is read until the satellite is overhead and the shift turns. Such a clock also stretches the frame, and the receiver follows that"),
                ("low_orbit", "lower orbit", {"altitude_km": 340}, "closer, so stronger, and faster: the shift turns more quickly, and the picture holds down to a lower height over the horizon"),
                ("silent", "satellite silent", {"on": False}, "noise only: nothing is found")]
        if not self.link:                                     # only what the pass itself shows
            sets = [(k, t, v, "the satellite's distance, its speed and the frequency shift they cause") for k, t, v, _ in sets if k in ("overhead", "low_orbit")]
        return {k: {"title": t, "order": i, "description": d, "settings": {"sky": v} if v else {}} for i, (k, t, v, d) in enumerate(sets)}

    # -- the session --------------------------------------------------------------------------------------------
    def view_state(self, state: dict, views: dict) -> dict:
        if not state:
            state.update(analyzer.accumulators(views))
        return state

    def header_extra(self, hdr: dict, backend: str) -> None:
        asked = self.session.facts["rtl"] if backend == "rtl" else None
        shown = asked is not None and not asked["why"]                 # RTL results are on screen, not only asked for
        hdr["unit"], hdr["panels"], hdr["note_knobs"] = "step", V.PANELS_RTL if shown else V.PANELS, True
        hdr["bases"], hdr["stream_of"] = (["model", "RTL"], "RTL results, simulated beforehand") if shown else (["model"], "model, no RTL result at these settings" if asked else "model")
        said = self.RTL_LABEL if shown else ("No RTL result at these settings. " if asked else "") + self.LABEL
        hdr["label"] = f"{self.STORY}. Our own generated signal on a simulated pass; independent work, not affiliated with SpaceX. {said}" if self.link else f"Satellite internet downlink: {SAT.ABSENT}. {self.ELSEWHERE}"
        hdr["backend_title"] = "math: the model, computed now. " + ("rtl: what the RTL made of the same frames, simulated in advance for the pass as it starts; every view says which of the two it shows. " if self.kept else "") + "No board run."

    def block_note(self, name: str, backend: str) -> str | None:
        return V.note(name, self.session.facts)

    def emit(self, session, views, state):
        views = {**analyzer.DEFAULTS, **(views or {})}
        return V.emit(session, views, self.view_state(state, views))

    # -- the Code tab -------------------------------------------------------------------------------------------
    CODE = {"picture": [frame_data, media.fragments, media.lab_header], "sky": [SAT.distance, SAT.pass_at], "shown": [V.pieces_of, media.app_check, jpeg_repair.repair]}
    RUNS = "The Python this block runs."
    DRAWN = "This is only how the page draws the block's result. The code that computes the result, AlgoSilicon's model or its RTL, is not shown."

    def api(self, method: str, path: str, query: dict):
        if (method, path) != ("GET", "/api/source"):
            return None
        block = (query.get("block") or [""])[0] if isinstance(query.get("block"), list) else query.get("block", "")
        if block not in self.TITLES:
            return 404, {"error": "no code for that block"}
        fns, said, note = (self.CODE[block], "the Python it runs", self.RUNS) if block in self.CODE else (V.DRAWS[block], "how its result is drawn", self.DRAWN)
        parts = []
        for fn in map(inspect.unwrap, fns):
            lines, at = inspect.getsourcelines(fn)
            parts.append({"name": fn.__name__, "file": "radiolab/" + Path(inspect.getsourcefile(fn)).resolve().relative_to(ROOT).as_posix(), "start": at, "end": at + len(lines) - 1, "code": "".join(lines)})
        return 200, {"title": f"{self.TITLES[block]}: {said}", "whose": f"{said} (read-only)", "note": note, "parts": parts}


class App:
    """One visitor's session: the demo with a cache of its own. It takes a setting or a preset, nothing else."""
    NOT_TAKEN = "this page takes a setting or a preset, nothing else"

    def __init__(self, root: Path, make=Starlink) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="v-", dir=root))
        self.live = make(self.dir)
        self.live.expose_errors = self.live.label_ids = False      # an unexpected error's text and a build id stay in the log
        self.factory, self.next_run, self.cancel = self.live.factory, self.live.next_run, self.live.cancel

    def control(self, cmd: dict) -> dict:
        return self.live.control(cmd) if cmd.get("cmd") == "set" else {"state": "refused", "message": self.NOT_TAKEN}

    def api(self, method: str, path: str, query: dict):
        if method == "POST" and path != "/api/chain/preset":
            return 403, {"state": "refused", "message": self.NOT_TAKEN}
        return self.live.api(method, path, query)

    def close(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)


def main(argv=None) -> int:
    import argparse
    from . import catalogue
    from ..views.server import serve
    from ..views.visitors import Visitors
    ap = argparse.ArgumentParser(prog="python -m radiolab.demos.starlink", description=Starlink.__doc__)
    sp = ap.add_subparsers(dest="cmd", required=True).add_parser("serve", help="the demo in the browser, on this machine only")
    sp.add_argument("--port", type=int, default=8131)
    sp.add_argument("--rate", type=float, default=1.0)
    sp.add_argument("--cache", type=Path, default=None, help="where the visitors' sessions keep their caches")
    sp.add_argument("--max-visitors", type=int, default=8)
    sp.add_argument("--session-lifetime", type=float, default=Visitors.SESSION_S, help="how long one visitor's session lasts, in seconds")
    sp.add_argument("--max-sets", type=int, default=Visitors.MAX_SETS, help="a visitor's changes in 10 s (a private check instance takes more)")
    catalogue.add_argument(sp)
    args = ap.parse_args(argv)
    page = catalogue.page(ap, args.demos, Starlink.DEMO)
    root = args.cache or Path(tempfile.mkdtemp(prefix="radiolab-starlink-"))
    root.mkdir(parents=True, exist_ok=True)
    visitors = Visitors(lambda vid: App(root), max_visitors=args.max_visitors, session_s=args.session_lifetime, max_sets=args.max_sets)      # one visitor's setting never moves another's page
    serve(None, "127.0.0.1", args.port, args.rate, loop=True, visitors=visitors, demos=page, notes=False)
    return 0


if __name__ == "__main__":
    from radiolab.demos.starlink import main as _main
    raise SystemExit(_main())
