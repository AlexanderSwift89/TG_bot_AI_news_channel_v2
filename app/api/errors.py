"""HTTP status and a stable code for a service-layer refusal, decided from its text.

The service raises `ValueError` with a message; the transport turns the message
into a status and a `code`. The mapping used to live inside `build_app()`; it is
a pure function of the text and every router needs it, so it lives here.

The `detail` strings are English and carry the specifics (which action, which
status, which limit); the console used to show them verbatim to a Russian
moderator and, worse, to decide what to do next by matching their text
(registry N-34). `code` is the contract now: the console translates
`error.<code>` from its dictionary and branches on the code, and the text of a
`detail` can change without breaking either. A refusal this table does not
know gets `bad_request`, which the console shows as the detail it came with.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import HTTPException, Request, status
from fastapi.responses import JSONResponse

CODE_BAD_REQUEST = "bad_request"

# One row per refusal the service can voice: the predicate over the text,
# the status, the code. Order matters only where predicates overlap.
_RULES: list[tuple[Callable[[str], bool], int, str]] = [
    (lambda d: d.startswith("publication is already in status"), status.HTTP_409_CONFLICT, "publication_status_conflict"),
    (lambda d: d.startswith("publication is already in visibility"), status.HTTP_409_CONFLICT, "visibility_conflict"),
    (lambda d: d.startswith("action ") and " is unavailable for status " in d, status.HTTP_409_CONFLICT, "action_unavailable"),
    (lambda d: d.startswith("daily post is not scheduled"), status.HTTP_409_CONFLICT, "day_not_scheduled"),
    (lambda d: d.startswith("material is not approved"), status.HTTP_409_CONFLICT, "material_not_approved"),
    # The site is the administrator's showcase: their own material goes on it,
    # a moderator's never does (`openspec/specs/product-decisions.md`, 7).
    (lambda d: d.startswith("site publication is available"), status.HTTP_409_CONFLICT, "site_not_allowed"),
    (lambda d: d.startswith("surface publication is claimed"), status.HTTP_409_CONFLICT, "publication_claimed"),
    # `UNIQUE(kind, title)` is service-wide, so the holder may be another owner.
    # A conflict rather than a validation error: the title is well formed and
    # becomes free again when that channel is renamed or removed.
    (lambda d: d == "surface title is already taken", status.HTTP_409_CONFLICT, "surface_title_taken"),
    (lambda d: d.startswith("week_key must"), status.HTTP_422_UNPROCESSABLE_CONTENT, "week_key_invalid"),
    (lambda d: d.startswith("publish time must") or d.startswith("publish time has"), status.HTTP_422_UNPROCESSABLE_CONTENT, "publish_time_invalid"),
    (lambda d: d == "publication has no scheduled publish time", status.HTTP_409_CONFLICT, "no_scheduled_time"),
    (lambda d: d.startswith("unsupported content provider") or d.startswith("unsupported image provider"), status.HTTP_422_UNPROCESSABLE_CONTENT, "provider_unsupported"),
    (lambda d: d.endswith("has no API key configured"), status.HTTP_409_CONFLICT, "provider_no_api_key"),
    (lambda d: d.startswith("review rounds must be"), status.HTTP_422_UNPROCESSABLE_CONTENT, "review_rounds_invalid"),
    # Oversized field of the edit form. Pydantic rejects one that arrives over
    # the wire, so this is the same limit reached from an internal caller --
    # and it is a malformed request either way, not a state conflict.
    (lambda d: " must be at most " in d and d.endswith(" characters"), status.HTTP_422_UNPROCESSABLE_CONTENT, "field_too_long"),
    # The rule for a password a person chooses (`moderator-password-policy-v1`):
    # one code per reason, so the console says which one in the reader's language.
    (lambda d: d.startswith("password must contain at least"), status.HTTP_422_UNPROCESSABLE_CONTENT, "password_too_short"),
    (lambda d: d.startswith("password must not exceed"), status.HTTP_422_UNPROCESSABLE_CONTENT, "password_too_long"),
    (lambda d: d == "password must not start or end with whitespace", status.HTTP_422_UNPROCESSABLE_CONTENT, "password_whitespace"),
    (lambda d: d == "password is too common or predictable", status.HTTP_422_UNPROCESSABLE_CONTENT, "password_common"),
    (lambda d: d == "password must not contain the login or the email address", status.HTTP_422_UNPROCESSABLE_CONTENT, "password_contains_identity"),
    (lambda d: d.startswith("language quota must"), status.HTTP_422_UNPROCESSABLE_CONTENT, "quota_invalid"),
    # The owner's length range «от и до» (`post-body-length-range-v1`): out of
    # 600-5000, or closer together than the gap the author needs.
    (lambda d: d.startswith("body length must"), status.HTTP_422_UNPROCESSABLE_CONTENT, "body_length_invalid"),
    # The month's ceiling is spent. A conflict rather than a payment error: the
    # request is well formed, the material is fine, and the answer changes by
    # itself next month or when the administrator raises the limit.
    (lambda d: d.startswith("budget exhausted"), status.HTTP_409_CONFLICT, "budget_exhausted"),
    # A day limit of Discovery v2 is spent (R-D21, `app/discovery/limits.py`),
    # and the platform's ceiling of the day for the steps it pays for (R-D26):
    # conflicts like the spent month -- the request is fine, and the answer
    # changes the next day or when the administrator raises the limit.
    (lambda d: d.startswith("search limit reached"), status.HTTP_409_CONFLICT, "search_limit_reached"),
    (lambda d: d.startswith("platform limit reached"), status.HTTP_409_CONFLICT, "platform_limit_reached"),
    (lambda d: d.startswith("monthly budget must"), status.HTTP_422_UNPROCESSABLE_CONTENT, "budget_invalid"),
    # A price for Search API's web search names its window: the mode is sold
    # by day and by night and has no price round the clock, and an `any` row
    # beside the day and the night would never be read (`PRICE_WINDOWS` in
    # `app/usage_pricing.py`). The form's other refusals keep their detail.
    (lambda d: d.startswith("window for ") and " must be one of day, night: " in d, status.HTTP_422_UNPROCESSABLE_CONTENT, "rate_window_day_night"),
    # A ceiling in roubles cannot be enforced while half the spend is in dollars
    # and no rate is stored: the administrator enters one first.
    (lambda d: d.startswith("budget in roubles needs"), status.HTTP_422_UNPROCESSABLE_CONTENT, "budget_fx_required"),
    # The owner's topic plan has no topics (`moderator-empty-topic-plan-v1`): no
    # day is prepared and automation is not switched on. A conflict, like the
    # spent month: the request is fine, and the answer changes once topics are
    # saved.
    (lambda d: d.startswith("topic plan is empty"), status.HTTP_409_CONFLICT, "topic_plan_empty"),
    # The day's rubric falls under a forbidden category of the topic policy
    # (`TOPIC_SUSPENDED_DETAIL`, `app/discovery/policy/topic_level.py`): no day
    # is prepared for it. A conflict, like the empty plan: the request is fine,
    # and the answer changes once the rubric is edited or replaced.
    (lambda d: d.startswith("topic is suspended by the topic policy"), status.HTTP_409_CONFLICT, "topic_suspended"),
    # An owner's feed list the administrator typed (step DS-0b.1): the detail
    # names the line and the rule (`app/source_feeds.py`), the console shows it.
    (lambda d: d.startswith("source feeds:"), status.HTTP_422_UNPROCESSABLE_CONTENT, "source_feeds_invalid"),
    # Discovery v2 (step DS-1.7, `app/api/discovery.py`). `DISCOVERY_ENABLED`
    # off closes every route of v2; the owner's effective mode `off` refuses a
    # parse or a save before any call (plan §2.4). Conflicts: the request is
    # well formed, and the answer changes with a switch, not with the request.
    (lambda d: d == "discovery is disabled on this service", status.HTTP_409_CONFLICT, "discovery_disabled"),
    (lambda d: d == "discovery is off for this owner", status.HTTP_409_CONFLICT, "discovery_off"),
    # Level P of the topic policy (step DS-4.4b, `app/discovery/policy/
    # post_level.py`): «Одобрить» of a material whose source is on an address a
    # register excludes, or that names someone only doubtfully and waits for
    # the administrator's decision. Conflicts: the request is fine, the
    # material is not approvable until the source goes or the decision comes.
    # Codes of their own: `source_excluded` is the catalogue's (step 2.8), and
    # one code with two texts showed the console the catalogue's.
    (lambda d: d.startswith("level P: a source of the material"), status.HTTP_409_CONFLICT, "material_source_excluded"),
    (lambda d: d.startswith("level P: a mention in the material"), status.HTTP_409_CONFLICT, "mentions_pending"),
    (lambda d: d.startswith("topic slug must be"), status.HTTP_422_UNPROCESSABLE_CONTENT, "topic_slug_invalid"),
    (lambda d: d == "brief is not awaiting a decision", status.HTTP_409_CONFLICT, "brief_not_pending"),
    (lambda d: d.startswith("brief must be classified under the policy in force"), status.HTTP_409_CONFLICT, "brief_stale"),
    (lambda d: d.startswith("brief was saved meanwhile"), status.HTTP_409_CONFLICT, "brief_conflict"),
    (lambda d: d.startswith("approval conditions must be among"), status.HTTP_422_UNPROCESSABLE_CONTENT, "conditions_invalid"),
    (lambda d: d.startswith("a comment is required"), status.HTTP_422_UNPROCESSABLE_CONTENT, "comment_required"),
    # The dispute of a refusal (POL-06, `app/discovery/disputes.py`).
    (lambda d: d == "decision is not a refusal", status.HTTP_409_CONFLICT, "dispute_not_allowed"),
    (lambda d: d == "refusal is too old to dispute", status.HTTP_409_CONFLICT, "dispute_expired"),
    (lambda d: d == "refusal is already disputed", status.HTTP_409_CONFLICT, "dispute_exists"),
    (lambda d: d.startswith("disputes are limited to"), status.HTTP_409_CONFLICT, "dispute_limit"),
    (lambda d: d == "dispute is already decided", status.HTTP_409_CONFLICT, "dispute_decided"),
    (lambda d: d.startswith("refusal cannot be overturned"), status.HTTP_409_CONFLICT, "overturn_not_allowed"),
    # Five refusals of the owner's topic input within 24 hours pause it for 24
    # hours (POL-08, `app/discovery/refusal_pause.py`). A conflict, like the
    # dispute limit: the request is fine, and the answer changes by itself.
    (lambda d: d.startswith("topic input is paused"), status.HTTP_409_CONFLICT, "topic_input_paused"),
    # A refused synchronisation of a register the administrator accepts as a
    # real shrink (`app/discovery/policy/registers.py`, `accept_refused`).
    (lambda d: d == "sync run is not refused", status.HTTP_409_CONFLICT, "sync_not_refused"),
    (lambda d: d == "an empty list is never accepted", status.HTTP_409_CONFLICT, "sync_empty"),
    (lambda d: d.startswith("sync run is superseded"), status.HTTP_409_CONFLICT, "sync_superseded"),
    # The catalogue of a topic's sources (step DS-2.8, `app/discovery/catalog.py`):
    # forty sources and a hundred excluded sites at most; an address that is no
    # site's; a site level S excludes, or the owner did; a rebuild not offered
    # now (R-D21), or confirmed at a price the rates have since moved past.
    (lambda d: d.startswith("catalog is full"), status.HTTP_409_CONFLICT, "catalog_full"),
    (lambda d: d.startswith("catalog address must be"), status.HTTP_422_UNPROCESSABLE_CONTENT, "catalog_address_invalid"),
    (lambda d: d.startswith("source is excluded by the topic policy"), status.HTTP_409_CONFLICT, "source_excluded"),
    (lambda d: d.startswith("site is excluded from this topic"), status.HTTP_409_CONFLICT, "catalog_site_excluded"),
    (lambda d: d.startswith("catalog rebuild is unavailable"), status.HTTP_409_CONFLICT, "catalog_rebuild_unavailable"),
    (lambda d: d.startswith("catalog price changed"), status.HTTP_409_CONFLICT, "catalog_price_changed"),
    # The shadow's blind comparison (step DS-3.8b, `app/discovery/shadow.py`):
    # rated once, with every source of both lists marked first; a day without
    # two lists has nothing to rate. Conflicts: the request is well formed.
    (lambda d: d.startswith("comparison is already rated"), status.HTTP_409_CONFLICT, "shadow_rated"),
    (lambda d: d.startswith("comparison has unmarked sources"), status.HTTP_409_CONFLICT, "shadow_unmarked"),
    (lambda d: d.startswith("comparison cannot be rated"), status.HTTP_409_CONFLICT, "shadow_not_rateable"),
    (lambda d: d.startswith("shadow window must"), status.HTTP_422_UNPROCESSABLE_CONTENT, "shadow_window_invalid"),
    # The day of an owner in `live` (step DS-3.7, `app/discovery/desk.py`): a
    # run of the day still going, a thin day, no pool, an issue without a
    # source, a draft's pool gone, the owner not in `live`, «Искать заново» not
    # offered now. Conflicts: the request is well formed, and the answer
    # changes with the day, not with the request.
    (lambda d: d == "discovery run of the day is still going", status.HTTP_409_CONFLICT, "discovery_run_going"),
    (lambda d: d.startswith("discovery day is thin"), status.HTTP_409_CONFLICT, "discovery_thin_day"),
    (lambda d: d == "discovery found no pool for the day", status.HTTP_409_CONFLICT, "discovery_no_pool"),
    (lambda d: d == "discovery issue is empty", status.HTTP_409_CONFLICT, "discovery_issue_empty"),
    (lambda d: d == "discovery pool of the draft is gone", status.HTTP_409_CONFLICT, "discovery_pool_gone"),
    (lambda d: d == "discovery is not live for this owner", status.HTTP_409_CONFLICT, "discovery_not_live"),
    (lambda d: d.startswith("search again is unavailable"), status.HTTP_409_CONFLICT, "search_again_unavailable"),
    # The sources of a draft of the search (step DS-4.2, `app/discovery/
    # feedback.py`): a draft of v1 has none to mark; «Перегенерировать без
    # отмеченных» with nothing of the draft marked. Conflicts: the request is
    # well formed, the draft is not what it asks of. A mark that is not one --
    # its reason, the owner's words without «Другое…», a scope -- is malformed.
    (lambda d: d == "discovery sources are only on a draft written from the search", status.HTTP_409_CONFLICT, "discovery_not_pool_draft"),
    (lambda d: d == "no source of the draft is marked", status.HTTP_409_CONFLICT, "discovery_nothing_marked"),
    (lambda d: d.startswith("source mark is invalid"), status.HTTP_422_UNPROCESSABLE_CONTENT, "source_mark_invalid"),
    # "Everybody" is a listing notion: a card, a save or an action belongs to one
    # owner, and `?owner=all` names none of them. Every such refusal ends the
    # same way, so one rule covers the settings, a budget and a surface.
    (lambda d: d.endswith("one owner"), status.HTTP_422_UNPROCESSABLE_CONTENT, "owner_required"),
    (lambda d: d.startswith("editorial review is disabled") or d.startswith("editorial review needs a"), status.HTTP_409_CONFLICT, "review_unavailable"),
    (lambda d: d in {
        "draft has no Russian text to review",
        "digest has no Russian text to review",
        "surface version has no text to review",
    }, status.HTTP_409_CONFLICT, "review_no_text"),
    (lambda d: d.endswith("no public posts to build a digest from"), status.HTTP_409_CONFLICT, "digest_no_posts"),
    # "owner not found" covers both an account that does not exist and one the
    # asker may not address: the same discretion as the covers below.
    (lambda d: d in {
        "draft not found",
        "digest not found",
        "publication not found",
        "job not found",
        "owner not found",
        "account not found",
        # A surface or a material of another owner: not this asker's, and saying
        # so plainly would confirm it is somebody's.
        "surface not found",
        "material not found",
        # An application the administrator asks for by id (`presale-landing-leads-v1`).
        "lead not found",
        # A channel that cannot have a showcase -- the administrator's own, or
        # Dzen (`channel-showcase-v1`): answered like a channel that is not yours.
        "showcase not available",
        # Discovery v2 (step DS-1.7): another owner's brief, refusal or dispute
        # does not exist for the asker (I-D1), and a synchronisation by number.
        "brief not found",
        "decision not found",
        "dispute not found",
        "sync run not found",
        # Another owner's catalogue, source or excluded site (step DS-2.8).
        "catalog not found",
        "source not found",
        "excluded site not found",
        # Another owner's comparison of the shadow, or a source not of its lists (step DS-3.8b).
        "comparison not found",
        # Another owner's run of Discovery v2 -- and so its pool (step DS-3.7).
        "run not found",
        # An entry a material does not name doubtfully (level P, step DS-4.4b).
        "mention not found",
        # A mark of another owner, or of another issue than the draft's (step DS-4.2).
        "mark not found",
    }, status.HTTP_404_NOT_FOUND, "not_found"),
    # The slug in a channel showcase's address (`channel-showcase-v1`).
    (lambda d: d.startswith("showcase slug must"), status.HTTP_422_UNPROCESSABLE_CONTENT, "showcase_slug_invalid"),
    # The post exists and the image may exist too, but this post has no claim
    # on it. 404 is the honest answer *and* the discreet one: a 403 would
    # confirm that the id belongs to somebody else's material.
    (lambda d: d in {
        "image is not in this post's cover history",
        "image is not in this digest's cover history",
    }, status.HTTP_404_NOT_FOUND, "cover_not_in_history"),
    # Moderator rights, or enabling, for a self-registration whose address was
    # never confirmed (`admin-rights-owner-overview-v1`). A conflict: the
    # request is well formed, and the answer changes once the code is entered.
    (lambda d: d == "the email address is not confirmed yet", status.HTTP_409_CONFLICT, "email_unverified"),
]


def _classify(detail: str) -> tuple[int, str]:
    for predicate, http_status, code in _RULES:
        if predicate(detail):
            return http_status, code
    return status.HTTP_400_BAD_REQUEST, CODE_BAD_REQUEST


def moderation_error_status(detail: str) -> int:
    return _classify(detail)[0]


def moderation_error_code(detail: str) -> str:
    return _classify(detail)[1]


class ModerationError(HTTPException):
    """A refusal with a `code` next to its `detail`; `build_app` renders both."""

    def __init__(self, detail: str) -> None:
        http_status, code = _classify(detail)
        super().__init__(status_code=http_status, detail=detail)
        self.code = code


def moderation_error(detail: str) -> ModerationError:
    """The exception a router raises for a `ValueError` from the service."""

    return ModerationError(detail)


async def render_moderation_error(_request: Request, exc: Any) -> JSONResponse:
    """`{"detail": ..., "code": ...}` -- `detail` stays a string, so every
    reader of the old body still works; `code` is what the console reads."""

    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail, "code": exc.code},
        headers=getattr(exc, "headers", None),
    )
