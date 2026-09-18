from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.api.serializers import digest_window_bounds
from app.calendar_logic import week_key_for_date
from app.content_generation import (
    WEEKLY_DIGEST_HEADER,
    WEEKLY_DIGEST_HEADER_EN,
    digest_headline,
)
from app.models import RawNewsItem
from app.moderation_api import build_app
from app.service import AINewsService

INDEX_HTML = Path(__file__).resolve().parents[1] / "app" / "static" / "index.html"


def test_digest_headline_reads_the_line_after_the_marker() -> None:
    body = f"{WEEKLY_DIGEST_HEADER}\n\n**Неделя больших моделей**\n\nВводный абзац недели."

    assert digest_headline(body) == f"{WEEKLY_DIGEST_HEADER} Неделя больших моделей"


def test_digest_headline_handles_a_marker_written_inline() -> None:
    body = f"{WEEKLY_DIGEST_HEADER_EN} The week of open weights\n\nOpening paragraph."

    assert digest_headline(body, "en") == f"{WEEKLY_DIGEST_HEADER_EN} The week of open weights"


def test_digest_headline_falls_back_when_the_body_carries_no_headline() -> None:
    assert digest_headline(None) == "Недельный дайджест"
    assert digest_headline(f"{WEEKLY_DIGEST_HEADER}\n\n", "en") == "Weekly digest"


def test_digest_headline_never_carries_the_week_it_covers() -> None:
    """The week belongs to the subtitle, so it must not leak into the title."""
    body = f"{WEEKLY_DIGEST_HEADER} Агенты выходят в продакшн\n\nВводный абзац."

    assert "2026" not in digest_headline(body)
    assert digest_headline(body).startswith(WEEKLY_DIGEST_HEADER)


def test_digest_window_bounds_cover_monday_to_sunday() -> None:
    assert digest_window_bounds("2026-08-30") == ("2026-08-24", "2026-08-30")
    # A key that is not a Sunday, or not a date at all, must not break a card.
    assert digest_window_bounds("2026-08-27") == (None, None)
    assert digest_window_bounds("not-a-date") == (None, None)


def publish_for_date(
    service: AINewsService,
    items: list[RawNewsItem],
    post_date: str,
    request_suffix: str,
) -> None:
    dated_items = [
        replace(item, published_at=datetime.fromisoformat(f"{post_date}T12:00:00"))
        for item in items
    ]
    draft = service.ingest_and_prepare(dated_items, scheduled_post_date=post_date)
    service.moderate(
        draft_id=draft.draft_id,
        request_id=f"title-{request_suffix}-approve",
        action="approve",
        actor="moderator",
    )
    assert service.publish_if_approved(draft.draft_id, post_date) == "published"


def build_public_digest(service: AINewsService, settings) -> tuple[str, list[str]]:
    current_sunday = week_key_for_date(datetime.now(tz=ZoneInfo(settings.timezone)).date())
    sunday = current_sunday - timedelta(days=21)
    window = [(sunday - timedelta(days=6 - offset)).isoformat() for offset in range(5)]
    week_key = sunday.isoformat()
    publish_for_date(service, service_items(service), window[0], "mon")
    service.build_weekly_digest(week_key, window)
    service.moderate_weekly_digest(
        week_key,
        request_id="title-digest-approve",
        action="approve",
        actor="moderator",
    )
    service.publish_weekly_digest(
        week_key,
        request_id="title-digest-publish",
        actor="moderator",
    )
    return week_key, window


def service_items(service: AINewsService) -> list[RawNewsItem]:
    now = datetime.now(tz=ZoneInfo(service.settings.timezone)).replace(tzinfo=None)
    return [
        RawNewsItem(
            source_name="rss",
            title=f"AI update RU {idx}",
            url=f"https://example.ru/news/{idx}",
            language="ru",
            published_at=now,
        )
        for idx in range(1, 9)
    ]


def test_public_digest_carries_a_headline_title_and_the_week_it_covers(
    service: AINewsService,
    settings,
) -> None:
    week_key, window = build_public_digest(service, settings)
    client = TestClient(build_app(settings=settings, service=service))

    digest = client.get(f"/api/public/digest/{week_key}").json()["item"]

    body_ru = digest["body_ru"]
    assert digest["title_ru"] == digest_headline(body_ru)
    assert digest["title_ru"] == digest["title"]
    # The old synthetic title spelled the week out; it now lives in the subtitle.
    assert week_key not in digest["title_ru"]
    assert digest["title_ru"].startswith(WEEKLY_DIGEST_HEADER)
    assert digest["window_start"] == window[0]
    assert digest["window_end"] == week_key


def test_week_page_digest_exposes_the_same_title_and_window(
    service: AINewsService,
    settings,
) -> None:
    week_key, window = build_public_digest(service, settings)
    client = TestClient(build_app(settings=settings, service=service))

    digest = client.get(f"/api/public/weeks/{week_key}").json()["digest"]

    assert digest["title_ru"] == digest_headline(digest["body_ru"])
    assert (digest["window_start"], digest["window_end"]) == (window[0], week_key)


def test_moderation_digest_titles_come_from_the_body(
    service: AINewsService,
    settings,
) -> None:
    week_key, _ = build_public_digest(service, settings)
    client = TestClient(build_app(settings=settings, service=service))
    client.post("/api/auth/login", json={"login": "moderator", "password": "test-token"})

    items = client.get(
        "/api/moderation/digests",
        headers={"X-Moderator-Token": settings.moderator_token},
    ).json()["items"]

    entry = next(item for item in items if item["week_key"] == week_key)
    assert entry["title_ru"] == digest_headline(entry["body_ru"])
    assert week_key not in entry["title_ru"]


def test_unbuilt_moderation_digest_falls_back_to_a_neutral_title(
    service: AINewsService,
    settings,
    sample_raw_items,
) -> None:
    current_sunday = week_key_for_date(datetime.now(tz=ZoneInfo(settings.timezone)).date())
    sunday = current_sunday - timedelta(days=28)
    monday = (sunday - timedelta(days=6)).isoformat()
    publish_for_date(service, sample_raw_items, monday, "unbuilt")
    client = TestClient(build_app(settings=settings, service=service))

    items = client.get(
        "/api/moderation/digests",
        headers={"X-Moderator-Token": settings.moderator_token},
    ).json()["items"]

    entry = next(item for item in items if item["week_key"] == sunday.isoformat())
    assert entry["body_ru"] is None
    assert entry["title_ru"] == "Недельный дайджест"
    assert entry["title_en"] is None


def test_digest_card_shows_the_headline_and_moves_the_week_into_the_subtitle() -> None:
    html = INDEX_HTML.read_text(encoding="utf-8")
    start = html.index("function createArchiveItem(")
    body = html[start:html.index("function weekArchiveEntries(", start)]

    # The title is the digest headline the API derives from the body.
    assert 'localizedTitle(item, isDigest ? "digest.defaultTitle" : "desk.defaultTitle")' in body
    # The subtitle keeps the label, then the covered week, then the publish stamp.
    assert 'const digestWeek = isDigest ? digestWeekLabel(item) : "";' in body
    assert '`${t("digest.label")}${digestWeek} · ${formatPublishStamp(item.published_at)}' in body
    # The body no longer repeats the headline that is now the card title.
    assert "isDigest ? DIGEST_LEAD_LINES : POST_LEAD_LINES" in body

    assert '"digest.weekSubtitle": "за неделю {range}"' in html
    assert '"digest.weekSubtitle": "for the week of {range}"' in html
    week_label = html[html.index("function digestWeekLabel("):]
    week_label = week_label[: week_label.index("function formatPublishStamp(")]
    assert "formatWeekRange(start, end)" in week_label
    assert 'if (!start || !end) return "";' in week_label
