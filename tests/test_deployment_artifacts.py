from __future__ import annotations

from pathlib import Path

import pytest

from scripts.build_frontend import build_frontend


ROOT = Path(__file__).resolve().parents[1]


def test_frontend_builder_creates_production_safe_artifact(tmp_path: Path) -> None:
    output = tmp_path / "frontend"

    build_frontend("https://api.signal-desk.example/", output)

    html = (output / "index.html").read_text(encoding="utf-8")
    assert "AI News Desk" in html
    assert 'id="authDialog"' in html
    assert "Вход для редакции" in html
    runtime_config = (output / "runtime-config.js").read_text(encoding="utf-8")
    assert '"apiBaseUrl": "https://api.signal-desk.example"' in runtime_config
    assert '"demoLoginEnabled": false' in runtime_config
    for filename in (
        "favicon.svg",
        "favicon.ico",
        "apple-touch-icon.png",
        "icon-192.png",
        "icon-512.png",
        "site.webmanifest",
    ):
        assert (output / filename).is_file()


@pytest.mark.parametrize(
    "api_base_url",
    ["", "api.signal-desk.example", "http://api.signal-desk.example"],
)
def test_frontend_builder_rejects_non_https_api_urls(tmp_path: Path, api_base_url: str) -> None:
    with pytest.raises(ValueError, match="absolute HTTPS URL"):
        build_frontend(api_base_url, tmp_path / "frontend")


def test_production_compose_uses_immutable_external_image_and_persistent_data() -> None:
    compose = (ROOT / "compose.production.yml").read_text(encoding="utf-8")

    assert "IMAGE_REF must contain an immutable image tag" in compose
    assert "build:" not in compose
    assert "./data:/app/data" in compose
    assert "replicas:" not in compose
