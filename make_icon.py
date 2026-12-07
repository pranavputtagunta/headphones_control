# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draw xm4/icon.ico (a headphone symbol). Standard library only."""

import math
import struct
import zlib
from pathlib import Path

SIZES = (16, 24, 32, 48, 64, 256)


def colour(x, y):
    """RGBA at a point of the unit square."""
    # rounded dark tile
    dx, dy = max(abs(x - .5) - .28, 0), max(abs(y - .5) - .28, 0)
    if math.hypot(dx, dy) > .21:
        return 0, 0, 0, 0
    copper, dark = (224, 165, 106, 255), (21, 23, 29, 255)
    band = .24 <= math.hypot(x - .5, y - .52) <= .31 and y <= .52
    stems = .52 < y < .60 and .24 <= abs(x - .5) <= .31
    cx, cy = max(abs(abs(x - .5) - .255) - .015, 0), max(abs(y - .665) - .08, 0)
    cups = math.hypot(cx, cy) <= .07
    return copper if band or stems or cups else dark


def png(size, samples=4):
    rows = bytearray()
    for py in range(size):
        rows.append(0)
        for px in range(size):
            points = [colour((px + (i + .5) / samples) / size, (py + (j + .5) / samples) / size)
                      for i in range(samples) for j in range(samples)]
            alpha = sum(p[3] for p in points)
            rows += bytes(round(sum(p[c] * p[3] for p in points) / alpha) if alpha else 0
                          for c in range(3))
            rows.append(round(alpha / len(points)))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + chunk(b"IEND", b""))


def main():
    images = [png(size) for size in SIZES]
    offset = 6 + 16 * len(images)
    entries = b""
    for size, data in zip(SIZES, images):
        entries += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    path = Path(__file__).with_name("xm4") / "icon.ico"
    path.write_bytes(struct.pack("<HHH", 0, 1, len(images)) + entries + b"".join(images))
    print("wrote", path)


if __name__ == "__main__":
    main()
