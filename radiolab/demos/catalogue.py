# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The demos this package holds: one entry per profile, the one list that a page's Demo menu, the profile contract test
and a deployment read. A new demo adds its entry here; nothing else in the neutral core names it.

    DEMOS          the entries, each {id, title, summary, profile, serve}: ``profile`` is the flow.Live subclass
                   ("module:Class"), whose ``DEMO`` is the entry's id; ``serve`` the module whose ``serve`` command
                   runs its full tier
    entry(id)      one entry; an unknown id is refused by name
    profile(id)    the profile class, imported on demand (a demo's models load only when it is asked for)
    listed(path)   a deployment's ``--demos FILE``: a JSON list of {"id", "url"}, where each other demo runs
    Page           GET /api/demos: {"current": id, "demos": [{id, title, summary, url}]}, the server's own demo first
                   ("./"), then each one the file names. A demo nobody serves is never listed: the menu offers only
                   demos that run.
"""
from __future__ import annotations

import argparse
import importlib
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from ..core.jsonin import parse_json

DEMOS: tuple[dict, ...] = (
    {"id": "wifi", "title": "Wi-Fi 802.11 a/n/ac",
     "summary": "An 802.11 a/n/ac link -- source, MAC, PHY, channel, receiver and the MAC that answers -- each block "
                "on the model, the RTL or the board.",
     "profile": "radiolab.demos.wifi_live:Live", "serve": "radiolab.demos.wifi"},
    {"id": "wlansync", "title": "Wi-Fi sync (WLAN_Sync)",
     "summary": "The synchronisation front of an 802.11 receiver: find the packet, estimate and remove the carrier "
                "offset, find its first sample; each estimate judged against the truth.",
     "profile": "radiolab.demos.wlansync:Wlansync", "serve": "radiolab.demos.wlansync"},
    {"id": "starlink_ku", "title": "Satellite internet downlink (Ku band)",
     "summary": "A satellite passes overhead at 27,000 km/h; a receiver finds its frames, follows their frequency and reads a picture out of them.",
     "profile": "radiolab.demos.starlink:Starlink", "serve": "radiolab.demos.starlink"},
)
SHOWN = ("id", "title", "summary")
MAX_BYTES, MAX_URL = 64 << 10, 2048                 # a list of a few demos is far smaller; read no more than that
RELATIVE = re.compile(r"(?!//)[A-Za-z0-9._~%/-]+(?:\?[A-Za-z0-9._~%=&-]*)?")   # a path on this site: no scheme, no host


class Unknown(KeyError):
    pass


class Refused(ValueError):
    """A ``--demos`` file that does not hold: unreadable, too large, not a list of {id, url}, or naming a demo this
    package does not hold or a place a page should not go."""


def entry(demo_id: str) -> dict:
    for d in DEMOS:
        if d["id"] == demo_id:
            return d
    raise Unknown(f"no demo named {demo_id!r}; this package holds {[d['id'] for d in DEMOS]}")


def profile(demo_id: str):
    module, name = entry(demo_id)["profile"].split(":")
    return getattr(importlib.import_module(module), name)


def _url_ok(url) -> bool:
    """https://host/... or a path on this site; never a script, another scheme, credentials or a host by '//'."""
    if not isinstance(url, str) or not url or len(url) > MAX_URL:
        return False
    if RELATIVE.fullmatch(url):
        return True
    if any(c.isspace() or c in "\\\"'<>" or ord(c) < 32 for c in url):
        return False
    u = urlsplit(url)
    return u.scheme == "https" and bool(u.hostname) and u.username is None and u.password is None


def checked(found) -> list[dict]:
    """``found`` when it is a demos list: each {id, url}, the id one this package holds, once, the url a safe place."""
    if not isinstance(found, list):
        raise Refused("a demos file is a JSON list of {\"id\", \"url\"}")
    seen = set()
    for i, d in enumerate(found):
        if not isinstance(d, dict) or set(d) != {"id", "url"}:
            raise Refused(f"entry {i}: its keys are not ['id', 'url']")
        try:
            entry(d["id"])
        except (Unknown, TypeError):
            raise Refused(f"entry {i}: no demo named {d['id']!r}; this package holds {[e['id'] for e in DEMOS]}") \
                from None
        if d["id"] in seen:
            raise Refused(f"entry {i}: {d['id']!r} is named twice")
        if not _url_ok(d["url"]):
            raise Refused(f"entry {i}: the url of {d['id']!r} is neither https://... nor a relative path")
        seen.add(d["id"])
    return found


def listed(path: Path) -> list[dict]:
    try:
        with open(path, "rb") as f:
            body = f.read(MAX_BYTES + 1)
    except OSError as e:
        raise Refused(f"{path}: {e.strerror or e}") from None
    if len(body) > MAX_BYTES:
        raise Refused(f"{path}: over {MAX_BYTES} bytes")
    try:
        return checked(parse_json(body))
    except ValueError as e:                              # bad JSON and Refused alike name the file
        raise Refused(f"{path}: {e}") from None


class Page:
    """What the page's Demo menu asks: the server's own demo (``current``, its profile's DEMO), then the others a
    deployment says where to find. One file can serve every server of a deployment: each skips its own id."""

    def __init__(self, current: str, found: list[dict] = ()) -> None:
        card = lambda d_id: {k: entry(d_id)[k] for k in SHOWN}               # noqa: E731
        others = [{**card(d["id"]), "url": d["url"]} for d in checked(list(found)) if d["id"] != current]
        self.body = {"current": current, "demos": [{**card(current), "url": "./"}, *others]}

    def api(self, method: str, path: str) -> tuple[int, dict] | None:
        if method != "GET" or path != "/api/demos":
            return None
        return 200, self.body


def add_argument(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--demos", type=Path, default=None, metavar="FILE",
                    help='a JSON list of {"id", "url"}: the other demos the Demo menu offers, and where they run')


def page(ap: argparse.ArgumentParser, path: Path | None, current: str) -> Page:
    """``Page`` for a command line: a bad ``--demos`` file stops the program with one line (exit 2), no traceback."""
    try:
        return Page(current, listed(path) if path is not None else [])
    except Refused as e:
        ap.exit(2, f"{ap.prog}: --demos: {e}\n")
