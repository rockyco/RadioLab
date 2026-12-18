# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The command-line rule every RadioLab program keeps: a flag either changes the run it is given to or refuses with
one line (exit 2). A flag read only in one mode (``--serve``, ``--rtl-origin``, ``--board-url``) is refused when
given without it, never silently ignored. tests/test_cli_flags.py holds every program's parser to the rule."""
from __future__ import annotations

import argparse


def flag(dest: str) -> str:
    return "--" + dest.replace("_", "-")


def needs(ap: argparse.ArgumentParser, args: argparse.Namespace, rules: dict[str, tuple[str, ...]]) -> None:
    """``rules`` {dest: modes}: refuse each dest given away from its default while none of its modes is given."""
    for dest, modes in rules.items():
        if getattr(args, dest) != ap.get_default(dest) and not any(getattr(args, m) for m in modes):
            ap.error(f"{flag(dest)} needs {' or '.join(map(flag, modes))}: without it the run never reads it")
