from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = ROOT / "app" / "static"


def build_frontend(api_base_url: str, output_dir: Path) -> None:
    normalized_url = api_base_url.rstrip("/")
    parsed = urlparse(normalized_url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("api_base_url must be an absolute HTTPS URL")

    output_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(STATIC_DIR / "index.html", output_dir / "index.html")
    config = {
        "apiBaseUrl": normalized_url,
        "demoLoginEnabled": False,
    }
    runtime_config = f"window.SIGNAL_DESK_CONFIG = Object.freeze({json.dumps(config)});\n"
    (output_dir / "runtime-config.js").write_text(runtime_config, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the static REG.RU frontend artifact.")
    parser.add_argument("--api-base-url", required=True)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist" / "frontend")
    args = parser.parse_args()
    build_frontend(args.api_base_url, args.output_dir)


if __name__ == "__main__":
    main()
