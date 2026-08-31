"""Rasterize the AI News Desk signal mark into PNG and ICO assets.

Search crawlers ignore SVG and historically skip 16×16 / 32×32 ICO files.
`favicon.ico` therefore includes a 48×48 layer, and the homepage links
`icon-192.png` as `rel="icon"` for Google Search and Yandex.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = ROOT / "app" / "static"

INK = (23, 32, 31, 255)
PAPER = (244, 241, 234, 255)


def _chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def encode_png(width: int, pixels: bytes) -> bytes:
    height = width
    raw = b"".join(b"\x00" + pixels[y * width * 4 : (y + 1) * width * 4] for y in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw, 9)) + _chunk(b"IEND", b"")


def write_png(path: Path, width: int, pixels: bytes) -> None:
    path.write_bytes(encode_png(width, pixels))


def _blend(bg: tuple[int, int, int, int], fg: tuple[int, int, int, int], alpha: float) -> tuple[int, int, int, int]:
    t = max(0.0, min(1.0, alpha))
    return (
        round(bg[0] + (fg[0] - bg[0]) * t),
        round(bg[1] + (fg[1] - bg[1]) * t),
        round(bg[2] + (fg[2] - bg[2]) * t),
        255,
    )


def _coverage(distance: float, radius: float, width: float = 1.15) -> float:
    return max(0.0, min(1.0, (radius + width - distance) / (width * 2)))


def render_mark(size: int, *, rounded: bool) -> bytes:
    cx = cy = (size - 1) / 2
    scale = size / 32
    corner = 7 * scale if rounded else 0
    dot_r = 4 * scale
    ring_r = 8.5 * scale
    ring_w = 1.6 * scale
    pixels = bytearray(size * size * 4)
    for y in range(size):
        for x in range(size):
            dx = abs(x - cx)
            dy = abs(y - cy)
            if rounded:
                inner_x = max(dx - (cx - corner), 0)
                inner_y = max(dy - (cy - corner), 0)
                in_rect = _coverage((inner_x**2 + inner_y**2) ** 0.5, corner)
            else:
                in_rect = 1.0
            color = _blend(PAPER, INK, in_rect)
            dist = ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5
            ring = _coverage(abs(dist - ring_r), 0, ring_w / 2)
            dot = _coverage(dist, dot_r)
            color = _blend(color, PAPER, max(ring, dot) * in_rect)
            offset = (y * size + x) * 4
            pixels[offset : offset + 4] = bytes(color)
    return bytes(pixels)


def write_ico(path: Path, layers: list[tuple[int, bytes]]) -> None:
    """Write a multi-resolution ICO whose image payloads are PNG streams."""
    count = len(layers)
    header = struct.pack("<HHH", 0, 1, count)
    offset = 6 + 16 * count
    entries = bytearray()
    payloads = bytearray()
    for size, png_bytes in layers:
        side = 0 if size >= 256 else size
        entries.extend(struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32, len(png_bytes), offset))
        payloads.extend(png_bytes)
        offset += len(png_bytes)
    path.write_bytes(header + entries + payloads)


def ico_layer_sizes(data: bytes) -> list[int]:
    count = struct.unpack_from("<H", data, 4)[0]
    sizes: list[int] = []
    for index in range(count):
        width = data[6 + index * 16]
        sizes.append(256 if width == 0 else width)
    return sizes


def png_dimensions(data: bytes) -> tuple[int, int]:
    return struct.unpack(">II", data[16:24])


def main() -> None:
    STATIC_DIR.mkdir(parents=True, exist_ok=True)
    png_32 = encode_png(32, render_mark(32, rounded=True))
    png_48 = encode_png(48, render_mark(48, rounded=True))
    write_ico(STATIC_DIR / "favicon.ico", [(32, png_32), (48, png_48)])
    write_png(STATIC_DIR / "apple-touch-icon.png", 180, render_mark(180, rounded=False))
    write_png(STATIC_DIR / "icon-192.png", 192, render_mark(192, rounded=True))
    write_png(STATIC_DIR / "icon-512.png", 512, render_mark(512, rounded=True))


if __name__ == "__main__":
    main()
