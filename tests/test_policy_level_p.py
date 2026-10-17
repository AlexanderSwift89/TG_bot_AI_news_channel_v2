"""Level P of the topic policy: every post, v1 and v2, before «Одобрить» and before a channel.

Steps DS-4.4a-b of `docs/discovery/stage2/plan.md`, invariant I-D10: a mark
cannot be taken off; «Одобрить» stays blocked while a rule of level P is
broken; level P is checked for the posts of v1 too before a message goes to a
channel; it is the condition of any `live`, the administrator's included
(decision R-D27 -- the route of the mode is tested in
`tests/test_discovery_routes.py`). `docs/discovery/07-topic-policy.md` §6 and
§7.3 give the two rules level P checks:

- «МП-1» by the *current* index of the registers (POL-07): a post that names an
  organisation of a register gets the footnote of its kind -- an extremist
  organisation, one liquidated as extremist, a terrorist one, a foreign agent,
  an undesirable organisation -- in every public copy, the English edition and
  an adapted messenger version included, in the shape step DS-0.11b gave the
  footnotes of Meta and of the LGBT movement: a paragraph after the text, and
  in a message a service line outside the editor's 700 characters. The wording
  waits for the lawyer (Ju-3): these are the drafts of `07` §6. A person and a
  one-word name are doubtful matches the administrator decides on
  (`tests/test_policy_mentions.py`, the review of DS-4.4b): the foreign agent
  footnoted here at once is an outlet.
- «МП-2» by `source_links`: a source on an address a register excludes -- a
  foreign agent's site or page, an undesirable organisation's, a material of
  the federal list, the administrator's lists -- blocks «Одобрить» on the
  server, and a message of such a material is not sent.

Level P does not ask where a post came from: v1 and v2 are one table and one
desk, and a post of v2 is a draft that carries its run (`discovery_run_id`,
step 3.7) -- the tests that matter for both run for both.

The registers here are synthetic: invented names synchronised into each
test's own database by `app.discovery.policy.registers.apply_snapshot`. No
name of a real register entry is in this file but Meta and the LGBT movement,
whose footnotes step DS-0.11b already carries.

Most of these were written before the code (DS-4.4a, strict xfail until
DS-4.4b, which lifted it): the footnotes of a message are decided in
`app/surface_service.py` and printed by `app/surfaces/*`, which change only
after a test (`CLAUDE.md`). Three passed before level P and keep passing
after it: a post that names nobody of the index reaches every copy unchanged;
Meta and the LGBT movement keep their one footnote of DS-0.11b when a register
lists them too; a page on a platform that no register names does not block a
post. The snapshot of level P itself (`app/discovery/policy/post_level.py`) is
tested at the end, with the code.
"""

from __future__ import annotations

import html
import json
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from xml.sax.saxutils import escape as xml_escape

import pytest

from app.db import Database
from app.discovery import registries as reg
from app.discovery.policy import registers as register_store
from app.discovery.policy.catalogue import CATALOGUE
from app.discovery.policy.index import load_index
from app.discovery.policy.post_level import DISPATCH_SOURCE_EXCLUDED, ExcludedSource, PostLevel, PostLevelCache
from app.moderation_api import build_app
from app.service import AINewsService
from app.surface_service import STATE_FAILED, STATE_PUBLISHED, publication_slug
from app.surfaces import max as max_module
from app.surfaces.base import MAX_SPEC, MESSENGER_BODY_LIMIT, SurfacePayload
from app.surfaces.dzen import DzenPublisher
from app.surfaces.max import MaxPublisher
from app.surfaces.telegram import TelegramPublisher
from tests.test_policy_marks import (  # noqa: F401 -- local_publisher, moderator_id, their_max are fixtures
    LGBT_EN,
    LGBT_RU,
    META_EN,
    META_RU,
    PLAIN_POST_EN,
    PLAIN_POST_RU,
    POST_DATE,
    WEEK_KEY,
    _client,
    _dzen_surface,
    _published_digest,
    _published_post,
    _rewrite_digest,
    _rewrite_post,
    _rewrite_sources,
    _showcase_item,
    local_publisher,
    moderator_id,
    their_max,
)

MOMENT = datetime(2026, 10, 12, 3, 0)

# The synthetic entries, one of each kind of footnote (`07` §6). A name as a
# register writes it; the registers also give its quoted form, the one a
# news text uses, and a person's «Имя Фамилия» (`app/discovery/registries.py`).
UNION = "Межрегиональное объединение «Вымышленный союз»"
BROTHERHOOD = "Местная организация «Вымышленное братство»"
FRONT = "Движение «Вымышленный фронт»"
INITIATIVE = "Международная организация «Вымышленная инициатива»"
AGENT = "Вымышленный Пётр Петрович"
AGENT_ALIAS = "Пётр Вымышленный"
MEDIA = "Издание «Вымышленные вести»"
MEDIA_HOST = "vesti.example.invalid"
MEDIA_PAGE = "t.me/vymyshlennye_vesti"
NETWORK = "Межрегиональная общественная организация «Вымышленная ЛГБТ-сеть»"

# The drafts of `07` §6, by kind: Russian, and the English equivalent `07`
# names («designated a foreign agent in Russia», «banned in Russia as
# extremist»). A footnote is the name as the register writes it, a dash and
# the status -- the shape of the footnotes of step DS-0.11b.
STATUS = {
    "extremist": (
        "организация признана экстремистской, её деятельность в России запрещена",
        "banned in Russia as extremist",
    ),
    "liquidated": (
        "организация ликвидирована по решению суда как экстремистская",
        "liquidated by a Russian court as extremist",
    ),
    "terrorist": (
        "организация признана террористической, её деятельность в России запрещена",
        "banned in Russia as terrorist",
    ),
    "foreign_agent": (
        "внесён(а) Минюстом в реестр иностранных агентов",
        "designated a foreign agent in Russia",
    ),
    "undesirable": (
        "деятельность организации признана нежелательной в России",
        "declared undesirable in Russia",
    ),
}
KINDS = tuple(STATUS)

# Whom a post names for each kind, in Russian and in the English edition --
# declined, by the quoted form, and transliterated.
NAMED = {
    "extremist": (
        UNION,
        "Эксперты «Вымышленного союза» обсудили новую модель.",
        "Experts of the Vymyshlenny Soyuz discussed the new model.",
    ),
    "liquidated": (
        BROTHERHOOD,
        "Архив «Вымышленного братства» оцифровали с помощью ИИ.",
        "The archive of the Vymyshlennoye Bratstvo was digitised with AI.",
    ),
    "terrorist": (
        FRONT,
        "Модель научили распознавать пропаганду «Вымышленного фронта».",
        "The model learned to spot the propaganda of the Vymyshlenny Front.",
    ),
    "foreign_agent": (
        MEDIA,
        "«Вымышленные вести» прокомментировали выпуск модели.",
        "The Vymyshlennye Vesti commented on the release.",
    ),
    "undesirable": (
        INITIATIVE,
        "«Вымышленная инициатива» опубликовала доклад об ИИ.",
        "The Vymyshlennaya Initsiativa published a report on AI.",
    ),
}


def footnote(name: str, kind: str, language: str = "ru") -> str:
    ru, en = STATUS[kind]
    return f"{name} — {ru if language == 'ru' else en}"


def _post(sentence_ru: str, sentence_en: str) -> tuple[str, str]:
    return (
        "Открытая модель для агентов\n\nКомпания выпустила открытую модель.\n\nЧто это значит:\n\n" + sentence_ru,
        "An open model for agents\n\nThe company released an open model.\n\nWhat this means:\n\n" + sentence_en,
    )


# --- the synthetic registers -------------------------------------------------------------------


def _entry(ref: str, names: tuple[str, ...], *addresses: str, mark: str, kind: str = "organisation") -> reg.RegisterEntry:
    return reg.RegisterEntry(
        entry_ref=ref,
        entity_kind=kind,
        names=names,
        addresses=tuple(reg.to_address(address) for address in addresses),
        mark_kind=mark,
    )


def _named(name: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys((name, *reg.quoted(name))))


def _apply(service: AINewsService, register: str, *entries: reg.RegisterEntry, at: datetime = MOMENT) -> None:
    snapshot = reg.RegisterSnapshot(register, f"https://source.example/{register}", tuple(entries), len(entries), "0" * 64)
    result = register_store.apply_snapshot(service.db, snapshot, started_at=at, finished_at=at + timedelta(seconds=2))
    assert result.succeeded, result


def _list_everybody(service: AINewsService, at: datetime = MOMENT) -> None:
    _apply(
        service,
        "extremist_orgs",
        _entry("1", _named(UNION), mark="extremist"),
        _entry("2", _named(BROTHERHOOD), mark="liquidated"),
        at=at,
    )
    _apply(service, "terrorist_orgs", _entry("1", _named(FRONT), mark="terrorist"), at=at)
    _apply(service, "undesirable", _entry("u1", _named(INITIATIVE), mark="undesirable"), at=at)
    _apply(
        service,
        "foreign_agents",
        _entry("fa7", (AGENT, AGENT_ALIAS), mark="foreign_agent", kind="person"),
        _entry("fa8", _named(MEDIA), MEDIA_HOST, MEDIA_PAGE, mark="foreign_agent", kind="resource"),
        at=at,
    )


@pytest.fixture()
def registers(surface_service: AINewsService) -> AINewsService:
    _list_everybody(surface_service)
    return surface_service


@pytest.fixture(autouse=True)
def _no_auto_adaptation(request) -> None:
    """The messages here are built from texts the tests set themselves; the
    automatic adaptation of a new draft would race them on its worker thread
    (`tests/test_policy_marks.py` explains the race)."""

    if "surface_service" not in request.fixturenames:
        return
    service = request.getfixturevalue("surface_service")
    service.surfaces.settings = service.settings.model_copy(update={"surface_auto_adapt": False})


@pytest.fixture()
def max_sent(monkeypatch) -> list[str]:
    """The texts that would have reached the MAX Bot API."""

    sent: list[str] = []

    def fake_post_json(url, payload, **kwargs):
        sent.append(str(payload.get("text") or ""))
        return {"message": {"body": {"mid": f"mid-{len(sent)}"}}}

    monkeypatch.setattr("app.surfaces.max.post_json", fake_post_json)
    return sent


# --- helpers -----------------------------------------------------------------------------------


def _payload(service: AINewsService, surface_id: str, kind: str, key: str) -> SurfacePayload:
    return service.surfaces.build_payload(service.surfaces.account(surface_id), kind, key)


def _telegram() -> TelegramPublisher:
    return TelegramPublisher(secrets={"bot_token": "1:AA"}, config={"chat_id": "@channel"})


def _max() -> MaxPublisher:
    return MaxPublisher(secrets={"bot_token": "tok"}, config={"chat_id": "-70123456789012"})


def _as_v2(service: AINewsService, draft_id: str) -> None:
    """A draft written from a pool of v2 carries its run (step 3.7)."""

    with service.db.lock:
        row = service.db.conn.execute("SELECT metadata_json FROM post_drafts WHERE draft_id = ?", (draft_id,)).fetchone()
        metadata = json.loads(row["metadata_json"] or "{}")
        metadata["discovery_run_id"] = "6f1c2a9e-3b7d-4e55-9a0b-1c2d3e4f5a6b"
        service.db.conn.execute(
            "UPDATE post_drafts SET metadata_json = ? WHERE draft_id = ?",
            (json.dumps(metadata, ensure_ascii=False), draft_id),
        )
        service.db.conn.commit()


def _state(service: AINewsService, draft_id: str) -> str:
    with service.db.lock:
        return str(service.db.conn.execute("SELECT state FROM post_drafts WHERE draft_id = ?", (draft_id,)).fetchone()["state"])


def _stored(service: AINewsService, draft_id: str) -> tuple[str, str, str]:
    with service.db.lock:
        row = service.db.conn.execute(
            "SELECT p.body_ru, p.body_en, d.body_ru AS draft_ru FROM published_posts p "
            "JOIN post_drafts d ON d.draft_id = p.draft_id WHERE p.draft_id = ?",
            (draft_id,),
        ).fetchone()
    return row["body_ru"], row["body_en"], row["draft_ru"]


def _site_copies(service: AINewsService) -> list[dict]:
    client = _client(service)
    [post_id] = [row["id"] for row in service.db.conn.execute("SELECT id FROM published_posts").fetchall()]
    return [
        client.get("/api/public/posts/latest").json()["item"],
        client.get(f"/api/public/posts/{post_id}").json()["item"],
        client.get(f"/api/public/weeks/{WEEK_KEY}").json()["posts"][0],
        client.get("/feed").json()["items"][0],
    ]


def _excluded_source() -> list[dict[str, str]]:
    return [
        {"title": "Новая модель для агентов", "url": "https://example.com/news/agents"},
        {"title": "Вести о модели", "url": f"https://news.{MEDIA_HOST}/2026/10/12/model"},
    ]


# --- the wording -------------------------------------------------------------------------------


def test_the_wording_of_each_kind_is_data_of_the_marks_module_under_a_new_version() -> None:
    """The footnotes by kind live beside those of Meta and the LGBT movement,
    in `app/policy_marks.py`, and move its version: the lawyer's answer to
    Ju-3 changes them there and nowhere else."""

    from app import policy_marks

    assert policy_marks.POLICY_MARKS_VERSION == 3
    for kind in KINDS:
        for language in ("ru", "en"):
            assert policy_marks.register_mark(UNION, kind, language=language) == footnote(UNION, kind, language)
    with pytest.raises(ValueError, match="kind"):
        policy_marks.register_mark(UNION, "unknown", language="ru")


# --- МП-1: the site, its English edition, the pages, Dzen, the showcase -------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_the_site_marks_a_name_of_the_registers_by_its_kind_in_both_editions(
    registers: AINewsService, sample_raw_items, kind: str
) -> None:
    service = registers
    draft_id = _published_post(service, sample_raw_items)
    name, sentence_ru, sentence_en = NAMED[kind]
    body_ru, body_en = _post(sentence_ru, sentence_en)
    _rewrite_post(service, draft_id, body_ru, body_en)

    for post in _site_copies(service):
        assert post["body_ru"] == f"{body_ru}\n\n{footnote(name, kind)}"
        assert post["body_en"] == f"{body_en}\n\n{footnote(name, kind, 'en')}"
    # Put in at output, never stored: the editor's text is what it was.
    assert _stored(service, draft_id) == (body_ru, body_en, body_ru)


def test_a_source_headline_naming_a_name_of_the_registers_marks_the_card(
    registers: AINewsService, sample_raw_items
) -> None:
    """`07` §6 (3): the headline of a source in the list names the organisation."""

    service = registers
    draft_id = _published_post(service, sample_raw_items)
    _rewrite_post(service, draft_id, PLAIN_POST_RU, PLAIN_POST_EN)
    _rewrite_sources(service, draft_id, [{"title": "«Вымышленные вести» взяли интервью", "url": "https://example.com/i"}])

    post = _client(service).get("/api/public/posts/latest").json()["item"]

    assert post["body_ru"] == f"{PLAIN_POST_RU}\n\n{footnote(MEDIA, 'foreign_agent')}"
    assert post["body_en"] == f"{PLAIN_POST_EN}\n\n{footnote(MEDIA, 'foreign_agent', 'en')}"


def test_one_footnote_per_entry_in_the_order_the_text_names_them(registers: AINewsService, sample_raw_items) -> None:
    """Two forms of one entry are one footnote; two entries are two, as the reader meets them."""

    service = registers
    draft_id = _published_post(service, sample_raw_items)
    body_ru = (
        "Открытая модель для агентов\n\n«Вымышленная инициатива» опубликовала доклад.\n\n"
        "Его прокомментировали «Вымышленные вести», а потом Издание «Вымышленные вести» ещё раз."
    )
    _rewrite_post(service, draft_id, body_ru, PLAIN_POST_EN)

    post = _client(service).get("/api/public/posts/latest").json()["item"]

    assert post["body_ru"] == (
        f"{body_ru}\n\n{footnote(INITIATIVE, 'undesirable')}\n\n{footnote(MEDIA, 'foreign_agent')}"
    )


def test_the_site_marks_a_digest_in_both_editions(registers: AINewsService, sample_raw_items) -> None:
    service = registers
    week_key = _published_digest(service, sample_raw_items)
    name, sentence_ru, sentence_en = NAMED["terrorist"]
    body_ru, body_en = _post(sentence_ru, sentence_en)
    _rewrite_digest(service, week_key, body_ru, body_en)
    client = _client(service)

    for digest in (
        client.get("/api/public/digest/latest").json()["item"],
        client.get(f"/api/public/digest/{week_key}").json()["item"],
        client.get(f"/api/public/weeks/{week_key}").json()["digest"],
    ):
        assert digest["body_ru"] == f"{body_ru}\n\n{footnote(name, 'terrorist')}"
        assert digest["body_en"] == f"{body_en}\n\n{footnote(name, 'terrorist', 'en')}"


def test_the_material_and_digest_pages_carry_the_footnote_after_the_text(
    registers: AINewsService, sample_raw_items
) -> None:
    service = registers
    week_key = _published_digest(service, sample_raw_items)
    [draft_id] = [row["draft_id"] for row in service.db.conn.execute("SELECT draft_id FROM published_posts").fetchall()]
    post_ru, post_en = _post(NAMED["undesirable"][1], NAMED["undesirable"][2])
    digest_ru, digest_en = _post(NAMED["liquidated"][1], NAMED["liquidated"][2])
    _rewrite_post(service, draft_id, post_ru, post_en)
    _rewrite_digest(service, week_key, digest_ru, digest_en)
    client = _client(service)

    for path, mark in (
        (f"/news/{publication_slug(POST_DATE, draft_id)}", footnote(INITIATIVE, "undesirable")),
        (f"/digest/{week_key}", footnote(BROTHERHOOD, "liquidated")),
    ):
        page = client.get(path).text
        paragraph = f"<p><i>{html.escape(mark)}</i></p>"
        assert paragraph in page, path
        assert page.index("Что это значит") < page.index(paragraph) < page.index("<h2>Источники</h2>"), path


def test_the_dzen_item_carries_the_footnote_after_the_text(registers: AINewsService, approved_draft) -> None:
    service = registers
    dzen = _dzen_surface(service)
    body_ru, body_en = _post(NAMED["extremist"][1], NAMED["extremist"][2])
    _rewrite_post(service, approved_draft.draft_id, body_ru, body_en)

    item = DzenPublisher(secrets={}, config={}).render(_payload(service, dzen, "post", approved_draft.draft_id)).text

    content = item[item.index("<content:encoded>"):]
    paragraph = f"<p><i>{xml_escape(footnote(UNION, 'extremist'))}</i></p>"
    assert paragraph in content
    assert content.index(paragraph) < content.index("<h2>Источники</h2>")


def test_the_channel_showcase_marks_a_post_of_a_moderator(
    registers: AINewsService, sample_raw_items, moderator_id: str, their_max: str, local_publisher  # noqa: F811 -- the fixtures imported above
) -> None:
    body_ru, body_en = _post(NAMED["foreign_agent"][1], NAMED["foreign_agent"][2])

    item = _showcase_item(registers, sample_raw_items, moderator_id, their_max, body_ru, body_en)

    assert item["body_ru"] == f"{body_ru}\n\n{footnote(MEDIA, 'foreign_agent')}"


# --- МП-1: the messages in MAX and Telegram ------------------------------------------------------


def test_max_and_telegram_carry_the_footnotes_after_the_text_as_service_lines(
    registers: AINewsService, telegram_surface: str, max_surface: str, approved_draft
) -> None:
    service = registers
    body_ru = "Открытая модель для агентов\n\n" + NAMED["extremist"][1] + "\n\n" + NAMED["foreign_agent"][1]
    _rewrite_post(service, approved_draft.draft_id, body_ru, PLAIN_POST_EN)

    for surface_id, publisher in ((telegram_surface, _telegram()), (max_surface, _max())):
        payload = _payload(service, surface_id, "post", approved_draft.draft_id)
        rendered = publisher.render(payload)
        text = rendered.text
        lines = [f"<i>{html.escape(footnote(UNION, 'extremist'))}</i>", f"<i>{html.escape(footnote(MEDIA, 'foreign_agent'))}</i>"]
        assert "\n".join(lines) in text
        # After the theses, before the reading link; outside the editor's 700.
        assert text.index("Вымышленные вести» прокомментировали") < text.index(lines[0]) < text.index("<a href=")
        assert rendered.visible_length == publisher.render(replace(payload, policy_marks=())).visible_length


def test_an_adapted_max_version_at_its_full_budget_keeps_every_footnote_inside_4000(
    registers: AINewsService, max_surface: str, approved_draft
) -> None:
    """Five kinds named in a version of exactly 700 characters: every footnote
    is a service line, and the message stays inside the 4000 of MAX."""

    service = registers
    head = "Пять организаций в одной новости\n\n" + "\n\n".join(NAMED[kind][1] for kind in KINDS) + "\n\n"
    body = head + "x" * (MESSENGER_BODY_LIMIT - len(head))
    service.surfaces.save_override(
        surface_id=max_surface, entity_kind="post", entity_key=approved_draft.draft_id,
        title=None, body=body, image_url=None, adapted_by="max", actor="tester",
    )

    rendered = _max().render(_payload(service, max_surface, "post", approved_draft.draft_id))

    for kind in KINDS:
        assert f"<i>{html.escape(footnote(NAMED[kind][0], kind))}</i>" in rendered.text, kind
    assert (rendered.visible_length, rendered.limit) == (MESSENGER_BODY_LIMIT, MESSENGER_BODY_LIMIT)
    assert not rendered.over_budget
    assert max_module.visible_length(rendered.text) <= MAX_SPEC.body_limit


# --- МП-1: the current index (POL-07), and a mark nobody edits away --------------------------------


def test_a_name_listed_after_publication_is_marked_when_shown_and_unmarked_when_it_leaves(
    surface_service: AINewsService, sample_raw_items
) -> None:
    """The site and the showcase read the registers as they are now (POL-07):
    a post published before the entry came gets its footnote the next time it
    is shown, and loses it once the entry leaves the register."""

    service = surface_service
    draft_id = _published_post(service, sample_raw_items)
    body_ru, body_en = _post(NAMED["extremist"][1], NAMED["extremist"][2])
    _rewrite_post(service, draft_id, body_ru, body_en)
    client = _client(service)
    assert client.get("/api/public/posts/latest").json()["item"]["body_ru"] == body_ru

    _list_everybody(service)
    listed = client.get("/api/public/posts/latest").json()["item"]
    _apply(service, "extremist_orgs", _entry("2", _named(BROTHERHOOD), mark="liquidated"), at=MOMENT + timedelta(days=1))
    left = client.get("/api/public/posts/latest").json()["item"]

    assert listed["body_ru"] == f"{body_ru}\n\n{footnote(UNION, 'extremist')}"
    assert left["body_ru"] == body_ru
    assert _stored(service, draft_id) == (body_ru, body_en, body_ru)


def test_an_edit_of_the_text_cannot_take_the_footnote_off(registers: AINewsService, sample_raw_items) -> None:
    """POL-10: the footnote is not in the text a moderator edits. Typed in by
    hand it is not doubled; deleted from the text, it comes back from the code."""

    service = registers
    draft = service.ingest_and_prepare(
        [replace(item, published_at=datetime.fromisoformat(f"{POST_DATE}T12:00:00")) for item in sample_raw_items],
        scheduled_post_date=POST_DATE,
    )
    body_ru, body_en = _post(NAMED["extremist"][1], NAMED["extremist"][2])
    mark = footnote(UNION, "extremist")
    service.edit_draft(draft_id=draft.draft_id, request_id="level-p-edit-1", actor="moderator",
                       body_ru=f"{body_ru}\n\n{mark}", body_en=body_en)
    service.moderate(draft.draft_id, request_id="level-p-approve", action="approve", actor="moderator")
    assert service.publish_if_approved(draft.draft_id, POST_DATE) == "published"
    client = _client(service)
    assert client.get("/api/public/posts/latest").json()["item"]["body_ru"] == f"{body_ru}\n\n{mark}"

    service.edit_draft(draft_id=draft.draft_id, request_id="level-p-edit-2", actor="moderator",
                       body_ru=body_ru, body_en=body_en)

    assert client.get("/api/public/posts/latest").json()["item"]["body_ru"] == f"{body_ru}\n\n{mark}"
    assert _stored(service, draft.draft_id)[2] == body_ru


def test_a_name_of_two_registers_is_marked_by_each_and_the_lgbt_footnote_stays(
    surface_service: AINewsService, sample_raw_items
) -> None:
    """A foreign agent whose name holds «ЛГБТ» gets its own footnote beside the
    movement's: an entry is the hand list's only in the hand list's register."""

    service = surface_service
    _apply(service, "foreign_agents", _entry("fa9", _named(NETWORK), mark="foreign_agent"))
    draft_id = _published_post(service, sample_raw_items)
    body_ru = "Открытая модель для агентов\n\nДоклад выпустила «Вымышленная ЛГБТ-сеть»."
    _rewrite_post(service, draft_id, body_ru, PLAIN_POST_EN)

    post = _client(service).get("/api/public/posts/latest").json()["item"]

    assert post["body_ru"] == f"{body_ru}\n\n{LGBT_RU}\n\n{footnote(NETWORK, 'foreign_agent')}"


# --- МП-2: «Одобрить» is blocked on the server ---------------------------------------------------


@pytest.mark.parametrize("origin", ["v1", "v2"])
@pytest.mark.parametrize(
    "url",
    [f"https://news.{MEDIA_HOST}/2026/10/12/model", f"https://{MEDIA_PAGE}/412"],
    ids=["a domain and its subdomain", "a page on a platform"],
)
def test_approve_is_refused_on_the_server_while_a_source_is_on_an_excluded_address(
    registers: AINewsService, sample_raw_items, signed_client, origin: str, url: str
) -> None:
    service = registers
    draft = service.ingest_and_prepare(sample_raw_items)
    if origin == "v2":
        _as_v2(service, draft.draft_id)
    _rewrite_sources(service, draft.draft_id, [{"title": "Новая модель", "url": "https://example.com/a"}, {"title": "Вести", "url": url}])
    client = signed_client(build_app(settings=service.settings, service=service), service)

    card = next(item for item in client.get("/api/moderation/pending").json()["items"] if item["draft_id"] == draft.draft_id)
    response = client.post(f"/api/moderation/{draft.draft_id}/approve", json={})

    # The button goes out by itself, the reason is on the card, the server refuses.
    assert "approve" not in card["allowed_actions"]
    assert card["level_p"] == {
        "approve_allowed": False,
        "excluded_sources": [{"url": url, "register": "foreign_agents"}],
        "mentions_pending": 0,
    }
    assert (response.status_code, response.json()["code"]) == (409, "material_source_excluded")
    assert _state(service, draft.draft_id) == "awaiting_moderation"
    with pytest.raises(ValueError, match="level P"):
        service.moderate(draft.draft_id, request_id="level-p-direct", action="approve", actor="moderator")
    assert _state(service, draft.draft_id) == "awaiting_moderation"


def test_approve_passes_once_the_source_is_admissible_and_the_card_says_so(
    registers: AINewsService, sample_raw_items, signed_client
) -> None:
    service = registers
    draft = service.ingest_and_prepare(sample_raw_items)
    client = signed_client(build_app(settings=service.settings, service=service), service)

    card = next(item for item in client.get("/api/moderation/pending").json()["items"] if item["draft_id"] == draft.draft_id)

    assert card["level_p"] == {"approve_allowed": True, "excluded_sources": [], "mentions_pending": 0}
    assert "approve" in card["allowed_actions"]
    assert client.post(f"/api/moderation/{draft.draft_id}/approve", json={}).status_code == 200


def test_a_digest_with_a_source_on_an_excluded_address_is_not_approved(
    registers: AINewsService, sample_raw_items, signed_client
) -> None:
    service = registers
    _published_post(service, sample_raw_items)
    assert service.build_weekly_digest(WEEK_KEY, [POST_DATE])
    with service.db.lock:
        service.db.conn.execute(
            "UPDATE weekly_summaries SET source_links_json = ? WHERE digest_id = ?",
            (json.dumps(_excluded_source(), ensure_ascii=False), WEEK_KEY),
        )
        service.db.conn.commit()
    client = signed_client(build_app(settings=service.settings, service=service), service)

    response = client.post(f"/api/moderation/digests/{WEEK_KEY}/approve", json={})

    assert (response.status_code, response.json().get("code")) == (409, "material_source_excluded"), response.text
    with service.db.lock:
        state = service.db.conn.execute("SELECT state FROM weekly_summaries WHERE digest_id = ?", (WEEK_KEY,)).fetchone()["state"]
    assert state == "awaiting_moderation"


# --- the final check before a channel: `_prepare_dispatch` -------------------------------------


def test_a_message_whose_source_became_excluded_after_approval_is_not_sent(
    surface_service: AINewsService, max_surface: str, approved_draft, max_sent: list[str]
) -> None:
    """The register lists the source after «Одобрить»: the message stays home."""

    service = surface_service
    # A text inside the editor's 700, so nothing but level P could hold it back.
    _rewrite_post(service, approved_draft.draft_id, PLAIN_POST_RU, PLAIN_POST_EN)
    _rewrite_sources(service, approved_draft.draft_id, _excluded_source())
    _list_everybody(service)

    result = service.surfaces.publish_now(
        surface_id=max_surface, entity_kind="post", entity_key=approved_draft.draft_id, actor="moderator",
    )

    assert max_sent == []
    assert result["state"] == STATE_FAILED
    assert result["last_error"].startswith("уровень P")


@pytest.mark.parametrize(
    ("sentence", "mark"),
    [
        (NAMED["extremist"][1], footnote(UNION, "extremist")),
        ("Meta открыла веса новой модели.", META_RU),
    ],
    ids=["a name of the index", "a name of the hand list"],
)
def test_a_message_that_lost_its_footnote_on_the_way_is_not_sent(
    registers: AINewsService, max_surface: str, approved_draft, max_sent: list[str], monkeypatch,
    sentence: str, mark: str,
) -> None:
    """The payload is checked again where it becomes a message, for a post of
    v1 as for one of v2: a payload without a footnote its text calls for is
    refused, whatever dropped it."""

    service = registers
    _rewrite_post(service, approved_draft.draft_id, "Открытая модель для агентов\n\n" + sentence, PLAIN_POST_EN)
    build = service.surfaces.build_payload
    monkeypatch.setattr(
        service.surfaces, "build_payload", lambda *args, **kwargs: replace(build(*args, **kwargs), policy_marks=())
    )
    assert mark in build(service.surfaces.account(max_surface), "post", approved_draft.draft_id).policy_marks

    result = service.surfaces.publish_now(
        surface_id=max_surface, entity_kind="post", entity_key=approved_draft.draft_id, actor="moderator",
    )

    assert max_sent == []
    assert result["state"] == STATE_FAILED
    assert result["last_error"].startswith("уровень P")


# --- not expectations: what level P must leave as it is -------------------------------------------


def test_a_post_that_names_nobody_of_the_index_reaches_every_copy_unchanged(
    registers: AINewsService, sample_raw_items, max_surface: str, max_sent: list[str]
) -> None:
    service = registers
    draft_id = _published_post(service, sample_raw_items)
    _rewrite_post(service, draft_id, PLAIN_POST_RU, PLAIN_POST_EN)

    for post in _site_copies(service):
        assert (post["body_ru"], post["body_en"]) == (PLAIN_POST_RU, PLAIN_POST_EN)
    result = service.surfaces.publish_now(surface_id=max_surface, entity_kind="post", entity_key=draft_id, actor="moderator")

    assert result["state"] == STATE_PUBLISHED
    [text] = max_sent
    assert text.startswith("<b>OpenAI обновила агентов</b>\n\n")
    assert "<i>" not in text.split("<a href=")[0]


def test_meta_and_the_lgbt_movement_keep_their_one_footnote_when_a_register_lists_them(
    surface_service: AINewsService, sample_raw_items
) -> None:
    """The footnotes of step DS-0.11b stay as they are, and are not doubled by
    the register's own entries of the same organisations."""

    service = surface_service
    _apply(
        service,
        "extremist_orgs",
        _entry("96", ("Meta Platforms Inc.",), mark="extremist"),
        _entry("107", ("Международное общественное движение ЛГБТ",), mark="extremist"),
    )
    draft_id = _published_post(service, sample_raw_items)
    body_ru = (
        "Meta Platforms Inc. открыла веса модели\n\n"
        "Международное общественное движение ЛГБТ упомянули в докладе о предвзятости моделей."
    )
    body_en = "Meta Platforms Inc. opened the weights\n\nThe international LGBT public movement is named in a bias report."
    _rewrite_post(service, draft_id, body_ru, body_en)

    post = _client(service).get("/api/public/posts/latest").json()["item"]

    assert post["body_ru"] == f"{body_ru}\n\n{META_RU}\n\n{LGBT_RU}"
    assert post["body_en"] == f"{body_en}\n\n{META_EN}\n\n{LGBT_EN}"


def test_a_page_on_a_platform_no_register_names_does_not_block_a_post(
    registers: AINewsService, sample_raw_items
) -> None:
    """Level P blocks a source a register excludes («МП-2», `07` §7.3). A social
    network as such (`07` §7.4) is level S's rule for the sources of v2, which
    never opens one; a post of v1 that cites one is approved as before."""

    service = registers
    draft = service.ingest_and_prepare(sample_raw_items)
    _rewrite_sources(service, draft.draft_id, [{"title": "Канал", "url": "https://t.me/some_other_channel/7"}])

    assert service.moderate(draft.draft_id, request_id="level-p-platform", action="approve", actor="moderator") == "approved"


# --- level P as a pure function of one snapshot (step DS-4.4b) -----------------------------------


@pytest.fixture()
def listed_db() -> Database:
    """The synthetic registers in a database of their own, for the snapshot alone."""

    db = Database(":memory:")
    db.init_schema()
    _list_everybody(SimpleNamespace(db=db))
    return db


def test_the_snapshot_footnotes_the_entries_and_excludes_the_sources_by_the_index(listed_db: Database) -> None:
    level = PostLevel(load_index(listed_db))

    # Six entries of five kinds; the forms of one entry -- the register's,
    # the quoted -- make one footnote. A person's are doubtful matches: one
    # footnote once the administrator marked the person in the material.
    assert level.marked_entries == 6
    assert level.footnotes(["«Вымышленные вести» и Издание «Вымышленные вести»"], language="ru") == (
        footnote(MEDIA, "foreign_agent"),
    )
    person = ["Пётр Вымышленный и Вымышленный Пётр Петрович"]
    assert level.footnotes(person, language="ru") == ()
    assert level.material(person).pending == ("foreign_agents:fa7",)
    assert level.footnotes(person, language="ru", marked={"foreign_agents:fa7"}) == (footnote(AGENT, "foreign_agent"),)
    assert level.footnotes([None, "", "Ничего из реестров"], language="en") == ()
    # The order the copy names them in: the headline before the text.
    assert level.footnotes(["«Вымышленный фронт»", "«Вымышленный союз»"], language="en") == (
        footnote(FRONT, "terrorist", "en"),
        footnote(UNION, "extremist", "en"),
    )
    # «МП-2»: a register's domain, its subdomain, its page on a platform -- as
    # dicts, as bare addresses or as the stored JSON; a bare platform is not one.
    links = [
        {"title": "a", "url": f"https://{MEDIA_HOST}/x"},
        f"https://www.{MEDIA_HOST}/y",
        {"title": "c", "url": f"https://{MEDIA_PAGE}/1"},
        {"title": "d", "url": "https://t.me/another_channel/2"},
        {"title": "e", "url": "https://example.com/z"},
        {"title": "f"},
    ]
    expected = (
        ExcludedSource(f"https://{MEDIA_HOST}/x", "foreign_agents"),
        ExcludedSource(f"https://www.{MEDIA_HOST}/y", "foreign_agents"),
        ExcludedSource(f"https://{MEDIA_PAGE}/1", "foreign_agents"),
    )
    assert level.excluded_sources(links) == expected
    assert level.excluded_sources(json.dumps(links)) == expected
    assert level.excluded_sources("not json") == ()
    with pytest.raises(ValueError, match="^level P: a source of the material"):
        level.ensure_approvable(links)
    level.ensure_approvable(links[3:])


def test_every_kind_a_register_gives_has_its_wording() -> None:
    """An entry whose kind had no wording would never be footnoted: the kinds
    of the catalogue's registers and of the synchronisation's sources, the
    liquidated organisations among them, are the kinds of `REGISTER_MARKS`."""

    from app.policy_marks import REGISTER_MARK_KINDS

    given = {register.mark_kind for register in CATALOGUE.registers if register.mark_kind}
    given |= {source.mark_kind for source in reg.SOURCES if source.mark_kind}
    given.add("liquidated")
    assert given == set(REGISTER_MARK_KINDS)


def test_the_snapshot_is_built_again_only_when_the_registers_move(listed_db: Database) -> None:
    cache = PostLevelCache(listed_db)

    first = cache.current()
    assert cache.current() is first
    register_store.record_failure(
        listed_db, "undesirable", started_at=MOMENT, finished_at=MOMENT, code="fetch_failed", source_url=None
    )
    second = cache.current()

    assert second is not first
    assert cache.current() is second


def test_a_message_refused_by_level_p_is_not_retried_and_says_why(
    registers: AINewsService, max_surface: str, approved_draft, max_sent: list[str]
) -> None:
    service = registers
    _rewrite_post(service, approved_draft.draft_id, PLAIN_POST_RU, PLAIN_POST_EN)
    _rewrite_sources(service, approved_draft.draft_id, _excluded_source())

    service.surfaces.publish_now(
        surface_id=max_surface, entity_kind="post", entity_key=approved_draft.draft_id, actor="moderator",
    )

    with service.db.lock:
        row = service.db.conn.execute(
            "SELECT state, last_error, next_attempt_at FROM surface_publications WHERE surface_id = ?", (max_surface,)
        ).fetchone()
    assert (row["state"], row["last_error"], row["next_attempt_at"]) == (STATE_FAILED, DISPATCH_SOURCE_EXCLUDED, None)
    assert max_sent == []
