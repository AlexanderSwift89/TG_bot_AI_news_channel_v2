"""Switching a post back to a cover it already has.

`post_image_links` keeps every cover a post was given, so the one a regeneration
replaced never actually went away -- but until now there was no way back to it.
A moderator who preferred the previous cover could only regenerate again and hope
the provider produced something as good, paying for a call whose whole purpose was
to undo the last one. Choosing from the stored list is a pointer move instead.
"""

from __future__ import annotations

import base64
import json

import pytest
from fastapi.testclient import TestClient

from app.moderation_api import build_app
from app.service import IMAGE_OWNER_DRAFT, AINewsService


def stub_cover(service: AINewsService, monkeypatch, marker: bytes, prompt: str) -> None:
    """A distinguishable cover from a named prompt, without a provider."""

    def fake_generate_image(post_text, topic, *, guidance=None, prompt_override=None):
        service.generator.last_image_prompt = prompt_override or prompt
        service.generator.last_image_prompt_source = "moderator" if prompt_override else "llm"
        service.generator.last_image_provider = "yandexart"
        return f"data:image/png;base64,{base64.b64encode(marker).decode('ascii')}"

    monkeypatch.setattr(service.generator, "generate_image", fake_generate_image)


def draft_with_three_covers(service: AINewsService, sample_raw_items, monkeypatch):
    """A draft carrying its generated cover plus two regenerated ones."""

    draft = service.ingest_and_prepare(sample_raw_items)
    stub_cover(service, monkeypatch, b"second", "prompt two")
    service.regenerate_draft_image(
        draft_id=draft.draft_id, request_id="pick-r1", actor="moderator"
    )
    stub_cover(service, monkeypatch, b"third", "prompt three")
    service.regenerate_draft_image(
        draft_id=draft.draft_id, request_id="pick-r2", actor="moderator"
    )
    return draft


def metadata_of(service: AINewsService, draft_id: str) -> dict[str, str]:
    row = service.db.conn.execute(
        "SELECT metadata_json FROM post_drafts WHERE draft_id = ?", (draft_id,)
    ).fetchone()
    return json.loads(row["metadata_json"] or "{}")


def test_the_history_says_which_cover_the_post_is_wearing(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    draft = draft_with_three_covers(service, sample_raw_items, monkeypatch)

    history = service.cover_history(IMAGE_OWNER_DRAFT, draft.draft_id)

    assert len(history) == 3
    assert [entry["is_current"] for entry in history] == [True, False, False]
    assert history[0]["image_url"] == service.current_cover_url(
        IMAGE_OWNER_DRAFT, draft.draft_id
    )


def test_a_moderator_switches_back_to_an_earlier_cover(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    draft = draft_with_three_covers(service, sample_raw_items, monkeypatch)
    history = service.cover_history(IMAGE_OWNER_DRAFT, draft.draft_id)
    oldest = history[-1]

    result = service.select_draft_cover(
        draft_id=draft.draft_id,
        image_id=int(oldest["image_id"]),
        request_id="pick-1",
        actor="moderator",
    )

    assert result["image_url"] == oldest["image_url"]
    assert service.current_cover_url(IMAGE_OWNER_DRAFT, draft.draft_id) == oldest["image_url"]
    # Nothing was thrown away: the switch is reversible in the same click.
    after = service.cover_history(IMAGE_OWNER_DRAFT, draft.draft_id)
    assert len(after) == 3
    assert [entry["is_current"] for entry in after] == [False, False, True]


def test_switching_costs_no_provider_call(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    """The point of the feature: getting an old cover back used to mean paying
    for a generation whose only purpose was to undo the last one."""

    draft = draft_with_three_covers(service, sample_raw_items, monkeypatch)
    oldest = service.cover_history(IMAGE_OWNER_DRAFT, draft.draft_id)[-1]

    def explode(*_args, **_kwargs):
        raise AssertionError("the image provider must not be called for a switch")

    monkeypatch.setattr(service.generator, "generate_image", explode)

    service.select_draft_cover(
        draft_id=draft.draft_id,
        image_id=int(oldest["image_id"]),
        request_id="pick-cheap",
        actor="moderator",
    )


def test_the_chosen_covers_provenance_follows_it_onto_the_post(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    """The credit line and the prompt panel describe the cover in force.

    `image_provider` feeds the public `generated_by` byline, so leaving it on the
    replaced cover's provider would credit the wrong network under the post.
    """

    draft = draft_with_three_covers(service, sample_raw_items, monkeypatch)
    history = service.cover_history(IMAGE_OWNER_DRAFT, draft.draft_id)
    middle = next(entry for entry in history if entry["image_prompt"] == "prompt two")

    service.select_draft_cover(
        draft_id=draft.draft_id,
        image_id=int(middle["image_id"]),
        request_id="pick-provenance",
        actor="moderator:anna",
    )

    metadata = metadata_of(service, draft.draft_id)
    assert metadata["image_prompt"] == "prompt two"
    assert metadata["image_prompt_source"] == "llm"
    assert metadata["image_provider"] == "yandexart"
    assert metadata["image_selected_by"] == "moderator:anna"
    assert metadata["image_selected_at"]


def test_choosing_a_cover_clears_the_markers_of_an_automatic_one(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    """A deliberate choice supersedes a failure and a fallback.

    Both markers describe something the service did on its own. Once a human has
    picked the cover, an `image_generation_error` beside it is stale, and calling
    the result a fallback denies that the choice happened -- even when they chose
    the very cover that had been inherited.
    """

    parent = service.ingest_and_prepare(sample_raw_items)
    monkeypatch.setattr(service.generator, "generate_image", lambda *_a, **_k: None)
    child = service.ingest_and_prepare(
        sample_raw_items,
        parent_draft_id=parent.draft_id,
        fallback_image_url=parent.image_url,
    )
    assert child.metadata["image_fallback"] == "inherited_parent_cover"
    inherited = service.cover_history(IMAGE_OWNER_DRAFT, child.draft_id)[0]

    service.select_draft_cover(
        draft_id=child.draft_id,
        image_id=int(inherited["image_id"]),
        request_id="pick-inherited",
        actor="moderator",
    )

    metadata = metadata_of(service, child.draft_id)
    assert "image_fallback" not in metadata
    assert "image_inherited_from" not in metadata
    assert "image_generation_error" not in metadata


def test_a_post_may_only_wear_a_cover_from_its_own_history(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    """The link is the authorisation boundary, not a lookup convenience.

    Without it an id in a request body would pin any image in the database to any
    post, including one generated for somebody else's material.
    """

    first = draft_with_three_covers(service, sample_raw_items, monkeypatch)
    stub_cover(service, monkeypatch, b"exclusive-to-second", "other prompt")
    second = service.ingest_and_prepare(sample_raw_items)
    before = service.current_cover_url(IMAGE_OWNER_DRAFT, second.draft_id)

    foreign_ids = {
        int(entry["image_id"]) for entry in service.cover_history(IMAGE_OWNER_DRAFT, first.draft_id)
    } - {
        int(entry["image_id"]) for entry in service.cover_history(IMAGE_OWNER_DRAFT, second.draft_id)
    }
    assert foreign_ids, "the two drafts must not share every cover for this test to mean anything"

    with pytest.raises(ValueError, match="not in this post's cover history"):
        service.select_draft_cover(
            draft_id=second.draft_id,
            image_id=foreign_ids.pop(),
            request_id="pick-foreign",
            actor="moderator",
        )
    assert service.current_cover_url(IMAGE_OWNER_DRAFT, second.draft_id) == before


def test_a_repeated_request_id_does_not_switch_twice(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    draft = draft_with_three_covers(service, sample_raw_items, monkeypatch)
    history = service.cover_history(IMAGE_OWNER_DRAFT, draft.draft_id)

    service.select_draft_cover(
        draft_id=draft.draft_id,
        image_id=int(history[-1]["image_id"]),
        request_id="pick-once",
        actor="moderator",
    )
    repeated = service.select_draft_cover(
        draft_id=draft.draft_id,
        image_id=int(history[1]["image_id"]),
        request_id="pick-once",
        actor="moderator",
    )

    assert repeated["image_url"] == history[-1]["image_url"]
    assert service.current_cover_url(IMAGE_OWNER_DRAFT, draft.draft_id) == history[-1]["image_url"]


def test_a_published_post_shows_the_cover_that_was_chosen(
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    """The publication keeps its own copy of the reference.

    Without following it there, the site would go on showing the cover the
    moderator had just rejected.
    """

    draft = service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date="2026-08-03"
    )
    stub_cover(service, monkeypatch, b"published-second", "prompt two")
    service.regenerate_draft_image(
        draft_id=draft.draft_id, request_id="pick-pub-r1", actor="moderator"
    )
    service.moderate(
        draft_id=draft.draft_id,
        request_id="pick-pub-approve",
        action="approve",
        actor="moderator",
    )
    assert service.publish_if_approved(draft.draft_id, "2026-08-03") == "published"
    oldest = service.cover_history(IMAGE_OWNER_DRAFT, draft.draft_id)[-1]

    service.select_draft_cover(
        draft_id=draft.draft_id,
        image_id=int(oldest["image_id"]),
        request_id="pick-published",
        actor="moderator",
    )

    row = service.db.conn.execute(
        "SELECT image_url FROM published_posts WHERE draft_id = ?", (draft.draft_id,)
    ).fetchone()
    assert row["image_url"] == oldest["image_url"]


def test_the_console_switches_covers_over_http(
    settings,
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    draft = draft_with_three_covers(service, sample_raw_items, monkeypatch)
    client = TestClient(build_app(settings=settings, service=service))
    headers = {"X-Moderator-Token": settings.moderator_token}
    path = f"/api/moderation/{draft.draft_id}/select-image"
    listing = client.get(f"/api/moderation/{draft.draft_id}/images", headers=headers)
    items = listing.json()["items"]
    assert [item["is_current"] for item in items] == [True, False, False]
    target = int(items[-1]["image_id"])

    assert client.post(path, json={"image_id": target}).status_code == 401

    response = client.post(
        path, headers=headers, json={"request_id": "http-pick-1", "image_id": target}
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["action"] == "select_image"
    assert payload["image_id"] == target
    assert payload["image_url"] == items[-1]["image_url"]

    after = client.get(f"/api/moderation/{draft.draft_id}/images", headers=headers).json()
    assert [item["is_current"] for item in after["items"]] == [False, False, True]

    # The queue carries the action, so the console can tell whether to draw the
    # button at all.
    pending = client.get("/api/moderation/pending", headers=headers).json()
    item = next(row for row in pending["items"] if row["draft_id"] == draft.draft_id)
    assert "select_image" in item["allowed_actions"]

    # The decision history records the switch like any other moderation act.
    events = client.get(f"/api/moderation/{draft.draft_id}/events", headers=headers).json()
    assert any(event["action"] == "select_image" for event in events["items"])


def test_an_unknown_cover_is_a_404_and_a_bad_id_is_a_422(
    settings,
    service: AINewsService,
    sample_raw_items,
    monkeypatch,
) -> None:
    draft = draft_with_three_covers(service, sample_raw_items, monkeypatch)
    client = TestClient(build_app(settings=settings, service=service))
    headers = {"X-Moderator-Token": settings.moderator_token}
    path = f"/api/moderation/{draft.draft_id}/select-image"

    # A cover that is nobody's, and one that exists but is not this post's, are
    # the same answer on purpose: a distinguishable one would confirm that an id
    # belongs to somebody else's material.
    assert client.post(path, headers=headers, json={"image_id": 9999}).status_code == 404
    assert client.post(path, headers=headers, json={"image_id": 0}).status_code == 422
    assert (
        client.post(
            "/api/moderation/does-not-exist/select-image",
            headers=headers,
            json={"image_id": 1},
        ).status_code
        == 404
    )
