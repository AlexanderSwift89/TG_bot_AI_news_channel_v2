from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.models import RawNewsItem
from app.moderation_api import build_app
from app.service import AINewsService

# Any answer keyed by `(kind, round)` wins over the same answer keyed by `kind`,
# so a test can script one exchange without restating the rest.
Answers = dict[object, object]

CLEAN_FACT_CHECK = '{"claims": [], "advisory_notes": []}'


def _long_body(marker: str) -> str:
    """Body comfortably inside `post_body_min_chars`, tagged so it is traceable."""
    filler = (
        "Компания выкатила инструмент, и команды сравнивают его с прежним стеком. "
        "Разница видна на стоимости сопровождения и на скорости проверки гипотез. "
    )
    return f"{marker}\n\n{filler * 8}"


def _long_body_en(marker: str) -> str:
    """English counterpart of `_long_body`, for stubbed translations.

    `_long_body` fills with Russian prose, so using it for a translation answer
    produced a "translation" that was ~95% Cyrillic. That was invisible while
    nothing checked the language of the result; it is exactly the echo the
    generator now rejects, so the fixture has to be honest about being English.
    """

    filler = (
        "The company shipped the tool, and teams compare it with their previous stack. "
        "The difference shows in maintenance cost and in how fast a hypothesis is tested. "
    )
    return f"{marker}\n\n{filler * 8}"


def _reviewing_generator(
    settings: Settings,
    answers: Answers,
    **overrides: object,
) -> tuple[ContentGenerator, list[dict[str, object]]]:
    """Generator with a configured provider whose every call is answered by a stub."""
    configured = settings.model_copy(
        update={
            "content_provider": "deepseek",
            "deepseek_api_key": "k",
            "image_provider": "local",
            **overrides,
        }
    )
    generator = ContentGenerator(settings=configured)
    calls: list[dict[str, object]] = []

    def complete(
        *,
        provider: str,
        system_prompt: str,
        user_prompt: str,
        kind: str = "llm_completion",
        round: int = 0,
        # The answer schema of a structured call (`structured-answers-v1`).
        **_extra: object,
    ) -> str | None:
        entry = generator._log_prompt(
            kind=kind,
            provider=provider,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            round=round,
        )
        calls.append(
            {"kind": kind, "round": round, "provider": provider, "user_prompt": user_prompt}
        )
        answer = answers.get((kind, round))
        if answer is None:
            answer = answers.get(kind)
        if answer is None and kind.endswith("fact_check"):
            # The fact-checker reads every version since the chain change
            # (`app/editorial_chain.py`); a test that is not about it gets a
            # readable ledger with nothing to object to.
            answer = CLEAN_FACT_CHECK
        if callable(answer):
            answer = answer(user_prompt)
        entry.response = str(answer) if answer else "(no answer)"
        return answer  # type: ignore[return-value]

    generator._complete_text = complete  # type: ignore[method-assign]
    return generator, calls


def _kinds(calls: list[dict[str, object]]) -> list[str]:
    return [str(call["kind"]) for call in calls]


def _approval(**scores: int) -> str:
    return json.dumps(
        {"verdict": "approve", "scores": scores or {"grounding": 5, "format": 5}, "issues": []},
        ensure_ascii=False,
    )


def _revision_request(problem: str = "не хватает конкретики", severity: str = "major") -> str:
    return json.dumps(
        {
            "verdict": "revise",
            "scores": {"grounding": 4, "specificity": 2},
            "issues": [
                {
                    "criterion": "specificity",
                    "severity": severity,
                    "problem": problem,
                    "fix": "добавить названия и цифры из источников",
                }
            ],
            "summary": "материал требует правки",
        },
        ensure_ascii=False,
    )


def test_editor_approval_on_the_first_round_leaves_the_body_untouched(
    settings: Settings,
) -> None:
    body = _long_body("Одобренный с первого раза")
    generator, calls = _reviewing_generator(settings, {"editorial_review": _approval()})

    result = generator.run_editorial_review(body, topic="llm_and_agents", sources=["[ru] Источник."])

    assert result == generator.clean_editorial_text(body)
    # The fact-checker reads the version the editor approved (`app/editorial_chain.py`).
    assert _kinds(calls) == ["editorial_review", "editorial_fact_check"]
    record = generator.last_editorial_review
    assert record["ready"] is True
    assert record["rounds"] == 1
    assert record["revisions_applied"] == 0
    assert record["error"] == ""


def test_editor_revision_request_produces_a_rewritten_body_approved_on_round_two(
    settings: Settings,
) -> None:
    original = _long_body("Первая редакция")
    revised = _long_body("Вторая редакция после правки")
    generator, calls = _reviewing_generator(
        settings,
        {
            ("editorial_review", 1): _revision_request(),
            ("editorial_revision", 1): revised,
            ("editorial_review", 2): _approval(),
        },
    )

    result = generator.run_editorial_review(original, topic="llm_and_agents", sources=["[ru] Источник."])

    assert "Вторая редакция после правки" in result
    assert "Первая редакция" not in result
    assert _kinds(calls) == [
        "editorial_review",
        "editorial_fact_check",
        "editorial_revision",
        "editorial_review",
        "editorial_fact_check",
    ]
    record = generator.last_editorial_review
    assert record["ready"] is True
    assert record["rounds"] == 2
    assert record["revisions_applied"] == 1


def test_the_editor_receives_the_issues_it_raised_in_the_revision_prompt(
    settings: Settings,
) -> None:
    generator, calls = _reviewing_generator(
        settings,
        {
            ("editorial_review", 1): _revision_request("названы только общие тренды"),
            ("editorial_revision", 1): _long_body("Исправлено"),
            ("editorial_review", 2): _approval(),
        },
    )

    generator.run_editorial_review(
        _long_body("Черновик"), topic="llm_and_agents", sources=["[ru] Источник о вычислениях."]
    )

    revision_prompt = next(
        str(call["user_prompt"]) for call in calls if call["kind"] == "editorial_revision"
    )
    assert "названы только общие тренды" in revision_prompt
    assert "добавить названия и цифры из источников" in revision_prompt
    assert "[ru] Источник о вычислениях." in revision_prompt


def test_the_loop_stops_at_max_rounds_and_keeps_the_best_candidate(
    settings: Settings,
) -> None:
    generator, calls = _reviewing_generator(
        settings,
        {
            ("editorial_review", 1): _revision_request("грубые дефекты", severity="blocker"),
            ("editorial_revision", 1): _long_body("Вторая версия"),
            ("editorial_review", 2): _revision_request("остался стилистический огрех", severity="minor"),
            ("editorial_revision", 2): _long_body("Третья версия"),
            ("editorial_review", 3): _revision_request("та же мелочь", severity="minor"),
        },
        editorial_review_max_rounds=3,
    )

    result = generator.run_editorial_review(
        _long_body("Первая версия"), topic="llm_and_agents", sources=["[ru] Источник."]
    )

    assert _kinds(calls).count("editorial_review") == 3
    record = generator.last_editorial_review
    assert record["rounds"] == 3
    assert record["ready"] is False
    # Round 1 carried a blocker, rounds 2 and 3 only a minor remark; the later of
    # the two equally-ranked versions wins.
    assert "Третья версия" in result


def test_unparsable_editor_answer_keeps_the_original_body_and_records_the_error(
    settings: Settings,
) -> None:
    body = _long_body("Неприкосновенный текст")
    generator, calls = _reviewing_generator(
        settings, {"editorial_review": "Выглядит хорошо, публикуйте."}
    )

    result = generator.run_editorial_review(body, topic="llm_and_agents", sources=["[ru] Источник."])

    assert result == generator.clean_editorial_text(body)
    assert _kinds(calls) == ["editorial_review"]
    record = generator.last_editorial_review
    assert record["rounds"] == 0
    assert record["ready"] is False
    assert "no readable verdict" in str(record["error"])


def test_an_empty_revision_keeps_the_reviewed_body(settings: Settings) -> None:
    body = _long_body("Единственная версия")
    generator, _ = _reviewing_generator(
        settings,
        {
            ("editorial_review", 1): _revision_request(),
            ("editorial_revision", 1): None,
        },
    )

    result = generator.run_editorial_review(body, topic="llm_and_agents", sources=["[ru] Источник."])

    assert result == generator.clean_editorial_text(body)
    assert "no revision" in str(generator.last_editorial_review["error"])


def test_an_unreviewed_revision_is_dropped_rather_than_published(settings: Settings) -> None:
    generator, _ = _reviewing_generator(
        settings,
        {
            ("editorial_review", 1): _revision_request(),
            ("editorial_revision", 1): _long_body("Непроверенная правка"),
            ("editorial_review", 2): "не JSON",
        },
    )

    result = generator.run_editorial_review(
        _long_body("Проверенная версия"), topic="llm_and_agents", sources=["[ru] Источник."]
    )

    assert "Проверенная версия" in result
    assert "Непроверенная правка" not in result
    assert generator.last_editorial_review["unreviewed_revision_dropped"] is True


def test_review_never_fails_generation_when_the_provider_returns_nothing(
    settings: Settings,
) -> None:
    body = _long_body("Текст пережил сбой провайдера")
    generator, _ = _reviewing_generator(settings, {"editorial_review": None})

    result = generator.run_editorial_review(body, topic="llm_and_agents", sources=["[ru] Источник."])

    assert "Текст пережил сбой провайдера" in result
    assert generator.last_editorial_review["enabled"] is True


def test_local_provider_skips_the_review_and_logs_no_extra_prompts(
    settings: Settings,
) -> None:
    generator = ContentGenerator(settings=settings)
    body = _long_body("Офлайн-текст")

    result = generator.run_editorial_review(body, topic="llm_and_agents", sources=["[ru] Источник."])

    assert result == generator.clean_editorial_text(body)
    assert generator.drain_prompt_logs() == []
    assert generator.last_editorial_review["enabled"] is False


def test_zero_rounds_disables_the_loop_entirely(settings: Settings) -> None:
    generator, calls = _reviewing_generator(
        settings, {"editorial_review": _approval()}, editorial_review_max_rounds=0
    )

    generator.run_editorial_review(
        _long_body("Без проверки"), topic="llm_and_agents", sources=["[ru] Источник."]
    )

    assert calls == []
    assert generator.last_editorial_review["enabled"] is False


def test_a_grounding_doubt_reaches_the_fact_checker_and_the_revision(settings: Settings) -> None:
    grounding_doubt = json.dumps(
        {
            "verdict": "revise",
            "scores": {"grounding": 2},
            "issues": [
                {
                    "criterion": "grounding",
                    "severity": "major",
                    "problem": "цифра не встречается в источниках",
                    "fix": "убрать",
                }
            ],
        },
        ensure_ascii=False,
    )
    generator, calls = _reviewing_generator(
        settings,
        {
            ("editorial_review", 1): grounding_doubt,
            ("editorial_fact_check", 1): json.dumps(
                {
                    "claims": [
                        {"claim": "рынок вырос на 40%", "status": "unsupported", "note": "нет в источниках"}
                    ]
                }
            ),
            ("editorial_revision", 1): _long_body("Без выдуманной цифры"),
            ("editorial_review", 2): _approval(),
        },
    )

    generator.run_editorial_review(
        _long_body("С сомнительной цифрой"), topic="llm_and_agents", sources=["[ru] Источник."]
    )

    assert _kinds(calls) == [
        "editorial_review",
        "editorial_fact_check",
        "editorial_revision",
        "editorial_review",
        "editorial_fact_check",
    ]
    fact_check = [call for call in calls if call["kind"] == "editorial_fact_check"][0]
    assert "цифра не встречается в источниках" in str(fact_check["user_prompt"])
    revision = [call for call in calls if call["kind"] == "editorial_revision"][0]
    assert "«рынок вырос на 40%» — unsupported" in str(revision["user_prompt"])
    assert generator.last_editorial_review["fact_check_ran"] is True
    assert generator.last_editorial_review["fact_check_rounds"] == 2


def test_the_fact_check_reads_every_version_even_without_a_grounding_doubt(settings: Settings) -> None:
    generator, calls = _reviewing_generator(
        settings,
        {
            ("editorial_review", 1): _revision_request(),
            ("editorial_revision", 1): _long_body("Правка"),
            ("editorial_review", 2): _approval(),
        },
    )

    generator.run_editorial_review(
        _long_body("Черновик"), topic="llm_and_agents", sources=["[ru] Источник."]
    )

    # Round 1 used to skip the fact-check when the editor never mentioned the
    # sourcing; a revision written after that was never checked at all.
    assert [call["round"] for call in calls if call["kind"] == "editorial_fact_check"] == [1, 2]
    assert generator.last_editorial_review["fact_check_ran"] is True


def test_advisory_fact_check_notes_reach_the_moderator_without_blocking(
    settings: Settings,
) -> None:
    generator, _ = _reviewing_generator(
        settings,
        {
            ("editorial_review", 1): json.dumps(
                {
                    "verdict": "approve",
                    "scores": {"grounding": 5, "format": 5},
                    "issues": [
                        {
                            "criterion": "grounding",
                            "severity": "minor",
                            "problem": "стоит перепроверить дату",
                        }
                    ],
                }
            ),
            "editorial_fact_check": json.dumps(
                {"claims": [], "advisory_notes": ["по моим данным дата другая"]}
            ),
        },
    )

    generator.run_editorial_review(
        _long_body("Материал"), topic="llm_and_agents", sources=["[ru] Источник."]
    )

    record = generator.last_editorial_review
    assert record["ready"] is True
    assert "по моим данным дата другая" in record["advisory_notes"]  # type: ignore[operator]


def test_fact_check_can_block_a_body_the_editor_was_ready_to_approve(
    settings: Settings,
) -> None:
    generator, _ = _reviewing_generator(
        settings,
        {
            ("editorial_review", 1): json.dumps(
                {
                    "verdict": "approve",
                    "scores": {"grounding": 4},
                    "issues": [
                        {"criterion": "grounding", "severity": "minor", "problem": "проверить цифру"}
                    ],
                }
            ),
            ("editorial_fact_check", 1): json.dumps(
                {"claims": [{"claim": "рост на 40%", "status": "contradicted", "note": "источник говорит 4%"}]}
            ),
            ("editorial_revision", 1): _long_body("Без цифры"),
            ("editorial_review", 2): _approval(),
        },
    )

    result = generator.run_editorial_review(
        _long_body("С цифрой"), topic="llm_and_agents", sources=["[ru] Источник."]
    )

    assert "Без цифры" in result
    assert generator.last_editorial_review["ready"] is True


def test_prompt_logs_carry_the_agent_responses_and_round_numbers(settings: Settings) -> None:
    generator, _ = _reviewing_generator(
        settings,
        {
            ("editorial_review", 1): _revision_request(),
            ("editorial_revision", 1): _long_body("Правка"),
            ("editorial_review", 2): _approval(),
        },
    )

    generator.run_editorial_review(
        _long_body("Черновик"), topic="llm_and_agents", sources=["[ru] Источник."]
    )
    logs = generator.drain_prompt_logs()

    assert [log["kind"] for log in logs] == [
        "editorial_review",
        "editorial_fact_check",
        "editorial_revision",
        "editorial_review",
        "editorial_fact_check",
    ]
    assert [log["round"] for log in logs] == ["1", "1", "1", "2", "2"]
    assert all(log["response"] for log in logs)
    assert "не хватает конкретики" in logs[0]["response"]
    assert "Правка" in logs[2]["response"]


def test_a_single_shot_call_logs_no_round_number(settings: Settings) -> None:
    generator, _ = _reviewing_generator(settings, {"post_summary": _long_body("Пост")})

    generator._complete_text(
        provider="deepseek", kind="post_summary", system_prompt="s", user_prompt="u"
    )
    logs = generator.drain_prompt_logs()

    assert logs[0]["round"] == ""


def test_the_review_provider_can_differ_from_the_author(settings: Settings) -> None:
    generator, calls = _reviewing_generator(
        settings,
        {
            ("editorial_review", 1): _revision_request(),
            ("editorial_revision", 1): _long_body("Правка"),
            ("editorial_review", 2): _approval(),
        },
        editorial_review_provider="gigachat",
        gigachat_api_key="g",
    )

    generator.run_editorial_review(
        _long_body("Черновик"), topic="llm_and_agents", sources=["[ru] Источник."]
    )

    by_kind = {str(call["kind"]): call["provider"] for call in calls}
    assert by_kind["editorial_review"] == "gigachat"
    # The revision is the author's work, so it stays with the author's model.
    assert by_kind["editorial_revision"] == "deepseek"


def test_a_review_provider_without_credentials_falls_back_to_the_author(
    settings: Settings,
) -> None:
    generator, _ = _reviewing_generator(
        settings, {"editorial_review": _approval()}, editorial_review_provider="gigachat"
    )

    assert generator.resolve_review_provider() == "deepseek"


def test_short_body_is_expanded_by_the_author_instead_of_the_length_filler(
    settings: Settings,
) -> None:
    short = "Короткий вывод дня.\n\nОдин абзац и всё."
    format_blocker = json.dumps(
        {
            "verdict": "revise",
            "scores": {"format": 1},
            "issues": [
                {
                    "criterion": "format",
                    "severity": "blocker",
                    "problem": "объём ниже нижней границы",
                    "fix": "дописать смысловой блок",
                }
            ],
        },
        ensure_ascii=False,
    )
    generator, calls = _reviewing_generator(
        settings,
        {
            "post_summary": short,
            ("editorial_review", 1): format_blocker,
            ("editorial_revision", 1): _long_body("Дописанный содержательный блок"),
            ("editorial_review", 2): _approval(),
        },
    )

    body, _links = generator.generate_post(
        _normalized_items(), topic="llm_and_agents"
    )

    assert "Дописанный содержательный блок" in body
    assert "Дополнительный акцент редакции" not in body
    editor_prompt = next(
        str(call["user_prompt"]) for call in calls if call["kind"] == "editorial_review"
    )
    # The editor saw the real shortfall, which is why it could demand real text.
    assert "НЕДОБОР" in editor_prompt


def _normalized_items() -> list:
    from app.ingestion import normalize_items

    now = datetime.now(UTC).replace(tzinfo=None)
    return normalize_items(
        [
            RawNewsItem(
                source_name="rss",
                title=f"Нейросетевая модель ускоряет разработку {idx}",
                url=f"https://example.ru/news/{idx}",
                language="ru",
                published_at=now,
            )
            for idx in range(1, 4)
        ]
    )


def test_generate_post_records_the_review_for_the_draft_metadata(settings: Settings) -> None:
    generator, _ = _reviewing_generator(
        settings,
        {
            "post_summary": _long_body("Пост дня"),
            "editorial_review": _approval(grounding=5, specificity=4),
        },
    )

    generator.generate_post(_normalized_items(), topic="llm_and_agents")

    record = generator.last_editorial_review
    assert record["enabled"] is True
    assert record["ready"] is True
    assert record["scores"] == {"grounding": 5, "specificity": 4}


def test_weekly_digest_body_passes_through_the_same_review_loop(settings: Settings) -> None:
    generator, calls = _reviewing_generator(
        settings,
        {
            "weekly_digest": _long_body("Итог недели"),
            ("editorial_review", 1): _revision_request(),
            ("editorial_revision", 1): _long_body("Переписанный итог недели"),
            ("editorial_review", 2): _approval(),
        },
    )

    digest = generator.generate_weekly_digest(
        [_long_body("Пост понедельника"), _long_body("Пост вторника")], week_key="2026-01-11"
    )

    assert digest.startswith("Недельный дайджест:")
    assert "Переписанный итог недели" in digest
    assert "editorial_review" in _kinds(calls)
    editor_prompt = next(
        str(call["user_prompt"]) for call in calls if call["kind"] == "editorial_review"
    )
    # The digest is judged against the week's published posts.
    assert "Пост понедельника" in editor_prompt
    assert "Связность недели" in editor_prompt
    assert generator.last_editorial_review["ready"] is True


def test_the_draft_carries_the_review_protocol_and_the_dialogue_into_the_console(
    settings: Settings,
) -> None:
    generator, _ = _reviewing_generator(
        settings,
        {
            "post_summary": _long_body("Пост дня"),
            "post_translation": _long_body_en("English edition of the day"),
            ("editorial_review", 1): _revision_request(),
            ("editorial_revision", 1): _long_body("Исправленный пост дня"),
            ("editorial_review", 2): _approval(),
        },
    )
    service = AINewsService(generator.settings, Database(":memory:"), generator)
    raw = [
        RawNewsItem(
            source_name="rss",
            title=f"Нейросетевая модель ускоряет разработку {idx}",
            url=f"https://example.ru/news/{idx}",
            language="ru",
            published_at=datetime.now(UTC).replace(tzinfo=None),
        )
        for idx in range(1, 6)
    ]

    draft = service.ingest_and_prepare(raw, scheduled_post_date="2026-01-05")

    assert "Исправленный пост дня" in draft.body_ru
    assert draft.metadata["editorial_review_verdict"] == "approve"
    assert draft.metadata["editorial_review_ready"] == "true"
    assert draft.metadata["editorial_review_rounds"] == "2"
    protocol = json.loads(draft.metadata["editorial_review_json"])
    assert protocol["revisions_applied"] == 1

    logs = json.loads(draft.metadata["prompt_logs_json"])
    review_logs = [log for log in logs if log["kind"].startswith("editorial_")]
    # Editor, fact-checker, revision in round 1; editor and fact-checker in round 2.
    assert [log["round"] for log in review_logs] == ["1", "1", "1", "2", "2"]
    assert [entry["round"] for entry in protocol["chain"]] == [1, 2]
    assert all(log["response"] for log in review_logs)


def _reviewed_service(settings: Settings) -> tuple[AINewsService, ContentGenerator]:
    generator, _ = _reviewing_generator(
        settings,
        {
            "post_summary": _long_body("Пост дня"),
            "weekly_digest": _long_body("Итог недели"),
            "post_translation": _long_body_en("English edition"),
            "digest_translation": _long_body_en("English digest"),
            "editorial_review": _approval(),
        },
    )
    return AINewsService(generator.settings, Database(":memory:"), generator), generator


def _draft_metadata(service: AINewsService, draft_id: str) -> dict[str, str]:
    row = service.db.conn.execute(
        "SELECT metadata_json FROM post_drafts WHERE draft_id = ?", (draft_id,)
    ).fetchone()
    return json.loads(row["metadata_json"])


def test_regenerating_the_cover_keeps_the_review_verdict(
    settings: Settings, sample_raw_items, monkeypatch
) -> None:
    service, generator = _reviewed_service(settings)
    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-01-05")
    before = _draft_metadata(service, draft.draft_id)
    monkeypatch.setattr(generator, "generate_image", lambda *a, **k: "data:image/png;base64,QUJD")

    service.regenerate_draft_image(
        draft_id=draft.draft_id, request_id="cover-review-1", actor="moderator"
    )

    after = _draft_metadata(service, draft.draft_id)
    # The cover rebuild never touches `body_ru`, so the verdict that described it
    # stays valid and must survive.
    assert after["editorial_review_json"] == before["editorial_review_json"]
    assert after["editorial_review_ready"] == "true"


def test_regenerating_the_translation_keeps_the_review_verdict(
    settings: Settings, sample_raw_items
) -> None:
    service, _ = _reviewed_service(settings)
    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-01-05")
    before = _draft_metadata(service, draft.draft_id)

    service.regenerate_draft_translation(
        draft_id=draft.draft_id, request_id="translation-review-1", actor="moderator"
    )

    after = _draft_metadata(service, draft.draft_id)
    assert after["editorial_review_json"] == before["editorial_review_json"]
    assert after["editorial_review_verdict"] == "approve"


def test_a_digest_rebuild_without_a_review_drops_the_previous_verdict(
    settings: Settings, sample_raw_items
) -> None:
    service, generator = _reviewed_service(settings)
    week_key = "2026-08-09"
    for index, post_date in enumerate(["2026-08-03", "2026-08-04"]):
        dated = [
            replace(
                item, published_at=datetime.fromisoformat(f"{post_date}T12:00:00")
            )
            for item in sample_raw_items
        ]
        draft = service.ingest_and_prepare(dated, scheduled_post_date=post_date)
        service.moderate(
            draft_id=draft.draft_id,
            request_id=f"digest-approve-{index}",
            action="approve",
            actor="moderator",
        )
        service.publish_if_approved(draft.draft_id, post_date)

    service.build_weekly_digest(week_key, ["2026-08-03", "2026-08-04"])
    stored = json.loads(
        service.db.conn.execute(
            "SELECT metadata_json FROM weekly_summaries WHERE week_key = ?", (week_key,)
        ).fetchone()["metadata_json"]
    )
    assert stored["editorial_review_ready"] == "true"

    # A rebuild with the loop switched off must not leave the old verdict
    # standing next to a body the editor never saw.
    generator.settings = generator.settings.model_copy(
        update={"editorial_review_enabled": False}
    )
    service.build_weekly_digest(week_key, ["2026-08-03", "2026-08-04"], force_image=True)
    rebuilt = json.loads(
        service.db.conn.execute(
            "SELECT metadata_json FROM weekly_summaries WHERE week_key = ?", (week_key,)
        ).fetchone()["metadata_json"]
    )
    assert not [key for key in rebuilt if key.startswith("editorial_review")]


def test_a_custom_preset_still_runs_editorial_review(
    settings: Settings, sample_raw_items
) -> None:
    """A warm authoring preset must not skip the editor the way a failed body does."""
    service, _generator = _reviewed_service(settings)
    service.update_generation_profile(
        {
            "active_preset_id": "warm",
            "presets": [
                {
                    "id": "warm",
                    "name": "Тёплый черновик",
                    "content_provider": "deepseek",
                    "content_model": "",
                    "image_provider": "local",
                    "image_model": "",
                    "text_params": {
                        "temperature": 0.9,
                        "thinking": "enabled",
                        "max_tokens": 64,
                    },
                    "image_params": {},
                }
            ],
        },
        actor="moderator",
    )

    draft = service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date="2026-01-05"
    )

    protocol = json.loads(draft.metadata["editorial_review_json"])
    assert protocol["enabled"] is True
    logs = json.loads(draft.metadata["prompt_logs_json"])
    assert any(log["kind"] == "editorial_review" for log in logs)


def test_an_llm_refusal_leaves_the_skip_reason_on_the_draft(
    settings: Settings, sample_raw_items
) -> None:
    generator, _ = _reviewing_generator(
        settings,
        {"post_summary": None},
        translation_required=False,
    )
    service = AINewsService(generator.settings, Database(":memory:"), generator)
    draft = service.ingest_and_prepare(sample_raw_items)

    assert draft.metadata["content_generation_error"]
    assert not [key for key in draft.metadata if key.startswith("editorial_review")]

    client = TestClient(build_app(settings=generator.settings, service=service))
    pending = client.get(
        "/api/moderation/pending",
        headers={"X-Moderator-Token": generator.settings.moderator_token},
    ).json()
    item = next(item for item in pending["items"] if item["draft_id"] == draft.draft_id)

    assert item["content_generation_error"]
    assert item["editorial_review"] is None
    assert item["content_provider"] == "local"


def test_a_local_draft_carries_no_review_metadata_at_all(
    service: AINewsService, sample_raw_items
) -> None:
    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-01-05")

    assert not [key for key in draft.metadata if key.startswith("editorial_review")]


@pytest.mark.parametrize("rounds", [0, 1, 2, 3])
def test_the_round_budget_is_capped_at_three(settings: Settings, rounds: int) -> None:
    generator, calls = _reviewing_generator(
        settings,
        {"editorial_review": _revision_request(), "editorial_revision": _long_body("Правка")},
        editorial_review_max_rounds=rounds,
    )

    generator.run_editorial_review(
        _long_body("Черновик"), topic="llm_and_agents", sources=["[ru] Источник."]
    )

    assert _kinds(calls).count("editorial_review") == rounds


def test_a_round_budget_above_three_is_rejected_by_configuration() -> None:
    with pytest.raises(ValueError):
        Settings(
            sqlite_path=":memory:",
            moderator_token="test-token",
            editorial_review_max_rounds=4,
        )
