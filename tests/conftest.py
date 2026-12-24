# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Shared test setup: the ``private`` marker.

AlgoSilicon's Wi-Fi receiver model runs on its server (``radiolab.models.private``) and is not in this repository. A
test that needs it is marked ``private`` (``pytestmark = pytest.mark.private`` for a whole file); where the model is
not installed (a clone of this repository) every such test is skipped with ``NO_MODEL`` as its reason, and the rest
of the suite runs on the TX and channel models alone.

A test marked ``full`` (a whole grid where the default run takes a subset) runs only when asked for: ``-m full`` or
``RADIOLAB_FULL=1``.
"""
import os

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")      # before numpy loads: the demos share work over threads of their own

import pytest

from radiolab.models import private

NO_MODEL = ("needs AlgoSilicon's Wi-Fi receiver model (radiolab.models.private), which runs on its server and is not "
            "installed here")


def pytest_configure(config):
    config.addinivalue_line("markers", "private: needs the Wi-Fi receiver model (skipped where it is not installed)")
    config.addinivalue_line("markers", "full: the whole grid behind a default subset (run with -m full or RADIOLAB_FULL=1)")


def pytest_collection_modifyitems(config, items):
    if "full" not in (config.getoption("-m") or "") and not os.environ.get("RADIOLAB_FULL"):
        later = pytest.mark.skip(reason="the full grid: run with -m full or RADIOLAB_FULL=1")
        for item in items:
            if item.get_closest_marker("full"):
                item.add_marker(later)
    if private.available():
        return
    skip = pytest.mark.skip(reason=NO_MODEL)
    for item in items:
        if item.get_closest_marker("private"):
            item.add_marker(skip)
