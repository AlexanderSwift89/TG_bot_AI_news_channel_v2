"""A renamed topic is a new topic, and the archive keeps its own.

Change `topic-rename-new-entity-v1` (owner remark OR-4, product decision 13).
A new Russian name makes a new rubric with a new identifier, so a slug alone
no longer says which rubric a draft was written under. These tests pin what
the model is told about the rubric: its name, never its identifier.
"""

from __future__ import annotations

import json

from app.content_generation import WEEKLY_DIGEST_TOPIC, ContentGenerator
from app.service import AINewsService
from app.topic_plan import validate_plan_payload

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
