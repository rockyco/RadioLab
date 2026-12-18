# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Every flag of every RadioLab program either changes the run it is given to or refuses with one line
(radiolab/cli.py; 0.2.0's ``--chain`` without ``--serve`` was read, checked and then ignored, 2026-12-17).

The run programs (a command a reader types without ``--serve``) are run once per flag, the flag set away from its
default on a one-packet run: the flag passes when the run's outcome differs from the run without it (what it prints,
timings aside, and its run record) or the program refused (exit non-zero with a message); a flag that is read but
changes nothing fails like one never read. Every program's every flag is also read somewhere in the package (the
servers, which take no run without serving, are held by that alone)."""
import argparse
import ast
import importlib
import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "radiolab"
RUNS = {"radiolab.demos.wifi": ["--packets", "1"], "radiolab.demos.tone": ["--packets", "1"]}
MODES = {"serve"}            # the switch to the server: its own flags are held by cli.needs, the server not started
TIMING = re.compile(r"wall|per_s|elapsed|time")
# a value the program accepts for a flag whose content it checks (a made-up path is refused for its content, which
# would hide a flag the run then ignores: 0.2.0's --chain): data, the rule is the same for every flag
VALID = {"chain": ROOT / "demos/chains/wifi_link.json"}


def _present(mod: str) -> bool:
    try:
        return importlib.util.find_spec(mod) is not None
    except ModuleNotFoundError:
        return False


def _value(a: argparse.Action, tmp: Path) -> list[str]:
    if a.dest in VALID:
        return [str(VALID[a.dest])]
    if a.nargs == 0:
        return []
    if a.choices:
        return [str(next(c for c in a.choices if c != a.default))]
    if a.type is int:       # a default of None is the program's own (often 1): a value no program defaults to
        return [str(a.default + 1 if a.default is not None else 7919)]
    if a.type is float:
        return [str(a.default + 1.5 if a.default is not None else 1234.5)]
    if a.type is Path:
        return [str(tmp)]
    return ["x"]


def _untimed(x):
    if isinstance(x, dict):
        return {k: _untimed(v) for k, v in x.items() if not TIMING.search(k)}
    return [_untimed(v) for v in x] if isinstance(x, list) else x


def _outcome(out: str) -> str:
    """What a run shows: its printed summary and its run record, timings aside."""
    said = json.loads(out.strip().splitlines()[-1])
    record = json.loads(Path(said["run_record"]).read_text())
    return json.dumps([_untimed(said), _untimed(record)], sort_keys=True)


@pytest.mark.parametrize("mod", [m for m in RUNS if _present(m)])
def test_every_flag_of_a_run_changes_it_or_refuses(mod, tmp_path, monkeypatch, capsys):
    main = importlib.import_module(mod).main
    seen, orig = [], argparse.ArgumentParser.parse_args

    def parse(self, args=None, namespace=None):
        seen.append(self)
        return orig(self, args, namespace)

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", parse)
    base = [*RUNS[mod], "--cache", str(tmp_path / "base"), *(["--report", str(tmp_path / "r.json")]
                                                              if mod.endswith("wifi") else [])]
    capsys.readouterr()
    assert main(base) == 0
    before, parser = _outcome(capsys.readouterr().out), seen[-1]
    ignored = []
    for a in parser._actions:
        if not a.option_strings or isinstance(a, argparse._HelpAction) or a.dest in MODES:
            continue
        opt = a.option_strings[0]
        argv = [x for i, x in enumerate(base) if x != opt and (i == 0 or base[i - 1] != opt)]
        argv += [opt, *_value(a, tmp_path / a.dest)]
        try:
            main(argv)
        except SystemExit as e:
            if e.code not in (0, None):
                capsys.readouterr()
                continue            # refused, with argparse's or the program's one line
        if _outcome(capsys.readouterr().out) == before:
            ignored.append(opt)
    assert not ignored, f"{mod}: {ignored} change nothing in the run they are given to and are not refused"


def _cli_modules() -> list[Path]:
    return sorted(p for p in ROOT.rglob("*.py") if "add_argument(" in p.read_text() and p.name != "cli.py")


def test_every_flag_of_every_program_is_read_somewhere():
    text = "\n".join(p.read_text() for p in ROOT.rglob("*.py"))
    unread = []
    for p in _cli_modules():
        for node in ast.walk(ast.parse(p.read_text())):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "add_argument" and node.args and \
                    isinstance(node.args[0], ast.Constant) and str(node.args[0].value).startswith("--"):
                dest = next((k.value.value for k in node.keywords if k.arg == "dest"), None) or \
                    node.args[0].value[2:].replace("-", "_")
                if not re.search(rf"\.{dest}\b|[\"']{dest}[\"']", text.replace(f'"{node.args[0].value}"', "")):
                    unread.append(f"{p.relative_to(ROOT.parent)}: {node.args[0].value}")
    assert not unread, unread
