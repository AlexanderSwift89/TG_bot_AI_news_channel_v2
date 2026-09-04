"""Connectivity check for sources and providers from .env. Does not print secrets."""

from __future__ import annotations

import json
import ssl
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET

from app.config import Settings
from app.content_generation import build_images_headers, build_images_payload
from app.sources import SourceClient, _REQUEST_HEADERS, _looks_like_feed_url


def _ok(name: str, detail: str) -> None:
    print(f"OK    {name}: {detail}")


def _fail(name: str, detail: str) -> None:
    print(f"FAIL  {name}: {detail}")


def _skip(name: str, detail: str) -> None:
    print(f"SKIP  {name}: {detail}")


def _console_override(settings: Settings, key: str) -> str:
    """Report a moderator selection that overrides the `.env` value, if the DB has one.

    The check must not create or migrate a database, so a missing file or table
    simply means "no override".
    """
    import sqlite3

    try:
        conn = sqlite3.connect(f"file:{settings.sqlite_path}?mode=ro", uri=True)
    except sqlite3.Error:
        return ""
    try:
        row = conn.execute(
            "SELECT value FROM runtime_settings WHERE key = ?", (key,)
        ).fetchone()
    except sqlite3.Error:
        return ""
    finally:
        conn.close()
    if row is None or row[0] == "auto":
        return ""
    return f" (console override: {row[0]})"


def _fetch(url: str, headers: dict[str, str] | None = None, data: bytes | None = None, timeout: int = 20, insecure: bool = False):
    req = Request(url, data=data, headers=headers or _REQUEST_HEADERS, method="POST" if data else "GET")
    ctx = ssl._create_unverified_context() if insecure else None
    with urlopen(req, timeout=timeout, context=ctx) as resp:
        body = resp.read()
        return resp.status, dict(resp.headers), body


def main() -> int:
    failures = 0
    settings = Settings()
    print("=== Config parse ===")
    print(f"SOURCE_PROVIDER={settings.source_provider}")
    print(f"CONTENT_PROVIDER={settings.content_provider}{_console_override(settings, 'content_provider')}")
    print(f"IMAGE_PROVIDER={settings.image_provider}{_console_override(settings, 'image_provider')}")
    print(f"RSS_URLS count={len(settings.rss_urls)}")
    print(f"GNEWS key set={bool(settings.gnews_api_key)}")
    print(f"DEEPSEEK key set={bool(settings.deepseek_api_key)}")
    print(f"GIGACHAT key set={bool(settings.gigachat_api_key)}")
    print(f"YANDEX_ART key set={bool(settings.yandex_art_api_key)} folder set={bool(settings.yandex_art_folder_id)}")
    if not settings.rss_urls:
        _fail(".env RSS_URLS", "list is empty after Settings parse")
        failures += 1
    else:
        _ok(".env RSS_URLS", f"{len(settings.rss_urls)} feeds loaded")

    print("\n=== RSS feeds ===")
    client = SourceClient(settings)
    for url in settings.rss_urls:
        try:
            status, _, payload = _fetch(url, timeout=15)
            root = ET.fromstring(payload)
            items = [
                item
                for item in client._parse_rss_like(root, url)
                if not _looks_like_feed_url(item.url)
            ]
            sample = items[0].url if items else "-"
            _ok(url, f"HTTP {status}, articles={len(items)}, sample={sample}")
        except HTTPError as exc:
            _fail(url, f"HTTP {exc.code} {exc.reason}")
            failures += 1
        except Exception as exc:
            _fail(url, f"{type(exc).__name__}: {exc}")
            failures += 1

    print("\n=== GNews ===")
    if not settings.gnews_api_key:
        _skip("gnews", "GNEWS_API_KEY is empty")
    else:
        try:
            items = client.fetch_gnews(settings.gnews_api_key, query=settings.gnews_query)
            if items:
                _ok("gnews", f"articles={len(items)}, sample={items[0].url}")
            else:
                _fail("gnews", "request completed but returned 0 articles")
                failures += 1
        except Exception as exc:
            _fail("gnews", f"{type(exc).__name__}: {exc}")
            failures += 1

    print("\n=== DeepSeek ===")
    if not settings.deepseek_api_key:
        _skip("deepseek", "DEEPSEEK_API_KEY is empty")
    else:
        payload = json.dumps(
            {
                "model": settings.deepseek_model,
                "messages": [{"role": "user", "content": "Return exactly: OK-DEEPSEEK"}],
                "temperature": 0,
            }
        ).encode("utf-8")
        try:
            status, _, body = _fetch(
                settings.deepseek_base_url,
                headers={
                    "Authorization": f"Bearer {settings.deepseek_api_key}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                data=payload,
                timeout=40,
            )
            text = (
                json.loads(body.decode("utf-8"))
                .get("choices", [{}])[0]
                .get("message", {})
                .get("content", "")
            )
            _ok("deepseek", f"HTTP {status}, reply={text[:80]!r}")
        except HTTPError as exc:
            err = exc.read().decode("utf-8", errors="replace")[:200]
            _fail("deepseek", f"HTTP {exc.code}: {err}")
            failures += 1
        except Exception as exc:
            _fail("deepseek", f"{type(exc).__name__}: {exc}")
            failures += 1

    print("\n=== GigaChat OAuth ===")
    if not settings.gigachat_api_key:
        _skip("gigachat", "GIGACHAT_API_KEY is empty")
    else:
        try:
            status, _, body = _fetch(
                settings.gigachat_oauth_url,
                headers={
                    "Authorization": f"Basic {settings.gigachat_api_key}",
                    "RqUID": "00000000-0000-0000-0000-000000000001",
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "application/json",
                },
                data=f"scope={settings.gigachat_scope}".encode("utf-8"),
                timeout=20,
                insecure=True,
            )
            token = json.loads(body.decode("utf-8")).get("access_token")
            _ok("gigachat-oauth", f"HTTP {status}, access_token={'yes' if token else 'no'}")
        except HTTPError as exc:
            err = exc.read().decode("utf-8", errors="replace")[:200]
            _fail("gigachat-oauth", f"HTTP {exc.code}: {err}")
            failures += 1
        except Exception as exc:
            _fail("gigachat-oauth", f"{type(exc).__name__}: {exc}")
            failures += 1

    print("\n=== Image generation (Yandex AI Studio) ===")
    if not settings.yandex_art_api_key or not settings.yandex_art_folder_id:
        _skip("yandexart", "API key or folder id is empty")
    elif settings.yandex_art_api_mode == "legacy_async":
        # The contract Yandex switches off on 2026-09-07. Kept so that the
        # rollback can be verified too; delete with the runtime code path.
        payload = json.dumps(
            {
                "modelUri": f"art://{settings.yandex_art_folder_id}/{settings.yandex_art_legacy_model}",
                "generationOptions": {"mimeType": "image/png"},
                "messages": [{"weight": 1, "text": "simple abstract blue circle, no text"}],
            }
        ).encode("utf-8")
        try:
            status, _, body = _fetch(
                settings.yandex_art_base_url,
                headers={
                    "Authorization": f"Api-Key {settings.yandex_art_api_key}",
                    "x-folder-id": settings.yandex_art_folder_id,
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                data=payload,
                timeout=30,
            )
            data = json.loads(body.decode("utf-8"))
            op_id = data.get("id") or data.get("operationId")
            _ok("yandexart-legacy", f"HTTP {status}, operation={op_id or 'inline-result'}")
        except HTTPError as exc:
            err = exc.read().decode("utf-8", errors="replace")[:300]
            _fail("yandexart-legacy", f"HTTP {exc.code}: {err}")
            failures += 1
        except Exception as exc:
            _fail("yandexart-legacy", f"{type(exc).__name__}: {exc}")
            failures += 1
    else:
        # The point of this branch is to prove the exact request the service
        # sends, so the body and the headers come from the runtime helpers
        # instead of being spelled out a second time here.
        request_headers = build_images_headers(settings)
        request_headers.update({"Content-Type": "application/json", "Accept": "application/json"})
        payload = json.dumps(
            build_images_payload(settings, "simple abstract blue circle, no text")
        ).encode("utf-8")
        try:
            status, _, body = _fetch(
                settings.yandex_art_images_url,
                headers=request_headers,
                data=payload,
                timeout=settings.yandex_art_request_timeout_seconds,
            )
            data = json.loads(body.decode("utf-8"))
            entries = data.get("data") or []
            first = entries[0] if isinstance(entries, list) and entries else {}
            if isinstance(first, dict) and first.get("b64_json"):
                detail = f"b64_json, {len(first['b64_json'])} chars"
            elif isinstance(first, dict) and first.get("url"):
                detail = f"url {first['url'][:60]}"
            else:
                detail = f"unexpected shape: {json.dumps(data)[:200]}"
            _ok("yandexart", f"HTTP {status}, model={settings.yandex_art_model}, image={detail}")
        except HTTPError as exc:
            err = exc.read().decode("utf-8", errors="replace")[:300]
            # A 404 here means the endpoint path is wrong -- correct
            # YANDEX_ART_IMAGES_URL in .env. A 400 names the offending field.
            _fail("yandexart", f"HTTP {exc.code} at {settings.yandex_art_images_url}: {err}")
            failures += 1
        except Exception as exc:
            _fail("yandexart", f"{type(exc).__name__}: {exc}")
            failures += 1

    print("\n=== Local app :8000 ===")
    try:
        status, _, _ = _fetch("http://127.0.0.1:8000/", timeout=3)
        _ok("uvicorn", f"HTTP {status}")
    except Exception as exc:
        _fail("uvicorn", f"not running on 127.0.0.1:8000 ({type(exc).__name__}: {exc})")
        failures += 1

    print(f"\nDone. failures={failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
