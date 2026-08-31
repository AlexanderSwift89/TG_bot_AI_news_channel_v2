from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.moderation_api import build_app
from scripts.generate_favicons import (
    assemble_canonical_favicons,
    encode_png,
    ico_layer_sizes,
    png_dimensions,
    render_mark,
    write_ico,
)

ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = ROOT / "app" / "static"
INDEX_HTML = STATIC_DIR / "index.html"
USED_FAVICON_FILES = {
    "apple-touch-icon.png",
    "favicon.ico",
    "icon-192.png",
    "icon-512.png",
}

SEARCH_ICON_LINK = (
    '<link rel="icon" href="/icon-192.png" type="image/png" sizes="256x256" />'
)


def test_homepage_exposes_png_favicon_for_search_crawlers() -> None:
    html = INDEX_HTML.read_text(encoding="utf-8")
    png_index = html.index(SEARCH_ICON_LINK)
    ico_index = html.index('<link rel="icon" href="/favicon.ico" type="image/x-icon" />')
    apple_index = html.index(
        '<link rel="apple-touch-icon" href="/apple-touch-icon.png" sizes="256x256" />'
    )
    assert png_index < ico_index < apple_index
    assert 'href="/favicon.svg"' not in html


def test_static_dir_keeps_only_used_favicon_files() -> None:
    leftovers = sorted(
        path.name
        for path in STATIC_DIR.iterdir()
        if path.suffix.lower() in {".png", ".ico", ".svg"}
        and path.name not in USED_FAVICON_FILES
    )
    assert leftovers == []


def test_canonical_favicons_share_the_256_raster() -> None:
    png_256 = (STATIC_DIR / "icon-192.png").read_bytes()
    assert png_dimensions(png_256) == (256, 256)
    assert (STATIC_DIR / "icon-512.png").read_bytes() == png_256
    assert (STATIC_DIR / "apple-touch-icon.png").read_bytes() == png_256
    assert ico_layer_sizes((STATIC_DIR / "favicon.ico").read_bytes()) == [32, 256]


def test_assemble_canonical_favicons_rewrites_from_icon_192(tmp_path: Path) -> None:
    assemble_canonical_favicons(tmp_path)
    png_256 = (STATIC_DIR / "icon-192.png").read_bytes()
    assert (tmp_path / "icon-192.png").read_bytes() == png_256
    assert ico_layer_sizes((tmp_path / "favicon.ico").read_bytes()) == [32, 256]


def test_ico_writer_embeds_requested_layers(tmp_path: Path) -> None:
    path = tmp_path / "favicon.ico"
    write_ico(
        path,
        [
            (32, encode_png(32, render_mark(32, rounded=True))),
            (48, encode_png(48, render_mark(48, rounded=True))),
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
    assert png_dimensions(png.content) == (256, 256)
    assert png.content == (STATIC_DIR / "icon-192.png").read_bytes()
    assert ico.status_code == 200
    assert ico_layer_sizes(ico.content) == [32, 256]
    assert missing_svg.status_code == 404
