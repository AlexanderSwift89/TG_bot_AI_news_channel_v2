"""Messenger adaptation: thesis layout and the author/editor loop."""

from __future__ import annotations

import json

import pytest

from app.config import Settings
from app.content_generation import STRUCTURED_CHAT_KINDS, ContentGenerator
from app.editorial_review import (
    MESSENGER_QUALITY_CRITERIA,
    messenger_structure_checks,
    normalize_messenger_layout,
    normalize_structure,
)
from app.moderation_api import build_app
from app.prompts.channel import build_messenger_editor_prompt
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
        if kind.endswith("fact_check") and '"claims"' not in (text or ""):
            # The fact-checker reads every version since the chain change
            # (`app/editorial_chain.py`); a test that is not about it gets a
            # readable ledger with nothing to object to.
            text = '{"claims": [], "advisory_notes": []}'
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


def test_a_silent_model_makes_adaptation_fail_instead_of_saving_the_site_text(
    settings: Settings,
) -> None:
    """`adapt_for_surface` raises when the author returns nothing, twice.

    Before this test the fallback substituted the canonical body, so a model
    outage produced a "done" adaptation whose text was the full site post --
    and the surface would later refuse it for length, one step away from the
    cause. Regression guard for 07-1.1-01.
    """

    configured = settings.model_copy(
        update={"content_provider": "deepseek", "deepseek_api_key": "k"}
    )
    generator = ContentGenerator(settings=configured)
    canonical = "Заголовок.\n\n" + "Очень длинный абзац сайта. " * 40

    def silence(*, kind: str, round: int) -> str:
        return ""

    calls = _stub_complete(generator, silence)
    with pytest.raises(ValueError) as failure:
        generator.adapt_for_surface(canonical, surface_kind="max", limit_chars=700)
    assert "max" in str(failure.value) or "не вернул" in str(failure.value)
    # Two attempts were made, none of them was the site text in disguise.
    assert [kind for kind, _ in calls] == ["surface_adapt_max", "surface_adapt_max"]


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
    signed_client,
) -> None:
    app = build_app(settings=surface_service.settings, service=surface_service)
    client = signed_client(app, surface_service)
    headers: dict[str, str] = {}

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


# -- what Python decides on its own ------------------------------------------


def test_a_wrapped_thesis_line_is_joined_to_its_thesis() -> None:
    """A model wraps a long thesis; the wrap is not a thesis without an emoji."""

    from app.editorial_review import parse_messenger_theses

    headline, theses = parse_messenger_theses(
        "Тема: Заголовок\n🚀 Первый тезис начинается здесь\nи продолжается на второй строке.\n📊 Второй."
    )
    assert headline == "Тема: Заголовок"
    assert theses == [
        "🚀 Первый тезис начинается здесь и продолжается на второй строке.",
        "📊 Второй.",
    ]


def test_plain_prose_without_emoji_keeps_its_lines_apart() -> None:
    from app.editorial_review import parse_messenger_theses

    _, theses = parse_messenger_theses("Заголовок\nПервый абзац.\nВторой абзац.")
    assert theses == ["Первый абзац.", "Второй абзац."]


def test_python_blockers_name_length_layout_and_markup() -> None:
    from app.editorial_review import messenger_blockers

    issues = messenger_blockers("Заголовок\n\n**Один** тезис без эмодзи. https://x.test", limit_chars=20)
    problems = {issue.criterion: issue.problem for issue in issues}
    assert all(issue.severity == "blocker" for issue in issues)
    assert "лимите 20" in problems["format"] or any("лимите" in i.problem for i in issues)
    assert any("Markdown" in i.problem for i in issues)
    assert any("URL" in i.problem for i in issues)
    assert any("тезисов 1" in i.problem for i in issues)
    assert any("без эмодзи" in i.problem for i in issues)
    assert messenger_blockers(_messenger_body(), limit_chars=700) == []


def test_an_editor_approval_of_an_over_long_text_is_not_an_approval(settings: Settings) -> None:
    """The editor says approve, Python says 780 > 700: the author gets another round."""

    configured = settings.model_copy(
        update={"content_provider": "deepseek", "deepseek_api_key": "k"}
    )
    generator = ContentGenerator(settings=configured)
    long_body = _messenger_body().replace(
        "🚀 Команды", "🚀 " + "Очень длинная подводка, которую редактор не заметил. " * 12 + "Команды"
    )
    assert len(long_body) > 700

    def answer(*, kind: str, round: int) -> str:
        if kind.startswith("surface_adapt"):
            return long_body
        if kind == "messenger_editorial_revision":
            return _messenger_body()
        return _approval()

    calls = _stub_complete(generator, answer)
    result = generator.adapt_for_surface(
        "Канон.\n\nВывод.", surface_kind="telegram", limit_chars=700, topic_label="LLM и агенты",
    )

    kinds = [kind for kind, _ in calls]
    assert kinds.count("messenger_editorial_revision") == 1
    assert kinds.count("messenger_editorial_review") == 2
    assert result == _messenger_body()
    assert generator.last_editorial_review["ready"] is True
    assert generator.last_editorial_review["revisions_applied"] == 1


def test_the_revision_prompt_carries_the_python_blockers(settings: Settings) -> None:
    configured = settings.model_copy(
        update={"content_provider": "deepseek", "deepseek_api_key": "k"}
    )
    generator = ContentGenerator(settings=configured)
    no_emoji = "Тема: Заголовок\n\nПервый тезис.\n\nВторой тезис.\n\nТретий тезис."
    prompts: list[str] = []

    def answer(*, kind: str, round: int) -> str:
        if kind.startswith("surface_adapt"):
            return no_emoji
        if kind == "messenger_editorial_revision":
            return _messenger_body()
        return _approval()

    _stub_complete(generator, answer)
    original = generator._complete_text

    def spy(**kwargs):
        if kwargs.get("kind") == "messenger_editorial_revision":
            prompts.append(kwargs["user_prompt"])
        return original(**kwargs)

    generator._complete_text = spy  # type: ignore[method-assign]
    generator.adapt_for_surface(
        "Канон.\n\nВывод.", surface_kind="telegram", limit_chars=700, topic_label="LLM и агенты",
    )
    assert prompts and "[blocker] structure: тезисы без эмодзи в начале: №1, №2, №3" in prompts[0]


def test_the_author_prompt_carries_the_layout_skeleton(settings: Settings) -> None:
    configured = settings.model_copy(
        update={"content_provider": "deepseek", "deepseek_api_key": "k"}
    )
    generator = ContentGenerator(settings=configured)
    seen: list[str] = []

    def answer(*, kind: str, round: int) -> str:
        return _messenger_body() if kind.startswith("surface_adapt") else _approval()

    _stub_complete(generator, answer)
    original = generator._complete_text

    def spy(**kwargs):
        if str(kwargs.get("kind", "")).startswith("surface_adapt"):
            seen.append(kwargs["user_prompt"])
        return original(**kwargs)

    generator._complete_text = spy  # type: ignore[method-assign]
    generator.adapt_for_surface(
        "Канон.\n\nВывод.", surface_kind="max", limit_chars=700, topic_label="LLM и агенты",
    )
    assert "Обязательная разметка короткой версии" in seen[0]
    assert "Исходный пост:" in seen[0]


def test_the_final_trim_drops_whole_theses_rather_than_cutting_one() -> None:
    from app.editorial_review import trim_messenger_to_limit

    body = _messenger_body()
    limit = len(body) - 5

    trimmed = trim_messenger_to_limit(body, limit)

    assert trimmed == (
        "LLM и агенты: Оркестраторы вышли из лабораторий\n\n"
        "🚀 Команды ставят агентов в прод и сравнивают стоимость сопровождения.\n\n"
        "📊 Разница видна на скорости проверки гипотез и на числе инцидентов."
    )
    assert trim_messenger_to_limit(body, 700) == body
    # Even one thesis too long for the budget ends at a sentence, not mid-word.
    single = "Заголовок\n\n🚀 Первое предложение. Второе предложение очень длинное и не влезает."
    assert trim_messenger_to_limit(single, 40) == "Заголовок\n\n🚀 Первое предложение."


# --- The chain on the messenger version (`editorial-chain-handoff-v1`) ---------
# Written before the loop changed: the messenger loop fact-checked in round 1
# only, and only when the editor mentioned the sourcing, so a figure the
# reviser added on its way to MAX -- the live channel -- was read by the
# editor alone.

CLEAN_MESSENGER_CHECK = json.dumps(
    {"claims": [{"claim": "сопровождение дешевле на 30%", "status": "supported", "source": 1}], "advisory_notes": []},
    ensure_ascii=False,
)
INVENTED_MESSENGER_CHECK = json.dumps(
    {
        "claims": [
            {"claim": "выручка выросла в пять раз", "status": "unsupported", "source": "", "note": "в каноне этого нет"}
        ],
        "advisory_notes": [],
    },
    ensure_ascii=False,
)


def _chain_generator(settings: Settings, answer) -> tuple[ContentGenerator, list[tuple[str, int]]]:
    configured = settings.model_copy(
        update={
            "content_provider": "deepseek",
            "deepseek_api_key": "k",
            "messenger_editorial_review_max_rounds": 2,
        }
    )
    generator = ContentGenerator(settings=configured)
    return generator, _stub_complete(generator, answer)


def test_a_revised_short_version_is_fact_checked_against_the_canon(settings: Settings) -> None:
    invented = (
        "LLM и агенты: Оркестраторы вышли из лабораторий\n\n"
        "🚀 Команды ставят агентов в прод, выручка выросла в пять раз.\n\n"
        "📊 Гипотезы проверяются быстрее, инцидентов меньше.\n\n"
        "💡 Оркестрация стала рабочей практикой, а не демо."
    )

    def answer(*, kind: str, round: int) -> str:
        if kind.startswith("surface_adapt"):
            return _messenger_body()
        if kind == "messenger_editorial_review":
            return _revision_request() if round == 1 else _approval()
        if kind == "messenger_editorial_revision":
            return invented
        if kind == "messenger_editorial_fact_check":
            return CLEAN_MESSENGER_CHECK if round == 1 else INVENTED_MESSENGER_CHECK
        return ""

    generator, calls = _chain_generator(settings, answer)
    result = generator.adapt_for_surface(
        "Канон: сопровождение дешевле на 30%.\n\nВывод.",
        surface_kind="max",
        limit_chars=700,
        topic_label="LLM и агенты",
    )

    assert [round for kind, round in calls if kind == "messenger_editorial_fact_check"] == [1, 2]
    review = generator.last_editorial_review
    assert review["ready"] is False
    assert review["published_round"] == 1
    assert "выручка выросла" not in result
    assert review["chain"][1]["fact_check"]["counts"]["unsupported"] == 1


def test_the_messenger_fact_check_runs_without_a_grounding_doubt(settings: Settings) -> None:
    def answer(*, kind: str, round: int) -> str:
        if kind.startswith("surface_adapt"):
            return _messenger_body()
        if kind == "messenger_editorial_fact_check":
            return CLEAN_MESSENGER_CHECK
        return _approval()

    generator, calls = _chain_generator(settings, answer)
    generator.adapt_for_surface("Канон.\n\nВывод.", surface_kind="max", limit_chars=700, topic_label="LLM и агенты")

    kinds = [kind for kind, _ in calls]
    assert kinds.count("messenger_editorial_fact_check") == 1
    review = generator.last_editorial_review
    assert review["ready"] is True
    assert review["fact_check_mode"] == "every_version"


def test_dropping_theses_after_the_messenger_loop_is_recorded(settings: Settings) -> None:
    long_version = (
        "LLM и агенты: Оркестраторы вышли из лабораторий\n\n"
        "🚀 Команды ставят агентов в прод и сравнивают стоимость сопровождения на длинной дистанции.\n\n"
        "📊 Разница видна на скорости проверки гипотез и на числе инцидентов в каждой команде.\n\n"
        "💡 Вывод: оркестрация стала рабочей практикой, а не демо для конференций и отчётов.\n\n"
        "✅ Следующий шаг — общие правила журналирования действий агента для всех команд."
    )

    def answer(*, kind: str, round: int) -> str:
        if kind.startswith("surface_adapt") or kind == "messenger_editorial_revision":
            return long_version
        if kind == "messenger_editorial_fact_check":
            return CLEAN_MESSENGER_CHECK
        return _approval()

    generator, _calls = _chain_generator(settings, answer)
    limit = len(long_version) - 40
    # The loop is told about the overrun and the editor still approves: Python's
    # blocker keeps the version unready, and the final trim drops a whole thesis.
    result = generator.adapt_for_surface("Канон.\n\nВывод.", surface_kind="max", limit_chars=limit, topic_label="LLM и агенты")

    assert len(result) <= limit
    steps = generator.last_editorial_review["post_loop"]
    assert steps[-1]["step"] == "thesis_trim"
    assert steps[-1]["before"] > steps[-1]["after"] == len(result)
