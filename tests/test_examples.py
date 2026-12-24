# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The examples of docs/EXTENDING.md run as it says, without a server."""
import json
import re
import subprocess
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
GUIDE = REPO / "docs/EXTENDING.md"
CLIP = """
import json, sys
from pathlib import Path
sys.path.insert(0, "examples")
import clip_block
from radiolab.demos.wifi import load_chain
from radiolab.demos.wifi_live import Live
live = Live(Path(sys.argv[1]), {"tx": {"packets": 2}}, chain=load_chain(Path("examples/wifi_clip.json")))
msgs = list(live.factory("math"))
block = next(b for b in msgs[0][1]["graph"]["blocks"] if b["name"] == "clip")
print(json.dumps({"title": block["title"], "views": sorted({v for v, h, _ in msgs[1:] if h.get("block") == "clip"})}))
"""


def _python(*args):
    r = subprocess.run([sys.executable, *args], cwd=REPO, capture_output=True, text=True, timeout=600,
                       env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(REPO)})
    assert r.returncode == 0, r.stderr
    return r.stdout.strip().splitlines()[-1]


def test_the_new_block_is_drawn_in_the_wifi_link(tmp_path):
    out = json.loads(_python("-c", CLIP, str(tmp_path)))
    assert out == {"title": "Clipping amplifier", "views": ["spectrum"]}


def test_the_new_block_clips():
    code = ("import sys, numpy as np; sys.path.insert(0, 'examples'); import clip_block as C; from radiolab.core import Frame;"
            "x = np.array([0, 1, 1, 4], np.complex64); y = C.clip([Frame(x, {'packet': 0})], 0.0)[0].data;"
            "print(*np.abs(y))")
    assert np.allclose([float(v) for v in _python("-c", code).split()], [0, 1, 1, np.sqrt(6)])


def test_the_new_demo_prints_its_views():
    assert _python("examples/mini_demo.py") == "8 packets; views: ['constellation', 'spectrum', 'waterfall']"


def test_the_guide_names_files_that_exist_and_runs_only_the_examples():
    text = GUIDE.read_text()
    commands = [c for block in re.findall(r"```sh\n(.*?)```", text, re.S) for c in block.splitlines()]
    assert commands and all(re.match(r"python examples/(clip_block|mini_demo)\.py\b", c) for c in commands)
    named = re.findall(r"\b(?:examples|radiolab|docs)/[\w/]+\.(?:py|json|md)\b", text)
    assert named and all((REPO / p).is_file() for p in named)
