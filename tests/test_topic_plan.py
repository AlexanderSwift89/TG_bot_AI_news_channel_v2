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
    "topics.slugNote",
    "topics.slugRenamed",
    "topics.slugInvalid",
    "topics.slugReserved",
    "topics.slugDuplicate",
    "topics.slugFixFirst",
    # A desk that starts empty (OR-5, `moderator-empty-topic-plan-v1`).
    "topics.template",
    "topics.templateConfirm",
    "topics.templateFilled",
    "topics.hintEmpty",
    "topics.storedError",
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


def test_the_typed_identifier_left_no_words_behind() -> None:
    """The label, the typing rules and the lock of the identifier field went
    with the field (OR-4)."""

    dictionary = fe.i18n()

    for key in ("topics.slug", "topics.slugHint", "topics.slugLocked"):
        assert f'"{key}":' not in dictionary, key
    # The save guard stays as a safety net, and it now points at what the
    # moderator can change: the name, not an identifier nobody can type.
    guard = [line for line in dictionary.splitlines() if '"topics.slugFixFirst":' in line]
    assert len(guard) == 2
    assert "назван" in guard[0] and "name" in guard[1]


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
    # The plan is reloaded on every authentication transition, as the providers
    # are: first paint and signing in share `reloadOwnedViews`, signing out has
    # its own list.
    assert html.count("await loadTopicPlan();") == 2
    handler = html[html.index('authForm.addEventListener("submit"') :]
    assert "await reloadOwnedViews();" in handler[: handler.index("accessRequestBtn.addEventListener(")]


def test_the_identifier_is_read_only_text_tied_to_the_name() -> None:
    """The console derives the identifier and shows it; nobody types it (OR-4)."""
    html = _index_html()

    assert "function buildTopicSlugNote(row)" in html
    assert 'note.className = "md-field__support topic-slug-note";' in html
    # The typed field, its hint and its lock are gone, not merely hidden.
    assert "buildTopicSlugField" not in html
    assert "topicSlug-" not in html
    assert "slug_touched" not in html
    assert "retargetScheduleForRow" not in html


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


def _saved_row(slug: str, label_ru: str) -> dict:
    """A row as `adoptTopicPlan` keeps a topic the service returned."""

    return {
        "slug": slug,
        "label_ru": label_ru,
        "label_en": "",
        "keywords": [],
        "saved_slug": slug,
        "saved_label_ru": label_ru,
    }


def test_case_and_spacing_keep_the_identifier_and_any_other_edit_changes_it() -> None:
    """The server compares names the same way (`same_topic_name`). A punctuation
    edit transliterates to the saved identifier, but it is still a new name, so
    it gets an identifier of its own rather than a silent new meaning."""

    script = _slug_harness([_saved_row("etika_ii", "Этика ИИ")]) + """
const [row] = topicPlanDraft.topics;
console.log(JSON.stringify({
  sameName: derivedTopicSlug(row, "  этика   ИИ "),
  punctuation: derivedTopicSlug(row, "Этика ИИ."),
  other: derivedTopicSlug(row, "Этика данных"),
}));
"""

    seen = json.loads(fe.run_node(script, timeout=NODE_TIMEOUT))

    assert seen == {"sameName": "etika_ii", "punctuation": "etika_ii_2", "other": "etika_dannyh"}


def test_a_saved_identifier_another_row_took_is_not_handed_back() -> None:
    """Renamed away, the saved identifier is free, and a new row may derive it.
    Typing the old name back then must not produce a duplicate that the
    moderator could no longer fix by hand."""

    script = _slug_harness([_saved_row("ai_ethics", "Этика ИИ")]) + """
const [first] = topicPlanDraft.topics;
first.label_ru = "Этика данных";
setTopicRowSlug(first, derivedTopicSlug(first, first.label_ru));
const second = { slug: uniqueTopicSlug("topic", null), label_ru: "AI ethics", label_en: "", keywords: [], saved_slug: "", saved_label_ru: "" };
topicPlanDraft.topics.push(second);
setTopicRowSlug(second, derivedTopicSlug(second, second.label_ru));
first.label_ru = "Этика ИИ";
setTopicRowSlug(first, derivedTopicSlug(first, first.label_ru));
console.log(JSON.stringify({
  slugs: topicPlanDraft.topics.map((row) => row.slug),
  problems: topicPlanDraft.topics.map((row) => topicSlugProblem(row.slug, row)),
}));
"""

    seen = json.loads(fe.run_node(script, timeout=NODE_TIMEOUT))

    assert seen["slugs"] == ["etika_ii", "ai_ethics"]
    assert seen["problems"] == ["", ""]


def _fake_dom() -> str:
    """Just enough of the DOM for the topic rows: elements, attributes, events."""

    return """
function el(tag) {
  const node = {
    tag, children: [], attrs: {}, listeners: {}, className: "", textContent: "",
    value: "", disabled: false, id: "", placeholder: "", classes: new Set(),
    append(...nodes) { this.children.push(...nodes); },
    appendChild(child) { this.children.push(child); return child; },
    replaceChildren(...nodes) { this.children = nodes; },
    setAttribute(name, value) { this.attrs[name] = String(value); },
    getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; },
    addEventListener(type, handler) { (this.listeners[type] = this.listeners[type] || []).push(handler); },
    enter(text) { this.value = text; (this.listeners.input || []).forEach((handler) => handler({ target: this })); },
  };
  Object.defineProperty(node, "classList", { get() {
    return {
      add: (name) => node.classes.add(name),
      remove: (name) => node.classes.delete(name),
      contains: (name) => node.classes.has(name),
      toggle: (name, on) => {
        const next = on === undefined ? !node.classes.has(name) : Boolean(on);
        if (next) node.classes.add(name); else node.classes.delete(name);
        return next;
      },
    };
  } });
  return node;
}
function walk(node, out = []) { out.push(node); (node.children || []).forEach((child) => walk(child, out)); return out; }
globalThis.document = { createElement: el };
"""


def _topic_rows_harness(plan: dict | None = None) -> str:
    """The shipped topic-plan functions from `topicRowLabel` to `loadTopicPlan`,
    over the fake DOM, signed in as the owner of one plan (`plan`, or the
    administrator's two topics). `window.confirm` answers `confirmAnswer`
    and counts its calls in `confirmCalls`; `apiFetch` does not exist, so a
    function that sends anything fails the test."""

    script = fe.script()
    weekdays = [{"weekday": day, "label": f"day{day}"} for day in range(6)]
    plan = plan or {
        "is_custom": False,
        "topics": [
            {"slug": "ai_in_business", "label_ru": "ИИ в бизнесе", "label_en": "AI in business", "keywords": ["бизнес"]},
            {"slug": "ai_ethics", "label_ru": "Этика ИИ", "label_en": "AI ethics", "keywords": []},
        ],
        "weekdays": weekdays,
        "weekdays_en": weekdays,
        "schedule": {"0": "ai_in_business", "1": "ai_ethics", "2": "ai_in_business", "3": "ai_ethics", "4": "ai_ethics", "5": "ai_ethics"},
    }
    return (
        _fake_dom()
        + "const t = (key, params) => (params ? `${key} ${JSON.stringify(params)}` : key);\n"
        + "let currentLanguage = 'ru';\n"
        + "let isModeratorAuthorized = true;\n"
        + "let topicsSaveInFlight = false;\n"
        + "let topicPlanMeta = null;\n"
        + "function ownerScopeIsAll() { return false; }\n"
        + "const toasts = [];\n"
        + "function showToast(text, kind) { toasts.push([text, kind]); }\n"
        + "let confirmAnswer = true, confirmCalls = 0;\n"
        + "globalThis.window = { confirm() { confirmCalls += 1; return confirmAnswer; } };\n"
        + "function dateLocale() { return 'ru-RU'; }\n"
        + "const topicsRows = el('div'), topicsSchedule = el('div'), topicsHint = el('p');\n"
        + "const addTopicBtn = el('button'), saveTopicsBtn = el('button'), resetTopicsBtn = el('button');\n"
        + "const templateTopicsBtn = el('button');\n"
        + fe.function_body(script, "const FIELD_LIMITS", "const CONSOLE_LOGIN_PATTERN")
        + "let topicPlanDraft = null;\n"
        + fe.function_body(script, "const SLUG_TRANSLIT", "async function loadTopicPlan(")
        + f"adoptTopicPlan({json.dumps(plan, ensure_ascii=False)});\n"
    )


def test_a_renamed_topic_gets_a_new_identifier_and_keeps_its_days() -> None:
    """«ИИ в бизнесе» on Monday and Wednesday becomes «ИИ в ритейле»: a new
    topic with its own identifier takes exactly those days, and the note says
    that the old one leaves the plan. Typing the saved name back undoes it."""

    script = _topic_rows_harness() + """
const card = topicsRows.children[0];
const note = card.children[0].children[0];
const [ruInput, enInput, keywordsInput] = card.children[1].children.map((field) => field.children[1]);
const row = topicPlanDraft.topics[0];
const snap = () => ({
  slug: row.slug,
  schedule: { ...topicPlanDraft.schedule },
  note: note.textContent,
  changed: note.classList.contains("is-changed"),
  options: topicsSchedule.children[0].children[1].children.map((option) => option.value),
});
const seen = {
  describedBy: ruInput.getAttribute("aria-describedby"),
  noteId: note.id,
  noteClass: note.className,
  inputIds: walk(topicsRows).filter((node) => node.tag === "input").map((node) => node.id),
  initial: snap(),
};
enInput.enter("AI in retail");
keywordsInput.enter("ритейл, магазин");
seen.afterOtherFields = snap();
ruInput.enter("ии  в  БИЗНЕСЕ");
seen.afterCase = snap();
ruInput.enter("ИИ в ритейле");
seen.renamed = snap();
ruInput.enter("ИИ в бизнесе");
seen.restored = snap();
console.log(JSON.stringify(seen));
"""

    seen = json.loads(fe.run_node(script, timeout=NODE_TIMEOUT))

    # The Russian name is described by the identifier line; no field is typed.
    assert seen["describedBy"] == seen["noteId"] and seen["noteId"]
    assert "topic-slug-note" in seen["noteClass"]
    assert len(seen["inputIds"]) == 6
    assert not any(node_id.startswith("topicSlug") for node_id in seen["inputIds"])
    assert seen["initial"]["note"] == 'topics.slugNote {"slug":"ai_in_business"}'
    # English name, keywords, case and spacing: the same topic.
    for state in ("afterOtherFields", "afterCase"):
        assert seen[state]["slug"] == "ai_in_business", state
        assert seen[state]["changed"] is False, state
    # A new Russian name: a new identifier, exactly the old one's days, a note.
    renamed = seen["renamed"]
    assert renamed["slug"] == "ii_v_riteile"
    assert renamed["schedule"] == {"0": "ii_v_riteile", "1": "ai_ethics", "2": "ii_v_riteile", "3": "ai_ethics", "4": "ai_ethics", "5": "ai_ethics"}
    assert renamed["options"] == ["ii_v_riteile", "ai_ethics"]
    assert renamed["changed"] is True
    assert renamed["note"] == 'topics.slugRenamed {"slug":"ii_v_riteile","previous":"ИИ в бизнесе"}'
    # The saved name typed back: the saved identifier, its days, no note.
    restored = seen["restored"]
    assert restored["slug"] == "ai_in_business"
    assert restored["schedule"] == seen["initial"]["schedule"]
    assert restored["changed"] is False


# --- A desk that starts empty (OR-5, `moderator-empty-topic-plan-v1`) ----------------

_WEEKDAYS = [{"weekday": day, "label": f"day{day}"} for day in range(5)]
_TEMPLATE = {
    "version": 1,
    "topics": [
        {"slug": "llm_and_agents", "label_ru": "LLM и агенты", "label_en": "LLM and agents", "keywords": ["llm"]},
        {"slug": "ai_in_business", "label_ru": "ИИ в бизнесе", "label_en": "AI in business", "keywords": ["бизнес"]},
    ],
    "schedule": {"0": "llm_and_agents", "1": "ai_in_business", "2": "llm_and_agents", "3": "ai_in_business", "4": "ai_in_business"},
}


def _empty_desk(**overrides) -> dict:
    """What `GET /api/moderation/topics` answers a moderator who saved nothing."""

    return {
        "version": 1,
        "topics": [],
        "schedule": {},
        "is_custom": False,
        "updated_at": None,
        "updated_by": None,
        "weekdays": _WEEKDAYS,
        "weekdays_en": _WEEKDAYS,
        "default_source": "empty",
        "template": _TEMPLATE,
        "plan_error": None,
        **overrides,
    }


def test_the_template_fills_an_empty_form_and_sends_nothing() -> None:
    script = _topic_rows_harness(_empty_desk()) + """
fillTopicsFromTemplate();
console.log(JSON.stringify({
  rows: topicPlanDraft.topics.map((row) => [row.slug, row.label_ru, row.keywords, row.saved_slug]),
  schedule: topicPlanDraft.schedule,
  confirmCalls,
  toasts,
  cards: topicsRows.children.length,
}));
"""

    seen = json.loads(fe.run_node(script, timeout=NODE_TIMEOUT))

    # Every template topic is a new row of the form; none counts as saved.
    assert seen["rows"] == [
        ["llm_and_agents", "LLM и агенты", ["llm"], ""],
        ["ai_in_business", "ИИ в бизнесе", ["бизнес"], ""],
    ]
    assert seen["schedule"] == {"0": "llm_and_agents", "1": "ai_in_business", "2": "llm_and_agents", "3": "ai_in_business", "4": "ai_in_business"}
    # An empty form has nothing to lose, so nobody is asked.
    assert seen["confirmCalls"] == 0
    assert seen["toasts"] == [["topics.templateFilled", "success"]]
    assert seen["cards"] == 2


@pytest.mark.parametrize("answer", [False, True])
def test_the_template_asks_before_replacing_rows_in_the_form(answer: bool) -> None:
    script = _topic_rows_harness(_empty_desk()) + f"""
addTopicRow();
topicPlanDraft.topics[0].label_ru = "Своя тема";
confirmAnswer = {json.dumps(answer)};
fillTopicsFromTemplate();
console.log(JSON.stringify({{
  labels: topicPlanDraft.topics.map((row) => row.label_ru),
  confirmCalls,
}}));
"""

    seen = json.loads(fe.run_node(script, timeout=NODE_TIMEOUT))

    assert seen["confirmCalls"] == 1
    if answer:
        assert seen["labels"] == ["LLM и агенты", "ИИ в бизнесе"]
    else:
        assert seen["labels"] == ["Своя тема"]


@pytest.mark.parametrize(
    ("source", "template_hidden", "reset_hidden"),
    [("empty", False, True), ("configuration", True, False)],
)
def test_one_of_template_and_reset_is_offered(source: str, template_hidden: bool, reset_hidden: bool) -> None:
    """A desk that starts empty takes the template; a desk whose default is the
    configuration can go back to it. Never both."""

    script = _topic_rows_harness(_empty_desk(default_source=source)) + """
console.log(JSON.stringify({
  template: templateTopicsBtn.classList.contains("hidden"),
  reset: resetTopicsBtn.classList.contains("hidden"),
  templateDisabled: templateTopicsBtn.disabled,
}));
"""

    seen = json.loads(fe.run_node(script, timeout=NODE_TIMEOUT))

    assert seen == {"template": template_hidden, "reset": reset_hidden, "templateDisabled": False}


def test_an_unloaded_plan_offers_neither_template_nor_reset() -> None:
    script = _topic_rows_harness(_empty_desk()) + """
adoptTopicPlan(null);
console.log(JSON.stringify({
  template: templateTopicsBtn.classList.contains("hidden"),
  reset: resetTopicsBtn.classList.contains("hidden"),
}));
"""

    assert json.loads(fe.run_node(script, timeout=NODE_TIMEOUT)) == {"template": True, "reset": True}


def test_the_hint_of_an_empty_desk_and_of_an_unreadable_plan() -> None:
    script = _topic_rows_harness(_empty_desk()) + """
const empty = topicsHint.textContent;
adoptTopicPlan({ ...topicPlanMeta, default_source: "configuration", topics: [] });
const configured = topicsHint.textContent;
adoptTopicPlan({ ...topicPlanMeta, is_custom: true, updated_by: "moderator:new.editor", updated_at: "2026-09-27T10:00:00", plan_error: "сохранённый план пуст" });
const broken = topicsHint.textContent;
console.log(JSON.stringify({ empty, configured, broken, emptyRows: topicsRows.children[0].textContent }));
"""

    seen = json.loads(fe.run_node(script, timeout=NODE_TIMEOUT))

    assert seen["empty"] == "topics.hintEmpty"
    assert seen["configured"] == "topics.hintDefault"
    assert seen["broken"].startswith('topics.storedError {"detail":"сохранённый план пуст"} topics.hintCustom')
    assert seen["emptyRows"] == "topics.empty"


def test_the_last_unsaved_topic_of_an_empty_desk_can_be_removed() -> None:
    """A moderator who pressed «Добавить тему» on an empty desk by mistake gets
    the empty form back. A saved plan still keeps one topic."""

    script = _topic_rows_harness(_empty_desk()) + """
addTopicRow();
removeTopicRow(topicPlanDraft.topics[0]);
const onEmptyDesk = { rows: topicPlanDraft.topics.length, schedule: topicPlanDraft.schedule, toasts: toasts.slice() };
adoptTopicPlan({
  ..._saved,
});
removeTopicRow(topicPlanDraft.topics[0]);
console.log(JSON.stringify({ onEmptyDesk, savedRows: topicPlanDraft.topics.length, toasts }));
""".replace(
        "..._saved,",
        "..." + json.dumps(
            _empty_desk(
                is_custom=True,
                topics=[_TEMPLATE["topics"][0]],
                schedule={str(day): "llm_and_agents" for day in range(5)},
            ),
            ensure_ascii=False,
        ) + ",",
    )

    seen = json.loads(fe.run_node(script, timeout=NODE_TIMEOUT))

    assert seen["onEmptyDesk"] == {"rows": 0, "schedule": {}, "toasts": []}
    assert seen["savedRows"] == 1
    assert seen["toasts"][-1] == ["topics.removeLast", "error"]


def test_the_template_button_is_wired_and_translated() -> None:
    html = _index_html()

    assert 'id="templateTopicsBtn"' in html
    assert 'templateTopicsBtn.addEventListener("click", () => fillTopicsFromTemplate());' in html
    for language in ("ru", "en"):
        block = _i18n_block(html, language)
        empty = re.search(r'"topics\.empty": "([^"]*)"', block)
        assert empty is not None
        # The empty catalogue says where topics come from on a desk that has none.
        assert ("шаблон" in empty.group(1)) if language == "ru" else ("template" in empty.group(1))
