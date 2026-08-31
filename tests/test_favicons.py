from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.moderation_api import build_app
from scripts.generate_favicons import encode_png, ico_layer_sizes, png_dimensions, render_mark, write_ico

ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = ROOT / "app" / "static"
INDEX_HTML = STATIC_DIR / "index.html"

SEARCH_ICON_LINK = (
    '<link rel="icon" href="/icon-192.png" type="image/png" sizes="192x192" />'
)


def test_homepage_exposes_png_favicon_for_search_crawlers() -> None:
    html = INDEX_HTML.read_text(encoding="utf-8")
    png_index = html.index(SEARCH_ICON_LINK)
    svg_index = html.index('<link rel="icon" href="/favicon.svg" type="image/svg+xml" />')
    ico_index = html.index('<link rel="icon" href="/favicon.ico" type="image/x-icon" />')
    apple_index = html.index(
        '<link rel="apple-touch-icon" href="/apple-touch-icon.png" sizes="180x180" />'
    )
    assert png_index < svg_index < ico_index < apple_index


def test_committed_search_icons_meet_crawler_sizes() -> None:
    png = (STATIC_DIR / "icon-192.png").read_bytes()
    assert png_dimensions(png) == (192, 192)
    ico_sizes = ico_layer_sizes((STATIC_DIR / "favicon.ico").read_bytes())
    assert 32 in ico_sizes
    assert max(ico_sizes) >= 48


def test_ico_writer_embeds_48px_layer(tmp_path: Path) -> None:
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

    assert home.status_code == 200
    assert SEARCH_ICON_LINK in home.text
    assert png.status_code == 200
    assert png.headers["content-type"].startswith("image/png")
    assert png_dimensions(png.content) == (192, 192)
    assert ico.status_code == 200
    assert max(ico_layer_sizes(ico.content)) >= 48
