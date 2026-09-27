from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.content_generation import TOPIC_LABELS_EN, TOPIC_LABELS_RU, ContentGenerator
from app.db import Database
from app.models import RawNewsItem
from app.moderation_api import build_app
from app.service import TOPIC_PLAN_SETTING_KEY, AINewsService
from app.topic_plan import (
    RESERVED_SLUGS,
    SLUG_PATTERN,
    default_plan,
    parse_plan,
    validate_plan_payload,
)
from tests import _frontend as fe

AUTH_HEADERS = {"X-Moderator-Token": "test-token"}

# 2026-09-07 is a Monday, so the offsets below walk Monday through Sunday.
MONDAY = "2026-09-07"
TUESDAY = "2026-09-08"
WEDNESDAY = "2026-09-09"
FRIDAY = "2026-09-11"
SATURDAY = "2026-09-12"


def plan_settings(sqlite_path: str = ":memory:", **overrides) -> Settings:
    base = dict(
        sqlite_path=sqlite_path,
        moderator_token="test-token",
        content_provider="local",
        image_provider="local",
        source_provider="local",
        deepseek_api_key="",
        gigachat_api_key="",
        yandex_art_api_key="",
        yandex_art_folder_id="",
        gnews_api_key="",
        rss_urls=[],
    )
    base.update(overrides)
    return Settings(**base)


def build_service(settings: Settings) -> AINewsService:
    return AINewsService(
        settings=settings,
        db=Database(settings.sqlite_path),
        generator=ContentGenerator(settings=settings),
    )


def custom_plan_payload() -> dict[str, object]:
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


# --- The default plan reproduces the configuration exactly ----------------


def test_an_unedited_service_keeps_the_configured_topics() -> None:
    settings = plan_settings()
    service = build_service(settings)

    plan = service.topic_plan()

    assert plan["is_custom"] is False
    assert [topic["slug"] for topic in plan["topics"]] == settings.daily_topics
    assert plan["schedule"] == {
        str(day): slug for day, slug in enumerate(settings.daily_topics)
    }


def test_the_default_plan_carries_the_built_in_labels_and_keywords() -> None:
    settings = plan_settings()

    plan = default_plan(settings)

    for slug in settings.daily_topics:
        topic = plan.definition(slug)
        assert topic is not None
        assert topic.label_ru == TOPIC_LABELS_RU[slug]
        assert topic.label_en == TOPIC_LABELS_EN[slug]
        assert topic.keywords == settings.topic_keywords[slug]


@pytest.mark.parametrize(
    ("post_date", "offset"),
    [(MONDAY, 0), (TUESDAY, 1), (WEDNESDAY, 2), (FRIDAY, 4)],
)
def test_weekday_topics_are_unchanged_without_a_saved_plan(post_date: str, offset: int) -> None:
    settings = plan_settings()
    service = build_service(settings)

    assert service.resolve_topic_for_date(post_date) == settings.daily_topics[offset]


def test_saturday_still_reuses_the_last_weekday_topic() -> None:
    settings = plan_settings()
    service = build_service(settings)

    assert service.resolve_topic_for_date(SATURDAY) == service.resolve_topic_for_date(FRIDAY)
    assert service.resolve_topic_for_date(SATURDAY) == settings.daily_topics[-1]


# --- Saving, restarting, resetting ---------------------------------------


def test_a_saved_plan_drives_topic_selection() -> None:
    service = build_service(plan_settings())

    service.update_topic_plan(custom_plan_payload(), actor="moderator")

    assert service.resolve_topic_for_date(MONDAY) == "ai_ethics"
    assert service.resolve_topic_for_date(TUESDAY) == "ai_hardware"
    # The Saturday clamp follows the moderator's plan the same way it followed `.env`.
    assert service.resolve_topic_for_date(SATURDAY) == "ai_ethics"


def test_a_saved_plan_survives_a_restart(tmp_path: Path) -> None:
    sqlite_path = str(tmp_path / "plan.sqlite3")
    first = build_service(plan_settings(sqlite_path))
    first.update_topic_plan(custom_plan_payload(), actor="moderator")

    # A second service on the same file is what a process restart looks like.
    restarted = build_service(plan_settings(sqlite_path))

    assert restarted.resolve_topic_for_date(MONDAY) == "ai_ethics"
    assert restarted.topic_plan()["is_custom"] is True
    assert restarted.generator.topic_label("ai_ethics") == "Этика ИИ"


def test_the_plan_records_who_saved_it_and_when() -> None:
    service = build_service(plan_settings())

    plan = service.update_topic_plan(custom_plan_payload(), actor="moderator_web_user")

    assert plan["updated_by"] == "moderator_web_user"
    assert plan["updated_at"]


def test_resetting_returns_to_the_configured_topics() -> None:
    settings = plan_settings()
    service = build_service(settings)
    service.update_topic_plan(custom_plan_payload(), actor="moderator")

    plan = service.reset_topic_plan()

    assert plan["is_custom"] is False
    assert service.resolve_topic_for_date(MONDAY) == settings.daily_topics[0]


def test_a_corrupt_stored_plan_falls_back_instead_of_failing_startup(tmp_path: Path) -> None:
    sqlite_path = str(tmp_path / "corrupt.sqlite3")
    settings = plan_settings(sqlite_path)
    seeded = build_service(settings)
    seeded.editorial.store.write(TOPIC_PLAN_SETTING_KEY, "{not json", "moderator")

    service = build_service(plan_settings(sqlite_path))

    assert service.resolve_topic_for_date(MONDAY) == settings.daily_topics[0]


# --- What the plan reaches ------------------------------------------------


def test_the_gnews_query_is_built_from_the_moderator_keywords() -> None:
    service = build_service(plan_settings())
    service.update_topic_plan(custom_plan_payload(), actor="moderator")

    assert service._build_gnews_query_for_topic("ai_ethics") == "ethics OR bias"


def test_a_topic_without_keywords_falls_back_to_the_configured_query() -> None:
    service = build_service(plan_settings(gnews_query="artificial intelligence"))
    payload = custom_plan_payload()
    payload["topics"][0]["keywords"] = []
    service.update_topic_plan(payload, actor="moderator")

    assert service._build_gnews_query_for_topic("ai_ethics") == "artificial intelligence"


def test_an_empty_english_name_falls_back_to_the_russian_one() -> None:
    service = build_service(plan_settings())
    payload = custom_plan_payload()
    payload["topics"][0]["label_en"] = "   "
    service.update_topic_plan(payload, actor="moderator")

    assert service.editorial.topic_label("ai_ethics", "en") == "Этика ИИ"


def test_a_topic_missing_from_the_plan_still_renders(tmp_path: Path) -> None:
    """A draft published under a topic the moderator later deleted must keep a name."""
    service = build_service(plan_settings())
    service.update_topic_plan(custom_plan_payload(), actor="moderator")

    assert service.editorial.topic_label("llm_and_agents") == TOPIC_LABELS_RU["llm_and_agents"]
    assert service.generator.topic_label("weekly_digest") == TOPIC_LABELS_RU["weekly_digest"]
    # A slug no table knows falls through to itself rather than raising.
    assert service.generator.topic_label("nothing_knows_this") == "nothing_knows_this"


def test_a_generated_draft_carries_the_moderator_labels(
    sample_raw_items: list[RawNewsItem],
) -> None:
    service = build_service(plan_settings())
    service.update_topic_plan(custom_plan_payload(), actor="moderator")

    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date=MONDAY)

    metadata = json.loads(
        service.db.conn.execute(
            "SELECT metadata_json FROM post_drafts WHERE draft_id = ?",
            (draft.draft_id,),
        ).fetchone()["metadata_json"]
    )
    assert metadata["topic"] == "ai_ethics"
    assert metadata["topic_label"] == "Этика ИИ"
    assert metadata["topic_label_en"] == "AI ethics"


def test_renaming_a_topic_does_not_rewrite_existing_material(
    sample_raw_items: list[RawNewsItem],
) -> None:
    """The plan applies to the next generation; what is already filed keeps its name."""
    service = build_service(plan_settings())
    service.update_topic_plan(custom_plan_payload(), actor="moderator")
    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date=MONDAY)

    renamed = custom_plan_payload()
    renamed["topics"][0]["label_ru"] = "Совсем другое название"
    service.update_topic_plan(renamed, actor="moderator")

    metadata = json.loads(
        service.db.conn.execute(
            "SELECT metadata_json FROM post_drafts WHERE draft_id = ?",
            (draft.draft_id,),
        ).fetchone()["metadata_json"]
    )
    assert metadata["topic_label"] == "Этика ИИ"


# --- Validation -----------------------------------------------------------


@pytest.mark.parametrize(
    ("mutate", "fragment"),
    [
        (lambda p: p["topics"].append({**p["topics"][0]}), "повторяется"),
        (lambda p: p["topics"][0].__setitem__("slug", "weekly_digest"), "зарезервирован"),
        (lambda p: p["topics"][0].__setitem__("slug", "A"), "недопустим"),
        (lambda p: p["topics"][0].__setitem__("label_ru", "  "), "пустым"),
        (lambda p: p["schedule"].__setitem__("2", "ghost"), "отсутствует в справочнике"),
        (lambda p: p["schedule"].pop("3"), "не заданы темы"),
        (lambda p: p["schedule"].__setitem__("6", "ai_ethics"), "вне расписания"),
        (lambda p: p.__setitem__("topics", []), "хотя бы одна тема"),
    ],
)
def test_an_invalid_plan_is_rejected_with_a_readable_reason(mutate, fragment: str) -> None:
    payload = custom_plan_payload()
    mutate(payload)

    with pytest.raises(ValueError) as excinfo:
        validate_plan_payload(payload)

    assert fragment in str(excinfo.value)


def test_keywords_are_trimmed_and_deduplicated() -> None:
    payload = custom_plan_payload()
    payload["topics"][0]["keywords"] = [" ethics ", "", "Ethics", "bias"]

    plan = validate_plan_payload(payload)

    assert plan.keywords("ai_ethics") == ["ethics", "bias"]


def test_an_invalid_plan_never_replaces_the_working_one() -> None:
    service = build_service(plan_settings())
    service.update_topic_plan(custom_plan_payload(), actor="moderator")
    broken = custom_plan_payload()
    broken["schedule"]["0"] = "ghost"

    with pytest.raises(ValueError):
        service.update_topic_plan(broken, actor="moderator")

    assert service.resolve_topic_for_date(MONDAY) == "ai_ethics"


def test_parse_plan_accepts_what_serialization_produced() -> None:
    settings = plan_settings()
    plan = validate_plan_payload(custom_plan_payload())

    restored = parse_plan(json.dumps(plan.as_dict(), ensure_ascii=False), settings)

    assert [topic.slug for topic in restored.topics] == ["ai_ethics", "ai_hardware"]
    assert restored.schedule == plan.schedule


# --- HTTP ------------------------------------------------------------------


@pytest.fixture()
def client() -> TestClient:
    settings = plan_settings()
    return TestClient(build_app(settings, build_service(settings)))


@pytest.fixture()
def editor(signed_client) -> TestClient:
    """Signed in as the administrator: saving or resetting the plan is a named
    person's act (registry N-12, tier 2), the operations token no longer does it."""

    settings = plan_settings()
    service = build_service(settings)
    return signed_client(build_app(settings, service), service)


def test_the_topics_endpoints_require_a_moderator(client: TestClient) -> None:
    assert client.get("/api/moderation/topics").status_code == 401
    assert client.post("/api/moderation/topics", json=custom_plan_payload()).status_code == 401
    assert client.post("/api/moderation/topics/reset", json={}).status_code == 401


def test_saving_a_plan_over_http_returns_the_stored_revision(editor: TestClient) -> None:
    response = editor.post(
        "/api/moderation/topics", json=custom_plan_payload(), headers=AUTH_HEADERS
    )

    assert response.status_code == 200
    body = response.json()
    assert body["is_custom"] is True
    assert body["updated_by"] == "admin:moderator"
    assert body["schedule"]["0"] == "ai_ethics"
    # Reading it back returns the same revision, minus the write-only confirmation.
    stored = editor.get("/api/moderation/topics", headers=AUTH_HEADERS).json()
    assert stored == {key: value for key, value in body.items() if key != "message"}


def test_the_response_carries_the_weekday_rows_the_console_renders(client: TestClient) -> None:
    body = client.get("/api/moderation/topics", headers=AUTH_HEADERS).json()

    assert [row["weekday"] for row in body["weekdays"]] == [0, 1, 2, 3, 4]
    assert [row["label"] for row in body["weekdays_en"]] == [
        "Monday",
        "Tuesday",
        "Wednesday",
        "Thursday",
        "Friday",
    ]


def test_an_invalid_plan_is_refused_with_422(editor: TestClient) -> None:
    payload = custom_plan_payload()
    payload["schedule"]["0"] = "ghost"

    response = editor.post("/api/moderation/topics", json=payload, headers=AUTH_HEADERS)

    assert response.status_code == 422
    assert "отсутствует в справочнике" in response.json()["detail"]


def test_resetting_over_http_restores_the_configuration(editor: TestClient) -> None:
    editor.post("/api/moderation/topics", json=custom_plan_payload(), headers=AUTH_HEADERS)

    response = editor.post("/api/moderation/topics/reset", json={}, headers=AUTH_HEADERS)

    assert response.status_code == 200
    assert response.json()["is_custom"] is False


# --- Console ---------------------------------------------------------------

TOPIC_I18N_KEYS = (
    "nav.tabTopics",
    "topics.catalogueTitle",
    "topics.scheduleTitle",
    "topics.weekendNote",
    "topics.nameRu",
    "topics.nameEn",
    "topics.keywords",
    "topics.slug",
    "topics.add",
    "topics.remove",
    "topics.save",
    "topics.reset",
    "topics.loading",
    "topics.loadFailed",
    "topics.authRequired",
    "topics.hintDefault",
    "topics.hintCustom",
    "topics.saved",
    "topics.saveFailed",
    "topics.removeBlocked",
    "topics.empty",
    "topics.slugHint",
    "topics.slugLocked",
    "topics.slugInvalid",
    "topics.slugReserved",
    "topics.slugDuplicate",
    "topics.slugFixFirst",
)


def _index_html() -> str:
    return fe.document()


def _i18n_block(html: str, language: str) -> str:
    start = html.index(f"{language}: {{", html.index("const I18N"))
    end = html.index("\n      },", start)
    return html[start:end]


@pytest.mark.parametrize("language", ["ru", "en"])
def test_every_topic_label_is_translated(language: str) -> None:
    block = _i18n_block(_index_html(), language)

    missing = [key for key in TOPIC_I18N_KEYS if f'"{key}"' not in block]

    assert not missing, f"{language} is missing: {missing}"


def test_the_topics_tab_is_restricted_to_the_moderator() -> None:
    html = _index_html()

    tab = re.search(r'<button class="([^"]*)" id="tab-topics"[^>]*>', html)

    assert tab is not None
    assert "restricted" in tab.group(1)
    assert 'aria-controls="topics"' in html
    assert '<section id="topics"' in html


def test_the_console_talks_to_the_topics_endpoints() -> None:
    html = _index_html()

    assert '"/api/moderation/topics"' in html
    assert '"/api/moderation/topics/reset"' in html
    # The plan is reloaded on every authentication transition, as the providers are.
    assert html.count("await loadTopicPlan();") == 3


def test_the_identifier_is_an_editable_field_with_its_own_hint() -> None:
    """The moderator types the identifier; the rules are stated under the field."""
    html = _index_html()

    assert "function buildTopicSlugField(row)" in html
    # An input, not the read-only caption it replaced.
    assert 'field.className = "topic-field topic-slug-field"' in html
    assert 'hint.className = "topic-slug-hint"' in html
    # The hint is wired to the field for a screen reader, not merely placed near it.
    assert 'input.setAttribute("aria-describedby", hint.id)' in html


def test_the_console_validates_an_identifier_the_way_the_server_does() -> None:
    html = _index_html()

    assert f"const TOPIC_SLUG_PATTERN = /{SLUG_PATTERN.pattern}/;" in html
    for slug in RESERVED_SLUGS:
        assert f'RESERVED_TOPIC_SLUGS = new Set(["{slug}"]);' in html
    # A broken identifier stops the save instead of travelling to a 422.
    assert "if (topicPlanHasSlugProblem()) {" in html


def _slug_harness(rows: list[dict]) -> str:
    """The console's identifier functions under node, over a plan draft of `rows`.

    The slice runs from the transliteration table to `topicRowLabel`, so a
    helper added between them is exercised as shipped, not as a copy.
    """

    script = fe.script()
    return (
        "const t = (key) => key;\n"
        + fe.function_body(script, "const FIELD_LIMITS", "const CONSOLE_LOGIN_PATTERN")
        + f"let topicPlanDraft = {json.dumps({'topics': rows, 'schedule': {}})};\n"
        + fe.function_body(script, "const SLUG_TRANSLIT", "function topicRowLabel(")
    )


# A regression here is a `while` that never ends; the timeout turns it into a failure.
NODE_TIMEOUT = 10


def test_a_derived_identifier_is_never_the_reserved_one() -> None:
    """«Weekly digest» transliterates to the one slug the service refuses."""

    script = _slug_harness([]) + (
        'console.log(JSON.stringify(uniqueTopicSlug(slugifyTopic("Weekly digest"), null)));\n'
    )

    derived = json.loads(fe.run_node(script, timeout=NODE_TIMEOUT))

    assert derived == "weekly_digest_2"
    assert derived not in RESERVED_SLUGS
    assert SLUG_PATTERN.match(derived)


def test_long_names_with_one_start_get_distinct_identifiers_within_forty_characters() -> None:
    """Both names transliterate past 40 characters and agree on the first 40:
    the suffix has to fit inside the limit, or the candidate never changes."""

    script = _slug_harness([]) + """
const names = [
  "Искусственный интеллект в промышленной автоматизации: заводы",
  "Искусственный интеллект в промышленной автоматизации: склады",
  "Искусственный интеллект в промышленной автоматизации: порты",
];
const shared = names.every((name) => slugifyTopic(name) === slugifyTopic(names[0]));
names.forEach((name) => {
  const row = { slug: "", label_ru: name };
  topicPlanDraft.topics.push(row);
  row.slug = uniqueTopicSlug(slugifyTopic(name), row);
});
console.log(JSON.stringify({ shared, slugs: topicPlanDraft.topics.map((row) => row.slug) }));
"""

    seen = json.loads(fe.run_node(script, timeout=NODE_TIMEOUT))

    assert seen["shared"] is True
    slugs = seen["slugs"]
    assert len(set(slugs)) == 3, slugs
    for slug in slugs:
        assert len(slug) <= 40, slug
        assert SLUG_PATTERN.match(slug), slug
    assert slugs[1].endswith("_2") and slugs[2].endswith("_3")


def test_a_typed_identifier_is_not_overwritten_by_the_name() -> None:
    html = _index_html()

    # Deriving the slug from the name stops once the moderator has typed one.
    assert "if (row.is_new && !row.slug_touched) {" in html
    assert "row.slug_touched = true;" in html


def _slug_field_source(html: str) -> str:
    start = html.index("function buildTopicSlugField(row)")
    return html[start : html.index("function retargetScheduleForRow", start)]


def test_typing_an_identifier_does_not_rewrite_the_field_under_the_caret() -> None:
    """Repainting the value on every keystroke would send the caret to the end."""
    field = _slug_field_source(_index_html())
    handler_start = field.index('input.addEventListener("input"')
    # Up to the next listener: the handler body holds a nested forEach, so slicing
    # at the first "});" would cut it short and pass on a fragment.
    typing_handler = field[
        handler_start : field.index('input.addEventListener("change"', handler_start)
    ]

    assert "refreshHint();" in typing_handler
    assert "input.value =" not in typing_handler
    # Normalisation happens when the field is left, so what is shown is what is sent.
    assert 'input.addEventListener("change", sync);' in field


def test_a_saved_topic_keeps_its_identifier() -> None:
    """Material is filed under the slug, so only an unsaved row may change it."""
    field = _slug_field_source(_index_html())

    assert "const locked = !row.is_new;" in field
    assert "input.disabled = locked || !topicsEditable();" in field
