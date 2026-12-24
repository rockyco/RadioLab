# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""How a page introduces itself, and the name it moved from. Neutral: a profile declares both, and a server given neither
serves ``web/index.html`` byte for byte.

    Front        a public page's name, its one sentence, a note under the graph, its links, and what a shared link shows
    Front.page   ``index.html`` with those words in it (text only: every value is escaped)
    moved_from   the old host name to redirect pages from, read from the environment (``MOVED_ENV``); None: no redirect.
                 A value that is not a plain host name is no redirect either, and the log says so
    target       where a page asked for under the old name is now: always the declared site, never a host the request named
"""
from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from html import escape
from pathlib import Path
from urllib.parse import quote, urlsplit

MOVED_ENV = "RADIOLAB_MOVED_FROM"
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
HOST = re.compile(rf"(?=.{{4,253}}\Z)(?:{_LABEL}\.)+[a-z](?:[a-z0-9-]{{0,61}}[a-z0-9])?")   # a.b.c: no scheme, port or address


@dataclass(frozen=True)
class Front:
    name: str                             # the heading
    title: str                            # the browser's tab and a shared link's title
    sentence: str                         # what the page is, one plain sentence under the heading
    note: str                             # a line under the graph's guide
    description: str                      # what a shared link says
    site: str                             # https://<host>: the page's one address
    picture: tuple[str, Path, str]        # (the path it is served at, a 1200x630 PNG, what it shows)
    links: tuple[tuple[str, str], ...]    # (words, https url)

    def head(self) -> str:
        path, _, alt = self.picture
        page = self.site + "/"
        metas = [("name", "description", self.description), ("property", "og:type", "website"),
                 ("property", "og:site_name", self.name), ("property", "og:title", self.title),
                 ("property", "og:description", self.description), ("property", "og:url", page),
                 ("property", "og:image", self.site + path), ("property", "og:image:type", "image/png"),
                 ("property", "og:image:width", "1200"), ("property", "og:image:height", "630"),
                 ("property", "og:image:alt", alt), ("name", "twitter:card", "summary_large_image")]
        return "".join([f'<link rel="canonical" href="{escape(page)}">\n',
                        *(f'<meta {k}="{n}" content="{escape(v)}">\n' for k, n, v in metas)])

    def page(self, html: str) -> str:
        links = "".join(f'<a href="{escape(url)}" target="_blank" rel="noopener">{escape(words)}</a>'
                        for words, url in self.links)
        intro = (f'<div class="front">\n  <p>{escape(self.sentence)}</p>\n'
                 f'  <nav aria-label="more">{links}</nav>\n</div>\n')
        guide = '<p class="caption graph-guide">'
        for old, new in (("<title>AlgoSilicon Radio Lab</title>\n", f"<title>{escape(self.title)}</title>\n{self.head()}"),
                         ("<h1>Radio Lab</h1>", f"<h1>{escape(self.name)}</h1>"),
                         ('</header>\n<section id="rel-panel"', f'</header>\n{intro}<section id="rel-panel"'),
                         (guide, f'<p class="caption front-note">{escape(self.note)}</p>\n  {guide}')):
            if html.count(old) != 1:
                raise ValueError(f"index.html holds {old!r} {html.count(old)} times, not once")
            html = html.replace(old, new)
        return html


def moved_from(site: str, env=os.environ) -> str | None:
    value = env.get(MOVED_ENV)
    if not value:
        return None
    why = None if HOST.fullmatch(value) else "it is not a plain host name"
    if value == urlsplit(site).hostname:
        why = "it is this page's own address"
    if why:
        print(f"radiolab: no redirect: {MOVED_ENV}={value[:80]!r}: {why}", file=sys.stderr, flush=True)
        return None
    print(f"radiolab: pages asked for at {value} are sent to {site}", file=sys.stderr, flush=True)
    return value


def target(site: str, path: str, query: str) -> str:
    """``path`` is one of the server's own page paths; the query is a stranger's, so whatever is not plain is encoded."""
    query = quote(query.encode("latin-1", "replace"), safe="%/:?@!$&'()*+,;=-._~")
    return f"{site}{path}{'?' + query if query else ''}"
