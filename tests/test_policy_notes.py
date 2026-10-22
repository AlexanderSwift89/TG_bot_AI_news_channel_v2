"""A copy's footnote follows its own text, and a moderator can correct it.

Owner's remark of 2026-10-22 (OR-14 in `docs/platform/00-registry.md`,
decision 21 in `openspec/specs/product-decisions.md`): the post of 2026-10-22
reached the site with the footnote on Meta, although its text never named
Meta -- the headline of one of its sources did -- and the footnote stood in
no field of the edit form, so nobody could correct it. Two rules follow
(`policy-notes-editable-v1`):

- a copy carries a footnote when its own text names the organisation; the
  headline or the address of a source does not count;
- every line a copy shows can be corrected: the edit form shows the
  footnotes of each edition, and what the moderator saves -- reworded,
  removed, added -- is what the copies carry, until «Вернуть автоматическую»
  hands them back to the service.

A channel's message is a text of its own: it carries the moderator's version
when it names what the article names, the service's footnote when it names
somebody else, and nothing when it names nobody. `build_payload` lives in
`app/surface_service.py`, which changes only after a test (`CLAUDE.md`): the
message tests here were written before it.
"""

from __future__ import annotations

import html
from time import time_ns
from xml.sax.saxutils import escape as xml_escape

import pytest

from app.moderation_api import build_app
from app.service import AINewsService
from app.surface_service import publication_slug
from app.surfaces.dzen import DzenPublisher
from tests.test_policy_marks import (
    LGBT_DIGEST_EN,
    LGBT_DIGEST_RU,
    LGBT_RU,
    META_EN,
    META_POST_EN,
    META_POST_RU,
    META_RU,
    PLAIN_POST_EN,
    PLAIN_POST_RU,
    POST_DATE,
    WEEK_KEY,
    _client,
    _dzen_surface,
    _max,
    _payload,
    _published_digest,
    _published_post,
    _rewrite_digest,
    _rewrite_post,
    _showcase_item,
    _telegram,
    local_publisher,  # noqa: F401 -- fixtures of the showcase test below
    moderator_id,  # noqa: F401
    their_max,  # noqa: F401
)

# The moderator's own wording of the footnote on Meta.
REWORDED = "Meta (Facebook, Instagram) — деятельность запрещена в России как экстремистская"


@pytest.fixture(autouse=True)
def _no_auto_adaptation(request) -> None:
    """The messages here are built from texts the tests set themselves; an
    adaptation queued on the worker thread would race them
    (`tests/test_policy_marks.py` says why)."""

    if "surface_service" not in request.fixturenames:
        return
    service = request.getfixturevalue("surface_service")
    service.surfaces.settings = service.settings.model_copy(update={"surface_auto_adapt": False})


def _signed(service: AINewsService, signed_client):
    return signed_client(build_app(settings=service.settings, service=service), service)


def _edit(client, draft_id: str, **fields) -> dict:
    response = client.post(
        f"/api/moderation/{draft_id}/edit", json={"request_id": f"notes-{time_ns()}", **fields}
    )
    assert response.status_code == 200, response.text
    return response.json()


def _desk_item(client, draft_id: str) -> dict:
    listing = client.get("/api/moderation/pending")
    assert listing.status_code == 200, listing.text
    return next(item for item in listing.json()["items"] if item["draft_id"] == draft_id)


# --- the rule ---------------------------------------------------------------------------


def test_a_footnote_is_one_line_and_the_form_bounds_them() -> None:
    from app.policy_marks import MAX_POLICY_NOTES_CHARS, clean_policy_notes, notes_lines

    assert clean_policy_notes(None) is None
    assert clean_policy_notes("  \r\n \n") == ""
    assert clean_policy_notes(f"  {META_RU}  \r\n\r\n  Своя сноска\n") == f"{META_RU}\nСвоя сноска"
    assert notes_lines(f"{META_RU}\n\nСвоя сноска\n") == (META_RU, "Своя сноска")
    assert MAX_POLICY_NOTES_CHARS == 600
    with pytest.raises(ValueError, match="at most 600 characters"):
        clean_policy_notes("я" * 601)


def test_an_article_copy_carries_the_moderators_version_or_else_the_services() -> None:
    from app.policy_marks import edition_marks

    assert edition_marks(META_POST_RU, language="ru", metadata={}) == (META_RU,)
    assert edition_marks(PLAIN_POST_RU, language="ru", metadata={}) == ()
    assert edition_marks(
        META_POST_RU, language="ru", metadata={"moderator_policy_notes_ru": REWORDED}
    ) == (REWORDED,)
    # Removed: the copy carries no footnote at all.
    assert edition_marks(META_POST_RU, language="ru", metadata={"moderator_policy_notes_ru": ""}) == ()
    # Added to a text that names nobody: it is the moderator's line to show.
    assert edition_marks(
        PLAIN_POST_RU, language="ru", metadata={"moderator_policy_notes_ru": "Своя сноска"}
    ) == ("Своя сноска",)
    # Each edition has its own: the Russian version leaves the English one alone.
    assert edition_marks(META_POST_EN, language="en", metadata={"moderator_policy_notes_ru": ""}) == (META_EN,)
    # A line the text already carries word for word is not repeated.
    assert edition_marks(
        f"{META_POST_RU}\n\n{REWORDED}", language="ru", metadata={"moderator_policy_notes_ru": REWORDED}
    ) == ()


def test_a_channels_copy_follows_its_own_text() -> None:
    from app.policy_marks import copy_marks

    reworded = {"moderator_policy_notes_ru": REWORDED}
    message = "Meta открыла Llama 5\n\n🧠 Модель для агентов."
    # The message names what the article names: the moderator's version.
    assert copy_marks(message, language="ru", metadata=reworded, article=META_POST_RU) == (REWORDED,)
    assert copy_marks(message, language="ru", metadata={"moderator_policy_notes_ru": ""}, article=META_POST_RU) == ()
    # It names nobody: nothing, whatever the moderator wrote for the article.
    assert copy_marks(PLAIN_POST_RU, language="ru", metadata=reworded, article=META_POST_RU) == ()
    # It names somebody the article does not: the service's footnote, since
    # the moderator's version was written for another text.
    assert copy_marks("ЛГБТ-активисты и Meta", language="ru", metadata=reworded, article=META_POST_RU) == (
        META_RU, LGBT_RU,
    )
    # No version saved: the service's footnote of the message's own text.
    assert copy_marks("Instagram открыл редактор", language="ru", metadata={}, article=PLAIN_POST_RU) == (META_RU,)


def test_the_console_reads_each_editions_footnotes_and_what_they_lack() -> None:
    from app.policy_marks import policy_notes_view

    automatic = policy_notes_view(META_POST_RU, META_POST_EN, {})
    assert automatic == {
        "ru": {"text": META_RU, "automatic": META_RU, "manual": False, "missing": []},
        "en": {"text": META_EN, "automatic": META_EN, "manual": False, "missing": []},
    }
    removed = policy_notes_view(META_POST_RU, META_POST_EN, {"moderator_policy_notes_ru": ""})
    assert removed["ru"] == {"text": "", "automatic": META_RU, "manual": True, "missing": [META_RU]}
    assert removed["en"]["manual"] is False
    # A version that still names Meta lacks nothing, whatever its words.
    reworded = policy_notes_view(META_POST_RU, None, {"moderator_policy_notes_ru": REWORDED})
    assert reworded["ru"] == {"text": REWORDED, "automatic": META_RU, "manual": True, "missing": []}
    assert reworded["en"] == {"text": "", "automatic": "", "manual": False, "missing": []}


# --- the edit form, over HTTP ---------------------------------------------------------------


def test_a_moderator_rewords_the_footnote_and_every_copy_of_the_article_carries_it(
    surface_service: AINewsService, sample_raw_items, signed_client
) -> None:
    draft_id = _published_post(surface_service, sample_raw_items)
    _rewrite_post(surface_service, draft_id, META_POST_RU, META_POST_EN)
    client = _signed(surface_service, signed_client)
    assert _desk_item(client, draft_id)["policy_notes"]["ru"] == {
        "text": META_RU, "automatic": META_RU, "manual": False, "missing": [],
    }

    result = _edit(client, draft_id, policy_notes_ru=f"  {REWORDED}\n\n")

    assert result["ok"] is True
    assert result["body_changed"] is False
    assert result["policy_notes_changed"] is True
    assert "the footnotes were updated" in result["message"]
    assert result["policy_notes"]["ru"]["text"] == REWORDED
    stored = surface_service.db.conn.execute(
        "SELECT body_ru, metadata_json FROM post_drafts WHERE draft_id = ?", (draft_id,)
    ).fetchone()
    # The text stays the moderator's article: the footnote is not written into it.
    assert stored["body_ru"] == META_POST_RU
    assert '"moderator_policy_notes_ru": "' + REWORDED + '"' in stored["metadata_json"]
    assert _desk_item(client, draft_id)["policy_notes"]["ru"] == {
        "text": REWORDED, "automatic": META_RU, "manual": True, "missing": [],
    }

    public = _client(surface_service)
    post = public.get("/api/public/posts/latest").json()["item"]
    assert post["body_ru"] == f"{META_POST_RU}\n\n{REWORDED}"
    # The English edition still carries the service's own.
    assert post["body_en"] == f"{META_POST_EN}\n\n{META_EN}"
    week = public.get(f"/api/public/weeks/{WEEK_KEY}").json()["posts"][0]
    assert week["body_ru"] == f"{META_POST_RU}\n\n{REWORDED}"
    page = public.get(f"/news/{publication_slug(POST_DATE, draft_id)}").text
    assert f"<p><i>{html.escape(REWORDED)}</i></p>" in page
    assert html.escape(META_RU) not in page


def test_a_moderator_removes_the_footnote_and_the_console_says_what_the_text_still_names(
    surface_service: AINewsService, sample_raw_items, signed_client
) -> None:
    draft_id = _published_post(surface_service, sample_raw_items)
    _rewrite_post(surface_service, draft_id, META_POST_RU, META_POST_EN)
    client = _signed(surface_service, signed_client)

    _edit(client, draft_id, policy_notes_ru="", policy_notes_en="")

    post = _client(surface_service).get("/api/public/posts/latest").json()["item"]
    assert (post["body_ru"], post["body_en"]) == (META_POST_RU, META_POST_EN)
    notes = _desk_item(client, draft_id)["policy_notes"]
    assert notes["ru"] == {"text": "", "automatic": META_RU, "manual": True, "missing": [META_RU]}
    assert notes["en"] == {"text": "", "automatic": META_EN, "manual": True, "missing": [META_EN]}


def test_back_to_automatic_hands_the_footnotes_to_the_service_again(
    surface_service: AINewsService, sample_raw_items, signed_client
) -> None:
    draft_id = _published_post(surface_service, sample_raw_items)
    _rewrite_post(surface_service, draft_id, META_POST_RU, META_POST_EN)
    client = _signed(surface_service, signed_client)
    _edit(client, draft_id, policy_notes_ru="")

    result = _edit(client, draft_id, policy_notes_ru_auto=True)

    assert result["policy_notes_changed"] is True
    assert result["policy_notes"]["ru"] == {
        "text": META_RU, "automatic": META_RU, "manual": False, "missing": [],
    }
    assert "moderator_policy_notes_ru" not in surface_service.db.conn.execute(
        "SELECT metadata_json FROM post_drafts WHERE draft_id = ?", (draft_id,)
    ).fetchone()["metadata_json"]
    post = _client(surface_service).get("/api/public/posts/latest").json()["item"]
    assert post["body_ru"] == f"{META_POST_RU}\n\n{META_RU}"


def test_saving_the_services_own_wording_keeps_the_footnote_automatic(
    surface_service: AINewsService, sample_raw_items, signed_client
) -> None:
    """The form sends the field as it stands; the service's wording, sent
    back unchanged, is no decision of the moderator's and must keep
    following the text."""

    draft_id = _published_post(surface_service, sample_raw_items)
    _rewrite_post(surface_service, draft_id, META_POST_RU, META_POST_EN)
    client = _signed(surface_service, signed_client)

    result = _edit(client, draft_id, policy_notes_ru=META_RU)

    assert result["policy_notes_changed"] is False
    assert result["policy_notes"]["ru"]["manual"] is False


def test_an_untouched_footnote_follows_the_text_it_closes(
    surface_service: AINewsService, sample_raw_items, signed_client
) -> None:
    """The moderator types Meta into a text that named nobody: the footnote
    the service words appears with it, without touching its field."""

    draft_id = _published_post(surface_service, sample_raw_items)
    _rewrite_post(surface_service, draft_id, PLAIN_POST_RU, PLAIN_POST_EN)
    client = _signed(surface_service, signed_client)
    assert _desk_item(client, draft_id)["policy_notes"]["ru"] == {
        "text": "", "automatic": "", "manual": False, "missing": [],
    }

    result = _edit(client, draft_id, body_ru=META_POST_RU, body_en=META_POST_EN)

    assert result["policy_notes_changed"] is False
    assert result["policy_notes"]["ru"]["text"] == META_RU
    post = _client(surface_service).get("/api/public/posts/latest").json()["item"]
    assert post["body_ru"] == f"{META_POST_RU}\n\n{META_RU}"


def test_a_footnote_added_to_a_text_that_names_nobody_is_shown(
    surface_service: AINewsService, sample_raw_items, signed_client
) -> None:
    draft_id = _published_post(surface_service, sample_raw_items)
    _rewrite_post(surface_service, draft_id, PLAIN_POST_RU, PLAIN_POST_EN)
    client = _signed(surface_service, signed_client)

    _edit(client, draft_id, policy_notes_ru="Своя сноска редакции")

    post = _client(surface_service).get("/api/public/posts/latest").json()["item"]
    assert post["body_ru"] == f"{PLAIN_POST_RU}\n\nСвоя сноска редакции"
    assert post["body_en"] == PLAIN_POST_EN


def test_an_oversized_footnote_is_refused_before_anything_is_saved(
    surface_service: AINewsService, sample_raw_items, signed_client
) -> None:
    draft_id = _published_post(surface_service, sample_raw_items)
    client = _signed(surface_service, signed_client)

    response = client.post(
        f"/api/moderation/{draft_id}/edit",
        json={"request_id": "notes-oversized", "policy_notes_ru": "я" * 601},
    )

    assert response.status_code == 422
    assert "moderator_policy_notes_ru" not in surface_service.db.conn.execute(
        "SELECT metadata_json FROM post_drafts WHERE draft_id = ?", (draft_id,)
    ).fetchone()["metadata_json"]


def test_a_digest_carries_the_moderators_footnote_too(
    surface_service: AINewsService, sample_raw_items, signed_client
) -> None:
    week_key = _published_digest(surface_service, sample_raw_items)
    _rewrite_digest(surface_service, week_key, LGBT_DIGEST_RU, LGBT_DIGEST_EN)
    client = _signed(surface_service, signed_client)

    response = client.post(
        f"/api/moderation/digests/{week_key}/edit",
        json={"request_id": "digest-notes", "policy_notes_ru": "Сноска редакции о движении ЛГБТ"},
    )

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["policy_notes_changed"] is True
    assert data["item"]["policy_notes"]["ru"]["text"] == "Сноска редакции о движении ЛГБТ"
    assert data["item"]["policy_notes"]["ru"]["missing"] == []
    digest = _client(surface_service).get(f"/api/public/digest/{week_key}").json()["item"]
    assert digest["body_ru"] == f"{LGBT_DIGEST_RU}\n\nСноска редакции о движении ЛГБТ"
    page = _client(surface_service).get(f"/digest/{week_key}").text
    assert "<p><i>Сноска редакции о движении ЛГБТ</i></p>" in page


# --- the channel showcase, Dzen and the messages ------------------------------------------


def test_dzen_carries_the_moderators_version_of_an_article_that_names_meta(
    surface_service: AINewsService, approved_draft, signed_client
) -> None:
    dzen = _dzen_surface(surface_service)
    _rewrite_post(surface_service, approved_draft.draft_id, META_POST_RU, META_POST_EN)
    _edit(_signed(surface_service, signed_client), approved_draft.draft_id, policy_notes_ru=REWORDED)

    item = DzenPublisher(secrets={}, config={}).render(
        _payload(surface_service, dzen, "post", approved_draft.draft_id)
    ).text

    assert f"<p><i>{xml_escape(REWORDED)}</i></p>" in item
    assert xml_escape(META_RU) not in item


def test_max_and_telegram_carry_the_moderators_version_when_the_message_names_meta(
    surface_service: AINewsService, telegram_surface: str, max_surface: str, approved_draft, signed_client
) -> None:
    _rewrite_post(surface_service, approved_draft.draft_id, META_POST_RU, META_POST_EN)
    _edit(_signed(surface_service, signed_client), approved_draft.draft_id, policy_notes_ru=REWORDED)

    for surface_id, publisher in ((telegram_surface, _telegram()), (max_surface, _max())):
        text = publisher.render(_payload(surface_service, surface_id, "post", approved_draft.draft_id)).text
        assert f"<i>{html.escape(REWORDED)}</i>" in text
        assert META_RU not in text


def test_a_message_that_names_nobody_carries_no_footnote_whatever_the_article_has(
    surface_service: AINewsService, telegram_surface: str, max_surface: str, approved_draft, signed_client
) -> None:
    _rewrite_post(surface_service, approved_draft.draft_id, META_POST_RU, META_POST_EN)
    _edit(_signed(surface_service, signed_client), approved_draft.draft_id, policy_notes_ru=REWORDED)
    surface_service.surfaces.save_override(
        surface_id=telegram_surface, entity_kind="post", entity_key=approved_draft.draft_id,
        title=None,
        body="Открытые модели догоняют закрытые\n\n🧠 Новая модель для агентов.\n\n🧪 Веса открыты.",
        image_url=None, adapted_by="telegram", actor="tester",
    )

    for surface_id, publisher in ((telegram_surface, _telegram()), (max_surface, _max())):
        text = publisher.render(_payload(surface_service, surface_id, "post", approved_draft.draft_id)).text
        assert REWORDED not in text
        assert META_RU not in text


def test_a_removed_footnote_stays_removed_in_a_message_that_names_meta(
    surface_service: AINewsService, max_surface: str, approved_draft, signed_client
) -> None:
    _rewrite_post(surface_service, approved_draft.draft_id, META_POST_RU, META_POST_EN)
    _edit(_signed(surface_service, signed_client), approved_draft.draft_id, policy_notes_ru="")

    text = _max().render(_payload(surface_service, max_surface, "post", approved_draft.draft_id)).text

    assert META_RU not in text
    assert "<i>Meta" not in text


def test_the_channel_showcase_carries_the_moderators_version(
    surface_service: AINewsService, sample_raw_items, moderator_id: str, their_max: str, local_publisher  # noqa: F811
) -> None:
    """The showcase reads the draft's own `metadata_json` (`app/channel_showcase.py`)."""

    item = _showcase_item(
        surface_service, sample_raw_items, moderator_id, their_max, META_POST_RU, META_POST_EN
    )
    assert item["body_ru"] == f"{META_POST_RU}\n\n{META_RU}"
    with surface_service.db.lock:
        surface_service.db.conn.execute(
            "UPDATE post_drafts SET metadata_json = json_set(COALESCE(metadata_json, '{}'), "
            "'$.moderator_policy_notes_ru', ?)",
            (REWORDED,),
        )
        surface_service.db.conn.commit()
    token = str(surface_service.db.showcase_for_surface(their_max)["token"])

    [shown] = _client(surface_service).get(f"/api/public/showcases/{token}").json()["items"]

    assert shown["body_ru"] == f"{META_POST_RU}\n\n{REWORDED}"
