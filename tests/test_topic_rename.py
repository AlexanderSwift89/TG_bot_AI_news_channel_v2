"""A renamed topic is a new topic, and the archive keeps its own.

Change `topic-rename-new-entity-v1` (owner remark OR-4, product decision 13).
A new Russian name makes a new rubric with a new identifier, so a slug alone
no longer says which rubric a draft was written under. These tests pin what
the model is told about the rubric -- its name, never its identifier -- and
which rubric an action on an existing draft runs under: the pair (slug,
Russian name) resolves to the live definition when the owner's plan still
holds it, and to the draft's own snapshot otherwise.
"""

from __future__ import annotations

import json

import pytest

from app.content_generation import WEEKLY_DIGEST_TOPIC, ContentGenerator
from app.db import Database
from app.material import TOPIC_KEYWORDS_METADATA_KEY
from app.service import AINewsService
from app.topic_plan import (
    TopicDefinition,
    TopicSnapshot,
    draft_topic_definition,
    pin_topic,
    topic_snapshot,
    validate_plan_payload,
)

# 2026-09-07 is a Monday; the plan below puts `ai_ethics` on it.
MONDAY = "2026-09-07"


def plan_payload() -> dict[str, object]:
    return {
        "topics": [
            {
                "slug": "ai_ethics",
                "label_ru": "Этика ИИ",
                "label_en": "AI ethics",
                "keywords": ["ethics", "bias"],
            },
            {
                "slug": "ai_hardware",
                "label_ru": "Железо для ИИ",
                "label_en": "AI hardware",
                "keywords": ["gpu", "npu"],
            },
        ],
        "schedule": {
            "0": "ai_ethics",
            "1": "ai_hardware",
            "2": "ai_ethics",
            "3": "ai_hardware",
            "4": "ai_ethics",
        },
    }


def _metadata(service: AINewsService, draft_id: str) -> dict[str, str]:
    row = service.db.conn.execute(
        "SELECT metadata_json FROM post_drafts WHERE draft_id = ?", (draft_id,)
    ).fetchone()
    return json.loads(row["metadata_json"])


# --- The cover prompt names the topic ----------------------------------------


def test_the_local_cover_prompt_names_the_topic(service: AINewsService, sample_raw_items) -> None:
    service.update_topic_plan(plan_payload(), actor="moderator")

    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date=MONDAY)

    metadata = _metadata(service, draft.draft_id)
    assert metadata["topic"] == "ai_ethics"
    assert "Тема: Этика ИИ." in metadata["image_prompt"]
    assert "ai_ethics" not in metadata["image_prompt"]


def test_the_art_director_is_told_the_topic_name(settings, monkeypatch) -> None:
    generator = ContentGenerator(settings=settings)
    generator.set_topic_catalogue(validate_plan_payload(plan_payload()))
    monkeypatch.setattr(generator, "resolve_content_provider", lambda: "deepseek")
    captured: dict[str, object] = {}

    def fake_complete(**kwargs):
        captured.update(kwargs)
        return "an editorial illustration"

    monkeypatch.setattr(generator, "_complete_text", fake_complete)

    generator._generate_image_prompt_via_llm(post_text="Этика ИИ: заголовок", topic="ai_ethics")

    assert captured["kind"] == "image_prompt"
    assert str(captured["user_prompt"]).startswith("Тема статьи: Этика ИИ\n")
    assert "ai_ethics" not in str(captured["user_prompt"])


def test_the_digest_cover_prompt_names_the_weekly_digest(settings) -> None:
    generator = ContentGenerator(settings=settings)

    generator.generate_image("Недельный дайджест: неделя агентов", topic=WEEKLY_DIGEST_TOPIC)

    assert generator.last_image_prompt is not None
    assert "Тема: недельный AI-дайджест." in generator.last_image_prompt
    assert WEEKLY_DIGEST_TOPIC not in generator.last_image_prompt


# --- The rubric an existing draft is rewritten under -------------------------


def renamed_plan() -> dict[str, object]:
    """`plan_payload()` after the moderator renamed «Этика ИИ» to «Этика и право».

    A new Russian name is a new rubric (decision 13): the console derived a new
    identifier for it, moved the days over, and `ai_ethics` left the plan.
    """

    payload = plan_payload()
    payload["topics"][0] = {
        "slug": "etika_i_pravo",
        "label_ru": "Этика и право",
        "label_en": "Ethics and law",
        "keywords": ["law"],
    }
    payload["schedule"] = {
        "0": "etika_i_pravo",
        "1": "ai_hardware",
        "2": "etika_i_pravo",
        "3": "ai_hardware",
        "4": "etika_i_pravo",
    }
    return payload


def _today(service: AINewsService) -> str:
    # A regeneration reads the stored corpus of the day it is for, and the
    # fixture's articles are published now -- so the day has to be today.
    return service._resolve_local_now(None).date().isoformat()


def _draft_of_today(service: AINewsService, sample_raw_items, topic: str = "ai_ethics"):
    return service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date=_today(service), topic=topic
    )


def _regenerate(service: AINewsService, draft_id: str, request_id: str) -> str:
    result = service.moderate_with_result(
        draft_id, request_id=request_id, action="regenerate", actor="moderator"
    )
    assert result["effective_draft_id"] != draft_id
    return str(result["effective_draft_id"])


def _body(service: AINewsService, draft_id: str) -> str:
    return service.db.conn.execute(
        "SELECT body_ru FROM post_drafts WHERE draft_id = ?", (draft_id,)
    ).fetchone()["body_ru"]


def _assert_owner_plan_in_force(service: AINewsService) -> None:
    """Whatever an action pinned, the generator answers by the owner's plan again."""

    assert service.generator.topic_catalogue is service.editorial_for(service.admin_account_id).plan


def test_a_new_draft_freezes_the_rubric_vocabulary(service: AINewsService, sample_raw_items) -> None:
    service.update_topic_plan(plan_payload(), actor="moderator")

    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date=MONDAY)

    metadata = _metadata(service, draft.draft_id)
    assert json.loads(metadata[TOPIC_KEYWORDS_METADATA_KEY]) == ["ethics", "bias"]


def test_a_regeneration_after_a_rename_keeps_the_drafts_rubric(
    service: AINewsService, sample_raw_items
) -> None:
    service.update_topic_plan(plan_payload(), actor="moderator")
    draft = _draft_of_today(service, sample_raw_items)
    service.update_topic_plan(renamed_plan(), actor="moderator")

    new_id = _regenerate(service, draft.draft_id, "regen-after-rename")

    metadata = _metadata(service, new_id)
    assert metadata["topic"] == "ai_ethics"
    assert metadata["topic_label"] == "Этика ИИ"
    assert metadata["topic_label_en"] == "AI ethics"
    assert json.loads(metadata[TOPIC_KEYWORDS_METADATA_KEY]) == ["ethics", "bias"]
    # The post is written under the old name, and the sources were chosen by
    # the old vocabulary -- not by «Этика и право» and not by a bare slug.
    assert _body(service, new_id).startswith("Этика ИИ")
    selection = [
        entry for entry in json.loads(metadata["prompt_logs_json"]) if entry["kind"] == "topic_selection"
    ]
    assert selection and "keywords=ethics, bias" in selection[-1]["user_prompt"]
    _assert_owner_plan_in_force(service)


def test_a_keyword_fix_of_a_live_rubric_reaches_the_regeneration(
    service: AINewsService, sample_raw_items
) -> None:
    """The same slug with the same Russian name is the same rubric: its current
    vocabulary and English name apply, even to a draft written before the fix."""

    service.update_topic_plan(plan_payload(), actor="moderator")
    draft = _draft_of_today(service, sample_raw_items)
    fixed = plan_payload()
    fixed["topics"][0]["keywords"] = ["fairness", "ai"]
    fixed["topics"][0]["label_en"] = "Ethics of AI"
    # Case and repeated spaces do not make a new name.
    fixed["topics"][0]["label_ru"] = "этика  ИИ"
    service.update_topic_plan(fixed, actor="moderator")

    new_id = _regenerate(service, draft.draft_id, "regen-after-keyword-fix")

    metadata = _metadata(service, new_id)
    assert metadata["topic"] == "ai_ethics"
    assert metadata["topic_label"] == "этика  ИИ"
    assert metadata["topic_label_en"] == "Ethics of AI"
    assert json.loads(metadata[TOPIC_KEYWORDS_METADATA_KEY]) == ["fairness", "ai"]
    _assert_owner_plan_in_force(service)


def test_a_slug_taken_by_another_rubric_does_not_lend_it_its_vocabulary(
    service: AINewsService, sample_raw_items
) -> None:
    service.update_topic_plan(plan_payload(), actor="moderator")
    draft = _draft_of_today(service, sample_raw_items)
    taken = plan_payload()
    taken["topics"][0] = {
        "slug": "ai_ethics",
        "label_ru": "Этика данных",
        "label_en": "Data ethics",
        "keywords": ["privacy"],
    }
    service.update_topic_plan(taken, actor="moderator")

    new_id = _regenerate(service, draft.draft_id, "regen-slug-taken")

    metadata = _metadata(service, new_id)
    assert metadata["topic_label"] == "Этика ИИ"
    assert metadata["topic_label_en"] == "AI ethics"
    assert json.loads(metadata[TOPIC_KEYWORDS_METADATA_KEY]) == ["ethics", "bias"]


def test_a_legacy_draft_without_a_vocabulary_falls_back_to_the_configuration(
    service: AINewsService, sample_raw_items
) -> None:
    """A draft generated before `topic_keywords_json` existed, whose slug another
    rubric took since: the configured words of that slug, never the new rubric's."""

    draft = _draft_of_today(service, sample_raw_items, topic="llm_and_agents")
    metadata = _metadata(service, draft.draft_id)
    assert metadata["topic_label"] == "LLM и агенты"
    metadata.pop(TOPIC_KEYWORDS_METADATA_KEY, None)
    service.db.conn.execute(
        "UPDATE post_drafts SET metadata_json = ? WHERE draft_id = ?",
        (json.dumps(metadata, ensure_ascii=False), draft.draft_id),
    )
    service.db.conn.commit()
    taken = plan_payload()
    taken["topics"][0] = {
        "slug": "llm_and_agents",
        "label_ru": "Агенты в продакшене",
        "label_en": "Agents in production",
        "keywords": ["production"],
    }
    taken["schedule"] = {str(day): "llm_and_agents" for day in range(5)}
    service.update_topic_plan(taken, actor="moderator")

    new_id = _regenerate(service, draft.draft_id, "regen-legacy")

    regenerated = _metadata(service, new_id)
    assert regenerated["topic_label"] == "LLM и агенты"
    assert json.loads(regenerated[TOPIC_KEYWORDS_METADATA_KEY]) == service.settings.topic_keywords[
        "llm_and_agents"
    ]


@pytest.fixture()
def reviewing_service(settings) -> AINewsService:
    reviewing = settings.model_copy(update={"editorial_review_enabled": True})
    return AINewsService(
        settings=reviewing,
        db=Database(reviewing.sqlite_path),
        generator=ContentGenerator(settings=reviewing),
    )


def test_extra_review_rounds_run_under_the_drafts_rubric(
    reviewing_service: AINewsService, sample_raw_items, monkeypatch
) -> None:
    service = reviewing_service
    service.update_topic_plan(plan_payload(), actor="moderator")
    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date=MONDAY)
    service.update_topic_plan(renamed_plan(), actor="moderator")
    seen: dict[str, object] = {}

    # The loop's other inputs (its evidence, the knowledge sheet, the entering
    # author) are not what this test is about.
    def spy(body, *, topic, sources, digest=False, max_rounds=None, moderator_notes=None, **_inputs):
        seen["label"] = service.generator.topic_label(topic)
        seen["keywords"] = service.generator.topic_keywords(topic)
        service.generator.last_editorial_review = {
            "enabled": True, "rounds": 1, "verdict": "approve", "ready": True,
        }
        return body

    monkeypatch.setattr(service.generator, "resolve_review_provider", lambda: "deepseek")
    monkeypatch.setattr(service.generator, "run_editorial_review", spy)

    service.drafts.review_draft_again(draft.draft_id, "review-after-rename", "moderator", rounds=1)

    assert seen == {"label": "Этика ИИ", "keywords": ["ethics", "bias"]}
    _assert_owner_plan_in_force(service)


def test_a_new_cover_after_a_rename_is_drawn_for_the_drafts_rubric(
    service: AINewsService, sample_raw_items
) -> None:
    service.update_topic_plan(plan_payload(), actor="moderator")
    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date=MONDAY)
    service.update_topic_plan(renamed_plan(), actor="moderator")

    service.drafts.regenerate_draft_image(draft.draft_id, "cover-after-rename", "moderator")

    assert "Тема: Этика ИИ." in _metadata(service, draft.draft_id)["image_prompt"]
    _assert_owner_plan_in_force(service)


def test_the_pinned_rubric_is_dropped_after_an_error(service: AINewsService) -> None:
    service.update_topic_plan(renamed_plan(), actor="moderator")
    plan = service.editorial.plan
    service.editorial.apply_to(service.generator)
    snapshot = TopicSnapshot("ai_ethics", "Этика ИИ", "AI ethics", ("ethics",))

    with pytest.raises(RuntimeError, match="provider failed"):
        with service.generator.pinned_topic(snapshot) as pinned:
            assert pinned is not None
            assert service.generator.topic_label("ai_ethics") == "Этика ИИ"
            assert service.generator.topic_keywords("ai_ethics") == ["ethics"]
            # The rest of the owner's plan stays in force while the rubric is pinned.
            assert service.generator.topic_label("etika_i_pravo") == "Этика и право"
            raise RuntimeError("provider failed")

    assert service.generator.topic_catalogue is plan


def test_a_live_rubric_pins_nothing(service: AINewsService) -> None:
    service.update_topic_plan(plan_payload(), actor="moderator")
    plan = service.editorial.plan
    service.editorial.apply_to(service.generator)
    snapshot = TopicSnapshot("ai_ethics", "Этика ИИ", "AI ethics", ("stale",))

    with service.generator.pinned_topic(snapshot) as pinned:
        assert pinned is None
        assert service.generator.topic_catalogue is plan
        assert service.generator.topic_keywords("ai_ethics") == ["ethics", "bias"]


# --- The snapshot and the rule, as pure functions ------------------------------


def test_the_snapshot_is_read_from_the_draft_metadata() -> None:
    snapshot = topic_snapshot(
        {
            "topic": "ai_ethics",
            "topic_label": "Этика ИИ",
            "topic_label_en": "",
            TOPIC_KEYWORDS_METADATA_KEY: '["ethics", " bias ", "", 7]',
        }
    )

    assert snapshot == TopicSnapshot("ai_ethics", "Этика ИИ", "Этика ИИ", ("ethics", "bias"))


@pytest.mark.parametrize(
    "metadata",
    [
        None,
        {},
        {"topic": "ai_ethics"},
        {"topic_label": "Этика ИИ"},
        {"topic": "", "topic_label": "Этика ИИ"},
    ],
)
def test_a_draft_older_than_the_label_snapshot_has_no_snapshot(metadata) -> None:
    assert topic_snapshot(metadata) is None


@pytest.mark.parametrize("raw", [None, "not json", '{"a": 1}', "7"])
def test_an_absent_or_unreadable_vocabulary_is_not_an_empty_one(raw) -> None:
    metadata = {"topic": "ai_ethics", "topic_label": "Этика ИИ"}
    if raw is not None:
        metadata[TOPIC_KEYWORDS_METADATA_KEY] = raw

    snapshot = topic_snapshot(metadata)

    assert snapshot is not None and snapshot.keywords is None


def test_the_rule_resolves_a_rubric_by_slug_and_russian_name(settings) -> None:
    plan = validate_plan_payload(plan_payload())
    frozen = TopicSnapshot("ai_ethics", "Этика ИИ", "AI ethics", ("ethics",))

    # No snapshot, or the same pair in the plan (case and spaces aside): live.
    assert draft_topic_definition(None, plan, settings) is None
    assert draft_topic_definition(frozen, plan, settings) is None
    assert (
        draft_topic_definition(
            TopicSnapshot("ai_ethics", " ЭТИКА   ии ", "AI ethics", None), plan, settings
        )
        is None
    )
    # Renamed away, or the slug held by another name: the snapshot.
    renamed = validate_plan_payload(renamed_plan())
    pinned = draft_topic_definition(frozen, renamed, settings)
    assert pinned is not None
    assert (pinned.slug, pinned.label_ru, pinned.label_en, pinned.keywords) == (
        "ai_ethics", "Этика ИИ", "AI ethics", ["ethics"],
    )
    legacy = TopicSnapshot("llm_and_agents", "LLM и агенты", "LLM and agents", None)
    pinned = draft_topic_definition(legacy, plan, settings)
    assert pinned is not None
    assert pinned.keywords == settings.topic_keywords["llm_and_agents"]
    assert draft_topic_definition(frozen, None, settings) is not None


def test_pinning_replaces_one_rubric_and_keeps_the_rest_of_the_plan() -> None:
    plan = validate_plan_payload(plan_payload())
    definition = TopicDefinition("ai_hardware", "Железо", "Hardware", ["tpu"])

    pinned = pin_topic(plan, definition)

    assert [topic.slug for topic in pinned.topics] == ["ai_ethics", "ai_hardware"]
    assert pinned.definition("ai_hardware") is definition
    assert pinned.schedule == plan.schedule
    assert plan.definition("ai_hardware").keywords == ["gpu", "npu"], "the owner's plan is not mutated"
    alone = pin_topic(None, definition)
    assert alone.topics == [definition] and alone.schedule == {}
