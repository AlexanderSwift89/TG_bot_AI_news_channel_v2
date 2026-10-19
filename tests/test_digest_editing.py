"""Moderator corrections to the Sunday digest, the counterpart of draft editing."""

from __future__ import annotations

import base64
import json
from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.models import RawNewsItem
from app.moderation_api import build_app
from app.service import (
    IMAGE_GUIDANCE_METADATA_KEY,
    IMAGE_OWNER_DIGEST,
    IMAGE_PROMPT_METADATA_KEY,
    TEXT_GUIDANCE_METADATA_KEY,
    AINewsService,
)

WEEK_KEY = "2026-08-09"
WEEKDAYS = ["2026-08-03", "2026-08-04", "2026-08-05"]

EDITED_BODY = (
    "Недельный дайджест: рынок агентов переходит к оплате за результат\n\n"
    "Отредактированный модератором обзор недели.\n\n"
    "Что уже видно на практике:\n\n"
    "Второй блок, написанный человеком.\n\n"
    "Что это значит для индустрии:\n\n"
    "Финальный вывод редакции."
)


def publish_week(service: AINewsService, items: list[RawNewsItem], dates: list[str]) -> None:
    for index, post_date in enumerate(dates):
        dated = [
            replace(item, published_at=datetime.fromisoformat(f"{post_date}T12:00:00"))
            for item in items
        ]
        draft = service.ingest_and_prepare(dated, scheduled_post_date=post_date)
        service.moderate(
            draft_id=draft.draft_id,
            request_id=f"digest-edit-approve-{post_date}-{index}",
            action="approve",
            actor="moderator",
        )
        assert service.publish_if_approved(draft.draft_id, post_date) == "published"


def build_digest(service: AINewsService, items: list[RawNewsItem]) -> None:
    publish_week(service, items, WEEKDAYS)
    assert service.run_scheduler_tick(
        now=datetime(2026, 8, 9, 10, 0, tzinfo=ZoneInfo(service.settings.timezone))
    )["action"] == "digest_built"


def digest_row(service: AINewsService, week_key: str = WEEK_KEY):
    return service.db.conn.execute(
        """
        SELECT body_ru, body_en, image_url, metadata_json, state, visibility
        FROM weekly_summaries
        WHERE week_key = ?
        """,
        (week_key,),
    ).fetchone()


def metadata_of(service: AINewsService, week_key: str = WEEK_KEY) -> dict[str, str]:
    return json.loads(digest_row(service, week_key)["metadata_json"] or "{}")


def test_a_hand_written_digest_body_is_stored_exactly_as_typed(
    service: AINewsService,
    sample_raw_items,
) -> None:
    build_digest(service, sample_raw_items)
    short_body = "Недельный дайджест: короткий обзор\n\nОдин абзац, и это всё."

    result = service.edit_weekly_digest(
        week_key=WEEK_KEY,
        request_id="digest-edit-verbatim",
        actor="moderator",
        body_ru=short_body,
    )

    assert result["body_changed"] is True
    assert digest_row(service)["body_ru"] == short_body


def test_a_digest_edit_records_who_made_it_and_drops_the_stale_verdict(
    service: AINewsService,
    sample_raw_items,
) -> None:
    build_digest(service, sample_raw_items)
    service.db.conn.execute(
        "UPDATE weekly_summaries SET metadata_json = ? WHERE week_key = ?",
        (
            json.dumps(
                {
                    **metadata_of(service),
                    "editorial_review_verdict": "approve",
                    "editorial_review_ready": "true",
                }
            ),
            WEEK_KEY,
        ),
    )
    service.db.conn.commit()

    service.edit_weekly_digest(
        week_key=WEEK_KEY,
        request_id="digest-edit-provenance",
        actor="moderator:anna",
        body_ru=EDITED_BODY,
    )

    metadata = metadata_of(service)
    assert metadata["manual_edit_by"] == "moderator:anna"
    assert metadata["manual_edit_count"] == "1"
    assert metadata["manual_edit_at"]
    assert "editorial_review_verdict" not in metadata
    assert "editorial_review_ready" not in metadata


def test_an_untouched_digest_field_is_not_an_instruction_to_empty_it(
    service: AINewsService,
    sample_raw_items,
) -> None:
    build_digest(service, sample_raw_items)
    before = digest_row(service)

    service.edit_weekly_digest(
        week_key=WEEK_KEY,
        request_id="digest-edit-noop",
        actor="moderator",
        body_ru="",
        body_en=None,
        text_guidance="сделать обзор суше",
    )

    after = digest_row(service)
    assert after["body_ru"] == before["body_ru"]
    assert after["body_en"] == before["body_en"]
    assert metadata_of(service)[TEXT_GUIDANCE_METADATA_KEY] == "сделать обзор суше"


def test_a_digest_recommendation_is_withdrawn_by_an_empty_string(
    service: AINewsService,
    sample_raw_items,
) -> None:
    build_digest(service, sample_raw_items)
    service.edit_weekly_digest(
        week_key=WEEK_KEY,
        request_id="digest-edit-note-set",
        actor="moderator",
        text_guidance="добавить цифры",
        image_guidance="холодная палитра",
    )
    service.edit_weekly_digest(
        week_key=WEEK_KEY,
        request_id="digest-edit-note-keep",
        actor="moderator",
        image_guidance="тёплая палитра",
    )
    metadata = metadata_of(service)
    assert metadata[TEXT_GUIDANCE_METADATA_KEY] == "добавить цифры"
    assert metadata[IMAGE_GUIDANCE_METADATA_KEY] == "тёплая палитра"

    service.edit_weekly_digest(
        week_key=WEEK_KEY,
        request_id="digest-edit-note-clear",
        actor="moderator",
        text_guidance="",
    )
    metadata = metadata_of(service)
    assert TEXT_GUIDANCE_METADATA_KEY not in metadata
    assert metadata[IMAGE_GUIDANCE_METADATA_KEY] == "тёплая палитра"


def test_the_stored_digest_recommendation_reaches_the_author_and_the_editor(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    build_digest(service, sample_raw_items)
    service.settings.editorial_review_enabled = True
    monkeypatch.setattr(service.generator, "resolve_review_provider", lambda: "deepseek")
    monkeypatch.setattr(service.generator, "resolve_content_provider", lambda: "deepseek")

    seen: list[tuple[str, str]] = []

    def fake_complete(provider, system_prompt, user_prompt, kind="llm_completion", round=0, **_):
        seen.append((kind, user_prompt))
        if kind == "moderator_revision":
            return EDITED_BODY
        if kind == "editorial_review":
            return json.dumps(
                {
                    "verdict": "approve",
                    "scores": {
                        "grounding": 5,
                        "topic_relevance": 5,
                        "structure": 5,
                        "specificity": 5,
                        "language": 5,
                    },
                    "issues": [],
                    "summary": "готово",
                }
            )
        return None

    monkeypatch.setattr(service.generator, "_complete_text", fake_complete)
    monkeypatch.setattr(service.generator, "translate_to_en", lambda *_a, **_k: "English digest")
    monkeypatch.setattr(service.generator, "translate_source_titles", lambda links, **_k: links)

    result = service.edit_weekly_digest(
        week_key=WEEK_KEY,
        request_id="digest-edit-review",
        actor="moderator",
        text_guidance="убрать оценочные формулировки",
        run_review=True,
        rounds=1,
    )

    assert result["review_error"] == ""
    kinds = [kind for kind, _ in seen]
    assert kinds[0] == "moderator_revision"
    assert "editorial_review" in kinds
    assert all("убрать оценочные формулировки" in prompt for kind, prompt in seen if not kind.endswith("fact_check"))
    assert "Отредактированный модератором" in digest_row(service)["body_ru"]


def test_a_hand_written_digest_image_prompt_replaces_the_art_director(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    build_digest(service, sample_raw_items)
    art_director_calls: list[object] = []
    monkeypatch.setattr(
        service.generator,
        "_generate_image_prompt_via_llm",
        lambda *a, **k: art_director_calls.append(k) or "model prompt",
    )
    monkeypatch.setattr(service.generator, "resolve_image_provider", lambda: "yandexart")
    sent: list[str] = []

    def fake_yandex(prompt: str) -> str:
        sent.append(prompt)
        return f"data:image/png;base64,{base64.b64encode(b'cover').decode('ascii')}"

    monkeypatch.setattr(service.generator, "_generate_image_via_yandexart", fake_yandex)

    service.edit_weekly_digest(
        week_key=WEEK_KEY,
        request_id="digest-edit-prompt",
        actor="moderator",
        image_prompt="серверная стойка крупным планом, синий свет",
        regenerate_image=True,
    )

    assert art_director_calls == []
    assert "серверная стойка крупным планом" in sent[0]
    history = service.cover_history(IMAGE_OWNER_DIGEST, WEEK_KEY)
    assert history[0]["prompt_source"] == "moderator"
    assert "серверная стойка" in history[0]["image_prompt"]


def test_a_provider_failure_never_undoes_the_moderators_digest_words(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    build_digest(service, sample_raw_items)
    monkeypatch.setattr(service.generator, "generate_image", lambda *_a, **_k: None)
    monkeypatch.setattr(service.generator, "last_image_error", "provider is down", raising=False)

    result = service.edit_weekly_digest(
        week_key=WEEK_KEY,
        request_id="digest-edit-image-fail",
        actor="moderator",
        body_ru=EDITED_BODY,
        regenerate_image=True,
    )

    assert result["image_error"]
    assert digest_row(service)["body_ru"] == EDITED_BODY


def test_an_edit_of_a_published_digest_is_visible_on_the_public_api(
    settings,
    service: AINewsService,
    sample_raw_items,
) -> None:
    build_digest(service, sample_raw_items)
    service.moderate_weekly_digest(
        week_key=WEEK_KEY,
        request_id="digest-edit-pub-approve",
        action="approve",
        actor="moderator",
    )
    service.publish_weekly_digest(WEEK_KEY, "digest-edit-pub-publish", "moderator")

    service.edit_weekly_digest(
        week_key=WEEK_KEY,
        request_id="digest-edit-published",
        actor="moderator",
        body_ru=EDITED_BODY,
    )

    client = TestClient(build_app(settings=settings, service=service))
    public = client.get(f"/api/public/digest/{WEEK_KEY}")
    assert public.status_code == 200
    assert public.json()["item"]["body_ru"] == EDITED_BODY
    assert digest_row(service)["state"] == "published"


def test_a_repeated_request_id_does_not_apply_the_digest_edit_twice(
    service: AINewsService,
    sample_raw_items,
) -> None:
    build_digest(service, sample_raw_items)
    service.edit_weekly_digest(
        week_key=WEEK_KEY,
        request_id="digest-edit-once",
        actor="moderator",
        body_ru=EDITED_BODY,
    )

    repeated = service.edit_weekly_digest(
        week_key=WEEK_KEY,
        request_id="digest-edit-once",
        actor="moderator",
        body_ru="Совсем другой текст, который не должен сохраниться.",
    )

    assert repeated["body_ru"] == EDITED_BODY
    assert digest_row(service)["body_ru"] == EDITED_BODY
    assert metadata_of(service)["manual_edit_count"] == "1"
    events = service.db.conn.execute(
        "SELECT action FROM moderation_events WHERE request_id = ?",
        ("digest-edit-once",),
    ).fetchall()
    assert [row["action"] for row in events] == ["edit"]


def test_an_oversized_digest_recommendation_is_refused(
    service: AINewsService,
    sample_raw_items,
) -> None:
    build_digest(service, sample_raw_items)

    with pytest.raises(ValueError, match="text_guidance must be at most"):
        service.edit_weekly_digest(
            week_key=WEEK_KEY,
            request_id="digest-edit-huge",
            actor="moderator",
            text_guidance="я" * 5000,
        )


def test_the_console_edits_a_digest_over_http(settings,
    service: AINewsService,
    sample_raw_items,
    signed_client,
) -> None:
    build_digest(service, sample_raw_items)
    client = signed_client(build_app(settings=settings, service=service), service)
    headers = {"X-Moderator-Token": settings.moderator_token}
    path = f"/api/moderation/digests/{WEEK_KEY}/edit"

    # Anonymous is refused; the operations token is too (registry N-12, tier 2): editing is a person's act.
    assert TestClient(client.app).post(path, json={}).status_code == 401
    assert TestClient(client.app).post(path, json={}, headers={"X-Moderator-Token": settings.moderator_token}).status_code == 403

    response = client.post(
        path,
        headers=headers,
        json={
            "request_id": "http-digest-edit-1",
            "body_ru": EDITED_BODY,
            "text_guidance": "больше конкретики",
            "image_prompt": "минималистичная иллюстрация",
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["action"] == "edit"
    assert payload["ok"] is True
    assert payload["body_changed"] is True
    assert payload["text_guidance"] == "больше конкретики"
    assert payload["image_prompt"] == "минималистичная иллюстрация"
    assert payload["item"]["text_guidance"] == "больше конкретики"
    assert payload["item"]["image_prompt_override"] == "минималистичная иллюстрация"
    assert "edit" in payload["item"]["allowed_actions"]
    assert payload["item"]["manual_edit_count"] == "1"


def test_editing_an_unknown_digest_is_a_404(settings,
    service: AINewsService,
    signed_client,
) -> None:
    client = signed_client(build_app(settings=settings, service=service), service)
    response = client.post(
        "/api/moderation/digests/2026-08-16/edit",
        headers={"X-Moderator-Token": settings.moderator_token},
        json={"body_ru": "текст"},
    )
    assert response.status_code == 404


def test_stored_digest_instructions_steer_the_ordinary_buttons_too(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    build_digest(service, sample_raw_items)
    service.settings.editorial_review_enabled = True
    monkeypatch.setattr(service.generator, "resolve_review_provider", lambda: "deepseek")
    monkeypatch.setattr(service.generator, "resolve_content_provider", lambda: "deepseek")
    monkeypatch.setattr(service.generator, "resolve_image_provider", lambda: "yandexart")
    monkeypatch.setattr(service.generator, "translate_to_en", lambda *_a, **_k: "English")
    monkeypatch.setattr(
        service.generator, "translate_source_titles", lambda links, **_k: links
    )
    seen: list[tuple[str, str]] = []

    def fake_complete(provider, system_prompt, user_prompt, kind="llm_completion", round=0, **_):
        seen.append((kind, user_prompt))
        if kind == "editorial_review":
            return json.dumps(
                {
                    "verdict": "approve",
                    "scores": {
                        "grounding": 5,
                        "topic_relevance": 5,
                        "structure": 5,
                        "specificity": 5,
                        "language": 5,
                    },
                    "issues": [],
                    "summary": "готово",
                }
            )
        return EDITED_BODY

    monkeypatch.setattr(service.generator, "_complete_text", fake_complete)
    sent: list[str] = []
    monkeypatch.setattr(
        service.generator,
        "_generate_image_via_yandexart",
        lambda prompt: sent.append(prompt)
        or f"data:image/png;base64,{base64.b64encode(b'cover').decode('ascii')}",
    )

    service.edit_weekly_digest(
        week_key=WEEK_KEY,
        request_id="digest-standing-set",
        actor="moderator",
        text_guidance="держать нейтральный тон",
        image_prompt="строгая графика без людей",
    )

    service.review_weekly_digest_again(
        week_key=WEEK_KEY,
        request_id="digest-standing-review",
        actor="moderator",
        rounds=1,
    )
    assert seen and all("держать нейтральный тон" in prompt for kind, prompt in seen if not kind.endswith("fact_check"))
    assert seen[0][0] == "moderator_revision"

    service.regenerate_weekly_digest_image(
        week_key=WEEK_KEY, request_id="digest-standing-cover", actor="moderator"
    )
    assert "строгая графика без людей" in sent[0]
    assert not any(kind == "image_prompt" for kind, _ in seen)
    assert IMAGE_PROMPT_METADATA_KEY in metadata_of(service)
