"""Moderator corrections to a draft: the text, the recommendations, the prompt.

Everything the desk could do to a draft before this was "ask the machine again":
regenerate, regenerate the cover, run more editorial cycles. A moderator who knew
exactly what was wrong had no way to say so -- they could only spend another
round and hope. These tests pin the four ways they can now: rewriting the text,
recommending changes to it, recommending changes to the cover, and writing the
image prompt outright.
"""

from __future__ import annotations

import base64
import json

import pytest
from fastapi.testclient import TestClient

from app.moderation_api import build_app
from app.service import (
    IMAGE_GUIDANCE_METADATA_KEY,
    IMAGE_OWNER_DRAFT,
    TEXT_GUIDANCE_METADATA_KEY,
    AINewsService,
)

EDITED_BODY = (
    "Технологии: рынок ИИ-агентов переходит к оплате за результат\n\n"
    "Отредактированный модератором вводный абзац с конкретным фактом.\n\n"
    "Что уже видно на практике:\n\n"
    "Второй блок, написанный человеком, а не моделью.\n\n"
    "Что это значит для индустрии:\n\n"
    "Финальный вывод, который модератор считает правильным."
)


def draft_row(service: AINewsService, draft_id: str):
    return service.db.conn.execute(
        "SELECT body_ru, body_en, image_url, metadata_json FROM post_drafts WHERE draft_id = ?",
        (draft_id,),
    ).fetchone()


def metadata_of(service: AINewsService, draft_id: str) -> dict[str, str]:
    return json.loads(draft_row(service, draft_id)["metadata_json"] or "{}")


def test_a_hand_written_body_is_stored_exactly_as_typed(
    service: AINewsService,
    sample_raw_items,
) -> None:
    """No padding, no structure repair, no rewrite.

    `enforce_body_length()` pads a short body with a canned paragraph, which is
    the right thing to do to a model's output and the wrong thing to do to a
    human's. This body is deliberately far below `post_body_min_chars`.
    """

    draft = service.ingest_and_prepare(sample_raw_items)
    short_body = "Технологии: короткий пост\n\nОдин абзац, и это всё."

    result = service.edit_draft(
        draft_id=draft.draft_id,
        request_id="edit-verbatim",
        actor="moderator",
        body_ru=short_body,
    )

    assert result["body_changed"] is True
    assert draft_row(service, draft.draft_id)["body_ru"] == short_body


def test_an_edit_records_who_made_it_and_drops_the_stale_verdict(
    service: AINewsService,
    sample_raw_items,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    service.db.conn.execute(
        "UPDATE post_drafts SET metadata_json = ? WHERE draft_id = ?",
        (
            json.dumps(
                {
                    "topic": "llm_and_agents",
                    "editorial_review_verdict": "approve",
                    "editorial_review_ready": "true",
                }
            ),
            draft.draft_id,
        ),
    )
    service.db.conn.commit()

    service.edit_draft(
        draft_id=draft.draft_id,
        request_id="edit-provenance",
        actor="moderator:anna",
        body_ru=EDITED_BODY,
    )

    metadata = metadata_of(service, draft.draft_id)
    assert metadata["manual_edit_by"] == "moderator:anna"
    assert metadata["manual_edit_count"] == "1"
    assert metadata["manual_edit_at"]
    # The verdict described a text that no longer exists.
    assert "editorial_review_verdict" not in metadata
    assert "editorial_review_ready" not in metadata


def test_an_untouched_field_is_not_an_instruction_to_empty_it(
    service: AINewsService,
    sample_raw_items,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    before = draft_row(service, draft.draft_id)

    service.edit_draft(
        draft_id=draft.draft_id,
        request_id="edit-noop",
        actor="moderator",
        body_ru="",
        body_en=None,
        text_guidance="сделать текст суше",
    )

    after = draft_row(service, draft.draft_id)
    assert after["body_ru"] == before["body_ru"]
    assert after["body_en"] == before["body_en"]
    assert metadata_of(service, draft.draft_id)[TEXT_GUIDANCE_METADATA_KEY] == "сделать текст суше"


def test_a_recommendation_is_withdrawn_by_an_empty_string_not_by_omission(
    service: AINewsService,
    sample_raw_items,
) -> None:
    """The one place where "" and `None` must mean different things.

    A recommendation typed once keeps steering every later review, so there has to
    be a way to take it back. Omission cannot be that way -- a form that sends
    every field on every save would then never be able to clear one.
    """

    draft = service.ingest_and_prepare(sample_raw_items)
    service.edit_draft(
        draft_id=draft.draft_id,
        request_id="edit-note-set",
        actor="moderator",
        text_guidance="добавить цифры",
        image_guidance="холодная палитра",
    )

    service.edit_draft(
        draft_id=draft.draft_id,
        request_id="edit-note-keep",
        actor="moderator",
        image_guidance="тёплая палитра",
    )
    metadata = metadata_of(service, draft.draft_id)
    assert metadata[TEXT_GUIDANCE_METADATA_KEY] == "добавить цифры"
    assert metadata[IMAGE_GUIDANCE_METADATA_KEY] == "тёплая палитра"

    service.edit_draft(
        draft_id=draft.draft_id,
        request_id="edit-note-clear",
        actor="moderator",
        text_guidance="",
    )
    metadata = metadata_of(service, draft.draft_id)
    assert TEXT_GUIDANCE_METADATA_KEY not in metadata
    assert metadata[IMAGE_GUIDANCE_METADATA_KEY] == "тёплая палитра"


def test_the_stored_recommendation_reaches_the_author_and_the_editor(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    """The loop starts with the author, not the editor.

    An editor-first loop can answer "approve" on the first round, and the
    recommendation would then never reach the author at all -- the one outcome a
    moderator who typed one cannot accept.
    """

    draft = service.ingest_and_prepare(sample_raw_items)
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
    monkeypatch.setattr(service.generator, "translate_to_en", lambda *_a, **_k: "English")
    monkeypatch.setattr(service.generator, "translate_source_titles", lambda links, **_k: links)

    result = service.edit_draft(
        draft_id=draft.draft_id,
        request_id="edit-review",
        actor="moderator",
        text_guidance="убрать оценочные формулировки",
        run_review=True,
        rounds=1,
    )

    assert result["review_error"] == ""
    kinds = [kind for kind, _ in seen]
    # The author writes first, and only then does the editor read.
    assert kinds[0] == "moderator_revision"
    assert "editorial_review" in kinds
    # Both readers see the recommendation: the author as an instruction, the
    # editor as something to check compliance against. The fact-checker reads
    # the text against the sources only, never against the recommendations.
    assert all("убрать оценочные формулировки" in prompt for kind, prompt in seen if not kind.endswith("fact_check"))
    assert draft_row(service, draft.draft_id)["body_ru"].startswith("Технологии:")


def test_a_hand_written_image_prompt_replaces_the_art_director(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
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

    service.edit_draft(
        draft_id=draft.draft_id,
        request_id="edit-prompt",
        actor="moderator",
        image_prompt="серверная стойка крупным планом, синий свет",
        regenerate_image=True,
    )

    assert art_director_calls == []
    assert "серверная стойка крупным планом" in sent[0]
    history = service.cover_history(IMAGE_OWNER_DRAFT, draft.draft_id)
    assert history[0]["prompt_source"] == "moderator"
    assert "серверная стойка" in history[0]["image_prompt"]


def test_a_cover_recommendation_reaches_the_art_director(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    monkeypatch.setattr(service.generator, "resolve_content_provider", lambda: "deepseek")
    monkeypatch.setattr(service.generator, "resolve_image_provider", lambda: "yandexart")
    prompts: list[str] = []

    def fake_complete(provider, system_prompt, user_prompt, kind="llm_completion", round=0, **_):
        prompts.append(user_prompt)
        return "какой-то промпт"

    monkeypatch.setattr(service.generator, "_complete_text", fake_complete)
    monkeypatch.setattr(
        service.generator,
        "_generate_image_via_yandexart",
        lambda _prompt: f"data:image/png;base64,{base64.b64encode(b'x').decode('ascii')}",
    )

    service.edit_draft(
        draft_id=draft.draft_id,
        request_id="edit-image-note",
        actor="moderator",
        image_guidance="без людей, только техника",
        regenerate_image=True,
    )

    assert any("без людей, только техника" in prompt for prompt in prompts)


def test_a_provider_failure_never_undoes_the_moderators_own_words(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    """The text is committed before anything is generated from it.

    Losing an editor's paragraph because an image provider was down would be a
    worse failure than the one that actually happened.
    """

    draft = service.ingest_and_prepare(sample_raw_items)
    monkeypatch.setattr(service.generator, "generate_image", lambda *_a, **_k: None)
    monkeypatch.setattr(service.generator, "last_image_error", "provider is down", raising=False)

    result = service.edit_draft(
        draft_id=draft.draft_id,
        request_id="edit-image-fail",
        actor="moderator",
        body_ru=EDITED_BODY,
        regenerate_image=True,
    )

    assert result["image_error"]
    assert draft_row(service, draft.draft_id)["body_ru"] == EDITED_BODY


def test_an_edit_follows_the_text_into_an_existing_publication(
    service: AINewsService,
    sample_raw_items,
) -> None:
    draft = service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date="2026-08-03"
    )
    service.moderate(
        draft_id=draft.draft_id,
        request_id="edit-publish-approve",
        action="approve",
        actor="moderator",
    )
    assert service.publish_if_approved(draft.draft_id, "2026-08-03") == "published"

    service.edit_draft(
        draft_id=draft.draft_id,
        request_id="edit-published",
        actor="moderator",
        body_ru=EDITED_BODY,
    )

    row = service.db.conn.execute(
        "SELECT body_ru FROM published_posts WHERE draft_id = ?", (draft.draft_id,)
    ).fetchone()
    assert row["body_ru"] == EDITED_BODY


def test_a_repeated_request_id_does_not_apply_the_edit_twice(
    service: AINewsService,
    sample_raw_items,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    service.edit_draft(
        draft_id=draft.draft_id,
        request_id="edit-once",
        actor="moderator",
        body_ru=EDITED_BODY,
    )

    repeated = service.edit_draft(
        draft_id=draft.draft_id,
        request_id="edit-once",
        actor="moderator",
        body_ru="Совсем другой текст, который не должен сохраниться.",
    )

    assert repeated["body_ru"] == EDITED_BODY
    assert draft_row(service, draft.draft_id)["body_ru"] == EDITED_BODY
    assert metadata_of(service, draft.draft_id)["manual_edit_count"] == "1"


def test_an_oversized_recommendation_is_refused(
    service: AINewsService,
    sample_raw_items,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)

    with pytest.raises(ValueError, match="text_guidance must be at most"):
        service.edit_draft(
            draft_id=draft.draft_id,
            request_id="edit-huge",
            actor="moderator",
            text_guidance="я" * 5000,
        )


def test_the_console_edits_a_draft_over_http(settings,
    service: AINewsService,
    sample_raw_items,
    signed_client,
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    client = signed_client(build_app(settings=settings, service=service), service)
    headers = {"X-Moderator-Token": settings.moderator_token}
    path = f"/api/moderation/{draft.draft_id}/edit"

    # Anonymous is refused; the operations token is too (registry N-12, tier 2): editing is a person's act.
    assert TestClient(client.app).post(path, json={}).status_code == 401
    assert TestClient(client.app).post(path, json={}, headers={"X-Moderator-Token": settings.moderator_token}).status_code == 403

    response = client.post(
        path,
        headers=headers,
        json={
            "request_id": "http-edit-1",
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

    listing = client.get("/api/moderation/pending", headers=headers)
    item = next(
        row for row in listing.json()["items"] if row["draft_id"] == draft.draft_id
    )
    assert "edit" in item["allowed_actions"]
    assert item["text_guidance"] == "больше конкретики"
    assert item["image_prompt_override"] == "минималистичная иллюстрация"
    assert item["manual_edit_count"] == "1"


def test_editing_an_unknown_draft_is_a_404(settings,
    service: AINewsService,
    signed_client,
) -> None:
    client = signed_client(build_app(settings=settings, service=service), service)
    response = client.post(
        "/api/moderation/does-not-exist/edit",
        headers={"X-Moderator-Token": settings.moderator_token},
        json={"body_ru": "текст"},
    )
    assert response.status_code == 404


def test_stored_instructions_steer_the_ordinary_buttons_too(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    """A recommendation outlives the save that set it.

    This is the contract that makes the instructions worth storing rather than
    passing per request: a moderator states what they want once, and the plain
    `review` and `regenerate-image` buttons obey it from then on. Covering it
    only through `edit` would leave the promise untested on the two routes a
    moderator is most likely to press next.
    """

    draft = service.ingest_and_prepare(sample_raw_items)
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

    service.edit_draft(
        draft_id=draft.draft_id,
        request_id="standing-set",
        actor="moderator",
        text_guidance="держать нейтральный тон",
        image_prompt="строгая графика без людей",
    )

    # Neither button is told anything; both read the draft's own metadata.
    service.review_draft_again(
        draft_id=draft.draft_id,
        request_id="standing-review",
        actor="moderator",
        rounds=1,
    )
    assert seen and all("держать нейтральный тон" in prompt for kind, prompt in seen if not kind.endswith("fact_check"))
    assert seen[0][0] == "moderator_revision"

    service.regenerate_draft_image(
        draft_id=draft.draft_id, request_id="standing-cover", actor="moderator"
    )
    assert "строгая графика без людей" in sent[0]
    # The override skipped the art director entirely.
    assert not any(kind == "image_prompt" for kind, _ in seen)
