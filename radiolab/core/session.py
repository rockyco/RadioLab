# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Session: record -> process -> animate, with a content-hash cache and a run record.

* ``record(scenario)`` applies the scenario (``{block: {param: value}}``) to the blocks' params,
  runs the recorded part of the graph and writes its one ``c64`` output as SigMF, one annotation
  per packet (label from the frame's ``label`` meta, cfg, basis, the ``u8`` payloads as hex and
  the first one's sha256). The recorded part is the graph's source blocks (no inputs) and every
  block fed by bytes from them alone (a source, a MAC, then the TX that turns bytes into samples):
  what is recorded is the output of the one block among them with a ``c64`` port, and nothing
  outside the recorded part may read another of its blocks.
* ``process()`` rebuilds the source frames from the SigMF and runs every other block in
  topological order through its selected backend. Each block's output is cached under
  sha256(input frames' bytes and meta + block name + backend + canonical JSON params); every
  output frame carries ``backend`` in its meta, so switching one block's backend changes the
  inputs of everything downstream of it and nothing upstream.
* ``views()`` yields ``(view, header, body)`` tuples for :mod:`radiolab.views.server`; the session header's
  ``source`` says whether ``/api/source`` is served (the page's Code buttons).

Frames on a multi-port edge carry ``meta["port"]``: the session sets it to the input port on the
way in; a block with several outputs sets it to the output port on the way out.
The run record's ``wall_s`` is the sum of each processing block's perf_counter time, measured
when it ran (a cached block brings the time measured then); ``packets_per_s`` = packets / wall_s.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Iterator

import numpy as np

from ..backends import math as math_backend
from ..io.sigmf import read_sigmf, write_sigmf
from ..views import compute
from ..views.protocol import BASES   # one list of bases: the session refuses a frame the wire would
from . import cancel
from .block import Block, Frame
from .cache import BlockCache, canonical, plain
from .graph import Graph

_clock = time.perf_counter
RUNNERS = {math_backend.NAME: math_backend.run}
ROW_KEYS = ("index", "cfg", "bytes_equal", "n_bytes", "fcs_ok", "status", "first_diff")


class Session:
    def __init__(self, graph: Graph, backends: dict[str, str], cache_dir: Path,
                 taps: dict[str, str] | None = None, source: bool = False) -> None:
        """``taps`` maps a view (spectrum, constellation, correlation, packets) to the
        ``"block.port"`` whose frames it shows; waterfall follows spectrum. ``source``: the profile serves
        ``/api/source`` beside this session, so its header turns the page's Code buttons on (as ``Live.SOURCE``)."""
        self.graph = graph
        self.source = bool(source)
        self.cache_dir = Path(cache_dir)
        self.taps = dict(taps or {})
        self._by_name = {b.name: b for b in graph.blocks}
        self.backends = {b.name: (math_backend.NAME if math_backend.NAME in b.backends else sorted(b.backends)[0])
                         for b in graph.order()}
        for name, backend in backends.items():
            self.set_backend(name, backend)
        self.base: Path | None = None
        self.run: dict | None = None
        self._outputs: dict[str, list[Frame]] = {}
        self._starts: dict[int, int] = {}
        self.cache = BlockCache(self.cache_dir / "blocks")

    def set_backend(self, block: str, backend: str) -> None:
        if block not in self._by_name:
            raise KeyError(f"graph has no block {block!r}")
        if backend not in self._by_name[block].backends:
            raise KeyError(f"block {block!r} has no backend {backend!r} (has {sorted(self._by_name[block].backends)})")
        self.backends[block] = backend

    def set_param(self, block: str, param: str, value) -> None:
        """Set a processing block's param in the scenario too: process() re-runs it and its downstream only."""
        if block not in self._by_name:
            raise KeyError(f"graph has no block {block!r}")
        self._by_name[block].params[param] = value
        if self.base is not None:
            sc = self.base.with_name(self.base.name + ".scenario.json")
            data = json.loads(sc.read_text()) if sc.exists() else {}
            data.setdefault(block, {})[param] = value
            sc.write_text(canonical(data) + "\n")

    # -- record ------------------------------------------------------------------------------
    def _sources(self) -> list[Block]:
        """The recorded part, in order: the source blocks and every block whose inputs are bytes from it alone."""
        inside: list[Block] = []
        names: set[str] = set()
        for b in self.graph.order():
            ups = [self.graph.upstream(b.name, p.name) for p in b.inputs]
            if all(p.dtype == "u8" for p in b.inputs) and all(u is not None and u[0] in names for u in ups):
                inside.append(b)
                names.add(b.name)
        return inside

    def _recorded(self) -> Block:
        """The block of the recorded part whose outputs are recorded (the one with a c64 output)."""
        part = self._sources()
        own = [b for b in part if any(p.dtype == "c64" for p in b.outputs)]
        if len(own) != 1:
            raise ValueError(f"the sources must have exactly one c64 output, found "
                             f"{[f'{b.name}.{p.name}' for b in own for p in b.outputs if p.dtype == 'c64']}")
        names = {b.name for b in part} - {own[0].name}
        for b in self.graph.order():
            if b not in part:
                for p in b.inputs:
                    up = self.graph.upstream(b.name, p.name)
                    if up is not None and up[0] in names:
                        raise ValueError(f"{b.name}.{p.name} reads {up[0]}.{up[1]}, which is not recorded: read "
                                         f"{own[0].name} instead")
        return own[0]

    def _source_ports(self) -> tuple[str, list[str]]:
        c64, u8 = [], []
        for b in [self._recorded()]:
            for p in b.outputs:
                {"c64": c64, "u8": u8}.get(p.dtype, []).append(f"{b.name}.{p.name}")
                if p.dtype not in ("c64", "u8"):
                    raise ValueError(f"source port {b.name}.{p.name}: dtype {p.dtype} cannot be recorded")
        if len(c64) != 1:
            raise ValueError(f"the sources must have exactly one c64 output, found {c64}")
        return c64[0], u8

    def record(self, scenario: dict, name: str = "session") -> Path:
        for block, params in scenario.items():
            self._by_name[block].params.update(params)
        outputs: dict[str, list[Frame]] = {}
        for b in self._sources():
            cancel.check()
            frames = []
            for p in b.inputs:
                up = self.graph.upstream(b.name, p.name)
                frames += [Frame(f.data, {**f.meta, "port": p.name}) for f in outputs.get(".".join(up), [])]
            self._collect(b, self._run(b, self.backends[b.name], frames), outputs)
        c64, u8 = self._source_ports()
        payloads = {ep: {f.meta["packet"]: f for f in outputs.get(ep, [])} for ep in u8}
        chunks, anns, start = [], [], 0
        for f in sorted(outputs[c64], key=lambda f: f.meta["packet"]):
            i, x = f.meta["packet"], np.asarray(f.data, np.complex64).ravel()
            pay = {ep: bytes(np.asarray(payloads[ep][i].data, np.uint8)) for ep in u8 if i in payloads[ep]}
            ann = {"sample_start": start, "sample_count": x.size, "label": f.meta.get("label", f"packet {i}"),
                   "packet": i, "cfg": f.meta.get("cfg", {}), "basis": f.meta["basis"], "backend": f.meta["backend"],
                   "payload": {ep: v.hex() for ep, v in pay.items()}}
            if pay:
                ann["psdu_sha256"] = hashlib.sha256(next(iter(pay.values()))).hexdigest()
            chunks.append(x)
            anns.append(ann)
            start += x.size
        blk, port = c64.split(".")
        rate = self._by_name[blk].output(port).rate_hz
        if rate is None:
            raise ValueError(f"source port {c64} must declare rate_hz to be recorded")
        base = self.cache_dir / "recordings" / name
        write_sigmf(base, np.concatenate(chunks) if chunks else np.zeros(0, np.complex64), rate, anns, "cf32_le")
        base.with_name(name + ".scenario.json").write_text(canonical(scenario) + "\n")
        self.base = base
        return base

    # -- process -----------------------------------------------------------------------------
    def process(self, base: Path | None = None) -> dict:
        base = Path(base) if base is not None else self.base
        if base is None:
            raise RuntimeError("nothing recorded: call record() or pass a SigMF base path")
        scenario = base.with_name(base.name + ".scenario.json")
        if scenario.exists():
            for block, params in json.loads(scenario.read_text()).items():
                self._by_name[block].params.update(params)
        samples, meta = read_sigmf(base)
        raw = base.with_name(base.name + ".sigmf-data").read_bytes()
        raw += base.with_name(base.name + ".sigmf-meta").read_bytes()
        outputs, basis = self._replay(samples, meta)
        wall, sources = 0.0, {b.name for b in self._sources()}
        for b in self.graph.order():
            if b.name in sources:
                continue
            cancel.check()                     # a cancelled run stops between blocks, and between packets in _run
            frames = []
            for p in b.inputs:
                up = self.graph.upstream(b.name, p.name)
                if up is None:
                    raise ValueError(f"input {b.name}.{p.name} is not connected")
                frames += [Frame(f.data, {**f.meta, "port": p.name}) for f in outputs.get(".".join(up), [])]
            backend = self.backends[b.name]
            key = self.cache.key(b.name, backend, b.params, frames)
            hit = self.cache.load(key)
            if hit is None:
                t0 = _clock()
                out = self._run(b, backend, frames)
                dt = _clock() - t0
                self.cache.store(key, out, dt)
            else:
                out, dt = hit
            wall += dt
            self._collect(b, out, outputs)
            basis[b.name] = "+".join(sorted({f.meta["basis"] for f in out})) or None
        rows = sorted((f.meta["row"] for fs in outputs.values() for f in fs if "row" in f.meta),
                      key=lambda r: r["index"])
        n = len(meta["annotations"])
        self.run = {"graph": self.graph.to_json(), "backends": dict(self.backends),
                    "input_sha256": hashlib.sha256(raw).hexdigest(), "packets": n, "wall_s": wall,
                    "packets_per_s": n / wall if wall > 0 else None,
                    "per_packet": [{k: r.get(k) for k in ROW_KEYS} for r in rows], "basis": basis}
        self._outputs = outputs
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        (self.cache_dir / "run.json").write_text(json.dumps(self.run, indent=1, default=plain) + "\n")
        return self.run

    def _replay(self, samples: np.ndarray, meta: dict) -> tuple[dict, dict]:
        c64, _ = self._source_ports()
        outputs: dict[str, list[Frame]] = {}
        basis: dict[str, str] = {}
        self._starts = {}
        for a in meta["annotations"]:
            s, c, i = a["core:sample_start"], a["core:sample_count"], a["algosilicon:packet"]
            m = {"packet": i, "sample_start": s, "sample_count": c, "cfg": a.get("algosilicon:cfg", {}),
                 "basis": a["algosilicon:basis"], "backend": a["algosilicon:backend"]}
            self._starts[i] = s
            outputs.setdefault(c64, []).append(Frame(samples[s:s + c], {**m, "port": c64.split(".")[1]}))
            basis[c64.split(".")[0]] = m["basis"]
            for ep, hx in a.get("algosilicon:payload", {}).items():
                data = np.frombuffer(bytes.fromhex(hx), np.uint8).copy()
                outputs.setdefault(ep, []).append(Frame(data, {**m, "port": ep.split(".")[1]}))
        return outputs, basis

    def _run(self, block: Block, backend: str, frames: list[Frame]) -> list[Frame]:
        runner = RUNNERS.get(backend)
        frames = cancel.checked(frames)
        out = runner(block, frames) if runner else block.process(backend, frames)
        # a backend that does not give a port's data says why (meta ``withheld``); a block that read it and made
        # nothing of that packet passes the reason on, so no block downstream reads "nothing" as "nothing decoded"
        held = {f.meta.get("packet"): f.meta["withheld"] for f in frames if f.meta.get("withheld")}
        for f in out:
            if f.meta.get("basis") not in BASES:
                raise ValueError(f"block {block.name!r} ({backend}) returned a frame without a basis in {BASES}")
            why = held.get(f.meta.get("packet")) if not np.asarray(f.data).size else None
            f.meta = {**f.meta, "backend": backend, **({"withheld": why} if why and "withheld" not in f.meta else {})}
        return out

    def _collect(self, block: Block, out: list[Frame], outputs: dict) -> None:
        names = [p.name for p in block.outputs]
        for f in out:
            port = names[0] if len(names) == 1 else f.meta.get("port")
            if port not in names:
                raise ValueError(f"block {block.name!r}: frame port {port!r} is not one of its outputs {names}")
            outputs.setdefault(f"{block.name}.{port}", []).append(Frame(f.data, {**f.meta, "port": port}))

    # -- animate -----------------------------------------------------------------------------
    def views(self) -> Iterator[tuple[str, dict, bytes | None]]:
        rec = self.run
        if rec is None:
            raise RuntimeError("nothing processed: call process() first")
        procs = [b for b in self.graph.order() if b not in self._sources()]
        used = {self.backends[b.name] for b in procs}
        offered = sorted({n for b in procs for n in b.backends})
        choosable = [b for b in procs if len(b.backends) > 1]
        yield ("session", {"graph": rec["graph"], "backend": self.backends[choosable[-1].name] if choosable
                           else min(used), "backends": {n: {"packets_per_s": rec["packets_per_s"] if n in used
                                                             else None} for n in offered},
                           "throughput": {k: rec[k] for k in ("packets", "wall_s", "packets_per_s")},
                           "source": self.source}, None)
        by_packet = {view: {f.meta["packet"]: f for f in self._outputs.get(ep, [])} for view, ep in self.taps.items()}
        series: dict[int, list[Frame]] = {}  # a correlation tap may carry several series a packet
        for f in self._outputs.get(self.taps.get("correlation", ""), []):
            series.setdefault(f.meta["packet"], []).append(f)
        by_packet["correlation_series"] = series
        for i in sorted(self._starts):
            for view, f32 in self._packet_views(by_packet, i):
                yield view, *f32

    def _packet_views(self, by_packet: dict, i: int):
        def msg(view, tap, arr, extra=None):
            f = by_packet[tap][i]
            arr = np.ascontiguousarray(arr, np.float32)
            hdr = {"block": self.taps[tap].split(".")[0], "packet": i, "basis": f.meta["basis"],
                   "t": self._starts[i], "dtype": "f32", "shape": list(arr.shape), **(extra or {})}
            return view, (hdr, arr.tobytes())
        if i in by_packet.get("spectrum", {}):
            x = by_packet["spectrum"][i].data
            yield msg("spectrum", "spectrum", compute.spectrum(x))
            yield msg("waterfall", "spectrum", compute.waterfall_rows(x, 64, 8))
        if i in by_packet.get("constellation", {}):
            yield msg("constellation", "constellation", compute.decimate_constellation(by_packet["constellation"][i].data))
        for f in by_packet["correlation_series"].get(i, []):
            by_packet["correlation"][i] = f
            yield msg("correlation", "correlation", f.data, {"series": f.meta.get("series", "metric")})
        if i in by_packet.get("packets", {}):
            f = by_packet["packets"][i]
            row = f.meta["row"]
            hdr = {"block": self.taps["packets"].split(".")[0], "packet": i, "basis": row.get("basis", f.meta["basis"]),
                   "t": self._starts[i], "row": row}
            yield "packets", (hdr, None)
