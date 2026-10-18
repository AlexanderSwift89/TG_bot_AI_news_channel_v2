"""Discovery v2 on the wire: the brief of a topic, its disputes and the administrator's decisions.

The twelfth router (`docs/discovery/stage2/plan.md` §2.2, step DS-1.7; change
`topic-brief-v1`), mounted before `surfaces` and `drafts` (`app/moderation_api.py`):
Starlette matches in the order of registration.

**Who reaches what.**
- The owner -- `MODERATOR_SCOPE` to read, `SIGNED_SCOPE` (a named person, never
  the shared operations token) for what costs money or asks the administrator:
  the overview of the cabinet «Тематики», the versions of one brief, the parse
  of a description (L1 and the two votes of level T), the save of a version,
  the dispute of a refusal. The administrator reaches a moderator's through
  `?owner=`; another owner's brief, refusal or dispute is `404 not_found`
  (I-D1), never `403`.
- The owner's catalogue of a topic's sources (step DS-2.8,
  `app/discovery/catalog.py`): read on `MODERATOR_SCOPE`; «Добавить свой»,
  «Не подходит», «Исключить сайт» and its cancellation, a rebuild at its price
  on `SIGNED_SCOPE` -- each changes what the service fetches, and a rebuild
  spends money. A topic the owner has no brief for, another owner's source or
  excluded site: `404 not_found`. Each action is in the security journal.
- The shadow's blind comparison of a post date (step DS-3.8b,
  `app/discovery/shadow.py`): read on `MODERATOR_SCOPE`, blind until rated; the
  mark of a source and the rating on `SIGNED_SCOPE` -- a person's judgement,
  the administrator's through `?owner=` for a service account of R-D44.
  Another owner's comparison, a source not of its lists: `404 not_found`.
- The day of an owner in `live` on the desk (step DS-3.7,
  `app/discovery/desk.py`): read on `MODERATOR_SCOPE` -- what the search did
  for the post date, codes and numbers; «Искать заново» and «Собрать всё
  равно» of one run on `SIGNED_SCOPE`, both paid by the owner and counted in
  their day (R-D21). Another owner's run -- its pool -- is `404 not_found`.
- The sources of a draft of the search (step DS-4.2, `app/discovery/
  feedback.py`): what each is comes with the draft (`discovery`, the desk's
  serializer); «Не по теме…» and «Отменить», «Исключить сайт…», «Добавить в
  каталог» and «Перегенерировать без отмеченных» on `SIGNED_SCOPE` -- a
  person's judgement, the catalogue's rules, the owner's money. Another
  owner's draft, a mark of another issue: `404 not_found`; the catalogue's
  two actions leave the catalogue's events in the security journal.
- The administrator -- `admin_auth`, which refuses the operations token that
  `moderator_auth` would count as an administrator: the queue of versions and
  disputes awaiting them, the decision on a version (with the catalogue's
  conditions), the answer to a dispute («Отказ верен» or «Отказ ошибочен»), an
  owner's stored mode and the switch of new paid steps (plan §2.4), the
  journals of decisions, synchronisations and queries, the acceptance of a
  refused synchronisation of a register as a real shrink, a publisher's
  refusal -- the site into the manual register, its texts out of the search
  file -- and the owners' comparisons of the shadow with gate G-S3.
- Level P's check of a doubtful match of a name (step DS-4.4b,
  `app/discovery/policy/mention_check.py`): the queue is the administrator's
  across every owner; a material's matches and the decision on one -- «Это
  он/она — поставить пометку» or «Совпадение имён — без пометки» -- are on
  the desk of the material's owner, reached through `?owner=` like every
  owned route, on `ADMIN_SCOPE`: another owner's material, or none, is
  `404 not_found`, and a moderator is refused all three. A moderator learns
  that a material waits from its card, never whom it names.

**The switch.** While `DISCOVERY_ENABLED` is off -- the default -- every route
of v2 answers `409 discovery_disabled` (`discovery_available`). The switch is
read after the gate, so an anonymous caller still gets its `401` and a
moderator without rights their `403`. The policy's own routes -- the three
journals, the acceptance of a synchronisation, a publisher's refusal and level
P's check of a name -- stay open: the registers and the gates of GNews work in production from wave
1, before v2 does (plan §6), and `/bot` promises the refusal already. In the
owner's effective mode `off` a parse or a save is refused with
`409 discovery_off` before any call (`app/discovery/modes.py`), and while the
owner's input waits out the pause after five refusals in 24 hours (POL-08)
with `409 topic_input_paused` and the moment it ends
(`app/discovery/refusal_pause.py`).

**What a moderator is told** of a verdict is the serializers' business
(`app/api/serializers.py`): its state, a restricted category or the category
of a refusal with the catalogue's reason, the conditions of an approval and
the number of a refusal -- never the words the dictionaries matched, the votes
or `rationale_admin`.

**Locks.** A parse and a save go to the network -- the brief's model and the
two votes -- on the request's thread. FastAPI runs these synchronous endpoints
in its thread pool, with neither `db.lock` nor `generation_lock` held, and
`require_billing` refuses a paid call under either (I-D2).

**The journal of security.** Every decision of the administrator, every
dispute, every change of a mode or of the switch, every accepted
synchronisation. `_sanitize_payload` drops every key with `code` or `hash` in
its name, so the payloads say `category`, never `primary_code`.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from time import time_ns
from typing import Literal

from fastapi import APIRouter, Depends, Path, Query, Request, status
from fastapi.responses import JSONResponse

from app.api.auth import AuthContext, admin_auth, client_ip, user_agent
from app.api.deps import get_service, get_settings
from app.api.errors import ModerationError, moderation_error
from app.api.owner_scope import ADMIN_SCOPE, MODERATOR_SCOPE, SIGNED_SCOPE, OwnerScope, require_own_material
from app.api.requests import (
    BriefDecisionRequest,
    BriefParseRequest,
    BriefSaveRequest,
    CatalogExcludeRequest,
    CatalogRebuildRequest,
    CatalogSourceRequest,
    DiscoveryModeRequest,
    DiscoverySwitchRequest,
    DisputeDecisionRequest,
    DisputeRequest,
    MentionDecisionRequest,
    ModerationActionRequest,
    PublisherRefusalRequest,
    ShadowLabelRequest,
    ShadowRatingRequest,
    SourceCatalogRequest,
    SourceExcludeRequest,
    SourceMarkRequest,
)
from app.api.serializers import (
    brief_card,
    brief_changes,
    brief_version_view,
    catalog_source_view,
    catalog_view,
    category_card,
    dispute_view,
    journal_row,
    live_day_view,
    moderator_verdict,
    owner_label,
    shadow_admin_row,
    shadow_day_view,
)
from app.config import Settings
from app.discovery import modes, publishers
from app.discovery.brief import (
    ANSWER_MAX_CHARS,
    LEVEL_NICHE,
    MAX_ANSWERS,
    NICHE_SLUG,
    SOURCE_MAX_CHARS,
    SOURCE_MIN_CHARS,
    BriefFieldError,
    ParsedBrief,
)
from app.discovery.catalog import rub_micros, rub_text
from app.discovery.disputes import COMMENT_MAX_CHARS, DisputeDesk
from app.discovery.feedback import DraftSources
from app.discovery.limits import local_day
from app.discovery.policy import decisions as journal
from app.discovery.policy import mention_check
from app.discovery.policy import registers as register_store
from app.discovery.policy.catalogue import CATALOGUE
from app.discovery.policy.gnews import query_journal
from app.discovery.policy.topic_level import TopicRefused
from app.discovery.refusal_pause import InputPaused
from app.discovery.shadow import ShadowDesk, gate_metrics
from app.security_audit import (
    EVENT_CATALOG_REBUILD_REQUESTED,
    EVENT_CATALOG_SITE_EXCLUDED,
    EVENT_CATALOG_SITE_RESTORED,
    EVENT_CATALOG_SOURCE_ADDED,
    EVENT_CATALOG_SOURCE_REJECTED,
    EVENT_DISCOVERY_MODE_SET,
    EVENT_DISCOVERY_SWITCH_SET,
    EVENT_POLICY_MENTION_DECIDED,
    EVENT_POLICY_SYNC_ACCEPTED,
    EVENT_PUBLISHER_REFUSED,
    EVENT_TOPIC_BRIEF_DECIDED,
    EVENT_TOPIC_DISPUTE_DECIDED,
    EVENT_TOPIC_DISPUTED,
    OUTCOME_SUCCESS,
    record_event,
)
from app.service import AINewsService

# The refusal of a topic by level T, as the save of a v1 plan answers it
# (`app/api/settings.py`): `detail` the moderator's sentence, `refusal` the
# category, its reason in both languages and the number of the decision.
CODE_TOPIC_REFUSED = "topic_refused"
# A field of a brief outside its limits, as `BriefFieldError` names it: refused,
# never cut (`app/discovery/brief.py`).
CODE_BRIEF_INVALID = "brief_invalid"
# The owner's topic input waits out the pause of POL-08 (`app/discovery/
# refusal_pause.py`); the answer says until when, so the window can say it.
CODE_INPUT_PAUSED = "topic_input_paused"
COMMENT_REQUIRED_DETAIL = "a comment is required to reject or return a topic"
# The largest key SQLite keeps, a signed 64-bit INTEGER. A number past it in a
# path or a query reached the driver as an `OverflowError` -- a 500, not the
# answer of a row that is not there (G-S2, finding I-5): every integer key of
# these routes is bounded, and anything outside is a malformed request (422),
# answered after the route's gate like every other. Each route has a `Path` of
# its own: FastAPI writes the parameter's name into the object it is given.
ROW_ID_MAX = 2**63 - 1
# The administrator's window of the shadow's comparisons (step DS-3.8b): two
# weeks to today by default -- a client's shadow (R-D16) -- a year at most.
SHADOW_WINDOW_DAYS = 14
SHADOW_WINDOW_MAX_DAYS = 366

router = APIRouter()


def discovery_available(settings: Settings = Depends(get_settings)) -> None:
    """`409 discovery_disabled` while `DISCOVERY_ENABLED` is off (plan §2.4).

    Declared on a route after its gate, so the gate answers first. The name
    has no `_auth` suffix on purpose: it is a switch, not a gate of the access
    matrix (`tests/test_auth_matrix.py`).
    """

    if not settings.discovery_enabled:
        raise moderation_error(modes.DISCOVERY_DISABLED_DETAIL)


def _one_owner(scope: OwnerScope) -> str:
    """The one owner a request is about: a brief belongs to somebody, `?owner=all` names nobody."""

    if scope.all or not scope.viewing:
        raise moderation_error("topics are described and read for one owner")
    return str(scope.viewing)


def _stamp(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment is not None else None


def _refused(exc: TopicRefused, service: AINewsService, owner: str) -> JSONResponse:
    # The fifth refusal within 24 hours also pauses the input: the window says
    # so at once instead of after the next description (POL-08).
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={
            "detail": str(exc),
            "code": CODE_TOPIC_REFUSED,
            "refusal": exc.public(),
            "input_paused_until": _stamp(service.briefs.paused_until(owner)),
        },
    )


def _paused(exc: InputPaused) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={"detail": str(exc), "code": CODE_INPUT_PAUSED, "paused_until": _stamp(exc.until)},
    )


def _brief_invalid(exc: BriefFieldError) -> ModerationError:
    error = moderation_error(str(exc))
    error.status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    error.code = CODE_BRIEF_INVALID
    return error


def _journal(
    service: AINewsService,
    request: Request,
    auth: AuthContext,
    event: str,
    *,
    outcome: str = OUTCOME_SUCCESS,
    target: str | None = None,
    reason: str | None = None,
    payload: dict[str, object],
) -> None:
    record_event(
        service.db,
        event,
        outcome,
        account_id=auth.account_id,
        target_account_id=target,
        auth_method=auth.auth_method,
        session_id=auth.session_id,
        ip=client_ip(request),
        user_agent=user_agent(request),
        reason=reason,
        payload=payload,
    )


def _parsed(parsed: ParsedBrief) -> dict[str, object]:
    draft = parsed.draft
    return {
        "draft": {
            "level": draft.level,
            "source_text": draft.source_text,
            "fields": draft.fields,
            "notes": list(draft.notes),
            "parsed_by": draft.parsed_by,
            "channel_mix": draft.channel_mix,
        },
        "verdict": moderator_verdict(
            parsed.verdict.outcome, parsed.verdict.primary, parsed.verdict.conditions, catalogue=CATALOGUE
        ),
    }


def _limits() -> dict[str, int]:
    return {
        "source_min_chars": SOURCE_MIN_CHARS,
        "source_max_chars": SOURCE_MAX_CHARS,
        "answers_max": MAX_ANSWERS,
        "answer_max_chars": ANSWER_MAX_CHARS,
        "dispute_comment_max_chars": COMMENT_MAX_CHARS,
    }


def _admin_comments(service: AINewsService, owner: str) -> dict[str, dict[int, str | None]]:
    """The administrator's newest comment on each version of each brief of one owner, by topic and version."""

    found: dict[str, dict[int, str | None]] = {}
    for row in reversed(journal.journal_rows(service.db, account_id=owner, kind=journal.KIND_ADMIN_DECISION, limit=500)):
        if row["topic_slug"] is not None and row["brief_version"] is not None:
            found.setdefault(str(row["topic_slug"]), {})[int(row["brief_version"])] = row["comment"]
    return found


def _queue_size(service: AINewsService) -> int:
    return len(service.briefs.awaiting_decision()) + len(DisputeDesk(service).open_disputes())


# --- the owner ----------------------------------------------------------------------------------


@router.get("/api/moderation/discovery")
def discovery_overview(
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """The cabinet «Тематики» of v2 for one owner: the niche, the topics, the disputes -- or that it is off.

    In the owner's effective mode `off` the cabinet is not shown (step 1.8):
    the answer says so and carries nothing else of v2. The administrator's
    queue is counted whatever their own mode: the moderators' topics wait for
    them either way.
    """

    owner = _one_owner(scope)
    mode = modes.mode_for(service, owner)
    payload: dict[str, object] = {
        "mode": mode,
        "available": mode != modes.MODE_OFF,
        # I-D11: while a mandatory register is stale no topic comes out
        # «разрешено» -- every one waits for the administrator, and the
        # cabinet says so as a wait, not as a refusal.
        "registers_fresh": service.register_freshness.fresh(),
        "policy_version": CATALOGUE.version,
        "limits": _limits(),
    }
    if scope.is_admin:
        payload["queue"] = _queue_size(service)
    if mode == modes.MODE_OFF:
        return payload
    briefs = service.briefs.all_versions(owner)
    comments = _admin_comments(service, owner)
    cards = {slug: brief_card(versions, admin_comments=comments.get(slug), catalogue=CATALOGUE) for slug, versions in briefs.items()}
    desk = DisputeDesk(service)
    payload.update(
        {
            "niche": cards.pop(NICHE_SLUG, None),
            "topics": sorted(cards.values(), key=lambda card: str(card["topic_slug"])),
            "disputes": [dispute_view(dispute) for dispute in desk.for_owner(owner)],
            "dispute_usage": desk.usage(owner),
            # POL-08: the window shows a line instead of the field until then.
            "input_paused_until": _stamp(service.briefs.paused_until(owner)),
        }
    )
    return payload


@router.post("/api/moderation/discovery/briefs/parse", response_model=None)
def discovery_parse_brief(
    payload: BriefParseRequest,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
) -> dict[str, object] | JSONResponse:
    """The owner's words as a card: L1 and the two votes of level T, the owner's mode naming the payer (plan §2.6)."""

    owner = _one_owner(scope)
    try:
        parsed = service.briefs.parse(
            owner,
            level=payload.level,
            source_text=payload.source_text,
            actor=scope.auth.audit_actor,
            topic_slug=None if payload.level == LEVEL_NICHE else payload.topic_slug,
            answers=payload.answers,
        )
    except TopicRefused as exc:
        return _refused(exc, service, owner)
    except InputPaused as exc:
        return _paused(exc)
    except BriefFieldError as exc:
        raise _brief_invalid(exc) from exc
    except ValueError as exc:
        # `DiscoveryOff`, a spent month (`BudgetExhausted`), a malformed slug.
        raise moderation_error(str(exc)) from exc
    return _parsed(parsed)


@router.post("/api/moderation/discovery/briefs", response_model=None)
def discovery_save_brief(
    payload: BriefSaveRequest,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
) -> dict[str, object] | JSONResponse:
    """A new version of a brief with its own verdict (POL-05); a refusal saves nothing (POL-03)."""

    owner = _one_owner(scope)
    try:
        saved = service.briefs.save(
            owner,
            level=payload.level,
            source_text=payload.source_text,
            fields=payload.fields,
            actor=scope.auth.audit_actor,
            topic_slug=None if payload.level == LEVEL_NICHE else payload.topic_slug,
            origin=payload.origin,
            parsed_by=payload.parsed_by,
        )
    except TopicRefused as exc:
        return _refused(exc, service, owner)
    except InputPaused as exc:
        return _paused(exc)
    except BriefFieldError as exc:
        raise _brief_invalid(exc) from exc
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    # A version allowed out may start the topic's catalogue (step DS-2.8).
    service.source_catalog.wake()
    return {"version": brief_version_view(saved, catalogue=CATALOGUE)}


@router.get("/api/moderation/discovery/briefs/{topic_slug}")
def discovery_brief_versions(
    topic_slug: str,
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """Every version of one brief of the owner, newest first, for the window of the topic and its history."""

    owner = _one_owner(scope)
    versions = service.briefs.versions(owner, topic_slug)
    if not versions:
        raise moderation_error("brief not found")
    comments = _admin_comments(service, owner).get(topic_slug, {})
    return {
        **brief_card(versions, admin_comments=comments, catalogue=CATALOGUE),
        "history": [
            brief_version_view(version, admin_comment=comments.get(version.version), catalogue=CATALOGUE)
            for version in reversed(versions)
        ],
    }


@router.post("/api/moderation/discovery/disputes")
def discovery_dispute(
    payload: DisputeRequest,
    request: Request,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """«Оспорить»: a refusal of the owner's, by its number -- once per refusal, three a month (POL-06)."""

    owner = _one_owner(scope)
    desk = DisputeDesk(service)
    try:
        dispute = desk.open(owner, payload.decision_id, actor=scope.auth.audit_actor, comment=payload.comment)
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    _journal(
        service,
        request,
        scope.auth,
        EVENT_TOPIC_DISPUTED,
        target=owner,
        payload={
            "dispute": dispute.dispute_id,
            "refusal": dispute.refusal_id,
            "category": dispute.category,
            "topic": dispute.refusal.get("topic_slug"),
        },
    )
    return {"dispute": dispute_view(dispute, catalogue=CATALOGUE), "dispute_usage": desk.usage(owner)}


# --- the owner: the catalogue of a topic's sources (step DS-2.8) ----------------------------------


def _catalog_topic(service: AINewsService, scope: OwnerScope, topic_slug: str) -> tuple[str, str]:
    """The owner and the slug of a topic they have a brief for: another owner's is `404 not_found` (I-D1)."""

    owner = _one_owner(scope)
    try:
        return owner, service.source_catalog.require_topic(owner, topic_slug)
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc


def _catalog(service: AINewsService, owner: str, slug: str) -> dict[str, object]:
    return catalog_view(service.source_catalog.view(owner, slug))


@router.get("/api/moderation/discovery/catalog/{topic_slug}")
def discovery_catalog(
    topic_slug: str,
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """A topic's catalogue: its build, its sources and why each is there, the excluded sites, the limits, the rebuild's price."""

    owner, slug = _catalog_topic(service, scope, topic_slug)
    return {"catalog": _catalog(service, owner, slug), "mode": modes.mode_for(service, owner)}


@router.post("/api/moderation/discovery/catalog/{topic_slug}/sources")
def discovery_catalog_add_source(
    topic_slug: str,
    payload: CatalogSourceRequest,
    request: Request,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """«Добавить свой»: a site or a section as a candidate, checked by the job; ten a day a topic, forty sources at most."""

    owner, slug = _catalog_topic(service, scope, topic_slug)
    try:
        source, added = service.source_catalog.add_source(owner, slug, payload.address, actor=scope.auth.audit_actor)
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    if added:
        _journal(
            service,
            request,
            scope.auth,
            EVENT_CATALOG_SOURCE_ADDED,
            target=owner,
            payload={"topic": slug, "source": source.id, "site": source.host, "address": source.url},
        )
    return {"source": catalog_source_view(source), "added": added, "catalog": _catalog(service, owner, slug)}


@router.post("/api/moderation/discovery/catalog/{topic_slug}/sources/{source_id}/reject")
def discovery_catalog_reject_source(
    topic_slug: str,
    request: Request,
    source_id: int = Path(ge=1, le=ROW_ID_MAX),
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """«Не подходит»: the source leaves the catalogue for good; a build does not bring it back."""

    owner, slug = _catalog_topic(service, scope, topic_slug)
    try:
        source = service.source_catalog.reject_source(owner, slug, source_id, actor=scope.auth.audit_actor)
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    _journal(
        service,
        request,
        scope.auth,
        EVENT_CATALOG_SOURCE_REJECTED,
        target=owner,
        payload={"topic": slug, "source": source.id, "site": source.host, "origin": source.origin},
    )
    return {"source": catalog_source_view(source), "catalog": _catalog(service, owner, slug)}


@router.post("/api/moderation/discovery/catalog/{topic_slug}/excluded")
def discovery_catalog_exclude_site(
    topic_slug: str,
    payload: CatalogExcludeRequest,
    request: Request,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """«Исключить сайт»: nothing of the site for the topic -- or, `scope: niche`, for every topic of the niche."""

    owner, slug = _catalog_topic(service, scope, topic_slug)
    try:
        excluded, left = service.source_catalog.exclude_site(
            owner, slug, payload.address, niche=payload.scope == "niche", actor=scope.auth.audit_actor
        )
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    _journal(
        service,
        request,
        scope.auth,
        EVENT_CATALOG_SITE_EXCLUDED,
        target=owner,
        payload={"topic": slug, "scope": payload.scope, "excluded": excluded.id, "site": excluded.host, "sources_left": left},
    )
    return {"excluded": catalog_source_view(excluded), "sources_left": left, "catalog": _catalog(service, owner, slug)}


@router.delete("/api/moderation/discovery/catalog/{topic_slug}/excluded/{source_id}")
def discovery_catalog_restore_site(
    topic_slug: str,
    request: Request,
    source_id: int = Path(ge=1, le=ROW_ID_MAX),
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """The exclusion cancelled (FB-04, FB-07): the sources it took out are checked again."""

    owner, slug = _catalog_topic(service, scope, topic_slug)
    try:
        removed, back = service.source_catalog.restore_site(owner, slug, source_id, actor=scope.auth.audit_actor)
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    _journal(
        service,
        request,
        scope.auth,
        EVENT_CATALOG_SITE_RESTORED,
        target=owner,
        payload={
            "topic": slug,
            "scope": "niche" if removed.niche else "topic",
            "excluded": removed.id,
            "site": removed.host,
            "sources_back": back,
        },
    )
    return {"restored": catalog_source_view(removed), "sources_back": back, "catalog": _catalog(service, owner, slug)}


@router.post("/api/moderation/discovery/catalog/{topic_slug}/rebuild")
def discovery_catalog_rebuild(
    topic_slug: str,
    payload: CatalogRebuildRequest,
    request: Request,
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """A rebuild at the price the window showed (R-D21): only after the brief's sources, geography, languages or breadth changed."""

    owner, slug = _catalog_topic(service, scope, topic_slug)
    try:
        record = service.source_catalog.request_rebuild(
            owner, slug, confirmed_micros=rub_micros(payload.price_rub), actor=scope.auth.audit_actor
        )
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    _journal(
        service,
        request,
        scope.auth,
        EVENT_CATALOG_REBUILD_REQUESTED,
        target=owner,
        payload={
            "topic": slug,
            "build": record.build,
            "brief_version": record.brief_version,
            "price_rub": rub_text(record.price_micros),
        },
    )
    return {"catalog": _catalog(service, owner, slug)}


# --- the owner: the shadow's blind comparison (step DS-3.8b) -------------------------------------


@router.get("/api/moderation/discovery/shadow")
def discovery_shadow_day(
    post_date: date = Query(alias="date"),
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """The comparison of the owner's post date, built now if it is due -- blind until rated (R-D18):
    no list named, no excerpt, no price; the names and the price come with the rating (R-D48)."""

    owner = _one_owner(scope)
    return shadow_day_view(ShadowDesk(service).day(owner, post_date.isoformat()))


@router.put("/api/moderation/discovery/shadow/{comparison_id}/sources/{source_id}")
def discovery_shadow_label(
    payload: ShadowLabelRequest,
    comparison_id: int = Path(ge=1, le=ROW_ID_MAX),
    source_id: int = Path(ge=1, le=ROW_ID_MAX),
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """The mark of a source -- 2, 1, 0 or none -- and of the same source in the other list; fixed once rated."""

    owner = _one_owner(scope)
    try:
        day = ShadowDesk(service).label(owner, comparison_id, source_id, payload.label, actor=scope.auth.audit_actor)
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    return shadow_day_view(day)


@router.post("/api/moderation/discovery/shadow/{comparison_id}/rating")
def discovery_shadow_rate(
    payload: ShadowRatingRequest,
    comparison_id: int = Path(ge=1, le=ROW_ID_MAX),
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """The choice between the two lists, once, with every source marked; the answer names them and the run's price."""

    owner = _one_owner(scope)
    try:
        day = ShadowDesk(service).rate(owner, comparison_id, payload.choice, actor=scope.auth.audit_actor)
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    return shadow_day_view(day)


# --- the owner: the day of `live` on the desk (step DS-3.7) ---------------------------------------


def _live_day(service: AINewsService, owner: str, post_date: str) -> dict[str, object]:
    """`DiscoveryDesk.day_view` with the topic's names and the moments in local time (`live_day_view`, step DS-4.3)."""

    return live_day_view(service, owner, post_date)


@router.get("/api/moderation/discovery/day")
def discovery_live_day(
    post_date: date = Query(alias="date"),
    scope: OwnerScope = Depends(MODERATOR_SCOPE),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """The owner's day of `live` for a post date: running, a pool, a thin day, no pool -- and which buttons may go."""

    owner = _one_owner(scope)
    return _live_day(service, owner, post_date.isoformat())


@router.post("/api/moderation/discovery/runs/{run_id}/search-again")
def discovery_search_again(
    run_id: str = Path(min_length=1, max_length=64),
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """«Искать заново» (M5): a later attempt of the day's run, the owner's today, two a day; the day after it."""

    owner = _one_owner(scope)
    try:
        run = service.search_day_again(run_id, owner_account_id=owner)
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    return {"run_id": run.run_id, "attempt": run.attempt, "day": _live_day(service, owner, run.post_date)}


@router.post("/api/moderation/discovery/runs/{run_id}/build-anyway")
def discovery_build_anyway(
    run_id: str = Path(min_length=1, max_length=64),
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """«Собрать всё равно» (`12` Д3): the day's draft from the run's thin issue, as it is; one a day."""

    owner = _one_owner(scope)
    try:
        result = service.build_day_anyway(run_id, owner_account_id=owner, actor=scope.auth.audit_actor)
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    return {
        **result,
        "previous_draft_id": result.get("previous_draft_id") or None,
        "message": f"daily draft for {result['post_date']} is built from the search's few stories and queued for moderation",
    }


# --- the owner: the sources of a draft of the search (step DS-4.2) -------------------------------------
#
# A draft the pool of a run wrote, in its owner's effective `live`
# (`app/discovery/feedback.py`): «Не по теме…» with its reason and «Отменить»,
# «Исключить сайт…», «Добавить в каталог», «Перегенерировать без отмеченных».
# Each answers with the draft's field `discovery` as the desk then reads it.
# Another owner's draft -- or a mark of another issue -- is `404 not_found`.


def _draft_sources(service: AINewsService, sources: DraftSources) -> dict[str, object]:
    return {"draft_id": sources.draft_id, "discovery": service.discovery_feedback.view_of(sources)}


@router.post("/api/moderation/discovery/drafts/{draft_id}/marks")
def discovery_mark_source(
    payload: SourceMarkRequest,
    draft_id: str = Path(min_length=1, max_length=64),
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """«Не по теме…» on a source of the owner's draft, with its reason (FB-03); the first mark in force on it stands."""

    owner = _one_owner(scope)
    try:
        sources = service.discovery_feedback.mark(
            owner, draft_id, payload.url, payload.reason, note=payload.note, actor=scope.auth.audit_actor
        )
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    return _draft_sources(service, sources)


@router.delete("/api/moderation/discovery/drafts/{draft_id}/marks/{mark_id}")
def discovery_withdraw_mark(
    draft_id: str = Path(min_length=1, max_length=64),
    mark_id: int = Path(ge=1, le=ROW_ID_MAX),
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """«Отменить»: the mark stops counting; its row stays with who withdrew it and when."""

    owner = _one_owner(scope)
    try:
        sources = service.discovery_feedback.withdraw(owner, draft_id, mark_id, actor=scope.auth.audit_actor)
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    return _draft_sources(service, sources)


@router.post("/api/moderation/discovery/drafts/{draft_id}/excluded")
def discovery_exclude_source_site(
    payload: SourceExcludeRequest,
    request: Request,
    draft_id: str = Path(min_length=1, max_length=64),
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """«Исключить сайт…» of a source: the catalogue's exclusion of its site from the run's topic or the niche (FB-04)."""

    owner = _one_owner(scope)
    try:
        sources, excluded, left = service.discovery_feedback.exclude(
            owner, draft_id, payload.url, payload.scope, actor=scope.auth.audit_actor
        )
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    _journal(
        service,
        request,
        scope.auth,
        EVENT_CATALOG_SITE_EXCLUDED,
        target=owner,
        payload={
            "topic": sources.topic, "scope": payload.scope, "excluded": excluded.id, "site": excluded.host,
            "sources_left": left, "draft": draft_id,
        },
    )
    return {**_draft_sources(service, sources), "site": excluded.host, "sources_left": left}


@router.post("/api/moderation/discovery/drafts/{draft_id}/catalog")
def discovery_add_source_site(
    payload: SourceCatalogRequest,
    request: Request,
    draft_id: str = Path(min_length=1, max_length=64),
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """«Добавить в каталог»: the site of a source outside the catalogue, as «Добавить свой» takes it (R-D21's limits)."""

    owner = _one_owner(scope)
    try:
        sources, source, added = service.discovery_feedback.add_to_catalog(
            owner, draft_id, payload.url, actor=scope.auth.audit_actor
        )
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    if added:
        _journal(
            service,
            request,
            scope.auth,
            EVENT_CATALOG_SOURCE_ADDED,
            target=owner,
            payload={"topic": sources.topic, "source": source.id, "site": source.host, "address": source.url, "draft": draft_id},
        )
    return {**_draft_sources(service, sources), "site": source.host, "added": added}


@router.post("/api/moderation/discovery/drafts/{draft_id}/regenerate")
def discovery_regenerate_without_marked(
    payload: ModerationActionRequest,
    draft_id: str = Path(min_length=1, max_length=64),
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """«Перегенерировать без отмеченных» (FB-09): a new version from the same pool, the marked sources left out, no search."""

    owner = _one_owner(scope)
    request_id = payload.request_id or f"web-regenerate-without-{time_ns()}"
    try:
        result = service.regenerate_without_marked(
            draft_id, owner_account_id=owner, request_id=request_id, actor=scope.auth.audit_actor,
            comment_text=payload.comment_text,
        )
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    return {
        "draft_id": draft_id,
        "request_id": request_id,
        "action": "regenerate",
        "state": result["state"],
        "effective_draft_id": result["effective_draft_id"],
        "message": "action 'regenerate' completed without the marked sources",
    }


# --- the administrator: the queue and the decisions ---------------------------------------------


@router.get("/api/admin/discovery/queue")
def admin_discovery_queue(
    auth: AuthContext = Depends(admin_auth),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """Every owner's versions awaiting a decision and open disputes, with everything the journal holds on them."""

    items: list[dict[str, object]] = []
    for version in service.briefs.awaiting_decision():
        verdict_id = journal.latest_verdict_id(service.db, version.account_id, version.topic_slug, version.version)
        in_force = service.briefs.in_force(version.account_id, version.topic_slug)
        items.append(
            {
                "kind": "brief",
                "owner": owner_label(service, version.account_id),
                "version": brief_version_view(
                    version,
                    admin=True,
                    decision=journal.find_decision(service.db, verdict_id) if verdict_id else None,
                    # A version in force the gates of its plan sent back (`07` §1.2):
                    # why it is here, the gates' codes and when -- the administrator's alone.
                    hold=journal.latest_hold(service.db, version.account_id, version.topic_slug, version.version),
                    catalogue=CATALOGUE,
                ),
                "in_force": brief_version_view(in_force, admin=True, catalogue=CATALOGUE) if in_force else None,
                "changes": brief_changes(in_force.brief, version.brief) if in_force else [],
            }
        )
    for dispute in DisputeDesk(service).open_disputes():
        items.append(
            {
                "kind": "dispute",
                "owner": owner_label(service, dispute.account_id),
                "dispute": dispute_view(dispute, admin=True, catalogue=CATALOGUE),
            }
        )
    return {
        "items": items,
        "count": len(items),
        "conditions": [
            {"code": condition.code, "label_ru": condition.label_ru, "label_en": condition.label_en, "rule_ru": condition.rule_ru}
            for condition in CATALOGUE.conditions
        ],
        "final_categories": list(CATALOGUE.final_refusal_codes),
    }


@router.post("/api/admin/discovery/briefs/{account_id}/{topic_slug}/{version}/decision")
def admin_decide_brief(
    account_id: str,
    topic_slug: str,
    payload: BriefDecisionRequest,
    request: Request,
    version: int = Path(ge=1, le=ROW_ID_MAX),
    auth: AuthContext = Depends(admin_auth),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """Approve (with the catalogue's conditions), return for changes or reject one version awaiting a decision."""

    comment = " ".join((payload.comment or "").split()) or None
    if payload.decision != "approve" and comment is None:
        # The moderator reads why (`12` (в4)): a rejection or a return without a word is no answer.
        raise moderation_error(COMMENT_REQUIRED_DETAIL)
    try:
        decided = service.briefs.decide(
            account_id,
            topic_slug,
            version,
            decision=payload.decision,
            actor=auth.audit_actor,
            conditions=payload.conditions,
            comment=comment,
        )
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    service.source_catalog.wake()
    _journal(
        service,
        request,
        auth,
        EVENT_TOPIC_BRIEF_DECIDED,
        target=account_id,
        payload={
            "topic": topic_slug,
            "version": version,
            "decision": payload.decision,
            "category": decided.primary_code,
            "conditions": list(decided.conditions) if payload.decision == "approve" else [],
        },
    )
    return {"version": brief_version_view(decided, admin=True, catalogue=CATALOGUE)}


@router.post("/api/admin/discovery/disputes/{dispute_id}/decision")
def admin_decide_dispute(
    dispute_id: str,
    payload: DisputeDecisionRequest,
    request: Request,
    auth: AuthContext = Depends(admin_auth),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """«Отказ верен» (`uphold`) or «Отказ ошибочен» (`overturn`, never for a final category or a rubric of v1)."""

    try:
        decided = DisputeDesk(service).decide(dispute_id, decision=payload.decision, actor=auth.audit_actor, comment=payload.comment)
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    _journal(
        service,
        request,
        auth,
        EVENT_TOPIC_DISPUTE_DECIDED,
        target=decided.account_id,
        payload={
            "dispute": decided.dispute_id,
            "refusal": decided.refusal_id,
            "decision": decided.state,
            "category": decided.category,
        },
    )
    return {"dispute": dispute_view(decided, admin=True, catalogue=CATALOGUE)}


# --- the administrator: modes and the switch ----------------------------------------------------


def _mode_row(service: AINewsService, account) -> dict[str, object]:
    account_id = str(account["account_id"])
    return {
        "account_id": account_id,
        "login": str(account["login"]),
        "display_name": account["display_name"],
        "role": str(account["role"]),
        "stored_mode": modes.read_stored_mode(service, account_id),
        "effective_mode": modes.mode_for(service, account_id),
    }


def _modes(service: AINewsService, settings: Settings) -> dict[str, object]:
    return {
        "discovery_enabled": bool(settings.discovery_enabled),
        "live_enabled": bool(settings.discovery_live_enabled),
        # `live` may be stored for anybody since level P stands (step 4.4b,
        # R-D27); for anybody but the administrator it acts as the shadow
        # while `live_enabled` is off (`effective_mode`).
        "live_available": True,
        "switch": modes.switch_state(service),
        "owners": [_mode_row(service, account) for account in service.db.list_accounts()],
    }


@router.get("/api/admin/discovery/modes")
def admin_discovery_modes(
    auth: AuthContext = Depends(admin_auth),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    return _modes(service, settings)


@router.put("/api/admin/discovery/modes/{account_id}")
def admin_set_discovery_mode(
    account_id: str,
    payload: DiscoveryModeRequest,
    request: Request,
    auth: AuthContext = Depends(admin_auth),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """An owner's stored mode, `live` included since level P stands (step 4.4b, R-D27).

    What acts is the effective mode (`app/discovery/modes.py`): a stored
    `live` of anybody but the administrator is the shadow while
    `DISCOVERY_LIVE_ENABLED` is off.
    """

    account = service.db.find_account(account_id)
    if account is None:
        raise moderation_error("account not found")
    previous = modes.read_stored_mode(service, account_id)
    modes.store_mode(service, account_id, payload.mode, by=auth.audit_actor)
    service.source_catalog.wake()
    _journal(
        service,
        request,
        auth,
        EVENT_DISCOVERY_MODE_SET,
        target=account_id,
        payload={"mode": payload.mode, "previous": previous},
    )
    return {"owner": _mode_row(service, account), **_modes(service, settings)}


@router.put("/api/admin/discovery/switch")
def admin_set_discovery_switch(
    payload: DiscoverySwitchRequest,
    request: Request,
    auth: AuthContext = Depends(admin_auth),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """The switch of new paid steps of v2, without a deploy; what was paid for is still looked after (plan §2.4)."""

    previous = modes.switch_is_on(service)
    modes.store_switch(service, payload.enabled, by=auth.audit_actor)
    service.source_catalog.wake()
    _journal(
        service,
        request,
        auth,
        EVENT_DISCOVERY_SWITCH_SET,
        payload={"enabled": payload.enabled, "previous": previous},
    )
    return _modes(service, settings)


# --- the administrator: the journals of the policy (open whatever `DISCOVERY_ENABLED` says) -----


@router.get("/api/admin/discovery/decisions")
def admin_policy_decisions(
    auth: AuthContext = Depends(admin_auth),
    service: AINewsService = Depends(get_service),
    account: str | None = Query(default=None, max_length=64),
    topic: str | None = Query(default=None, max_length=64),
    kind: str | None = Query(default=None, max_length=32),
    before: int | None = Query(default=None, ge=1, le=ROW_ID_MAX),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, object]:
    """The journal of decisions on topics, whole: votes, `rationale_admin`, dictionary hits, the input kept 90 days."""

    rows = journal.journal_rows(service.db, account_id=account, topic_slug=topic, kind=kind, before_id=before, limit=limit)
    return {
        "items": [{**(journal_row(row) or {}), "category": category_card(row.get("primary_code"))} for row in rows],
        "next_before": rows[-1]["id"] if len(rows) == limit else None,
    }


@router.get("/api/admin/discovery/registers")
def admin_policy_registers(
    auth: AuthContext = Depends(admin_auth),
    service: AINewsService = Depends(get_service),
    settings: Settings = Depends(get_settings),
    register: str | None = Query(default=None, max_length=40),
    before: int | None = Query(default=None, ge=1, le=ROW_ID_MAX),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, object]:
    """The registers: on or off, fresh or stale (I-D11), their synchronisations newest first."""

    runs = register_store.sync_runs(service.db, register=register, before_id=before, limit=limit)
    freshness = service.register_freshness
    return {
        "sync_enabled": bool(settings.policy_sync_enabled),
        "freshness": freshness.snapshot(),
        "last_success": {code: freshness.last_success(code) for code in freshness.registers},
        "registers": [
            {"code": item.code, "title_ru": item.title_ru, "title_en": item.title_en, "mandatory": item.mandatory}
            for item in CATALOGUE.registers
        ],
        "runs": runs,
        "next_before": runs[-1]["id"] if len(runs) == limit else None,
    }


@router.post("/api/admin/discovery/registers/runs/{run_id}/accept")
def admin_accept_register_run(
    request: Request,
    run_id: int = Path(ge=1, le=ROW_ID_MAX),
    auth: AuthContext = Depends(admin_auth),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """Accept a refused list as a real shrink: the next synchronisation measures against it and is due now."""

    try:
        accepted = register_store.accept_refused(service.db, run_id)
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    service.discovery_job.request_sync(accepted.register)
    _journal(
        service,
        request,
        auth,
        EVENT_POLICY_SYNC_ACCEPTED,
        payload={
            "run": accepted.run_id,
            "register": accepted.register,
            "reason": accepted.reason,
            "entries": accepted.entries_in_force,
            "previous": accepted.previous_in_force,
            "repeated": accepted.already,
        },
    )
    return {
        "run_id": accepted.run_id,
        "register": accepted.register,
        "accepted_at": accepted.accepted_at,
        "already": accepted.already,
        "sync_enabled": bool(service.settings.policy_sync_enabled),
    }


@router.post("/api/admin/discovery/publisher-refusals")
def admin_refuse_publisher(
    payload: PublisherRefusalRequest,
    request: Request,
    auth: AuthContext = Depends(admin_auth),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """A publisher's refusal (`/bot`): the site into the manual register, and at once out of the search file and the catalogues.

    `dry_run` answers what it would drop and changes nothing: no row, no event.
    """

    try:
        refusal = publishers.refuse_publisher(
            service, payload.address, actor=auth.audit_actor, note=payload.note, dry_run=payload.dry_run
        )
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    if refusal.dry_run:
        return {
            "address": refusal.address,
            "kind": refusal.kind,
            "already": refusal.already,
            "dropped": dict(refusal.dropped),
            "sources_refused": refusal.sources,
            "dry_run": True,
        }
    _journal(
        service,
        request,
        auth,
        EVENT_PUBLISHER_REFUSED,
        payload={
            "address": refusal.address,
            "kind": refusal.kind,
            "already": refusal.already,
            "texts": int(refusal.dropped.get("texts", 0)),
            "candidates": int(refusal.dropped.get("candidates", 0)),
            "sources": refusal.sources,
        },
    )
    return {
        "address": refusal.address,
        "kind": refusal.kind,
        "already": refusal.already,
        "dropped": dict(refusal.dropped),
        "sources_refused": refusal.sources,
        "dry_run": False,
    }


@router.get("/api/admin/discovery/shadow")
def admin_discovery_shadow(
    auth: AuthContext = Depends(admin_auth),
    available: None = Depends(discovery_available),
    service: AINewsService = Depends(get_service),
    owner: str | None = Query(default=None, max_length=64),
    date_from: date | None = Query(default=None, alias="from"),
    date_to: date | None = Query(default=None, alias="to"),
) -> dict[str, object]:
    """The owners' comparisons of the shadow and gate G-S3 over a window of post dates -- two weeks to today
    by default -- for everybody or one owner (`?owner=`): P@k of v2 with its Wilson interval, the coverage of
    the marks, the sign test of the ratings (R-D17). Which list is which, and the price, only once rated."""

    if owner is not None and service.db.find_account(owner) is None:
        raise moderation_error("owner not found")
    last = date_to or date.fromisoformat(local_day(service.settings.timezone))
    first = date_from or last - timedelta(days=SHADOW_WINDOW_DAYS - 1)
    if first > last or (last - first).days >= SHADOW_WINDOW_MAX_DAYS:
        raise moderation_error(f"shadow window must run forwards and span at most {SHADOW_WINDOW_MAX_DAYS} days")
    metrics = gate_metrics(service.db, date_from=first, date_to=last, owner=owner)
    for entry in metrics["by_topic"]:
        entry["owner"] = owner_label(service, str(entry.pop("account_id")))
    comparisons = ShadowDesk(service).listing(date_from=first, date_to=last, owner=owner)
    return {
        "from": first.isoformat(),
        "to": last.isoformat(),
        "owner": owner_label(service, owner) if owner else None,
        "metrics": metrics,
        "comparisons": [shadow_admin_row(service, comparison) for comparison in comparisons],
    }


@router.get("/api/admin/discovery/queries")
def admin_discovery_queries(
    auth: AuthContext = Depends(admin_auth),
    service: AINewsService = Depends(get_service),
    account: str | None = Query(default=None, max_length=64),
    channel: str | None = Query(default=None, max_length=32),
    outcome: str | None = Query(default=None, max_length=32),
    before: int | None = Query(default=None, ge=1, le=ROW_ID_MAX),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, object]:
    """The journal of queries -- the GNews of v1 today, the search of v2 from wave 2 -- whole, query text included."""

    rows = query_journal(service.db, account_id=account, channel=channel, outcome=outcome, before_id=before, limit=limit)
    return {"items": rows, "next_before": rows[-1]["id"] if len(rows) == limit else None}


# --- Level P: the administrator's check of a doubtful match of a name (step DS-4.4b) ---------------

# A material of the desk: a daily post by its draft, a digest by its key (`app.material`).
MaterialKind = Literal["post", "digest"]


def _mention_material(service: AINewsService, scope: OwnerScope, kind: str, key: str) -> str:
    """The owner of a material the scope may address -- the administrator for one without -- else `404 not_found`."""

    try:
        owner = mention_check.owner_of(service.db, kind, key)
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    require_own_material(service, scope, owner)
    return str(owner or service.admin_account_id)


@router.get("/api/admin/discovery/mentions")
def admin_mentions_queue(
    auth: AuthContext = Depends(admin_auth),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """Every material whose doubtful match waits -- awaiting moderation, approved or out -- and those out with a
    source a register has excluded since (the owner's decision 5 of the review: listed, not taken down)."""

    return mention_check.queue(service.db, service.post_level.current(), admin_account_id=service.admin_account_id)


@router.get("/api/moderation/mentions/{kind}/{key}")
def material_mentions(
    kind: MaterialKind,
    key: str = Path(max_length=200),
    scope: OwnerScope = Depends(ADMIN_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """A material's doubtful matches, waiting and decided: the entry, where and how the material names it."""

    _mention_material(service, scope, kind, key)
    item = mention_check.describe(
        service.db, service.post_level.current(), kind, key, admin_account_id=service.admin_account_id
    )
    return {"item": item}


@router.post("/api/moderation/mentions/{kind}/{key}")
def decide_mention(
    kind: MaterialKind,
    payload: MentionDecisionRequest,
    request: Request,
    key: str = Path(max_length=200),
    scope: OwnerScope = Depends(ADMIN_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """«Это он/она — поставить пометку» or «Совпадение имён — без пометки»: the material's, in every copy of it."""

    owner = _mention_material(service, scope, kind, key)
    level = service.post_level.current()
    try:
        previous, _material = mention_check.decide(
            service.db, level, kind, key, payload.entry, payload.decision, actor=scope.auth.audit_actor
        )
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    _journal(
        service,
        request,
        scope.auth,
        EVENT_POLICY_MENTION_DECIDED,
        target=owner,
        payload={"material": kind, "key": key, "entry": payload.entry, "decision": payload.decision, "previous": previous},
    )
    item = mention_check.describe(service.db, level, kind, key, admin_account_id=service.admin_account_id)
    return {"item": item}
