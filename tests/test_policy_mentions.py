"""Level P after its review: no footnote on a guess, a doubtful match waits for the administrator.

Step DS-4.4b of `docs/discovery/stage2/plan.md`, before `live` (step 4.6):
`docs/discovery/07-topic-policy.md` §6 finds a name «по имени в тексте — с
ручной проверкой спорных совпадений администратором», and the review of the
first cut of level P found what that meant in code:

1. a name of one word matched by its stem -- «Мемориал» marked «мемориальный»;
2. a person was footnoted by «Имя Фамилия», so a namesake was called a foreign
   agent -- the risk of defamation;
3. nothing let the administrator check a doubtful match.

What level P does now, and what these tests hold it to:

- a name of an organisation in two words or more is footnoted at once, as
  before; a name of one word matches the forms of its declension alone and is
  a doubtful match; a person's name in any of its orders is a doubtful match;
- a doubtful match is never footnoted on its own: «Одобрить» waits for the
  administrator's decision (`409 mentions_pending`), the moderator is told the
  material waits without being told whom it names;
- the administrator decides «Это он/она — поставить пометку» or «Совпадение
  имён — без пометки» from a queue -- the name, the entry of the register, an
  excerpt of at most 300 characters, whose material -- or on their own desk;
  each decision is an event of the security journal; a decision belongs to the
  material and holds in every copy of it, the adapted messages included;
- an edit takes no footnote off, and does not carry a «без пометки» over to a
  sentence it was not taken on;
- another owner's material is `404 not_found`;
- level M (step 3.4) flags «нужна пометка» by the same reading of a name;
- a material whose source a register listed after its publication is not taken
  down, it is listed for the administrator (the owner's decision 5 of the
  review, as built).

The registers are synthetic and synchronised into each test's own database
(`tests/test_policy_level_p.py`). «Мемориал» is the review's own example of a
one-word name; the entry here is invented around it.

Written before the code, `xfail(strict=True)`, and lifted with it: the
footnotes of a message are decided in `app/surface_service.py` and printed by
`app/surfaces/*`, which change only after a test (`CLAUDE.md`).
"""

from __future__ import annotations

import html
import json
from collections import Counter
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.db import Database
from app.discovery.policy.index import IndexedName, load_index, name_key
from app.discovery.policy.mentions import EXCERPT_CHARS, MentionIndex, declensions, excerpt, person_forms
from app.discovery.policy.post_level import DISMISS, MARK, MentionDecision, PostLevel, read_decisions, write_decision
from app.moderation_api import build_app
from app.service import AINewsService
from app.surface_service import STATE_FAILED, publication_slug
from app.surfaces.dzen import DzenPublisher
from tests import _frontend as fe
from tests.test_policy_level_p import (
    AGENT,
    AGENT_ALIAS,
    MEDIA,
    MEDIA_HOST,
    MEDIA_PAGE,
    _apply,
    _entry,
    _list_everybody,
    _named,
    footnote,
)
from tests.test_policy_marks import (
    POST_DATE,
    _client,
    _dzen_surface,
    _published_post,
    _rewrite_post,
    _rewrite_sources,
)

PERSON = "foreign_agents:fa7"
MEMORIAL = "foreign_agents:fa20"
MEMORIAL_NAME = "Межрегиональная организация «Мемориал»"
PASSWORD = "a-mentions-moderator-password"

NAMESAKE_RU = (
    "Открытая модель для агентов\n\n"
    "Компания выпустила открытую модель.\n\n"
    "Пётр Вымышленный, чемпион города по шахматам, сыграл с моделью вничью."
)
NAMESAKE_EN = (
    "An open model for agents\n\n"
    "The company released an open model.\n\n"
    "Petr Vymyshlenny, the city's chess champion, drew a game against the model."
)
PLAIN_RU = "Открытая модель для агентов\n\nКомпания выпустила открытую модель."


def _list_all(service) -> None:
    """The registers of `tests/test_policy_level_p.py`, and «Мемориал» among the foreign agents.

    A synchronisation rewrites its register whole, so the foreign agents are
    applied again with the new entry beside the old ones.
    """

    _list_everybody(service)
    _apply(
        service,
        "foreign_agents",
        _entry("fa7", (AGENT, AGENT_ALIAS), mark="foreign_agent", kind="person"),
        _entry("fa8", _named(MEDIA), MEDIA_HOST, MEDIA_PAGE, mark="foreign_agent", kind="resource"),
        _entry("fa20", _named(MEMORIAL_NAME), mark="foreign_agent"),
    )


@pytest.fixture()
def listed_db() -> Database:
    db = Database(":memory:")
    db.init_schema()
    _list_all(SimpleNamespace(db=db))
    return db


@pytest.fixture()
def registers(surface_service: AINewsService) -> AINewsService:
    _list_all(surface_service)
    surface_service.surfaces.settings = surface_service.settings.model_copy(update={"surface_auto_adapt": False})
    return surface_service


@pytest.fixture()
def desks(registers: AINewsService, sign_in, signed_client):
    """The administrator's client and a moderator's, on one service."""

    service = registers
    app = build_app(settings=service.settings, service=service)
    account_id = new_account_id()
    service.db.insert_account(
        account_id=account_id, login="editor.mentions", role=ROLE_MODERATOR,
        password_hash=hash_password(PASSWORD), email="editor.mentions@ainewsdesk.ru",
    )
    service.editorial_for(account_id).update_topic_plan(
        {
            "topics": [{"slug": "ai_tools", "label_ru": "Инструменты", "label_en": "Tools", "keywords": ["ai"]}],
            "schedule": {str(weekday): "ai_tools" for weekday in range(5)},
        },
        actor="moderator:editor.mentions",
    )
    moderator = TestClient(app)
    sign_in(moderator, "editor.mentions", PASSWORD)
    return SimpleNamespace(
        service=service,
        admin=signed_client(app, service),
        moderator=moderator,
        moderator_id=account_id,
    )


def _draft(service: AINewsService, sample_raw_items, body_ru: str, body_en: str, owner: str | None = None) -> str:
    draft = service.ingest_and_prepare(sample_raw_items, owner_account_id=owner)
    _rewrite_post(service, draft.draft_id, body_ru, body_en)
    return draft.draft_id


def _card(client: TestClient, draft_id: str, owner: str | None = None) -> dict:
    params = {"owner": owner} if owner else {}
    items = client.get("/api/moderation/pending", params=params).json()["items"]
    return next(item for item in items if item["draft_id"] == draft_id)


def _decide(client: TestClient, draft_id: str, decision: str, *, entry: str = PERSON, owner: str | None = None, kind: str = "post"):
    params = {"owner": owner} if owner else {}
    return client.post(f"/api/moderation/mentions/{kind}/{draft_id}", params=params, json={"entry": entry, "decision": decision})


def _state(service: AINewsService, draft_id: str) -> str:
    with service.db.lock:
        return str(service.db.conn.execute("SELECT state FROM post_drafts WHERE draft_id = ?", (draft_id,)).fetchone()["state"])


# --- the reading of a name ---------------------------------------------------------------------


def test_a_one_word_name_is_matched_by_the_forms_of_its_declension_alone(listed_db: Database) -> None:
    """Finding 1: «Мемориал» does not mark «мемориальный»; «Мемориала» is a doubtful match, not a footnote."""

    level = PostLevel(load_index(listed_db))

    for text in ("Открыли мемориальный комплекс.", "Мемориальная доска и мемориалы города."):
        assert level.footnotes([text], language="ru") == ()
        assert level.material([text]).pending == (), text
    for text in ("По данным «Мемориала», модель ошиблась.", "Мемориал опубликовал доклад."):
        assert level.footnotes([text], language="ru") == ()
        assert level.material([text]).pending == (MEMORIAL,), text
    # The register's name of several words is the organisation: footnoted at once.
    certain = "Доклад Межрегиональной организации «Мемориал» вышел вчера."
    assert level.footnotes([certain], language="ru") == (footnote(MEMORIAL_NAME, "foreign_agent"),)
    assert level.material([certain]).pending == ()


@pytest.mark.parametrize(
    "text",
    [
        "Пётр Вымышленный прокомментировал выпуск.",
        "Вымышленный Пётр Петрович прокомментировал выпуск.",
        "Пётр Петрович Вымышленный прокомментировал выпуск.",
        "Мы спросили Петра Петровича Вымышленного о модели.",
        "Petr Vymyshlenny commented on the release.",
    ],
)
def test_a_persons_name_is_a_doubtful_match_in_every_order(listed_db: Database, text: str) -> None:
    """Finding 2: a person is never footnoted on the name alone."""

    level = PostLevel(load_index(listed_db))

    assert level.footnotes([text], language="ru") == ()
    assert level.material([text]).pending == (PERSON,)


def _row(register: str, ref: str, kind: str, name: str, form: str = "register") -> IndexedName:
    return IndexedName(register, ref, kind, name, name_key(name), form, "foreign_agent")


def test_the_reading_of_a_name_in_its_pieces() -> None:
    """The declension of a one-word name by its ending, a person's orders, a word inside a certain name."""

    assert declensions("мемориал") == {"мемориал", "мемориала", "мемориалу", "мемориалом", "мемориале"}
    assert {"медузы", "медузе", "медузу", "медузой"} <= declensions("медуза")
    assert {"дождя", "дождю", "дождем"} <= declensions("дождь")
    assert {"борца", "борцом"} <= declensions("борец")
    assert declensions("bellingcat") == {"bellingcat"}
    assert person_forms("Вымышленный Пётр Петрович") == ("Пётр Вымышленный", "Пётр Петрович Вымышленный")
    assert person_forms("Smith John") == ("John Smith",)
    assert person_forms("Вымышленный") == ()

    index = MentionIndex(
        [
            _row("foreign_agents", "v1", "resource", "Вымышленные вести"),
            _row("undesirable", "x1", "organisation", "Вести"),
        ]
    )
    [certain] = index.mentions(["«Вымышленные вести» пишут."])
    assert (certain.label, certain.certain) == ("foreign_agents:v1", True)
    [doubtful] = index.mentions(["Вести с полей."])
    assert (doubtful.label, doubtful.certain) == ("undesirable:x1", False)


def test_an_excerpt_is_the_passage_around_the_match_and_never_longer_than_300() -> None:
    text = "Начало. " + "Модель играет. " * 60 + "Это сказал Пётр Вымышленный, чемпион города. " + "Ещё текст. " * 60
    index = MentionIndex([_row("foreign_agents", "fa7", "person", "Пётр Вымышленный", "alias")])
    [mention] = index.mentions([text])

    found, passage = excerpt(text, mention.segment, mention.start, mention.end)

    assert found == "Пётр Вымышленный"
    assert "Это сказал Пётр Вымышленный, чемпион города." in passage
    assert passage.startswith("…") and passage.endswith("…") and len(passage) <= EXCERPT_CHARS
    short = "Пётр Вымышленный приехал."
    [mention] = index.mentions([short])
    assert excerpt(short, mention.segment, mention.start, mention.end) == ("Пётр Вымышленный", short)


def test_a_decision_is_kept_in_the_metadata_and_a_dismissal_holds_for_its_sentences(listed_db: Database) -> None:
    level = PostLevel(load_index(listed_db))
    texts = ["Открытая модель.", "Пётр Вымышленный сыграл вничью."]
    metadata: dict[str, str] = {"topic": "ai"}
    write_decision(
        metadata,
        MentionDecision(PERSON, DISMISS, level.contexts(texts, PERSON), "admin:alexa", "2026-10-18T10:00:00"),
    )

    decisions = read_decisions(metadata)
    assert metadata["topic"] == "ai" and set(decisions) == {PERSON}
    assert level.material(texts, decisions=decisions).dismissed == {PERSON}
    # Another sentence edited: the decision holds; the person's sentence rewritten: it does not.
    assert level.material(["Модель открыта.", texts[1]], decisions=decisions).pending == ()
    assert level.material([texts[0], "Пётр Вымышленный, иноагент, сыграл."], decisions=decisions).pending == (PERSON,)
    # «Поставить пометку» holds whatever the sentence.
    write_decision(metadata, MentionDecision(PERSON, MARK, frozenset(), "admin:alexa", "2026-10-18T10:05:00"))
    marked = level.material([texts[0], "Пётр Вымышленный, иноагент, сыграл."], decisions=read_decisions(metadata))
    assert marked.pending == () and PERSON in marked.marked
    assert read_decisions({"policy_mentions_json": "not json"}) == {}


def test_level_m_flags_what_level_p_finds_and_nothing_else(listed_db: Database) -> None:
    """The names index of step 1.3b is read one way by level M and level P (`mentions.py`)."""

    from app.discovery.policy.material_level import MaterialGate

    gate = MaterialGate(load_index(listed_db))

    assert not gate.level_m(titles=("Мемориальный комплекс открыли после реставрации",)).label_needed
    assert gate.level_m(titles=("Новость",), text="Пётр Петрович Вымышленный прокомментировал выпуск.").label_needed
    assert gate.level_m(titles=("Мемориал опубликовал доклад",)).label_needed


# --- the desk: «Одобрить» waits, the moderator is told, the administrator decides -------------------


def test_a_namesake_is_not_footnoted_on_the_site_without_a_decision(registers: AINewsService, sample_raw_items) -> None:
    service = registers
    draft_id = _published_post(service, sample_raw_items)
    _rewrite_post(service, draft_id, NAMESAKE_RU, NAMESAKE_EN)

    post = _client(service).get("/api/public/posts/latest").json()["item"]

    assert (post["body_ru"], post["body_en"]) == (NAMESAKE_RU, NAMESAKE_EN)


@pytest.mark.parametrize("decision", ["mark", "dismiss"])
def test_approve_waits_for_the_administrators_decision_and_opens_after_it(desks, sample_raw_items, decision: str) -> None:
    service = desks.service
    draft_id = _draft(service, sample_raw_items, NAMESAKE_RU, NAMESAKE_EN, owner=desks.moderator_id)

    card = _card(desks.moderator, draft_id)
    refused = desks.moderator.post(f"/api/moderation/{draft_id}/approve", json={})

    # The moderator is told the material waits -- a count, never whom it names.
    assert card["level_p"] == {"approve_allowed": False, "excluded_sources": [], "mentions_pending": 1}
    assert "approve" not in card["allowed_actions"]
    assert (refused.status_code, refused.json()["code"]) == (409, "mentions_pending")
    assert _state(service, draft_id) == "awaiting_moderation"
    assert "Вымышленный Пётр Петрович" not in json.dumps(card, ensure_ascii=False)

    decided = _decide(desks.admin, draft_id, decision, owner=desks.moderator_id)

    assert decided.status_code == 200, decided.text
    assert decided.json()["item"]["pending"] == 0
    assert _card(desks.moderator, draft_id)["level_p"]["mentions_pending"] == 0
    assert desks.moderator.post(f"/api/moderation/{draft_id}/approve", json={}).status_code == 200
    assert _state(service, draft_id) == "approved"


def test_the_administrator_decides_on_their_own_desk(desks, sample_raw_items) -> None:
    service = desks.service
    draft_id = _draft(service, sample_raw_items, NAMESAKE_RU, NAMESAKE_EN)

    detail = desks.admin.get(f"/api/moderation/mentions/post/{draft_id}")
    decided = _decide(desks.admin, draft_id, "dismiss")

    assert detail.status_code == 200, detail.text
    [mention] = detail.json()["item"]["mentions"]
    assert (mention["entry"], mention["name"], mention["decision"], mention["pending"]) == (PERSON, AGENT, None, True)
    assert [(place["where"], place["found"]) for place in mention["places"]] == [
        ("text_ru", "Пётр Вымышленный"), ("text_en", "Petr Vymyshlenny"),
    ]
    assert decided.status_code == 200
    assert desks.admin.post(f"/api/moderation/{draft_id}/approve", json={}).status_code == 200


def test_a_digest_waits_for_the_decision_too(registers: AINewsService, sample_raw_items, signed_client) -> None:
    service = registers
    week_key = "2026-09-20"
    _published_post(service, sample_raw_items)
    assert service.build_weekly_digest(week_key, [POST_DATE])
    with service.db.lock:
        service.db.conn.execute(
            "UPDATE weekly_summaries SET body_ru = ?, body_en = ? WHERE digest_id = ?", (NAMESAKE_RU, NAMESAKE_EN, week_key)
        )
        service.db.conn.commit()
    client = signed_client(build_app(settings=service.settings, service=service), service)

    refused = client.post(f"/api/moderation/digests/{week_key}/approve", json={})
    decided = _decide(client, week_key, "mark", kind="digest")
    approved = client.post(f"/api/moderation/digests/{week_key}/approve", json={})

    assert (refused.status_code, refused.json().get("code")) == (409, "mentions_pending")
    assert decided.status_code == 200, decided.text
    assert approved.status_code == 200, approved.text


# --- a decision belongs to the material: every copy -----------------------------------------------


def test_a_decision_applies_to_every_copy_of_the_material(registers: AINewsService, sample_raw_items, max_surface: str, signed_client) -> None:
    service = registers
    draft_id = _published_post(service, sample_raw_items)
    _rewrite_post(service, draft_id, NAMESAKE_RU, NAMESAKE_EN)
    dzen = _dzen_surface(service)
    # The adapted MAX version names the person in words of its own.
    service.surfaces.save_override(
        surface_id=max_surface, entity_kind="post", entity_key=draft_id, title=None,
        body="Открытая модель\n\nС моделью сыграл Пётр Вымышленный.", image_url=None, adapted_by="max", actor="tester",
    )
    admin = signed_client(build_app(settings=service.settings, service=service), service)
    ru, en = footnote(AGENT, "foreign_agent"), footnote(AGENT, "foreign_agent", "en")

    def copies() -> dict[str, str]:
        client = _client(service)
        post = client.get("/api/public/posts/latest").json()["item"]
        account = service.surfaces.account(max_surface)
        return {
            "site_ru": post["body_ru"],
            "site_en": post["body_en"],
            "page": client.get(f"/news/{publication_slug(POST_DATE, draft_id)}").text,
            "dzen": DzenPublisher(secrets={}, config={}).render(
                service.surfaces.build_payload(service.surfaces.account(dzen), "post", draft_id)
            ).text,
            "max": "\n".join(service.surfaces.build_payload(account, "post", draft_id).policy_marks),
        }

    assert not any(ru in text or html.escape(ru) in text for text in copies().values())

    assert _decide(admin, draft_id, "mark").status_code == 200
    marked = copies()
    assert marked["site_ru"] == f"{NAMESAKE_RU}\n\n{ru}"
    assert marked["site_en"] == f"{NAMESAKE_EN}\n\n{en}"
    assert html.escape(ru) in marked["page"]
    assert html.escape(ru) in marked["dzen"]
    assert marked["max"] == ru

    assert _decide(admin, draft_id, "dismiss").status_code == 200
    dismissed = copies()
    assert (dismissed["site_ru"], dismissed["site_en"], dismissed["max"]) == (NAMESAKE_RU, NAMESAKE_EN, "")
    assert html.escape(ru) not in dismissed["page"] and html.escape(ru) not in dismissed["dzen"]


def test_an_edit_takes_neither_a_footnote_off_nor_a_dismissal_further(registers: AINewsService, sample_raw_items, signed_client) -> None:
    """POL-10 for a decided match: «поставить пометку» holds while the material
    names the entry; «без пометки» holds for the sentence it was decided on."""

    service = registers
    admin = signed_client(build_app(settings=service.settings, service=service), service)
    marked = _published_post(service, sample_raw_items)
    _rewrite_post(service, marked, NAMESAKE_RU, NAMESAKE_EN)
    assert _decide(admin, marked, "mark").status_code == 200
    # The sentence that names the person rewritten: the footnote stays while the material names them.
    service.edit_draft(
        draft_id=marked, request_id="mentions-edit-1", actor="moderator",
        body_ru=NAMESAKE_RU.replace("сыграл с моделью вничью", "обыграл модель"),
        body_en=NAMESAKE_EN.replace("drew a game against the model", "beat the model"),
    )
    published = _client(service).get("/api/public/posts/latest").json()["item"]
    assert published["body_ru"].endswith(footnote(AGENT, "foreign_agent"))
    assert published["body_en"].endswith(footnote(AGENT, "foreign_agent", "en"))

    dismissed = _draft(service, sample_raw_items, NAMESAKE_RU, NAMESAKE_EN)
    assert _decide(admin, dismissed, "dismiss").status_code == 200
    assert _card(admin, dismissed)["level_p"]["mentions_pending"] == 0
    # Another sentence edited: the decision stands.
    service.edit_draft(
        draft_id=dismissed, request_id="mentions-edit-2", actor="moderator",
        body_ru=NAMESAKE_RU.replace("Компания выпустила открытую модель.", "Компания выпустила модель."), body_en=NAMESAKE_EN,
    )
    assert _card(admin, dismissed)["level_p"]["mentions_pending"] == 0
    # The sentence that names the person rewritten: the administrator is asked again.
    service.edit_draft(
        draft_id=dismissed, request_id="mentions-edit-3", actor="moderator",
        body_ru=NAMESAKE_RU.replace("чемпион города по шахматам", "иностранный агент"), body_en=NAMESAKE_EN,
    )
    assert _card(admin, dismissed)["level_p"]["mentions_pending"] == 1
    with pytest.raises(ValueError, match="mention"):
        service.moderate(dismissed, request_id="mentions-approve-2", action="approve", actor="moderator")


# --- who reaches what --------------------------------------------------------------------------


def test_a_foreign_material_is_not_found_and_a_moderator_never_decides(desks, sample_raw_items) -> None:
    service = desks.service
    theirs = _draft(service, sample_raw_items, NAMESAKE_RU, NAMESAKE_EN, owner=desks.moderator_id)
    mine = _draft(service, sample_raw_items, NAMESAKE_RU, NAMESAKE_EN)

    # The administrator's own desk does not hold a moderator's material: `?owner=` names it.
    not_found = _decide(desks.admin, theirs, "dismiss")
    unknown = _decide(desks.admin, "no-such-draft", "dismiss")
    read = desks.admin.get(f"/api/moderation/mentions/post/{theirs}")
    # A moderator decides nothing, their own material included.
    own = _decide(desks.moderator, theirs, "dismiss")
    other = _decide(desks.moderator, mine, "dismiss", owner=desks.moderator_id)
    queue = desks.moderator.get("/api/admin/discovery/mentions")

    assert (not_found.status_code, not_found.json()["code"]) == (404, "not_found")
    assert (unknown.status_code, unknown.json()["code"]) == (404, "not_found")
    assert (read.status_code, read.json()["code"]) == (404, "not_found")
    assert (own.status_code, other.status_code, queue.status_code) == (403, 403, 403)
    assert _state(service, theirs) == "awaiting_moderation"
    assert _decide(desks.admin, theirs, "nonsense", owner=desks.moderator_id).status_code == 422
    assert (_decide(desks.admin, theirs, "dismiss", entry="undesirable:u1", owner=desks.moderator_id).json()["code"]) == "not_found"


def test_the_queue_names_the_entry_the_material_and_its_owner_with_an_excerpt(desks, sample_raw_items) -> None:
    service = desks.service
    long_ru = NAMESAKE_RU + "\n\n" + "Модель хорошо играет в эндшпиле. " * 40
    theirs = _draft(service, sample_raw_items, long_ru, NAMESAKE_EN, owner=desks.moderator_id)

    queue = desks.admin.get("/api/admin/discovery/mentions")

    assert queue.status_code == 200, queue.text
    [item] = [item for item in queue.json()["items"] if item["key"] == theirs]
    assert (item["kind"], item["owner"]["login"], item["pending"]) == ("post", "editor.mentions", 1)
    [mention] = item["mentions"]
    assert (mention["entry"], mention["register"], mention["kind"], mention["name"], mention["decision"], mention["pending"]) == (
        PERSON, "foreign_agents", "foreign_agent", AGENT, None, True,
    )
    places = {place["where"]: place for place in mention["places"]}
    assert set(places) == {"text_ru", "text_en"}
    assert places["text_ru"]["found"] == "Пётр Вымышленный"
    assert "Пётр Вымышленный, чемпион города по шахматам" in places["text_ru"]["excerpt"]
    assert len(places["text_ru"]["excerpt"]) <= 300
    assert places["text_en"]["found"] == "Petr Vymyshlenny"

    assert _decide(desks.admin, theirs, "dismiss", owner=desks.moderator_id).status_code == 200
    assert not [item for item in desks.admin.get("/api/admin/discovery/mentions").json()["items"] if item["key"] == theirs]


def test_each_decision_is_an_event_of_the_security_journal(desks, sample_raw_items) -> None:
    service = desks.service
    theirs = _draft(service, sample_raw_items, NAMESAKE_RU, NAMESAKE_EN, owner=desks.moderator_id)

    _decide(desks.admin, theirs, "mark", owner=desks.moderator_id)
    _decide(desks.admin, theirs, "dismiss", owner=desks.moderator_id)

    rows = service.db.conn.execute(
        "SELECT * FROM security_events WHERE event_type = 'policy_mention_decided' ORDER BY id"
    ).fetchall()
    payloads = [json.loads(row["payload_json"]) for row in rows]
    assert [(payload["material"], payload["key"], payload["entry"], payload["decision"]) for payload in payloads] == [
        ("post", theirs, PERSON, "mark"), ("post", theirs, PERSON, "dismiss"),
    ]
    assert {row["target_account_id"] for row in rows} == {desks.moderator_id}
    assert {row["account_id"] for row in rows} == {service.admin_account_id}


# --- before a channel ----------------------------------------------------------------------------


def test_a_message_whose_mention_nobody_decided_is_not_sent(registers: AINewsService, max_surface: str, approved_draft, monkeypatch) -> None:
    """The adapted version names someone the material's own text does not: the message stays home."""

    service = registers
    sent: list[str] = []
    monkeypatch.setattr(
        "app.surfaces.max.post_json",
        lambda url, payload, **kwargs: sent.append(str(payload.get("text") or "")) or {"message": {"body": {"mid": "m-1"}}},
    )
    _rewrite_post(service, approved_draft.draft_id, PLAIN_RU, "An open model for agents")
    service.surfaces.save_override(
        surface_id=max_surface, entity_kind="post", entity_key=approved_draft.draft_id, title=None,
        body="Открытая модель\n\nЕё уже попробовал Пётр Вымышленный.", image_url=None, adapted_by="max", actor="tester",
    )

    result = service.surfaces.publish_now(
        surface_id=max_surface, entity_kind="post", entity_key=approved_draft.draft_id, actor="moderator",
    )

    assert sent == []
    assert result["state"] == STATE_FAILED
    assert result["last_error"].startswith("уровень P: упоминание")


# --- the owner's decision 5, as built ---------------------------------------------------------------


def test_a_published_material_whose_source_was_listed_later_is_listed_for_the_administrator(
    registers: AINewsService, sample_raw_items, signed_client
) -> None:
    service = registers
    draft_id = _published_post(service, sample_raw_items)
    _rewrite_sources(service, draft_id, [{"title": "Вести о модели", "url": "https://news.vesti.example.invalid/1"}])
    client = signed_client(build_app(settings=service.settings, service=service), service)

    queue = client.get("/api/admin/discovery/mentions").json()

    [item] = queue["excluded"]
    assert (item["kind"], item["key"], item["state"]) == ("post", draft_id, "published")
    assert item["sources"] == [{"url": "https://news.vesti.example.invalid/1", "register": "foreign_agents"}]
    # Not taken down by itself: the site still shows it.
    assert _client(service).get("/api/public/posts/latest").json()["item"]["draft_id"] == draft_id


# --- the codes of the refusals ---------------------------------------------------------------------


def test_the_refusals_of_level_p_have_codes_and_texts_of_their_own(desks, sample_raw_items) -> None:
    """`source_excluded` is the catalogue's code (step 2.8): level P's refusal had borrowed it, and the
    dictionary held two texts under one key -- the console showed the catalogue's."""

    service = desks.service
    draft_id = _draft(service, sample_raw_items, PLAIN_RU, "An open model", owner=desks.moderator_id)
    _rewrite_sources(service, draft_id, [{"title": "Вести", "url": "https://vesti.example.invalid/2"}])

    refused = desks.moderator.post(f"/api/moderation/{draft_id}/approve", json={})

    assert (refused.status_code, refused.json()["code"]) == (409, "material_source_excluded")
    dictionary = fe.i18n()
    for code in ("material_source_excluded", "mentions_pending"):
        assert dictionary.count(f'"error.{code}"') == 2, code
    keys = Counter(line.split('"')[1] for line in dictionary.splitlines() if line.strip().startswith('"') and '":' in line)
    assert [key for key, count in keys.items() if count > 2] == []
