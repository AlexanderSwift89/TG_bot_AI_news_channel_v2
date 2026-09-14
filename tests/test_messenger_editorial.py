"""Messenger adaptation: thesis layout and the author/editor loop."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from app.config import Settings
from app.content_generation import STRUCTURED_CHAT_KINDS, ContentGenerator
from app.editorial_review import (
    MESSENGER_QUALITY_CRITERIA,
    build_messenger_editor_prompt,
    messenger_structure_checks,
    normalize_messenger_layout,
    normalize_structure,
)
from app.moderation_api import build_app
from app.service import AINewsService


def _messenger_body() -> str:
    return (
        "LLM и агенты: Оркестраторы вышли из лабораторий\n\n"
        "🚀 Команды ставят агентов в прод и сравнивают стоимость сопровождения.\n\n"
        "📊 Разница видна на скорости проверки гипотез и на числе инцидентов.\n\n"
        "💡 Вывод: оркестрация стала рабочей практикой, а не демо."
    )


def _approval() -> str:
    scores = {criterion.key: 5 for criterion in MESSENGER_QUALITY_CRITERIA}
    return json.dumps(
        {"verdict": "approve", "scores": scores, "issues": [], "summary": "готово"},
        ensure_ascii=False,
    )


def _revision_request() -> str:
    scores = {criterion.key: 4 for criterion in MESSENGER_QUALITY_CRITERIA}
    scores["specificity"] = 2
    return json.dumps(
        {
            "verdict": "revise",
            "scores": scores,
            "issues": [
                {
                    "criterion": "specificity",
                    "severity": "major",
                    "problem": "нет цифр",
                    "fix": "добавить цифру из канона",
                }
            ],
            "summary": "нужна правка",
        },
        ensure_ascii=False,
    )


def _stub_complete(generator: ContentGenerator, answer):
    """Replace `_complete_text` and keep prompt logs so drain assertions are real."""

    calls: list[tuple[str, int]] = []

    def complete(
        *,
        kind: str,
        round: int = 0,
        provider: str = "deepseek",
        system_prompt: str = "",
        user_prompt: str = "",
        **kwargs: object,
    ) -> str:
        entry = generator._log_prompt(
            kind=kind,
            provider=provider,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            round=round,
        )
        calls.append((kind, round))
        text = answer(kind=kind, round=round)
        entry.response = text
        return text

    generator._complete_text = complete  # type: ignore[method-assign]
    return calls


def test_normalize_inserts_blank_lines_between_consecutive_theses() -> None:
    raw = "Тема: Заголовок\n🚀 Первый тезис.\n📊 Второй тезис."
    assert normalize_messenger_layout(raw) == (
        "Тема: Заголовок\n\n🚀 Первый тезис.\n\n📊 Второй тезис."
    )


def test_normalize_splits_inline_emoji_theses() -> None:
    raw = "Тема: Заголовок\n🚀 Первый. 📊 Второй."
    assert normalize_messenger_layout(raw) == (
        "Тема: Заголовок\n\n🚀 Первый.\n\n📊 Второй."
    )


def test_site_normalizer_glues_theses_the_messenger_one_does_not() -> None:
    raw = "Тема: Заголовок\n🚀 Первый тезис.\n📊 Второй тезис."
    glued = normalize_structure(raw)
    assert "\n🚀" not in glued
    assert normalize_messenger_layout(raw) == (
        "Тема: Заголовок\n\n🚀 Первый тезис.\n\n📊 Второй тезис."
    )


def test_messenger_structure_checks_count_theses() -> None:
    checks = messenger_structure_checks(_messenger_body())
    assert any("тезисов: 3" in check for check in checks)


def test_editor_prompt_grounds_against_the_canonical_body() -> None:
    prompt = build_messenger_editor_prompt(
        _messenger_body(),
        topic_label="LLM и агенты",
        canonical="Канон: сопровождение дешевле на 30%. OpenAI.",
        checks=["длина 120 символов — в пределах 700"],
        limit_chars=700,
        min_score=4,
    )
    assert "Канон: сопровождение дешевле на 30%. OpenAI." in prompt
    assert "единственный допустимый источник фактов" in prompt


def test_editor_kinds_use_standard_sampling() -> None:
    assert "messenger_editorial_review" in STRUCTURED_CHAT_KINDS
    assert "messenger_editorial_fact_check" in STRUCTURED_CHAT_KINDS
    assert "messenger_editorial_revision" not in STRUCTURED_CHAT_KINDS


def test_local_adapt_skips_the_editor_and_does_not_glue_theses(
    settings: Settings,
) -> None:
    generator = ContentGenerator(settings=settings)
    source = (
        "Заголовок дня\n"
        "🚀 Первый тезис про агентов.\n"
        "📊 Второй тезис с цифрой 42.\n"
        "💡 Третий тезис — вывод."
    )
    text = generator.adapt_for_surface(
        source, surface_kind="telegram", limit_chars=700, topic_label="LLM и агенты"
    )
    assert text == (
        "Заголовок дня\n\n"
        "🚀 Первый тезис про агентов.\n\n"
        "📊 Второй тезис с цифрой 42.\n\n"
        "💡 Третий тезис — вывод."
    )
    assert generator.last_editorial_review.get("enabled") is not True


def test_disabled_or_zero_rounds_skip_the_messenger_editor(settings: Settings) -> None:
    source = (
        "Заголовок дня\n"
        "🚀 Первый тезис про агентов.\n"
        "📊 Второй тезис с цифрой 42.\n"
        "💡 Третий тезис — вывод."
    )
    expected = (
        "Заголовок дня\n\n"
        "🚀 Первый тезис про агентов.\n\n"
        "📊 Второй тезис с цифрой 42.\n\n"
        "💡 Третий тезис — вывод."
    )

    def author_only(*, kind: str, round: int = 0, **kwargs: object) -> str:
        if kind.startswith("surface_adapt"):
            return source
        raise AssertionError(f"editor must not run, got {kind}")

    disabled = ContentGenerator(
        settings=settings.model_copy(
            update={
                "content_provider": "deepseek",
                "deepseek_api_key": "k",
                "editorial_review_enabled": False,
            }
        )
    )
    disabled._complete_text = author_only  # type: ignore[method-assign]
    assert disabled.adapt_for_surface(
        source, surface_kind="telegram", limit_chars=700
    ) == expected
    assert disabled.last_editorial_review.get("enabled") is not True

    zero = ContentGenerator(
        settings=settings.model_copy(
            update={
                "content_provider": "deepseek",
                "deepseek_api_key": "k",
                "messenger_editorial_review_max_rounds": 0,
            }
        )
    )
    zero._complete_text = author_only  # type: ignore[method-assign]
    assert zero.adapt_for_surface(source, surface_kind="telegram", limit_chars=700) == expected
    assert zero.last_editorial_review.get("enabled") is not True


def test_editor_approval_stops_the_messenger_loop(settings: Settings) -> None:
    configured = settings.model_copy(
        update={"content_provider": "deepseek", "deepseek_api_key": "k"}
    )
    generator = ContentGenerator(settings=configured)

    def answer(*, kind: str, round: int) -> str:
        if kind.startswith("surface_adapt"):
            return _messenger_body()
        return _approval()

    calls = _stub_complete(generator, answer)
    result = generator.adapt_for_surface(
        "Канон с фактом 42 и названием OpenAI.\n\nВывод для индустрии.",
        surface_kind="telegram",
        limit_chars=700,
        topic_label="LLM и агенты",
    )
    assert "🚀" in result
    assert "\n\n" in result
    kinds = [kind for kind, _ in calls]
    assert kinds.count("messenger_editorial_review") == 1
    assert "messenger_editorial_revision" not in kinds
    assert generator.last_editorial_review["ready"] is True
    assert generator.last_editorial_review["rounds"] == 1


def test_messenger_loop_revises_until_approval(settings: Settings) -> None:
    configured = settings.model_copy(
        update={
            "content_provider": "deepseek",
            "deepseek_api_key": "k",
            "messenger_editorial_review_max_rounds": 3,
        }
    )
    generator = ContentGenerator(settings=configured)
    revised = (
        "LLM и агенты: Оркестраторы вышли из лабораторий\n\n"
        "🚀 Команды ставят агентов в прод: сопровождение дешевле на 30%.\n\n"
        "📊 Гипотезы проверяются быстрее, инцидентов меньше.\n\n"
        "💡 Оркестрация стала рабочей практикой, а не демо."
    )

    def answer(*, kind: str, round: int) -> str:
        if kind.startswith("surface_adapt"):
            return _messenger_body()
        if kind == "messenger_editorial_review" and round == 1:
            return _revision_request()
        if kind == "messenger_editorial_revision":
            return revised
        return _approval()

    calls = _stub_complete(generator, answer)
    result = generator.adapt_for_surface(
        "Канон: сопровождение дешевле на 30%.\n\nВывод.",
        surface_kind="telegram",
        limit_chars=700,
        topic_label="LLM и агенты",
    )
    assert "30%" in result
    kinds = [kind for kind, _ in calls]
    assert kinds.count("messenger_editorial_review") == 2
    assert "messenger_editorial_revision" in kinds
    assert generator.last_editorial_review["rounds"] == 2
    assert generator.last_editorial_review["revisions_applied"] == 1


def test_messenger_loop_stops_at_three_rounds(settings: Settings) -> None:
    configured = settings.model_copy(
        update={
            "content_provider": "deepseek",
            "deepseek_api_key": "k",
            "messenger_editorial_review_max_rounds": 3,
        }
    )
    generator = ContentGenerator(settings=configured)

    def answer(*, kind: str, round: int) -> str:
        if kind.startswith("surface_adapt") or kind == "messenger_editorial_revision":
            return _messenger_body()
        return _revision_request()

    calls = _stub_complete(generator, answer)
    generator.adapt_for_surface(
        "Канон.\n\nВывод.",
        surface_kind="telegram",
        limit_chars=700,
        topic_label="LLM и агенты",
    )
    kinds = [kind for kind, _ in calls]
    assert kinds.count("messenger_editorial_review") == 3
    assert kinds.count("messenger_editorial_revision") == 2
    assert generator.last_editorial_review["rounds"] == 3
    assert generator.last_editorial_review["ready"] is False


def test_dzen_adapt_does_not_run_the_messenger_editor(settings: Settings) -> None:
    configured = settings.model_copy(
        update={"content_provider": "deepseek", "deepseek_api_key": "k"}
    )
    generator = ContentGenerator(settings=configured)

    def answer(*, kind: str, round: int) -> str:
        return "Заголовок Дзена\n\nРазвёрнутый текст для площадки."

    calls = _stub_complete(generator, answer)
    generator.adapt_for_surface(
        "Канон.\n\nТекст.", surface_kind="dzen", limit_chars=3000
    )
    assert [kind for kind, _ in calls] == ["surface_adapt_dzen"]
    assert generator.last_editorial_review.get("enabled") in {False, None}


def test_adapt_persists_protocol_and_does_not_leak_prompt_logs(
    surface_service: AINewsService, telegram_surface: str, approved_draft
) -> None:
    configured = surface_service.settings.model_copy(
        update={"content_provider": "deepseek", "deepseek_api_key": "k"}
    )
    surface_service.generator.settings = configured
    surface_service.settings = configured
    surface_service.surfaces.settings = configured

    def answer(*, kind: str, round: int) -> str:
        if kind.startswith("surface_adapt"):
            return _messenger_body()
        return _approval()

    _stub_complete(surface_service.generator, answer)
    described = surface_service.surfaces.adapt(
        surface_id=telegram_surface,
        entity_kind="post",
        entity_key=approved_draft.draft_id,
        actor="moderator",
    )
    review = described["editorial_review"]
    assert review is not None
    assert review["ready"] is True
    assert "🚀" in described["override_body"]
    assert described["override_body"].count("\n\n") >= 2
    leftover = surface_service.generator.drain_prompt_logs()
    assert leftover == []
    stored = surface_service.db.conn.execute(
        "SELECT metadata_json FROM surface_content "
        "WHERE surface_id = ? AND entity_kind = 'post' AND entity_key = ?",
        (telegram_surface, approved_draft.draft_id),
    ).fetchone()
    logs = json.loads(json.loads(stored["metadata_json"])["prompt_logs_json"])
    kinds = {entry["kind"] for entry in logs}
    assert "surface_adapt_telegram" in kinds
    assert "messenger_editorial_review" in kinds


def test_manual_save_clears_the_verdict(
    surface_service: AINewsService, telegram_surface: str, approved_draft
) -> None:
    surface_service.surfaces.save_override(
        surface_id=telegram_surface,
        entity_kind="post",
        entity_key=approved_draft.draft_id,
        title=None,
        body=_messenger_body(),
        image_url=None,
        adapted_by="telegram",
        actor="moderator",
        metadata={
            "editorial_review_json": json.dumps({"enabled": True, "verdict": "approve"}),
            "editorial_review_verdict": "approve",
        },
        merge_metadata=False,
        strip_review=False,
    )
    described = surface_service.surfaces.save_override(
        surface_id=telegram_surface,
        entity_kind="post",
        entity_key=approved_draft.draft_id,
        title=None,
        body=_messenger_body(),
        image_url=None,
        adapted_by="manual",
        actor="moderator",
    )
    assert described["editorial_review"] is None
    assert described["adapted_by"] == "manual"


def test_surface_review_api_refuses_local_and_missing_override(
    surface_service: AINewsService,
    telegram_surface: str,
    max_surface: str,
    approved_draft,
    email_outbox,
) -> None:
    app = build_app(settings=surface_service.settings, service=surface_service)
    client = TestClient(app)
    headers = {"X-Moderator-Token": surface_service.settings.moderator_token}

    missing = client.post(
        f"/api/moderation/{approved_draft.draft_id}/surfaces/{telegram_surface}/review",
        json={"entity_kind": "post", "rounds": 1},
        headers=headers,
    )
    assert missing.status_code == 409
    assert "no text to review" in missing.json()["detail"]

    surface_service.surfaces.save_override(
        surface_id=telegram_surface,
        entity_kind="post",
        entity_key=approved_draft.draft_id,
        title=None,
        body=_messenger_body(),
        image_url=None,
        adapted_by="telegram",
        actor="moderator",
        strip_review=False,
    )
    local = client.post(
        f"/api/moderation/{approved_draft.draft_id}/surfaces/{telegram_surface}/review",
        json={"entity_kind": "post", "rounds": 1},
        headers=headers,
    )
    assert local.status_code == 409
    assert "needs a DeepSeek or GigaChat provider" in local.json()["detail"]

    shared = client.post(
        f"/api/moderation/{approved_draft.draft_id}/surfaces/{max_surface}/review",
        json={"entity_kind": "post", "rounds": 1},
        headers=headers,
    )
    assert shared.status_code == 400
    assert "общая с Telegram" in shared.json()["detail"]

    too_many = client.post(
        f"/api/moderation/{approved_draft.draft_id}/surfaces/{telegram_surface}/review",
        json={"entity_kind": "post", "rounds": 6},
        headers=headers,
    )
    assert too_many.status_code == 422
