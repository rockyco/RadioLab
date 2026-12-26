# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The live demo loop, application-neutral: knob values, one Session, the browser's commands, the backends, the board.

A profile subclasses ``Live`` and fills in what only it knows (the hooks below); the loop, the run computed ahead,
the cache bound, the views' accumulators, the command path, the backend switch, the session header and the board's
live or recorded stream are the same for every application.

Hooks a profile defines:

    DEFAULTS                       {block: {param: value}}, with a "views" block for the view settings
    TITLES, VIEWS                  {block: title}, {block: [view, ...]} (the first view is the block's glance)
    SERIES                         the flowgraph series the profile was written for (radiolab.release); another refuses
    DEMO                           the profile's id in radiolab.demos.catalogue (the page's Demo menu); none refuses
    INSIDES                        the blocks that open into a stage graph (the profile serves /api/<block>/graph)
    BACKEND_BLOCK                  the block whose backend the page switches (math | rtl | board)
    CAPTURE_BLOCK                  the block a board's capture (spectrum, waterfall) is drawn on
    LOOP_PARAM                     (block, param) the math loop moves by itself each run (not a setting); None: each
                                   loop replays the run, under every backend
    SOURCE, CHAIN_EDIT, LOOP_PINS  the profile serves /api/source (the page's </>); the page may edit the running chain;
                                   a visitor's set of the loop knob pins the stream on it, paused (Play goes on from it)
    _compute(values, session, name) -> (graph, session)   a run recorded and processed at ``values``
    knobs(backend) -> {block: [knob, ...]}                the knob spec the page renders and control validates
    _apply(block, param, value) -> [blocks re-run]        a validated knob change applied to the session
    emit(session, views, state)    the run's view messages (after the session message)
    view_state(state, views)       the views' accumulators in ``state`` (spectrum traces, waterfall, persistence)

Chain hooks (a chain file in place of a graph in code, radiolab.flow.chain):

    REGISTRY                       the block kinds a chain may name (radiolab.flow.registry.Registry)
    REQUIRED_EXTRA                 {block: why} the profile needs beyond the blocks its hooks above name
    OPTIONAL                       the blocks its hooks above name that a chain may leave out (the profile runs
                                   without them, their knobs refused); present, each is of the kind of its name
    FIXED_FRONT                    the backends that run only on the default chain's front (the blocks before
                                   BACKEND_BLOCK): not offered for a chain that changes it
    chain, default_chain           the running chain and the profile's own; _compute builds ``chain_graph()``
    PRESETS, PRESET_KEEPS          (directory, file prefix) of the profile's vetted preset chains (radiolab.flow.presets),
                                   and the value groups a preset leaves as the user set them (the views' settings)

Optional hooks (defaults here): extra_backends, reuse_session, settle, command, rebuild_for, set_block_params,
next_values, advance, noted, block_views, block_note, timed, recorded, header_extra, board_derived (views drawn from a
board's own messages).

The glance contract (``glance_faults``): a block's glance is its first view, drawn in its graph node; every block of
the running chain lists at least one view in every run, whatever the backend or the source. A note (``noted``,
``block_note``, a kind's note) is the glance's caption: its first sentence under the glance, the whole as its
tooltip, never in its place. ``session_header`` refuses a profile that breaks it (``GlanceMissing``, naming the block).
One block is exempt: a coarse stage (``coarse: true``), which a public tier draws with its title and edges alone.

The tier (``public``, set by a public server as it sets ``label_ids``): ``coarse(backend)`` names the blocks a public
tier draws as coarse stages (title, ports and edges; no view, no knob, no note) and ``sendable(view, header)`` says
whether a view message may go out on it; ``_messages`` drops every message ``sendable`` refuses and every message of a
coarse stage. A hand-written profile has no coarse stage and sends every message (its own public curation holds). A
declared profile (``DECLARED``, radiolab.flow.declared) decides both from its points' ``public``.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import sys
import threading
import time
from pathlib import Path

import numpy as np

from .. import release
from ..core import cancel as CX
from ..core.jsonin import parse_json
from ..views import compute, protocol
from ..views.server import PACKET_S
from . import copies as copy_check
from .copies import copy_fault, copy_faults, upstream_of   # noqa: F401  check (a), 0d2: its home is copies
from . import chain as CH
from . import knobs as K
from . import words as W
from . import presets as PR
try:
    from .board import LiveBoard, Unpaced
except ImportError:      # the open edition carries no live board relay: a recorded board run still replays
    LiveBoard = Unpaced = None

RECORDED_RUN = "Board: a recorded run, replayed"
NO_BAND = ("this recording holds no per-sample envelope: it kept only each bin's peak")   # a relayed envelope that is no band (compute.envelope's [2, n]): withheld, never drawn
REPLAY_ENDED = ("the recorded board run ended: its last packet stays on screen; choose another backend, "
                "or replay the recording")
CACHE_MAX_BYTES = 200 << 20        # the block cache's bound while the run loops on new packets
CACHE_KEEP_S = 60.0                 # entries younger than this are never pruned (the run being shown)


class GlanceMissing(ValueError):
    """A profile left a block of its running chain without a view (the glance contract, the module docstring)."""


BUILD_ID = re.compile(r"(?<![\w-])build\d+\w*(?![\w-])", re.I)   # a bitstream's build id (build72d)


def plain_label(label: str, backend: str | None = None) -> tuple[str, list[str]]:
    """A run label in a visitor's words and the build ids it named: "recorded DATE: build72d on" reads "FPGA build of
    DATE on", any other build id "an FPGA build". The ids go to the label's tooltip (the header's ``label_ids``) on a
    private server only (``Live.label_ids``)."""
    ids = BUILD_ID.findall(label)
    if backend == "rtl":        # the rtl backend is a simulation of the RTL: no FPGA took part (review of 0.3.4)
        return BUILD_ID.sub("an RTL simulation", label), ids
    said = re.sub(r"recorded (\d{4}-\d{2}-\d{2}):? " + BUILD_ID.pattern + r" on", r"FPGA build of \1 on", label)
    return BUILD_ID.sub("an FPGA build", said), ids


def _plain(hdr: dict, keep_ids: bool = True) -> dict:
    if hdr.get("label"):
        hdr["label"], ids = plain_label(hdr["label"], hdr.get("backend"))
        if ids and keep_ids:
            hdr["label_ids"] = ids
    return hdr


def glance_faults(blocks: list[dict]) -> list[str]:
    """What the session header's ``blocks`` break of the glance contract: a block without a view, a mini that is not
    its first view. Empty when every block shows a glance."""
    out = []
    for b in blocks:
        name = f"block {b['name']!r} ({b.get('title') or b['name']})"
        if b.get("coarse") and not b.get("views"):
            continue                 # a coarse stage of a public tier: its title and its edges, no glance data
        if not b.get("views"):
            out.append(f"{name} lists no view: its first view is its glance, and a note is the glance's caption, "
                       "never its place")
        elif b.get("mini") != b["views"][0]:
            out.append(f"{name}: its mini {b.get('mini')!r} is not its first view {b['views'][0]!r}")
    return out


class Live:
    SERIES: str | None = None
    DEMO: str | None = None
    DEFAULTS: dict = {}
    TITLES: dict = {}
    VIEWS: dict = {}
    INSIDES: tuple = ()                             # the blocks that open into a stage graph (/api/<block>/graph)
    BACKEND_BLOCK = "rx"
    CAPTURE_BLOCK = "channel"
    LOOP_PARAM = ("channel", "seed")
    SOURCE = False                                  # the session header's "source": /api/source is served here
    CHAIN_EDIT = True                               # the session header's "chain_edit": the page may edit the chain
    LOOP_PINS = False                               # a set of LOOP_PARAM answers "hold": the stream pauses on it
    INSIDE_REFRESH_S = 1.0                          # the open stage's views re-fetched at most this often (s)
    GROUPS: dict = {}                               # {block: the name of the one design it is a part of}, framed together
    board_live = None                               # class default: a Live built for its knob logic alone has it
    REGISTRY = None
    REQUIRED_EXTRA: dict = {}
    OPTIONAL: tuple = ()
    FIXED_FRONT = ("rtl", "board")
    PRESETS: tuple | None = None
    PRESET_KEEPS: tuple = ()
    DECLARED = False                                # a declared profile reads a chain carrying 'kinds'; no other does
    public = False                                  # True on a public tier (the module docstring: coarse, sendable)
    chain = default_chain = None
    preset = None                                   # the preset the running chain came from (None: a chain of the user's)
    recipe = "model"                                # the input recipe of the last run computed (a profile may set another,
                                                    # e.g. a gateway's request recipe); a preset records a digest per recipe
    edition = None                                  # the model edition the runs use where a profile has more than one
                                                    # (None: its own); a preset pins a digest per edition (presets.expected)

    def __init__(self, cache_dir: Path, values: dict | None = None, board=None, board_live: bool = False,
                 board_log: Path | None = None) -> None:
        """``board`` = a callable returning the board relay's messages adds the board backend: a recorded run, or
        with ``board_live`` the PS view server followed while a board session runs (each connection's counts
        appended to ``board_log``). The profile builds the first run (``_build``) once its own state is set."""
        release.require(self.SERIES, f"the profile {type(self).__module__}")
        if not self.DEMO:                               # its catalogue entry: the menu and a deployment name it so
            raise TypeError(f"the profile {type(self).__module__} names no demo (DEMO, its catalogue id)")
        self.values = copy.deepcopy(self.DEFAULTS)
        for block, kv in (values or {}).items():
            self.values[block].update(kv)
        self.start_values = copy.deepcopy(self.values)     # a preset runs from these (its vetted digest is of that run)
        self.settled = copy.deepcopy(self._settings())     # what the running chain was applied at
        self.loop_start = self.values[self.LOOP_PARAM[0]][self.LOOP_PARAM[1]] if self.LOOP_PARAM else None
        self.cache_dir, self.board, self.lock = Path(cache_dir), board, threading.Lock()
        if board and board_live and LiveBoard is None:
            raise RuntimeError("a live board needs the board relay (radiolab.flow.board), which this edition does "
                               "not carry; a recorded board run replays without it")
        self.board_live = LiveBoard(board, board_log) if board and board_live else None
        self._advanced, self._ahead = 0.0, None
        self._over = set()      # the backends whose streams a chain or preset has since replaced (replaced)
        self._views_key, self._views_state, self.views_epoch = None, {}, 0
        self.graph = self.session = None

    # -- the graph ----------------------------------------------------------------------------
    def _build(self) -> None:
        """A new recording: the source runs again (a change upstream of every block's cache)."""
        self._ahead = None                       # a run computed ahead at the old knobs is no longer the next one
        reuse = self.session if self.reuse_session() else None
        self.graph, self.session = self._compute(self.values, reuse)

    def reuse_session(self) -> bool:
        return True

    def extra_backends(self) -> list[str]:
        return []

    def backends(self) -> list[str]:
        out = ["math"] + self.extra_backends() + (["board"] if self.board else [])
        return out if self.front_default() else [b for b in out if b not in self.FIXED_FRONT]

    # -- the chain ----------------------------------------------------------------------------------
    def required(self) -> dict:
        """{block: the hook that names it}: the blocks every chain of this profile must have (of their own kind)."""
        req = {b: "DEFAULTS" for b in self.DEFAULTS if b != "views"}
        req.update({b: "INSIDES" for b in self.INSIDES})
        req.update({self.CAPTURE_BLOCK: "CAPTURE_BLOCK", self.BACKEND_BLOCK: "BACKEND_BLOCK",
                    **({self.LOOP_PARAM[0]: "LOOP_PARAM"} if self.LOOP_PARAM else {})})
        req = {b: why for b, why in req.items() if b not in self.OPTIONAL}
        return {**req, **self.REQUIRED_EXTRA}

    NEEDS = {"DEFAULTS": "the demo's settings start from it", "INSIDES": "it opens to show its stages",
             "LOOP_PARAM": "its knob steps the run on", "CAPTURE_BLOCK": "it holds the run's capture",
             "BACKEND_BLOCK": "it carries the backend choice"}

    def needs(self) -> dict:
        """{block: why the profile needs it, in words}: what a visitor reads where ``required`` names a hook."""
        return {b: self.NEEDS.get(why, "the demo is built on it") for b, why in self.required().items()}

    def chain_faults(self, chain) -> list[str]:
        if isinstance(chain, dict) and "kinds" in chain and not self.DECLARED:
            return [f"a declared chain (it carries 'kinds'): the profile {type(self).__name__} is hand-written and "
                    "reads its own kinds only; open it with the declared profile (radiolab.flow.declared)"]
        found = CH.faults(chain, self.REGISTRY, self.required())
        if found:
            return found
        kinds = {b["name"]: b["kind"] for b in chain["blocks"]}
        return [f"block {n!r} is of kind {kinds[n]!r}: the profile's {n!r} is of kind {n!r} (its knobs and views "
                f"are that kind's); name this block otherwise" for n in self.OPTIONAL if kinds.get(n, n) != n]

    def present(self, block: str) -> bool:
        """``block`` is in the chain the profile runs (every block is, before a chain is set)."""
        return self.chain is None or any(b["name"] == block for b in self.chain["blocks"])

    def absent(self, block: str) -> str:
        """The refusal of a knob of a profile block this chain leaves out."""
        names = [b["name"] for b in self.chain["blocks"]]
        return f"this chain has no {self._title(block)} ({self.titles(names)}): its knobs do not apply"

    def titles(self, names) -> str:
        """Blocks as a visitor reads them: their titles, comma separated."""
        return ", ".join(self._title(n) for n in names)

    def setting(self, spec: dict, block: str, param: str, value) -> str:
        """A knob set, in words: "<block title>: <knob label> set to <value>"."""
        ks = spec.get(block, [])
        return f"{self._title(block)}: {W.knob_label(ks, param)} set to {W.knob_value(ks, param, value)}"

    def use_chain(self, chain: dict) -> None:
        """Before the first run: ``chain`` checked (ChainError names its faults); its params on the profile's knobs."""
        found = self.chain_faults(chain)
        if found:
            raise CH.ChainError(found)
        self.chain = copy.deepcopy(chain)
        self._chain_values(chain)

    def _chain_values(self, chain: dict) -> None:
        for b in chain["blocks"]:
            for p, v in b.get("params", {}).items():
                if p in self.values.get(b["name"], {}):
                    self.values[b["name"]][p] = v

    def chain_graph(self):
        return CH.build(self.chain, self.REGISTRY)

    def front_default(self, chain: dict | None = None) -> bool:
        chain = chain or self.chain
        if chain is None or self.default_chain is None:
            return True
        return CH.front(chain, self.BACKEND_BLOCK) == CH.front(self.default_chain, self.BACKEND_BLOCK)

    label_ids = True        # False (a public server): a run label's build ids never reach the page, nor its tooltip
    expose_errors = True    # False (a public server): an unexpected error is logged and answered with GENERIC
    GENERIC = "the change could not be made"
    _stale = False          # a cancelled change left the session half run: the next stream rebuilds it

    # what an open block's stages say when there is nothing to draw, in a visitor's words (never an exception's text)
    NO_STAGE_SAMPLES = ("the board sends its verdicts and spectra, not each stage's samples: switch Backend to math "
                        "or rtl to see the stages on a packet")
    UNAVAILABLE = "this view is not available for that packet or stage (it may belong to an earlier run): pick another"

    _streaming = None       # the backend the last stream opened on (a board stream leaves the session's as it was)

    def streaming(self) -> str:
        """The backend whose packets the page shows: the last stream's, else the session's."""
        return self._streaming or self.session.backends[self.BACKEND_BLOCK]

    def stage_samples(self, backend: str) -> str | None:
        """None when this session holds the stage samples of ``backend``'s packets (an open block's stages draw
        them); else why not, the sentence its stages show. Default: a board's packets are computed on the board."""
        return self.NO_STAGE_SAMPLES if backend == "board" else None

    def unavailable(self, what: str, e: Exception) -> str:
        """The page's text for a request the session cannot answer (a packet or stage it does not hold): always the
        visitor sentence ``UNAVAILABLE``, the exception's own text in the log only."""
        print(f"radiolab: {what}: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        return self.UNAVAILABLE

    def failed(self, what: str, e: Exception) -> str:
        """The refusal text of an unexpected error ``e`` in ``what``: its type and text, or (``expose_errors`` off)
        ``GENERIC`` with the detail in the log only."""
        if self.expose_errors:
            return f"{what}: {type(e).__name__}: {e}"
        print(f"radiolab: {what}: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        return f"{what}: {self.GENERIC}"

    def set_chain(self, chain) -> dict:
        """Check ``chain``, then run on it: a new session (the stream restarts). Refused with its faults."""
        found = self.chain_faults(chain)
        if found:
            return {"state": "refused", "message": "; ".join(found), "faults": found}
        with self.lock:
            t0, old = time.perf_counter(), (self.chain, copy.deepcopy(self.values), self.graph, self.session)
            self.chain = copy.deepcopy(chain)
            if self.LOOP_PARAM:     # the loop restarts with the stream: the same chain gives the same run
                self.values[self.LOOP_PARAM[0]][self.LOOP_PARAM[1]] = self.loop_start
            self._chain_values(chain)
            bb = self.BACKEND_BLOCK
            if self.values[bb].get("backend", "math") not in self.backends():
                self.values[bb]["backend"] = "math"
            self.session = None
            try:
                self._build()
            except Exception as e:     # the last good chain stays on screen
                self.chain, self.values, self.graph, self.session = old
                msg = self.failed("chain", e)
                return {"state": "refused", "message": msg, "faults": [msg]}
            self.settled = copy.deepcopy(self._settings())       # what the chain, or the preset it is of, runs at
            self.replaced()
            names = [b["name"] for b in chain["blocks"]]
            return {"state": "ready", "restart": True, "backends": self.backends(), "digest": self.run_digest(),
                    "message": f"chain: {W.count(len(names))} blocks ({self.titles(names)}), ran in "
                               f"{time.perf_counter() - t0:.2f} s" + ("" if self.front_default() else
                               f"; {', '.join(self.FIXED_FRONT)} not offered: this chain changes the blocks in "
                               f"front of the {self._title(bb)}")}

    def _settings(self) -> dict:
        """The values a visitor sets for the run: not the kept groups (the views), the backend or the loop's own knob."""
        out = {b: dict(kv) for b, kv in self.values.items() if b not in self.PRESET_KEEPS}
        out.get(self.BACKEND_BLOCK, {}).pop("backend", None)
        if self.LOOP_PARAM:
            out.get(self.LOOP_PARAM[0], {}).pop(self.LOOP_PARAM[1], None)
        return out

    RUN_DIGEST_KEYS = ("input_sha256", "packets", "per_packet", "basis")

    def run_digest(self) -> str | None:
        """sha256 of the session's run (its input, packets, per-packet results, basis): two runs of one chain at one
        set of values have the same digest (a saved chain loaded again reproduces its run)."""
        run = getattr(self.session, "run", None)
        if not run:
            return None
        rec = {k: run.get(k) for k in self.RUN_DIGEST_KEYS}
        return hashlib.sha256(json.dumps(rec, sort_keys=True, default=str).encode()).hexdigest()

    def chain_api(self, method: str, path: str, query: dict):
        """(status, json) for /api/chain/kinds (GET), /api/chain (GET, POST), /api/chain/check (POST),
        /api/chain/presets (GET) and /api/chain/preset (POST {"name": ...}); a POST's chain or name is the request
        body (``query["body"]``). None for any other path."""
        if not path.startswith("/api/chain") or self.REGISTRY is None:
            return None
        if (method, path) == ("GET", "/api/chain/kinds"):
            return 200, {"schema": CH.SCHEMA, "max_blocks": CH.MAX_BLOCKS, "kinds": self.REGISTRY.to_json(),
                         "required": self.required(), "needs": self.needs(), "optional": list(self.OPTIONAL),
                         "fixed_front": list(self.FIXED_FRONT)}
        if (method, path) == ("GET", "/api/chain"):
            return 200, {"chain": self.chain, "default": self.chain == self.default_chain,
                         "default_chain": self.default_chain,     # the page's editor resets to it
                         "front_default": self.front_default(), "backends": self.backends(), "preset": self.preset}
        if method == "POST" and path in ("/api/chain", "/api/chain/check"):
            try:
                chain = parse_json(query.get("body", [""])[0])
            except ValueError as e:
                return 400, {"state": "refused", "message": f"the body is not a JSON chain: {e}",
                             "faults": ["the body is not JSON"]}
            if path == "/api/chain/check":
                found = self.chain_faults(chain)
                return 200, {"ok": not found, "faults": found,
                             "front_default": None if found else self.front_default(chain)}
            res = self.set_chain(chain)
            if res["state"] == "ready":
                self.preset = None
            return (200 if res["state"] == "ready" else 400), res
        if (method, path) == ("GET", "/api/chain/presets"):
            return 200, {"presets": PR.listing(self.presets(), self.default_chain)}
        if (method, path) == ("POST", "/api/chain/preset"):
            try:
                name = parse_json(query.get("body", [""])[0]).get("name")
            except (ValueError, AttributeError) as e:
                return 400, {"state": "refused", "message": f"the body is not {{\"name\": ...}}: {e}",
                             "faults": ["the body is not a JSON object"]}
            return self.apply_preset(name)
        return None

    # -- presets: the profile's vetted chain files --------------------------------------------------------------
    def presets(self) -> dict[str, Path]:
        return {} if self.PRESETS is None else PR.index(*self.PRESETS)

    # said beside a preset whose run is not its vetted one (review 4: the server's words, a hosted tier sets None)
    vetted_note: str | None = "this server starts at other settings: the run differs from the preset's"

    def apply_preset(self, name) -> tuple[int, dict]:
        """(status, json): the named preset run through set_chain from the start values and its settings (the view
        settings kept); the answer of POST /api/chain plus the preset, its chain and ``vetted`` (the run's digest is
        the file's). A name not among the server's own preset files is refused: it is never read as a path."""
        files = self.presets()
        if not isinstance(name, str) or name not in files:
            msg = f"no preset {name!r}: the presets are {', '.join(files) or 'none'}"
            return 404, {"state": "refused", "message": msg, "faults": [msg]}
        preset = PR.load(files[name])
        found = PR.settings_faults(preset.get("settings", {}), self.start_values)
        if found:
            return 400, {"state": "refused", "message": "; ".join(found), "faults": found}
        with self.lock:
            saved = copy.deepcopy(self.values)
            self.values = {**copy.deepcopy(self.start_values),
                           **{g: copy.deepcopy(saved[g]) for g in self.PRESET_KEEPS if g in saved}}
            for block, kv in preset.get("settings", {}).items():
                self.values[block].update(kv)
            self.values[self.BACKEND_BLOCK]["backend"] = "math"     # the vetted digest is of the model's run
        res = self.set_chain(PR.chain_of(preset))
        if res["state"] != "ready":
            with self.lock:
                self.values = saved
            return 400, res
        self.preset, not_on = name, self.not_on()
        want = PR.expected(preset, self.recipe, self.edition)
        return 200, {**res, "preset": name, "title": preset.get("title", name), "chain": copy.deepcopy(self.chain),
                     "backend": self.values[self.BACKEND_BLOCK].get("backend", "math"), "not_on": not_on,   # the run the digest is of
                     "recipe": self.recipe, "edition": self.edition, "expected": want,
                     "vetted": want is not None and res["digest"] == want,
                     **({"note": self.vetted_note} if self.vetted_note and not (want is not None and res["digest"] == want)
                        else {})}

    def _title(self, name: str) -> str:
        if name in self.TITLES or self.REGISTRY is None:
            return self.TITLES.get(name, name)
        kind = next((b["kind"] for b in (self.chain or {}).get("blocks", []) if b["name"] == name), None)
        k = self.REGISTRY.get(kind) if kind else None
        return k.title if k else name

    def _kind_note(self, name: str) -> str | None:
        kind = next((b["kind"] for b in (self.chain or {}).get("blocks", []) if b["name"] == name), None)
        k = self.REGISTRY.get(kind) if self.REGISTRY is not None and kind and name not in self.TITLES else None
        return k.note or None if k else None

    def downstream(self, block: str) -> list[str]:
        return [b.name for b in self.graph.order() if b.name == block or self.graph._reaches(block, b.name)]

    # -- what the browser draws -----------------------------------------------------------------
    def noted(self, backend: str) -> tuple[set, str | None]:
        """(blocks whose own views need what is absent here, the note they caption their glance with): a private
        model absent here. ``block_views`` still gives each of them a glance (what this backend does show)."""
        return set(), None

    def block_views(self, name: str, backend: str) -> list[str]:
        return self.VIEWS.get(name, [])

    def block_note(self, name: str, backend: str) -> str | None:
        """The caption under a block's glance (what it does to the data); None: the kind's note, if any."""
        return None

    def timed(self, run: dict, backend: str):
        """The packets/s the session header claims for the current backend's run."""
        return run["packets_per_s"]

    def recorded(self, backend: str) -> bool:
        """True when ``backend``'s data was recorded once and is replayed here, not computed or captured now (the
        session header's ``stream``: "replay"). Default: a board run with no live board session; a profile adds its
        own recorded backends (a recorded gallery)."""
        return backend == "board" and bool(self.board) and self.board_live is None

    def stream_word(self, backend: str) -> str:
        """The page's status word: "live" for a board session followed as it runs, and for nothing else; "replay" for
        data recorded earlier; "computed" for a run this server computed first and then plays."""
        if backend == "board":
            return "live" if self.board_live is not None and not self.recorded(backend) else "replay"
        return "replay" if self.recorded(backend) else "computed"

    def did(self, ran: list) -> str:
        """What a set did, for its message: the blocks computed again. A profile that plays a stored run says so instead."""
        return f"re-ran {self.titles(ran)}"

    def block_basis(self, name: str, backend: str) -> str | None:
        """What made block ``name``'s output in the run on screen, one of protocol.BASES ("+" between two): the page's
        mark on the block. From the run itself, never from what was asked for; None (a board run, whose data arrives
        with its messages): the page reads it from the block's own messages."""
        return None if backend == "board" else (self.session.run.get("basis") or {}).get(name)

    # The release notes that apply to this profile, named in the session header's 'release' (the page shows its
    # release panel only for a name; None: none apply, no panel and no link to one). A profile names its own.
    RELEASE_NOTES: str | None = None

    def header_extra(self, hdr: dict, backend: str) -> None:
        """Add the backend's own label or rates to the session header."""

    def declared(self) -> dict:
        """{block: {passthrough|reproduces: the blocks X it names}} (check (a), radiolab.flow.copies): from each chain
        block's kind (Kind.declares); none for a profile without a registry."""
        if self.REGISTRY is None or not self.chain:
            return {}
        return copy_check.declared_of(self.chain["blocks"],
                                      lambda kind: getattr(self.REGISTRY.get(kind), "declares", None))

    def upstream(self) -> dict:
        """{block: every block upstream of it}, from the graph this session runs (check (a): any ancestor)."""
        return upstream_of(self.graph.to_json())

    def coarse(self, backend: str) -> set:
        """The blocks this tier draws as coarse stages (the module docstring); none for a hand-written profile."""
        return set()

    def sendable(self, view: str, header: dict) -> bool:
        """Whether a view message may go out on this tier; every one for a hand-written profile."""
        return True

    def session_header(self, backend: str) -> dict:
        knobs, run = self.knobs(backend), self.session.run
        gj = self.graph.to_json()
        noted, note = self.noted(backend)
        timed = self.timed(run, backend)
        coarse = self.coarse(backend)
        blocks = []
        for b in gj["blocks"]:
            if b["name"] in coarse:
                blocks.append({"name": b["name"], "title": self._title(b["name"]), "inputs": b["inputs"],
                               "outputs": b["outputs"], "backends": b["backends"], "views": [], "mini": None,
                               "knobs": [], "coarse": True})
                continue
            views = list(self.block_views(b["name"], backend))
            said = (note if b["name"] in noted else
                    self.block_note(b["name"], backend) or self._kind_note(b["name"]))
            blocks.append({"name": b["name"], "title": self._title(b["name"]), "inputs": b["inputs"],
                           "outputs": b["outputs"], "backends": b["backends"], "views": views,
                           "mini": views[0] if views else None,
                           "knobs": [({**k, "loop": True} if self.LOOP_PARAM == (b["name"], k.get("name")) else k)
                                     for k in knobs.get(b["name"], [])],     # the loop moves it by itself each run
                           **({"basis": made} if (made := self.block_basis(b["name"], backend)) else {}),
                           **({"group": self.GROUPS[b["name"]]} if b["name"] in self.GROUPS else {}),
                           **({"note": said} if said else {}),
                           **({"inside": True} if b["name"] in self.INSIDES else {})})
        faults = glance_faults(blocks)
        if faults:
            raise GlanceMissing(f"{type(self).__name__} under {backend}: " + "; ".join(faults))
        rate = {f"{b['name']}.{p['name']}": p for b in gj["blocks"] for p in b["outputs"]}
        edges = [{**e, "dtype": rate[e["src"]]["dtype"], "rate_hz": rate[e["src"]]["rate_hz"]} for e in gj["edges"]]
        hdr = {"graph": {"blocks": blocks, "edges": edges}, "knobs": {"views": knobs["views"]},
               "backend": backend, "backends": {n: {"packets_per_s": timed if n == backend else None}
                                                for n in self.backends()},
               "throughput": {**{k: run[k] for k in ("packets", "wall_s")}, "packets_per_s": timed},
               "packet_s": PACKET_S,   # the stream's packet interval at Speed 1x (the page's caption and roll)
               "inside_refresh_s": self.INSIDE_REFRESH_S,   # the open stage's re-fetch interval (inside.js)
               "stream": self.stream_word(backend),   # the status word: each backend's basis
               "source": self.SOURCE, "chain_edit": self.CHAIN_EDIT and self.REGISTRY is not None,
               "release": self.RELEASE_NOTES,
               **({"own_run": own} if (own := self.own_run(backend)) else {}),     # no preset is what this backend shows
               # a setting moved since the chain was applied: the run is no longer the preset's
               **({"settings_moved": True} if self.CHAIN_EDIT and self._settings() != self.settled else {})}
        tally = self.run_tally()
        if tally:
            hdr["tally"] = tally
        self.header_extra(hdr, backend)
        return _plain(hdr, self.label_ids)

    UNSENT_ROWS: tuple = ()    # a row status the stream never sends as a packets row (the profile's "no receiver")

    def run_tally(self) -> dict | None:
        """The run's per-packet counts, of the rows its stream sends (review 4): the page's packet grid reads its
        count from here, so it agrees with the header's label while the grid fills. None for a run with no rows."""
        rows = {}
        for fs in (getattr(self.session, "_outputs", None) or {}).values():
            for f in fs:
                r = f.meta.get("row")
                if r is not None and r.get("status") not in self.UNSENT_ROWS:
                    rows[r["index"]] = r
        if not rows:
            return None
        counts: dict = {}
        for r in rows.values():
            counts[r["status"]] = counts.get(r["status"], 0) + 1
        vs = [r for r in rows.values() if r.get("vs_model")]
        return {"packets": len(rows), "counts": counts,
                "vs": {"basis": vs[0].get("basis"), "of": len(vs),
                       "differs": sum(r["vs_model"] == "differs" for r in vs)} if vs else None}

    # -- the stream -----------------------------------------------------------------------------
    def rebuild_for(self, backend: str) -> bool:
        """On a switch to ``backend``: adjust the values it needs; True when the run must be built again."""
        return False

    def switch_refused(self, backend: str) -> str | None:
        """On a switch to ``backend`` (a stream asked for it): the reason it cannot run at the current settings, or
        None. A refused switch keeps the running backend and its stream states the reason (status ``refused``, ``switch``) once:
        the stream's next runs stay on the running backend, which only another pick changes."""
        return None

    def own_run(self, backend: str) -> str | None:
        """Why ``backend`` shows a run of its own whatever preset is chosen, in a visitor's words; None: it runs the settings."""
        if backend != "board":
            return None
        return ("The board sends a fixed signal of its own, not a preset's." if self.board_live is not None else
                "The board replays a recorded run at settings of its own, not a preset's.")

    def not_on(self) -> dict:
        """{backend: why it cannot run the values and chain in force}: a preset leaves these for math, and the page says so."""
        every = self.extra_backends() + (["board"] if self.board else [])
        front = f"This preset changes the blocks in front of the {self._title(self.BACKEND_BLOCK)}, which this backend does not run."
        why = {b: (self.own_run(b) if b in self.backends() else front) or self.switch_refused(b) for b in every}
        return {b: w for b, w in why.items() if w}

    def set_block_params(self) -> None:
        """On a switch kept on the same recording: the backend block's params for the new backend."""

    def replaced(self) -> None:
        """A chain or preset now runs in place of what every open stream shows (with the lock held)."""
        self._over = set(self.backends())

    def goes_on(self, backend: str | None = None):
        """The run again for a stream already open: it repeats the backend it once asked for, which is no new choice.
        One that a chain or preset has replaced follows what runs now, never takes the server back to its own."""
        return self.factory(backend, chosen=False)

    def factory(self, backend: str | None = None, chosen: bool = True):
        """The messages of a run on ``backend``: ``chosen`` by a visitor, or asked again by a stream (``goes_on``)."""
        bb = self.BACKEND_BLOCK
        if backend is None:
            with self.lock:     # set_chain holds no session while it builds: wait for the build
                backend = self.session.backends[bb]
        self._streaming = backend if backend in self.backends() else None
        if backend == "board" and self.board and "board" in self.backends():
            if self.board_live is not None:
                return Unpaced(self._board_messages(self.board_live.follow()))
            return self._board_messages()   # recorded: ends with the ended status
        with self.lock:
            if chosen:
                self._over.discard(backend)
            elif backend in self._over:
                self._streaming = backend = self.session.backends[bb]
            if self._stale:
                self._stale = False
                self._build()
            refused = None
            if backend in self.backends() and backend != self.session.backends[bb]:
                refused = self.switch_refused(backend)
            if refused is not None:             # the stream stays on the backend it runs, and says why
                self._streaming = self.session.backends[bb]
            elif backend in self.backends() and backend != self.session.backends[bb]:
                self.values[bb]["backend"] = backend
                if self.rebuild_for(backend):
                    self._build()
                else:
                    self.session.set_backend(bb, backend)
                    self.set_block_params()
                    self.session.process()
            header = self.session_header(self.session.backends[bb])
            views, session = dict(self.values["views"]), self.session
            self._run_ahead()
        return self._messages(session, header, views, refused)

    def next_values(self) -> dict:
        """The next run's values under the math loop: the loop parameter moved on by one batch."""
        return copy.deepcopy(self.values)

    def advance(self, values: dict) -> None:
        """Move to ``values`` (the loop parameter only) when no run was computed ahead for them."""
        block, param = self.LOOP_PARAM
        self.values[block][param] = values[block][param]
        self._apply(block, param, values[block][param])

    def next_run(self, backend: str | None = None):
        """The looping stream's next run. Under math the loop parameter moves on by one batch, so every run is new,
        never a repeat; several viewers share one advance a second. The next run is computed in the background while
        this one plays (``_run_ahead``), so the stream goes on from the last packet of one run to the first of the next
        at the packet interval. With no LOOP_PARAM, and under other backends, the run replays; under board the board's own stream continues,
        and a recorded board run, once ended, is not replayed (nothing more is sent: the browser was told it ended)."""
        bb = self.BACKEND_BLOCK
        if backend is None:
            with self.lock:
                backend = self.session.backends[bb]
        if backend == "board" and self.board and self.board_live is None:
            return ()
        with self.lock:
            if (self.LOOP_PARAM and backend == "math" and self.session.backends[bb] == "math"
                    and time.monotonic() - self._advanced >= 1.0):
                self._advanced = time.monotonic()
                values, ahead = self.next_values(), self._ahead
                if ahead is not None and ahead["values"] == values:
                    ahead["done"].wait()
                if ahead is not None and ahead["values"] == values and ahead["result"] is not None:
                    self.values, (self.graph, self.session) = values, ahead["result"]
                    self._ahead = None
                else:
                    self.advance(values)
                self._prune()
        return self.goes_on(backend)

    def _run_ahead(self) -> None:
        """Under the math loop, compute the next run in a thread of its own while this one streams; ``next_run``
        takes it when the knobs are still those it was computed at (a knob change drops it). Its recording goes
        under a name the session on screen does not use."""
        bb = self.BACKEND_BLOCK
        if (not self.LOOP_PARAM or self.values[bb]["backend"] != "math"
                or self.session.backends[bb] != "math"):     # no loop parameter: every loop replays this run
            return
        values = self.next_values()
        if self._ahead is not None and self._ahead["values"] == values:
            return
        name = "ahead-b" if getattr(self.session, "base", None) and self.session.base.name == "ahead-a" else "ahead-a"
        ahead = {"values": values, "done": threading.Event(), "result": None, "cancel": threading.Event()}

        def work():
            try:
                with CX.scope(ahead["cancel"]):     # the session checks it between packets (core.cancel)
                    result = self._compute(values, None, name)
                ahead["result"] = None if ahead["cancel"].is_set() else result   # a cancelled run is never used
            except Exception:  # cancelled, or failed: the loop then computes the run itself, as before
                ahead["result"] = None
            finally:
                ahead["done"].set()
        self._ahead = ahead
        threading.Thread(target=work, name="radiolab-run-ahead", daemon=True).start()

    def cancel(self, wait_s: float = 5.0) -> bool:
        """Stop the run computed ahead at its next packet boundary and drop it (its viewer has gone: nobody will
        play it, and it competes with the viewers still there). Waits up to ``wait_s`` for it to stop; True when
        nothing is computing ahead any more. The next stream computes its run afresh."""
        ahead, self._ahead = self._ahead, None
        if ahead is None:
            return True
        ahead["cancel"].set()
        return ahead["done"].wait(wait_s)

    def _prune(self) -> None:
        """Hold the block cache under CACHE_MAX_BYTES: the oldest entries go first, never one under CACHE_KEEP_S."""
        files = sorted((p.stat().st_mtime, p.stat().st_size, p) for p in (self.cache_dir / "blocks").glob("*.npz"))
        total, now = sum(s for _, s, _ in files), time.time()
        for mtime, size, path in files:
            if total <= CACHE_MAX_BYTES * 3 // 4 or now - mtime < CACHE_KEEP_S:
                break
            path.unlink(missing_ok=True)
            total -= size

    def views_state(self, backend: str) -> dict:
        """The views' accumulators, kept across the looping stream's runs and started afresh when a setting or the
        backend changes; the loop parameter, which the loop moves on by itself, is not a setting. Viewers of one Live
        share them."""
        values = copy.deepcopy(self.values)
        if self.LOOP_PARAM:
            values[self.LOOP_PARAM[0]].pop(self.LOOP_PARAM[1], None)
        key = (backend, json.dumps(values, sort_keys=True))
        if key != self._views_key:
            self._views_key, self._views_state = key, {}
            self.views_epoch += 1      # the session header carries it: a page clears its accumulated views on a change
        return self._views_state

    def _messages(self, session, header, views, refused: str | None = None):
        """The stream of the session it was opened on (taken under the lock): a chain rebuilt meanwhile, which
        holds no session while it builds, is the next stream's (the page restarts on it), never a read of None."""
        state = self.views_state(session.backends[self.BACKEND_BLOCK])
        yield "session", {**header, "views_epoch": self.views_epoch}, None
        if refused is not None:             # a switch the profile refused at these settings: its stated reason
            yield protocol.STATUS, {"state": "refused", "message": refused, "switch": True}, None
        coarse = self.coarse(session.backends[self.BACKEND_BLOCK])
        declared, feeds, seen, last = self.declared(), self.upstream(), {}, {}
        excuses = copy_check.excuses_of(declared)
        targets = {x for rels in declared.values() for x in rels.get("reproduces", ())}
        for m in self.emit(session, views, state):
            if (m[1] or {}).get("block") not in coarse and self.sendable(m[0], m[1] or {}):
                body = m[2] if len(m) > 2 else None
                copied = copy_fault(seen, m[0], m[1], body, excuses, feeds)
                if copied:                  # a copy is refused by name, never drawn as the block's own (0d2)
                    yield m[0], {k: m[1][k] for k in ("block", "packet", "basis", "t") if k in m[1]} | {
                        "withheld": copied}, None
                    continue
                b = (m[1] or {}).get("block")
                if b in targets:
                    copy_check.remember(last, m[0], m[1], body)
                of = declared.get(b, {}).get("reproduces")
                said = of and copy_check.reproduction(last, m[0], m[1], body, of, self._title)
                yield (m[0], {**m[1], **said}, *m[2:]) if said else m

    def _board_messages(self, source=None):
        views = dict(self.values["views"])
        st = self.view_state(self.views_state("board"), views)              # the board's views, as the model's
        trace, mode, wf, pers = st["hist"]["out"], views.get("trace", "normal"), st["wf"], st["pers"]
        dens = st["dens"] if views.get("constellation", "points") == "density" else None
        for data in (self.board() if source is None else source):
            h = protocol.peek(data)
            if h.get("view") == "envelope" and not h.get("withheld") and len(h.get("shape") or ()) != 2:
                # a max-only envelope (a recording older than the band): its reason in its place, never its trace
                h = {**{k: h[k] for k in ("block", "packet", "basis", "t") if k in h}, "withheld": NO_BAND}
                data = protocol.encode("envelope", h, None)
            if h.get("view") == "constellation" and dens is not None:
                header, body = protocol.decode(data)
                xy = np.frombuffer(body, np.float32).reshape(-1, 2)
                header = {k: v for k, v in header.items() if k not in ("view", "v", "shape", "dtype")}
                v = dens.add(xy[:, 0] + 1j * xy[:, 1])
                few = dens.scatter()
                if few is not None:   # too few symbols for a histogram yet: every one of them, as points
                    yield protocol.encode("constellation", {**header, "shape": list(few.shape), "dtype": "f32",
                                                            "symbols": dens.symbols}, few.tobytes())
                    continue
                arr = compute.to_u8(v)
                yield protocol.encode("constellation", {**header, "shape": list(arr.shape), "dtype": "u8",
                                                        "grid": dens.grid, "limit": dens.limit,
                                                        "symbols": dens.symbols}, arr.tobytes())
                continue
            if h.get("block") == "board" and h.get("view") in ("spectrum", "waterfall"):
                # the board's capture is the RX input: the received air signal, shown on the capture block
                header, body = protocol.decode(data)
                header = {k: v for k, v in header.items() if k not in ("view", "v")}
                header["block"] = self.CAPTURE_BLOCK
                if h["view"] == "waterfall":
                    rows = np.frombuffer(body, np.float32).reshape(-1, int(header["shape"][-1]))
                    avg = np.stack([wf.add(r)["avg"] for r in rows])
                    yield protocol.encode("waterfall", header, avg.tobytes())
                    p = compute.to_u8(pers.add(rows))
                    yield protocol.encode("persistence", {**header, "shape": list(p.shape), "dtype": "u8",
                                                          "lo": pers.lo, "hi": pers.hi, "spectra": pers.n},
                                          p.tobytes())
                    continue
                tr = trace.add(np.frombuffer(body, np.float32))
                for series, arr in compute.trace_series(tr, "out", mode):
                    yield protocol.encode("spectrum", {**header, "series": series}, arr.tobytes())
                continue
            if h.get("view") == "session":
                mine = self.session_header("board")
                board = h.get("board") or {"mode": "recorded", "note": RECORDED_RUN}   # "stream": the status word
                h = {**h, "graph": mine["graph"], "knobs": mine["knobs"], "backend": "board", "board": board,
                     "stream": "replay" if self.recorded("board") else {"live": "live", "off": "off"}.get(board.get("mode"), "replay"),
                     "backends": {**mine["backends"], **h.get("backends", {})}, "views_epoch": self.views_epoch,
                     **{k: mine[k] for k in ("refused_backends", "release", "settings_moved", "own_run", "drawn_from") if k in mine}}
                h.pop("v", None)
                data = protocol.encode("session", _plain({k: v for k, v in h.items() if k != "view"}, self.label_ids))
            yield data
            yield from self.board_derived(data)   # the profile's views drawn from the board's own messages
        if source is None:   # a recorded run: it ends here, and the browser says so (next_run sends nothing more)
            live = [n for n in self.backends() if n != "board"]
            yield protocol.encode(protocol.STATUS, {"state": "ended", "message": REPLAY_ENDED, "live": live})

    def board_derived(self, data: bytes):
        """The messages a profile draws from one relayed board message (wire bytes), for the views the board's
        stream does not carry itself: the glance contract holds on a board run too (every block shows its glance).
        Default: none."""
        return ()

    # -- the browser's commands ---------------------------------------------------------------
    def command(self, block: str, param: str, value) -> dict | None:
        """A command the profile handles whole (an upload); None for an ordinary knob."""
        return None

    def settle(self, block: str) -> list[str]:
        """After a knob change in ``block``: bring dependent knobs into range; the adjustments made."""
        return []

    def control(self, cmd: dict) -> dict:
        if cmd.get("cmd") != "set":
            return {"state": "refused", "message": f"unknown command {cmd.get('cmd')!r}"}
        block, param = cmd.get("block"), cmd.get("param")
        if not isinstance(block, str) or not isinstance(param, str):
            return {"state": "refused", "message": "a set names its block and param as strings"}
        handled = self.command(block, param, cmd.get("value"))
        if handled is not None:
            return handled
        with self.lock:
            spec = self.knobs(self.session.backends[self.BACKEND_BLOCK])
            if block in self.DEFAULTS and block != "views" and not self.present(block):
                return {"state": "refused", "message": f"{self._title(block)}: {W.knob_label(spec.get(block, []), param)}: {self.absent(block)}"}
            if block not in spec:
                return {"state": "refused", "message": f"no block {block!r} has knobs (blocks: {sorted(spec)})"}
            try:
                value = K.validate(spec[block], param, cmd.get("value"))
            except ValueError as e:
                return {"state": "refused", "message": str(e)}
            t0, old = time.perf_counter(), copy.deepcopy(self.values)
            self.values[block][param] = value
            snapped = K.moved(spec[block], param, cmd.get("value"), value)
            notes = self.settle(block)
            try:
                ran = self._apply(block, param, value)
            except CX.Cancelled:    # its viewer went: nothing it half ran is kept, the next stream rebuilds
                self.values, self._stale = old, True
                return {"state": "refused", "message": f"{self.setting(spec, block, param, value)}: cancelled"}
            except Exception as e:  # leave the knobs as they were: the last good run stays on screen
                self.values = old
                return {"state": "refused", "message": self.failed(self.setting(spec, block, param, value), e)}
            msg = f"{self.setting(spec, block, param, value)}{f' ({snapped})' if snapped else ''}: " + (self.did(ran) if ran else "views only")
            cached = [b.name for b in self.graph.order() if b.name not in ran]
            msg += (f"; cached {self.titles(cached)}" if ran and cached else "") + f" ({time.perf_counter() - t0:.2f} s)"
            pin = self.LOOP_PINS and (block, param) == self.LOOP_PARAM   # the stream holds on the packet set
            return {"state": "ready", "message": "; ".join([msg] + notes), "restart": True, **({"hold": True} if pin else {})}
