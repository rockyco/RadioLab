# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""A generic demo graph: source -> channel -> rx -> compare.

The source sends, per packet, a tone preamble followed by random bytes BPSK-modulated (one
sample a symbol, MSB first, seeded); the channel adds white Gaussian noise at ``snr_db``; the
receiver drops the preamble and decides each symbol by sign; compare checks the bytes.

    python -m radiolab.demos.tone                    # record, process, print the run record
    python -m radiolab.demos.tone --serve --port 8090  # ... then animate at http://127.0.0.1:8090/
"""
from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

import numpy as np

from .. import cli
from ..core import Block, Frame, Graph, Port
from ..core.session import Session
from ..views import compute

RATE_HZ = 1e6
PREAMBLE = 64
TONE = 0.125  # cycles per sample
TAPS = {"spectrum": "channel.out", "constellation": "rx.symbols", "packets": "compare.result"}
SCENARIO = {"source": {"packets": 10, "seed": 1}, "channel": {"snr_db": 20.0}}


def _port(frames: list[Frame], name: str) -> list[Frame]:
    return [f for f in frames if f.meta.get("port") == name]


def source(frames, packets=10, n_bytes=32, seed=1):
    rng = np.random.default_rng(seed)
    tone = np.exp(2j * np.pi * TONE * np.arange(PREAMBLE)).astype(np.complex64)
    out = []
    for i in range(int(packets)):
        payload = rng.integers(0, 256, int(n_bytes), dtype=np.uint8)
        bits = np.unpackbits(payload)
        x = np.concatenate([tone, (2.0 * bits - 1.0).astype(np.complex64)])
        cfg = {"mod": "BPSK", "n_bytes": int(n_bytes)}
        out.append(Frame(x, {"packet": i, "cfg": cfg, "port": "samples"}))
        out.append(Frame(payload, {"packet": i, "cfg": cfg, "port": "payload"}))
    return out


def awgn(frames, snr_db=20.0, seed=2):
    out = []
    for f in frames:
        rng = np.random.default_rng([int(seed), int(f.meta["packet"])])
        sigma = np.sqrt(10.0 ** (-float(snr_db) / 10.0) / 2.0)  # unit signal power
        n = sigma * (rng.standard_normal(f.data.size) + 1j * rng.standard_normal(f.data.size))
        out.append(Frame((f.data + n).astype(np.complex64), dict(f.meta)))
    return out


def bpsk_rx(frames, preamble=PREAMBLE):
    out = []
    for f in frames:
        sym = f.data[int(preamble):]
        bits = (sym.real > 0).astype(np.uint8)
        out.append(Frame(np.packbits(bits), {**f.meta, "port": "bytes"}))
        out.append(Frame(sym.astype(np.complex64), {**f.meta, "port": "symbols"}))
    return out


def compare(frames):
    rx = {f.meta["packet"]: f for f in _port(frames, "rx")}
    out = []
    for f in _port(frames, "tx"):
        i = f.meta["packet"]
        got = rx.get(i)
        basis = got.meta["basis"] if got is not None else f.meta["basis"]
        row = compute.packet_row(i, f.meta.get("cfg", {}), bytes(f.data),
                                 None if got is None else bytes(got.data), None, basis)
        out.append(Frame(np.array([row["bytes_equal"]], np.float32), {"packet": i, "row": row}))
    return out


def tone_graph() -> Graph:
    g = Graph()
    g.add(Block("source", [], [Port("samples", "c64", RATE_HZ), Port("payload", "u8")], {"math": source},
                {"packets": 10, "n_bytes": 32, "seed": 1}))
    g.add(Block("channel", [Port("in", "c64", RATE_HZ)], [Port("out", "c64", RATE_HZ)], {"math": awgn},
                {"snr_db": 20.0, "seed": 2}))
    g.add(Block("rx", [Port("in", "c64", RATE_HZ)], [Port("bytes", "u8"), Port("symbols", "c64")],
                {"math": bpsk_rx}, {"preamble": PREAMBLE}))
    g.add(Block("compare", [Port("tx", "u8", label="sent"), Port("rx", "u8", label="received")], [Port("result", "f32")], {"math": compare}))
    g.connect("source.samples", "channel.in")
    g.connect("channel.out", "rx.in")
    g.connect("source.payload", "compare.tx")
    g.connect("rx.bytes", "compare.rx")
    return g


def listing(block: str) -> dict | None:
    """The Code of one block (0d2: every Code request returns a listing): the function its math backend runs."""
    import inspect
    b = next((b for b in tone_graph().order() if b.name == block), None)
    if b is None:
        return None
    fn = inspect.unwrap(b.backends["math"])
    lines, start = inspect.getsourcelines(fn)
    return {"title": f"{block}: the Python it runs", "parts": [{
        "name": fn.__qualname__, "file": "radiolab/demos/tone.py", "start": start, "end": start + len(lines) - 1,
        "code": "".join(lines)}]}


def api(method: str, path: str, q: dict):
    """/api/source?block=B: the block's listing. ``q`` is the server's parse_qs form ({name: [values]})."""
    if path != "/api/source" or method != "GET":
        return None
    out = listing((q.get("block") or [""])[0])
    return (200, out) if out else (404, {"error": "no code for that block"})


def tone_session(cache: Path, packets: int, snr_db: float) -> Session:
    """The recorded session the demo serves; its header turns Code on, as ``api`` serves every block's listing."""
    session = Session(tone_graph(), {}, cache, taps=TAPS, source=True)
    session.record({"source": {"packets": packets, "seed": 1}, "channel": {"snr_db": snr_db}})
    return session


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m radiolab.demos.tone", description=__doc__.splitlines()[0])
    ap.add_argument("--packets", type=int, default=SCENARIO["source"]["packets"])
    ap.add_argument("--snr-db", type=float, default=SCENARIO["channel"]["snr_db"])
    ap.add_argument("--cache", type=Path, default=None, help="cache directory (default: a new temporary one)")
    ap.add_argument("--serve", action="store_true", help="animate the session in the browser")
    ap.add_argument("--port", type=int, default=8090)
    ap.add_argument("--rate", type=float, default=1.0, help="playback rate (packets per 0.25 s at 1)")
    args = ap.parse_args(argv)
    cli.needs(ap, args, {"port": ("serve",), "rate": ("serve",)})
    cache = args.cache or Path(tempfile.mkdtemp(prefix="radiolab-tone-"))
    session = tone_session(cache, args.packets, args.snr_db)
    rec = session.process()
    tally = {}
    for r in rec["per_packet"]:
        tally[r["status"]] = tally.get(r["status"], 0) + 1
    print(json.dumps({"packets": rec["packets"], "status": tally, "wall_s": rec["wall_s"],
                      "packets_per_s": rec["packets_per_s"], "run_record": str(cache / "run.json")}))
    if not args.serve:
        return 0
    from ..views.server import serve

    def factory(backend):
        if backend:
            for name, b in session._by_name.items():
                if b.inputs and backend in b.backends:
                    session.set_backend(name, backend)
            session.process()
        return session.views()

    serve(factory, "127.0.0.1", args.port, args.rate, api=api)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
