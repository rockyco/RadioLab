# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""A cancel flag for a run computed on a thread of its own, checked between packets.

``scope(event)`` binds ``event`` to the calling thread for the run it wraps; the session (``core.session``) then
hands every block its input frames as a ``Checked`` list, which raises ``Cancelled`` before it yields the next frame
once the event is set, and checks it between blocks too. A block that walks its frames (one packet's frames at a
time) therefore stops at the next packet boundary with no change of its own; the run is abandoned by the exception,
so nothing it half computed is stored or used. Outside a scope nothing is checked and frames pass as they are.
"""
from __future__ import annotations

import threading
from contextlib import contextmanager

_local = threading.local()


class AnyOf:
    """Set once any of its events is (``None`` entries ignored): a run bound to it stops when its viewer goes or its
    session ends, whichever comes first."""

    def __init__(self, *events) -> None:
        self.events = [e for e in events if e is not None]

    def is_set(self) -> bool:
        return any(e.is_set() for e in self.events)


class Cancelled(Exception):
    """The run was cancelled: whatever it computed is dropped."""


@contextmanager
def scope(event):     # a threading.Event or an AnyOf
    old = getattr(_local, "event", None)
    _local.event = event
    try:
        yield event
    finally:
        _local.event = old


def current():
    return getattr(_local, "event", None)


def check() -> None:
    event = current()
    if event is not None and event.is_set():
        raise Cancelled("the run was cancelled")


class Checked(list):
    """A block's input frames: each one yielded or indexed only while the run is not cancelled."""

    def __iter__(self):
        for i in range(len(self)):
            check()
            yield list.__getitem__(self, i)

    def __getitem__(self, i):
        check()
        return list.__getitem__(self, i)


def checked(frames: list) -> list:
    return Checked(frames) if current() is not None else frames
