# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The Radio Lab as a desktop application: the public tier's demo on this machine, in the browser, closed with it.

``python -m radiolab.desktop`` (or the packaged executable) starts the demo server on loopback at a free port, opens
the default browser on it, and stops when the page has been closed for ``--idle-exit`` seconds (or on Ctrl-C). It
serves what the public tier serves -- the TX and channel models, the views, the recorded RTL gallery and the board
replay when their files are in ``--data`` -- with AlgoSilicon's receiver where its wheel is installed (a packaged
build carries it), uploads and the webcam source on (this is the user's own machine), and a reference receiver plugin
offered where one is installed here. It never reaches an RTL gateway or a board.

    --data DIR   rtl_gallery.json and board_run3.views (default: RADIOLAB_DATA, else ``data`` beside the executable,
                 else ``data`` inside a packaged build, else none: the demo runs without the gallery and the replay)
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path

WHEEL_ONLY = ("RADIOLAB_PRIVATE", "wheel")  # the public tier: AlgoSilicon's receiver from its wheel alone, never a
#                                              server directory, whatever this machine holds
if __name__ == "__main__":                   # the desktop process itself (python -m): set before any import below;
    os.environ[WHEEL_ONLY[0]] = WHEEL_ONLY[1]  # importing this module (a test, a launcher) never touches os.environ
from . import release  # noqa: E402
from .demos import catalogue  # noqa: E402
from .demos.wifi import chain_arg  # noqa: E402
from .demos.wifi_public import Live, PublicApp  # noqa: E402
from .models import private  # noqa: E402
from .views.server import make_server  # noqa: E402
from .views.visitors import Visitors  # noqa: E402

GALLERY, BOARD = "rtl_gallery.json", "board_run3.views"


def data_dir(given: Path | None) -> Path | None:
    bundled = Path(__file__).resolve().parents[1] / "data"     # a packaged build carries it beside the package
    for d in (given, os.environ.get("RADIOLAB_DATA"), Path(sys.argv[0]).resolve().parent / "data", bundled):
        if d and Path(d).is_dir():
            return Path(d)
    return None


def streams(visitors: Visitors) -> int:
    with visitors.lock:
        return sum(v["streams"] for v in visitors.apps.values())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="radiolab-desktop", description=__doc__.split("\n\n")[0])
    ap.add_argument("--data", type=Path, default=None)
    ap.add_argument("--port", type=int, default=0, help="0: a free port")
    release.add_argument(ap)
    catalogue.add_argument(ap)
    ap.add_argument("--no-browser", action="store_true", help="print the URL only")
    ap.add_argument("--idle-exit", type=float, default=20.0,
                    help="stop this many seconds after the last page closed (0: never)")
    ap.add_argument("--rate", type=float, default=1.0)
    ap.add_argument("--chain", type=Path, default=None, help="a chain file (radiolab.chain/1) in place of the link's own")
    a = ap.parse_args(argv)
    demos = catalogue.page(ap, a.demos, Live.DEMO)
    os.environ[WHEEL_ONLY[0]] = WHEEL_ONLY[1]  # a launcher calling main(): the app is this process from here on
    t0 = time.perf_counter()
    data = data_dir(a.data)
    gallery = json.loads((data / GALLERY).read_text()) if data and (data / GALLERY).is_file() else None
    board = data / BOARD if data and (data / BOARD).is_file() else None
    root = Path(tempfile.mkdtemp(prefix="radiolab-desktop-"))
    chain = chain_arg(ap, a.chain)
    visitors = Visitors(lambda vid: PublicApp(root, gallery, board, local=True, chain=chain), max_visitors=4)
    srv = make_server(None, "127.0.0.1", a.port, a.rate, loop=True, visitors=visitors, updates=a.updates_from,
                      demos=demos, public=False)   # the user's own machine: the private tier
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(json.dumps({"url": url, "receiver": private.source(), "gallery": bool(gallery), "board": bool(board),
                      "ready_s": round(time.perf_counter() - t0, 3)}), flush=True)
    if not a.no_browser:
        webbrowser.open(url)
    seen, idle_since = False, None
    try:
        while not stop.wait(0.5):
            n = streams(visitors)
            seen = seen or n > 0
            idle_since = None if n else (idle_since or time.monotonic())
            if a.idle_exit and seen and idle_since and time.monotonic() - idle_since >= a.idle_exit:
                print("the page was closed: stopping", flush=True)
                break
    finally:
        srv.shutdown()
        srv.server_close()
        shutil.rmtree(root, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
