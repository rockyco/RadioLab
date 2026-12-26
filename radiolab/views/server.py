# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The view server: ``web/`` over HTTP and ``/ws``, the WebSocket that streams view messages.

``factory(backend)`` returns an iterable of view messages for the backend the browser chose
(``None`` before it chose): each message is wire bytes from :func:`protocol.encode` or a
``(view, header, body)`` tuple. Playback is paced per packet (``PACKET_S`` at rate 1). The rate
starts from the URL query (``/ws?rate=2&backend=math``) and the browser steers it with text
commands ``{"cmd": "rate", "value": x}``, ``{"cmd": "pause"}`` and ``{"cmd": "play"}``. With a ``control``,
any other command (``{"cmd": "set", "block": .., "param": .., "value": ..}``) goes to ``control(cmd)`` after a
``status`` ``processing`` message; its answer ``{"state", "message", "restart"}`` goes back as a ``status``, and
``restart`` replays the backend's messages from the top. Such a stream stays open after its last message.
``api(method, path, query)`` (optional) answers ``/api/...`` with JSON (the RX sub-graph, ``wifi_inside``).
``demos`` (optional, a ``radiolab.demos.catalogue.Page``) answers ``/api/demos``, the page's Demo menu, as
``release.Page`` answers ``/api/release``: the same for every visitor.
Only the named files of the UI are served: no directory listing, no path is joined from the URL.
With ``visitors`` (``views.visitors.Visitors``, a public server) each visitor id (``?v=``) gets its own app in
place of ``factory``/``control``/``api``: one visitor's knob never changes another's view.
Every server: ``/ws`` refuses (403) an ``Origin`` other than its own host or an operator ``origins`` entry (compared by
host and port: the edge may be https where this end is http); one deadline (``HEADER_TIMEOUT_S``) covers a request's
line, headers and body; every answer carries ``SECURITY_HEADERS`` and names no Python version. A public server (with
``visitors``) also closes a stream paused or silent past ``IDLE_S`` (status ``idle``: the page offers Resume) and at
its session's end (close ``SESSION_EXPIRED``, sent by ``ws.Connection.close_now`` even past a write blocked on a
slow peer: the page says the session expired and offers a new one), clamps the rate to ``PUBLIC_RATE_MAX``, counts
the POSTs that run a chain against the change limit, and answers an unexpected error with ``GENERIC`` (the detail goes to the
log); with ``trust_proxy`` a client is ``_client_key``: its proxy's ``CF-Connecting-IP`` from a loopback peer only.
``mounts`` ({"/name": ``Mount``}) serves further demos of a public server under their own path: the same page files, their
own ``/name/ws`` and ``/name/api``, their visitors a ``visitors.seat`` of the one registry, so every limit holds across them.
With a ``front`` (``views.front.Front``) the page introduces itself in its words and serves its share picture; with
``moved`` (an old host name) a page asked for under that name, by the Host header alone, is answered with a temporary
redirect to the front's site, and nothing else is: a page already open there keeps its scripts, its API and its stream.
Every stream cuts a message's ``keep`` samples off before the browser (``protocol.strip``) and keeps them in its
session's store (``views.slices``), marking the message ``sliced``; ``GET /api/slice`` answers a zoom from that store
alone, rate-limited, its refusals fixed messages (a public server's session checked first, like every ``/api``).
"""
from __future__ import annotations

import json
import queue
import re
import socket
import sys
import threading
import time
import traceback
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv6Address, ip_address, ip_network
from pathlib import Path
from typing import Callable, Iterable
from urllib.parse import parse_qs, urlsplit

from .. import release
from ..core import cancel as CX
from . import front as F
from . import protocol, slices, ws

BODY_PATHS = ("/api/chain", "/api/chain/check", "/api/chain/preset")   # the POSTs with a body: JSON
BODY_MAX = 64 << 10                               # its bound in bytes (a chain of at most 16 blocks is far smaller)

_CLONE = Path(__file__).resolve().parents[2]
WEB = _CLONE / "web" if (_CLONE / "web" / "index.html").is_file() else _CLONE / "radiolab" / "web"   # else as installed (setup.py)
FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/draw.js": ("draw.js", "text/javascript; charset=utf-8"),
    "/graph.js": ("graph.js", "text/javascript; charset=utf-8"),
    "/graph_edit.js": ("graph_edit.js", "text/javascript; charset=utf-8"),
    "/knobs.js": ("knobs.js", "text/javascript; charset=utf-8"),
    "/plots.js": ("plots.js", "text/javascript; charset=utf-8"),
    "/matlab_colors.js": ("matlab_colors.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/subgraph.js": ("subgraph.js", "text/javascript; charset=utf-8"),
    "/inside.js": ("inside.js", "text/javascript; charset=utf-8"),
    "/kinds.js": ("kinds.js", "text/javascript; charset=utf-8"),
    "/code.js": ("code.js", "text/javascript; charset=utf-8"),
    "/zoom.js": ("zoom.js", "text/javascript; charset=utf-8"),
    "/media.js": ("media.js", "text/javascript; charset=utf-8"),
    "/layout.js": ("layout.js", "text/javascript; charset=utf-8"),
    "/words.js": ("words.js", "text/javascript; charset=utf-8"),
    "/chain_edit.js": ("chain_edit.js", "text/javascript; charset=utf-8"),
    "/release.js": ("release.js", "text/javascript; charset=utf-8"),
    "/demos.js": ("demos.js", "text/javascript; charset=utf-8"),
    "/chain_presets.js": ("chain_presets.js", "text/javascript; charset=utf-8"),
    "/presence.js": ("presence.js", "text/javascript; charset=utf-8"),
}
PACKET_S = 0.25
TRY_AGAIN = 1013          # the WebSocket close code of a refused visitor: try again later
REPLACED = 4002           # the close code of a visitor's oldest stream, when a newer one of its own needs the place
SESSION_EXPIRED = 4001    # the close code of a stream whose session's lifetime is up (the page: "session expired")
HEADER_TIMEOUT_S = 15.0   # a request's line, headers and body must arrive within this; an open stream has no timeout
RATE_MIN, RATE_MAX = 0.05, 1000.0
PUBLIC_RATE_MAX = 8.0     # a public stream's top rate: one visitor's stream holds a bounded share of a core
IDLE_S = 120.0            # a public stream paused, or with no frame from its client, this long is closed
PING_S = 30.0             # a public stream pings its client this often: a browser's pong says it is still there
IDLE = "paused for a while: press Resume to go on"
GENERIC = "the request could not be served"
CSP = "default-src 'self'; connect-src 'self'; img-src 'self' blob: data:; media-src 'self' blob:; frame-ancestors 'none'"
SECURITY_HEADERS = (("Content-Security-Policy", CSP), ("X-Content-Type-Options", "nosniff"),
                    ("Referrer-Policy", "no-referrer"))
PROXY_CLIENT = "CF-Connecting-IP"   # the client's address, as the trusted proxy (a Cloudflare tunnel) names it

Factory = Callable[[str | None], Iterable]
Control = Callable[[dict], dict]
Api = Callable[[str, str, dict], "tuple[int, dict] | None"]   # (method, path, query) -> (status, json) or None


def _clamp_rate(value, default: float = 1.0, top: float = RATE_MAX) -> float:
    try:
        return min(top, max(RATE_MIN, float(value)))
    except (TypeError, ValueError):
        return default


def _netloc(origin_or_host: str) -> str:
    """``host[:port]`` lower-cased, the default ports dropped: an Origin (``scheme://host:port``) or a Host header."""
    loc = urlsplit(origin_or_host).netloc if "//" in origin_or_host else origin_or_host
    loc = loc.strip().lower()
    for default in (":80", ":443"):
        if loc.endswith(default):
            loc = loc[:-len(default)]
    return loc


def _client_key(peer: str, headers, trust: bool) -> str:
    """The client a per-client limit counts: the socket peer, or (``trust``, from a loopback peer only: the tunnel's
    proxy) its single ``PROXY_CLIENT`` header; an IPv4-mapped address unwrapped, IPv6 grouped by its /64."""
    address = ip_address(peer)
    if trust and address.is_loopback:
        forwarded = headers.get_all(PROXY_CLIENT, [])
        if len(forwarded) == 1:
            try:
                address = ip_address(forwarded[0].strip())
            except ValueError:
                pass
    if isinstance(address, IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return str(ip_network((address, 64), strict=False))
    return str(address)


class _Over(Exception):
    """A public stream's bound is reached: send ``status`` and close with ``code``."""

    def __init__(self, status: dict, code: int) -> None:
        super().__init__(status.get("state"))
        self.status, self.code = status, code


def goes_on(factory: Factory) -> Factory:
    """What an open stream asks for its run again: the ``goes_on`` of the object whose ``factory`` this is, if it has one
    (flow.Live: a stream that a preset has replaced chooses no backend any more), else ``factory`` itself."""
    return getattr(getattr(factory, "__self__", None), "goes_on", factory)


class _Asked:
    """The backend a stream asks its runs of: the one its page picked, until that is refused (a status with ``switch``):
    then none, which is the one that runs. A refusal is an answer, never a wish kept for later."""

    def __init__(self, backend: str | None) -> None:
        self.backend = backend

    def heard(self, head: dict) -> None:
        if head.get("view") == protocol.STATUS and head.get("state") == "refused" and head.get("switch"):
            self.backend = None


class _Pacer:
    """Rate and pause state, steered by the client's commands. ``public``: bounded (``check``) and errors generic."""

    def __init__(self, conn: ws.Connection, rate: float, control: Control | None = None, top: float = RATE_MAX,
                 public: bool = False, idle_s: float | None = None) -> None:
        self.conn, self.rate, self.paused, self.top = conn, rate, False, top
        self.idle_s = IDLE_S if idle_s is None else idle_s
        self.control, self.restart = control, False
        self.released = None      # when the last packet was let go: the next is due one interval after it
        self.public = public
        self.paused_at, self.pinged = None, time.monotonic()

    def check(self) -> None:
        """A public stream: raise ``_Over`` once it was paused or silent past ``IDLE_S``;
        ping its client every ``PING_S``."""
        if not self.public:
            return
        now = time.monotonic()
        if (self.paused_at is not None and now - self.paused_at >= self.idle_s) or now - self.conn.heard >= self.idle_s:
            raise _Over({"state": "idle", "message": IDLE}, 1000)
        if now - self.pinged >= min(PING_S, self.idle_s / 4):
            self.pinged = now
            self.conn.ping()

    def mark(self) -> None:
        """A packet is let go now (the first of a run, which waits for nothing; ``wait`` marks the others)."""
        self.released = time.monotonic()

    def _status(self, header: dict) -> None:
        self.conn.send_binary(protocol.encode(protocol.STATUS, header))

    def apply(self, cmd: dict) -> None:
        if self.control is not None and cmd.get("cmd") not in ("rate", "pause", "play"):
            self._status({"state": "processing", "block": cmd.get("block"), "param": cmd.get("param")})
            try:
                res = self.control(cmd)
            except Exception as e:  # a command never takes the stream down: it is refused with its reason
                if self.public:      # its reason stays in the log
                    traceback.print_exc(file=sys.stderr)
                res = {"state": "refused", "message": GENERIC if self.public else f"{type(e).__name__}: {e}"}
            hold = res.get("state", "ready") == "ready" and bool(res.get("hold"))
            if hold:            # the profile pinned its loop on the value set: the stream pauses there, Play goes on
                self.paused, self.paused_at = True, self.paused_at or time.monotonic()
            self._status({"state": res.get("state", "ready"), "message": res.get("message", ""),
                          "block": cmd.get("block"), "param": cmd.get("param"), **({"hold": True} if hold else {}),
                          **({"later": True} if res.get("later") else {})})     # refused for now: the same change may go again
            self.restart = self.restart or bool(res.get("restart"))
        elif cmd.get("cmd") == "rate":
            self.rate = _clamp_rate(cmd.get("value"), self.rate, self.top)
        elif cmd.get("cmd") == "pause":
            self.paused, self.paused_at = True, self.paused_at or time.monotonic()
        elif cmd.get("cmd") == "play":
            self.paused, self.paused_at = False, None

    def wait(self) -> bool:
        """Hold until one packet interval after the last packet was let go (longer while paused); False once the
        client is gone. The interval runs from that release, not from this call: the time the stream took to make
        the packet's messages is inside it, never added to it, so the stream plays at 1 / interval packets/s while
        a packet takes less than an interval to make, and as fast as they are made when one takes longer (no debt
        is kept: a late packet goes at once and the next is due one interval after it, never in a burst)."""
        start = time.monotonic() if self.released is None else self.released
        while not self.conn.closed.is_set():
            self.check()
            left = start + PACKET_S / self.rate - time.monotonic()
            if (not self.paused and left <= 0) or self.restart:
                self.mark()
                return True
            try:
                self.apply(self.conn.commands.get(timeout=0.2 if self.paused else min(left, 0.2)))
            except queue.Empty:
                pass
        return False

    def drain(self) -> None:
        self.check()
        while True:
            try:
                self.apply(self.conn.commands.get_nowait())
            except queue.Empty:
                return


def stream(conn: ws.Connection, messages: Iterable, rate: float, control: Control | None = None,
           again: Callable[[], Iterable] | None = None, loop: bool = False,
           advance: Callable[[], Iterable] | None = None, keep: slices.Store | None = None,
           heard: Callable[[dict], None] = lambda head: None, **bounds) -> None:
    """Send every message as a binary frame, paced per packet, then close (with a ``control``: wait for
    commands, and replay ``again()`` from the top when one asks to restart; with ``loop`` as well, replay it
    after the last message, one packet interval later, held while paused: ``advance()`` when given, so the next run
    can be new packets, else ``again()``). A stream marked ``unpaced`` (a live board) is sent as it arrives, never held
    to the packet interval; paused, its messages are let go rather than queued. ``bounds`` are ``_Pacer``'s (``top``,
    ``public``, ``idle_s``): a bound reached sends its status and closes. A message's ``keep`` samples are cut off
    and, when the message is sent unwithheld and the last session header sent lists its (block, view), kept in
    ``keep`` (``views.slices``), the message then marked ``sliced``; otherwise (or without a store) they are dropped. ``heard`` gets each header."""
    pacer = _Pacer(conn, rate, control, **bounds)
    try:
        while True:
            last, paced = None, not getattr(messages, "unpaced", False)
            for msg in messages:
                data = protocol.encode(*msg) if isinstance(msg, tuple) else bytes(msg)
                head, kept = protocol.peek(data), b""
                if head.get("view") == protocol.SESSION and pacer.top < RATE_MAX:      # the page's Speed list ends there
                    data, head, _ = protocol.strip(data, head, top_rate=pacer.top)
                if "keep" in head:      # the samples behind a reduced view: cut off here, never sent
                    data, head, kept = protocol.strip(data, head)
                heard(head)
                packet = head.get("packet")
                if paced and packet is not None and last is not None and packet != last:
                    if not pacer.wait():
                        return
                else:
                    if packet is not None and last is None:
                        pacer.mark()     # a run's first packet: the next is due one interval after it
                    pacer.drain()
                if pacer.restart:
                    break
                last = packet if packet is not None else last
                if not paced and pacer.paused:
                    if conn.closed.is_set():
                        return
                    continue
                if keep is not None:    # kept only as sent: what this header lists, of a message sent unwithheld
                    if head.get("view") == protocol.SESSION:
                        keep.listing(head)
                    elif head.get("withheld"):
                        keep.hold(head.get("block"), head.get("view"))
                    elif kept and not head.get("withheld") and keep.keep(head.get("block"), head.get("view"),
                                                                       packet, kept):
                        data, head, _ = protocol.strip(data, head, sliced=True)
                conn.send_binary(data)
            if control is None:
                break
            if loop and again is not None:
                if not pacer.restart and not pacer.wait():
                    return
                # a knob changed (now or in the wait): replay the run it computed, never advance past it
                nxt = again if pacer.restart or advance is None else advance
                pacer.restart, messages = False, nxt()
                continue
            while not pacer.restart:
                if conn.closed.is_set():
                    return
                pacer.check()
                try:
                    pacer.apply(conn.commands.get(timeout=0.2))
                except queue.Empty:
                    pass
            pacer.restart, messages = False, again() if again else ()
    except ConnectionError:
        return
    except _Over as over:          # the page reads the status: Resume (idle) or queue again (busy)
        try:
            conn.send_binary(protocol.encode(protocol.STATUS, over.status))
        except ConnectionError:
            pass
        conn.close(over.code)
        return
    conn.close()


@dataclass(frozen=True)
class Mount:
    """A further demo of a public server: its seat in the visitors' registry, its Demo menu and its page's own words."""
    visitors: object
    demos: object = None
    front: F.Front | None = None


MOUNT = re.compile(r"/[a-z][a-z0-9_-]*")


def _handler(factory: Factory, rate: float, web: Path, control: Control | None = None, api: Api | None = None,
             loop: bool = False, next_run: Callable[[str | None], Iterable] | None = None, visitors=None, updates: str | None = None,
             demos=None, origins=(), trust_proxy: bool = False, top: float = RATE_MAX, public: bool = False,
             notes: bool = True, front: F.Front | None = None, moved: str | None = None, mounts=None):
    # ``notes`` False: no release notes apply to the profile served, so /api/release is not answered (no button)
    pages = [*([release.Page(updates, public=public)] if notes else []), *([demos] if demos is not None else [])]
    allowed = {_netloc(o) for o in origins}
    notes_pages = pages[:1] if notes else []
    # path prefix -> (visitors, front, the pages of its /api, each session's kept samples: one, under None, when private)
    sites = {"": (visitors, front, pages, slices.Stores())}
    for at, m in (mounts or {}).items():
        if visitors is None or not MOUNT.fullmatch(at) or at in ("/ws", "/api"):
            raise ValueError(f"mount {at!r}: a public server's own path (/name) is needed")
        sites[at] = (m.visitors, m.front, [*notes_pages, *([m.demos] if m.demos is not None else [])], slices.Stores())
    for _, words, _, _ in sites.values():
        if words is not None:
            words.page((web / "index.html").read_text())           # a page that cannot take the words stops here

    class Handler(BaseHTTPRequestHandler):
        server_version = "radiolab"
        sys_version = ""                                  # no Python version in any answer
        error_message_format = "%(code)d %(message)s\n"
        error_content_type = "text/plain; charset=utf-8"
        timeout = HEADER_TIMEOUT_S

        def log_message(self, fmt, *args):  # quiet: the demo prints its own lines
            pass

        def version_string(self) -> str:
            return self.server_version

        def end_headers(self) -> None:
            for name, value in SECURITY_HEADERS:
                self.send_header(name, value)
            super().end_headers()

        def handle_one_request(self) -> None:
            """One deadline for the request's line, headers and body (a read that dribbles never restarts it)."""
            self._deadline = threading.Timer(HEADER_TIMEOUT_S, self._overdue)
            self._deadline.daemon = True
            self._deadline.start()
            try:
                super().handle_one_request()
            finally:
                self._deadline.cancel()

        def _overdue(self) -> None:
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        def _url(self):
            """The request's URL inside the demo it asks for (``self.site``), its mount's path taken off."""
            url = urlsplit(self.path)
            at = next((p for p in sites if p and (url.path == p or url.path.startswith(p + "/"))), "")
            self.site = sites[at]
            return url._replace(path=url.path[len(at):])

        def _foreign(self) -> bool:
            """A browser's ``Origin`` that is neither this server's own host nor an operator's ``origins`` entry."""
            origin = self.headers.get("Origin")
            if origin is None:              # no browser page: a script cannot be steered by one
                return False
            loc = _netloc(origin)
            return not loc or (loc != _netloc(self.headers.get("Host", "")) and loc not in allowed)

        def do_GET(self):
            self._deadline.cancel()                        # a GET's request is read whole
            url = self._url()
            visitors, front, pages, stores = self.site
            if not url.path:                               # /name: its page is /name/, where its relative links hold
                self.send_response(302)
                self.send_header("Location", urlsplit(self.path).path + "/")
                self.send_header("Content-Length", "0")
                self.send_header("Cache-Control", "no-store")
                return self.end_headers()
            if url.path == "/ws":
                if self._foreign():
                    return self.send_error(403)
                return self._ws(parse_qs(url.query))
            if url.path.startswith("/api/"):
                return self._api("GET", url)
            entry = FILES.get(url.path)
            if front is not None and url.path == front.picture[0]:
                entry = (front.picture[1], "image/png")            # an absolute path: ``web /`` leaves it as it is
            if entry is None:
                return self.send_error(404)
            if self._moved(url):
                return
            body = (web / entry[0]).read_bytes()
            if front is not None and entry[0] == "index.html":
                body = front.page(body.decode()).encode()
            self.send_response(200)
            self.send_header("Content-Type", entry[1])
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _moved(self, url) -> bool:
            """Answers a page asked for under the old name with its new address (302 and no-store: the way back stays)."""
            front = self.site[1]
            page = FILES.get(url.path, ("",))[0] == "index.html"
            if front is None or moved is None or not page or _netloc(self.headers.get("Host", "")) != moved:
                return False
            self.send_response(302)
            self.send_header("Location", F.target(front.site, url.path, url.query))
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return True

        def do_HEAD(self):
            self._deadline.cancel()
            if not self._moved(self._url()):
                self.send_error(501, "Unsupported method ('HEAD')")        # as without this method

        def do_POST(self):
            url = self._url()
            if not url.path.startswith("/api/"):
                return self.send_error(404)
            n = self.headers.get("Content-Length", "0")
            if url.path in BODY_PATHS and n.isdigit() and 0 < int(n) <= BODY_MAX:   # a chain file, JSON
                body = self.rfile.read(int(n)).decode("utf-8", "replace")
                self._deadline.cancel()
                return self._api("POST", url, body)
            self._deadline.cancel()
            if n != "0":
                return self.send_error(413 if url.path in BODY_PATHS else 400)
            return self._api("POST", url)

        def _json(self, status: int, obj: dict) -> None:
            body = json.dumps(obj).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _api(self, method: str, url, body: str | None = None):
            visitors, front, pages, stores = self.site
            for page in pages:                                     # the same for every demo and every visitor
                if (res := page.api(method, url.path)) is not None:
                    return self._json(*res)
            query = parse_qs(url.query)
            query.pop("body", None)
            if body is not None:
                query["body"] = [body]
            if visitors is not None:
                vid = query.get("v", [None])[0]
                app = visitors.get(vid) if visitors.valid(vid) else None
                if app is None:
                    return self._json(404, {"state": "no session", "message": "the session ended: reload the page"})
                try:
                    if method == "GET" and url.path == slices.PATH:   # a zoom's samples, from this session alone
                        store = stores.get(vid)
                        res = store.answer(query) if store is not None else (404, slices.GONE)
                    elif method == "POST" and url.path.startswith("/api/chain"):   # runs a chain: a change like a knob
                        ran, res = visitors.compute(vid, lambda: app.api(method, url.path, query))
                        if not ran:
                            return self._json(429, res)
                    else:
                        res = app.api(method, url.path, query)
                except Exception:                  # public: the detail goes to the log, never to the client
                    traceback.print_exc(file=sys.stderr)
                    return self._json(500, {"state": "refused", "message": GENERIC})
            elif method == "GET" and url.path == slices.PATH:
                store = stores.get(None)
                res = store.answer(query) if store is not None else (404, slices.GONE)
            else:
                res = api(method, url.path, query) if api is not None else None
            if res is None:
                return self.send_error(404)
            self._json(*res)

        def _ws(self, query: dict):
            visitors, front, pages, stores = self.site
            if visitors is not None:
                return self._ws_visitor(query)
            try:
                self.connection.settimeout(None)     # before the upgrade: its reader thread blocks on this socket,
                conn = ws.upgrade(self.connection, self.headers)   # and an open stream may sit idle (paused)
            except ConnectionError:
                self.close_connection = True
                return
            self.close_connection = True
            ask = _Asked(query.get("backend", [None])[0])
            stream(conn, factory(ask.backend), _clamp_rate(query.get("rate", [rate])[0], rate, top), control,
                   lambda: goes_on(factory)(ask.backend), loop, (lambda: next_run(ask.backend)) if next_run else None, top=top,
                   heard=ask.heard, keep=stores.get(None, create=True))

        def _ws_visitor(self, query: dict):
            visitors, front, pages, stores = self.site
            vid = query.get("v", [None])[0]
            if not visitors.valid(vid):
                return self.send_error(400)
            peer = _client_key(self.client_address[0], self.headers, True) if trust_proxy else None
            app = visitors.acquire(vid, peer)
            if app is None:      # a browser reads no HTTP refusal of a WebSocket: open it, say why, close (1013/4001)
                self.close_connection = True
                try:
                    conn = ws.upgrade(self.connection, self.headers)
                    why = visitors.refusal(peer, vid)
                    conn.send_binary(protocol.encode(protocol.STATUS, why))
                    conn.close(SESSION_EXPIRED if why["state"] == "expired" else TRY_AGAIN)
                except ConnectionError:
                    pass
                return
            try:
                self.connection.settimeout(None)     # before the upgrade: its reader thread blocks on this socket,
                conn = ws.upgrade(self.connection, self.headers)   # and an open stream may sit idle (paused)
            except ConnectionError:
                visitors.release(vid)
                self.close_connection = True
                return
            self.close_connection = True
            close = lambda: conn.close_now(REPLACED)  # noqa: E731
            visitors.opened(vid, close)
            ask = _Asked(query.get("backend", [None])[0])
            ends = visitors.ends(vid)    # the session's one deadline: close_now ends a stream even mid-write
            timer = threading.Timer(max(0.0, ends - time.monotonic()) if ends is not None else 0.0,
                                    conn.close_now, args=(SESSION_EXPIRED,))
            timer.daemon = True
            timer.start()
            try:
                stream(conn, app.factory(ask.backend), _clamp_rate(query.get("rate", [rate])[0], rate, top),
                       lambda cmd: visitors.control(vid, app, cmd, conn.closed), lambda: goes_on(app.factory)(ask.backend), loop,
                       lambda: app.next_run(ask.backend), top=top, public=True, heard=ask.heard,
                       idle_s=getattr(visitors, "stream_idle_s", None), keep=stores.get(vid, create=True))
            finally:
                timer.cancel()
                visitors.release(vid, close)

    return Handler



class _Bounded(ThreadingHTTPServer):
    """At most ``max_connections`` connections at once; one past it is closed unanswered (the public tier)."""

    def __init__(self, addr, handler, max_connections: int) -> None:
        self.slots = threading.BoundedSemaphore(max_connections)
        super().__init__(addr, handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


def make_server(factory: Factory, host: str = "127.0.0.1", port: int = 8765, rate: float = 1.0,
                web: Path = WEB, control: Control | None = None, api: Api | None = None,
                loop: bool = False, next_run: Callable[[str | None], Iterable] | None = None,
                visitors=None, updates: str | None = None, demos=None, origins=(), trust_proxy: bool = False,
                top: float | None = None, public: bool | None = None, notes: bool = True,
                front: F.Front | None = None, moved: str | None = None, mounts=None) -> ThreadingHTTPServer:
    """A server bound but not yet serving (``port=0`` picks a free port); ``loop`` replays the run continuously,
    through ``next_run(backend)`` when given (the next run's messages), else ``factory(backend)``; ``updates`` is where
    the release panel may look for newer releases (radiolab.release), None: nowhere; ``demos`` the Demo menu's
    catalogue.Page, None: no menu; ``origins`` the other origins ``/ws`` admits, ``trust_proxy`` reads a client's
    address from ``PROXY_CLIENT``, ``top`` the top rate (default ``PUBLIC_RATE_MAX`` with ``visitors``); ``public``
the public tier (default: a server with ``visitors``): its release panel shows plain words only (release.Page);
``notes`` False: the profile has no release notes, and the server answers no /api/release (no release panel);
``front`` and ``moved``: the page's own words and the old name it is redirected from (module docstring)."""
    top = top or (PUBLIC_RATE_MAX if visitors is not None else RATE_MAX)
    public = visitors is not None if public is None else public
    handler = _handler(factory, rate, Path(web), control, api, loop, next_run, visitors, updates, demos, origins,
                       trust_proxy, top, public, notes, front, moved, mounts)
    if visitors is not None:   # every visitor's streams, plus room for the page's files and /api calls
        srv = _Bounded((host, port), handler, visitors.max_visitors * visitors.max_streams + 24)
    else:
        srv = ThreadingHTTPServer((host, port), handler)
    srv.daemon_threads = True
    return srv


def serve(factory: Factory, host: str = "127.0.0.1", port: int = 8765, rate: float = 1.0,
          control: Control | None = None, api: Api | None = None, loop: bool = False,
          next_run: Callable[[str | None], Iterable] | None = None, visitors=None, updates: str | None = None,
          demos=None, origins=(), trust_proxy: bool = False, notes: bool = True,
          front: F.Front | None = None, moved: str | None = None, mounts=None) -> None:
    """Serve until interrupted."""
    srv = make_server(factory, host, port, rate, control=control, api=api, loop=loop, next_run=next_run,
                      visitors=visitors, updates=updates, demos=demos, origins=origins, trust_proxy=trust_proxy,
                      notes=notes, front=front, moved=moved, mounts=mounts)
    print(f"radiolab views: http://{host}:{srv.server_address[1]}/", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


def add_argument(parser) -> None:
    """The front's options of a server's command line: ``options(args)`` gives them to ``serve``."""
    parser.add_argument("--origin", action="append", default=[], metavar="URL",
                        help="another origin whose pages may open /ws (repeatable; its own host always may)")
    parser.add_argument("--trust-proxy", action="store_true",
                        help=f"behind a trusted proxy: a client is its {PROXY_CLIENT} (a public server's per-client cap)")


def options(args) -> dict:
    return {"origins": tuple(args.origin), "trust_proxy": bool(args.trust_proxy)}
