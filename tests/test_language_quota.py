"""The RU/EN quota: that it holds, and that the moderator owns it.

The first half is an audit of the selector itself -- the quota is the service's promise
about what a post is made of, and it was previously asserted only in passing. The second
half covers the setting the moderator changes in the console.
"""
from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.dedup import (
    MAX_RU_PERCENT,
    MIN_RU_PERCENT,
    normalize_ru_percent,
    ru_percent_from_ratio,
    select_items_with_ratio,
)
from app.ingestion import normalize_items
from app.models import RawNewsItem
from app.moderation_api import build_app
from app.service import LANGUAGE_QUOTA_SETTING_KEY, AINewsService
from tests import _frontend as fe

AUTH = {"X-Moderator-Token": "test-token"}


def _service(settings: Settings, path: str = ":memory:") -> AINewsService:
    return AINewsService(
        settings=settings, db=Database(path), generator=ContentGenerator(settings=settings)
    )


def _client(service: AINewsService) -> TestClient:
    return TestClient(build_app(service.settings, service))


def _raw(title: str, language: str, index: int) -> RawNewsItem:
    return RawNewsItem(
        source_name="rss",
        title=title,
        url=f"https://example.com/{language}/{index}",
        language=language,
        published_at=datetime.now(UTC).replace(tzinfo=None),
    )


def _pool(ru: int, en: int) -> list:
    items = [_raw(f"Нейросети, LLM и agent в работе {i}", "ru", i) for i in range(ru)]
    items += [_raw(f"LLM agent and prompt tooling {i}", "en", i) for i in range(en)]
    return normalize_items(items)


def _split(items) -> tuple[int, int]:
    return (
        sum(1 for item in items if item.language == "ru"),
        sum(1 for item in items if item.language == "en"),
    )


# --- The quota holds --------------------------------------------------------


def test_a_full_pool_is_split_exactly_by_the_quota() -> None:
    selected, reason = select_items_with_ratio(
        _pool(ru=20, en=20), items_per_post=10, ru_ratio=0.7)

    assert _split(selected) == (7, 3)
    assert reason is None


@pytest.mark.parametrize(
    "ru_ratio, expected",
    [(0.7, (7, 3)), (0.5, (5, 5)), (0.9, (9, 1)), (0.2, (2, 8)), (0.99, (10, 0))],
)
def test_the_split_follows_whatever_ratio_is_given(ru_ratio: float, expected) -> None:
    selected, reason = select_items_with_ratio(
        _pool(ru=20, en=20), items_per_post=10, ru_ratio=ru_ratio)

    assert _split(selected) == expected
    assert reason is None


def test_a_short_language_is_filled_from_the_other_one_and_reported() -> None:
    """A post of ten is still a post of ten; the moderator is told why it is skewed."""
    selected, reason = select_items_with_ratio(
        _pool(ru=20, en=1), items_per_post=10, ru_ratio=0.7)

    assert _split(selected) == (9, 1)
    assert len(selected) == 10
    assert reason is not None
    assert "requested ru=7, en=3" in reason
    assert "available ru=20, en=1" in reason


def test_a_pool_smaller_than_the_post_yields_what_there_is() -> None:
    selected, _ = select_items_with_ratio(
        _pool(ru=2, en=1), items_per_post=10, ru_ratio=0.7)

    assert len(selected) == 3


def test_the_quota_never_repeats_an_item() -> None:
    """Padding must not re-use material already picked for the other language."""
    selected, _ = select_items_with_ratio(
        _pool(ru=20, en=1), items_per_post=10, ru_ratio=0.7)

    urls = [item.canonical_url for item in selected]
    assert len(urls) == len(set(urls))


def test_the_quota_reaches_a_generated_post(settings: Settings) -> None:
    """End to end: the split promised by the setting is the split of the sources."""
    service = _service(settings)

    draft = service.ingest_and_prepare(
        [_raw(f"Нейросети, LLM и agent {i}", "ru", i) for i in range(15)]
        + [_raw(f"LLM agent prompt work {i}", "en", i) for i in range(15)],
        scheduled_post_date="2026-01-05",
        topic="llm_and_agents",
    )

    languages = [link.get("language") for link in draft.source_links]
    assert (languages.count("ru"), languages.count("en")) == (7, 3)
    assert draft.metadata.get("quota_fallback_reason", "") == ""


def test_a_changed_quota_changes_the_next_post(settings: Settings) -> None:
    service = _service(settings)
    service.update_language_quota(30)

    draft = service.ingest_and_prepare(
        [_raw(f"Нейросети, LLM и agent {i}", "ru", i) for i in range(15)]
        + [_raw(f"LLM agent prompt work {i}", "en", i) for i in range(15)],
        scheduled_post_date="2026-01-05",
        topic="llm_and_agents",
    )

    languages = [link.get("language") for link in draft.source_links]
    assert (languages.count("ru"), languages.count("en")) == (3, 7)


# --- The rule ---------------------------------------------------------------


@pytest.mark.parametrize("value", [1, 50, 99, "70"])
def test_a_valid_percent_is_accepted(value) -> None:
    assert normalize_ru_percent(value) == int(value)


@pytest.mark.parametrize("value", [0, 100, -5, 101])
def test_a_percent_outside_the_band_is_refused(value: int) -> None:
    with pytest.raises(ValueError, match="between 1 and 99"):
        normalize_ru_percent(value)


@pytest.mark.parametrize("value", ["", "abc", None])
def test_a_value_that_is_not_a_number_is_refused(value) -> None:
    with pytest.raises(ValueError, match="whole percent"):
        normalize_ru_percent(value)


def test_the_band_matches_the_configuration_bounds() -> None:
    """`.env` keeps both ratios strictly inside 0..1, so neither language can vanish."""
    with pytest.raises(ValueError):
        Settings(sqlite_path=":memory:", moderator_token="test-token", ru_ratio=1.0)
    assert (MIN_RU_PERCENT, MAX_RU_PERCENT) == (1, 99)


def test_a_configured_ratio_is_reported_as_its_percent() -> None:
    assert ru_percent_from_ratio(0.7) == 70
    assert ru_percent_from_ratio(0.675) == 68


# --- The setting ------------------------------------------------------------


def test_without_a_saved_quota_the_configuration_is_in_effect(settings: Settings) -> None:
    service = _service(settings)

    assert service.ru_ratio == settings.ru_ratio
    assert service.language_quota()["is_custom"] is False


def test_a_saved_quota_replaces_the_configured_one(settings: Settings) -> None:
    service = _service(settings)

    result = service.update_language_quota(40, actor="moderator_web_user")

    assert (service.ru_ratio, service.en_ratio) == (0.4, 0.6)
    assert result["ru_percent"] == 40
    assert result["en_percent"] == 60
    assert result["is_custom"] is True
    assert result["updated_by"] == "moderator_web_user"


def test_the_two_shares_always_sum_to_one_hundred(settings: Settings) -> None:
    """Only the Russian half is stored, so the pair cannot drift apart."""
    service = _service(settings)

    for percent in (1, 33, 50, 67, 99):
        payload = service.update_language_quota(percent)
        assert payload["ru_percent"] + payload["en_percent"] == 100
        assert round(service.ru_ratio + service.en_ratio, 9) == 1.0


def test_the_saved_quota_survives_a_restart(settings: Settings, tmp_path) -> None:
    db_path = str(tmp_path / "service.sqlite3")
    _service(settings, db_path).update_language_quota(25)

    assert _service(settings, db_path).ru_ratio == 0.25


def test_an_unreadable_stored_quota_falls_back_instead_of_stopping_the_service(
    settings: Settings,
) -> None:
    service = _service(settings)
    service.db.write_runtime_setting(LANGUAGE_QUOTA_SETTING_KEY, "not-a-number")

    service.editorial._apply_stored_language_quota()

    assert service.ru_ratio == settings.ru_ratio


def test_resetting_returns_to_the_configuration(settings: Settings) -> None:
    service = _service(settings)
    service.update_language_quota(40)

    result = service.reset_language_quota()

    assert service.ru_ratio == settings.ru_ratio
    assert result["is_custom"] is False
    assert result["updated_at"] is None


def test_the_quota_reports_the_item_split_it_will_produce(settings: Settings) -> None:
    """The console promises a split, so it must be the selector's own arithmetic."""
    service = _service(settings)
    service.update_language_quota(60)

    payload = service.language_quota()

    assert payload["items_per_post"] == settings.items_per_post
    assert payload["target_ru_items"] == 6
    assert payload["target_en_items"] == 4
    selected, _ = select_items_with_ratio(
        _pool(ru=20, en=20),
        items_per_post=settings.items_per_post,
        ru_ratio=service.ru_ratio,
    )
    assert _split(selected) == (payload["target_ru_items"], payload["target_en_items"])


# --- What the moderator sees ------------------------------------------------


def test_the_day_summary_names_the_quota_in_force(settings: Settings) -> None:
    """It was hard-coded to 70/30 and lied on any other setting."""
    service = _service(settings)
    client = _client(service)
    service.update_language_quota(40)
    service.ingest_and_prepare(
        [_raw(f"Нейросети, LLM и agent {i}", "ru", i) for i in range(15)]
        + [_raw(f"LLM agent prompt {i}", "en", i) for i in range(15)],
        scheduled_post_date="2026-01-05",
        topic="llm_and_agents",
    )

    status = client.get("/api/pipeline/status/latest", headers=AUTH).json()
    quota = status["summary"]["quota"]

    assert "RU 40% / EN 60%" in quota
    assert "70%" not in quota


def test_the_day_summary_explains_a_fallback(settings: Settings) -> None:
    service = _service(settings)
    client = _client(service)
    service.ingest_and_prepare(
        [_raw(f"Нейросети, LLM и agent {i}", "ru", i) for i in range(15)]
        + [_raw("LLM agent prompt tooling", "en", 0)],
        scheduled_post_date="2026-01-05",
        topic="llm_and_agents",
    )

    status = client.get("/api/pipeline/status/latest", headers=AUTH).json()
    quota = status["summary"]["quota"]

    assert "(fallback)" in quota
    assert "available ru=" in quota, "the moderator is told what was actually there"


def test_the_day_summary_keeps_the_quota_the_material_was_built_under(
    settings: Settings,
) -> None:
    """A later change must not relabel finished material with a split it never had."""
    service = _service(settings)
    client = _client(service)
    service.update_language_quota(40)
    service.ingest_and_prepare(
        [_raw(f"Нейросети, LLM и agent {i}", "ru", i) for i in range(15)]
        + [_raw(f"LLM agent prompt {i}", "en", i) for i in range(15)],
        scheduled_post_date="2026-01-05",
        topic="llm_and_agents",
    )

    service.update_language_quota(90)
    status = client.get("/api/pipeline/status/latest", headers=AUTH).json()

    assert "RU 40% / EN 60%" in status["summary"]["quota"], "the snapshot wins"


# --- HTTP surface -----------------------------------------------------------


def test_the_endpoints_require_a_moderator(settings: Settings) -> None:
    client = _client(_service(settings))

    assert client.get("/api/moderation/quota").status_code == 401
    assert client.post("/api/moderation/quota", json={"ru_percent": 50}).status_code == 401
    assert client.post("/api/moderation/quota/reset").status_code == 401


def test_saving_over_http_returns_the_stored_quota(settings: Settings) -> None:
    client = _client(_service(settings))

    response = client.post("/api/moderation/quota", json={"ru_percent": 55}, headers=AUTH)

    assert response.status_code == 200
    assert response.json()["ru_percent"] == 55
    assert client.get("/api/moderation/quota", headers=AUTH).json()["en_percent"] == 45


@pytest.mark.parametrize("value", [0, 100, -1, 150])
def test_a_percent_outside_the_band_is_refused_with_422(
    settings: Settings, value: int
) -> None:
    service = _service(settings)
    client = _client(service)

    response = client.post(
        "/api/moderation/quota", json={"ru_percent": value}, headers=AUTH
    )

    assert response.status_code == 422
    assert service.ru_ratio == settings.ru_ratio, "the working quota is untouched"


def test_resetting_over_http_restores_the_configuration(settings: Settings) -> None:
    client = _client(_service(settings))
    client.post("/api/moderation/quota", json={"ru_percent": 55}, headers=AUTH)

    payload = client.post("/api/moderation/quota/reset", headers=AUTH).json()

    assert payload["ru_percent"] == ru_percent_from_ratio(settings.ru_ratio)
    assert payload["is_custom"] is False


# --- Console ----------------------------------------------------------------

QUOTA_I18N_KEYS = (
    "quota.title",
    "quota.field",
    "quota.save",
    "quota.reset",
    "quota.loading",
    "quota.hintEnv",
    "quota.hintCustom",
    "quota.saved",
    "quota.saveFailed",
    "quota.resetDone",
    "quota.invalid",
    "quota.authRequired",
    "quota.loadFailed",
)


def _index_html() -> str:
    return fe.document()


@pytest.mark.parametrize("language", ["ru", "en"])
def test_every_quota_label_is_translated(language: str) -> None:
    html = _index_html()
    start = html.index(f"{language}: {{", html.index("const I18N"))
    block = html[start : html.index("\n      },", start)]

    missing = [key for key in QUOTA_I18N_KEYS if f'"{key}"' not in block]

    assert not missing, f"{language} is missing: {missing}"


def test_the_console_offers_a_quota_field() -> None:
    html = _index_html()

    assert 'id="quotaInput"' in html
    assert 'id="saveQuotaBtn"' in html
    assert 'id="resetQuotaBtn"' in html
    assert f'min="{MIN_RU_PERCENT}" max="{MAX_RU_PERCENT}"' in html


def test_the_console_band_matches_the_server_band() -> None:
    html = _index_html()

    assert f"const MIN_RU_PERCENT = {MIN_RU_PERCENT};" in html
    assert f"const MAX_RU_PERCENT = {MAX_RU_PERCENT};" in html


def test_the_console_talks_to_the_quota_endpoints() -> None:
    html = _index_html()

    assert '"/api/moderation/quota"' in html
    assert '"/api/moderation/quota/reset"' in html
    newline = "\n"
    block = (
        f"      await loadPublishTime();{newline}"
        f"      await loadLanguageQuota();{newline}"
    )
    # Reloaded on every authentication transition: first paint and signing in
    # share `reloadOwnedViews`, signing out has its own list.
    assert html.count(block) == 2
    handler = html[html.index('authForm.addEventListener("submit"') :]
    assert "await reloadOwnedViews();" in handler[: handler.index("accessRequestBtn.addEventListener(")]
