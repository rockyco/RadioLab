# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The receiver model, which is not in this repository: AlgoSilicon's server, or its prebuilt wheel.

The Wi-Fi receiver behind the demo is AlgoSilicon's real model, the one its RTL and board runs are judged against. It is
never committed here. It is found in one of two places, in this order:

1. the package ``algosilicon_wifi_rx`` in the directory named by ``RADIOLAB_PRIVATE`` (default
   ``~/.local/share/algosilicon/radiolab-private``): AlgoSilicon's server;
2. the same package installed as AlgoSilicon's prebuilt wheel (``pip install algosilicon_wifi_rx-*.whl``, compiled
   extensions only), looked for only while ``RADIOLAB_PRIVATE`` is unset: a directory named explicitly is the one
   place looked in, so naming an empty one is a clone with no receiver whatever is installed.
   ``RADIOLAB_PRIVATE=wheel`` looks for the wheel alone, never a server directory (the desktop application).

Without either, the TX and channel run and the RX and compare panels say where the receiver is. The page shows what
the model computes (stage views, packet results, verdicts) and its curated code (``models/wifi/rx_code.json``), never
the model itself.

Which receiver the demo runs (``RADIOLAB_RX``): ``auto`` (the default) AlgoSilicon's where it is installed, else the
open textbook receiver (``models/wifi/rx_open.py``, Apache-2.0), so a clone always decodes; ``private`` AlgoSilicon's
alone (none without it); ``open`` the open receiver even where AlgoSilicon's is installed; ``none`` no receiver (the
RX and compare panels then say where AlgoSilicon's runs).

    receiver()       -> "server" | "wheel" | "open" | None: the receiver the demo runs
    rx(), rx_stages() -> that receiver's package and its stage module (for the open one, rx_open both)
    wifi_rx()        -> the package (receive(x, taps=False) -> dict)
    wifi_rx_model()  -> its stage module (the functions the stage knobs substitute)
    available()      -> bool
    source()         -> "server" | "wheel" | None
"""
from __future__ import annotations

import importlib
import importlib.util
import os
import sys
from pathlib import Path

PACKAGE = "algosilicon_wifi_rx"
STAGE_MODULE = "fixtures_references_wifi_rx_rx_model"
DEFAULT = Path.home() / ".local/share/algosilicon/radiolab-private"
WHEEL_ONLY = "wheel"


class PrivateModelMissing(ImportError):
    pass


def root() -> Path:
    return Path(os.environ.get("RADIOLAB_PRIVATE") or DEFAULT)


def source() -> str | None:
    named = os.environ.get("RADIOLAB_PRIVATE")
    if named != WHEEL_ONLY and (root() / PACKAGE / "__init__.py").is_file():
        return "server"
    if named and named != WHEEL_ONLY:
        return None
    try:
        return "wheel" if importlib.util.find_spec(PACKAGE) is not None else None
    except (ImportError, ValueError):
        return None


def available() -> bool:
    return source() is not None


def wifi_rx():
    where = source()
    if where is None:
        where_looked = ("is not installed as AlgoSilicon's prebuilt wheel" if os.environ.get("RADIOLAB_PRIVATE") ==
                        WHEEL_ONLY else f"is neither under {root()} nor installed as AlgoSilicon's prebuilt wheel")
        raise PrivateModelMissing(f"the Wi-Fi receiver model is not installed here ({PACKAGE} {where_looked}); this "
                                  f"repository carries its curated code, not the model")
    if where == "server":
        path = str(root())
        if path not in sys.path:
            sys.path.insert(0, path)    # ahead of site-packages: the server's model wins over an installed wheel
    return importlib.import_module(PACKAGE)


def wifi_rx_model():
    wifi_rx()
    return importlib.import_module(f"{PACKAGE}.{STAGE_MODULE}")


RX_ENV = "RADIOLAB_RX"
RX_MODES = ("auto", "private", "open", "none")
OPEN = "open"


def receiver() -> str | None:
    """The receiver the demo runs under ``RADIOLAB_RX`` (module docstring)."""
    mode = os.environ.get(RX_ENV) or "auto"
    if mode not in RX_MODES:
        raise ValueError(f"{RX_ENV}={mode!r}: one of {RX_MODES}")
    if mode == "none":
        return None
    if mode == "open":
        return OPEN
    where = source()
    return where if where is not None or mode == "private" else OPEN


def rx():
    """The package of the receiver the demo runs (receive(x, taps=False) -> dict)."""
    if receiver() == OPEN:
        return importlib.import_module("radiolab.models.wifi.rx_open")
    return wifi_rx()


def rx_stages():
    """Its stage module: the functions and constants the stage knobs substitute."""
    if receiver() == OPEN:
        return importlib.import_module("radiolab.models.wifi.rx_open")
    return wifi_rx_model()


rx_model = rx_stages   # the earlier name, kept for existing imports
