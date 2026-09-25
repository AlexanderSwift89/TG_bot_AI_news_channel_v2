from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.moderation_api import build_app
from scripts.generate_favicons import (
    ICO_SIZE,
    ICON_ROLES,
    SOURCE_PNG,
    assemble_canonical_favicons,
    decode_png,
    encode_png,
    ico_layer_sizes,
    ico_png_layers,
    png_dimensions,
    trim_white_matte,
    write_ico,
)
from tests import _frontend as fe

ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = ROOT / "app" / "static"
USED_FAVICON_FILES = {
    "apple-touch-icon.png",
    "favicon.ico",
    "icon-192.png",
    "icon-512.png",
}
# Not a favicon: the 1200x630 link preview of the landing page
# (`presale-landing-leads-v1`), written by scripts/generate_og_business.py and
# served at /og-business.png. Listed so the sweep below keeps refusing strays.
LINK_PREVIEW_FILES = {"og-business.png"}

SEARCH_ICON_LINK = (
    '<link rel="icon" href="/icon-192.png" type="image/png" sizes="192x192" />'
)


def _pixel(pixels: bytes, size: int, x: int, y: int) -> bytes:
    offset = (y * size + x) * 4
    return pixels[offset : offset + 4]


def _luma(color: tuple[int, int, int]) -> float:
    return 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2]


def test_homepage_exposes_png_favicon_for_search_crawlers() -> None:
    html = fe.document()
    png_index = html.index(SEARCH_ICON_LINK)
    ico_index = html.index('<link rel="icon" href="/favicon.ico" type="image/x-icon" />')
    apple_index = html.index(
        '<link rel="apple-touch-icon" href="/apple-touch-icon.png" sizes="180x180" />'
    )
    assert png_index < ico_index < apple_index
    assert 'href="/favicon.svg"' not in html
    assert '<meta property="og:image:width" content="512" />' in html
    assert '<meta property="og:image:height" content="512" />' in html


def test_static_dir_keeps_only_used_favicon_files() -> None:
    leftovers = sorted(
        path.name
        for path in STATIC_DIR.iterdir()
        if path.suffix.lower() in {".png", ".ico", ".svg"}
        and path.name not in USED_FAVICON_FILES | LINK_PREVIEW_FILES
    )
    assert leftovers == []


def test_canonical_favicons_use_role_sizes() -> None:
    assert SOURCE_PNG.is_file()
    source_width, source_height = png_dimensions(SOURCE_PNG.read_bytes())
    assert source_width == source_height
    for filename, size in ICON_ROLES.items():
        png = (STATIC_DIR / filename).read_bytes()
        assert png_dimensions(png) == (size, size)
    assert ico_layer_sizes((STATIC_DIR / "favicon.ico").read_bytes()) == [ICO_SIZE]


def test_webmanifest_declares_png_icon_sizes() -> None:
    for name in ("site.webmanifest", "site.en.webmanifest"):
        manifest = json.loads((STATIC_DIR / name).read_text(encoding="utf-8"))
        sizes = {icon["src"]: icon["sizes"] for icon in manifest["icons"]}
        assert sizes["/icon-192.png"] == "192x192"
        assert sizes["/icon-512.png"] == "512x512"


def test_apple_touch_icon_is_opaque() -> None:
    width, height, pixels = decode_png((STATIC_DIR / "apple-touch-icon.png").read_bytes())
    assert (width, height) == (180, 180)
    for offset in range(3, len(pixels), 4):
        assert pixels[offset] == 255


def test_assemble_canonical_favicons_writes_role_sizes(tmp_path: Path) -> None:
    assemble_canonical_favicons(tmp_path)
    for filename, size in ICON_ROLES.items():
        generated = (tmp_path / filename).read_bytes()
        committed = (STATIC_DIR / filename).read_bytes()
        assert png_dimensions(generated) == (size, size)
        # zlib 1.2 (CI Python 3.11) and zlib-ng (newer CPython) emit different
        # IDAT bytes for the same pixels; compare the decoded raster.
        assert decode_png(generated) == decode_png(committed)
    generated_ico = (tmp_path / "favicon.ico").read_bytes()
    committed_ico = (STATIC_DIR / "favicon.ico").read_bytes()
    assert ico_layer_sizes(generated_ico) == [ICO_SIZE]
    generated_layers = dict(ico_png_layers(generated_ico))
    committed_layers = dict(ico_png_layers(committed_ico))
    assert decode_png(generated_layers[ICO_SIZE]) == decode_png(committed_layers[ICO_SIZE])


def test_trimmed_source_has_no_white_edge_matte() -> None:
    width, height, pixels = decode_png(SOURCE_PNG.read_bytes())
    assert width == height
    trimmed = trim_white_matte(width, pixels)
    for y in range(width):
        for x in range(width):
            r, g, b, a = _pixel(trimmed, width, x, y)
            if a == 0:
                continue
            neighbors_transparent = False
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                nx, ny = x + dx, y + dy
                if 0 <= nx < width and 0 <= ny < width and _pixel(trimmed, width, nx, ny)[3] == 0:
                    neighbors_transparent = True
                    break
            if neighbors_transparent:
                assert _luma((r, g, b)) <= 120


def test_ico_writer_embeds_requested_layers(tmp_path: Path) -> None:
    path = tmp_path / "favicon.ico"
    solid = bytes((23, 32, 31, 255)) * (32 * 32)
    write_ico(
        path,
        [
            (32, encode_png(32, solid)),
            (48, encode_png(48, bytes((23, 32, 31, 255)) * (48 * 48))),
        ],
    )
    assert ico_layer_sizes(path.read_bytes()) == [32, 48]


def test_brand_routes_serve_search_favicon(settings, service) -> None:
    client = TestClient(build_app(settings=settings, service=service))

    home = client.get("/")
    png = client.get("/icon-192.png")
    ico = client.get("/favicon.ico")
    missing_svg = client.get("/favicon.svg")

    assert home.status_code == 200
    assert SEARCH_ICON_LINK in home.text
    assert png.status_code == 200
    assert png.headers["content-type"].startswith("image/png")
    assert png_dimensions(png.content) == (192, 192)
    assert png.content == (STATIC_DIR / "icon-192.png").read_bytes()
    apple = client.get("/apple-touch-icon.png")
    og = client.get("/icon-512.png")
    assert apple.status_code == 200
    assert png_dimensions(apple.content) == (180, 180)
    assert og.status_code == 200
    assert png_dimensions(og.content) == (512, 512)
    assert ico.status_code == 200
    assert ico_layer_sizes(ico.content) == [ICO_SIZE]
    assert missing_svg.status_code == 404
