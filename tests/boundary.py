#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The public boundary of the radio-lab demo tree: what may never leave the harness.

    radiolab_boundary.py <root> [--leaf-graph <private rx_graph.json>]
                                     # exit 0 clean, 1 with every refusal printed, 127 could not run

The demo's public repository carries math models, the flowgraph framework and gold vectors. It never
carries a fixed-point or cycle model, RTL, a netlist or bitstream, harness code, or vendor (MATLAB) code
or data (plan 2026-12-08, Global Constraints). This gate holds that by what it can see in the files:

- a path whose name contains `fixed` or `cycle` (the harness's own names for the models that stay);
- a Python import of the harness (`tools`, `rtl_agent`, `primitives`, `fixtures`) or of any module whose
  name contains `fixed` or `cycle` (read with `ast`; a file that does not parse is refused, it hides them);
- a file with an RTL, netlist, device-image or MATLAB extension;
- a text file matching the vendor pattern of `rtl_agent/delivery/math_ship.py` (copied as a literal, so
  this module stays standard library only and is mirrored into the public repo as `tests/boundary.py`;
  `tests/test_radiolab_boundary.py` holds the two patterns equal);
- with `--leaf-graph`: a text file naming a leaf of a receiver (an instance of its top, or a glue module), read
  from its private leaf graph at gate time (written by tools/radiolab_rx_graph.py). The public demo shows a receiver
  only as coarse stages (user ruling 2026-12-08); a required leaf scan whose graph is absent is could-not-run.

A root that is absent, or holds no file, is could-not-run (127): a gate that ranged over nothing does not
pass."""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

PRIVATE_WORDS = re.compile(r"fixed|cycle", re.I)
HARNESS = ("tools", "rtl_agent", "primitives", "fixtures")
REFUSED_EXT = (".v", ".sv", ".svh", ".vhd", ".vhdl", ".dcp", ".edf", ".edif", ".bit", ".xsa",
               ".m", ".mat", ".slx", ".mlx")
# a compiled model (the receiver's prebuilt wheel, or an extension unpacked from it) is distributed apart, never here
COMPILED_EXT = (".whl", ".so", ".pyd", ".dylib", ".egg")
# a byte copy of rtl_agent.delivery.math_ship.VENDOR (held equal by tests/test_radiolab_boundary.py)
VENDOR = re.compile(r"(?i)\bmathworks\b|copyright[^\n]*\bmathworks\b|\bmatlab example\b")
SKIP_DIRS = (".git",)
COULD_NOT_RUN = 127

MIRROR_TEST = '''"""The public boundary: nothing private in this tree. Mirrored from the harness
(tools/radiolab_boundary.py, its installer); edit it there, never here."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import boundary  # noqa: E402


def test_the_tree_holds_nothing_private():
    assert boundary.scan(Path(__file__).resolve().parents[1]) == []
'''


def venvs(root: Path) -> set[str]:
    """Top-level directories that are Python virtual environments (hold pyvenv.cfg): installed third-party code a
    reader made by following the README, never part of the repo. Only directly under root, so a pyvenv.cfg planted
    deeper hides nothing."""
    return {d.name for d in root.iterdir() if d.is_dir() and (d / "pyvenv.cfg").is_file()}


def files(root: Path) -> list[Path]:
    """Every file under root, .git/ and top-level virtual environments skipped, in a fixed order."""
    skip_top = venvs(root)
    return sorted(p for p in root.rglob("*")
                  if p.is_file() and not any(part in SKIP_DIRS for part in p.relative_to(root).parts)
                  and p.relative_to(root).parts[0] not in skip_top)


def _private_module(name: str) -> str | None:
    """Why an imported module is private, or None."""
    if name.split(".")[0] in HARNESS:
        return f"imports the harness module {name}"
    if PRIVATE_WORDS.search(name):
        return f"imports {name}, a fixed-point or cycle model by its name"
    return None


def imports(text: str) -> list[str]:
    """The refusals of one Python source's imports; a source that does not parse is one refusal."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError) as e:
        return [f"does not parse as Python ({e.__class__.__name__}), so its imports cannot be read"]
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module] if node.module else []
            top = (node.module or "").split(".")[0]
            # `from pkg import <module>` imports the module by its alias; the standard library's own
            # names (itertools.cycle) are not models
            if node.level or top not in sys.stdlib_module_names:
                names += [a.name for a in node.names if PRIVATE_WORDS.search(a.name)]
        else:
            continue
        out += [why for n in names if (why := _private_module(n))]
    return out


def leaf_names(graph: Path) -> re.Pattern | None:
    """A word pattern of the RX leaf graph's instance names and glue module names (None when it names none)."""
    import json
    nodes = json.loads(Path(graph).read_text())["nodes"]
    names = {n["name"] for n in nodes if n.get("kind") != "pseudo"} | {n["module"] for n in nodes
                                                                      if n.get("kind") == "glue"}
    return re.compile(r"\b(?:%s)\b" % "|".join(map(re.escape, sorted(names, key=len, reverse=True)))) if names else None


def check(root: Path, f: Path, leaf: re.Pattern | None = None) -> list[str]:
    """The refusals of one file (`leaf`: leaf_names' pattern, or None for no leaf scan)."""
    rel = f.relative_to(root).as_posix()
    out = []
    if PRIVATE_WORDS.search(rel):
        out.append("its path names a fixed-point or cycle model")
    if f.suffix.lower() in REFUSED_EXT:
        out.append(f"{f.suffix} is RTL, a netlist, a device image or MATLAB code or data")
    if f.suffix.lower() in COMPILED_EXT:
        out.append(f"{f.suffix} is a compiled model (distributed apart from the repository)")
    try:
        text = f.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        text = None                                          # binary: no text rule applies
    if text is not None:
        if VENDOR.search(text):
            out.append("its text matches the vendor pattern")
        if f.suffix == ".py":
            out += imports(text)
        if leaf is not None and (m := leaf.search(text)):
            out.append(f"names the RX leaf {m.group(0)} (the public RX is coarse stages only)")
    return [f"{rel}: {why}" for why in out]


def scan(root: Path, leaf: re.Pattern | None = None) -> list[str]:
    """Every refusal in the tree at root, one line each."""
    root = Path(root)
    return [r for f in files(root) for r in check(root, f, leaf)]


def install_mirror(repo: Path) -> list[Path]:
    """Write the public repo's copy of this gate (tests/boundary.py, byte-identical) and the test that runs it on
    the repo root (tests/test_boundary.py). Returns the two paths."""
    tests = Path(repo) / "tests"
    tests.mkdir(parents=True, exist_ok=True)
    mod, test = tests / "boundary.py", tests / "test_boundary.py"
    mod.write_bytes(Path(__file__).read_bytes())
    test.write_text(MIRROR_TEST)
    return [mod, test]


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    graph = None
    if len(argv) == 3 and argv[1] == "--leaf-graph":
        argv, graph = argv[:1], Path(argv[2])
    if len(argv) != 1:
        print("usage: radiolab_boundary.py <root> [--leaf-graph <rx_graph.json>]", file=sys.stderr)
        return 2
    root = Path(argv[0])
    if graph is not None and not graph.is_file():
        print(f"could not run: the leaf scan was required and the private leaf graph is absent: {graph.name}",
              file=sys.stderr)
        return COULD_NOT_RUN
    if not root.is_dir():
        print(f"could not run: {root} is not a directory", file=sys.stderr)
        return COULD_NOT_RUN
    if not files(root):
        print(f"could not run: {root} holds no file (a gate over nothing does not pass)", file=sys.stderr)
        return COULD_NOT_RUN
    refusals = scan(root, leaf_names(graph) if graph is not None else None)
    for r in refusals:
        print(r)
    print(f"{len(refusals)} refusal(s) in {root}" if refusals else f"clean: {root}")
    return 1 if refusals else 0


if __name__ == "__main__":
    sys.exit(main())
