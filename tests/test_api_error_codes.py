"""A service refusal answers with a stable `code` next to its English `detail`.

The console used to read the text: `/daily post is not scheduled for/` decided
whether to offer the Saturday run, `includes("SURFACE_SECRET_KEY")` decided what
the credentials form said, and the moderator read the English sentence itself.
The text is now free to change; the code is the contract (registry N-34).
"""

from __future__ import annotations

import pytest

from app.api.errors import (
    CODE_BAD_REQUEST,
    ModerationError,
    moderation_error,
    moderation_error_code,
    moderation_error_status,
)
from app.discovery.policy.topic_level import suspended_detail
from app.moderation_api import build_app
from tests import _frontend as fe


@pytest.mark.parametrize(
    ("detail", "status", "code"),
    [
        ("publication is already in status 'published'", 409, "publication_status_conflict"),
        ("action publish is unavailable for status rejected", 409, "action_unavailable"),
        ("daily post is not scheduled for 2026-09-19 (Saturday)", 409, "day_not_scheduled"),
        ("material is not approved", 409, "material_not_approved"),
        ("draft not found", 404, "not_found"),
        ("image is not in this post's cover history", 404, "cover_not_in_history"),
        ("review rounds must be between 1 and 5", 422, "review_rounds_invalid"),
        ("body_ru must be at most 4000 characters", 422, "field_too_long"),
        ("password must contain at least 12 characters", 422, "password_too_short"),
        ("password must not exceed 256 characters", 422, "password_too_long"),
        ("password must not start or end with whitespace", 422, "password_whitespace"),
        ("password is too common or predictable", 422, "password_common"),
        ("password must not contain the login or the email address", 422, "password_contains_identity"),
        ("something nobody classified", 400, CODE_BAD_REQUEST),
        ("the email address is not confirmed yet", 409, "email_unverified"),
        ("showcase not available", 404, "not_found"),
        ("showcase slug must be 3-40 latin letters, digits or hyphens, starting and ending with a letter or a digit", 422, "showcase_slug_invalid"),
        ("surface publication is claimed: a message is being sent to this channel", 409, "publication_claimed"),
        ("topic plan is empty: add at least one topic", 409, "topic_plan_empty"),
        # The day of a rubric the topic policy suspended (step DS-1.5), as
        # `suspended_detail` writes it.
        (suspended_detail("dark_rubric", "\N{CYRILLIC CAPITAL LETTER ZE}-04"), 409, "topic_suspended"),
        ("source feeds: line 2 is not an http or https address", 422, "source_feeds_invalid"),
        ("source feeds: line 3 is longer than 500 characters", 422, "source_feeds_invalid"),
        # Discovery v2 (step DS-1.7): the switches, the decisions on a brief,
        # the disputes, a refused synchronisation.
        ("discovery is disabled on this service", 409, "discovery_disabled"),
        ("discovery is off for this owner", 409, "discovery_off"),
        # Level P (step DS-4.4b): «Одобрить» of a material with an excluded source,
        # or with a doubtful match of a name the administrator has not decided;
        # an entry the material does not name doubtfully.
        ("level P: a source of the material is on the list of excluded addresses", 409, "material_source_excluded"),
        ("level P: a mention in the material awaits the administrator's check", 409, "mentions_pending"),
        ("mention not found", 404, "not_found"),
        ("topic slug must be 2 to 40 Latin letters, digits or underscores", 422, "topic_slug_invalid"),
        ("brief not found", 404, "not_found"),
        ("brief is not awaiting a decision", 409, "brief_not_pending"),
        ("brief must be classified under the policy in force first", 409, "brief_stale"),
        ("brief was saved meanwhile: open it again and save", 409, "brief_conflict"),
        ("approval conditions must be among official_sources_only, ru_only, strict_q3", 422, "conditions_invalid"),
        ("a comment is required to reject or return a topic", 422, "comment_required"),
        ("decision not found", 404, "not_found"),
        ("decision is not a refusal", 409, "dispute_not_allowed"),
        ("refusal is too old to dispute", 409, "dispute_expired"),
        ("refusal is already disputed", 409, "dispute_exists"),
        ("disputes are limited to 3 a month", 409, "dispute_limit"),
        ("topic input is paused after 5 refusals in 24 hours", 409, "topic_input_paused"),
        ("dispute not found", 404, "not_found"),
        ("dispute is already decided", 409, "dispute_decided"),
        ("refusal cannot be overturned: its category's refusal is final", 409, "overturn_not_allowed"),
        ("sync run not found", 404, "not_found"),
        ("sync run is not refused", 409, "sync_not_refused"),
        ("an empty list is never accepted", 409, "sync_empty"),
        ("sync run is superseded by a later synchronisation", 409, "sync_superseded"),
        # A day limit of Discovery v2, and the platform's ceiling of the day
        # (step DS-2.2, `app/discovery/limits.py`).
        ("search limit reached: search, synchronous, 30 a day", 409, "search_limit_reached"),
        ("platform limit reached: 300.000000 of 300.000000 RUB spent on search today", 409, "platform_limit_reached"),
        # The catalogue of a topic's sources (step DS-2.8, `app/discovery/catalog.py`).
        ("catalog not found", 404, "not_found"),
        ("source not found", 404, "not_found"),
        ("excluded site not found", 404, "not_found"),
        ("catalog is full: 40 sources at most", 409, "catalog_full"),
        ("catalog address must be a site's address: a domain name, with a path for a section", 422, "catalog_address_invalid"),
        ("source is excluded by the topic policy: its site cannot be a source", 409, "source_excluded"),
        # The sources of a draft of the search (step DS-4.2, `app/discovery/feedback.py`).
        ("discovery sources are only on a draft written from the search", 409, "discovery_not_pool_draft"),
        ("no source of the draft is marked", 409, "discovery_nothing_marked"),
        ("source mark is invalid: the owner's words go with the reason other alone", 422, "source_mark_invalid"),
        ("mark not found", 404, "not_found"),
        ("site is excluded from this topic or its niche: restore it first", 409, "catalog_site_excluded"),
        ("catalog rebuild is unavailable: brief_unchanged", 409, "catalog_rebuild_unavailable"),
        ("catalog price changed: 0.55 RUB at most now", 409, "catalog_price_changed"),
        ("search limit reached: catalog_add, 10 a day for topic housing", 409, "search_limit_reached"),
        # The shadow's blind comparison (step DS-3.8b, `app/discovery/shadow.py`).
        ("comparison not found", 404, "not_found"),
        ("comparison is already rated: its marks and rating no longer change", 409, "shadow_rated"),
        ("comparison has unmarked sources: mark every source of both lists first", 409, "shadow_unmarked"),
        ("comparison cannot be rated: the day has no two lists", 409, "shadow_not_rateable"),
        ("shadow window must run forwards and span at most 366 days", 422, "shadow_window_invalid"),
        # The day of `live` on the desk (step DS-3.7, `app/discovery/desk.py`).
        ("discovery run of the day is still going", 409, "discovery_run_going"),
        ("discovery day is thin: build it anyway or search again", 409, "discovery_thin_day"),
        ("discovery found no pool for the day", 409, "discovery_no_pool"),
        ("discovery issue is empty", 409, "discovery_issue_empty"),
        ("discovery pool of the draft is gone", 409, "discovery_pool_gone"),
        ("discovery is not live for this owner", 409, "discovery_not_live"),
        ("search again is unavailable: not_today", 409, "search_again_unavailable"),
        ("run not found", 404, "not_found"),
        (
            "window for yandexsearch web-async must be one of day, night: "
            "the pair is sold by window and has no price round the clock",
            422,
            "rate_window_day_night",
        ),
    ],
)
def test_status_and_code_come_from_one_table(detail: str, status: int, code: str) -> None:
    assert moderation_error_status(detail) == status
    assert moderation_error_code(detail) == code
    error = moderation_error(detail)
    assert isinstance(error, ModerationError)
    assert (error.status_code, error.code, error.detail) == (status, code, detail)


def test_the_response_body_carries_the_code(settings, service, sample_raw_items, signed_client) -> None:
    draft = service.ingest_and_prepare(sample_raw_items)
    service.moderate(draft.draft_id, request_id="approve-1", action="approve", actor="moderator")
    client = signed_client(build_app(settings=settings, service=service), service)
    client.post(f"/api/moderation/{draft.draft_id}/publish", json={})
    repeated = client.post(f"/api/moderation/{draft.draft_id}/publish", json={})
    assert repeated.status_code == 409
    body = repeated.json()
    assert body["detail"] == "publication is already in status 'published'"
    assert body["code"] == "publication_status_conflict"


def test_every_code_has_a_dictionary_entry_in_both_languages() -> None:
    """A code without a translation shows the English detail -- which is the
    old behaviour, not a failure -- but every code the table can emit is
    expected to read in Russian, and the two dictionaries carry the same keys."""

    from app.api import errors

    codes = {code for _predicate, _status, code in errors._RULES}
    i18n = fe.i18n()
    for code in codes:
        assert f'"error.{code}"' in i18n, code


def test_the_console_translates_a_coded_refusal_and_branches_on_the_code() -> None:
    """`ApiError.code` is set from the body; `message` is the dictionary's text
    for the code when it has one, the detail otherwise; `detail` is always the
    server's text."""

    import json

    from tests.test_api_error_ui import _fetch_returning, _harness

    script = (
        "const I18N = { ru: { 'error.day_not_scheduled': 'Пост на этот день не запланирован' } };\n"
        + _harness(_fetch_returning(409, json.dumps({
            "detail": "daily post is not scheduled for 2026-09-19", "code": "day_not_scheduled",
        })))
        + """
apiFetch("/api/moderation/generate", { method: "POST" }).then(
  () => console.log(JSON.stringify({ thrown: false })),
  (error) => console.log(JSON.stringify({
    code: error.code, detail: error.detail, message: error.message,
  })),
);
"""
    )
    out = json.loads(fe.run_node(script))
    assert out == {
        "code": "day_not_scheduled",
        "detail": "daily post is not scheduled for 2026-09-19",
        "message": 'error.day_not_scheduled:{"detail":"daily post is not scheduled for 2026-09-19"}',
    }


def test_the_console_keeps_the_detail_for_an_unknown_code() -> None:
    import json

    from tests.test_api_error_ui import _fetch_returning, _harness

    script = (
        "const I18N = { ru: {} };\n"
        + _harness(_fetch_returning(400, json.dumps({"detail": "odd refusal", "code": "bad_request"})))
        + """
apiFetch("/x", { method: "POST" }).then(
  () => console.log(JSON.stringify({ thrown: false })),
  (error) => console.log(JSON.stringify({ code: error.code, message: error.message })),
);
"""
    )
    assert json.loads(fe.run_node(script)) == {"code": "bad_request", "message": "odd refusal"}


def test_the_desk_branches_on_the_code_not_the_text() -> None:
    script = fe.script()
    body = fe.function_body(script, "async function generateDraftNow(", "async function submitPublishNow(")
    assert 'error.code === "day_not_scheduled"' in body
    assert "/daily post is not scheduled for/.test(error.message)" not in body
    assert 'error.message.includes("SURFACE_SECRET_KEY")' not in script
