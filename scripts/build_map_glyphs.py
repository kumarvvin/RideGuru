# SPDX-License-Identifier: AGPL-3.0-only
"""Build MapLibre SDF glyph ranges (web/map/fonts/<stack>/<range>.pbf) from a local font file.

The map draws street and place labels with these files, served from the runtime's own origin.
Default font: Inter (SIL Open Font License 1.1), as installed by the fonts-inter package.

    python3 scripts/build_map_glyphs.py            # Inter-Regular and Inter-Medium, Latin ranges
"""
import argparse
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

SIZE, BUFFER, RADIUS, CUTOFF = 24, 3, 8, 0.25      # the values MapLibre's glyph shader expects
RANGES = (0, 256, 8192)                             # Basic Latin + Latin-1, Latin Extended-A/B, punctuation
FONTS = {"Inter-Regular": "/usr/share/fonts/opentype/inter/Inter-Regular.otf",
         "Inter-Medium": "/usr/share/fonts/opentype/inter/Inter-Medium.otf"}
OUT = Path(__file__).resolve().parents[1] / "web" / "map" / "fonts"


def varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def field(number, wire, payload):
    key = varint((number << 3) | wire)
    if wire == 0:
        return key + varint(payload)
    return key + varint(len(payload)) + payload


def sint(n):
    return (n << 1) ^ (n >> 63)


def sdf(mask):
    """Signed distance (in px) from each pixel centre to the glyph edge, mapped to MapLibre's 0..255 encoding."""
    inside = mask > 127
    if not inside.any():
        return np.zeros(mask.shape, np.uint8)
    ys, xs = np.indices(mask.shape)
    pts = np.stack([ys.ravel(), xs.ravel()], 1).astype(np.float32)
    def nearest(target):
        t = np.argwhere(target).astype(np.float32)
        if not len(t):
            return np.full(len(pts), 1e3, np.float32)
        best = np.full(len(pts), np.inf, np.float32)
        for chunk in np.array_split(t, max(1, len(t) // 512)):
            d = ((pts[:, None, :] - chunk[None, :, :]) ** 2).sum(-1).min(1)
            best = np.minimum(best, d)
        return np.sqrt(best)
    outside_d = nearest(inside).reshape(mask.shape)      # distance to nearest inside pixel
    inside_d = nearest(~inside).reshape(mask.shape)      # distance to nearest outside pixel
    signed = np.where(inside, -(inside_d - .5), outside_d - .5)
    return np.clip(255 - 255 * (signed / RADIUS + CUTOFF), 0, 255).astype(np.uint8)


def glyph(font, code):
    ch = chr(code)
    left, top, right, bottom = font.getbbox(ch)
    advance = round(font.getlength(ch))
    ascent = font.getmetrics()[0]
    w, h = max(0, right - left), max(0, bottom - top)
    msg = field(1, 0, code)
    if w and h:
        img = Image.new("L", (w + 2 * BUFFER, h + 2 * BUFFER), 0)
        ImageDraw.Draw(img).text((BUFFER - left, BUFFER - top), ch, fill=255, font=font)
        bitmap = sdf(np.asarray(img)).tobytes()
        msg += field(2, 2, bitmap)
    msg += field(3, 0, w) + field(4, 0, h) + field(5, 0, sint(left)) + field(6, 0, sint(ascent - top - SIZE + 2)) \
        + field(7, 0, advance)
    return msg


def build(name, path, start):
    font = ImageFont.truetype(path, SIZE, layout_engine=ImageFont.Layout.BASIC)
    glyphs = b"".join(field(3, 2, glyph(font, c)) for c in range(start, start + 256)
                      if c == 32 or (c > 32 and not 127 <= c < 160 and font.getmask(chr(c)).getbbox() is not None))
    stack = field(1, 2, name.encode()) + field(2, 2, f"{start}-{start + 255}".encode()) + glyphs
    return field(1, 2, stack)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=str(OUT))
    args = parser.parse_args()
    for name, path in FONTS.items():
        folder = Path(args.out) / name
        folder.mkdir(parents=True, exist_ok=True)
        for start in RANGES:
            data = build(name, path, start)
            (folder / f"{start}-{start + 255}.pbf").write_bytes(data)
            print(name, start, len(data))


if __name__ == "__main__":
    main()
