"""Keep production favicon rasters in sync.

Canonical files in `app/static/`:

- `icon-192.png` — 256×256 search PNG (`rel="icon"`)
- `icon-512.png`, `apple-touch-icon.png` — same 256×256 raster
- `favicon.ico` — 32×32 and 256×256 PNG layers
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = ROOT / "app" / "static"

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

INK = (23, 32, 31, 255)
PAPER = (244, 241, 234, 255)


def _chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def encode_png(width: int, pixels: bytes) -> bytes:
    height = width
    raw = b"".join(b"\x00" + pixels[y * width * 4 : (y + 1) * width * 4] for y in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return PNG_SIGNATURE + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw, 9)) + _chunk(b"IEND", b"")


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


def ico_png_layers(data: bytes) -> list[tuple[int, bytes]]:
    count = struct.unpack_from("<H", data, 4)[0]
    layers: list[tuple[int, bytes]] = []
    for index in range(count):
        entry = 6 + index * 16
        width = data[entry]
        size = 256 if width == 0 else width
        nbytes, offset = struct.unpack_from("<II", data, entry + 8)
        layers.append((size, data[offset : offset + nbytes]))
    return layers


def png_dimensions(data: bytes) -> tuple[int, int]:
    return struct.unpack(">II", data[16:24])


def read_png_file(path: Path, expected_size: int) -> bytes:
    if not path.is_file():
        raise FileNotFoundError(f"missing favicon source: {path.name}")
    data = path.read_bytes()
    if data[:8] != PNG_SIGNATURE:
        raise ValueError(f"{path.name} is not a PNG")
    width, height = png_dimensions(data)
    if (width, height) != (expected_size, expected_size):
        raise ValueError(
            f"{path.name} must be {expected_size}×{expected_size}, got {width}×{height}"
        )
    return data


def assemble_canonical_favicons(static_dir: Path | None = None) -> None:
    output_dir = static_dir or STATIC_DIR
    output_dir.mkdir(parents=True, exist_ok=True)
    png_256 = read_png_file(STATIC_DIR / "icon-192.png", 256)
    layers = dict(ico_png_layers((STATIC_DIR / "favicon.ico").read_bytes()))
    png_32 = layers.get(32)
    if not png_32:
        raise ValueError("favicon.ico must contain a 32×32 PNG layer")
    write_ico(output_dir / "favicon.ico", [(32, png_32), (256, png_256)])
    for filename in ("icon-192.png", "icon-512.png", "apple-touch-icon.png"):
        (output_dir / filename).write_bytes(png_256)


def main() -> None:
    assemble_canonical_favicons()


if __name__ == "__main__":
    main()
