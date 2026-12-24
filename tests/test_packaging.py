# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""A plain ``pip install .`` carries the page, the built-in pictures and the package's own data."""
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
BUILD = "import sys; from setuptools import build_meta as b; b.build_wheel(sys.argv[1])"


def test_a_wheel_carries_the_page_and_the_pictures(tmp_path):
    pytest.importorskip("setuptools", minversion="70.1", reason="building a wheel needs setuptools 70.1 or newer "
                        "(pip install -e '.[test]')")
    src, out = tmp_path / "src", tmp_path / "out"
    skip = shutil.ignore_patterns("__pycache__")
    for d in ("radiolab", "web", "vectors/media"):
        if (REPO / d).is_dir():
            shutil.copytree(REPO / d, src / d, ignore=skip)
    for f in ("pyproject.toml", "setup.py", "MANIFEST.in", "README.md", "LICENSE", "NOTICE"):
        shutil.copy(REPO / f, src / f)
    out.mkdir()
    r = subprocess.run([sys.executable, "-c", BUILD, str(out)], cwd=src, capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stderr[-2000:]
    held = set(zipfile.ZipFile(next(out.glob("*.whl"))).namelist())
    want = {f"radiolab/web/{p.name}" for p in (REPO / "web").iterdir()}
    want |= {f"radiolab/media/{p.name}" for p in (REPO / "vectors/media").glob("*")}
    want |= {str(p.relative_to(REPO)) for p in (REPO / "radiolab").rglob("*.py")}
    want |= {str(p.relative_to(REPO)) for p in (REPO / "radiolab/demos/chains").glob("*.json")}
    assert "radiolab/web/index.html" in want and not want - held
