"""Every public copy of a material marks an organisation from the registers.

Part 2 of article 13.15 of the Code of Administrative Offences: information
about an organisation on the Ministry of Justice's list of extremist
organisations goes out only with the note that it is banned -- a duty of
anybody who spreads it, not of the mass media alone
(`docs/discovery/07-topic-policy.md` §6, level A). The post of 2026-09-09 named
Meta without it. Decision R-D46 (`docs/discovery/stage2/plan.md`, steps
DS-0.11a-b): Meta and the international LGBT public movement are marked now,
in every public copy -- the site in both editions, the channel showcase, the
`/news` and `/digest` pages, the Dzen item, the MAX and Telegram messages --
in the wording `07` §6 proposes, until the lawyer answers Ju-3.

The mark is a footnote right after the text, put in where a copy is
assembled and never stored: a post published before the marks gets one the
next time it is shown, and a moderator has nothing to delete (POL-07, POL-10).
In a message it is a service line like the AI disclosure -- outside the
editor's 700 characters, inside the platform's cap.

Expectations written before the code (DS-0.11a, strict xfail until DS-0.11b):
`build_payload` lives in `app/surface_service.py` and the renderers in
`app/surfaces/*`, which change only after a test (`CLAUDE.md`). A material
that names nobody must not change by a byte: those tests passed before the
marks and pass after them.
"""

from __future__ import annotations

import hashlib
import html
import json
from dataclasses import replace
from datetime import date, datetime
from xml.sax.saxutils import escape as xml_escape

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.moderation_api import build_app
from app.service import AINewsService
from app.surface_service import publication_slug
from app.surfaces import max as max_module
from app.surfaces import telegram as telegram_module
from app.surfaces.base import MAX_SPEC, MESSENGER_BODY_LIMIT, TELEGRAM_SPEC, SurfaceError, SurfacePayload
from app.surfaces.dzen import DzenPublisher, body_to_html, sources_to_html
from app.surfaces.max import MaxPublisher
from app.surfaces.telegram import TelegramPublisher
from tests import _frontend as fe

# The wording of `07` §6, Russian and English ("banned in Russia as extremist"
# is the English equivalent `07` names). Ju-3 may change it; until then these
# are the strings every copy carries.
META_RU = (
    "Meta — деятельность компании по реализации соцсетей Facebook и Instagram "
    "запрещена в России как экстремистская"
)
META_EN = (
    "Meta — the company's activities in operating the Facebook and Instagram "
    "social networks are banned in Russia as extremist"
)
LGBT_RU = (
    "Международное общественное движение ЛГБТ — организация признана экстремистской, "
    "её деятельность в России запрещена"
)
LGBT_EN = "International LGBT public movement — banned in Russia as extremist"

TEXT_AND_COVER = "Текст и обложка подготовлены с помощью ИИ и могут содержать неточности"

POST_DATE = "2026-09-14"
WEEK_KEY = "2026-09-20"

META_POST_RU = (
    "Meta представила Llama 5\n\n"
    "Компания выпустила открытую модель для агентов.\n\n"
    "Что это значит:\n\n"
    "Открытые модели догоняют закрытые."
)
META_POST_EN = (
    "Meta unveiled Llama 5\n\n"
    "The company released an open model for agents.\n\n"
    "What this means:\n\n"
    "Open models are catching up with closed ones."
)
PLAIN_POST_RU = (
    "OpenAI обновила агентов\n\n"
    "Компания выпустила новый набор инструментов.\n\n"
    "Что это значит:\n\n"
    "Агентов станет проще собирать."
)
PLAIN_POST_EN = (
    "OpenAI updated its agents\n\n"
    "The company released a new toolkit.\n\n"
    "What this means:\n\n"
    "Agents get easier to build."
)
LGBT_DIGEST_RU = (
    "Недельный дайджест: модели и общество\n\n"
    "Исследователи проверили, как модели отвечают ЛГБТ-пользователям.\n\n"
    "Что это значит:\n\n"
    "Проверки предвзятости становятся нормой."
)
LGBT_DIGEST_EN = (
    "Weekly digest: models and society\n\n"
    "Researchers tested how models answer LGBTQ+ users.\n\n"
    "What this means:\n\n"
    "Bias checks are becoming routine."
)

# What a messenger reader sees when a site host is long: the reading link
# grows with it (`tests/test_messenger_render.py` pins the same host).
LONG_HOST = "news.a-rather-long-subdomain.ainewsdesk.ru"


# --- helpers ---------------------------------------------------------------------


def _client(service: AINewsService) -> TestClient:
    return TestClient(build_app(settings=service.settings, service=service))


def _rewrite_post(service: AINewsService, draft_id: str, body_ru: str, body_en: str) -> None:
    """Give a post this text, in the draft and in its publication alike."""

    with service.db.lock:
        for table in ("post_drafts", "published_posts"):
            service.db.conn.execute(
                f"UPDATE {table} SET body_ru = ?, body_en = ? WHERE draft_id = ?",
                (body_ru, body_en, draft_id),
            )
        service.db.conn.commit()


def _rewrite_sources(service: AINewsService, draft_id: str, links: list[dict[str, str]]) -> None:
    payload = json.dumps(links, ensure_ascii=False)
    with service.db.lock:
        for table in ("post_drafts", "published_posts"):
            service.db.conn.execute(
                f"UPDATE {table} SET source_links_json = ? WHERE draft_id = ?", (payload, draft_id)
            )
        service.db.conn.commit()


def _rewrite_digest(service: AINewsService, digest_id: str, body_ru: str, body_en: str) -> None:
    with service.db.lock:
        service.db.conn.execute(
            "UPDATE weekly_summaries SET body_ru = ?, body_en = ? WHERE digest_id = ?",
            (body_ru, body_en, digest_id),
        )
        service.db.conn.commit()


def _post_provenance(service: AINewsService, draft_id: str, content: str, image: str) -> None:
    """Record that models made the post, so its copies end with the AI line."""

    with service.db.lock:
        row = service.db.conn.execute(
            "SELECT metadata_json FROM post_drafts WHERE draft_id = ?", (draft_id,)
        ).fetchone()
        metadata = json.loads(row["metadata_json"] or "{}")
        metadata.update(content_provider=content, image_provider=image)
        service.db.conn.execute(
            "UPDATE post_drafts SET metadata_json = ? WHERE draft_id = ?",
            (json.dumps(metadata, ensure_ascii=False), draft_id),
        )
        service.db.conn.commit()


def _published_post(service: AINewsService, sample_raw_items) -> str:
    """The administrator's post of `POST_DATE`, on the site."""

    dated = [
        replace(item, published_at=datetime.fromisoformat(f"{POST_DATE}T12:00:00"))
        for item in sample_raw_items
    ]
    draft = service.ingest_and_prepare(dated, scheduled_post_date=POST_DATE)
    service.moderate(draft.draft_id, request_id="marks-approve", action="approve", actor="moderator")
    assert service.publish_if_approved(draft.draft_id, POST_DATE) == "published"
    return draft.draft_id


def _published_digest(service: AINewsService, sample_raw_items) -> str:
    """The administrator's digest of `WEEK_KEY`, on the site."""

    _published_post(service, sample_raw_items)
    assert service.build_weekly_digest(WEEK_KEY, [POST_DATE])
    service.moderate_weekly_digest(WEEK_KEY, "marks-digest-approve", "approve", "admin:alexa")
    service.publish_weekly_digest(WEEK_KEY, "marks-digest-publish", "admin:alexa")
    return WEEK_KEY


def _payload(service: AINewsService, surface_id: str, kind: str, key: str) -> SurfacePayload:
    return service.surfaces.build_payload(service.surfaces.account(surface_id), kind, key)


def _telegram() -> TelegramPublisher:
    return TelegramPublisher(secrets={"bot_token": "1:AA"}, config={"chat_id": "@channel"})


def _max() -> MaxPublisher:
    return MaxPublisher(secrets={"bot_token": "tok"}, config={"chat_id": "-70123456789012"})


def _dzen_surface(service: AINewsService) -> str:
    return str(
        service.surfaces.save_account(
            surface_id=None, kind="dzen", title="Дзен", enabled=True,
            config={"author_name": "AI News Desk"}, secrets={"feed_token": "s3cret"}, actor="tester",
        )["surface_id"]
    )


def _full_body() -> str:
    """A messenger body that takes the editor's whole budget."""

    return "Заголовок\n\n" + "x" * (MESSENGER_BODY_LIMIT - len("Заголовок\n\n"))


def _messenger_payload(body: str, **overrides) -> SurfacePayload:
    values = dict(
        entity_kind="post",
        entity_key="d1",
        title="Заголовок",
        body=body,
        image_url="/api/images/1",
        image_absolute_url="https://api.test/api/images/1",
        source_links=[],
        public_url="https://ainewsdesk.ru/?week=2026-09-20#post-42",
        topic="llm_and_agents",
        topic_label="LLM и агенты",
        credit=TEXT_AND_COVER,
        published_at="2026-09-14T09:00:00",
        site_host="ainewsdesk.ru",
    )
    values.update(overrides)
    return SurfacePayload(**values)


# --- the channel showcase: a moderator's MAX channel ------------------------------


@pytest.fixture(autouse=True)
def _no_auto_adaptation(request) -> None:
    """Every test here reads a message of a material whose text it set itself.

    A daily draft and a published digest queue their adaptation on the
    worker thread, and a version adapted from the text before a test rewrote
    it is what the message would carry -- a race the digest test lost now and
    then. The footnote on an adapted version has its own test, with the
    version saved by hand.
    """

    if "surface_service" not in request.fixturenames:
        return
    service = request.getfixturevalue("surface_service")
    service.surfaces.settings = service.settings.model_copy(update={"surface_auto_adapt": False})


@pytest.fixture()
def local_publisher(monkeypatch):
    from app.surfaces.local import LocalPublisher

    monkeypatch.setattr(
        "app.surface_service.build_publisher",
        lambda kind, *, secrets, config: LocalPublisher(secrets=secrets, config=config),
    )


@pytest.fixture()
def moderator_id(surface_service: AINewsService) -> str:
    account_id = new_account_id()
    surface_service.db.insert_account(
        account_id=account_id, login="editor.marks", role=ROLE_MODERATOR,
        password_hash=hash_password("a-marks-showcase-password"),
        email="editor.marks@ainewsdesk.ru",
    )
    surface_service.editorial_for(account_id).update_topic_plan(
        {
            "topics": [{"slug": "ai_tools", "label_ru": "Инструменты", "label_en": "Tools", "keywords": ["ai"]}],
            "schedule": {str(weekday): "ai_tools" for weekday in range(5)},
        },
        actor="moderator:editor.marks",
    )
    return account_id


@pytest.fixture()
def their_max(surface_service: AINewsService, moderator_id: str) -> str:
    # A Thursday of the post's week: the showcase opens on it.
    surface_service.channel_showcases.today = lambda: date(2026, 9, 17)
    account = surface_service.surfaces.save_account(
        surface_id=None, kind="max", title="Новости ИИ", enabled=True,
        config={"chat_id": "-70987654321098"}, secrets={"bot_token": "a-token"},
        actor="tester", owner_account_id=moderator_id,
    )
    return str(account["surface_id"])


def _showcase_item(
    service: AINewsService, sample_raw_items, moderator_id: str, surface_id: str,
    body_ru: str, body_en: str,
) -> dict:
    draft = service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date=POST_DATE, owner_account_id=moderator_id
    )
    service.moderate(draft.draft_id, request_id="marks-showcase", action="approve", actor="moderator:editor.marks")
    service.surfaces.publish_now(
        surface_id=surface_id, entity_kind="post", entity_key=draft.draft_id, actor="moderator:editor.marks",
    )
    _rewrite_post(service, draft.draft_id, body_ru, body_en)
    service.channel_showcases.describe(surface_id, "moderator:editor.marks")
    token = str(service.db.showcase_for_surface(surface_id)["token"])
    response = _client(service).get(f"/api/public/showcases/{token}")
    assert response.status_code == 200, response.text
    [item] = response.json()["items"]
    return item


# --- the names and the wording ------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Meta представила Llama 5", (META_RU,)),
        ("Акции Meta Platforms выросли", (META_RU,)),
        ("Модель компании Meta вышла в открытый доступ", (META_RU,)),
        ("Meta's new model", (META_RU,)),
        ("META выросла на бирже", (META_RU,)),
        # The transliteration in its Russian cases (`07` §6: «Meta», «Мета», «компании Meta»).
        ("Мета представила модель", (META_RU,)),
        ("Модель Меты", (META_RU,)),
        ("Мете пришлось ответить", (META_RU,)),
        ("Регулятор оштрафовал Мету", (META_RU,)),
        ("Вместе с Метой", (META_RU,)),
        # The two networks the ban names, in both scripts.
        ("Реклама в Facebook", (META_RU,)),
        ("Пост в Фейсбуке", (META_RU,)),
        ("Instagram добавил ИИ-фильтры", (META_RU,)),
        ("Фото в Инстаграме", (META_RU,)),
        ("Аккаунт в инстаграмме", (META_RU,)),
        # The movement: worst case first (`07` §1.2, principle 1) -- any
        # spelling of the abbreviation counts.
        ("Международное общественное движение ЛГБТ", (LGBT_RU,)),
        ("Сторонники движения ЛГБТ", (LGBT_RU,)),
        ("ЛГБТ-сообщество", (LGBT_RU,)),
        ("Опрос лгбт-пользователей", (LGBT_RU,)),
        ("LGBTQ+ users", (LGBT_RU,)),
        # One footnote per organisation, in the order of the list.
        ("ЛГБТ-активисты и Meta", (META_RU, LGBT_RU)),
        ("Meta, Facebook и Instagram", (META_RU,)),
        # Words that only look like the names.
        ("Метаданные модели и мета-анализ", ()),
        ("Метавселенная и метаобучение", ()),
        ("metadata and meta-learning", ()),
        ("MetaGPT и Metaculus", ()),
        ("WhatsApp обновил звонки", ()),
        ("", ()),
    ],
)
def test_a_name_is_found_in_its_forms_and_marked_in_the_wording_of_07(text: str, expected: tuple) -> None:
    from app.policy_marks import policy_marks

    assert policy_marks([text], language="ru") == expected


# The spellings the first list missed (review of part 3 of wave 0, DS-0.11b),
# and the words next to them that stay unmarked. A missing footnote is the
# offence and one too many costs a line (`07` §1.2, principle 1).
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # «Мета» in capitals and in any case as a word of its own.
        ("МЕТА представила новую модель", (META_RU,)),
        ("Акции МЕТЫ выросли", (META_RU,)),
        ("компания мета запустила ассистента", (META_RU,)),
        # Another transliteration, and the assistant's name written as one word.
        ("Мэта представила очки", (META_RU,)),
        ("Очки от Мэты", (META_RU,)),
        ("MetaAI отвечает в мессенджере", (META_RU,)),
        ("Ассистент metaai", (META_RU,)),
        # Words made of the networks' names, and «Инста».
        ("Инстаграмный блогер", (META_RU,)),
        ("инстаграмные фильтры", (META_RU,)),
        ("Фейсбучный пост", (META_RU,)),
        ("фэйсбучная группа", (META_RU,)),
        ("Фото в Инсте", (META_RU,)),
        ("Подписчики Инсты", (META_RU,)),
        # The abbreviation inside a word.
        ("антиЛГБТ", (LGBT_RU,)),
        ("antiLGBT", (LGBT_RU,)),
        # A capital before a hyphen is the name's, as «Meta-» is: «Мета-анализ»
        # opening a sentence gets a footnote too many -- a line, not an offence.
        ("Мета-анализ 40 исследований", (META_RU,)),
        # What merely begins with the name, and the lower-case prefix «мета-»:
        # «метаданные» and «метавселенная» are not the company.
        ("Метаданные модели", ()),
        ("МЕТАДАННЫЕ", ()),
        ("метаданные и метавселенная", ()),
        ("Метавселенная", ()),
        ("мета-анализ и мета-обучение", ()),
        ("Метаболизм и метан", ()),
        ("Мэтр и Мэтью", ()),
        ("Институт, инстанция и инсталляция", ()),
    ],
)
def test_the_spellings_the_review_found_are_marked_and_their_neighbours_are_not(
    text: str, expected: tuple
) -> None:
    from app.policy_marks import policy_marks

    assert policy_marks([text], language="ru") == expected


def test_the_english_edition_carries_the_english_wording() -> None:
    from app.policy_marks import policy_marks

    assert policy_marks(["Meta unveiled Llama 5"], language="en") == (META_EN,)
    assert policy_marks(["LGBT users and Meta"], language="en") == (META_EN, LGBT_EN)


def test_the_list_moves_together_with_its_version() -> None:
    """A wording, a name, a domain or a kind changes only with a new
    `POLICY_MARKS_VERSION`: the version and the digests of both lists are
    pinned, so an edit that keeps the version fails here. Ju-3 is expected to
    change the wording. Version 3 (step DS-4.4b) added the statuses by kind of
    the registers' entries; the list of Meta and the LGBT movement is the one
    of version 2, digest for digest."""

    from dataclasses import asdict

    from app.policy_marks import MARKED_ORGANISATIONS, POLICY_MARKS_VERSION, REGISTER_MARKS

    def digest(entries) -> str:
        data = json.dumps([asdict(entry) for entry in entries], ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(data.encode("utf-8")).hexdigest()

    assert (POLICY_MARKS_VERSION, digest(MARKED_ORGANISATIONS), digest(REGISTER_MARKS)) == (
        3,
        "158516676dbd6799e935e6177a1b15c1b4828d38c44e1fc695d0e2ab5ffa3488",
        "9d73107593e4807e43cf4b0d42990266091ea418b9e04b247ba00f86a7ed4de5",
    )
    # The wording is the one every copy carries.
    assert [(entry.key, entry.mark_ru, entry.mark_en) for entry in MARKED_ORGANISATIONS] == [
        ("meta", META_RU, META_EN),
        ("lgbt_movement", LGBT_RU, LGBT_EN),
    ]


def test_a_copy_has_one_of_two_languages() -> None:
    from app.policy_marks import policy_marks

    with pytest.raises(ValueError, match="language"):
        policy_marks(["Meta"], language="de")


def test_a_footnote_typed_in_by_hand_is_not_added_twice() -> None:
    """The post of 2026-09-09 may be fixed by hand with the wording of `07`
    §6; the other organisation still gets its own footnote."""

    from app.policy_marks import policy_marks

    assert policy_marks([f"{META_POST_RU}\n\n{META_RU}"], language="ru") == ()
    assert policy_marks([f"{META_POST_RU}\n\n{META_RU}", "ЛГБТ-сообщество"], language="ru") == (LGBT_RU,)
    # The other language's wording is not this edition's footnote.
    assert policy_marks([f"{META_POST_EN}\n\n{META_RU}"], language="en") == (META_EN,)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://ai.meta.com/blog/llama-5/", (META_RU,)),
        ("https://about.fb.com/news/", (META_RU,)),
        ("https://www.instagram.com/p/abc/", (META_RU,)),
        ("https://facebook.com/somepage", (META_RU,)),
        ("https://example.com/meta-and-facebook", ()),
        ("https://notmeta.com/", ()),
        ("https://meta.com.example.test/", ()),
        ("not a url", ()),
    ],
)
def test_a_source_on_the_organisations_domain_counts(url: str, expected: tuple) -> None:
    """`07` §6: a source matches by its domain exactly."""

    from app.policy_marks import policy_marks

    assert policy_marks(["Новая модель для агентов"], language="ru", urls=[url]) == expected


# --- the site and its English edition -------------------------------------------------


def test_the_site_marks_a_post_in_both_editions_and_keeps_the_stored_text(
    surface_service: AINewsService, sample_raw_items
) -> None:
    """The post of 2026-09-09 is the case: stored without a mark, shown with one."""

    draft_id = _published_post(surface_service, sample_raw_items)
    _rewrite_post(surface_service, draft_id, META_POST_RU, META_POST_EN)
    [post_id] = [
        row["id"] for row in surface_service.db.conn.execute("SELECT id FROM published_posts").fetchall()
    ]
    client = _client(surface_service)

    copies = (
        client.get("/api/public/posts/latest").json()["item"],
        client.get(f"/api/public/posts/{post_id}").json()["item"],
        client.get(f"/api/public/weeks/{WEEK_KEY}").json()["posts"][0],
        client.get("/feed").json()["items"][0],
    )

    for post in copies:
        # A footnote right after the text, one paragraph of its own.
        assert post["body_ru"] == f"{META_POST_RU}\n\n{META_RU}"
        assert post["body_en"] == f"{META_POST_EN}\n\n{META_EN}"
        # The headline is the text's own.
        assert post["title_ru"] == "Meta представила Llama 5"
        assert post["title_en"] == "Meta unveiled Llama 5"
    stored = surface_service.db.conn.execute(
        "SELECT p.body_ru, p.body_en, d.body_ru AS draft_ru FROM published_posts p "
        "JOIN post_drafts d ON d.draft_id = p.draft_id WHERE p.draft_id = ?",
        (draft_id,),
    ).fetchone()
    assert (stored["body_ru"], stored["body_en"], stored["draft_ru"]) == (
        META_POST_RU, META_POST_EN, META_POST_RU,
    )


def test_the_site_marks_a_digest_in_both_editions(
    surface_service: AINewsService, sample_raw_items
) -> None:
    week_key = _published_digest(surface_service, sample_raw_items)
    _rewrite_digest(surface_service, week_key, LGBT_DIGEST_RU, LGBT_DIGEST_EN)
    client = _client(surface_service)

    copies = (
        client.get("/api/public/digest/latest").json()["item"],
        client.get(f"/api/public/digest/{week_key}").json()["item"],
        client.get(f"/api/public/weeks/{week_key}").json()["digest"],
    )

    for digest in copies:
        assert digest["body_ru"] == f"{LGBT_DIGEST_RU}\n\n{LGBT_RU}"
        assert digest["body_en"] == f"{LGBT_DIGEST_EN}\n\n{LGBT_EN}"


def test_a_source_headline_naming_meta_marks_the_card(
    surface_service: AINewsService, sample_raw_items
) -> None:
    """`07` §6 (3): the headline of a source in the list names the organisation."""

    draft_id = _published_post(surface_service, sample_raw_items)
    _rewrite_post(surface_service, draft_id, PLAIN_POST_RU, PLAIN_POST_EN)
    _rewrite_sources(
        surface_service, draft_id, [{"title": "Meta открыла веса Llama 5", "url": "https://example.com/llama"}]
    )

    post = _client(surface_service).get("/api/public/posts/latest").json()["item"]

    assert post["body_ru"] == f"{PLAIN_POST_RU}\n\n{META_RU}"
    assert post["body_en"] == f"{PLAIN_POST_EN}\n\n{META_EN}"


def test_the_site_does_not_double_a_footnote_typed_in_by_hand(
    surface_service: AINewsService, sample_raw_items
) -> None:
    draft_id = _published_post(surface_service, sample_raw_items)
    by_hand_ru = f"{META_POST_RU}\n\n{META_RU}"
    by_hand_en = f"{META_POST_EN}\n\n{META_EN}"
    _rewrite_post(surface_service, draft_id, by_hand_ru, by_hand_en)

    post = _client(surface_service).get("/api/public/posts/latest").json()["item"]

    assert (post["body_ru"], post["body_en"]) == (by_hand_ru, by_hand_en)


_DOM_SHIM = (
    "function el(tag) { return { tag, children: [], className: '', textContent: '',"
    " appendChild(c) { this.children.push(c); return c; }, replaceChildren() { this.children = []; } }; }\n"
    "globalThis.document = { createElement: el };\n"
)


def test_the_site_and_the_showcase_draw_each_footnote_as_a_paragraph_after_the_text() -> None:
    """The API carries the footnotes inside the edition's text; both page
    renderers -- the site's and the showcase's -- keep each one a paragraph of
    its own, after the text. Not an expectation: the renderers do not change."""

    cases = [f"{META_POST_RU}\n\n{META_RU}\n\n{LGBT_RU}", f"{META_POST_EN}\n\n{META_EN}"]
    draw = (
        f"const cases = {json.dumps(cases, ensure_ascii=False)};\n"
        "console.log(JSON.stringify(cases.map((text) => { const box = el('div');"
        " renderEditorialText(box, text, 1); return box.children.map((c) => [c.tag, c.textContent]); })));"
    )
    site = fe.function_body(fe.app_js(), "const DISPLAY_SUBHEADING_MAX", "function renderPromptLogs(")
    showcase = fe.function_body(
        (fe.STATIC_DIR / "channel-showcase.js").read_text(encoding="utf-8"), "  var TOKEN =", "  // --- the page"
    )

    for renderer in (site, showcase):
        ru, en = json.loads(fe.run_node(_DOM_SHIM + renderer + "\n" + draw))
        assert ru[-3:] == [["p", "Открытые модели догоняют закрытые."], ["p", META_RU], ["p", LGBT_RU]]
        assert en[-2:] == [["p", "Open models are catching up with closed ones."], ["p", META_EN]]


# --- the channel showcase ----------------------------------------------------------------


def test_the_channel_showcase_marks_a_post(
    surface_service: AINewsService, sample_raw_items, moderator_id: str, their_max: str, local_publisher
) -> None:
    item = _showcase_item(
        surface_service, sample_raw_items, moderator_id, their_max, META_POST_RU, META_POST_EN
    )

    assert item["body_ru"] == f"{META_POST_RU}\n\n{META_RU}"


# --- the pages a channel links to ------------------------------------------------------


def test_the_material_page_carries_the_footnote_after_the_text(
    surface_service: AINewsService, sample_raw_items
) -> None:
    draft_id = _published_post(surface_service, sample_raw_items)
    _rewrite_post(surface_service, draft_id, META_POST_RU, META_POST_EN)

    page = _client(surface_service).get(f"/news/{publication_slug(POST_DATE, draft_id)}").text

    mark = f"<p><i>{html.escape(META_RU)}</i></p>"
    assert mark in page
    assert page.index(body_to_html(META_POST_RU)) < page.index(mark) < page.index("<h2>Источники</h2>")


def test_the_digest_page_carries_the_footnote_after_the_text(
    surface_service: AINewsService, sample_raw_items
) -> None:
    week_key = _published_digest(surface_service, sample_raw_items)
    _rewrite_digest(surface_service, week_key, LGBT_DIGEST_RU, LGBT_DIGEST_EN)

    page = _client(surface_service).get(f"/digest/{week_key}").text

    mark = f"<p><i>{html.escape(LGBT_RU)}</i></p>"
    assert mark in page
    assert page.index(body_to_html(LGBT_DIGEST_RU)) < page.index(mark) < page.index("<h2>Источники</h2>")


# --- the Dzen item --------------------------------------------------------------------------


def test_the_dzen_item_carries_the_footnote_after_the_text(
    surface_service: AINewsService, approved_draft
) -> None:
    dzen = _dzen_surface(surface_service)
    _rewrite_post(surface_service, approved_draft.draft_id, META_POST_RU, META_POST_EN)

    item = DzenPublisher(secrets={}, config={}).render(
        _payload(surface_service, dzen, "post", approved_draft.draft_id)
    ).text

    content = item[item.index("<content:encoded>"):]
    mark = f"<p><i>{xml_escape(META_RU)}</i></p>"
    assert mark in content
    assert content.index(mark) < content.index("<h2>Источники</h2>")


def test_the_dzen_feed_carries_the_footnote(
    surface_service: AINewsService, approved_draft, local_publisher
) -> None:
    dzen = _dzen_surface(surface_service)
    _rewrite_post(surface_service, approved_draft.draft_id, META_POST_RU, META_POST_EN)
    surface_service.surfaces.publish_now(
        surface_id=dzen, entity_kind="post", entity_key=approved_draft.draft_id, actor="moderator",
    )

    feed = _client(surface_service).get("/feeds/dzen/s3cret.xml")

    assert feed.status_code == 200
    assert f"<p><i>{xml_escape(META_RU)}</i></p>" in feed.text


# --- the messages in MAX and Telegram ------------------------------------------------------


def test_max_and_telegram_carry_the_footnote_after_the_text_as_a_service_line(
    surface_service: AINewsService, telegram_surface: str, max_surface: str, approved_draft
) -> None:
    _rewrite_post(surface_service, approved_draft.draft_id, META_POST_RU, META_POST_EN)
    _post_provenance(surface_service, approved_draft.draft_id, "deepseek", "yandexart")

    for surface_id, publisher in ((telegram_surface, _telegram()), (max_surface, _max())):
        payload = _payload(surface_service, surface_id, "post", approved_draft.draft_id)
        rendered = publisher.render(payload)
        text = rendered.text

        mark = f"<i>{META_RU}</i>"
        assert mark in text
        # Right after the text, before the reading link; the AI line stays last.
        assert text.index("Открытые модели догоняют закрытые.") < text.index(mark) < text.index("<a href=")
        assert text.endswith(f"</a>\n<i>{TEXT_AND_COVER}</i>")
        # The service's line, like the link and the AI line: it does not eat
        # the editor's 700 characters.
        assert rendered.visible_length == publisher.render(replace(payload, policy_marks=())).visible_length
        assert rendered.limit == MESSENGER_BODY_LIMIT


def test_an_adapted_messenger_version_is_marked_by_its_own_text(
    surface_service: AINewsService, telegram_surface: str, max_surface: str, approved_draft
) -> None:
    """MAX carries the Telegram version; the version names Instagram, the site text names nobody."""

    _rewrite_post(surface_service, approved_draft.draft_id, PLAIN_POST_RU, PLAIN_POST_EN)
    surface_service.surfaces.save_override(
        surface_id=telegram_surface, entity_kind="post", entity_key=approved_draft.draft_id,
        title=None,
        body="Instagram открыл ИИ-редактор фото\n\n📸 Снимки правятся по описанию.\n\n🧪 Пока в тесте.",
        image_url=None, adapted_by="telegram", actor="tester",
    )

    for surface_id, publisher in ((telegram_surface, _telegram()), (max_surface, _max())):
        text = publisher.render(_payload(surface_service, surface_id, "post", approved_draft.draft_id)).text
        assert f"<i>{META_RU}</i>" in text


def test_a_digest_message_is_marked_too(
    surface_service: AINewsService, telegram_surface: str, max_surface: str, sample_raw_items, monkeypatch
) -> None:
    # The message is built from the digest's own text. Left on, the automatic
    # adaptation the digest's build queues runs on its worker thread, and once
    # it has stored a version from the text before the rewrite below, the
    # message is that version's -- marked by its own text, the test above --
    # so the worker's speed decided the outcome.
    monkeypatch.setattr(surface_service.settings, "surface_auto_adapt", False)
    week_key = _published_digest(surface_service, sample_raw_items)
    _rewrite_digest(surface_service, week_key, LGBT_DIGEST_RU, LGBT_DIGEST_EN)

    for surface_id, publisher in ((telegram_surface, _telegram()), (max_surface, _max())):
        text = publisher.render(_payload(surface_service, surface_id, "digest", week_key)).text
        assert f"<i>{LGBT_RU}</i>" in text


def test_max_keeps_the_footnotes_out_of_the_editors_700_and_inside_its_4000() -> None:
    """Both organisations, a body at its whole budget, the longest reading link."""

    payload = _messenger_payload(_full_body(), policy_marks=(META_RU, LGBT_RU), site_host=LONG_HOST)

    rendered = _max().render(payload)

    assert f"<i>{META_RU}</i>\n<i>{LGBT_RU}</i>" in rendered.text
    assert (rendered.visible_length, rendered.limit) == (MESSENGER_BODY_LIMIT, MESSENGER_BODY_LIMIT)
    assert not rendered.over_budget
    assert max_module.visible_length(rendered.text) <= MAX_SPEC.body_limit


def test_a_telegram_caption_with_a_footnote_at_the_full_budget_still_fits() -> None:
    payload = _messenger_payload(_full_body(), policy_marks=(META_RU,))

    rendered = _telegram().render(payload)

    assert f"<i>{META_RU}</i>" in rendered.text
    assert not rendered.over_budget
    assert telegram_module.visible_length(rendered.text) <= TELEGRAM_SPEC.body_limit


def test_a_telegram_caption_past_its_1024_is_refused_before_the_network(monkeypatch) -> None:
    """Two footnotes, a full body and a long reading link overflow a photo
    caption: the message is not sent rather than cut or bounced by the API."""

    def trap(*_args, **_kwargs):
        raise AssertionError("an over-long caption reached the network")

    monkeypatch.setattr(telegram_module, "post_json", trap)
    payload = _messenger_payload(_full_body(), policy_marks=(META_RU, LGBT_RU), site_host=LONG_HOST)

    rendered = _telegram().render(payload)

    whole = telegram_module.visible_length(rendered.text)
    assert whole > TELEGRAM_SPEC.body_limit
    assert (rendered.visible_length, rendered.limit) == (whole, TELEGRAM_SPEC.body_limit)
    assert rendered.over_budget
    with pytest.raises(SurfaceError, match=f"{whole} из {TELEGRAM_SPEC.body_limit}"):
        _telegram().publish(rendered, idempotency_key="k")
    # Without a cover it is a text message, and 4096 leaves it room.
    assert not _telegram().render(replace(payload, image_absolute_url=None)).over_budget


# --- a material that names nobody -----------------------------------------------------------
#
# Not expectations: these pass on the code before the marks and must keep
# passing after them.


def test_a_post_that_names_nobody_reaches_the_site_and_its_pages_unchanged(
    surface_service: AINewsService, sample_raw_items
) -> None:
    draft_id = _published_post(surface_service, sample_raw_items)
    _rewrite_post(surface_service, draft_id, PLAIN_POST_RU, PLAIN_POST_EN)
    [post_id] = [
        row["id"] for row in surface_service.db.conn.execute("SELECT id FROM published_posts").fetchall()
    ]
    client = _client(surface_service)

    for post in (
        client.get("/api/public/posts/latest").json()["item"],
        client.get(f"/api/public/posts/{post_id}").json()["item"],
        client.get(f"/api/public/weeks/{WEEK_KEY}").json()["posts"][0],
        client.get("/feed").json()["items"][0],
    ):
        assert post["body_ru"] == PLAIN_POST_RU
        assert post["body_en"] == PLAIN_POST_EN

    links = json.loads(
        surface_service.db.conn.execute(
            "SELECT source_links_json FROM published_posts WHERE draft_id = ?", (draft_id,)
        ).fetchone()["source_links_json"]
    )
    page = client.get(f"/news/{publication_slug(POST_DATE, draft_id)}").text
    # The article is the text and the sources, and nothing between them.
    assert f"{body_to_html(PLAIN_POST_RU)}\n{sources_to_html(links)}\n</article>" in page


def test_a_digest_that_names_nobody_reaches_the_site_and_its_page_unchanged(
    surface_service: AINewsService, sample_raw_items
) -> None:
    week_key = _published_digest(surface_service, sample_raw_items)
    _rewrite_digest(surface_service, week_key, PLAIN_POST_RU, PLAIN_POST_EN)
    client = _client(surface_service)

    for digest in (
        client.get("/api/public/digest/latest").json()["item"],
        client.get(f"/api/public/weeks/{week_key}").json()["digest"],
    ):
        assert digest["body_ru"] == PLAIN_POST_RU
        assert digest["body_en"] == PLAIN_POST_EN

    links = json.loads(
        surface_service.db.conn.execute(
            "SELECT source_links_json FROM weekly_summaries WHERE digest_id = ?", (week_key,)
        ).fetchone()["source_links_json"]
    )
    page = client.get(f"/digest/{week_key}").text
    assert f"{body_to_html(PLAIN_POST_RU)}\n{sources_to_html(links)}\n</article>" in page


def test_a_post_that_names_nobody_reaches_the_showcase_unchanged(
    surface_service: AINewsService, sample_raw_items, moderator_id: str, their_max: str, local_publisher
) -> None:
    item = _showcase_item(
        surface_service, sample_raw_items, moderator_id, their_max, PLAIN_POST_RU, PLAIN_POST_EN
    )

    assert item["body_ru"] == PLAIN_POST_RU


def test_a_post_that_names_nobody_reaches_dzen_and_the_messengers_unchanged(
    surface_service: AINewsService, telegram_surface: str, max_surface: str, approved_draft
) -> None:
    _rewrite_post(surface_service, approved_draft.draft_id, PLAIN_POST_RU, PLAIN_POST_EN)
    _post_provenance(surface_service, approved_draft.draft_id, "deepseek", "yandexart")
    dzen = _dzen_surface(surface_service)

    payload = _payload(surface_service, dzen, "post", approved_draft.draft_id)
    item = DzenPublisher(secrets={}, config={}).render(payload).text
    assert (
        "<content:encoded><![CDATA["
        + body_to_html(PLAIN_POST_RU)
        + sources_to_html(payload.source_links)
        + f"<p><i>{xml_escape(TEXT_AND_COVER)}</i></p>"
        + "]]></content:encoded>"
    ) in item

    for surface_id, publisher in ((telegram_surface, _telegram()), (max_surface, _max())):
        payload = _payload(surface_service, surface_id, "post", approved_draft.draft_id)
        label = f"Читать на {payload.site_host}" if payload.site_host else "Читать на сайте"
        assert publisher.render(payload).text == (
            "<b>OpenAI обновила агентов</b>\n\n"
            "Компания выпустила новый набор инструментов.\n\n"
            "Что это значит:\n\n"
            "Агентов станет проще собирать.\n\n"
            f'<a href="{html.escape(payload.public_url, quote=True)}">{label}</a>\n'
            f"<i>{TEXT_AND_COVER}</i>"
        )
