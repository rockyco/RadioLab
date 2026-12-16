# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The public boundary: nothing private in this tree. Mirrored from the harness
(tools/radiolab_boundary.py, its installer); edit it there, never here."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import boundary  # noqa: E402


def test_the_tree_holds_nothing_private():
    assert boundary.scan(Path(__file__).resolve().parents[1]) == []
