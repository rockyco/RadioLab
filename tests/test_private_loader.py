# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Where the receiver model is found: the server's directory first, then an installed wheel, else nowhere.

Each case runs in a child process with ``HOME`` in a temporary directory (so the default server directory is absent)
and without site-packages (``-S``), with a stand-in ``algosilicon_wifi_rx`` package on ``PYTHONPATH`` playing the
installed wheel; the stand-ins say which one was imported.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PROBE = ("import json; from radiolab.models import private as p; m = p.wifi_rx() if p.available() else None; "
         "print(json.dumps([p.source(), getattr(m, 'WHERE', None)]))")


def _stand_in(d: Path, where: str) -> Path:
    (d / "algosilicon_wifi_rx").mkdir(parents=True)
    (d / "algosilicon_wifi_rx/__init__.py").write_text(f"WHERE = {where!r}\n")
    return d


def _probe(tmp_path, wheel: bool, private: str | None = None):
    env = {k: v for k, v in os.environ.items() if k != "RADIOLAB_PRIVATE"}
    path = [str(REPO)] + ([str(_stand_in(tmp_path / "site", "wheel"))] if wheel else [])
    env.update(HOME=str(tmp_path / "home"), PYTHONPATH=os.pathsep.join(path))
    if private is not None:
        env["RADIOLAB_PRIVATE"] = private
    # -S: no site-packages, so a wheel really installed in this interpreter does not stand in for the absent one
    r = subprocess.run([sys.executable, "-S", "-c", PROBE], cwd=tmp_path, env=env, capture_output=True, text=True,
                       timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_an_installed_wheel_is_found_without_the_server_directory(tmp_path):
    assert _probe(tmp_path, wheel=True) == ["wheel", "wheel"]


def test_without_either_there_is_no_receiver(tmp_path):
    assert _probe(tmp_path, wheel=False) == [None, None]


def test_a_named_directory_is_the_only_place_looked_in(tmp_path):
    (tmp_path / "empty").mkdir()
    assert _probe(tmp_path, wheel=True, private=str(tmp_path / "empty")) == [None, None]


def test_the_server_directory_wins_over_an_installed_wheel(tmp_path):
    server = _stand_in(tmp_path / "server", "server")
    assert _probe(tmp_path, wheel=True, private=str(server)) == ["server", "server"]


def test_wheel_only_never_reads_the_server_directory(tmp_path):
    """RADIOLAB_PRIVATE=wheel (the desktop application): the wheel, even where the default server directory holds
    the source; and nothing where no wheel is installed."""
    _stand_in(tmp_path / "home/.local/share/algosilicon/radiolab-private", "server")
    assert _probe(tmp_path, wheel=False) == ["server", "server"]          # the default directory is the server's
    assert _probe(tmp_path, wheel=True, private="wheel") == ["wheel", "wheel"]
    assert _probe(tmp_path, wheel=False, private="wheel") == [None, None]
