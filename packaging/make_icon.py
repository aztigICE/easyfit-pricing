"""Draw the EasyFit Pricing icon (a white price tag on blue) as a Windows .ico and a macOS .icns.

Standard library only, so the build needs nothing extra:

    python packaging/make_icon.py                 writes packaging/easyfit.ico and packaging/easyfit.icns
    python packaging/make_icon.py --png out.png   also writes a 256 px preview
"""

from __future__ import annotations

import argparse
import math
import struct
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
SUPERSAMPLE = 4
# macOS icon slots (PNG data): type code -> pixel size.
ICNS_TYPES = {b"icp4": 16, b"icp5": 32, b"ic11": 32, b"icp6": 64, b"ic12": 64,
              b"ic07": 128, b"ic08": 256, b"ic13": 256, b"ic09": 512, b"ic14": 512}
MAC_SCALE = 0.8125          # macOS icons leave a margin around the rounded square

BLUE = (0x1D, 0x4E, 0xD8)   # blue-700, the app's accent
WHITE = (0xFF, 0xFF, 0xFF)

CORNER = 0.22               # background corner radius, as a share of the icon
ANGLE = math.radians(-45)   # tag tilt
# Tag outline in its own frame (unit icon, centre at 0,0): pointed end on the left.
TAG = [(-0.40, 0.0), (-0.21, -0.19), (0.31, -0.19), (0.31, 0.19), (-0.21, 0.19)]
TAG_ROUND = 0.035           # softens the tag's corners
HOLE = (-0.17, 0.0, 0.058)  # x, y, radius


def _in_rounded_square(x: float, y: float) -> bool:
    r = CORNER
    qx, qy = abs(x) - (0.5 - r), abs(y) - (0.5 - r)
    if qx <= 0 or qy <= 0:
        return abs(x) <= 0.5 and abs(y) <= 0.5
    return qx * qx + qy * qy <= r * r


def _polygon_distance(x: float, y: float, poly) -> float:
    """Signed distance to a convex polygon (negative inside)."""
    inside = True
    best = float("inf")
    n = len(poly)
    for i in range(n):
        ax, ay = poly[i]
        bx, by = poly[(i + 1) % n]
        ex, ey = bx - ax, by - ay
        t = max(0.0, min(1.0, ((x - ax) * ex + (y - ay) * ey) / (ex * ex + ey * ey)))
        dx, dy = x - (ax + t * ex), y - (ay + t * ey)
        best = min(best, math.hypot(dx, dy))
        if ex * (y - ay) - ey * (x - ax) < 0:  # outside this edge (clockwise outline)
            inside = False
    return -best if inside else best


def _in_tag(x: float, y: float) -> bool:
    c, s = math.cos(-ANGLE), math.sin(-ANGLE)
    tx, ty = c * x - s * y, s * x + c * y
    hx, hy, hr = HOLE
    if (tx - hx) ** 2 + (ty - hy) ** 2 <= hr * hr:
        return False
    return _polygon_distance(tx, ty, TAG) <= TAG_ROUND


def render(size: int, scale: float = 1.0) -> bytes:
    """RGBA pixels, row by row. ``scale`` below 1 shrinks the artwork inside the canvas."""
    n = SUPERSAMPLE if size <= 256 else 2
    out = bytearray()
    for py in range(size):
        for px in range(size):
            bg = tag = 0
            for sy in range(n):
                for sx in range(n):
                    x = ((px + (sx + 0.5) / n) / size - 0.5) / scale
                    y = ((py + (sy + 0.5) / n) / size - 0.5) / scale
                    if _in_rounded_square(x, y):
                        bg += 1
                        if _in_tag(x, y):
                            tag += 1
            total = n * n
            alpha = bg / total
            if bg == 0:
                out += b"\0\0\0\0"
                continue
            w = tag / bg  # share of the covered area that is white
            rgb = [round(BLUE[i] * (1 - w) + WHITE[i] * w) for i in range(3)]
            out += bytes(rgb) + bytes([round(alpha * 255)])
    return bytes(out)


def png(size: int, rgba: bytes) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    stride = size * 4
    raw = b"".join(b"\0" + rgba[y * stride:(y + 1) * stride] for y in range(size))
    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def ico(images: dict[int, bytes]) -> bytes:
    entries, blobs = b"", b""
    offset = 6 + 16 * len(images)
    for size, data in sorted(images.items()):
        dim = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        blobs += data
        offset += len(data)
    return struct.pack("<HHH", 0, 1, len(images)) + entries + blobs


def icns(images: dict[int, bytes]) -> bytes:
    body = b"".join(kind + struct.pack(">I", 8 + len(images[size])) + images[size]
                    for kind, size in ICNS_TYPES.items())
    return b"icns" + struct.pack(">I", 8 + len(body)) + body


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=HERE / "easyfit.ico")
    parser.add_argument("--icns", type=Path, default=HERE / "easyfit.icns")
    parser.add_argument("--png", type=Path, help="also write a 256 px PNG preview")
    args = parser.parse_args(argv)
    images = {size: png(size, render(size)) for size in SIZES}
    args.out.write_bytes(ico(images))
    print(f"wrote {args.out}")
    mac = {size: png(size, render(size, MAC_SCALE)) for size in sorted(set(ICNS_TYPES.values()))}
    args.icns.write_bytes(icns(mac))
    print(f"wrote {args.icns}")
    if args.png:
        args.png.write_bytes(images[256])
        print(f"wrote {args.png}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
