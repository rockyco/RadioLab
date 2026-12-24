# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""A picture as numbered application fragments over any link: the lab app header, the image_link v2 fragment, the
built-in generated clips and what a page may upload. Application-neutral: the caller gives the fragment size its own
packet leaves; how a fragment travels (UDP in 802.11 frames, for one) is the demo's.

    FRAME u16 LE (the picture's number) | 0xA5 | 0x5A | SEQ u16 LE | TOTAL u16 LE | LEN u16 LE | payload | CRC32 LE
"""
from __future__ import annotations

import base64
import binascii
import json
from pathlib import Path

LAB_LEN, HDR_LEN, CRC_LEN = 2, 8, 4                                 # LAB_LEN: FRAME u16 LE
OVERHEAD = LAB_LEN + HDR_LEN + CRC_LEN                              # octets a fragment adds to its payload
MAGIC, MAGIC2, FILL = 0xA5, 0x5A, 0x80
UPLOAD_MAX_BYTES = 46_000            # one WebSocket command (64 KiB) holds this much JPEG as base64
UPLOAD_MAX_FRAMES = 8
SENT = ("image", "video", "webcam")   # what the page may send: a file it encoded, or its camera's frames
_CLONE = Path(__file__).resolve().parents[2]
MEDIA = _CLONE / "vectors" / "media"
if not MEDIA.is_dir():
    MEDIA = _CLONE / "radiolab" / "media"          # a plain install carries them in the package (setup.py)


def fragments(blob: bytes, frag: int) -> list[bytes]:
    """The app layer: ``blob`` in image_link v2 fragments of at most ``frag`` octets."""
    total = -(-len(blob) // frag)
    out = []
    for seq in range(total):
        payload = blob[seq * frag:(seq + 1) * frag]
        body = bytes([MAGIC, MAGIC2]) + seq.to_bytes(2, "little") + total.to_bytes(2, "little") \
            + len(payload).to_bytes(2, "little") + payload
        out.append(body + (binascii.crc32(body) & 0xFFFFFFFF).to_bytes(4, "little"))
    return out


def lab_header(frame: int) -> bytes:
    """The lab app header in front of a frame's image_link bytes: FRAME u16 LE (the frame's number, mod 65536)."""
    return (frame % 65536).to_bytes(LAB_LEN, "little")


def app_check(d: bytes) -> tuple[dict | None, str | None]:
    """(FRAME from the lab app header; SEQ, TOTAL, LEN and payload of the image_link fragment after it, None) when
    the fragment's magic and CRC pass; (read, why) if not. Only the received bytes decide."""
    if len(d) < LAB_LEN + HDR_LEN + CRC_LEN:
        return None, f"{len(d)} B, shorter than the lab app header and an image_link fragment"
    frame, b = int.from_bytes(d[:LAB_LEN], "little"), d[LAB_LEN:]
    if b[0] != MAGIC or b[1] != MAGIC2:
        return {"frame": frame}, f"magic {b[:2].hex(' ')}, not {MAGIC:02x} {MAGIC2:02x}"
    seq, total, n = (int.from_bytes(b[i:i + 2], "little") for i in (2, 4, 6))
    f = {"frame": frame, "seq": seq, "total": total, "len": n}
    if HDR_LEN + n + CRC_LEN != len(b):
        return f, f"LEN {n} does not match the datagram"
    if binascii.crc32(b[:HDR_LEN + n]) & 0xFFFFFFFF != int.from_bytes(b[HDR_LEN + n:], "little"):
        return f, "fragment CRC mismatch"
    return {**f, "payload": b[HDR_LEN:HDR_LEN + n]}, None


def builtin(folder: Path = MEDIA) -> dict:
    """{"image": {name: [jpeg, ...]}, "video": {name: [jpeg, ...]}} from ``folder`` (vectors/media)."""
    index = json.loads((folder / "index.json").read_text())
    return {kind: {name: [(folder / f).read_bytes() for f in e["files"]] for name, e in items.items()}
            for kind, items in index.items()}


def is_jpeg(b: bytes) -> bool:
    return len(b) >= 4 and b[:2] == b"\xff\xd8" and b[-2:] == b"\xff\xd9"


def upload(value: dict) -> tuple[str, list[bytes]]:
    """(kind, frames) of a browser upload {"kind", "frames": [base64 JPEG, ...]}: a file it encoded (image, video)
    or its camera's frames (webcam); ValueError names what is wrong."""
    if not isinstance(value, dict) or value.get("kind") not in SENT:
        raise ValueError("an upload is {kind: image | video | webcam, frames: [base64 JPEG, ...]}")
    raw = value.get("frames")
    if not isinstance(raw, list) or not raw:
        raise ValueError("an upload carries at least one frame")
    if len(raw) > (1 if value["kind"] == "image" else UPLOAD_MAX_FRAMES):
        raise ValueError(f"at most {UPLOAD_MAX_FRAMES} video or camera frames (an image is one)")
    try:
        frames = [base64.b64decode(f, validate=True) for f in raw]
    except (binascii.Error, TypeError, ValueError):
        raise ValueError("a frame is not base64") from None
    if sum(map(len, frames)) > UPLOAD_MAX_BYTES:
        raise ValueError(f"the upload is {sum(map(len, frames))} B; at most {UPLOAD_MAX_BYTES} B")
    if not all(is_jpeg(f) for f in frames):
        raise ValueError("every frame must be one JPEG (the page encodes what you choose)")
    return value["kind"], frames


