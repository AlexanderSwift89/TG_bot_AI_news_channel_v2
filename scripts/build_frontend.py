from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = ROOT / "app" / "static"
DEFAULT_SITE_URL = "https://ainewsdesk.ru"


STATIC_ASSETS = (
    "index.html",
    "favicon.svg",
    "favicon.ico",
    "apple-touch-icon.png",
    "icon-192.png",
    "icon-512.png",
    "site.webmanifest",
    "robots.txt",
    "sitemap.xml",
)


def _normalize_https_url(value: str, field_name: str) -> str:
    normalized_url = value.rstrip("/")
    parsed = urlparse(normalized_url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError(f"{field_name} must be an absolute HTTPS URL")
    if parsed.path or parsed.params or parsed.query or parsed.fragment:
        raise ValueError(f"{field_name} must not contain a path, query, or fragment")
    return normalized_url


def build_frontend(
    api_base_url: str,
    output_dir: Path,
    site_url: str = DEFAULT_SITE_URL,
) -> None:
    normalized_api_url = _normalize_https_url(api_base_url, "api_base_url")
    normalized_site_url = _normalize_https_url(site_url, "site_url")

    output_dir.mkdir(parents=True, exist_ok=True)
    for filename in STATIC_ASSETS:
        source = STATIC_DIR / filename
        if not source.exists():
            raise FileNotFoundError(f"missing frontend asset: {filename}")
        shutil.copy2(source, output_dir / filename)
    for filename in ("index.html", "robots.txt", "sitemap.xml"):
        output_path = output_dir / filename
        content = output_path.read_text(encoding="utf-8")
        output_path.write_text(
            content.replace(DEFAULT_SITE_URL, normalized_site_url),
            encoding="utf-8",
        )
    config = {
        "apiBaseUrl": normalized_api_url,
        "demoLoginEnabled": False,
    }
    runtime_config = f"window.SIGNAL_DESK_CONFIG = Object.freeze({json.dumps(config)});\n"
    (output_dir / "runtime-config.js").write_text(runtime_config, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the static REG.RU frontend artifact.")
    parser.add_argument("--api-base-url", required=True)
    parser.add_argument("--site-url", default=DEFAULT_SITE_URL)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist" / "frontend")
    args = parser.parse_args()
    build_frontend(args.api_base_url, args.output_dir, site_url=args.site_url)


if __name__ == "__main__":
    main()
