# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The release series of the flowgraph: what this checkout is, what each release changed, and what it can be updated to.

    python -m radiolab.release                          this release and its changes
    python -m radiolab.release updates --from SOURCE    the newer releases SOURCE holds; SOURCE is a releases.json, a
                                                        checkout of this repository, or an https URL of the file
    python -m radiolab.release notes                    the README's release list, rendered from releases.json
                          exit 0, 127 when SOURCE could not be read

``radiolab/releases.json`` is the one source, newest first: {version, date, title, changes, breaking, harness, rtl_pins,
references} and, optionally, ``plain``: the changes in a visitor's words (no module path, command or internal name),
the only words a public server's release panel shows (``Page(public=True)``: version, date and ``plain``). ``major.minor`` is the series. A release of the same series never breaks a profile; a new series may, and
lists what breaks. A profile names the series it was written for (``SERIES``), and a core of another series refuses to
start it. ``harness`` is the harness commit the release was cut from, ``rtl_pins`` the pin of each system's hosted RTL,
``references`` the lab commit of each protocol model the harness holds as a copy. The newest entry may have the date
null: not released yet, so it has no harness commit, is never offered as an update and gets no tag.

``/api/release`` also names ``commit``, the lab commit the running files were built from, so the live version can be
checked from outside: ``build.json`` beside this file, which deploy/public/bundle.py writes into a release's app/ (the
host has no repository, so it is never asked of git); null in a checkout, which has no build stamp.

Nothing is fetched unless it is asked for. What a SOURCE says is data from elsewhere: checked here, shown as plain text."""
from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from .core.jsonin import parse_json

HERE = Path(__file__).resolve().parent
FILE = HERE / "releases.json"
BUILD = HERE / "build.json"         # {"lab_commit", "bundle"}: written by deploy/public/bundle.py, absent in a checkout
COMMIT = re.compile(r"[0-9a-f]{40}")
KEYS = ("version", "date", "title", "changes", "breaking", "harness", "rtl_pins", "references")
SHOWN = ("version", "date", "title", "changes", "breaking")
OPTIONAL = ("plain",)       # the changes in a visitor's words
VERSION = re.compile(r"(0|[1-9]\d{0,4})\.(0|[1-9]\d{0,4})\.(0|[1-9]\d{0,4})")
MAX_BYTES, TIMEOUT_S, KEEP_S = 1 << 20, 10.0, 600.0
LOCAL = ("127.0.0.1", "localhost", "::1")


class Refused(Exception):
    """A release list that does not hold, a source that cannot be read, or a profile of another series."""


def number(version: str) -> tuple[int, int, int]:
    m = VERSION.fullmatch(version) if isinstance(version, str) else None
    if not m:
        raise Refused(f"{version!r} is not a version (major.minor.patch)")
    return tuple(int(x) for x in m.groups())


def series(version: str) -> str:
    return "{}.{}".format(*number(version))


def checked(releases) -> list[dict]:
    """``releases`` when it is a release list: every key, newest first, each version once, only the newest undated."""
    if not isinstance(releases, list) or not releases:
        raise Refused("a release list is a non-empty list")
    for i, r in enumerate(releases):
        if not isinstance(r, dict) or not set(KEYS) <= set(r) <= set(KEYS + OPTIONAL):
            raise Refused(f"release {i}: its keys are not {list(KEYS)}")
        number(r["version"])
        if not isinstance(r["title"], str) or not r["title"]:
            raise Refused(f"{r['version']}: no title")
        for k in ("changes", "breaking", *(k for k in OPTIONAL if k in r)):
            if not isinstance(r[k], list) or not all(isinstance(x, str) and x for x in r[k]):
                raise Refused(f"{r['version']}: {k} is not a list of texts")
        if not r["changes"] or not isinstance(r["rtl_pins"], dict) or not isinstance(r["references"], dict):
            raise Refused(f"{r['version']}: it names no change, or its pins are not tables")
        if r["date"] is None:
            if i or r["harness"] is not None:
                raise Refused(f"{r['version']}: only the newest may be unreleased, and it names no harness commit yet")
        elif not re.fullmatch(r"\d{4}-\d\d-\d\d", str(r["date"])) or not re.fullmatch(r"[0-9a-f]{40}", str(r["harness"])):
            raise Refused(f"{r['version']}: a release has a date (YYYY-MM-DD) and the harness commit it was cut from")
    for newer, older in zip(releases, releases[1:]):
        if number(newer["version"]) <= number(older["version"]):
            raise Refused(f"{newer['version']} stands before {older['version']}: the list is newest first, each once")
        if newer["breaking"] and series(newer["version"]) == series(older["version"]):
            raise Refused(f"{newer['version']} breaks something inside its series: it starts a new one")
    return releases


def load(path: Path = FILE) -> list[dict]:
    try:
        return checked(json.loads(Path(path).read_text()))
    except (OSError, ValueError) as e:
        raise Refused(f"{Path(path).name}: {e}") from None


def current() -> dict:
    return load()[0]


def built_commit(build: Path | None = None) -> str | None:
    """The lab commit the bundle holding this file was built from (its build stamp), None without a valid stamp."""
    try:
        c = json.loads((build or BUILD).read_text()).get("lab_commit")
    except (OSError, ValueError, AttributeError):
        return None
    return c if isinstance(c, str) and COMMIT.fullmatch(c) else None


def require(wanted: str | None, who: str) -> None:
    """Refuse a profile written for another series of the core (its hooks may mean something else here)."""
    have = series(current()["version"])
    if wanted != have:
        raise Refused(f"{who} names the flowgraph series {wanted}; this core is {have}"
                      if wanted else f"{who} names no flowgraph series (SERIES); this core is {have}")


def read(source: str) -> list[dict]:
    """The release list of ``source``: a file, a checkout, or a URL (https, or http on this machine)."""
    if "://" not in str(source):
        p = Path(source).expanduser()
        return load(p / "radiolab/releases.json" if p.is_dir() else p)
    u = urlsplit(source)
    if u.scheme != "https" and not (u.scheme == "http" and u.hostname in LOCAL):
        raise Refused("an update source is an https URL, a file or a checkout")
    try:
        with urllib.request.urlopen(source, timeout=TIMEOUT_S) as r:
            body = r.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise Refused(f"the update source is over {MAX_BYTES} bytes")
        return checked(parse_json(body))
    except (OSError, ValueError) as e:                       # URLError and HTTPError are OSErrors
        raise Refused(f"the update source could not be read: {e}") from None


def updates(version: str, releases: list[dict]) -> list[dict]:
    """The released versions newer than ``version``: those of its own series first (kind "patch": nothing breaks), then
    newer series (kind "series": see `breaking`, which collects every release from here to it); newest first in each."""
    newer = [r for r in releases if r["date"] is not None and number(r["version"]) > number(version)]
    own = [r for r in newer if series(r["version"]) == series(version)]
    shown = lambda r: {k: r[k] for k in SHOWN + OPTIONAL if k in r}     # noqa: E731
    out = [{**shown(r), "kind": "patch", "tag": f"v{r['version']}"} for r in own]
    for r in newer:
        if r not in own:
            breaks = [b for s in reversed(newer) if number(s["version"]) <= number(r["version"]) for b in s["breaking"]]
            out.append({**shown(r), "breaking": breaks, "kind": "series", "tag": f"v{r['version']}"})
    return out


def notes(releases: list[dict]) -> str:
    """The README's release list."""
    out = []
    for r in releases:
        out += [f"### {r['version']} ({r['date'] or 'not released yet'}): {r['title']}", "", *(f"- {c}" for c in r["changes"])]
        out += ["", "Breaks:", "", *(f"- {b}" for b in r["breaking"])] if r["breaking"] else []
        out.append("")
    return "\n".join(out)


class Page:
    """What the page's release panel asks: this release, and the updates of the source the server was given, read when
    a reader asks and kept for KEEP_S (a failure too), so a public page is no way to make the server fetch at will.
    ``public``: each release as a visitor reads it, its version, date and plain-words changes only (``plain``)."""

    def __init__(self, source: str | None = None, public: bool = False) -> None:
        self.source, self.lock, self.kept, self.commit = source, threading.Lock(), None, built_commit()
        self.public = public

    @staticmethod
    def plain(r: dict) -> dict:
        """A release as a public page shows it: its version, its date and its changes in plain words."""
        return {"version": r["version"], "date": r["date"], "changes": list(r.get("plain") or [])}

    def api(self, method: str, path: str) -> tuple[int, dict] | None:
        if method != "GET" or path not in ("/api/release", "/api/release/updates"):
            return None
        if path == "/api/release":
            r = current()
            if self.public:
                return 200, {**self.plain(r), "updates": self.source is not None}
            return 200, {**{k: r[k] for k in SHOWN}, "series": series(r["version"]), "updates": self.source is not None,
                         "commit": self.commit}
        if self.source is None:
            return 404, {"state": "no source", "message": "this server was started without an update source"}
        with self.lock:
            if self.kept is None or time.monotonic() - self.kept[0] > KEEP_S:
                self.kept = (time.monotonic(), self._ask())
            status, out = self.kept[1]
        if self.public and status == 200:
            return status, {**out, "updates": [{**self.plain(u), "kind": u["kind"]} for u in out["updates"]]}
        return status, out

    def _ask(self) -> tuple[int, dict]:
        try:
            return 200, {"state": "ok", "updates": updates(current()["version"], read(self.source))}
        except Refused as e:
            print(f"release updates: {e}", file=sys.stderr, flush=True)       # the source's place stays on the server
            return 502, {"state": "could not run", "message": "the update source could not be read"}


def add_argument(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--updates-from", default=None, metavar="SOURCE",
                    help="a releases.json, a checkout or an https URL: the page can then list newer releases")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m radiolab.release", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd")
    up = sub.add_parser("updates")
    up.add_argument("--from", dest="source", required=True)
    sub.add_parser("notes")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "notes":
            print(notes(load()), end="")
        elif a.cmd == "updates":
            have = current()["version"]
            found = updates(have, read(a.source))
            print(f"{have}: {len(found)} newer release(s)")
            for u in found:
                print(f"\n{u['tag']} ({u['date']}, {'same series' if u['kind'] == 'patch' else 'a new series'}): {u['title']}")
                print("\n".join([*(f"  - {c}" for c in u["changes"]), *(f"  - breaks: {b}" for b in u["breaking"])]))
                print(f"  take it: git fetch --tags && git checkout {u['tag']}")
        else:
            print(notes([current()]), end="")
    except Refused as e:
        print(f"could not run: {e}", file=sys.stderr)
        return 127
    return 0


if __name__ == "__main__":
    sys.exit(main())
