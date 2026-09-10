"""Keep production favicon rasters in sync.

Source artwork is `scripts/favicon-source.png` (256×256 brand mark).
White matte along the rounded edge is punched to transparency, then the mark
is scaled to each role. Deploy copies the committed rasters from `app/static/`;
it does not rerun this script. IDAT bytes can differ across Python/zlib builds
(CI is 3.11, some workstations use zlib-ng); the raster pixels are the contract.

- `icon-192.png` — 192×192 search / PWA PNG (`rel="icon"`, multiple of 48)
- `icon-512.png` — 512×512 PWA / Open Graph PNG
- `apple-touch-icon.png` — 180×180 opaque iOS home-screen PNG
- `favicon.ico` — 32×32 PNG layer
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = ROOT / "app" / "static"
SOURCE_PNG = ROOT / "scripts" / "favicon-source.png"

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

ICON_ROLES: dict[str, int] = {
    "icon-192.png": 192,
    "icon-512.png": 512,
    "apple-touch-icon.png": 180,
}
ICO_SIZE = 32

_WHITE = (255, 255, 255)
_NEIGHBORS = (
    (-1, 0),
    (1, 0),
    (0, -1),
    (0, 1),
    (-1, -1),
    (1, -1),
    (-1, 1),
    (1, 1),
)


def _chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def encode_png(width: int, pixels: bytes) -> bytes:
    height = width
    raw = b"".join(b"\x00" + pixels[y * width * 4 : (y + 1) * width * 4] for y in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return PNG_SIGNATURE + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw, 9)) + _chunk(b"IEND", b"")


def write_png(path: Path, width: int, pixels: bytes) -> None:
    path.write_bytes(encode_png(width, pixels))


def png_dimensions(data: bytes) -> tuple[int, int]:
    return struct.unpack(">II", data[16:24])


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def decode_png(data: bytes) -> tuple[int, int, bytes]:
    if data[:8] != PNG_SIGNATURE:
        raise ValueError("not a PNG")
    pos = 8
    width = height = bit_depth = color_type = None
    idat = bytearray()
    while pos + 12 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        if pos + 12 + length > len(data):
            raise ValueError("truncated PNG chunk")
        tag = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + length]
        if tag == b"IHDR":
            width, height, bit_depth, color_type = struct.unpack(">IIBB", chunk[:10])
        elif tag == b"IDAT":
            idat.extend(chunk)
        elif tag == b"IEND":
            break
        pos += 12 + length
    if width is None or height is None or bit_depth != 8 or color_type != 6:
        raise ValueError("favicon source must be 8-bit RGBA PNG")
    raw = zlib.decompress(bytes(idat))
    bpp = 4
    stride = width * bpp
    out = bytearray(height * stride)
    prev = bytes(stride)
    cursor = 0
    for y in range(height):
        if cursor + 1 + stride > len(raw):
            raise ValueError("truncated PNG IDAT")
        filter_type = raw[cursor]
        cursor += 1
        filt = raw[cursor : cursor + stride]
        cursor += stride
        row = bytearray(stride)
        for x in range(stride):
            left = row[x - bpp] if x >= bpp else 0
            up = prev[x]
            corner = prev[x - bpp] if x >= bpp else 0
            value = filt[x]
            if filter_type == 0:
                row[x] = value
            elif filter_type == 1:
                row[x] = (value + left) & 255
            elif filter_type == 2:
                row[x] = (value + up) & 255
            elif filter_type == 3:
                row[x] = (value + ((left + up) // 2)) & 255
            elif filter_type == 4:
                row[x] = (value + _paeth(left, up, corner)) & 255
            else:
                raise ValueError(f"unsupported PNG filter {filter_type}")
        out[y * stride : (y + 1) * stride] = row
        prev = bytes(row)
    return width, height, bytes(out)


def _dist2(color: tuple[int, int, int], other: tuple[int, int, int]) -> int:
    return (color[0] - other[0]) ** 2 + (color[1] - other[1]) ** 2 + (color[2] - other[2]) ** 2


def _luma(color: tuple[int, int, int]) -> float:
    return 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2]


def fill_color(width: int, pixels: bytes) -> tuple[int, int, int]:
    counts: dict[tuple[int, int, int], int] = {}
    for offset in range(0, len(pixels), 4):
        r, g, b, a = pixels[offset : offset + 4]
        if a != 255:
            continue
        color = (r, g, b)
        if _luma(color) > 80:
            continue
        counts[color] = counts.get(color, 0) + 1
    if not counts:
        return (23, 32, 31)
    return max(counts.items(), key=lambda item: item[1])[0]


def trim_white_matte(width: int, pixels: bytes) -> bytes:
    """Punch light edge-matte pixels that touch the transparent outside."""
    rgba = bytearray(pixels)
    fill = fill_color(width, pixels)
    seen = bytearray(width * width)
    stack: list[int] = []
    for y in range(width):
        for x in range(width):
            index = y * width + x
            if rgba[index * 4 + 3] != 0:
                continue
            seen[index] = 1
            stack.append(index)
    while stack:
        index = stack.pop()
        x, y = index % width, index // width
        for dx, dy in _NEIGHBORS:
            nx, ny = x + dx, y + dy
            if nx < 0 or ny < 0 or nx >= width or ny >= width:
                continue
            neighbor = ny * width + nx
            if seen[neighbor]:
                continue
            offset = neighbor * 4
            r, g, b, a = rgba[offset : offset + 4]
            if a == 0:
                seen[neighbor] = 1
                stack.append(neighbor)
                continue
            color = (r, g, b)
            if _dist2(color, _WHITE) <= _dist2(color, fill) or _luma(color) > 120:
                seen[neighbor] = 1
                rgba[offset : offset + 4] = bytes((fill[0], fill[1], fill[2], 0))
                stack.append(neighbor)
    return bytes(rgba)


def resize_rgba(src_width: int, pixels: bytes, dst_width: int) -> bytes:
    if src_width == dst_width:
        return pixels
    src = pixels
    out = bytearray(dst_width * dst_width * 4)
    scale = src_width / dst_width
    max_src = src_width - 1
    for y in range(dst_width):
        sy = (y + 0.5) * scale - 0.5
        y0 = int(sy) if sy >= 0 else 0
        y1 = min(y0 + 1, max_src)
        ty = 0.0 if sy < 0 else sy - y0
        for x in range(dst_width):
            sx = (x + 0.5) * scale - 0.5
            x0 = int(sx) if sx >= 0 else 0
            x1 = min(x0 + 1, max_src)
            tx = 0.0 if sx < 0 else sx - x0
            acc_r = acc_g = acc_b = acc_a = 0.0
            for px, wx in ((x0, 1.0 - tx), (x1, tx)):
                for py, wy in ((y0, 1.0 - ty), (y1, ty)):
                    weight = wx * wy
                    if weight == 0.0:
                        continue
                    offset = (py * src_width + px) * 4
                    r, g, b, a = src[offset : offset + 4]
                    alpha = a / 255.0
                    acc_r += r * alpha * weight
                    acc_g += g * alpha * weight
                    acc_b += b * alpha * weight
                    acc_a += alpha * weight
            dest = (y * dst_width + x) * 4
            if acc_a <= 0.0:
                out[dest : dest + 4] = b"\x00\x00\x00\x00"
                continue
            out[dest] = round(acc_r / acc_a)
            out[dest + 1] = round(acc_g / acc_a)
            out[dest + 2] = round(acc_b / acc_a)
            out[dest + 3] = round(acc_a * 255)
    return bytes(out)


def composite_on(pixels: bytes, background: tuple[int, int, int]) -> bytes:
    """Flatten transparency onto an opaque background (iOS apple-touch-icon)."""
    out = bytearray(pixels)
    br, bg, bb = background
    for offset in range(0, len(out), 4):
        alpha = out[offset + 3] / 255.0
        if alpha >= 1.0:
            continue
        keep = 1.0 - alpha
        out[offset] = round(out[offset] * alpha + br * keep)
        out[offset + 1] = round(out[offset + 1] * alpha + bg * keep)
        out[offset + 2] = round(out[offset + 2] * alpha + bb * keep)
        out[offset + 3] = 255
    return bytes(out)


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


def trimmed_source_pixels(source: Path | None = None) -> tuple[int, bytes]:
    path = source or SOURCE_PNG
    width, height, pixels = decode_png(path.read_bytes())
    if width != height:
        raise ValueError(f"{path.name} must be square, got {width}×{height}")
    return width, trim_white_matte(width, pixels)


def assemble_canonical_favicons(
    static_dir: Path | None = None,
    *,
    source: Path | None = None,
) -> None:
    output_dir = static_dir or STATIC_DIR
    output_dir.mkdir(parents=True, exist_ok=True)
    src_width, trimmed = trimmed_source_pixels(source)
    fill = fill_color(src_width, trimmed)
    for filename, size in ICON_ROLES.items():
        raster = resize_rgba(src_width, trimmed, size)
        if filename == "apple-touch-icon.png":
            raster = composite_on(raster, fill)
        write_png(output_dir / filename, size, raster)
    png_32 = encode_png(ICO_SIZE, resize_rgba(src_width, trimmed, ICO_SIZE))
    write_ico(output_dir / "favicon.ico", [(ICO_SIZE, png_32)])


def main() -> None:
    assemble_canonical_favicons()


if __name__ == "__main__":
    main()
