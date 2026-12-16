# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Per-sample slices of a reduced view, served on demand (the coordinator, 2026-12-15: a zoom into any field of the
time envelope reaches sample resolution).

An envelope message reduces |x| to bins (``compute.envelope``) and carries |x| itself as ``keep``; the view server
cuts it off before the browser (``protocol.strip``) and keeps it here, per session, for the last packets it sent.
When the page's zoom is narrower than the bins resolve it asks ``GET /api/slice?block=B&view=V&packet=P&start=S
&count=C`` and is answered the samples [S, S + C) of that packet, C at most ``COUNT_MAX``. The request is parameters
only (two names of the message's own form and three integers); it reads nothing but this session's own store, and a
packet no longer kept, a bad parameter or a request past the rate limit is refused with one fixed message each, no
part of the request echoed.

The boundary (the coordinator, 2026-12-15): a slice serves only what the session header the browser was sent already
lists, (block, view) in its ``graph.blocks[].views``. The stream sets a store's listing from each session header it
sends (:meth:`Store.listing`); :meth:`Store.keep` keeps nothing outside it, and :meth:`Store.answer` checks it again,
so an RX stage or leaf, a view of a block the header does not show, or a store that has seen no header is refused
(403, ``UNLISTED``) whatever the store holds; a view the backend withholds is refused as such (403, ``WITHHELD``,
:meth:`Store.hold`), never answered as gone. The stream keeps samples only of a message it sends unwithheld
(``views.server.stream``); each session reads its own store alone (:class:`Stores`).
"""
from __future__ import annotations

import re
import threading
import time
from collections import OrderedDict, deque

import numpy as np

PATH = "/api/slice"
COUNT_MAX = 4096                 # samples per slice: a large view's deepest useful window, far past its pixels
KEEP_ENTRIES = 24                # kept (block, view, packet) entries per session: a few packets of every envelope
KEEP_SAMPLES = 1 << 20           # and their samples' bound (4 MiB of float32) per session
RATE = (40, 10.0)                # slices per seconds per session: a wheel zoom asks at most one per settled view
SESSIONS_MAX = 16                # stores kept per server (a public server holds 8 sessions by default)
NAME = re.compile(r"[a-z][a-z0-9_]{0,31}")
INT = re.compile(r"[0-9]{1,9}")
GONE = {"state": "gone", "message": "this packet's samples are no longer kept"}
BAD = {"state": "refused", "message": "a slice names a block, a view, a packet, a start and a count"}
SLOW = {"state": "refused", "message": "too many zoom requests at once; wait a few seconds"}
UNLISTED = {"state": "refused", "message": "this session shows no such view"}
WITHHELD = {"state": "refused", "message": "this backend withholds this view"}


def listed(header: dict) -> frozenset:
    """The (block, view) pairs a session header lists: its graph's blocks and each block's views (empty when it
    lists none)."""
    graph = header.get("graph") if isinstance(header, dict) else None
    blocks = graph.get("blocks") if isinstance(graph, dict) else None
    return frozenset((b["name"], v) for b in blocks or () if isinstance(b, dict) and isinstance(b.get("name"), str)
                     for v in b.get("views") or () if isinstance(v, str))


class Store:
    """One session's kept samples, least recently kept first out, and its slice rate limit."""

    def __init__(self, entries: int = KEEP_ENTRIES, samples: int = KEEP_SAMPLES, rate: tuple = RATE) -> None:
        self._kept: OrderedDict = OrderedDict()
        self._lock = threading.Lock()
        self._asks: deque = deque()
        self._listed: frozenset = frozenset()   # what the last session header sent lists; none until one is sent
        self._held: set = set()                 # (block, view) whose last message was sent withheld
        self.entries, self.samples, self.rate = entries, samples, rate

    def listing(self, header: dict) -> None:
        """A session header was sent: from now on only what it lists is kept or answered; samples kept under an
        earlier header and not listed in this one are dropped."""
        pairs = listed(header)
        with self._lock:
            self._listed = pairs
            self._held.clear()
            for key in [k for k in self._kept if k[:2] not in pairs]:
                del self._kept[key]

    def hold(self, block, view) -> None:
        """A message of (block, view) was sent withheld: a slice of it is refused as withheld (403, ``WITHHELD``),
        never answered as gone, until a message of it is kept again or a new session header is sent."""
        if isinstance(block, str) and isinstance(view, str):
            with self._lock:
                self._held.add((block, view))

    def keep(self, block, view, packet, data: bytes) -> bool:
        """Keep one message's samples (float32 bytes) under its block, view and packet; False when it names none, or
        a (block, view) the session header sent does not list."""
        if not (isinstance(block, str) and isinstance(view, str) and isinstance(packet, int) and data):
            return False
        if (block, view) not in self._listed:
            return False
        a = np.frombuffer(data, np.float32)
        if a.size > self.samples:
            return False
        with self._lock:
            self._held.discard((block, view))
            self._kept.pop((block, view, packet), None)
            self._kept[(block, view, packet)] = a
            total = sum(v.size for v in self._kept.values())
            while len(self._kept) > self.entries or total > self.samples:
                total -= self._kept.popitem(last=False)[1].size
        return True

    def _allow(self) -> bool:
        n, per = self.rate
        now = time.monotonic()
        with self._lock:
            while self._asks and now - self._asks[0] > per:
                self._asks.popleft()
            if len(self._asks) >= n:
                return False
            self._asks.append(now)
            return True

    def answer(self, query: dict) -> tuple[int, dict]:
        """(status, JSON) for a slice request's query ({name: [value]}, as ``parse_qs`` gives it)."""
        if not self._allow():
            return 429, SLOW
        one = {k: (query.get(k) or [""])[0] for k in ("block", "view", "packet", "start", "count")}
        if not (NAME.fullmatch(one["block"]) and NAME.fullmatch(one["view"])
                and all(INT.fullmatch(one[k]) for k in ("packet", "start", "count"))):
            return 400, BAD
        packet, start, count = int(one["packet"]), int(one["start"]), int(one["count"])
        if not 0 < count <= COUNT_MAX:
            return 400, BAD
        with self._lock:
            if (one["block"], one["view"]) not in self._listed:
                return 403, UNLISTED
            a = self._kept.get((one["block"], one["view"], packet))
            if a is None and (one["block"], one["view"]) in self._held:
                return 403, WITHHELD
        if a is None:
            return 404, GONE
        start = min(start, a.size)
        part = a[start:start + count]
        return 200, {"state": "ok", "packet": packet, "start": start, "count": int(part.size), "samples": int(a.size),
                     "values": [float(f"{v:.6g}") for v in part]}


class Stores:
    """The stores of a server's sessions by visitor id (one, under None, on a private server), the oldest dropped."""

    def __init__(self, cap: int = SESSIONS_MAX) -> None:
        self._by: OrderedDict = OrderedDict()
        self._lock = threading.Lock()
        self.cap = cap

    def get(self, vid, create: bool = False) -> Store | None:
        with self._lock:
            s = self._by.get(vid)
            if s is None and create:
                s = self._by[vid] = Store()
                while len(self._by) > self.cap:
                    self._by.popitem(last=False)
            if s is not None:
                self._by.move_to_end(vid)
            return s

    def drop(self, vid) -> None:
        with self._lock:
            self._by.pop(vid, None)
