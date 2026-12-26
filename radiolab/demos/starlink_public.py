# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The public tier of the satellite internet downlink demo, served at ``/starlink/`` beside the Wi-Fi demo (``wifi_public``).

``math``   the model, computed here at each visitor's own settings.
``rtl``    the results kept in ``vectors/starlink``, simulated beforehand for the pass as it starts (``starlink_rtl``).
``board``  none, and the page says so.

A frame is fixed by the settings of its moment, and one costs more than a second of a core. ``Frames`` therefore keeps what was
computed for every visitor, in a bounded store, and computes one frame at a time: however many visitors ask, the computing takes
one core at most, and a setting someone waits for goes before a frame computed ahead. The computing is done in a process of its
own (``Apart``; this module run as a program), or the Wi-Fi visitors' runs, which hold this one's interpreter, would keep it waiting.

``mount`` gives the server its page, or nothing where the models are not installed.
"""
from __future__ import annotations

import os
import pickle
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from pathlib import Path

import numpy as np

from ..core import cancel as CX
from ..models import starlink as SAT
from ..views import front, server
from ..views.visitors import Visitors
from . import catalogue
from .starlink import PICTURE, App, Starlink, computed, frame_data

AT = "/starlink"
STORE_BYTES = 420 << 20                    # the whole starting pass is 37 frames of 10 MB; the rest is for other settings
LOOK_S = 0.25                              # how often one that waits looks whether its visitor has gone

FRONT = front.Front(
    name="RadioLab: satellite internet downlink", title="RadioLab: reading a satellite internet signal",
    sentence="A satellite passes overhead at 27,000 km/h. A receiver must find its signal, follow the shifting frequency and read a picture out of it. "
             "Open a block to see its step, or change the signal, the orbit or the receiver's clock.",
    note="The signal is our own, generated here the way published research describes the Starlink downlink; nothing is received from a satellite. "
         "Independent work, not affiliated with SpaceX. The RTL results were simulated beforehand. There is no FPGA board run.",
    description="A simulated satellite pass in the browser: find a frame, follow its Doppler shift, correct its errors and see how much of a picture arrives. "
                "Our own generated signal; independent work, not affiliated with SpaceX.",
    site="https://radiolab.algosilicon.com" + AT,
    picture=("/share.png", server.WEB / "share_satellite.png", "RadioLab: the blocks of a simulated satellite downlink, joined in a graph"),
    links=(("RadioLab source code", "https://github.com/rockyco/RadioLab"), ("algosilicon.com", "https://algosilicon.com")))


def small(channel: dict, received: dict) -> tuple[dict, dict]:
    """A frame without what no view draws, its long arrays in single precision (the RTL digest reads the samples so already)."""
    frame = received["frame"]
    if frame is not None:
        frame = {k: v for k, v in frame.items() if k not in ("before", "h", "slope", "rec")}
    return {**channel, "y": channel["y"].astype(np.complex64)}, {**received, "metric": received["metric"].astype(np.float32), "frame": frame}


def _bytes(o) -> int:
    return o.nbytes if isinstance(o, np.ndarray) else sum(map(_bytes, o.values())) if isinstance(o, dict) else 0


class Frames:
    """The frames computed so far, by their settings: at most ``most`` bytes, one computed at a time. ``pinned`` ones are
    never put out (visitors walk round the pass, and a store that drops the oldest would drop each just before it is due)."""

    def __init__(self, pinned=lambda key: False, most: int = STORE_BYTES) -> None:
        self.pinned, self.most, self.held = pinned, most, 0
        self.kept: OrderedDict = OrderedDict()
        self.turn = threading.Condition()
        self.busy, self.waiting = False, 0          # waiting: visitors who look at a loading line now

    def get(self, key, compute, urgent: bool):
        with self.turn:
            self.waiting += urgent
            try:
                while key not in self.kept and (self.busy or (self.waiting and not urgent)):
                    CX.check()                      # its visitor has gone: leave the queue
                    self.turn.wait(LOOK_S)
                if key in self.kept:
                    self.kept.move_to_end(key)
                    return self.kept[key]
                CX.check()
                self.busy = True
            finally:
                self.waiting -= urgent
                self.turn.notify_all()
        try:
            made = compute()
        except BaseException:
            made = None
            raise
        finally:
            with self.turn:
                self.busy = False
                if made is not None:
                    self._keep(key, made)
                self.turn.notify_all()
        return made

    def _keep(self, key, made) -> None:
        self.kept[key] = made
        self.held += sum(map(_bytes, made))
        for old in [k for k in self.kept if k != key and not self.pinned(k)]:
            if self.held <= self.most:
                break
            self.held -= sum(map(_bytes, self.kept.pop(old)))


class Apart:
    """The frames computed in one process of their own, which ends with this one (its input closes). ``Frames`` asks one at a time."""

    def __init__(self) -> None:
        self.lock, self.worker = threading.Lock(), None

    def frame(self, *asked) -> tuple[dict, dict]:
        with self.lock:
            for last in (False, True):             # a process that ended (out of memory, say) is started again, once
                if self.worker is None:
                    self.worker = subprocess.Popen([sys.executable, "-m", __name__], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
                try:
                    pickle.dump(asked, self.worker.stdin)
                    self.worker.stdin.flush()
                    fine, made = pickle.load(self.worker.stdout)
                    break
                except (OSError, EOFError, pickle.UnpicklingError):
                    self._end()
                    if last:
                        raise
        if not fine:
            raise RuntimeError(f"the frame was not computed: {made}")
        return made

    def _end(self) -> None:
        worker, self.worker = self.worker, None
        if worker is not None:
            worker.kill()
            for pipe in (worker.stdin, worker.stdout):
                try:
                    pipe.close()
                except OSError:                    # what it had not read yet
                    pass
            worker.wait()

    def close(self) -> None:
        with self.lock:
            self._end()


def work(asked, answers) -> None:
    """The process ``Apart`` starts: reads what a frame is asked for, writes the frame, until its input closes."""
    link, data = SAT.link(), frame_data(PICTURE.read_bytes())[1]
    while True:
        try:
            s, geometry, snr = pickle.load(asked)
        except EOFError:
            return
        try:
            t0 = time.perf_counter()
            channel, received = small(*computed(link, data, s, geometry, snr))
            answer = True, ({**channel, "took_s": time.perf_counter() - t0}, received)
        except Exception as e:                     # noqa: BLE001 -- told to the one who asked; the next frame may be fine
            answer = False, f"{type(e).__name__}: {e}"
        pickle.dump(answer, answers, pickle.HIGHEST_PROTOCOL)
        answers.flush()


def _key(sky: dict) -> tuple:
    return tuple(sorted(sky.items()))


def _of_the_first_pass(key: tuple) -> bool:
    return {k: v for k, v in key if k != "at"} == {k: v for k, v in Starlink.DEFAULTS["sky"].items() if k != "at"}


class PublicStarlink(Starlink):
    """The demo as anyone may use it: the frames come from the shared store; no error text, no build id."""
    RELEASE_NOTES = "radiolab"                   # the page's version button, as the Wi-Fi demo's
    expose_errors = label_ids = False

    def __init__(self, cache_dir: Path, frames: Frames, apart: Apart) -> None:
        self.frames, self.apart = frames, apart
        super().__init__(cache_dir)

    def _frame(self, s, geometry, snr, name):
        return self.frames.get(_key(s), lambda: self.apart.frame(s, geometry, snr), urgent=name == "session")

    def next_run(self, backend=None):
        """The core waits here for the frame computed ahead, and hears no command of its visitor meanwhile. Here that frame lets
        every other visitor's go first, so the page stays on the frame it has, listens, and asks again one packet interval later."""
        ahead = self._ahead
        if ahead is not None and not ahead["done"].is_set():
            return ()
        return super().next_run(backend)


def mount(root: Path, visitors: Visitors) -> dict[str, server.Mount]:
    """{AT: the demo's page} over ``visitors``' one registry; {} where the models are not installed."""
    if SAT.link() is None:
        return {}
    frames, apart = Frames(_of_the_first_pass), Apart()
    App(root, lambda at: PublicStarlink(at, frames, apart)).close()          # the models and the picture load, or the server says why
    return {AT: server.Mount(visitors.seat("starlink", lambda vid: App(root, lambda at: PublicStarlink(at, frames, apart))),
                             catalogue.Page(Starlink.DEMO, [{"id": "wifi", "url": "../"}]), FRONT)}


if __name__ == "__main__":
    answers = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)                                  # a stray print goes to the log, not into an answer
    work(sys.stdin.buffer, answers)
