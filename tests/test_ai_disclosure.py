"""Every public copy of a post or a digest says it was prepared with AI.

The providers' terms ask for it -- DeepSeek's Open Platform Terms of Service
8.1, Sber's AI acceptable-use policy 5.1 for GigaChat, Yandex AI Studio's
3.11.4 for the Alice AI ART covers -- and the owner chose the line (decision
19, `ai-content-disclosure-v1`): the last line of the MAX and Telegram
message, of the Dzen item, of the /news and /digest pages and of the site and
channel showcase cards; narrowed to what a model actually made; and no model
names anywhere a reader looks. The console and the API field `generated_by`
keep the names.

Expectations written before the code: `build_payload` lives in
`app/surface_service.py`, which is only changed after a test (`CLAUDE.md`).
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.moderation_api import build_app
from app.service import AINewsService
from app.surface_service import publication_slug
from app.surfaces.dzen import DzenPublisher
from app.surfaces.max import MaxPublisher
from app.surfaces.telegram import TelegramPublisher
from tests import _frontend as fe

# The owner's wording (decision 19), and its two narrower forms.
TEXT_AND_COVER = "Текст и обложка подготовлены с помощью ИИ и могут содержать неточности"
TEXT_ONLY = "Текст подготовлен с помощью ИИ и может содержать неточности"
COVER_ONLY = "Обложка подготовлена с помощью ИИ и может содержать неточности"
TEXT_AND_COVER_EN = "Text and cover were prepared with AI and may contain inaccuracies"
TEXT_ONLY_EN = "Text was prepared with AI and may contain inaccuracies"
COVER_ONLY_EN = "Cover was prepared with AI and may contain inaccuracies"
MODEL_NAMES = ("DeepSeek", "GigaChat", "Alice AI ART", "Local/Local")

POST_DATE = "2026-09-14"
WEEK_KEY = "2026-09-20"


def _provenance(
    service: AINewsService, table: str, key_column: str, key: str,
    content: str | None, image: str | None,
) -> None:
    """Record which providers made the material; `None` drops the key."""

    with service.db.lock:
        row = service.db.conn.execute(
            f"SELECT metadata_json FROM {table} WHERE {key_column} = ?", (key,)
        ).fetchone()
        metadata = json.loads(row["metadata_json"] or "{}")
        for name, value in (("content_provider", content), ("image_provider", image)):
            if value is None:
                metadata.pop(name, None)
            else:
                metadata[name] = value
        service.db.conn.execute(
            f"UPDATE {table} SET metadata_json = ? WHERE {key_column} = ?",
            (json.dumps(metadata, ensure_ascii=False), key),
        )
        service.db.conn.commit()


def _post_provenance(service: AINewsService, draft_id: str, content: str | None, image: str | None) -> None:
    _provenance(service, "post_drafts", "draft_id", draft_id, content, image)


def _published_post(service: AINewsService, sample_raw_items) -> str:
    """The administrator's post of `POST_DATE`, on the site."""

    dated = [
        replace(item, published_at=datetime.fromisoformat(f"{POST_DATE}T12:00:00"))
        for item in sample_raw_items
    ]
    draft = service.ingest_and_prepare(dated, scheduled_post_date=POST_DATE)
    service.moderate(draft.draft_id, request_id="disclosure-approve", action="approve", actor="moderator")
    assert service.publish_if_approved(draft.draft_id, POST_DATE) == "published"
    return draft.draft_id


def _published_digest(service: AINewsService, sample_raw_items) -> str:
    """The administrator's digest of `WEEK_KEY`, on the site."""

    _published_post(service, sample_raw_items)
    assert service.build_weekly_digest(WEEK_KEY, [POST_DATE])
    service.moderate_weekly_digest(WEEK_KEY, "disclosure-digest-approve", "approve", "admin:alexa")
    service.publish_weekly_digest(WEEK_KEY, "disclosure-digest-publish", "admin:alexa")
    return WEEK_KEY


def _payload(service: AINewsService, surface_id: str, draft_id: str):
    return service.surfaces.build_payload(service.surfaces.account(surface_id), "post", draft_id)


def _client(service: AINewsService) -> TestClient:
    return TestClient(build_app(settings=service.settings, service=service))


# --- the rule and the words ------------------------------------------------------


@pytest.mark.parametrize(
    ("content", "image", "has_cover", "kind"),
    [
        ("deepseek", "yandexart", True, "text_and_cover"),
        ("gigachat", "yandexart", True, "text_and_cover"),
        # A copy without a picture does not call a picture the work of AI.
        ("deepseek", "yandexart", False, "text"),
        # The local SVG cover is drawn by code, not by a model.
        ("deepseek", "local", True, "text"),
        # The local template is the one text no model wrote.
        ("local", "yandexart", True, "cover"),
        ("local", "yandexart", False, None),
        ("local", "local", True, None),
        # A record older than the provider fields: a superfluous line breaks no
        # terms, a missing one does.
        (None, None, True, "text_and_cover"),
        ("", "", False, "text"),
    ],
)
def test_the_kind_follows_what_a_model_made(content, image, has_cover, kind) -> None:
    from app.ai_disclosure import ai_disclosure_kind

    assert ai_disclosure_kind(content, image, has_cover=has_cover) == kind


def test_the_line_is_the_owners_wording() -> None:
    from app.ai_disclosure import AI_DISCLOSURE_RU, ai_disclosure_ru

    assert AI_DISCLOSURE_RU == {
        "text_and_cover": TEXT_AND_COVER,
        "text": TEXT_ONLY,
        "cover": COVER_ONLY,
    }
    assert ai_disclosure_ru("deepseek", "yandexart", has_cover=True) == TEXT_AND_COVER
    assert ai_disclosure_ru("local", "local", has_cover=True) == ""


# --- the message in MAX and Telegram, the Dzen item ----------------------------------


def test_a_message_ends_with_the_disclosure_and_names_no_model(
    surface_service: AINewsService, telegram_surface: str, max_surface: str, approved_draft
) -> None:
    _post_provenance(surface_service, approved_draft.draft_id, "deepseek", "yandexart")
    telegram = TelegramPublisher(secrets={"bot_token": "1:AA"}, config={"chat_id": "@channel"})
    max_publisher = MaxPublisher(secrets={"bot_token": "tok"}, config={"chat_id": "-70123456789012"})

    for surface_id, publisher in ((telegram_surface, telegram), (max_surface, max_publisher)):
        payload = _payload(surface_service, surface_id, approved_draft.draft_id)
        assert payload.image_absolute_url, "the cover goes out with the message"
        assert payload.credit == TEXT_AND_COVER

        text = publisher.render(payload).text
        # Last, in italics, under the reading link.
        assert text.endswith(f"</a>\n<i>{TEXT_AND_COVER}</i>")
        for name in MODEL_NAMES:
            assert name not in text


def test_a_message_without_a_cover_says_only_the_text_was_prepared_with_ai(
    surface_service: AINewsService, telegram_surface: str, approved_draft
) -> None:
    _post_provenance(surface_service, approved_draft.draft_id, "gigachat", "yandexart")
    with surface_service.db.lock:
        surface_service.db.conn.execute(
            "UPDATE post_drafts SET image_url = NULL WHERE draft_id = ?", (approved_draft.draft_id,)
        )
        surface_service.db.conn.commit()

    payload = _payload(surface_service, telegram_surface, approved_draft.draft_id)

    assert payload.image_absolute_url is None
    assert payload.credit == TEXT_ONLY


def test_a_local_cover_is_not_called_the_work_of_ai(
    surface_service: AINewsService, telegram_surface: str, approved_draft
) -> None:
    _post_provenance(surface_service, approved_draft.draft_id, "deepseek", "local")

    assert _payload(surface_service, telegram_surface, approved_draft.draft_id).credit == TEXT_ONLY


def test_a_template_text_under_a_model_cover_names_only_the_cover(
    surface_service: AINewsService, telegram_surface: str, approved_draft
) -> None:
    _post_provenance(surface_service, approved_draft.draft_id, "local", "yandexart")

    assert _payload(surface_service, telegram_surface, approved_draft.draft_id).credit == COVER_ONLY


def test_a_record_without_provenance_counts_as_made_by_a_model(
    surface_service: AINewsService, telegram_surface: str, approved_draft
) -> None:
    _post_provenance(surface_service, approved_draft.draft_id, None, None)

    assert _payload(surface_service, telegram_surface, approved_draft.draft_id).credit == TEXT_AND_COVER


def test_a_material_no_model_touched_ends_with_the_link(
    surface_service: AINewsService, telegram_surface: str, approved_draft
) -> None:
    """The test service writes and draws locally: nothing to disclose, and no
    "Local/Local" either."""

    payload = _payload(surface_service, telegram_surface, approved_draft.draft_id)
    text = TelegramPublisher(secrets={"bot_token": "1:AA"}, config={"chat_id": "@c"}).render(payload).text

    assert payload.credit == ""
    assert text.endswith("</a>")
    assert "<i>" not in text


def test_a_digest_message_ends_with_the_disclosure_too(
    surface_service: AINewsService, telegram_surface: str, max_surface: str, sample_raw_items
) -> None:
    """The Sunday digest goes to the channels through the same payload as a post."""

    week_key = _published_digest(surface_service, sample_raw_items)
    _provenance(surface_service, "weekly_summaries", "digest_id", week_key, "gigachat", "yandexart")
    telegram = TelegramPublisher(secrets={"bot_token": "1:AA"}, config={"chat_id": "@channel"})

    for surface_id in (telegram_surface, max_surface):
        payload = surface_service.surfaces.build_payload(
            surface_service.surfaces.account(surface_id), "digest", week_key
        )
        assert payload.image_absolute_url, "the digest's cover goes out with the message"
        assert payload.credit == TEXT_AND_COVER
        text = telegram.render(payload).text
        assert text.endswith(f"</a>\n<i>{TEXT_AND_COVER}</i>")
        for name in MODEL_NAMES:
            assert name not in text


def test_the_dzen_item_ends_with_the_disclosure_and_names_no_model(
    surface_service: AINewsService, approved_draft
) -> None:
    dzen = surface_service.surfaces.save_account(
        surface_id=None, kind="dzen", title="Дзен", enabled=True,
        config={"author_name": "AI News Desk"}, secrets={"feed_token": "s3cret"}, actor="tester",
    )
    _post_provenance(surface_service, approved_draft.draft_id, "deepseek", "yandexart")

    item = DzenPublisher(secrets={}, config={}).render(
        _payload(surface_service, str(dzen["surface_id"]), approved_draft.draft_id)
    ).text

    assert f"<p><i>{TEXT_AND_COVER}</i></p>]]></content:encoded>" in item
    for name in MODEL_NAMES:
        assert name not in item


# --- the pages a channel links to ------------------------------------------------


def test_the_material_page_ends_with_the_disclosure(
    surface_service: AINewsService, sample_raw_items
) -> None:
    draft_id = _published_post(surface_service, sample_raw_items)
    _post_provenance(surface_service, draft_id, "deepseek", "yandexart")

    page = _client(surface_service).get(f"/news/{publication_slug(POST_DATE, draft_id)}")

    assert page.status_code == 200
    assert f"<footer>{TEXT_AND_COVER}</footer>" in page.text
    for name in MODEL_NAMES:
        assert name not in page.text


def test_the_digest_page_ends_with_the_disclosure(
    surface_service: AINewsService, sample_raw_items
) -> None:
    week_key = _published_digest(surface_service, sample_raw_items)
    _provenance(surface_service, "weekly_summaries", "digest_id", week_key, "gigachat", "yandexart")

    page = _client(surface_service).get(f"/digest/{week_key}")

    assert page.status_code == 200
    assert f"<footer>{TEXT_AND_COVER}</footer>" in page.text
    for name in MODEL_NAMES:
        assert name not in page.text


# --- the public API ----------------------------------------------------------------


def test_public_posts_and_digests_carry_the_kind_and_keep_the_names_for_the_api(
    surface_service: AINewsService, sample_raw_items
) -> None:
    week_key = _published_digest(surface_service, sample_raw_items)
    [draft_id] = [
        row["draft_id"]
        for row in surface_service.db.conn.execute("SELECT draft_id FROM published_posts").fetchall()
    ]
    _post_provenance(surface_service, draft_id, "deepseek", "yandexart")
    _provenance(surface_service, "weekly_summaries", "digest_id", week_key, "gigachat", "yandexart")
    client = _client(surface_service)

    latest = client.get("/api/public/posts/latest").json()["item"]
    week = client.get(f"/api/public/weeks/{week_key}").json()
    feed = client.get("/feed").json()["items"][0]
    digest = client.get("/api/public/digest/latest").json()["item"]

    for post in (latest, week["posts"][0], feed):
        assert post["ai_disclosure"] == "text_and_cover"
        assert post["generated_by"] == "DeepSeek/Alice AI ART"
    for item in (digest, week["digest"]):
        assert item["ai_disclosure"] == "text_and_cover"
        assert item["generated_by"] == "GigaChat/Alice AI ART"


def test_a_material_no_model_touched_has_no_kind(
    surface_service: AINewsService, sample_raw_items
) -> None:
    _published_post(surface_service, sample_raw_items)

    latest = _client(surface_service).get("/api/public/posts/latest").json()["item"]

    assert latest["ai_disclosure"] is None


# --- the site ------------------------------------------------------------------------


_WINDOW_SHIM = """
globalThis.window = {
  location: { search: "", pathname: "/" },
  localStorage: { getItem() { return null; }, setItem() {} },
};
"""


def test_the_site_words_the_line_in_both_languages() -> None:
    dictionary = fe.i18n()
    russian = dictionary[dictionary.index("  ru: {"):dictionary.index("  en: {")]
    english = dictionary[dictionary.index("  en: {"):]

    for key, ru, en in (
        ("common.aiDisclosureTextAndCover", TEXT_AND_COVER, TEXT_AND_COVER_EN),
        ("common.aiDisclosureText", TEXT_ONLY, TEXT_ONLY_EN),
        ("common.aiDisclosureCover", COVER_ONLY, COVER_ONLY_EN),
    ):
        assert f'"{key}": "{ru}"' in russian
        assert f'"{key}": "{en}"' in english
    assert "common.aiCredit" not in dictionary


def test_the_site_line_is_the_readers_language_and_nothing_for_an_unknown_kind() -> None:
    document = fe.document()
    script = (
        _WINDOW_SHIM
        + fe.function_body(document, "const I18N = {", "function applyStaticTranslations(")
        + fe.function_body(document, "const AI_DISCLOSURE_KEYS = {", "function createArchiveItem(")
        + """
const kinds = ["text_and_cover", "text", "cover", null, undefined, "", "unknown", "__proto__", "constructor"];
const read = () => kinds.map((kind) => aiDisclosureText({ ai_disclosure: kind }));
const ru = read();
currentLanguage = "en";
const en = read();
console.log(JSON.stringify({ ru, en, missing: aiDisclosureText(null) }));
"""
    )
    seen = json.loads(fe.run_node(script))

    assert seen["ru"] == [TEXT_AND_COVER, TEXT_ONLY, COVER_ONLY, "", "", "", "", "", ""]
    assert seen["en"] == [TEXT_AND_COVER_EN, TEXT_ONLY_EN, COVER_ONLY_EN, "", "", "", "", "", ""]
    assert seen["missing"] == ""


def test_the_site_card_names_no_model_and_ends_with_the_line() -> None:
    card = fe.function_body(fe.document(), "function createArchiveItem(", "function weekArchiveEntries(")

    assert "common.aiCredit" not in card
    assert "item.generated_by" not in card
    assert "aiDisclosureText(item)" in card
    assert 'className = "ai-disclosure"' in card
    # After the sources: the last line of the card.
    assert card.index("article.append(sourceLabel, sources)") < card.index('"ai-disclosure"')
    assert card.index('"ai-disclosure"') < card.index("return article;")
    assert ".ai-disclosure {" in fe.styles()


# --- the channel showcase ---------------------------------------------------------------


def test_the_showcase_words_the_line_like_the_channel() -> None:
    script = (fe.STATIC_DIR / "channel-showcase.js").read_text(encoding="utf-8")

    for line in (TEXT_AND_COVER, TEXT_ONLY, COVER_ONLY):
        assert f'"{line}"' in script
    assert "aiCredit" not in script
    assert "generated_by" not in script


def test_the_three_dictionaries_carry_the_servers_words() -> None:
    """The service words the channels, the dictionaries word the pages: the
    Russian line must not drift between them."""

    from app.ai_disclosure import AI_DISCLOSURE_RU

    showcase = (fe.STATIC_DIR / "channel-showcase.js").read_text(encoding="utf-8")
    dictionary = fe.i18n()
    russian = dictionary[dictionary.index("  ru: {"):dictionary.index("  en: {")]
    for line in AI_DISCLOSURE_RU.values():
        assert f'"{line}"' in showcase
        assert f'"{line}"' in russian
