# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""A push-only RFC 6455 WebSocket on the standard library.

The server sends text (opcode 1), binary (2), ping (9) and close (8) frames, unmasked, in one
fragment each, with all three payload-length encodings (7-bit, 16-bit, 64-bit). A reader thread
unmasks the client's frames: a text frame holding a JSON object is queued on ``commands``
(e.g. ``{"cmd": "rate", "value": 2}``); close is answered and ends the connection; others are dropped.
"""
from __future__ import annotations

import base64
import hashlib
import json
import queue
import socket
import threading
import time

from ..core.jsonin import parse_json

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
TEXT, BINARY, CLOSE, PING, PONG = 1, 2, 8, 9, 10
MAX_CLIENT_PAYLOAD = 1 << 16  # client frames are commands; anything larger is refused
MAX_QUEUED_COMMANDS = 64      # commands waiting beyond this are dropped: a flood never grows the queue
CLOSE_WAIT_S = 2.0            # close_now waits this long for a send in progress to finish before it gives up the frame


def accept_key(key: str) -> str:
    """Sec-WebSocket-Accept for a Sec-WebSocket-Key (RFC 6455 section 4.2.2)."""
    return base64.b64encode(hashlib.sha1((key.strip() + GUID).encode("ascii")).digest()).decode("ascii")


def response(key: str) -> bytes:
    return ("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept_key(key)}\r\n\r\n").encode("ascii")


def frame(opcode: int, payload: bytes) -> bytes:
    """One unmasked server frame with FIN set."""
    n = len(payload)
    if n < 126:
        head = bytes([0x80 | opcode, n])
    elif n < 1 << 16:
        head = bytes([0x80 | opcode, 126]) + n.to_bytes(2, "big")
    else:
        head = bytes([0x80 | opcode, 127]) + n.to_bytes(8, "big")
    return head + payload


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("peer closed")
        buf += chunk
    return bytes(buf)


def read_frame(sock: socket.socket) -> tuple[int, bytes]:
    """Read one client frame and return ``(opcode, unmasked payload)``."""
    b0, b1 = _recv_exact(sock, 2)
    n = b1 & 0x7F
    if n == 126:
        n = int.from_bytes(_recv_exact(sock, 2), "big")
    elif n == 127:
        n = int.from_bytes(_recv_exact(sock, 8), "big")
    if n > MAX_CLIENT_PAYLOAD:
        raise ConnectionError(f"client frame of {n} bytes refused")
    mask = _recv_exact(sock, 4) if b1 & 0x80 else b"\0\0\0\0"
    data = _recv_exact(sock, n)
    return b0 & 0x0F, bytes(b ^ mask[i & 3] for i, b in enumerate(data))


class Connection:
    """One upgraded client socket: ``send_*`` from any thread, commands on ``commands``."""

    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        self.commands: queue.Queue = queue.Queue(MAX_QUEUED_COMMANDS)
        self.closed = threading.Event()
        self.heard = time.monotonic()      # when the client last sent a frame
        self._lock = threading.Lock()
        threading.Thread(target=self._read, daemon=True).start()

    def _send(self, opcode: int, payload: bytes) -> None:
        with self._lock:
            if self.closed.is_set():
                raise ConnectionError("connection closed")
            try:
                self.sock.sendall(frame(opcode, payload))
            except OSError as e:
                self.closed.set()
                raise ConnectionError(str(e)) from None

    def send_text(self, text: str) -> None:
        self._send(TEXT, text.encode("utf-8"))

    def send_binary(self, data: bytes) -> None:
        self._send(BINARY, bytes(data))

    def ping(self, data: bytes = b"") -> None:
        self._send(PING, data)

    def close(self, code: int = 1000) -> None:
        if not self.closed.is_set():
            try:
                self._send(CLOSE, code.to_bytes(2, "big"))
            except ConnectionError:
                pass
        self.closed.set()
        try:
            self.sock.shutdown(socket.SHUT_WR)
        except OSError:
            pass

    def close_now(self, code: int) -> None:
        """End a timed-out stream even if a write is blocked on a slow peer: a send in progress is let finish (at most
        ``CLOSE_WAIT_S``) so the close frame, and its ``code``, still reach the client; only a send blocked past that
        loses the frame, and the socket is shut under it."""
        send_close = not self.closed.is_set()
        self.closed.set()                  # no later send starts
        if send_close and self._lock.acquire(timeout=CLOSE_WAIT_S):
            try:
                self.sock.setblocking(False)
                self.sock.send(frame(CLOSE, code.to_bytes(2, "big")))
            except OSError:
                pass
            finally:
                self._lock.release()
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def _read(self) -> None:
        try:
            while not self.closed.is_set():
                opcode, data = read_frame(self.sock)
                self.heard = time.monotonic()      # any frame, a pong too: the client is there
                if opcode == CLOSE:
                    self.close()
                    return
                if opcode == TEXT:
                    try:
                        cmd = parse_json(data)
                    except ValueError:      # bad UTF-8, bad JSON or too deep: dropped
                        continue
                    if isinstance(cmd, dict) and cmd.get("cmd") == "alive":
                        self.send_text("alive")     # here, not in the stream: also while a run is computed
                    elif isinstance(cmd, dict):
                        try:
                            self.commands.put_nowait(cmd)
                        except queue.Full:
                            pass
        except (ConnectionError, OSError):
            self.closed.set()


def accept_socket(sock: socket.socket) -> Connection:
    """Read the client's HTTP upgrade request from a raw socket, answer 101, return the connection."""
    req = b""
    while b"\r\n\r\n" not in req:
        chunk = sock.recv(1024)
        if not chunk or len(req) > 16384:
            raise ConnectionError("no complete upgrade request")
        req += chunk
    lines = req.split(b"\r\n\r\n", 1)[0].decode("latin-1").split("\r\n")
    headers = {k.strip().lower(): v.strip() for k, v in (ln.split(":", 1) for ln in lines[1:] if ":" in ln)}
    return upgrade(sock, headers)


def upgrade(sock: socket.socket, headers) -> Connection:
    """Answer an already-parsed upgrade request (``headers`` maps names case-insensitively)."""
    get = headers.get
    key = get("sec-websocket-key") or get("Sec-WebSocket-Key")
    upg = (get("upgrade") or get("Upgrade") or "").lower()
    if not key or upg != "websocket":
        sock.sendall(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
        raise ConnectionError("not a WebSocket upgrade")
    sock.sendall(response(key))
    return Connection(sock)
