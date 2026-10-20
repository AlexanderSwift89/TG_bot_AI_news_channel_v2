"""Characterisation of the payloads the console and the public site read.

`build_app()` is about to be split into routers and its serializers moved into
a module. Nothing asserted the *shape* of what they return -- 48 keys on a
draft, 16 on a post, 35 on a digest, 28 on a surface -- so a key lost in the
move would surface as a blank field in the console, not as a test failure.
These snapshots pin the key set and the type of each value. Adding a key is a
deliberate edit here; losing one fails.

The snapshots were recorded from the running application (not written by
hand) on 2026-09-18. Type tokens: `str`, `int`, `float`, `bool`, `list`,
`dict`, `null`, joined by `|` where a value is legitimately absent in some
states.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.moderation_api import build_app
from app.service import AINewsService

WEEKDAYS = ["2026-08-03", "2026-08-04"]

_KINDS = {str: "str", int: "int", float: "float", bool: "bool", list: "list", dict: "dict"}


def _shape(payload: dict) -> dict[str, str]:
    def token(value: object) -> str:
        if value is None:
            return "null"
        if isinstance(value, bool):
            return "bool"
        return _KINDS.get(type(value), type(value).__name__)

    return {key: token(value) for key, value in sorted(payload.items())}


def _accept(actual: dict[str, str], expected: dict[str, str], where: str) -> None:
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    assert not missing, f"{where}: keys lost: {missing}"
    assert not extra, f"{where}: keys added without updating the snapshot: {extra}"
    for key, kind in expected.items():
        assert actual[key] in kind.split("|"), f"{where}.{key}: got {actual[key]}, snapshot says {kind}"


@pytest.fixture()
def desk(surface_service: AINewsService, sample_raw_items, email_outbox, signed_client, monkeypatch):
    """Two published weekdays, one pending draft, a built digest, a MAX surface."""

    from app.surfaces.local import LocalPublisher

    monkeypatch.setattr(
        "app.surface_service.build_publisher",
        lambda kind, *, secrets, config: LocalPublisher(secrets=secrets, config=config),
    )
    service = surface_service
    for index, post_date in enumerate(WEEKDAYS):
        dated = [replace(i, published_at=datetime.fromisoformat(f"{post_date}T12:00:00")) for i in sample_raw_items]
        draft = service.ingest_and_prepare(dated, scheduled_post_date=post_date)
        service.moderate(draft_id=draft.draft_id, request_id=f"shape-{index}", action="approve", actor="moderator")
        assert service.publish_if_approved(draft.draft_id, post_date) == "published"
    pending = service.ingest_and_prepare(sample_raw_items)
    sunday = datetime(2026, 8, 9, 10, 0, tzinfo=ZoneInfo(service.settings.timezone))
    assert service.run_scheduler_tick(now=sunday)["action"] == "digest_built"
    service.surfaces.save_account(
        surface_id=None, kind="max", title="MAX", enabled=True,
        config={"chat_id": "-70123456789012"}, secrets={"bot_token": "t"}, actor="admin",
    )
    app = build_app(settings=service.settings, service=service)
    return signed_client(app, service), service, pending


DRAFT = {
    "allowed_actions": "list", "body_en": "str|null", "body_en_length": "int", "body_length": "int",
    "body_ru": "str", "content_generation_error": "str|null", "content_provider": "str|null",
    "created_at": "str", "draft_id": "str", "editorial_review": "dict|null", "generated_by": "str|null",
    "image_fallback": "str|null", "image_generation_error": "str|null", "image_guidance": "str|null",
    "image_inherited_from": "str|null", "image_prompt": "str|null", "image_prompt_override": "str|null",
    "image_prompt_source": "str|null", "image_provider": "str|null", "image_url": "str|null",
    # The knowledge sheet the author wrote with, or why there was none (`structured-answers-v1`).
    "knowledge": "dict|null",
    "manual_day_post": "bool", "manual_edit_at": "str|null", "manual_edit_by": "str|null",
    "manual_edit_count": "int|null", "moderation_deadline_at": "str|null",
    # Whose material it is, and whether the site is open to it: the console
    # labels the card with the first and draws its buttons from the second
    # (`owner-scoped-desk-v1`). `level_p` -- whether level P of the topic
    # policy lets «Одобрить» through, and which sources hold it back (DS-4.4b).
    # `discovery` -- what each source of a draft the search wrote is, and the
    # owner's marks on it; `None` for a draft of v1 (DS-4.2).
    "owner": "dict|null", "site_allowed": "bool", "level_p": "dict", "parent_draft_id": "str|null",
    "discovery": "dict|null",
    "prompt_logs": "list", "publication_id": "int|null", "publication_post_date": "str|null",
    "publication_visibility": "str|null", "regenerate_attempts": "int", "scheduled_post_date": "str|null",
    "scheduled_publish_at": "str|null", "scheduled_publish_at_local": "str|null", "skip_reason": "str|null",
    "source_links": "list", "state": "str", "text_guidance": "str|null", "timezone": "str", "title": "str",
    "title_en": "str|null", "topic": "str|null", "topic_label": "str|null", "topic_label_en": "str|null",
    "translation_error": "str|null", "translation_fallback": "str|null",
    "translation_inherited_from": "str|null", "translation_provider": "str|null",
    # What the search by the topic's description did for a draft of `live` -- the
    # banner of a short or thin issue (step DS-4.3); `null` for any other draft.
    "discovery_issue": "dict|null",
}

POST = {
    # The kind of the card's AI disclosure; the page words it (`ai-content-disclosure-v1`).
    "ai_disclosure": "str|null",
    "body_en": "str|null", "body_ru": "str", "content_provider": "str|null", "draft_id": "str",
    "generated_by": "str|null", "id": "int", "image_provider": "str|null", "image_url": "str|null",
    "post_date": "str", "public_url": "str", "published_at": "str", "source_links": "list",
    "title": "str", "title_en": "str|null", "title_ru": "str", "visibility": "str",
}

DIGEST = {
    "allowed_actions": "list", "body_en": "str|null", "body_ru": "str", "content_generation_error": "str|null",
    "content_provider": "str|null", "created_at": "str", "digest_id": "str",
    "editorial_review": "dict|null", "generated_by": "str|null", "image_fallback": "str|null", "image_generation_error": "str|null",
    "image_guidance": "str|null", "image_inherited_from": "str|null", "image_prompt": "str|null",
    "image_prompt_override": "str|null", "image_prompt_source": "str|null", "image_provider": "str|null",
    "image_url": "str|null", "manual_edit_at": "str|null", "manual_edit_by": "str|null",
    "manual_edit_count": "int|null", "owner": "dict|null", "post_count": "int", "post_dates": "list",
    "prompt_logs": "list", "level_p": "dict",
    "site_allowed": "bool", "source_links": "list", "state": "str", "text_guidance": "str|null",
    "title": "str", "title_en": "str|null", "title_ru": "str", "translation_error": "str|null",
    "translation_provider": "str|null", "visibility": "str", "week_key": "str", "window_end": "str",
    "window_start": "str",
}

SURFACE = {
    "actions": "list", "adapt_budget": "int", "adapt_error": "str", "adapted_at": "str", "adapted_by": "str",
    "attempts": "int", "body_limit": "int", "delivery": "str", "editorial_review": "dict|null",
    "effective_body": "str", "enabled": "bool", "external_id": "str", "external_url": "str",
    "has_override": "bool", "kind": "str", "kind_title_en": "str", "kind_title_ru": "str", "last_error": "str",
    "override_body": "str", "override_title": "str", "published_at": "str", "scheduled_at": "str",
    "scheduled_at_local": "str", "shared_from": "dict|null", "stale": "bool", "state": "str",
    "surface_id": "str", "title": "str",
}

SURFACE_ACCOUNT = {
    "body_limit": "int", "config": "dict", "delivery": "str", "enabled": "bool", "feed_url": "str",
    "has_secret": "bool", "kind": "str", "pending_count": "int", "secret_hint": "str",
    "secret_updated_at": "str", "status": "str", "status_checked_at": "str", "status_detail": "str",
    "supports_retract": "bool", "surface_id": "str", "title": "str",
    # Whether the channel has a showcase (channel-showcase-v1); the address
    # itself is only behind the named-person gate of `/showcase`.
    "showcase_eligible": "bool",
}

USAGE_OVERVIEW = {"periods": "dict", "tracking_since": "str|null"}
USAGE_SUMMARY = {
    "by_actor": "list", "by_category": "list", "by_model": "list", "by_period": "list", "calls": "dict",
    "period": "dict", "totals": "dict", "tracking_since": "str|null", "unpriced_reasons": "list",
    # The lines of the search by the topic's description (step DS-4.3).
    "by_discovery": "list",
}
USAGE_RATES = {"checks": "list", "models": "dict", "rates": "list", "stale_hours": "int", "sync_hours": "int"}


def test_pending_draft_shape(desk) -> None:
    client, _service, pending = desk
    items = client.get("/api/moderation/pending").json()["items"]
    draft = next(item for item in items if item["draft_id"] == pending.draft_id)
    _accept(_shape(draft), DRAFT, "draft")


def test_public_post_shape(desk) -> None:
    client, _service, _pending = desk
    _accept(_shape(client.get("/api/public/posts/latest").json()["item"]), POST, "post")


def test_moderation_digest_shape(desk) -> None:
    client, _service, _pending = desk
    _accept(_shape(client.get("/api/moderation/digests").json()["items"][0]), DIGEST, "digest")


def test_surface_and_account_shapes(desk) -> None:
    client, _service, pending = desk
    surfaces = client.get(f"/api/moderation/{pending.draft_id}/surfaces?entity_kind=post").json()["surfaces"]
    _accept(_shape(surfaces[0]), SURFACE, "surface")
    _accept(_shape(client.get("/api/surfaces").json()["surfaces"][0]), SURFACE_ACCOUNT, "surface_account")


def test_usage_report_shapes(desk) -> None:
    client, _service, _pending = desk
    _accept(_shape(client.get("/api/moderation/usage/overview").json()), USAGE_OVERVIEW, "usage_overview")
    _accept(_shape(client.get("/api/moderation/usage/summary?period=day").json()), USAGE_SUMMARY, "usage_summary")
    _accept(_shape(client.get("/api/moderation/usage/rates").json()), USAGE_RATES, "usage_rates")


DRAFT_METADATA_KEYS = {
    "body_length_json", "content_model", "content_provider", "feed_en", "feed_ru", "generation_preset",
    "generation_preset_id", "gnews_count", "image_model", "image_prompt", "image_prompt_source",
    "image_provider", "pool_en", "pool_ru", "prompt_logs_json", "quota_fallback_reason",
    "quota_ru_percent", "rss_count", "selected_count", "selected_en", "selected_ru",
    "source_digest_json", "source_warnings", "topic", "topic_keywords_json", "topic_label", "topic_label_en",
    "topic_selection_reason", "translation_provider",
}


def test_a_fresh_draft_carries_the_recorded_metadata_keys(service: AINewsService, sample_raw_items) -> None:
    """`ingest_and_prepare` writes 29 keys into `metadata_json`, all strings; the
    console, the digest builder and the surfaces read them by name. Nothing
    checked the set before, which is what made decomposing that 189-line method
    unsafe (registry N-23, R-41)."""

    import json

    draft = service.ingest_and_prepare(sample_raw_items)
    row = service.db.conn.execute(
        "SELECT metadata_json FROM post_drafts WHERE draft_id = ?", (draft.draft_id,)
    ).fetchone()
    metadata = json.loads(row["metadata_json"])
    assert set(metadata) == DRAFT_METADATA_KEYS, {
        "lost": sorted(DRAFT_METADATA_KEYS - set(metadata)),
        "new": sorted(set(metadata) - DRAFT_METADATA_KEYS),
    }
    assert all(isinstance(value, str) for value in metadata.values()), "metadata values are strings"
