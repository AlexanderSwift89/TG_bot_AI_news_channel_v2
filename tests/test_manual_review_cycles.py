"""Extra author/editor/fact-check cycles a moderator orders on a finished post.

The loop itself is covered by `test_editorial_review.py`; what matters here is that
a moderator can spend more of it on demand, choose how much, and that the material
around the text -- translation, cover, sources, history -- stays coherent afterwards.
"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.moderation_api import build_app
from app.service import MAX_MANUAL_REVIEW_ROUNDS, AINewsService
from tests import _frontend as fe
from tests.test_editorial_review import (
    Answers,
    _approval,
    _long_body,
    _reviewing_generator,
    _revision_request,
)

AUTH = {"X-Moderator-Token": "test-token"}


def _service(settings: Settings, answers: Answers) -> tuple[AINewsService, list[dict]]:
    generator, calls = _reviewing_generator(settings, answers)
    service = AINewsService(
        settings=generator.settings, db=Database(":memory:"), generator=generator
    )
    return service, calls


def _seed_draft(service: AINewsService, body: str = "") -> str:
    """A stored draft with sources, bypassing generation so the review is isolated."""
    draft_id = "draft-under-review"
    service.db.conn.execute(
        """
        INSERT INTO post_drafts(
            draft_id, state, body_ru, body_en, image_url, source_links_json,
            created_at, moderation_deadline_at, metadata_json
        )
        VALUES(?, 'awaiting_moderation', ?, 'English edition', 'data:image/svg+xml;base64,x',
               ?, '2026-01-05T09:00:00', '2026-01-05T09:30:00', ?)
        """,
        (
            draft_id,
            body or _long_body("Первая редакция"),
            json.dumps(
                [
                    {"title": "OpenAI ships an agent runtime", "url": "https://e.com/1",
                     "language": "en"},
                    {"title": "Нейросети в поддержке: практика", "url": "https://e.ru/2",
                     "language": "ru"},
                ],
                ensure_ascii=False,
            ),
            json.dumps({"topic": "llm_and_agents"}, ensure_ascii=False),
        ),
    )
    service.db.conn.commit()
    return draft_id


def _stored(service: AINewsService, draft_id: str) -> dict:
    row = service.db.conn.execute(
        "SELECT body_ru, body_en, image_url, source_links_json, metadata_json "
        "FROM post_drafts WHERE draft_id = ?",
        (draft_id,),
    ).fetchone()
    return {
        "body_ru": row["body_ru"],
        "body_en": row["body_en"],
        "image_url": row["image_url"],
        "source_links_json": row["source_links_json"],
        "metadata": json.loads(row["metadata_json"]),
    }


def test_a_moderator_spends_the_number_of_cycles_they_asked_for(settings: Settings) -> None:
    """Three requested rounds are three editor passes, not the configured budget of two."""
    service, calls = _service(
        settings,
        {
            ("editorial_review", 1): _revision_request("мало конкретики"),
            ("editorial_review", 2): _revision_request("всё ещё общо"),
            ("editorial_review", 3): _approval(),
            "editorial_revision": _long_body("Переписанная редакция"),
            "post_translation": "Reviewed English edition",
        },
    )
    draft_id = _seed_draft(service)

    result = service.review_draft_again(
        draft_id=draft_id, request_id="req-1", actor="moderator", rounds=3
    )

    assert result["rounds"] == 3
    assert [c["round"] for c in calls if c["kind"] == "editorial_review"] == [1, 2, 3]
    assert result["verdict"] == "approve"
    assert service.settings.editorial_review_max_rounds == 2, "the request outran the budget"


def test_one_cycle_is_one_pass(settings: Settings) -> None:
    service, calls = _service(settings, {"editorial_review": _approval()})
    draft_id = _seed_draft(service)

    result = service.review_draft_again(
        draft_id=draft_id, request_id="req-1", actor="moderator", rounds=1
    )

    assert result["rounds"] == 1
    assert len([c for c in calls if c["kind"] == "editorial_review"]) == 1


def test_a_cycle_gives_a_stored_draft_its_orphaned_title_back(settings: Settings) -> None:
    # Stored before `headline-title-case-v1`: the fallback name over the real title.
    stored = (
        "LLM и агенты: Что меняется в теме сегодня\n\n"
        "контроль и ответственность в эпоху автономного ИИ\n\n"
        + _long_body("Вводный абзац.").split("\n\n", 1)[1]
    )
    service, calls = _service(settings, {"editorial_review": _approval()})
    draft_id = _seed_draft(service, stored)

    service.review_draft_again(draft_id=draft_id, request_id="req-1", actor="moderator", rounds=1)

    editor_read = next(str(c["user_prompt"]) for c in calls if c["kind"] == "editorial_review")
    assert "LLM и агенты: контроль и ответственность в эпоху автономного ИИ" in editor_read
    body = _stored(service, draft_id)["body_ru"]
    assert body.splitlines()[0] == "LLM и агенты: контроль и ответственность в эпоху автономного ИИ"
    assert "Что меняется в теме сегодня" not in body


def test_the_revised_text_replaces_the_stored_russian_edition(settings: Settings) -> None:
    service, _ = _service(
        settings,
        {
            ("editorial_review", 1): _revision_request(),
            ("editorial_review", 2): _approval(),
            "editorial_revision": _long_body("Переписанная редакция"),
            "post_translation": "Reviewed English edition",
        },
    )
    draft_id = _seed_draft(service)

    result = service.review_draft_again(
        draft_id=draft_id, request_id="req-1", actor="moderator", rounds=2
    )
    stored = _stored(service, draft_id)

    assert result["body_changed"] is True
    assert "Переписанная редакция" in stored["body_ru"]
    # Russian is the source of truth, so the English edition follows it. The stored
    # text is padded to the minimum length, so it starts with -- rather than equals --
    # what the provider returned. The translator reattaches the English rubric prefix.
    assert stored["body_en"].startswith("LLM and agents: Reviewed English edition")


def test_the_cover_and_the_sources_are_left_alone(settings: Settings) -> None:
    """The review revises text; it is not a new selection of material."""
    service, calls = _service(
        settings,
        {
            ("editorial_review", 1): _revision_request(),
            ("editorial_review", 2): _approval(),
            "editorial_revision": _long_body("Переписанная редакция"),
            "post_translation": "Reviewed English edition",
        },
    )
    draft_id = _seed_draft(service)
    before = _stored(service, draft_id)

    service.review_draft_again(
        draft_id=draft_id, request_id="req-1", actor="moderator", rounds=2
    )
    after = _stored(service, draft_id)

    assert after["image_url"] == before["image_url"]
    assert [link["url"] for link in json.loads(after["source_links_json"])] == [
        link["url"] for link in json.loads(before["source_links_json"])
    ]
    assert "image_generation" not in [c["kind"] for c in calls]


def test_an_unchanged_text_is_reported_as_unchanged(settings: Settings) -> None:
    """An editor who approves at once leaves the post exactly as it was."""
    service, _ = _service(settings, {"editorial_review": _approval()})
    draft_id = _seed_draft(service)
    before = _stored(service, draft_id)

    result = service.review_draft_again(
        draft_id=draft_id, request_id="req-1", actor="moderator", rounds=2
    )

    assert result["body_changed"] is False
    # The stored text is normalised (trailing whitespace trimmed), never rewritten.
    assert _stored(service, draft_id)["body_ru"].strip() == before["body_ru"].strip()


def test_the_fact_checker_joins_the_cycle_when_the_editor_doubts_the_sourcing(
    settings: Settings,
) -> None:
    """A manual run starts at round one, so the grounding pass is eligible again."""
    grounding_doubt = json.dumps(
        {
            "verdict": "revise",
            "scores": {"grounding": 2},
            "issues": [
                {
                    "criterion": "grounding",
                    "severity": "major",
                    "problem": "утверждение не подтверждено источниками",
                    "fix": "убрать или подтвердить",
                }
            ],
        },
        ensure_ascii=False,
    )
    service, calls = _service(
        settings,
        {
            ("editorial_review", 1): grounding_doubt,
            ("editorial_review", 2): _approval(),
            "editorial_fact_check": json.dumps(
                {"claims": [], "advisory_notes": ["сомнение вне источников"]},
                ensure_ascii=False,
            ),
            "editorial_revision": _long_body("Переписанная редакция"),
            "post_translation": "Reviewed English edition",
        },
    )
    draft_id = _seed_draft(service)

    result = service.review_draft_again(
        draft_id=draft_id, request_id="req-1", actor="moderator", rounds=2
    )

    assert result["fact_check_ran"] is True
    assert "editorial_fact_check" in [c["kind"] for c in calls]


def test_the_fact_checker_reads_the_sources_the_post_was_written_from(
    settings: Settings,
) -> None:
    service, calls = _service(
        settings,
        {
            ("editorial_review", 1): _approval(),
            "post_translation": "Reviewed English edition",
        },
    )
    draft_id = _seed_draft(service)

    service.review_draft_again(
        draft_id=draft_id, request_id="req-1", actor="moderator", rounds=1
    )

    editor_prompt = next(c["user_prompt"] for c in calls if c["kind"] == "editorial_review")
    assert "OpenAI ships an agent runtime" in editor_prompt
    assert "Нейросети в поддержке" in editor_prompt


def test_the_total_of_manual_cycles_accumulates_across_requests(settings: Settings) -> None:
    """`editorial_review_rounds` is the last run; the moderator also sees the total."""
    service, _ = _service(settings, {"editorial_review": _approval()})
    draft_id = _seed_draft(service)

    service.review_draft_again(draft_id=draft_id, request_id="a", actor="m", rounds=1)
    service.review_draft_again(draft_id=draft_id, request_id="b", actor="m", rounds=1)

    assert _stored(service, draft_id)["metadata"]["editorial_review_manual_cycles"] == "2"


def test_every_run_is_recorded_in_the_decision_history(settings: Settings) -> None:
    service, _ = _service(settings, {"editorial_review": _approval()})
    draft_id = _seed_draft(service)

    service.review_draft_again(
        draft_id=draft_id, request_id="req-1", actor="moderator_web_user", rounds=2
    )

    rows = service.db.conn.execute(
        "SELECT action, actor FROM moderation_events WHERE draft_id = ?", (draft_id,)
    ).fetchall()
    assert [(r["action"], r["actor"]) for r in rows] == [("review", "moderator_web_user")]


def test_repeating_a_request_id_does_not_spend_more_cycles(settings: Settings) -> None:
    service, calls = _service(settings, {"editorial_review": _approval()})
    draft_id = _seed_draft(service)

    service.review_draft_again(draft_id=draft_id, request_id="same", actor="m", rounds=1)
    first = len([c for c in calls if c["kind"] == "editorial_review"])
    service.review_draft_again(draft_id=draft_id, request_id="same", actor="m", rounds=1)

    assert len([c for c in calls if c["kind"] == "editorial_review"]) == first


@pytest.mark.parametrize("rounds", [0, -1, MAX_MANUAL_REVIEW_ROUNDS + 1])
def test_a_round_count_outside_the_ceiling_is_refused(settings: Settings, rounds: int) -> None:
    service, calls = _service(settings, {"editorial_review": _approval()})
    draft_id = _seed_draft(service)

    with pytest.raises(ValueError, match="review rounds must be"):
        service.review_draft_again(
            draft_id=draft_id, request_id="req-1", actor="m", rounds=rounds
        )
    assert not calls, "a refused request spends no provider call"


def test_a_provider_without_an_editor_is_refused_rather_than_faked(
    settings: Settings,
) -> None:
    """The offline path has no critic, and a silent no-op would read as a pass."""
    service = AINewsService(
        settings=settings, db=Database(":memory:"), generator=ContentGenerator(settings=settings)
    )
    draft_id = _seed_draft(service)

    with pytest.raises(ValueError, match="needs a DeepSeek or GigaChat provider"):
        service.review_draft_again(
            draft_id=draft_id, request_id="req-1", actor="m", rounds=1
        )


def test_the_review_switch_being_off_is_refused(settings: Settings) -> None:
    generator, _ = _reviewing_generator(
        settings, {"editorial_review": _approval()}, editorial_review_enabled=False
    )
    service = AINewsService(
        settings=generator.settings, db=Database(":memory:"), generator=generator
    )
    draft_id = _seed_draft(service)

    with pytest.raises(ValueError, match="editorial review is disabled"):
        service.review_draft_again(
            draft_id=draft_id, request_id="req-1", actor="m", rounds=1
        )


def test_a_failed_translation_keeps_the_reviewed_russian_text(settings: Settings) -> None:
    """The reviewed edition is already earned; a translation failure must not undo it."""
    service, _ = _service(
        settings,
        {
            ("editorial_review", 1): _revision_request(),
            ("editorial_review", 2): _approval(),
            "editorial_revision": _long_body("Переписанная редакция"),
            "post_translation": None,
        },
    )
    draft_id = _seed_draft(service)

    result = service.review_draft_again(
        draft_id=draft_id, request_id="req-1", actor="m", rounds=2
    )
    stored = _stored(service, draft_id)

    assert "Переписанная редакция" in stored["body_ru"]
    assert stored["body_en"] == "English edition", "the previous translation is kept"
    assert result["translation_error"], "the moderator is told the edition is behind"


def test_the_prompt_log_keeps_the_earlier_history(settings: Settings) -> None:
    service, _ = _service(settings, {"editorial_review": _approval()})
    draft_id = _seed_draft(service)
    service.db.conn.execute(
        "UPDATE post_drafts SET metadata_json = ? WHERE draft_id = ?",
        (
            json.dumps(
                {
                    "topic": "llm_and_agents",
                    "prompt_logs_json": json.dumps([{"kind": "post_summary"}]),
                },
                ensure_ascii=False,
            ),
            draft_id,
        ),
    )
    service.db.conn.commit()

    service.review_draft_again(draft_id=draft_id, request_id="req-1", actor="m", rounds=1)

    logs = json.loads(_stored(service, draft_id)["metadata"]["prompt_logs_json"])
    kinds = [entry["kind"] for entry in logs]
    assert kinds[0] == "post_summary", "the generation history survives"
    assert "editorial_review" in kinds


# --- HTTP surface -----------------------------------------------------------


def _client(settings: Settings, answers: Answers) -> tuple[TestClient, AINewsService]:
    service, _ = _service(settings, answers)
    return TestClient(build_app(service.settings, service)), service


def test_the_endpoint_requires_a_moderator(settings: Settings) -> None:
    client, service = _client(settings, {"editorial_review": _approval()})
    draft_id = _seed_draft(service)

    assert client.post(f"/api/moderation/{draft_id}/review", json={"rounds": 1}).status_code == 401


def test_the_endpoint_runs_the_requested_cycles(settings: Settings) -> None:
    client, service = _client(
        settings,
        {
            ("editorial_review", 1): _revision_request(),
            ("editorial_review", 2): _approval(),
            "editorial_revision": _long_body("Переписанная редакция"),
            "post_translation": "Reviewed English edition",
        },
    )
    draft_id = _seed_draft(service)

    response = client.post(
        f"/api/moderation/{draft_id}/review", json={"rounds": 2}, headers=AUTH
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["action"] == "review"
    assert payload["rounds"] == 2
    assert payload["body_changed"] is True
    assert "Переписанная редакция" in payload["body_ru"]


def test_the_endpoint_defaults_to_a_single_cycle(settings: Settings) -> None:
    client, service = _client(settings, {"editorial_review": _approval()})
    draft_id = _seed_draft(service)

    payload = client.post(f"/api/moderation/{draft_id}/review", json={}, headers=AUTH).json()

    assert payload["rounds"] == 1


@pytest.mark.parametrize("rounds", [0, MAX_MANUAL_REVIEW_ROUNDS + 1])
def test_the_endpoint_refuses_a_round_count_outside_the_ceiling(
    settings: Settings, rounds: int
) -> None:
    client, service = _client(settings, {"editorial_review": _approval()})
    draft_id = _seed_draft(service)

    response = client.post(
        f"/api/moderation/{draft_id}/review", json={"rounds": rounds}, headers=AUTH
    )

    assert response.status_code == 422


def test_the_endpoint_reports_a_missing_editor_as_a_conflict(settings: Settings) -> None:
    service = AINewsService(
        settings=settings, db=Database(":memory:"), generator=ContentGenerator(settings=settings)
    )
    client = TestClient(build_app(settings, service))
    draft_id = _seed_draft(service)

    response = client.post(
        f"/api/moderation/{draft_id}/review", json={"rounds": 1}, headers=AUTH
    )

    assert response.status_code == 409
    assert "DeepSeek or GigaChat" in response.json()["detail"]


# --- Console ----------------------------------------------------------------


REVIEW_I18N_KEYS = (
    "action.reviewAgain",
    "review.group",
    "reviewAgain.title",
    "reviewAgain.rounds",
    "reviewAgain.hint",
    "reviewAgain.digestHint",
    "reviewAgain.range",
    "reviewAgain.running",
    "reviewAgain.revised",
    "reviewAgain.unchanged",
    "reviewAgain.factCheck",
    "reviewAgain.translationBehind",
    "reviewAgain.failed",
    "reviewAgain.digestDone",
)


def _index_html() -> str:
    return fe.document()


@pytest.mark.parametrize("language", ["ru", "en"])
def test_every_review_label_is_translated(language: str) -> None:
    html = _index_html()
    start = html.index(f"{language}: {{", html.index("const I18N"))
    block = html[start : html.index("\n      },", start)]

    missing = [key for key in REVIEW_I18N_KEYS if f'"{key}"' not in block]

    assert not missing, f"{language} is missing: {missing}"


def test_the_console_offers_a_rounds_field_next_to_the_button() -> None:
    """The count is the moderator's to choose, so it is a field, not a fixed action."""
    html = _index_html()

    assert 'id="reviewRoundsInput"' in html
    assert 'id="reviewAgainBtn"' in html
    assert 'type="number" min="1" max="5"' in html
    # The hint is tied to the field for a screen reader, not merely placed beside it.
    assert 'aria-describedby="reviewAgainStatus"' in html


def test_the_console_ceiling_matches_the_server_ceiling() -> None:
    """Two ceilings that can drift apart would refuse a value the console offered."""
    html = _index_html()

    assert f"const MAX_REVIEW_ROUNDS = {MAX_MANUAL_REVIEW_ROUNDS};" in html
    assert f'max="{MAX_MANUAL_REVIEW_ROUNDS}"' in html


def test_the_console_checks_the_count_before_spending_a_request() -> None:
    html = _index_html()
    start = html.index("async function runExtraReviewCycles()")
    body = html[start : html.index("async function submitModeration", start)]

    # A whole number only: `parseInt` sent "2.5" as 2 (form-input-contracts-v1).
    assert "parseIntegerField(reviewRoundsInput.value, { min: 1, max: MAX_REVIEW_ROUNDS })" in body
    assert "Number.parseInt" not in body
    assert 't("reviewAgain.range"' in body
    # A long wait needs saying before it starts, not after.
    assert 't("reviewAgain.running"' in body


def test_the_button_follows_the_allowed_actions() -> None:
    html = _index_html()

    assert '[reviewAgainBtn, "review"],' in html
    assert '[digestReviewAgainBtn, "review"],' in html
    # The field is disabled with its button, as the schedule field is with its own
    # -- and under «Все владельцы (обзор)», which decides nothing (OR-6).
    assert 'const reviewDisabled = actionInFlight || overview || !actions.has("review");' in html


def test_the_digest_workspace_offers_the_same_control() -> None:
    html = _index_html()

    assert 'id="digestReviewRoundsInput"' in html
    assert 'id="digestReviewAgainBtn"' in html
    assert "async function runExtraDigestReviewCycles()" in html
