# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Make the built-in TX source media (vectors/media): our own generated pictures, no third-party content.

    python tests/make_media.py        # needs Pillow (an authoring tool only; the lab itself never decodes media)

Three images and one 8-frame clip, 160 x 120 JPEG at quality 75, sized so each fits a few 1000-byte packets.
Every frame of the clip differs: its crosshair goes once round an ellipse (x and y both move, so no two phases of
one turn draw the same place) and its number is drawn in, so a viewer sees the frames advance.
"""
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent.parent / "vectors" / "media"
W, H, Q = 160, 120, 75


def card() -> tuple[Image.Image, ImageDraw.ImageDraw]:
    """The card's colour bars over its grey ramp, nothing drawn on them yet."""
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    bars = [(192, 192, 192), (192, 192, 0), (0, 192, 192), (0, 192, 0), (192, 0, 192), (192, 0, 0), (0, 0, 192)]
    bw = W // len(bars)
    for i, c in enumerate(bars):
        d.rectangle([i * bw, 0, (i + 1) * bw, H * 2 // 3], fill=c)
    ramp = np.linspace(0, 255, W).astype(np.uint8)
    img.paste(Image.fromarray(np.tile(ramp, (H // 3, 1))).convert("RGB"), (0, H * 2 // 3))
    return img, d


def crosshair(d: ImageDraw.ImageDraw, cx: int, cy: int, r: int) -> None:
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(255, 255, 255), width=3)
    d.line([cx - r - 6, cy, cx + r + 6, cy], fill=(255, 255, 255), width=2)
    d.line([cx, cy - r - 6, cx, cy + r + 6], fill=(255, 255, 255), width=2)


def test_card(phase: float = 0.0) -> Image.Image:
    img, d = card()
    crosshair(d, int(W / 2 + (W / 3) * np.sin(phase)), H // 3, 18)
    return img


def clip_frame(k: int, n: int) -> Image.Image:
    """Frame ``k`` of ``n``: the crosshair at phase k/n once round an ellipse (x and y both move, so no two frames of
    one turn draw it in the same place) and the frame's number, "k+1/n", in the ramp."""
    img, d = card()
    phase = 2 * np.pi * k / n
    crosshair(d, int(W / 2 + (W / 3) * np.cos(phase)), int(H / 3 + (H / 5) * np.sin(phase)), 14)
    d.rectangle([2, H * 2 // 3 + 2, 58, H - 3], fill=(0, 0, 0))
    d.text((8, H * 2 // 3 + 6), f"{k + 1}/{n}", fill=(255, 255, 255), font=ImageFont.load_default(size=22))
    return img


def mandelbrot() -> Image.Image:
    y, x = np.mgrid[-1.2:1.2:H * 1j, -2.1:1.1:W * 1j]
    c, z, n = x + 1j * y, np.zeros((H, W), complex), np.zeros((H, W))
    for k in range(48):
        z = z * z + c
        n[(np.abs(z) > 2) & (n == 0)] = k
    t = n / 48
    rgb = np.stack([9 * (1 - t) * t ** 3, 15 * (1 - t) ** 2 * t ** 2, 8.5 * (1 - t) ** 3 * t], -1)
    return Image.fromarray((np.clip(rgb, 0, 1) * 255).astype(np.uint8))


def rings() -> Image.Image:
    y, x = np.mgrid[0:H, 0:W]
    r = np.hypot(x - W / 2, y - H / 2)
    rgb = np.stack([np.sin(r / 4) * 0.5 + 0.5, np.sin(r / 6 + 1) * 0.5 + 0.5, np.cos(x / 9) * 0.5 + 0.5], -1)
    return Image.fromarray((rgb * 255).astype(np.uint8))


def jpeg(img: Image.Image, path: Path) -> int:
    img.save(path, "JPEG", quality=Q, optimize=True)
    return path.stat().st_size


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    index = {"image": {}, "video": {}}
    for name, img in (("test card", test_card()), ("fractal", mandelbrot()), ("rings", rings())):
        f = name.replace(" ", "_") + ".jpg"
        index["image"][name] = {"files": [f], "bytes": jpeg(img, OUT / f)}
    files = []
    for k in range(8):
        f = f"clip_{k:02d}.jpg"
        jpeg(clip_frame(k, 8), OUT / f)
        files.append(f)
    index["video"]["moving card"] = {"files": files, "bytes": sum((OUT / f).stat().st_size for f in files)}
    (OUT / "index.json").write_text(json.dumps(index, indent=1) + "\n")
    print(json.dumps(index))


if __name__ == "__main__":
    main()
