"""Regenerate the speedometer and endurance sprites. Angles start at twelve o'clock."""

from io import BytesIO
from math import atan2, degrees, hypot
from pathlib import Path
import struct
import zlib

try:
    from PIL import Image
except ImportError:
    Image = None

OUT = Path(__file__).resolve().parents[2] / "assets" / "ui"
CLEAR = (0, 0, 0, 0)


def dial(x, y):
    dx, dy = x - 128, y - 128
    r = hypot(dx, dy)
    if r > 125:
        return CLEAR
    angle = degrees(atan2(dx, -dy))
    if r > 123 or 116 < r <= 118:
        return (42, 30, 43, 255)
    if r > 118:
        light = (2 - (dx + dy) / 180) / 3
        if r > 122 or 118 < r < 119:
            light *= 0.63
        return (int(172 + 82 * light), int(103 + 130 * light),
                int(29 + 116 * light), 255)
    if 112 < r < 114 and -82 < angle < 29:
        return (221, 241, 255, 228)
    if 98 < r < 109 and abs(angle) <= 130.7:
        tick = round(angle / 10)
        major = tick % 3 == 0 or abs(tick) == 13
        if abs(angle - tick * 10) < (0.85 if major else 0.55):
            if major:
                return (255, 220, 139, 250)
            if r > 103:
                return (160, 189, 211, 230)
    shade = round((116 - y / 2) / 12)
    return (13 + shade, 23 + shade, 43 + shade, 221)


def inside(x, y, polygon):
    hit = False
    a, b = polygon[-1]
    for c, d in polygon:
        if (b > y) != (d > y) and x < a + (c - a) * (y - b) / (d - b):
            hit = not hit
        a, b = c, d
    return hit


# Back-to-front facets share the outer silhouette of the swept flight feathers.
WING = [
    ((69, 44, 46), [(12, 44), (18, 29), (26, 22), (61, 5), (54, 22),
                    (47, 29), (55, 25), (47, 38), (36, 44), (43, 42),
                    (35, 51), (20, 56)]),
    ((246, 173, 48), [(14, 44), (20, 30), (28, 23), (58, 9), (52, 21),
                      (36, 35), (51, 29), (44, 38), (27, 46), (39, 44),
                      (33, 50), (20, 54)]),
    ((255, 250, 223), [(18, 41), (24, 28), (57, 10), (49, 21), (32, 31)]),
    ((255, 230, 155), [(21, 45), (31, 37), (49, 30), (41, 37)]),
    ((94, 54, 44), [(15, 30), (21, 38), (31, 38), (25, 47), (26, 57),
                     (16, 53), (7, 59), (8, 48), (2, 42), (12, 39)]),
    ((255, 200, 63), [(16, 34), (20, 41), (27, 40), (22, 46), (23, 54),
                      (16, 50), (10, 55), (11, 47), (6, 43), (14, 42)]),
    ((255, 250, 220), [(16, 34), (17, 45), (10, 55), (11, 47), (6, 43),
                       (14, 42)]),
]


def wing(x, y):
    for color, polygon in reversed(WING):
        if inside(x, y, polygon):
            return (*color, 255)
    return CLEAR


def raster(size, sample):
    pixels = bytearray()
    offsets = (0.125, 0.375, 0.625, 0.875)
    for y in range(size):
        for x in range(size):
            samples = [sample(x + i, y + j) for i in offsets for j in offsets]
            alpha = sum(s[3] for s in samples)
            if alpha:
                pixels.extend(round(sum(s[k] * s[3] for s in samples) / alpha)
                              for k in range(3))
                pixels.append(round(alpha / len(samples)))
            else:
                pixels.extend(CLEAR)
    return bytes(pixels)


def chunk(kind, data):
    return (struct.pack(">I", len(data)) + kind + data
            + struct.pack(">I", zlib.crc32(kind + data)))


def encode(size, pixels):
    if Image is not None:
        stream = BytesIO()
        Image.frombytes("RGBA", (size, size), pixels).save(stream, "PNG", optimize=True)
        return stream.getvalue()
    stride = 4 * size
    rows = b"".join(b"\0" + pixels[i:i + stride] for i in range(0, len(pixels), stride))
    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for name, size, sample in [("speedometer_dial", 256, dial), ("wing_icon", 64, wing)]:
        data = encode(size, raster(size, sample))
        assert data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) < 40000
        assert struct.unpack(">IIBB", data[16:26]) == (size, size, 8, 6)
        (OUT / f"{name}.png").write_bytes(data)
        print(f"{name}.png {size}x{size} RGBA {len(data)} bytes")
