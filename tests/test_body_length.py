"""The article's length range «от и до»: the owner's setting, a one-off range, the frozen range.

`openspec/changes/post-body-length-range-v1`, `app/body_length.py`. The range
used to be the `.env` pair for the whole instance, and two system prompts
quoted 900-1400 as a literal.
"""

from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.body_length import (
    BODY_LENGTH_METADATA_KEY,
    MAX_BODY_CHARS_CEILING,
    MIN_BODY_CHARS_FLOOR,
    MIN_BODY_LENGTH_GAP,
    BodyLength,
    block_paragraphs,
    en_body_length,
    from_metadata,
    normalize_body_length,
)
from app.config import Settings
from app.content_generation import ContentGenerator, chat_completion_timeout_seconds
from app.editorial_review import length_blockers
from app.generation_profile import default_preset
from app.moderation_api import build_app
from app.prompts import POST_SUMMARY, WEEKLY_DIGEST
from app.service import AINewsService

AUTH = {"X-Moderator-Token": "test-token"}


def _monday(service: AINewsService) -> datetime:
    return datetime(2026, 10, 19, 7, 0, tzinfo=ZoneInfo(service.settings.timezone))


@pytest.fixture()
def moderator_id(service: AINewsService) -> str:
    account_id = new_account_id()
    service.db.insert_account(
        account_id=account_id,
        login="length.editor",
        role=ROLE_MODERATOR,
        password_hash=hash_password("length-editor-pass"),
        email="length.editor@ainewsdesk.ru",
    )
    return account_id


# --- The bounds ---------------------------------------------------------------


@pytest.mark.parametrize("pair", [(600, 900), (900, 1400), (2000, 2600), (4700, 5000)])
def test_a_range_inside_the_bounds_is_accepted(pair: tuple[int, int]) -> None:
    length = normalize_body_length(*pair)
    assert (length.min_chars, length.max_chars) == pair


@pytest.mark.parametrize(
    "pair",
    [(599, 1400), (900, 5001), (1000, 1299), (1400, 900), ("много", 1400), (True, 1400)],
)
def test_a_range_outside_the_bounds_is_refused(pair) -> None:
    with pytest.raises(ValueError, match="^body length must"):
        normalize_body_length(*pair)


def test_the_bounds_are_the_owners_decision() -> None:
    assert (MIN_BODY_CHARS_FLOOR, MAX_BODY_CHARS_CEILING, MIN_BODY_LENGTH_GAP) == (600, 5000, 300)


def test_a_long_range_grows_by_paragraphs_not_by_blocks() -> None:
    assert block_paragraphs(BodyLength(900, 1400)) == 1
    assert block_paragraphs(BodyLength(2500, 3500)) == 2
    assert block_paragraphs(BodyLength(4700, 5000)) == 3
    prompt = POST_SUMMARY.build_user(
        items=[], topic_label="LLM и агенты", min_chars=4700, max_chars=5000, paragraphs_per_block=3
    )
    assert prompt.count("<Ещё абзац первого блока>") == 2
    assert "в каждом смысловом блоке 3 абзаца" in prompt
    assert "от 4700 до 5000 символов" in prompt
    # One paragraph is the skeleton every prompt has always carried.
    assert "<Ещё абзац" not in POST_SUMMARY.build_user(
        items=[], topic_label="LLM и агенты", min_chars=900, max_chars=1400
    )


def test_no_system_prompt_quotes_a_range_of_its_own() -> None:
    for spec in (POST_SUMMARY, WEEKLY_DIGEST):
        system = spec.system()
        assert "900" not in system and "1400" not in system, spec.name
        assert "в диапазоне из задания" in system


def test_the_english_range_is_a_fifth_shorter_at_the_bottom() -> None:
    assert en_body_length(BodyLength(2000, 2600)) == BodyLength(1600, 2600)


def test_a_text_outside_the_range_is_not_left_to_the_editor() -> None:
    short = length_blockers("a" * 500, min_chars=900, max_chars=1400)
    long = length_blockers("a" * 1600, min_chars=900, max_chars=1400)
    assert [(issue.criterion, issue.severity, issue.origin) for issue in short] == [("format", "major", "python")]
    assert "дописать не меньше 400" in short[0].fix
    assert "сократить не меньше чем на 200" in long[0].fix
    assert length_blockers("a" * 1000, min_chars=900, max_chars=1400) == []


def test_a_long_range_gets_a_longer_budget_on_the_wire() -> None:
    settings = Settings(sqlite_path=":memory:", moderator_token="test-token", llm_thinking_timeout_seconds=120)
    preset = default_preset(settings)
    assert chat_completion_timeout_seconds(settings, preset, "post_translation", max_body_chars=1400) == 40
    assert chat_completion_timeout_seconds(settings, preset, "post_translation", max_body_chars=5000) == 100
    # A call that does not carry the article keeps its budget.
    assert chat_completion_timeout_seconds(settings, preset, "topic_selection", max_body_chars=5000) == 40


# --- The generator ----------------------------------------------------------------


def test_the_range_in_force_is_scope_then_owner_then_env(settings: Settings) -> None:
    generator = ContentGenerator(settings)
    assert generator.body_length == BodyLength(900, 1400, "env")
    generator.set_body_length(BodyLength(2000, 2600, "owner"))
    with generator.body_length_scope(BodyLength(3000, 3600, "override")):
        assert generator.body_length.min_chars == 3000
        # A nested owner_generation re-applies the owner's settings; the scope stays.
        generator.set_body_length(BodyLength(2000, 2600, "owner"))
        assert generator.body_length.min_chars == 3000
    assert generator.body_length.min_chars == 2000
    with generator.body_length_scope(None):
        assert generator.body_length.min_chars == 2000


def test_the_editions_paragraph_is_added_once_and_whole(settings: Settings) -> None:
    generator = ContentGenerator(settings)
    with generator.body_length_scope(BodyLength(2000, 2600, "override")):
        body = generator.enforce_body_length("Заголовок: тест\n\nКороткий текст поста.")
        again = generator.enforce_body_length(body)
    # One copy, ending on a full stop; a text still short stays short rather
    # than repeating the paragraph to fill the range.
    assert body.count("Дополнительный акцент редакции") == 1
    assert body.endswith(".") and len(body) < 2000
    # A body that already carries the paragraph gets no second copy.
    assert again.count("Дополнительный акцент редакции") == 1


# --- The owner's setting ---------------------------------------------------------------


def test_without_a_saved_range_the_configuration_is_in_effect(service: AINewsService) -> None:
    card = service.editorial_for(service.admin_account_id).body_length_card()
    assert (card["min_chars"], card["max_chars"], card["is_custom"]) == (900, 1400, False)
    assert (card["floor"], card["ceiling"], card["min_gap"]) == (600, 5000, 300)


def test_a_saved_range_is_the_owners_alone(service: AINewsService, moderator_id: str) -> None:
    theirs = service.editorial_for(moderator_id)
    card = theirs.update_body_length(2000, 2600, actor="moderator:length.editor")
    assert (card["min_chars"], card["max_chars"], card["is_custom"]) == (2000, 2600, True)
    assert card["updated_by"] == "moderator:length.editor"
    assert service.editorial_for(service.admin_account_id).body_length_card()["is_custom"] is False
    with service.owner_generation(moderator_id):
        assert service.generator.body_length.min_chars == 2000
    with service.owner_generation(service.admin_account_id):
        assert service.generator.body_length.min_chars == 900


def test_an_unreadable_stored_range_falls_back_instead_of_stopping(service: AINewsService) -> None:
    editorial = service.editorial_for(service.admin_account_id)
    editorial.store.write("body_length", "{not json", None)
    editorial.load()
    assert editorial.body_length == BodyLength(900, 1400, "env")


def test_resetting_returns_to_the_configuration(service: AINewsService) -> None:
    editorial = service.editorial_for(service.admin_account_id)
    editorial.update_body_length(2000, 2600)
    card = editorial.reset_body_length()
    assert (card["min_chars"], card["max_chars"], card["is_custom"]) == (900, 1400, False)


# --- Generation: the one-off range and the frozen one -----------------------------------


def _metadata(service: AINewsService, draft_id: str) -> dict:
    row = service.db.conn.execute("SELECT metadata_json FROM post_drafts WHERE draft_id = ?", (draft_id,)).fetchone()
    return json.loads(row["metadata_json"])


def _body(service: AINewsService, draft_id: str) -> str:
    return service.db.conn.execute("SELECT body_ru FROM post_drafts WHERE draft_id = ?", (draft_id,)).fetchone()[0]


def test_a_one_off_range_shapes_this_draft_and_is_not_saved(service: AINewsService) -> None:
    result = service.generate_daily_draft_now(now=_monday(service), body_length=(2000, 2600))

    draft_id = result["draft_id"]
    # The offline writer cannot fill 2000 characters; it gets the paragraph
    # once and stays within the ceiling. The range itself is what this checks.
    body = _body(service, draft_id)
    assert len(body) <= 2600 and body.count("Дополнительный акцент редакции") <= 1
    frozen = json.loads(_metadata(service, draft_id)[BODY_LENGTH_METADATA_KEY])
    assert frozen == {"min_chars": 2000, "max_chars": 2600, "origin": "override"}
    assert service.editorial_for(service.admin_account_id).body_length_card()["is_custom"] is False
    assert service.generator.body_length.min_chars == 900, "the scope ends with the job"


def test_a_regenerated_draft_keeps_where_its_range_came_from(service: AINewsService) -> None:
    frozen = from_metadata({BODY_LENGTH_METADATA_KEY: json.dumps({"min_chars": 2000, "max_chars": 2600, "origin": "override"})})
    assert frozen == BodyLength(2000, 2600, "override")
    older = from_metadata({BODY_LENGTH_METADATA_KEY: json.dumps({"min_chars": 900, "max_chars": 1400})})
    assert older is not None and older.origin == "frozen"


def test_remember_saves_the_range_before_the_run(service: AINewsService) -> None:
    result = service.generate_daily_draft_now(
        now=_monday(service), body_length=(1500, 2000), remember_body_length=True
    )

    card = service.editorial_for(service.admin_account_id).body_length_card()
    assert (card["min_chars"], card["max_chars"], card["is_custom"]) == (1500, 2000, True)
    frozen = from_metadata(_metadata(service, result["draft_id"]))
    assert (frozen.min_chars, frozen.max_chars) == (1500, 2000)


def test_an_invalid_one_off_range_spends_nothing(service: AINewsService) -> None:
    with pytest.raises(ValueError, match="^body length must"):
        service.generate_daily_draft_now(now=_monday(service), body_length=(1000, 1100))
    assert service.db.conn.execute("SELECT COUNT(*) FROM post_drafts").fetchone()[0] == 0


def test_a_review_again_works_to_the_range_the_draft_was_written_to(
    service: AINewsService, monkeypatch
) -> None:
    draft_id = service.generate_daily_draft_now(now=_monday(service), body_length=(2000, 2600))["draft_id"]
    service.editorial_for(service.admin_account_id).update_body_length(900, 1300)
    service.settings.editorial_review_enabled = True
    monkeypatch.setattr(service.generator, "resolve_review_provider", lambda: "deepseek")
    seen: list[tuple[str, str]] = []

    def fake_complete(provider, system_prompt, user_prompt, kind="llm_completion", round=0, **_):
        seen.append((kind, user_prompt))
        if kind == "editorial_review":
            return json.dumps({"verdict": "approve", "scores": {"grounding": 5}, "issues": [], "summary": "ok"})
        if kind == "editorial_fact_check":
            return '{"claims": [], "advisory_notes": []}'
        return None

    monkeypatch.setattr(service.generator, "_complete_text", fake_complete)
    monkeypatch.setattr(service.generator, "translate_to_en", lambda *_a, **_k: "English")
    service.review_draft_again(draft_id=draft_id, request_id="length-review", actor="moderator", rounds=1)

    editor = next(prompt for kind, prompt in seen if kind == "editorial_review")
    assert "Объём 2000–2600 символов задан владельцем." in editor
    body = _body(service, draft_id)
    assert len(body) <= 2600 and body.count("Дополнительный акцент редакции") <= 1
    # The extra cycle checks the draft against the source lines it was written
    # from, kept in its metadata -- not against the headlines alone.
    stored = json.loads(_metadata(service, draft_id)["source_digest_json"])
    check = next(prompt for kind, prompt in seen if kind == "editorial_fact_check")
    assert stored and all(line in check for line in stored)
    review = json.loads(_metadata(service, draft_id)["editorial_review_json"])
    assert review["evidence"] == "sources"


# --- Console ------------------------------------------------------------------------------


def test_untouched_desk_fields_send_no_range_before_any_check() -> None:
    """The fields start from the range in force, which may be an operator's `.env`
    pair outside the owner's bounds; checking them first would block the button."""

    from tests import _frontend as fe

    script = fe.script()
    body = fe.function_body(script, "function generateLengthChoice(", "async function loadBodyLength(")
    assert body.index("const changed") < body.index("readBodyLengthPair(generateMinCharsInput")
    assert "if (!changed && !remember) return { ok: true, bodyLength: null, remember: false };" in body


# --- HTTP ---------------------------------------------------------------------------------


def _client(service: AINewsService) -> TestClient:
    return TestClient(build_app(service.settings, service))


def test_the_endpoints_require_a_moderator(service: AINewsService) -> None:
    client = _client(service)
    assert client.get("/api/moderation/body-length").status_code == 401
    assert client.post("/api/moderation/body-length", json={"min_chars": 900, "max_chars": 1400}).status_code == 401
    assert client.post("/api/moderation/body-length/reset").status_code == 401


def test_saving_over_http_returns_the_stored_range(service: AINewsService) -> None:
    client = _client(service)
    response = client.post("/api/moderation/body-length", json={"min_chars": 2000, "max_chars": 2600}, headers=AUTH)
    assert response.status_code == 200, response.text
    assert (response.json()["min_chars"], response.json()["max_chars"]) == (2000, 2600)
    assert client.get("/api/moderation/body-length", headers=AUTH).json()["is_custom"] is True
    reset = client.post("/api/moderation/body-length/reset", headers=AUTH).json()
    assert (reset["min_chars"], reset["is_custom"]) == (900, False)


def test_a_range_without_room_is_refused_with_its_code(service: AINewsService) -> None:
    client = _client(service)
    response = client.post("/api/moderation/body-length", json={"min_chars": 1000, "max_chars": 1200}, headers=AUTH)
    assert response.status_code == 422
    assert response.json()["code"] == "body_length_invalid"
    below = client.post("/api/moderation/body-length", json={"min_chars": 100, "max_chars": 1400}, headers=AUTH)
    assert below.status_code == 422


def test_the_generate_request_carries_a_one_off_range(service: AINewsService) -> None:
    client = _client(service)
    refused = client.post(
        "/api/moderation/generate",
        json={"body_length": {"min_chars": 1000, "max_chars": 1100}},
        headers=AUTH,
    )
    assert refused.status_code == 422
    assert service.db.conn.execute("SELECT COUNT(*) FROM post_drafts").fetchone()[0] == 0
