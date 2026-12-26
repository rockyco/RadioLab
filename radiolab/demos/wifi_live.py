# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The live Wi-Fi flowgraph: the fixed chain tx -> channel -> rx -> compare with knobs per block.

``Live`` holds the knob values and one Session. ``control({"cmd": "set", "block", "param", "value"})`` validates
the value against the knob spec (a refusal names its reason), applies it and re-runs the graph from that block
downstream: a TX knob re-records, a channel knob is a processing param (the TX recording is replayed, never
recomputed), an RX backend re-runs rx and compare (the channel comes from the cache), a view knob re-streams the
views alone. ``factory(backend)`` streams the session message (the graph with ports, edges, knobs and the views
each block shows) and then every packet's views (``wifi_views``).

Under ``rtl`` (a hosted gateway) the TX and channel are the gateway's request recipe (``wifi_rtl``): a TX or
channel change rebuilds the requests, the TX combinations the gateway does not offer are greyed with the reason,
and requests stay within the gateway's per-request packet bound. Under ``board`` the TX and channel knobs are
greyed: a recorded board run replays what it captured, and a live board (``board_live``, ``board_live.LiveBoard``)
sends its own fixed TX pass over the air, live only while a board session runs and said "off" otherwise.

A chain may leave out the MAC blocks and the composite channel (``OPTIONAL``): without ``mac`` the source's octets
are the PSDUs (no FCS), without ``mac_rx`` nothing is kept after compare, and the channel may be split into its
impairments (wifi_channel_blocks); the knobs of a block the chain leaves out are refused, and the channel's views
are drawn on the block that feeds the receiver. ``compare`` stays: the run's rows are its output.

Without the receiver model (a clone: ``wifi_stages.AVAILABLE`` False) the session message gives the rx block no
views and ``wifi_stages.NOTE`` instead (its views are the model's under every backend), and the compare block the
same under math (under rtl and board its rows are the backend's own and stay).
"""
from __future__ import annotations

import copy
import time
from pathlib import Path

from ..backends import reference as R
from ..core.session import Session
from ..flow import live as flow
from ..flow.live import RECORDED_RUN  # noqa: F401  (kept importable here)
from ..models.wifi import configs
from . import wifi_media as M

OWN_LINK = ("math", "reference")   # the backends that decode this link's own TX: its source and MAC run under them
NO_MAC_MEDIA = "an image or a video travels in 802.11 frames: this chain has no mac block"
SOURCE_SAYS = {"random": "random data", "prbs": "a PRBS", "pattern": "a byte pattern", "text": "ASCII text"}
MEDIA_MATH_ONLY = ("image and video sources run under math and reference for now: under rtl the RTL run sends its own random "
                   "payloads, and on the board a source becomes the TX pass of the next session")

from . import wifi as W
from . import wifi_knobs as K
from . import wifi_glance as G, wifi_stages, wifi_views
from ..views import protocol
from .wifi_request import NOT_IN_CATALOGUE, NotInCatalogue, case_id, in_catalogue

VIEWS = {"source": ["raster"], "mac": ["segments"], "tx": ["envelope", "spectrum", "bytes"],
         "channel": ["spectrum", "waterfall", "persistence"], "rx": ["constellation", "correlation", "estimates"],
         "compare": ["packets", "bytes"], "mac_rx": ["tiles"]}
WITHHELD = {"rx": ["envelope"], "compare": ["bytes"]}   # a noted block's glance: the samples at the receiver's
                                                        # input, the payload sent (wifi_views.messages: withheld)
BOARD_LACKS = {"rx": ["estimates"], "compare": ["bytes"]}   # views a board run never sends: never offered there
SLOT_VIEWS = ["spectrum"]                               # a chain's slot component: its output's spectrum
TITLES = {"source": "Source", "mac": "MAC TX", "tx": "TX-PHY (802.11 a/n/ac)", "channel": "Channel", "rx": "RX-PHY",
          "compare": "Compare", "mac_rx": "MAC RX"}
MEDIA_BLOCKS = ("source", "mac", "compare", "mac_rx")   # the media views: the frame as sent, as the MAC cut it,
                                                       # as the MAC rebuilt it (wifi_views.messages)
IMAGE_GLANCE = ("source", "mac", "mac_rx")
# Check (a), 0d2 (radiolab.flow.copies): MAC TX carries the source's bytes, framed: its image glance is the source's
# picture with its MPDU cut marked over it, labelled (passthrough); compare and MAC RX rebuild the source's frame, so
# equality with it is their success, labelled "equals Source (decoded)" and any difference flagged (reproduces)
DECLARES = {"mac": {"passthrough": {"of": "source"}}, "compare": {"reproduces": {"of": "source"}},
            "mac_rx": {"reproduces": {"of": "source"}}}
CACHE_MAX_BYTES, CACHE_KEEP_S = flow.CACHE_MAX_BYTES, flow.CACHE_KEEP_S


def chain_faults(chain) -> list[str]:
    """The faults a Live would refuse ``chain`` with, found without building one (a command line checks its --chain
    at startup, before any visitor's Live exists)."""
    from . import wifi_blocks
    probe = Live.__new__(Live)
    probe.REGISTRY = wifi_blocks.REGISTRY
    return probe.chain_faults(chain)

# the RX constellation is the software model's under every backend (wifi_rtl, wifi_board): its caption names what it was
# computed from where another receiver did the decoding
DRAWN_FROM = {"rtl": "Software model, simulated input: computed from the simulated channel's output, not read from the RTL.",
              "board": "Software model, simulated input: the sent frame through a simulated channel, not what the board received."}


class Live(flow.Live):
    """The Wi-Fi profile over the flow core (radiolab.flow.live): its blocks, knobs, runs and views."""
    SERIES = "0.3"
    DEMO = "wifi"                                          # its entry in catalogue.DEMOS
    RELEASE_NOTES = "radiolab"                             # radiolab/releases.json, the release panel's (/api/release)
    DEFAULTS, TITLES, VIEWS = K.DEFAULTS, TITLES, VIEWS
    edition = "open" if wifi_stages.OPEN else None         # the open textbook receiver's runs pin their own digests
    SOURCE = True                                          # wifi_inside answers /api/source (the page's </>)
    INSIDES = ("rx", "mac", "mac_rx")                      # the blocks that open into their stages (wifi_inside)
    OPTIONAL = ("mac", "channel", "mac_rx")              # a chain may leave these out (the class docstring)
    REQUIRED_EXTRA = {"compare": "TAPS: the run's per-packet rows (the packets view, the run digest) are "
                                 "compare.result"}
    BACKEND_BLOCK, CAPTURE_BLOCK, LOOP_PARAM = "rx", "channel", ("channel", "seed")
    UNSENT_ROWS = (W.NO_RX,)                              # no receiver here: compare sends no row (wifi_views)
    PRESETS = (Path(__file__).with_name("chains"), "wifi_preset_")   # chains/wifi_preset_<name>.json (README: Presets)
    PRESET_KEEPS = ("views",)
    rtl = upload = None                             # class defaults: a Live built for its knob logic alone has them
    ref = ref_rx = None
    allow_upload = True
    media = property(lambda self: self.__dict__.get("_media") or self.__dict__.setdefault("_media", M.builtin()),
                     lambda self, v: self.__dict__.__setitem__("_media", v))

    def __init__(self, cache_dir: Path, values: dict | None = None, rtl=None, board=None, board_live: bool = False,
                 board_log: Path | None = None, allow_upload: bool = True, reference: bool = True,
                 chain: dict | None = None) -> None:
        """``rtl`` = (gateway client, product) adds the rtl backend; ``board`` = a callable returning the board
        relay's messages adds the board backend: a recorded run, or with ``board_live`` the PS view server followed
        while a board session runs (each connection's counts appended to ``board_log``). ``reference`` offers the
        open-source reference receiver where its plugin is installed on this machine (never beside a gateway, and
        a hosted service passes False or sets RADIOLAB_REF_RX=none). ``chain`` = a chain file's content (schema
        radiolab.chain/1, the kinds of wifi_blocks) in place of the link's own (chains/wifi_link.json)."""
        super().__init__(cache_dir, values, board, board_live, board_log)
        from . import wifi_blocks
        self.REGISTRY, self.default_chain = wifi_blocks.REGISTRY, wifi_blocks.default_chain()
        self.use_chain(self.default_chain if chain is None else chain)
        self.rtl = rtl
        self.ref = self._find_reference() if reference else None
        self.refused_backends = {}   # {backend: why}: listed on the page, refused with this text when picked
        self.media, self.upload, self.allow_upload = M.builtin(), None, allow_upload   # the TX source data
        self.offer = None
        if rtl is not None:
            from .wifi_verdicts import max_packets
            client, product = rtl
            self.offer = {"state": client.state, "cases": {c["id"]: max_packets(product, c["id"])
                                                           for c in product.get("cases", [])}}
            if product.get("gallery"):      # a recorded RTL gallery: rtl only at its recorded points
                self.offer["gallery"] = product["gallery"]
        self._build()
        from .wifi_inside import Inside
        self.inside = Inside(self)      # the RX sub-graph's views; RTL traces in memory only, inside a lease

    # -- the graph ----------------------------------------------------------------------------
    def _requests(self, values: dict | None = None) -> list[dict]:
        from .wifi_request import split_requests
        values = values or self.values
        tx, ch = values["tx"], values["channel"]
        why = self.not_offered(tx)
        if why is not None:                         # never a request the RTL run cannot name (wifi_request)
            raise NotInCatalogue(why)
        case = case_id(K.tx_cfg(tx))
        req = {"case": case, "packets": int(tx["packets"]), "snr_db": float(ch["snr_db"]),
               "cfo_hz": float(ch["cfo_hz"]), "seed": int(ch["seed"])}
        if float(ch["delay_spread_ns"]):            # multipath rides in the request only when there is some
            req["delay_spread_ns"] = float(ch["delay_spread_ns"])
        return split_requests(req, self.offer["cases"].get(case, 1))

    def reuse_session(self) -> bool:
        return self.rtl is None

    def not_offered(self, tx: dict | None = None) -> str | None:
        """Why the RTL run cannot take the TX settings ``tx`` (default: the current ones), in words, or None: a
        configuration outside the request catalogue (wifi_request.GRID) or one the gateway does not offer."""
        cfg = K.tx_cfg(tx or self.values["tx"])     # in words, never the case id nor the service (review 5)
        if in_catalogue(cfg) and case_id(cfg) in (self.offer or {}).get("cases", {}):
            return None
        return (f"{NOT_IN_CATALOGUE}: the RTL run offers no {cfg['format']} MCS {cfg['mcs']} {cfg['coding']} case of "
                f"{cfg['length']} octets")

    def switch_refused(self, backend: str) -> str | None:
        """A switch to rtl at TX settings the RTL run does not offer (a preset's or a chain's) is refused with the
        reason the rx backend knob greys it with; a recorded gallery snaps to its own points instead."""
        if backend != "rtl" or self.offer is None or self.offer.get("gallery"):
            return None
        return self.not_offered()

    def own_run(self, backend: str) -> str | None:
        if backend == "rtl" and (self.offer or {}).get("gallery"):
            return "The RTL results here are recordings at settings of their own, not a preset's."
        return super().own_run(backend)

    def extra_backends(self) -> list[str]:
        return (["rtl"] if self.rtl is not None else []) + ([R.NAME] if self.ref is not None else [])

    @staticmethod
    def _find_reference() -> dict | None:
        """{cmd, about, label} of the reference plugin installed here, or None (absent, or its --about fails)."""
        cmd = R.command()
        if cmd is None:
            return None
        try:
            info = R.about(cmd)
        except R.ReferenceFailed:
            return None
        return {"cmd": cmd, "about": info, "label": R.label(info)}

    def media_frames(self, values: dict) -> list[bytes] | None:
        """The JPEG frames the source sends under an image or video; None under random data."""
        src = values["source"]
        if src["data"] not in W.MEDIA_SOURCES:
            return None
        if src["media"] == "upload" and self.upload is not None and self.upload[0] == src["data"]:
            return self.upload[1]
        named = self.media.get(src["data"])
        if not named:                       # the webcam has no built-in set: its frames come from the page
            raise ValueError(f"the {src['data']} has sent no frames yet")
        return named.get(src["media"]) or next(iter(named.values()))

    def shows_media(self, values: dict | None = None) -> bool:
        values = values or self.values
        return values["rx"]["backend"] in OWN_LINK and values["source"]["data"] in W.MEDIA_SOURCES

    def media_info(self, values: dict) -> dict:
        frames = self.media_frames(values)
        n = M.packets_for(frames, K.tx_cfg(values["tx"])) if frames else None
        return {"image": list(self.media["image"]), "video": list(self.media["video"]),
                "upload": self.upload[0] if self.upload else None, "allow_upload": self.allow_upload,
                "max_bytes": M.UPLOAD_MAX_BYTES, "max_frames": M.UPLOAD_MAX_FRAMES, "packets": n,
                "no_mac": None if self.present("mac") else NO_MAC_MEDIA,
                "why": None if frames is None else f"{len(frames)} frame(s), {sum(map(len, frames))} B of JPEG"}

    def _compute(self, values: dict, session=None, name: str = "session"):
        """(graph, session) recorded and processed at ``values``; ``session`` reused when given, else a new one
        (recorded under ``name``). Reads nothing of self but the fixed graph wiring, so it can run ahead."""
        tx, ch, src = values["tx"], values["channel"], values["source"]
        backend = values["rx"]["backend"]
        cfg = K.tx_cfg(tx)
        psdu = configs.psdu_length(cfg)
        has_mac = self.present("mac")
        frames = self.media_frames(values) if backend in OWN_LINK else None
        if frames is not None and not has_mac:
            raise ValueError(NO_MAC_MEDIA)
        framing = W.KIND[values["mac"]["framing"]] if backend in OWN_LINK and has_mac else "FCS only"
        if frames is not None:              # an image or a video: its JPEG frames, in the MAC's fragments
            n = M.packets_for(frames, cfg)
            if n > M.MAX_PACKETS:
                raise ValueError(f"this {src['data']} needs {n} packets at {cfg['length']} B; at most "
                                 f"{M.MAX_PACKETS}: choose a smaller one")
            source = {"kind": src["data"], "packets": [], "media": [f.hex() for f in frames]}
        else:                               # packet i: its own random data and channel draw from seed + i
            size = (psdu - 4 if framing == "FCS only" else M.capacity(cfg)) if has_mac else psdu
            kind = src["data"] if backend in OWN_LINK else "random"
            source = {"kind": kind, "media": [],
                      "packets": [{"seed": int(ch["seed"]) + i, "size": size} for i in range(int(tx["packets"]))]}
            if kind != "random":
                source.update({k: src[k] for k in ("pattern", "prbs", "prbs_seed")})
        link = {"source": source, "mac": {"kind": framing, "cfg": cfg}, "mac_rx": {"kind": framing}}
        if (self.rtl is not None and frames is None and framing == "FCS only" and source["kind"] == "random"
                and self.front_default()):
            # the gateway's request recipe: random data with its FCS is what the gateway sends, byte for byte
            self.recipe = "gateway"
            from .wifi_verdicts import rtl_graph
            requests = self._requests(values)
            graph = rtl_graph(self.rtl[0], requests, self.chain_graph())
            if self.ref is not None:
                from .wifi_reference import attach
                self.ref_rx = attach(graph, self.ref["cmd"])
            scenario = {**link, "tx": {"requests": requests, "gap": int(tx["gap"])}, "channel": {"requests": requests},
                        "rx": self.stages(values)}
        else:
            self.recipe = "model"
            graph = session.graph if session is not None and self.rtl is None else self.chain_graph()
            session = session if self.rtl is None else None
            if self.ref is not None:
                from .wifi_reference import attach
                self.ref_rx = attach(graph, self.ref["cmd"])
            scenario = {**link, "tx": {"gap": int(tx["gap"]), **({} if has_mac else {"cfg": cfg})},
                        "channel": {k: ch[k] for k in ("snr_db", "cfo_hz", "delay_spread_ns", "seed")},
                        "rx": self.stages(values), **self._split_seeds(values)}
        names = {b.name for b in graph.order()}
        scenario = {b: p for b, p in scenario.items() if b in names}      # a block the chain leaves out: no params
        if session is None:
            session = Session(graph, {}, self.cache_dir, taps={**W.TAPS, "spectrum": self.rx_input()})
        session.set_backend("rx", backend if backend in self.backends() and backend != "board" else "math")
        session.record(scenario, name)
        session.process()
        return graph, session

    def _split_seeds(self, values: dict) -> dict:
        """The seeded impairment blocks (wifi_channel_blocks.SEEDED) move with the loop as the channel seed does:
        each at its chain seed + (the channel seed - its default), so the loop draws new noise every run."""
        from . import wifi_channel_blocks as CB
        off = int(values["channel"]["seed"]) - int(K.DEFAULTS["channel"]["seed"])
        out = {}
        for b in (self.chain or {}).get("blocks", []):
            if b["kind"] in CB.SEEDED:
                base = b.get("params", {}).get("seed", self.REGISTRY.get(b["kind"]).params["seed"])
                out[b["name"]] = {"seed": (int(base) + off) % 2_147_483_647}
        return out

    def rx_input(self) -> str:
        """The endpoint feeding the receiver: the signal the RX inside views and the channel's views read."""
        dst = f"{self.BACKEND_BLOCK}.in"
        return next((e["src"] for e in (self.chain or {}).get("edges", []) if e["dst"] == dst), "channel.out")

    def view_block(self) -> str | None:
        """The block the channel's views (spectrum, waterfall, persistence) are drawn on: the channel, else the block
        that feeds the receiver (none when that is the TX itself)."""
        if self.present("channel"):
            return "channel"
        b = self.rx_input().split(".")[0]
        return None if b == "tx" else b

    def stages(self, values: dict | None = None) -> dict:
        """The RX stage knobs the math receiver runs at: the knob values under math, else the defaults (the RTL
        build fixes them, and the model run beside the RTL must be the same receiver)."""
        rx = (values or self.values)["rx"]
        if rx.get("backend", "math") != "math":
            return dict(wifi_stages.DEFAULTS)
        return {k: rx.get(k, d) for k, d in wifi_stages.DEFAULTS.items()}

    def _snap_gallery(self) -> bool:
        """Under a recorded gallery, move the knobs to its nearest recorded point; True when anything moved."""
        g = (self.offer or {}).get("gallery")
        if not g:
            return False
        before = copy.deepcopy(self.values)
        self.values["tx"].update({**{k: g["tx"][k] for k in ("format", "mcs", "coding", "length")},
                                  "packets": g["packets"]})
        ch = self.values["channel"]
        ch.update({"snr_db": min(g["snr_db"], key=lambda s: abs(s - float(ch["snr_db"]))),
                   "cfo_hz": g["cfo_hz"], "seed": g["seed"], "delay_spread_ns": 0.0})
        return self.values != before

    # -- what the browser draws -----------------------------------------------------------------
    def knobs(self, backend: str) -> dict:
        values = {**self.values, "rx": {**self.values["rx"], "backend": backend}}
        locked = (K.LIVE_BOARD if self.board_live else K.RECORDED) if backend == "board" else None
        spec = K.spec(values, self.backends(), self.offer, locked, self.media_info(values))
        spec = {b: k for b, k in spec.items() if b == "views" or self.present(b)}   # a block left out: no knobs
        if backend == "rtl":                     # board: every TX knob is already greyed with the board's reason
            for k in spec["source"] + spec.get("mac", []):
                if not k.get("locked"):
                    k["locked"] = MEDIA_MATH_ONLY
        if backend == "board" and self.board_live is not None:    # the stage knobs: the board's build, not a recording
            for k in spec["rx"]:
                if k.get("locked") == K.RECORDED:
                    k["locked"] = K.LIVE_BOARD_BUILD
        if self.offer is not None:
            why = (f"the RTL run is {self.offer['state']}" if self.offer["state"] != "active" else self.not_offered())
            if why and not self.offer.get("gallery"):
                spec["rx"][0]["disabled"]["rtl"] = why
            g = self.offer.get("gallery")
            if g and backend == "rtl":
                fixed = f"recorded RTL gallery: {g['label']}"
                for k in spec["tx"] + spec.get("channel", []):
                    if k["name"] != "snr_db":
                        k["locked"] = fixed
                snr = next(k for k in spec["channel"] if k["name"] == "snr_db")
                snr.clear()
                snr.update({"name": "snr_db", "label": "SNR", "type": "enum", "allowed": list(g["snr_db"]),
                            "value": float(self.values["channel"]["snr_db"]), "unit": "dB", "disabled": {}, "nearest": True,
                            "note": "the recorded points; live RTL runs need an invitation"})
        return spec

    def noted(self, backend: str) -> tuple[set, str | None]:
        """Without the receiver model (a clone) rx shows the note, and compare too under math. Under reference rx
        shows the plugin's source and licence: it gives bytes, no views."""
        if backend == R.NAME and self.ref is not None:
            return {"rx"}, self.ref["label"]
        return (set() if wifi_stages.AVAILABLE else {"rx"} | ({"compare"} if backend == "math" else set()),
                wifi_stages.NOTE)

    def block_views(self, name: str, backend: str) -> list[str]:
        """The glance first (flow.live's contract): a noted block's what this backend shows (WITHHELD), a slot
        component its output's spectrum, the block feeding the receiver the channel's views; an image is the
        glance of the blocks whose data it is (IMAGE_GLANCE), else last."""
        if name in self.noted(backend)[0]:
            return list(WITHHELD[name])
        media = self.shows_media({**self.values, "rx": {"backend": backend}})
        own = VIEWS["channel"] if name == self.view_block() and name != "channel" else []
        views = (VIEWS.get(name) or ([] if own else SLOT_VIEWS)) + own
        if backend == "board":   # a panel the board's stream never fills would stand empty ("basis none")
            views = [v for v in views if v not in BOARD_LACKS.get(name, ())]
        if name in MEDIA_BLOCKS and media:   # the image is the glance where it is the block's data; compare keeps its grid
            views = ["media"] + views if name in IMAGE_GLANCE else views + ["media"]
        return views

    def block_note(self, name: str, backend: str) -> str | None:
        """The caption under a data block's glance: what the block does to the data (its first sentence, under the
        node's glance), then, on a media block without its image view (random data, or a backend whose run is random
        data), why there is no image."""
        said = self._does(name, backend)
        if said is None:
            return None
        media = self.shows_media({**self.values, "rx": {"backend": backend}})
        note = said[:1].upper() + said[1:] + ("." if media or name not in MEDIA_BLOCKS else f". {self._no_image(backend)}")
        if name == "rx" and backend == "math" and wifi_stages.STAGE_NOTE:    # which receiver decodes, in plain words
            note += f" {wifi_stages.STAGE_NOTE}"
        return note

    def _no_image(self, backend: str) -> str:
        data = self.frame_form(backend)["data"]    # the backend's own source, never the knob's on a recording
        why = (f"the {backend} run carries its recorded test data" if data == "recorded" else
               f"the source sends {SOURCE_SAYS[data]}" if data == self.values["source"]["data"] and data in SOURCE_SAYS
               else f"the {backend} run carries random data")
        return f"No image in this run: {why}."

    def _sends_media(self, src: dict) -> str:
        """What an image, video or camera source sends: its JPEG frames, all of them each run, each behind the lab app
        header in image_link fragments."""
        try:
            frames = self.media_frames(self.values)
        except ValueError:                  # a camera that has captured nothing yet
            frames = None
        what = {"image": "the image", "video": "the video clip", "webcam": "the page's camera"}[src["data"]]
        size = f" ({len(frames)} frame(s), {sum(map(len, frames))} B of JPEG)" if frames else ""
        each = "its latest capture each run" if src["data"] == "webcam" else "every frame each run, from frame 1"
        return (f"{what} as JPEG{size}, {each}: a frame behind the lab app header (FRAME, its number) in image-link "
                "fragments, one MSDU each")

    def frame_form(self, backend: str) -> dict:
        """What ``backend``'s PSDU really carries (the session header's ``frame``): its framing, whether it ends in an
        FCS, its length in octets (None: each recorded frame says its own) and where its data comes from (``data``:
        the source knob's choice, ``random`` or ``recorded``). math and reference run this link's own MAC and source;
        rtl the gateway's recipe, random data and its FCS; board the gateway's test PSDUs as recorded."""
        if backend == "board":
            return {k: G.BOARD_FRAME[k] for k in ("framing", "fcs", "data")} | {"length": None}
        own = backend in OWN_LINK
        framing = W.KIND[self.values["mac"]["framing"]] if own else "FCS only"
        return {"framing": framing, "fcs": True, "length": configs.psdu_length(K.tx_cfg(self.values["tx"])),
                "data": self.values["source"]["data"] if own else "random"}

    def _does(self, name: str, backend: str) -> str | None:
        form = self.frame_form(backend)
        framing = form["framing"]
        src = self.values["source"]
        if name == "source":
            data = form["data"]             # each backend's own source (review 5): the board's is its recording
            if data == "recorded":
                return G.BOARD_FRAME["source"]
            if data in W.MEDIA_SOURCES:
                return self._sends_media(src)
            return {"prbs": f"{src['prbs']} from register seed {src['prbs_seed']}, one stream across the "
                                   "packets, LSB first",
                           "pattern": f"the byte pattern {src['pattern']}, one frame a packet",
                           "text": "an ASCII sample, repeated, one frame a packet"}.get(
                data, "random octets, one frame a packet, drawn from the channel seed + the packet's index")
        if name in ("mac", "mac_rx") and not form["fcs"]:   # the backend's own frame form, never this link's MAC
            return {"mac": f"the {backend} run's PSDU is {G.BOARD_FRAME['says']}",
                    "mac_rx": f"the {backend} run's PSDUs carry no FCS: each packet is judged by its bytes against the "
                              "bytes sent"}[name]
        if name == "mac":
            return {"FCS only": "the PSDU is the data and its CRC-32 (FCS), nothing else",
                           "802.11 data": "standard 802.11 QoS Data MPDUs (26 B header, FCS): the lab app header (FRAME) and "
                                          "P2V image-link fragments (app layer) in UDP/IPv4 in LLC/SNAP, 802.11-fragmented "
                                          "above the threshold"}[framing]
        if name == "mac_rx":
            return {"FCS only": "keeps a packet's data when its FCS passes, drops it otherwise",
                           "802.11 data": "checks FCS, duplicates and fragments, rebuilds the MSDU, checks IPv4/UDP and the "
                                          "fragment's CRC, places it by the FRAME it carries; drops it otherwise"}[framing]
        return None

    def timed(self, run: dict, backend: str):
        # a math run without the receiver timed the TX and channel only: no compute speed is claimed for it
        if backend == R.NAME:               # the plugin's own wall time over the run, process start included
            return (self.ref_rx.last or {}).get("packets_per_s") if self.ref_rx is not None else None
        return run["packets_per_s"] if wifi_stages.AVAILABLE or backend != "math" else None

    def recorded(self, backend: str) -> bool:
        """The rtl backend over a recorded gallery (the public tier) replays recorded verdicts: never "live"."""
        return (backend == "rtl" and bool((self.offer or {}).get("gallery"))) or super().recorded(backend)

    def header_extra(self, hdr: dict, backend: str) -> None:
        hdr["frame"] = self.frame_form(backend)
        if backend in DRAWN_FROM:
            hdr["drawn_from"] = {"rx": {"constellation": DRAWN_FROM[backend]}}
        if self.refused_backends:
            hdr["refused_backends"] = dict(self.refused_backends)
        if self.ref is not None and backend == R.NAME:
            last = (self.ref_rx.last if self.ref_rx is not None else None) or {}
            hdr["label"] = self.ref["label"] + (f"; decoded {last['decoded']}/{last['packets']} packets"
                                                if last else "")
        if self.rtl is not None and backend == "rtl":   # the RTL build as the gateway states it, same input or not
            from .wifi_verdicts import rtl_summary, session_label
            s = rtl_summary(self.session, self.rtl[0])
            hdr["label"], hdr["backends"]["rtl"] = session_label(s), {"packets_per_s": s["packets_per_s"]}

    _lent: dict = {}        # {(block, param): (the visitor's value, the recorded run's)} while the rtl runs at its own

    def rebuild_for(self, backend: str) -> bool:
        """rtl may run at values of its own (a recorded point, random data); the visitor's come back when it is left,
        but one they changed meanwhile stays as they set it."""
        if backend != "rtl":
            lent, self._lent = self._lent, {}
            for (b, p), (mine, its) in lent.items():
                if self.values[b][p] == its:
                    self.values[b][p] = mine
            return bool(lent)
        was = copy.deepcopy(self.values)
        moved = self._rtl_values()
        self._lent = {(b, p): (v, self.values[b][p]) for b, kv in was.items() for p, v in kv.items() if self.values[b][p] != v}
        return moved

    def replaced(self) -> None:
        self._lent = {}                    # a preset's values stand: nothing of the visitor's comes back over them
        super().replaced()

    def _rtl_values(self) -> bool:
        own = (self.values["source"]["data"], W.KIND[self.values["mac"]["framing"]]) != ("random", "FCS only")
        if own:                            # the rtl recipe sends random data with its FCS (MEDIA_MATH_ONLY)
            self.values["source"]["data"], self.values["mac"]["framing"] = "random", W.RAW
        return self._snap_gallery() or own

    def set_block_params(self) -> None:
        for name, v in self.stages().items():   # the stage knobs under math, the defaults beside the RTL
            self.session.set_param("rx", name, v)

    def next_values(self) -> dict:
        """Packet i draws seed + i, so the next run's seed is one batch on: new noise and channel realisations."""
        values = copy.deepcopy(self.values)
        ch = values["channel"]
        ch["seed"] = (int(ch["seed"]) + int(values["tx"]["packets"])) % 2_147_483_647
        return values

    _next_values = next_values

    def emit(self, session, views, state):
        present = [b.name for b in session.graph.order()]
        withheld, _ = self.noted(session.backends[self.BACKEND_BLOCK])
        slots = tuple(n for n in present if n not in VIEWS and n != self.view_block())
        return wifi_views.messages(session, int(self.values["tx"]["gap"]), views, state, self.shows_media(),
                                   channel=self.view_block(), present=set(present), withheld=withheld, slots=slots,
                                   absent=wifi_stages.NOTE.split(". ")[0].rstrip("."))

    def board_derived(self, data: bytes):
        """Source, MAC and MAC RX glances on a board run (wifi_glance.board), for the blocks this chain holds."""
        for view, h, body in G.board(*protocol.decode(data)):
            if self.present(h["block"]):
                yield protocol.encode(view, h, body)

    def view_state(self, state: dict, views: dict) -> dict:
        return wifi_views.view_state(state, views)

    # -- the browser's commands ---------------------------------------------------------------
    def api(self, method: str, path: str, query: dict):
        """The chain routes (flow.Live.chain_api), then the inside views (wifi_inside)."""
        return self.chain_api(method, path, query) or self.inside.api(method, path, query)

    def command(self, block: str, param: str, value) -> dict | None:
        return self._upload(param, value) if block == "source" and param in ("upload", "camera") else None

    def settle(self, block: str) -> list[str]:
        return K.settle(self.values) if block in ("source", "mac", "tx") else []

    def _upload(self, param: str, value) -> dict:
        """The browser's image or video (JPEG frames it encoded), or its camera's frames: checked whole, then sent
        as the TX source."""
        with self.lock:
            if not self.allow_upload:
                return {"state": "refused", "message": "uploads are off on this server"}
            if self.session.backends["rx"] not in OWN_LINK:
                return {"state": "refused", "message": MEDIA_MATH_ONLY}
            try:
                kind, frames = M.upload(value)
            except ValueError as e:
                return {"state": "refused", "message": f"{param}: {e}"}
            t0, old, old_upload = time.perf_counter(), copy.deepcopy(self.values), self.upload
            self.upload = (kind, frames)
            self.values["source"].update(data=kind, media="upload")
            notes = K.settle(self.values)
            try:
                self._build()
            except Exception as e:
                self.values, self.upload = old, old_upload
                return {"state": "refused", "message": f"{self._title('source')}: upload refused: {e}"}
            msg = (f"{self._title('source')}: uploaded {kind}, {len(frames)} frame(s), {sum(map(len, frames))} B: re-ran "
                   f"{self.titles(self.downstream('source'))} ({time.perf_counter() - t0:.2f} s)")
            return {"state": "ready", "message": "; ".join([msg] + notes), "restart": True}

    def _apply(self, block, param, value) -> list[str]:
        if block == "views":
            return []
        if block == "rx":
            if param == "backend":
                self.session.set_backend("rx", value)
            for name, v in self.stages().items():    # a stage knob; and on a backend change, the stages it runs at
                self.session.set_param("rx", name, v)
            self.session.process()
            return self.downstream("rx")
        if block in ("source", "mac", "tx") or self.rtl is not None or (block, param) == ("channel", "seed"):  # the seed moves the payloads
            self._build()
            return self.downstream("source")
        self.session.set_param(block, param, value)
        self.session.process()
        return self.downstream(block)
