# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Per-visitor sessions for a public view server: one app per visitor id, capped, with idle expiry and a limit
on knob changes.

The browser keeps a random visitor id for its tab (``?v=`` on ``/ws`` and ``/api``), so a backend switch (a new
WebSocket) keeps the visitor's knobs, and the stage views (``/api``) read the same session the stream shows. One
visitor's knob never changes another's view. ``make(vid)`` builds an app (``factory``, ``control``,
``next_run``, ``api``, ``close``); at most ``max_visitors`` apps live at once, each with at most ``max_streams``
open streams: a further one of the same visitor (a reload, a dropped connection the server has not noticed yet) closes
its own oldest and takes that place once it is free, so the limit holds at every moment. A visitor with no open stream is evicted when idle past ``idle_s`` or when a new visitor needs the
room; when every app has an open stream a new visitor is refused with ``refusal()``, which carries the cap (the page
says so and retries by itself). When a visitor's last stream closes, its app's ``cancel`` (when it has one) stops the
run it computes ahead; closing an app (``close``) cancels it first. Knob changes are limited to ``max_sets`` per
``per_s`` seconds per visitor, the POSTs that run a chain counted with them (``compute``); a visitor has one
compute slot: a change sent while its last one still runs is refused, never queued, and a change stops at its next
packet boundary once its stream closes or its session ends (``core.cancel``). A session lives ``session_s`` at most:
then its streams close (the server's ``SESSION_EXPIRED``), it is evicted once they have, and a reconnect of it before
then is told ``expired()``, never busy. With a ``peer`` (a trusted proxy's client key) the age follows the peer, not
the id: a new id, or the same id after its streams closed and it was evicted, keeps the peer's start until it ends;
and one peer holds at most ``max_per_peer`` streaming ids. Two is accepted for a shared address (CGNAT, an office):
its third visitor is told so (``PEER``) while the other places stay open to other addresses; a higher cap would let
one address take half or more of ``max_visitors`` (the 2026-12-15 review, fix 5).
An id is only a key: it grants nothing beyond its own demo session.
A server of several demos (``server.Mount``) shares ONE registry: ``seat(name, make)`` is its face for a further demo. A
visitor keeps one place, one lifetime, one stream limit, one change limit and one compute slot over all of them, and an
app per demo it opened, each stopped when its own last stream closes.
"""
from __future__ import annotations

import re
import threading
import time
from collections import deque
from typing import Callable

from ..core import cancel as CX

VID = re.compile(r"[A-Za-z0-9_-]{8,64}")
BUSY = "All {cap} places are in use"     # the page adds its retry countdown
SLOW = "too many changes at once; wait a few seconds"
RUNNING = "the last change is still running; wait for it"
PEER = "Your network address already has {n} pages open here: close one"
OWN = "your last page here is still closing"      # no place count: the visitor waits for itself alone
EXPIRED = "session expired: this session's {min} minutes are up"


class Visitors:
    SESSION_S = 1200.0    # a visitor session's lifetime, the deployed default
    OWN_WAIT_S = 5.0      # how long a visitor's new stream waits for its own old one to end
    MAX_SETS = 5          # knob changes and chain-running POSTs per ``per_s`` per visitor, the deployed default
    def __init__(self, make: Callable[[str], object], max_visitors: int = 8, max_streams: int = 2,
                 idle_s: float = 600.0, max_sets: int = MAX_SETS, per_s: float = 10.0, session_s: float = SESSION_S,
                 max_per_peer: int = 2, stream_idle_s: float | None = None) -> None:
        self.makes = {None: make}             # demo -> its app's maker; None is the server's own demo
        self.max_visitors, self.max_streams = max_visitors, max_streams
        self.stream_idle_s = stream_idle_s    # None: the server's IDLE_S (a private audit instance passes a longer one)
        self.session_s, self.max_per_peer = session_s, max_per_peer
        self.idle_s, self.max_sets, self.per_s = idle_s, max_sets, per_s
        self.lock = threading.Lock()
        self.changed = threading.Condition(self.lock)    # a stream ended, or can be closed now
        self.apps: dict[str, dict] = {}     # vid -> {"app", "streams", "seen", "sets"}
        self.born: dict[str, float] = {}    # peer -> its session's start, while it lasts (the age follows the peer)

    @staticmethod
    def valid(vid) -> bool:
        return isinstance(vid, str) and VID.fullmatch(vid) is not None

    def refusal(self, peer: str | None = None, vid: str | None = None) -> dict:
        """What a refused stream is told: ``expired()`` when ``vid``'s session is past its lifetime, else busy, with
        the cap (``max_visitors``) the page names, or the peer's own cap."""
        now = time.monotonic()
        with self.lock:
            v = self.apps.get(vid) if vid is not None else None
            if v is not None and now - v["born"] >= self.session_s:
                return self.expired()
            crowded = self._crowded(peer, None)
            if v is not None and not crowded:             # known and with room for it: only its own streams stood in the way
                return {"state": "busy", "message": OWN}
        msg = PEER.format(n=self.max_per_peer) if crowded else BUSY.format(cap=self.max_visitors)
        return {"state": "busy", "message": msg, "max_visitors": self.max_visitors, **({"own": True} if crowded else {})}

    def expired(self) -> dict:
        """What a stream is told when its session's lifetime is up (the page offers a new session)."""
        return {"state": "expired", "message": EXPIRED.format(min=round(self.session_s / 60))}

    def _born(self, peer, now: float) -> float:
        """Under the lock: a new session's start: its peer's, while that lasts, else now."""
        if peer is None:
            return now
        b = self.born.get(peer)
        if b is None or now - b >= self.session_s:
            b = self.born[peer] = now
        return b

    def ends(self, vid: str) -> float | None:
        """When the visitor's session ends (``time.monotonic``), None when unknown."""
        with self.lock:
            v = self.apps.get(vid)
            return None if v is None else v["born"] + self.session_s

    def _crowded(self, peer, vid) -> bool:
        """Under the lock: ``peer`` already streams on ``max_per_peer`` ids other than ``vid``."""
        return peer is not None and sum(1 for k, v in self.apps.items()
                                        if k != vid and v["peer"] == peer and v["streams"]) >= self.max_per_peer

    def _evict(self, now: float, need_room: bool) -> list:
        """Under the lock: take out the visitors with no open stream that are idle past ``idle_s``, or (``need_room``)
        as many of the longest idle as a newcomer needs; their apps, to be closed once the lock is let go."""
        for peer in [p for p, b in self.born.items() if now - b >= self.session_s]:
            del self.born[peer]
        idle = [(v["seen"], vid) for vid, v in self.apps.items() if v["streams"] == 0]
        out = []
        for seen, vid in sorted(idle):
            v = self.apps[vid]
            if (now - seen >= self.idle_s or now - v["born"] >= self.session_s
                    or (need_room and len(self.apps) >= self.max_visitors)):
                v["gone"].set()                    # a change it still runs stops (core.cancel)
                gone = self.apps.pop(vid)
                out += [a for a in (gone["app"], *gone["more"].values()) if a is not None]
        return out

    @staticmethod
    def _close(apps: list) -> None:
        for app in apps:
            for hook in ("cancel", "close"):      # the run computed ahead stops first, then its files go
                fn = getattr(app, hook, None)
                if fn:
                    fn()

    def seat(self, demo: str, make: Callable[[str], object]) -> "Seat":
        """This registry's face for a further demo of the same server, its apps built by ``make``."""
        self.makes[demo] = make
        return Seat(self, demo)

    def acquire(self, vid: str, peer: str | None = None, demo: str | None = None):
        """The visitor's app with one more open stream, or None (busy, too many streams of this visitor or of its
        ``peer``, or its session's lifetime is up)."""
        now = time.monotonic()
        self._own_place(vid, now)
        with self.lock:
            closing = self._evict(now, vid not in self.apps)
            v = self.apps.get(vid)
            if (v is None and (len(self.apps) >= self.max_visitors or self._crowded(peer, vid))
                    or v is not None and (v["streams"] >= self.max_streams or now - v["born"] >= self.session_s)):
                v = None
            else:
                if v is None:
                    v = self.apps[vid] = {"app": None, "streams": 0, "seen": now, "sets": deque(),
                                          "build": threading.Lock(), "born": self._born(peer, now), "peer": peer,
                                          "gone": threading.Event(), "slot": threading.Lock(), "open": [], "asked": 0,
                                          "more": {}, "playing": {}}
                v["streams"] += 1
                v["playing"][demo] = v["playing"].get(demo, 0) + 1
                v["seen"] = now
        self._close(closing)
        if v is None:
            return None
        with v["build"]:                           # built outside the registry lock: building runs the first session
            app = self._app(v, demo)
            if app is None:
                try:
                    app = self.makes[demo](vid)
                except Exception:
                    self.release(vid, demo=demo)
                    raise
                if demo is None:
                    v["app"] = app
                else:
                    v["more"][demo] = app
        return app

    @staticmethod
    def _app(v: dict, demo: str | None):
        return v["app"] if demo is None else v["more"].get(demo)

    def _own_place(self, vid: str, now: float) -> None:
        """Where ``vid`` streams at its limit: close its oldest stream (one that ``opened``) and wait until its place is
        free, at most ``OWN_WAIT_S``. One that has ``max_streams`` newer ones behind it gives up at once: its page has gone."""
        end = now + self.OWN_WAIT_S
        with self.lock:
            v = self.apps.get(vid)
            if v is None:
                return
            v["asked"] += 1
            mine = v["asked"]
        while True:
            with self.lock:
                left = end - time.monotonic()
                if (self.apps.get(vid) is not v or v["streams"] < self.max_streams or left <= 0
                        or v["asked"] - mine >= self.max_streams or now - v["born"] >= self.session_s):
                    return
                old = next((s for s in v["open"] if not s["closing"]), None)
                if old is None or v["streams"] - sum(s["closing"] for s in v["open"]) < self.max_streams:
                    self.changed.wait(left)
                    continue
                old["closing"] = True
            old["close"]()

    def opened(self, vid: str, close: Callable[[], None]) -> None:
        """The stream just acquired can be ended by ``close``, should a newer one of its visitor need its place."""
        with self.lock:
            v = self.apps.get(vid)
            if v is not None:
                v["open"].append({"close": close, "closing": False})
                self.changed.notify_all()

    def release(self, vid: str, close: Callable[[], None] | None = None, demo: str | None = None) -> None:
        """One stream of the visitor closed; with a demo's last, that demo's app stops computing (``cancel``) until it streams again."""
        with self.lock:
            v = self.apps.get(vid)
            if v is None:
                return
            v["streams"] = max(0, v["streams"] - 1)
            v["open"] = [s for s in v["open"] if s["close"] is not close]
            self.changed.notify_all()
            v["seen"] = time.monotonic()
            v["playing"][demo] = max(0, v["playing"].get(demo, 0) - 1)
            idle = v["playing"][demo] == 0
        stop = getattr(self._app(v, demo), "cancel", None) if idle else None
        if stop:
            stop()

    def get(self, vid: str, demo: str | None = None):
        """The visitor's app for /api, or None (unknown or expired)."""
        with self.lock:
            v = self.apps.get(vid)
            now = time.monotonic()
            if v is None or self._app(v, demo) is None or now - v["born"] >= self.session_s:
                return None
            v["seen"] = now
            return self._app(v, demo)

    def control(self, vid: str, app, cmd: dict, gone=None) -> dict:
        """``app.control(cmd)`` within the visitor's change limit and compute slot (``compute``)."""
        return self.compute(vid, lambda: app.control(cmd), gone)[1]

    def compute(self, vid: str, run: Callable[[], object], gone=None) -> tuple[bool, object]:
        """``(True, run())`` when the visitor is within its change limit and has no change running; else ``(False,
        refusal)``, at once (never queued). The run stops at a packet boundary once ``gone`` (its stream's close) or
        the visitor's own end is set (``core.cancel``)."""
        now = time.monotonic()
        with self.lock:
            v = self.apps.get(vid)
            if v is None:
                return False, {"state": "refused", "message": "the session ended: reload the page"}
            if not v["slot"].acquire(blocking=False):
                return False, {"state": "refused", "message": RUNNING, "later": True}
            sets = v["sets"]
            while sets and now - sets[0] > self.per_s:
                sets.popleft()
            if len(sets) >= self.max_sets:
                v["slot"].release()
                return False, {"state": "refused", "message": SLOW, "later": True}
            sets.append(now)
        try:
            with CX.scope(CX.AnyOf(v["gone"], gone)):
                return True, run()
        finally:
            v["slot"].release()


class Seat:
    """One further demo of a shared registry: the visitor's app is this demo's, every limit is the registry's."""

    def __init__(self, shared: Visitors, demo: str) -> None:
        self.shared, self.demo = shared, demo

    def __getattr__(self, name):
        return getattr(self.shared, name)

    def acquire(self, vid: str, peer: str | None = None):
        return self.shared.acquire(vid, peer, self.demo)

    def release(self, vid: str, close: Callable[[], None] | None = None) -> None:
        self.shared.release(vid, close, self.demo)

    def get(self, vid: str):
        return self.shared.get(vid, self.demo)
