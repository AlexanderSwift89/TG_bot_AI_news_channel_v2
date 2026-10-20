"""Response shapes: how a post, a draft, a digest and the pipeline status look on the wire.

Moved out of `build_app()` as written. The functions were closures over
`settings` (the public API origin, the timezone) and `service` (source-link
resolution, the quota in force, the allowed actions), so they became methods
of one object bound to the same two; the router modules read that object from
`app.state`, the routes still inside `build_app()` keep calling it by the old
names. No shape changed: `tests/test_api_shapes.py` pins them.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from datetime import date, datetime

from app.ai_disclosure import ai_disclosure_kind
from app.calendar_logic import digest_window_dates, draft_generation_time
from app.config import Settings
from app.content_generation import digest_headline, generated_by_label
from app.dedup import source_link_language
from app.discovery import modes as discovery_modes
from app.discovery.brief import STATE_ACTIVE, BriefVersion, held_for_review
from app.discovery.catalog import ERROR_SITE_EXCLUDED, CatalogSource, CatalogView, rub_text
from app.discovery.catalog import MAX_EXCLUDED as CATALOG_MAX_EXCLUDED
from app.discovery.catalog import MAX_SOURCES as CATALOG_MAX_SOURCES
from app.discovery.catalog import SEARCH_AWAITING as CATALOG_SEARCH_AWAITING
from app.discovery.catalog import STATE_REFUSED as CATALOG_STATE_REFUSED
from app.discovery.desk import DAY_DETAIL as DISCOVERY_DAY_DETAIL
from app.discovery.desk import DAY_NONE as DISCOVERY_DAY_NONE
from app.discovery.desk import detail_date, issue_view
from app.discovery.disputes import Dispute, overturn_allowed
from app.discovery.limits import local_day
from app.discovery.policy import decisions as journal
from app.discovery.policy import mention_check
from app.discovery.policy.catalogue import CATALOGUE, TIER_RESTRICTED, Catalogue
from app.discovery.policy.topic_level import TOPIC_SUSPENDED_DETAIL
from app.discovery.shadow import DAY_FAILED as SHADOW_DAY_FAILED
from app.discovery.shadow import LIST_V2 as SHADOW_LIST_V2
from app.discovery.shadow import Comparison, ShadowDay, ShadowSource
from app.knowledge import knowledge_record
from app.material import ENTITY_DIGEST, ENTITY_POST, parse_editorial_review, parse_metadata, parse_prompt_logs
from app.policy_marks import material_marks, material_texts, with_marks
from app.service import AINewsService
from app.time_utils import format_local_datetime
from app.topic_plan import EMPTY_PLAN_DETAIL


def digest_window_bounds(week_key: str) -> tuple[str | None, str | None]:
    """Monday-Saturday window a digest covers, as ISO dates.

    A `week_key` written before the Sunday rule, or otherwise unparsable, yields
    `(None, None)` instead of an exception: a card without a readable week still
    has to render its headline.
    """

    try:
        sunday = date.fromisoformat(str(week_key))
        window = digest_window_dates(sunday)
    except (TypeError, ValueError):
        return None, None
    return window[0].isoformat(), sunday.isoformat()


logger = logging.getLogger(__name__)

# The scheduler's line of the release card when it is a day of `live` waiting for the moderator.
STAGE_DISCOVERY_DAY = "discovery_day"


def _scheduler_stage(last_error: str | None, idle: dict[str, str]) -> dict[str, str]:
    """The scheduler's line of the release card: `idle` unless the day failed.

    A plan with no topics is a state of the owner's settings rather than a
    failed run, so it waits like a desk before its window instead of turning
    red (`moderator-empty-topic-plan-v1`; red is for failures,
    `docs/design/material-guide.ru.md`, rule 2). So is a day whose rubric the
    topic policy suspended: a decision, not a breakage (`12` K9). And so is a
    day of Discovery v2 that waits for the moderator -- thin, or without a pool
    under the fallback `thin_day` (step DS-3.6b, `app/discovery/desk.py`).
    """

    if not last_error:
        return idle
    if last_error.startswith(DISCOVERY_DAY_DETAIL):
        # The console words this line from the day it names (`discovery_day`,
        # step DS-4.3): the line is the diagnostic, the code says what it is.
        return {"name": "scheduler", "status": "pending", "result": last_error, "code": STAGE_DISCOVERY_DAY}
    if last_error.startswith((EMPTY_PLAN_DETAIL, TOPIC_SUSPENDED_DETAIL)):
        return {"name": "scheduler", "status": "pending", "result": last_error}
    return {"name": "scheduler", "status": "failed", "result": f"last generation failed: {last_error}"}


def live_day_view(service: AINewsService, owner: str, post_date: str) -> dict[str, object]:
    """The owner's day of `live` (`DiscoveryDesk.day_view`), with the topic's names and the moments in local time.

    The desk's queue reads it (`GET /api/moderation/discovery/day`), and so do
    the release card and the button «Собрать черновик дня» (step DS-4.3): every
    moment of the run and of its stages also as `…_local`, the service's own
    wall clock, the topic's label in both languages. Codes and numbers only.
    """

    view = service.discovery_desk.day_view(owner, post_date)
    topic = view.get("topic")
    editorial = service.editorial_for(owner)
    zone = service.settings.timezone

    def local(value: object) -> str | None:
        return format_local_datetime(datetime.fromisoformat(str(value)), zone) if value else None

    for name in ("cutoff_at", "generate_at"):
        view[f"{name}_local"] = local(view.get(name))
    view["stages"] = [{**stage, "at_local": local(stage.get("at"))} for stage in view.get("stages") or []]
    view["topic_label"] = editorial.topic_label(str(topic)) if topic else None
    view["topic_label_en"] = editorial.topic_label(str(topic), "en") if topic else None
    view["topic_limits"] = [
        {**item, "topic_label": editorial.topic_label(str(item["topic"])), "topic_label_en": editorial.topic_label(str(item["topic"]), "en")}
        for item in view.get("topic_limits") or []
    ]
    return view


class Serializers:
    """The response shapes, bound to the settings and service they read."""

    def __init__(self, settings: Settings, service: AINewsService) -> None:
        self.settings = settings
        self.service = service

    def public_cover_url(self, value: str | None) -> str | None:
        """Absolute URL for a stored cover, relative reference for anything else.

        Covers are kept in the database as `/api/images/<id>` so the rows stay
        portable -- no hostname baked into data that gets backed up and restored.
        The browser cannot use that as-is: in production the console is served
        from the static host while the API answers on another origin, and the
        frontend assigns `image_url` straight to `img.src` without the prefix it
        puts on `fetch`. Left relative, every cover would 404 in production and
        nowhere else, because a single-origin local run resolves it correctly.

        Anything that is not a stored reference -- an external provider URL, a
        legacy `data:` URI, `None` -- passes through untouched.
        """

        if not value or not value.startswith("/api/images/"):
            return value
        return f"{self.settings.public_api_base_url.rstrip('/')}{value}"

    def parse_source_links(self, value: str | None) -> list[dict[str, str]]:
        """Public shape of a source link.

        `title` stays the original headline, `title_en` is its English rendering
        when the original is not English, and `language` lets the page mark a
        Russian-language source for the reader of the English edition.
        """
        links: list[dict[str, str]] = []
        for item in self.service.resolve_source_links_json(value):
            link = {
                "title": item["title"],
                "url": item["url"],
                "language": source_link_language(item),
            }
            title_en = item.get("title_en")
            if title_en:
                link["title_en"] = title_en
            links.append(link)
        return links

    def public_edition(
        self,
        text: str | None,
        source_links: list[dict[str, str]],
        language: str,
        material: tuple[str, str] | None = None,
    ) -> str | None:
        """One language edition of a material as a reader gets it.

        The footnote on an organisation from the registers follows the text
        (`app/policy_marks.py`, decision R-D46): put in here, at output, so the
        site in both languages and the channel showcase carry it however old
        the stored text is, and nobody can edit it away. The registers are the
        ones in force now (level P, step DS-4.4b, POL-07): an entry listed
        after publication marks the post the next time it is shown. A name the
        text matches only doubtfully -- a person, a one-word name -- is
        footnoted when the administrator marked it in `material`, `(kind, key)`
        (`app/discovery/policy/mention_check.py`). A text that names nobody
        comes back as stored, byte for byte.
        """

        if not text:
            return text
        level = self.service.post_level.current()
        register = level
        if material is not None:
            texts, _urls = material_texts(text, source_links)
            register = mention_check.copy_marking(self.service.db, level, material[0], material[1], texts)
        return with_marks(text, material_marks(text, source_links, language=language, register=register))

    def level_p(self, kind: str, key: str, row: object) -> dict[str, object]:
        """What level P says of «Одобрить» for a card (step DS-4.4b).

        Allowed or not, which sources hold it back, and how many doubtful
        matches of a name wait for the administrator -- how many, never whom:
        the names and the excerpts are the administrator's
        (`GET /api/moderation/mentions/{kind}/{key}`).
        """

        material = mention_check.material_level(self.service.db, self.service.post_level.current(), kind, key, row=row)
        return {
            "approve_allowed": material.approvable,
            "excluded_sources": [source.as_dict() for source in material.excluded],
            "mentions_pending": len(material.pending),
        }

    def moderation_label(self, state: str) -> str:
        labels = {
            "awaiting_moderation": "Awaiting decision",
            "approved": "Approved — ready to publish",
            "published": "Published — unpublish available",
            "rejected": "Rejected — reopen available",
            "expired_sla": "SLA expired — reopen available",
            "skipped": "Skipped — reopen available",
            "superseded": "Superseded by regeneration",
        }
        return labels.get(state, state)

    def build_day_summary(self, row: object | None) -> dict[str, str] | None:
        if row is None:
            return None
        metadata = parse_metadata(row["metadata_json"])
        links = self.parse_source_links(row["source_links_json"])
        topic = metadata.get("topic_label") or metadata.get("topic") or "n/a"
        rss_count = metadata.get("rss_count", "n/a")
        gnews_count = metadata.get("gnews_count", "n/a")
        # The share was hard-coded here, so a service running any other ratio -- and
        # every service once the moderator can set one -- reported a quota it was not
        # using. It is read from the setting in force instead, and a fallback names
        # what was actually available rather than only that it happened.
        quota_reason = metadata.get("quota_fallback_reason", "")
        # The quota this material was built under, not the one in force now: the two
        # differ as soon as the moderator changes the setting, and the stored fallback
        # reason belongs to the former. Material generated before the snapshot existed
        # falls back to the current setting.
        try:
            quota_ru = int(str(metadata.get("quota_ru_percent") or self.service.ru_percent))
        except ValueError:
            quota_ru = self.service.ru_percent
        quota_label = f"RU {quota_ru}% / EN {100 - quota_ru}%"
        quota = f"{quota_label} (met)" if not quota_reason else f"{quota_label} (fallback)"
        if quota_reason:
            quota = f"{quota} · {quota_reason[:200]}"
        selected = metadata.get("selected_count") or str(len(links))
        selected_ru = metadata.get("selected_ru")
        if selected_ru is not None:
            quota = (
                f"{quota} · selected RU {selected_ru} / EN {metadata.get('selected_en', '?')}"
                f" · pool RU {metadata.get('pool_ru', '?')} / EN {metadata.get('pool_en', '?')}"
                f" · feed RU {metadata.get('feed_ru', '?')} / EN {metadata.get('feed_en', '?')}"
            )
        sources = f"RSS: {rss_count} · GNews: {gnews_count} · Selected: {selected}"
        warnings = (metadata.get("source_warnings") or "").strip()
        if warnings:
            sources = f"{sources} · {warnings[:240]}"
        # A post now carries only sources relevant to its topic, so a thin day
        # shows fewer than `items_per_post`. Without the reason next to the count
        # that looks like a silent failure, and the moderator cannot tell a quiet
        # day apart from a topic vocabulary that needs widening.
        selection_reason = (metadata.get("topic_selection_reason") or "").strip()
        if selection_reason:
            sources = f"{sources} · {selection_reason[:240]}"
        return {
            "topic": topic,
            "topic_label_en": metadata.get("topic_label_en") or topic,
            "sources": sources,
            "quota": quota,
            # `moderation` keeps the ready-made English label for compatibility;
            # `moderation_state` is the raw key the console localises itself.
            "moderation": self.moderation_label(row["state"]),
            "moderation_state": row["state"],
            # What the search by the topic's description did for this draft --
            # the issue, the ladder, the reason -- in codes the console words in
            # place of `sources` (step DS-4.3); `None` for a draft it had no part in.
            "discovery": issue_view(metadata),
        }

    def build_title(self, text: str | None, language: str = "ru") -> str:
        fallback = "Общий пост дня" if language == "ru" else "Daily story"
        stripped = (text or "").strip()
        line = stripped.splitlines()[0] if stripped else fallback
        line = line.replace("**", "").replace("__", "").replace("`", "").lstrip("# ")
        return line[:140]

    def serialize_post(self, row: object) -> dict[str, object]:
        post_id = row["id"]
        post_date = row["post_date"]
        row_keys = set(row.keys())  # type: ignore[attr-defined]
        body_en = row["body_en"] if "body_en" in row_keys else None
        # Public queries join the source draft so the subtitle can credit the networks.
        metadata = parse_metadata(
            row["draft_metadata_json"] if "draft_metadata_json" in row_keys else None
        )
        content_provider = metadata.get("content_provider")
        image_provider = metadata.get("image_provider")
        image_url = self.public_cover_url(row["image_url"])
        source_links = self.parse_source_links(row["source_links_json"])
        return {
            "id": post_id,
            "draft_id": row["draft_id"],
            "title": self.build_title(row["body_ru"]),
            "title_ru": self.build_title(row["body_ru"]),
            "title_en": self.build_title(body_en, "en") if body_en else None,
            "body_ru": self.public_edition(row["body_ru"], source_links, "ru", (ENTITY_POST, row["draft_id"])),
            "body_en": self.public_edition(body_en, source_links, "en", (ENTITY_POST, row["draft_id"])),
            "image_url": image_url,
            "source_links": source_links,
            "post_date": post_date,
            "published_at": row["created_at"],
            "public_url": f"/news/{post_id}",
            "visibility": row["visibility"],
            "content_provider": content_provider,
            "image_provider": image_provider,
            # Not shown to readers any more (`ai-content-disclosure-v1`): the
            # card ends with the disclosure the page words from the kind below.
            "generated_by": generated_by_label(content_provider, image_provider),
            "ai_disclosure": ai_disclosure_kind(content_provider, image_provider, has_cover=bool(image_url)),
        }

    @staticmethod
    def _owner(row: object, row_keys: set[str]) -> dict[str, str | None] | None:
        """Who owns the material, for the console to label it with.

        `None` when the row was read by a query that does not join the accounts:
        the console then shows no owner rather than a wrong one.
        """

        if "owner_account_id" not in row_keys:
            return None
        return {
            "account_id": row["owner_account_id"],  # type: ignore[index]
            "login": row["owner_login"] if "owner_login" in row_keys else None,  # type: ignore[index]
            "display_name": (
                row["owner_display_name"] if "owner_display_name" in row_keys else None  # type: ignore[index]
            ),
        }

    def _account_owner(self, account_id: str | None) -> dict[str, str | None] | None:
        """The owner record for an account id, for a row read without the join.

        The same three fields `_owner` builds from a joined row, so the console
        labels a digest exactly as it labels a post.
        """

        if not account_id:
            return None
        row = self.service.db.find_account(account_id)
        return {
            "account_id": account_id,
            "login": str(row["login"]) if row is not None else None,
            "display_name": (row["display_name"] if row is not None else None),
        }

    def serialize_draft(self, row: object) -> dict[str, object]:
        row_keys = set(row.keys())  # type: ignore[attr-defined]
        metadata = parse_metadata(row["metadata_json"] if "metadata_json" in row_keys else None)
        visibility = row["publication_visibility"] if "publication_visibility" in row_keys else None
        draft_body_en = row["body_en"] if "body_en" in row_keys else None
        scheduled_publish_at = (
            row["scheduled_publish_at"] if "scheduled_publish_at" in row_keys else None
        )
        # Whose material this is, and what follows from it. The site is the
        # administrator's showcase: a moderator's post never goes on it, so the
        # actions that put it there are withheld here rather than in the browser
        # (`app/state_machine.py::SITE_ACTIONS`).
        owner_account_id = row["owner_account_id"] if "owner_account_id" in row_keys else None
        admin_account_id = self.service.admin_account_id
        site_allowed = (owner_account_id or admin_account_id) == admin_account_id
        source_links = self.parse_source_links(row["source_links_json"])
        # Level P of the topic policy (step DS-4.4b): a source on an address a
        # register excludes, or a doubtful match of a name the administrator
        # has not decided, takes «Одобрить» off the card, as `site_allowed`
        # takes the site's actions (`app/state_machine.py::POLICY_ACTIONS`).
        level_p = self.level_p(ENTITY_POST, row["draft_id"], row)
        actions = self.service.actions_for_publication(
            row["state"],
            visibility,
            scheduled=bool(scheduled_publish_at),
            site_allowed=site_allowed,
            policy_allowed=bool(level_p["approve_allowed"]),
        )
        return {
            "owner": self._owner(row, row_keys),
            "site_allowed": site_allowed,
            "level_p": level_p,
            "draft_id": row["draft_id"],
            "state": row["state"],
            "title": self.build_title(row["body_ru"]),
            "title_en": self.build_title(draft_body_en, "en") if draft_body_en else None,
            "topic": metadata.get("topic"),
            "topic_label": metadata.get("topic_label"),
            "topic_label_en": metadata.get("topic_label_en"),
            "body_ru": row["body_ru"],
            "body_en": draft_body_en,
            "body_length": len(row["body_ru"]),
            "body_en_length": len(draft_body_en or ""),
            "image_url": self.public_cover_url(row["image_url"]),
            "content_provider": metadata.get("content_provider"),
            "image_provider": metadata.get("image_provider"),
            "generated_by": generated_by_label(
                metadata.get("content_provider"), metadata.get("image_provider")
            ),
            "translation_provider": metadata.get("translation_provider"),
            "translation_error": metadata.get("translation_error"),
            "translation_fallback": metadata.get("translation_fallback"),
            "translation_inherited_from": metadata.get("translation_inherited_from"),
            "image_generation_error": metadata.get("image_generation_error"),
            "content_generation_error": metadata.get("content_generation_error"),
            "image_fallback": metadata.get("image_fallback"),
            "image_inherited_from": metadata.get("image_inherited_from"),
            # The prompt behind the cover in force, and who wrote it. The console
            # prefills the edit form from these, so a moderator adjusting a prompt
            # starts from the one that produced what they are looking at.
            "image_prompt": metadata.get("image_prompt"),
            "image_prompt_source": metadata.get("image_prompt_source"),
            # Standing moderator instructions. They survive the action that set
            # them and steer every later review or cover regeneration.
            "text_guidance": metadata.get("moderator_text_guidance"),
            "image_guidance": metadata.get("moderator_image_guidance"),
            "image_prompt_override": metadata.get("moderator_image_prompt"),
            "manual_edit_at": metadata.get("manual_edit_at"),
            "manual_edit_by": metadata.get("manual_edit_by"),
            "manual_edit_count": metadata.get("manual_edit_count"),
            "manual_day_post": metadata.get("manual_day_post") == "true",
            "source_links": source_links,
            # Discovery v2 (step DS-4.2): what each source of a draft the search
            # wrote is, and the owner's marks on it -- `None` for a draft of v1
            # and outside the owner's effective `live`. `source_links` above
            # stays the shape every reader of a draft knows.
            "discovery": self.service.discovery_feedback.draft_view(row, regenerate_allowed="regenerate" in actions),
            "allowed_actions": list(actions),
            "created_at": row["created_at"],
            "moderation_deadline_at": row["moderation_deadline_at"],
            "regenerate_attempts": row["regenerate_attempts"],
            "skip_reason": row["skip_reason"],
            "parent_draft_id": row["parent_draft_id"],
            "scheduled_post_date": row["scheduled_post_date"] if "scheduled_post_date" in row_keys else None,
            # The console renders the moment in service local time and posts it back in
            # the same form, so the browser timezone never enters the round trip.
            "scheduled_publish_at": scheduled_publish_at,
            "scheduled_publish_at_local": format_local_datetime(
                datetime.fromisoformat(str(scheduled_publish_at)) if scheduled_publish_at else None,
                self.settings.timezone,
            ),
            "timezone": self.settings.timezone,
            "prompt_logs": parse_prompt_logs(metadata),
            "editorial_review": parse_editorial_review(metadata),
            # The sheet the author wrote with, or why there was none (`structured-answers-v1`).
            "knowledge": knowledge_record(metadata),
            "publication_id": row["publication_id"] if "publication_id" in row_keys else None,
            "publication_visibility": visibility,
            "publication_post_date": row["publication_post_date"] if "publication_post_date" in row_keys else None,
            # The search a draft of `live` came from -- the banner of a short or
            # thin issue, the chip of the queue (step DS-4.3): codes and numbers.
            "discovery_issue": issue_view(metadata),
        }

    def discovery_day(self, owner: str, last_error: str | None) -> dict[str, object] | None:
        """The owner's day of `live` the release card shows (step DS-4.3), or `None`.

        The day the scheduler's line names when it waits for the moderator,
        else the service's today: the search still running, its pool not yet a
        draft, a thin day, a day without a pool -- with the stages of its run
        and the buttons «Собрать всё равно» and «Искать заново» (`12` Д3), in
        place of the line's English diagnostics. `None` for an owner whose
        effective mode is not `live`, a day that has its draft, a day the
        search did nothing for.
        """

        if discovery_modes.mode_for(self.service, owner) != discovery_modes.MODE_LIVE:
            return None
        post_date = detail_date(last_error) or local_day(self.settings.timezone, self.service.runs.clock())
        try:
            view = live_day_view(self.service, owner, post_date)
        except Exception:  # noqa: BLE001 - the release card stands without the day, which is said in the log
            logger.warning("release card: the day of discovery v2 of an owner could not be read", exc_info=True)
            return None
        if view.get("state") == DISCOVERY_DAY_NONE or view.get("has_draft"):
            return None
        return view

    def load_pipeline_status(
        self, run_id: str, owner_account_id: str | None = None
    ) -> dict[str, object]:
        """Release control for one owner: their newest run, their error, their times.

        Two desks share a calendar now, so "the newest draft" is not a run of
        anybody in particular -- it has to be the newest draft of the owner
        asking. The administrator also sees a row that has no owner yet, which is
        the state of a database between a deploy and the adoption pass
        (`_adopt_ownerless_material`).
        """

        owner = owner_account_id or self.service.admin_account_id
        if owner == self.service.admin_account_id:
            owned = "(owner_account_id = ? OR owner_account_id IS NULL)"
        else:
            owned = "owner_account_id = ?"
        row = self.service.db.conn.execute(
            f"""
            SELECT draft_id, state, image_url, created_at, moderation_deadline_at, scheduled_post_date,
                   scheduled_publish_at, metadata_json, source_links_json
            FROM post_drafts
            WHERE {owned}
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (owner,),
        ).fetchone()
        last_error = self.service.pipeline_error_for(owner)
        publish_time = self.service.editorial_for(owner).publish_time
        discovery_day = self.discovery_day(owner, last_error)
        if row is None:
            window_opens_at = draft_generation_time(
                publish_time, self.settings.draft_lead_time_hours
            ).strftime("%H:%M")
            waiting_result = (
                f"waiting for the draft window that opens at {window_opens_at} "
                f"({self.settings.timezone}); publication at {publish_time}"
            )
            return {
                "run_id": run_id,
                "summary": None,
                "prompt_logs": [],
                "last_error": last_error,
                "discovery_day": discovery_day,
                "stages": [
                    _scheduler_stage(
                        last_error, {"name": "scheduler", "status": "pending", "result": waiting_result}
                    ),
                    {"name": "ingestion", "status": "pending", "result": "no data yet"},
                    {"name": "dedup", "status": "pending", "result": "no data yet"},
                    {"name": "LLM", "status": "pending", "result": "no data yet"},
                    {"name": "image", "status": "pending", "result": "no data yet"},
                    {"name": "moderation", "status": "pending", "result": "no draft queued"},
                    {"name": "publish", "status": "pending", "result": "no approved draft"},
                ],
            }

        publish_row = self.service.db.conn.execute(
            "SELECT created_at FROM published_posts WHERE draft_id = ?",
            (row["draft_id"],),
        ).fetchone()
        moderation_status = "running"
        moderation_result = "awaiting moderator decision"
        if row["state"] == "approved":
            moderation_status = "done"
            moderation_result = "approved before SLA"
        elif row["state"] in {"rejected", "expired_sla", "skipped"}:
            moderation_status = "failed"
            moderation_result = f"{row['state']} -> skipped"
        elif row["state"] == "published":
            moderation_status = "done"
            moderation_result = "approved and published"
        elif row["state"] == "superseded":
            moderation_status = "degraded"
            moderation_result = "superseded by regenerate"

        publish_status = "pending"
        publish_result = "planned for publish_time after approve"
        if owner != self.service.admin_account_id:
            # A moderator has no site: their day is released to the channels they
            # attached, so "has it gone out" is a question about those rows.
            publish_status, publish_result = self._surface_stage(str(row["draft_id"]))
        elif row["scheduled_publish_at"]:
            # A manual moment replaces PUBLISH_TIME for this draft, so the release
            # control must show the time the moderator actually chose.
            local_moment = format_local_datetime(
                datetime.fromisoformat(str(row["scheduled_publish_at"])), self.settings.timezone
            )
            publish_result = f"scheduled by moderator for {local_moment} ({self.settings.timezone})"
        if publish_row is not None:
            publish_status = "done"
            publish_result = f"published at {publish_row['created_at']}"
        elif row["state"] in {"rejected", "expired_sla", "skipped"}:
            publish_status = "skipped"
            publish_result = "publication skipped by moderation outcome"

        metadata = parse_metadata(row["metadata_json"])
        return {
            "run_id": run_id,
            "draft_id": row["draft_id"],
            "scheduled_post_date": row["scheduled_post_date"],
            "scheduled_publish_at": row["scheduled_publish_at"],
            "summary": self.build_day_summary(row),
            "prompt_logs": parse_prompt_logs(metadata),
            "editorial_review": parse_editorial_review(metadata),
            "last_error": last_error,
            "discovery_day": discovery_day,
            "stages": [
                _scheduler_stage(
                    last_error,
                    {
                        "name": "scheduler",
                        "status": "done",
                        "result": f"run planned for {row['scheduled_post_date'] or date.today().isoformat()}",
                    },
                ),
                {"name": "ingestion", "status": "done", "result": "rss/gnews collected"},
                {"name": "dedup", "status": "done", "result": "strict URL + signature check complete"},
                {"name": "LLM", "status": "done", "result": "draft generated"},
                {
                    "name": "image",
                    "status": "done" if row["image_url"] else "failed",
                    "result": "cover generated" if row["image_url"] else "image is missing",
                },
                {
                    "name": "moderation",
                    "status": moderation_status,
                    "result": moderation_result,
                    "deadline_at": row["moderation_deadline_at"],
                },
                {"name": "publish", "status": publish_status, "result": publish_result},
            ],
        }

    def _surface_stage(self, draft_id: str) -> tuple[str, str]:
        """The publish stage of a desk whose release is a delivery, not a site page.

        Read from the material's own surfaces, so a moderator watching «Контроль
        выпуска» sees what their channels did -- and a failure names the channel
        and its reason, because that is the one line they can act on.
        """

        entries = self.service.surfaces.describe_all(ENTITY_POST, draft_id)
        if not entries:
            return "pending", "no surface is attached to this desk"
        states = [str(entry["state"]) for entry in entries]
        failed = [entry for entry in entries if str(entry["state"]) == "failed"]
        if failed:
            first = failed[0]
            reason = str(first.get("last_error") or "delivery failed")
            return "failed", f"{first.get('title') or first.get('kind')}: {reason}"
        published = sum(1 for state in states if state == "published")
        if published == len(states):
            return "done", f"published to {published} of {len(states)} surfaces"
        scheduled = sum(1 for state in states if state == "scheduled")
        if scheduled:
            return "running", f"armed on {scheduled} of {len(states)} surfaces"
        if published:
            return "running", f"published to {published} of {len(states)} surfaces"
        return "pending", "no surface armed yet"

    def serialize_digest(self, row: object) -> dict[str, object]:
        row_keys = set(row.keys())  # type: ignore[attr-defined]
        metadata = parse_metadata(
            row["metadata_json"] if "metadata_json" in row_keys else None
        )
        content_provider = metadata.get("content_provider")
        image_provider = metadata.get("image_provider")
        body_en = row["body_en"] if "body_en" in row_keys else None
        # The covered week travels with the digest so a card can render it as a
        # subtitle without reloading the week it belongs to.
        window_start, window_end = digest_window_bounds(row["week_key"])
        image_url = self.public_cover_url(row["image_url"])
        source_links = self.parse_source_links(row["source_links_json"])
        # The site's digests are the administrator's, filed under the bare week.
        material = (ENTITY_DIGEST, row["digest_id"] if "digest_id" in row_keys else row["week_key"])
        return {
            "week_key": row["week_key"],
            "window_start": window_start,
            "window_end": window_end,
            "body_ru": self.public_edition(row["body_ru"], source_links, "ru", material),
            "body_en": self.public_edition(body_en, source_links, "en", material),
            "image_url": image_url,
            "source_links": source_links,
            "published_at": row["created_at"],
            "title": digest_headline(row["body_ru"]),
            "title_ru": digest_headline(row["body_ru"]),
            "title_en": digest_headline(body_en, "en") if body_en else None,
            "public_url": f"/news/digest/{row['week_key']}",
            "content_provider": content_provider,
            "image_provider": image_provider,
            "generated_by": generated_by_label(content_provider, image_provider),
            "ai_disclosure": ai_disclosure_kind(content_provider, image_provider, has_cover=bool(image_url)),
        }

    def serialize_showcase_item(self, row: object) -> dict[str, object]:
        """A material on a channel showcase, as its public page reads it (channel-showcase-v1).

        `row` is what `ChannelShowcaseDesk` carried: the canonical text -- the
        link reads «Читать полностью» -- the anchor of its place on the page,
        and the moment the channel got it. What it must never pass on is
        everything internal: the draft id, the channel, the owner, the token.
        Called under `db.lock`, because the source links' headlines are read
        from the database.
        """

        metadata = parse_metadata(row["metadata_json"])
        is_digest = row["entity_kind"] == ENTITY_DIGEST
        window_start, window_end = digest_window_bounds(row["week_key"]) if is_digest else (None, None)
        image_url = self.public_cover_url(row["image_url"])
        source_links = self.parse_source_links(row["source_links_json"])
        return {
            "kind": ENTITY_DIGEST if is_digest else ENTITY_POST,
            "anchor": row["anchor"],
            "title": digest_headline(row["body_ru"]) if is_digest else self.build_title(row["body_ru"]),
            "body_ru": self.public_edition(
                row["body_ru"], source_links, "ru", (str(row["entity_kind"]), str(row["entity_key"]))
            ),
            "image_url": image_url,
            "source_links": source_links,
            "post_date": None if is_digest else row["post_date"],
            "week_key": row["week_key"] if is_digest else None,
            "window_start": window_start,
            "window_end": window_end,
            "published_at": row["shown_at"],
            "generated_by": generated_by_label(
                metadata.get("content_provider"), metadata.get("image_provider")
            ),
            # The card ends the way the channel's message does (`ai-content-disclosure-v1`).
            "ai_disclosure": ai_disclosure_kind(
                metadata.get("content_provider"), metadata.get("image_provider"), has_cover=bool(image_url)
            ),
        }

    def serialize_moderation_digest(
        self, week_key: str, owner_account_id: str | None = None
    ) -> dict[str, object]:
        """One owner's digest of one week, and the days it is built from.

        The days are that owner's material: the week's public posts for the
        administrator, whose digest describes the showcase, and the owner's own
        approved posts for anybody else (`DigestDesk.source_dates`).
        """
        sunday = date.fromisoformat(week_key)
        window = [item.isoformat() for item in digest_window_dates(sunday)]
        digest_id = self.service.digest_key(week_key, owner_account_id)
        post_dates = self.service.digest_source_dates(week_key, owner_account_id)
        digest = self.service.db.conn.execute(
            """
            SELECT week_key, state, body_ru, body_en, image_url, source_links_json, created_at,
                   visibility, metadata_json, owner_account_id
            FROM weekly_summaries
            WHERE digest_id = ?
            """,
            (digest_id,),
        ).fetchone()
        metadata = parse_metadata(digest["metadata_json"]) if digest is not None else {}
        digest_body_ru = digest["body_ru"] if digest is not None else None
        digest_body_en = digest["body_en"] if digest is not None else None
        # The site takes the administrator's digest and no other, so a
        # moderator's card does not offer the actions that would put it there --
        # the same rule a post's card follows (`app/state_machine.py::SITE_ACTIONS`).
        owner = (digest["owner_account_id"] if digest is not None else None) or owner_account_id
        site_allowed = (owner or self.service.admin_account_id) == self.service.admin_account_id
        source_links = self.parse_source_links(digest["source_links_json"] if digest is not None else None)
        # Level P (step DS-4.4b): the same rule as a post's card.
        level_p = (
            self.level_p(ENTITY_DIGEST, digest_id, digest)
            if digest is not None
            else {"approve_allowed": True, "excluded_sources": [], "mentions_pending": 0}
        )
        actions: list[str] = []
        if post_dates:
            actions.append("regenerate")
        if digest is not None:
            actions = list(
                self.service.actions_for_publication(
                    digest["state"],
                    digest["visibility"],
                    site_allowed=site_allowed,
                    policy_allowed=bool(level_p["approve_allowed"]),
                )
            )
        return {
            "week_key": week_key,
            # The key everything outside `weekly_summaries` files this digest
            # under: its covers, its events, its surface publications. The
            # console uses it as the `entity_key` of the surfaces panel.
            "digest_id": digest_id,
            "owner": self._account_owner(owner or self.service.admin_account_id),
            "site_allowed": site_allowed,
            "level_p": level_p,
            "window_start": window[0],
            "window_end": week_key,
            "title": digest_headline(digest_body_ru),
            "title_ru": digest_headline(digest_body_ru),
            "title_en": digest_headline(digest_body_en, "en") if digest_body_en else None,
            "body_ru": digest_body_ru,
            "body_en": digest_body_en,
            "image_url": self.public_cover_url(digest["image_url"]) if digest is not None else None,
            "content_provider": metadata.get("content_provider"),
            "image_provider": metadata.get("image_provider"),
            "translation_provider": metadata.get("translation_provider"),
            "generated_by": generated_by_label(
                metadata.get("content_provider"), metadata.get("image_provider")
            ),
            "image_prompt": metadata.get("image_prompt"),
            "image_prompt_source": metadata.get("image_prompt_source"),
            "text_guidance": metadata.get("moderator_text_guidance"),
            "image_guidance": metadata.get("moderator_image_guidance"),
            "image_prompt_override": metadata.get("moderator_image_prompt"),
            "manual_edit_at": metadata.get("manual_edit_at"),
            "manual_edit_by": metadata.get("manual_edit_by"),
            "manual_edit_count": metadata.get("manual_edit_count"),
            "image_generation_error": metadata.get("image_generation_error"),
            # Set when the cover was borrowed from a post of the week because
            # the image provider failed during the build; the console says so
            # and offers the cover regeneration.
            "image_fallback": metadata.get("image_fallback"),
            "image_inherited_from": metadata.get("image_inherited_from"),
            "content_generation_error": metadata.get("content_generation_error"),
            "translation_error": metadata.get("translation_error"),
            "source_links": source_links,
            "prompt_logs": parse_prompt_logs(metadata),
            "editorial_review": parse_editorial_review(metadata),
            "state": digest["state"] if digest is not None else None,
            "visibility": digest["visibility"] if digest is not None else None,
            "created_at": digest["created_at"] if digest is not None else None,
            "post_dates": post_dates,
            "post_count": len(post_dates),
            "allowed_actions": actions,
        }

    def cover_history(self, owner_kind: str, owner_id: str) -> dict[str, object]:
        """Every cover generated for one material, with the prompt behind each.

        `image_url` is made absolute the same way a post's cover is: the console
        assigns it straight to `img.src`, and in production it is served from a
        different origin than the API.
        """

        items = []
        for entry in self.service.cover_history(owner_kind, owner_id):
            items.append({**entry, "image_url": self.public_cover_url(str(entry["image_url"]))})
        return {"owner_kind": owner_kind, "owner_id": owner_id, "items": items}


# --- Discovery v2: briefs, verdicts, disputes (step DS-1.7) ------------------------------------------
#
# What a moderator is told of a verdict: its state, the category a restricted
# topic waits under or a refusal names, with the catalogue's reason, the
# conditions of an approval, and the number of a refusal for a dispute -- never
# the words the dictionaries matched, the votes or `rationale_admin` (change
# `topic-brief-v1`, `docs/discovery/12-topic-intake-ux.md` (в1), (в2)). Nor is a
# forbidden category named for a topic that only waits: it would tell the
# moderator how close their words came to a refusal (POL-02). The
# administrator's views below carry everything the journal holds.

VERDICT_STATUSES = {"allowed": "allowed", "pending_approval": "pending", "refused": "refused"}
# A wait the moderator is told about: under a restricted category, or for the
# administrator to look at (disputed votes, a failed vote, a stale register...),
# or a version in force the gates of its plan sent back (`07` §1.2): the
# verdict of level T still allows it, and neither its queries nor the gates
# that stopped them are named -- they would tell how near the words came to a
# refusal (POL-02). The administrator reads the gates in the queue (`hold`).
WAIT_CATEGORY = "category"
WAIT_REVIEW = "review"
WAIT_HELD = "held"


def category_card(code: str | None, catalogue: Catalogue = CATALOGUE) -> dict[str, str] | None:
    """A category in plain words and its reason, both languages: what any refusal may name (POL-02)."""

    if not code:
        return None
    try:
        found = catalogue.category(code)
    except KeyError:
        return None
    return {
        "code": found.code,
        "tier": found.tier,
        "label_ru": found.label_ru,
        "label_en": found.label_en,
        "reason_ru": found.reason_ru,
        "reason_en": found.reason_en,
    }


def condition_cards(codes: Sequence[str], catalogue: Catalogue = CATALOGUE) -> list[dict[str, str]]:
    cards = []
    for code in codes:
        try:
            found = catalogue.condition(code)
        except KeyError:
            continue
        cards.append({"code": found.code, "label_ru": found.label_ru, "label_en": found.label_en})
    return cards


def moderator_verdict(
    outcome: str | None,
    primary: str | None,
    conditions: Sequence[str],
    *,
    decision_id: str | None = None,
    held: bool = False,
    catalogue: Catalogue = CATALOGUE,
) -> dict[str, object] | None:
    """A verdict as its moderator may read it; `None` for a version never classified.

    `held` -- the version in force waits for the administrator because the
    gates of its plan sent it back: its status stays level T's, its wait says why.
    """

    if not outcome:
        return None
    status = VERDICT_STATUSES.get(outcome, "pending")
    card = category_card(primary, catalogue)
    if card is not None and status != "refused" and card["tier"] != TIER_RESTRICTED:
        card = None
    wait = None
    if status == "pending":
        wait = WAIT_CATEGORY if card is not None else WAIT_REVIEW
    elif held and status == "allowed":
        wait = WAIT_HELD
        card = None
    return {
        "status": status,
        "category": card,
        "wait": wait,
        "conditions": condition_cards(conditions, catalogue),
        "decision_id": decision_id if status == "refused" else None,
    }


def journal_row(row: Mapping[str, object] | None) -> dict[str, object] | None:
    """A row of the journal of decisions as the administrator reads it: everything, the votes included."""

    return dict(row) if row is not None else None


def hold_view(row: Mapping[str, object] | None) -> dict[str, object] | None:
    """Why a version in force is back on the administrator's queue (`query_review`): when, and the gates that stopped its queries."""

    if row is None:
        return None
    comment = str(row.get("comment") or "")
    return {
        "kind": row.get("kind"),
        "decision_id": row.get("decision_id"),
        "held_at": row.get("created_at"),
        "actor": row.get("actor"),
        "gates": [part.strip() for part in comment.split(",") if part.strip()],
    }


def brief_version_view(
    version: BriefVersion,
    *,
    admin: bool = False,
    admin_comment: str | None = None,
    decision: Mapping[str, object] | None = None,
    hold: Mapping[str, object] | None = None,
    catalogue: Catalogue = CATALOGUE,
) -> dict[str, object]:
    """One version of a brief: the owner's words and fields, its state and its verdict for whoever reads it.

    `hold` -- the administrator's: the journal's row of the version's return by
    the gates of its plan (`query_review`), shown while the version waits.
    """

    held = held_for_review(version, catalogue.version)
    payload: dict[str, object] = {
        "topic_slug": version.topic_slug,
        "level": version.level,
        "version": version.version,
        "state": version.state,
        "origin": version.origin,
        "created_at": version.created_at,
        "created_by": version.created_by,
        "approved_at": version.approved_at,
        # Given under the policy in force: otherwise nothing goes out on it
        # until level T classifies it again (POL-07, I-D4).
        "verdict_current": version.verdict_holds(catalogue.version),
        "verdict": moderator_verdict(
            version.verdict, version.primary_code, version.conditions, held=held, catalogue=catalogue
        ),
        "brief": dict(version.brief),
        # The administrator's comment on a version returned or not approved: written for the moderator.
        "admin_comment": admin_comment,
    }
    if admin:
        payload["policy"] = {
            "tier": version.tier,
            "verdict": version.verdict,
            "primary_code": version.primary_code,
            "codes": list(version.codes),
            "conditions": list(version.conditions),
            "policy_version": version.policy_version,
            "approved_by": version.approved_by,
            "approved_policy_version": version.approved_policy_version,
            "category": category_card(version.primary_code, catalogue),
        }
        payload["decision"] = journal_row(decision)
        payload["hold"] = hold_view(hold) if held else None
    return payload


def brief_card(
    versions: Sequence[BriefVersion],
    *,
    admin_comments: Mapping[int, str | None] | None = None,
    catalogue: Catalogue = CATALOGUE,
) -> dict[str, object]:
    """The card of one niche or topic in «Тематики»: its newest version and the one in force."""

    newest = versions[-1]
    in_force = next((version for version in reversed(versions) if version.state == STATE_ACTIVE), None)
    comments = admin_comments or {}
    return {
        "topic_slug": newest.topic_slug,
        "level": newest.level,
        "newest": brief_version_view(newest, admin_comment=comments.get(newest.version), catalogue=catalogue),
        "in_force": in_force.version if in_force is not None else None,
        # Gate Q1: whether queries and the catalogue may be built from the version in force.
        "goes_out": in_force is not None and in_force.may_go_out(catalogue.version),
        "versions": len(versions),
    }


def _texts(entries: object, key: str) -> list[str]:
    if not isinstance(entries, list):
        return []
    return [str(entry.get(key) or "") for entry in entries if isinstance(entry, Mapping)]


def _allowed_languages(fields: Mapping[str, object]) -> object:
    languages = fields.get("languages")
    return languages.get("allowed") if isinstance(languages, Mapping) else None


def brief_changes(before: Mapping[str, object], after: Mapping[str, object]) -> list[dict[str, object]]:
    """What changed since the version in force, for the administrator (`12` (в4), POL-05): names, chips, places."""

    changes: list[dict[str, object]] = []
    for key in ("label_ru", "scope_ru"):
        if str(before.get(key) or "") != str(after.get(key) or ""):
            changes.append({"field": key, "before": before.get(key), "after": after.get(key)})
    old_keywords = before.get("keywords")
    new_keywords = after.get("keywords")
    lists = {
        "include": (_texts(before.get("include"), "text_ru"), _texts(after.get("include"), "text_ru")),
        "exclude": (_texts(before.get("exclude"), "text_ru"), _texts(after.get("exclude"), "text_ru")),
        "geography": (_texts(before.get("geography"), "name_ru"), _texts(after.get("geography"), "name_ru")),
        "keywords": (
            [str(word) for word in old_keywords] if isinstance(old_keywords, list) else [],
            [str(word) for word in new_keywords] if isinstance(new_keywords, list) else [],
        ),
    }
    for key, (old, new) in lists.items():
        added = [item for item in new if item not in old]
        removed = [item for item in old if item not in new]
        if added or removed:
            changes.append({"field": key, "added": added, "removed": removed})
    if _allowed_languages(before) != _allowed_languages(after):
        changes.append({"field": "languages", "before": _allowed_languages(before), "after": _allowed_languages(after)})
    return changes


def dispute_view(dispute: Dispute, *, admin: bool = False, catalogue: Catalogue = CATALOGUE) -> dict[str, object]:
    """A dispute as its moderator reads it -- the refusal's category, the state, the answer -- and the administrator's more."""

    refusal = dispute.refusal
    review = dispute.review
    payload: dict[str, object] = {
        "dispute_id": dispute.dispute_id,
        "created_at": dispute.created_at,
        "refusal_id": dispute.refusal_id,
        "refused_at": refusal.get("created_at"),
        "topic_slug": refusal.get("topic_slug"),
        "subject": "rubric" if refusal.get("kind") == journal.KIND_RUBRIC else "topic",
        "category": category_card(dispute.category, catalogue),
        "comment": dispute.comment,
        "state": dispute.state,
        "decided_at": review.get("created_at") if review else None,
        # The administrator's answer is written for the moderator.
        "answer": review.get("comment") if review else None,
    }
    if admin:
        payload["actor"] = dispute.actor
        payload["account_id"] = dispute.account_id
        payload["refusal"] = journal_row(refusal)
        payload["review"] = journal_row(review)
        payload["overturn_allowed"] = overturn_allowed(refusal, catalogue)
    return payload


def owner_label(service: AINewsService, account_id: str | None) -> dict[str, str | None] | None:
    """Whose a brief or a dispute is, as the administrator's queue labels it: the same three fields as a post's owner."""

    if not account_id:
        return None
    row = service.db.find_account(account_id)
    return {
        "account_id": account_id,
        "login": str(row["login"]) if row is not None else None,
        "display_name": row["display_name"] if row is not None else None,
    }


def catalog_source_view(source: CatalogSource, *, publisher_refused: bool = False) -> dict[str, object]:
    """A row of a topic's catalogue, or an excluded site, as the window reads it (step 2.10).

    `refusal` -- why a source is out beyond its `error`: `owner` for a site the
    owner excluded, `publisher` for one whose publisher refused; the window
    gives each its own chip, not «Не прошёл проверку».

    `title`, the feed's address and the source's own are strings of the open
    web: the window prints them as text (`tests/test_frontend_gates.py`).
    `why` -- why the source is there, a code and its numbers or the brief's
    words -- is phrased by the window's dictionary.
    """

    feed = None
    if source.feed_url or source.feed_status:
        feed = {
            "url": source.feed_url,
            "kind": source.feed_kind,
            "status": source.feed_status,
            "last_entry_at": source.feed_last_entry_at,
        }
    refusal = None
    if source.state == CATALOG_STATE_REFUSED:
        refusal = "publisher" if publisher_refused else "owner" if source.error == ERROR_SITE_EXCLUDED else None
    return {
        "id": source.id,
        "url": source.url,
        "host": source.host,
        "scope": "niche" if source.niche else "topic",
        "state": source.state,
        "member": source.member,
        "origin": source.origin,
        "title": source.title,
        "why": dict(source.why),
        "tier": source.tier,
        "language": source.language,
        "feed": feed,
        "error": source.error,
        "refusal": refusal,
        "checked_at": source.checked_at,
        "next_check_at": source.next_check_at,
        "added_at": source.added_at,
        "added_by": source.added_by,
    }


def catalog_view(view: CatalogView) -> dict[str, object]:
    """A topic's catalogue: how its build stands, its sources and excluded sites, the limits, the rebuild and its price.

    The price of a build, by the contract of its bookkeeping (G-S2, R-D48):
    `build.price_rub` -- the most the build may spend, the price its owner
    confirmed or the one in force when the platform started it;
    `build.awaiting_confirmation` -- the build waits for its owner to confirm
    a price (the first one in `live`, or one whose price rose); `rebuild.kind`
    -- what a confirmation of `rebuild.price_rub` starts, the first build
    (`initial`) or a rebuild.
    """

    build = view.build
    return {
        "topic_slug": view.topic_slug,
        "state": view.state,
        "allowed": view.allowed,
        # Not allowed because the gates of its plan sent it to the administrator.
        "held": view.held,
        "official_only": view.official_only,
        "brief_version": view.brief_version,
        "build": None
        if build is None
        else {
            "number": build.build,
            "reason": build.reason,
            "brief_version": build.brief_version,
            "requested_at": build.requested_at,
            "search": build.search,
            "note": build.note,
            "searched_at": build.searched_at,
            "found": build.found,
            "done_at": build.done_at,
            "awaiting_confirmation": build.search == CATALOG_SEARCH_AWAITING,
            "price_rub": rub_text(build.price_micros),
        },
        "sources": [catalog_source_view(source, publisher_refused=source.id in view.publisher_refused) for source in view.sources],
        "excluded": [catalog_source_view(source) for source in view.excluded],
        "limits": {
            "sources": {"counted": view.counted, "limit": CATALOG_MAX_SOURCES},
            "excluded": {"counted": len(view.excluded), "limit": CATALOG_MAX_EXCLUDED},
            "additions": {"used": view.additions_used, "limit": view.additions_limit},
            "rebuilds": {"used": view.rebuild.used, "limit": view.rebuild.limit},
        },
        "rebuild": {
            "available": view.rebuild.available,
            "reason": view.rebuild.reason,
            "price_rub": view.rebuild.price_rub,
            # The offer's kind is the bookkeeping's (`RebuildOffer.kind`, G-S2
            # F-2): read so until its branch joins this one.
            "kind": getattr(view.rebuild, "kind", None),
        },
    }


# --- Discovery v2: the shadow's blind comparison (step DS-3.8b) -------------------------------------


def shadow_source_view(source: ShadowSource, *, named: bool) -> dict[str, object]:
    """A source of a list as it was shown: its address, site and title -- strings of the open web the desk
    prints as text -- and the owner's mark. Its excerpt only once the lists are named: only the list of v2
    has one, and before the rating it would name the list (R-D18)."""

    view: dict[str, object] = {
        "id": source.id,
        "position": source.position,
        "url": source.url,
        "host": source.host,
        "title": source.title,
        "label": source.label,
    }
    if named:
        view["excerpt"] = source.excerpt
    return view


def shadow_comparison_view(comparison: Comparison) -> dict[str, object]:
    """The two lists of a day by the side they are shown on, «А» first.

    Until the owner rates the day nothing here names a list: no origin, no
    excerpt, no price, no run or draft (R-D18, R-D48). The rating, its author
    and the origin of each list come with it. The list of v2 alone, without a
    draft of v1 to compare it with, hides nothing.
    """

    named = comparison.rated or comparison.v1_side is None
    lists: list[dict[str, object]] = []
    for side, origin in comparison.lists():
        entry: dict[str, object] = {
            "side": side,
            "sources": [shadow_source_view(source, named=named) for source in comparison.sources_of(origin)],
        }
        if named:
            entry["origin"] = origin
        lists.append(entry)
    open_to_rate = comparison.rateable and not comparison.rated
    view: dict[str, object] = {
        "id": comparison.id,
        "post_date": comparison.post_date,
        "lists": lists,
        "marks": {"done": comparison.marked, "total": len(comparison.sources)},
        "rateable": open_to_rate,
        "can_rate": open_to_rate and comparison.fully_marked,
        "rated": comparison.rated,
    }
    if comparison.rated:
        view["rating"] = {
            "choice": comparison.choice,
            "verdict": comparison.rating,
            "by": comparison.rated_by,
            "at": comparison.rated_at,
        }
    return view


def _shadow_price(micros: int | None) -> dict[str, object]:
    # The comparison is the shadow's, and the shadow's runs are the platform's to pay (plan §2.6).
    return {"rub": rub_text(micros), "measured": micros is not None, "payer": "platform"}


def shadow_day_view(day: ShadowDay) -> dict[str, object]:
    """An owner's post date on the desk: its state, its comparison, and its price once it may be shown (R-D48)."""

    view: dict[str, object] = {"date": day.post_date, "state": day.state}
    if day.state == SHADOW_DAY_FAILED:
        # A code of the run (I-D12): the desk words it.
        view["reason"] = day.reason
    elif day.comparison is not None:
        view["comparison"] = shadow_comparison_view(day.comparison)
    if day.priced:
        view["price"] = _shadow_price(day.price)
    return view


def shadow_admin_row(service: AINewsService, comparison: Comparison) -> dict[str, object]:
    """A comparison in the administrator's list: whose, which day, its marks; which list is which and the price
    only once it is rated -- the administrator may rate it for a service account (R-D44), blind like its owner."""

    named = comparison.rated or comparison.v1_side is None
    row: dict[str, object] = {
        "id": comparison.id,
        "owner": owner_label(service, comparison.account_id),
        "post_date": comparison.post_date,
        "topic_slug": comparison.topic_slug,
        "state": comparison.state,
        "run_state": comparison.run_state,
        "run_reason": comparison.run_reason,
        "marks": {"done": comparison.marked, "total": len(comparison.sources)},
        "rated": comparison.rated,
    }
    if named:
        v2 = comparison.sources_of(SHADOW_LIST_V2)
        row["v2"] = {
            "shown": len(v2),
            "marked": sum(1 for source in v2 if source.label is not None),
            "relevant": sum(1 for source in v2 if source.label is not None and source.label >= 1),
        }
    if comparison.rated:
        row["rating"] = {
            "choice": comparison.choice,
            "verdict": comparison.rating,
            "by": comparison.rated_by,
            "at": comparison.rated_at,
        }
        row["price"] = _shadow_price(comparison.cost_rub_micros)
    return row
