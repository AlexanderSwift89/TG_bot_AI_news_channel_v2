"""GigaChat OAuth must surface transport errors and retry TLS to Sber hosts."""

from __future__ import annotations

import json
from urllib.error import URLError

from app.config import Settings
from app.content_generation import ContentGenerator


def _generator() -> ContentGenerator:
    # No "." and no ":" so the key is exchanged via OAuth, not used as a JWT.
    return ContentGenerator(
        settings=Settings(
            sqlite_path=":memory:",
            gigachat_api_key="not-a-jwt-basic-blob",
            content_provider="gigachat",
        )
    )


def test_gigachat_oauth_records_a_swallowed_transport_error(monkeypatch) -> None:
    generator = _generator()

    def boom(*_args, **_kwargs):
        raise URLError("CERTIFICATE_VERIFY_FAILED")

    monkeypatch.setattr("app.content_generation.post_bytes", boom)

    assert generator._gigachat_access_token() is None
    assert generator._last_request_error
    assert "URLError" in generator._last_request_error


def test_gigachat_oauth_opts_into_the_tls_retry(monkeypatch) -> None:
    generator = _generator()
    captured: dict[str, object] = {}

    def fake_post_bytes(url, data, headers=None, timeout=20, allow_insecure_retry=False):
        captured["url"] = url
        captured["insecure"] = allow_insecure_retry
        return json.dumps({"access_token": "tok", "expires_at": 9_999_999_999_000}).encode()

    monkeypatch.setattr("app.content_generation.post_bytes", fake_post_bytes)

    assert generator._gigachat_access_token() == "tok"
    assert captured["insecure"] is True
    assert captured["url"] == generator.settings.gigachat_oauth_url


def test_gigachat_oauth_names_a_json_body_without_a_token(monkeypatch) -> None:
    generator = _generator()
    monkeypatch.setattr(
        "app.content_generation.post_bytes",
        lambda *args, **kwargs: json.dumps({"error": "denied"}).encode(),
    )

    assert generator._gigachat_access_token() is None
    assert generator._last_request_error == "gigachat oauth returned no access_token"


def test_gigachat_chat_opts_into_the_tls_retry(monkeypatch) -> None:
    generator = _generator()
    captured: dict[str, object] = {}
    monkeypatch.setattr(generator, "_gigachat_access_token", lambda: "tok")

    def fake_post_json(url, payload, headers=None, timeout=20, allow_insecure_retry=False):
        captured["url"] = url
        captured["insecure"] = allow_insecure_retry
        captured["authorization"] = (headers or {}).get("Authorization")
        return {"choices": [{"message": {"content": "ok"}}]}

    monkeypatch.setattr("app.content_generation.post_json", fake_post_json)

    assert generator._complete_text("gigachat", "sys", "user") == "ok"
    assert captured["insecure"] is True
    assert captured["url"] == generator.settings.gigachat_base_url
    assert captured["authorization"] == "Bearer tok"


def test_the_default_addresses_are_the_unified_api_and_sber_oauth() -> None:
    # The code defaults, not an environment: since 2026-07-17 chat and models
    # live on api.giga.chat, and the token still comes from ngw (step DS-0.10).
    fields = Settings.model_fields
    assert fields["gigachat_base_url"].default == "https://api.giga.chat/v1/chat/completions"
    assert fields["gigachat_models_url"].default == "https://api.giga.chat/v1/models"
    assert fields["gigachat_oauth_url"].default == "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"


def test_deepseek_chat_stays_fail_closed_on_tls(monkeypatch) -> None:
    generator = ContentGenerator(
        settings=Settings(
            sqlite_path=":memory:",
            deepseek_api_key="sk-test",
            content_provider="deepseek",
        )
    )
    captured: dict[str, object] = {}

    def fake_post_json(url, payload, headers=None, timeout=20, allow_insecure_retry=False):
        captured["insecure"] = allow_insecure_retry
        return {"choices": [{"message": {"content": "ok"}}]}

    monkeypatch.setattr("app.content_generation.post_json", fake_post_json)

    assert generator._complete_text("deepseek", "sys", "user") == "ok"
    assert captured["insecure"] is False
