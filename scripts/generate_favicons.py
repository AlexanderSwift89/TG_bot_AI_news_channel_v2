"""Rasterize the AI News Desk signal mark into PNG and ICO assets."""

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


def write_png(path: Path, width: int, pixels: bytes) -> None:
    height = width
    raw = b"".join(b"\x00" + pixels[y * width * 4 : (y + 1) * width * 4] for y in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw, 9)) + _chunk(b"IEND", b"")
    )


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


def write_ico(path: Path, png_bytes: bytes, size: int) -> None:
    header = struct.pack("<HHH", 0, 1, 1)
    side = 0 if size >= 256 else size
    entry = struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32, len(png_bytes), 22)
    path.write_bytes(header + entry + png_bytes)


def main() -> None:
    STATIC_DIR.mkdir(parents=True, exist_ok=True)
    mark_32 = render_mark(32, rounded=True)
    png_32_path = STATIC_DIR / "_favicon-32.png"
    write_png(png_32_path, 32, mark_32)
    write_ico(STATIC_DIR / "favicon.ico", png_32_path.read_bytes(), 32)
    png_32_path.unlink()
    write_png(STATIC_DIR / "apple-touch-icon.png", 180, render_mark(180, rounded=False))
    write_png(STATIC_DIR / "icon-192.png", 192, render_mark(192, rounded=True))
    write_png(STATIC_DIR / "icon-512.png", 512, render_mark(512, rounded=True))


if __name__ == "__main__":
    main()
