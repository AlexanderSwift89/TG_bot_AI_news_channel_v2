from __future__ import annotations

import base64
import json
import logging
import threading
import uuid
from datetime import UTC, date, datetime, time, timedelta
from functools import wraps
from typing import Any, Callable, TypeVar, cast
from zoneinfo import ZoneInfo

from app import usage_rate_sync
from app.auth_accounts import (
    bootstrap_account,
    reconcile_admin_email,
    reset_account_from_env,
)
from app.calendar_logic import (
    day_decision,
    digest_window_dates,
    draft_generation_time,
    normalize_publish_time,
    parse_publish_time,
    publish_moment_for_date,
    week_key_for_date,
)
from app.config import Settings
from app.content_generation import (
    CONTENT_PROVIDER_CHOICES,
    DIGEST_TITLE_FALLBACK,
    IMAGE_PROVIDER_CHOICES,
    LLM_TEXT_PROVIDERS,
    WEEKLY_DIGEST_HEADER,
    WEEKLY_DIGEST_TOPIC,
    ContentGenerator,
    ensure_prefixed_headline,
)
from app.db import Database
from app.dedup import (
    MAX_RU_PERCENT,
    MIN_RU_PERCENT,
    normalize_ru_percent,
    ru_percent_from_ratio,
    select_items_with_ratio,
    unique_news_items,
    unique_source_links,
)
from app.generation_profile import (
    DEFAULT_PRESET_ID,
    MAX_NAME_CHARS,
    MAX_PRESETS,
    THINKING_SAFE_MAX_TOKENS,
    GenerationProfile,
    builtin_models,
    default_preset,
    effective_image_preset,
    effective_text_preset,
    hydrate_preset_for_editor,
    image_parameter_specs,
    read_stored_profile,
    serialize_profile,
    text_parameter_specs,
    validate_profile_payload,
)
from app.http_client import configure_tls
from app.material import (
    EDITORIAL_REVIEW_VERDICT_KEYS,
    ENTITY_DIGEST,
    ENTITY_POST,
    editorial_review_metadata,
    merge_prompt_logs,
    parse_metadata,
)
from app.models import Draft, DraftState, Language, RawNewsItem, SourceLink
from app.security_audit import (
    EVENT_ACCOUNT_BOOTSTRAPPED,
    EVENT_ACCOUNT_RESET_FROM_ENV,
    EVENT_ADMIN_EMAIL_CHANGED,
    OUTCOME_FAILURE,
    OUTCOME_SUCCESS,
    purge_if_due,
    record_event,
)
from app.sources import SourceClient
from app.state_machine import (
    allowed_actions,
    allowed_publication_actions,
    can_transition,
    ensure_transition,
    is_final_state,
)
from app.surface_service import SurfaceService
from app.time_utils import (
    format_local_datetime,
    local_date_from_utc,
    parse_local_datetime,
    utc_now_naive,
)
from app.topic_plan import (
    TopicPlan,
    parse_plan,
    serialize_plan,
    validate_plan_payload,
    weekday_options,
)
from app.usage_tracking import (
    ACTOR_SCHEDULER,
    UsageRecord,
    current_actor,
    usage_owned,
    usage_owner,
    usage_scoped,
)

logger = logging.getLogger(__name__)

ServiceMethod = TypeVar("ServiceMethod", bound=Callable[..., Any])

# `runtime_settings` keys holding the moderator's provider selection.
CONTENT_PROVIDER_SETTING_KEY = "content_provider"
IMAGE_PROVIDER_SETTING_KEY = "image_provider"

# `runtime_settings` key holding the moderator's tuning presets and which one is
# switched on. Deliberately separate from the two provider keys above rather than
# absorbing them: those answer "which network", this answers "which model of it,
# and with what parameters". A preset may *set* the network -- activating one
# writes the provider keys -- but it never becomes a second place to read it
# from, so the two can never disagree.
GENERATION_PROFILE_SETTING_KEY = "generation_profile"

# `runtime_settings` key holding the moderator's topic catalogue and weekday
# schedule. While the row is absent the plan is derived from `DAILY_TOPICS`, so a
# service that has never been edited behaves exactly as it did before the key existed.
TOPIC_PLAN_SETTING_KEY = "topic_plan"

# `runtime_settings` key holding the moderator's publication time. While the row is
# absent the service publishes at `PUBLISH_TIME` from `.env`, so an installation that
# has never been edited behaves exactly as it did before the key existed.
PUBLISH_TIME_SETTING_KEY = "publish_time"

# `runtime_settings` key holding the moderator's language quota, stored as the Russian
# share in whole percent. While the row is absent the quota comes from `RU_RATIO`/`EN_RATIO`
# in `.env`, so an installation that has never been edited behaves exactly as before.
LANGUAGE_QUOTA_SETTING_KEY = "language_quota"

# Upper bound for a manually scheduled publication. A moderator plans a release, not
# an archive entry a year out, and the ceiling keeps an obvious typo in the year field
# from parking a draft in the queue forever.
MAX_MANUAL_SCHEDULE_DAYS = 90

# Ceiling for one manual request for extra editorial cycles. `editorial_review_max_rounds`
# bounds unattended generation, where nobody is watching the bill; a moderator asking for
# another pass is watching, so the ceiling here is looser -- but it is still a ceiling,
# because every round is two provider calls and a mistyped `50` would stall the console
# for minutes.
MAX_MANUAL_REVIEW_ROUNDS = 5

# Ceiling for a body typed into the console. `post_body_max_chars` bounds what the
# generator writes and is a quality target, not a limit on a human: a moderator
# pasting a longer piece is making an editorial choice, and refusing it would make
# the field useless. This is the safety net above that choice -- a paste accident
# or a scripted client, not an editor.
MAX_MANUAL_BODY_CHARS = 20_000

# Ceiling for one free-text recommendation and for a hand-written image prompt.
# The recommendation is repeated into every editor and author prompt of a review,
# so an unbounded one multiplies across the whole loop; the image prompt is cut to
# the provider's own limit anyway (`_fit_yandex_prompt`), and storing far more than
# that would only hide the truncation.
MAX_MODERATOR_NOTE_CHARS = 4_000

# `metadata_json` keys holding the moderator's standing instructions for a material.
# They outlive one action on purpose: a recommendation typed once applies to every
# later review of that text, and an image prompt typed once applies to every later
# cover, until the moderator clears it.
TEXT_GUIDANCE_METADATA_KEY = "moderator_text_guidance"
IMAGE_GUIDANCE_METADATA_KEY = "moderator_image_guidance"
IMAGE_PROMPT_METADATA_KEY = "moderator_image_prompt"

# `post_image_links.owner_kind` values. A daily post is owned by its draft -- the
# publication shares the draft id, so both sides of one material resolve to the
# same history -- and a weekly digest by its week key.
IMAGE_OWNER_DRAFT = "draft"
IMAGE_OWNER_DIGEST = "digest"

# `post_image_links.prompt_source` for a cover a material did not commission.
# A regeneration whose image provider failed keeps its parent's cover, and that
# cover is genuinely the new draft's -- it is what readers will see under it --
# but it was not generated from its text. The binding is written either way, so
# the gallery can account for every cover a post displays; this value is what
# stops it from claiming the post's own text produced one of them.
IMAGE_PROMPT_SOURCE_INHERITED = "inherited"

# The calendar day a material is filed under, as seen by the editorial desk. It is the
# same rule `_publication_post_date()` applies when a post is published: a manual
# publish moment moves *when* a material goes out, never *which day it counts for*.
# `local_date()` is registered on the connection by `Database.register_local_date()`
# and only matters for legacy rows that predate `scheduled_post_date`.
# The table aliases are part of the contract. They used to be stated only in this
# comment, which meant a fifth caller writing `FROM published_posts pub` would get
# `no such column: p.post_date` at runtime -- and the test guarding this asserted
# on the text of the constant, so it would not have caught it either. Taking them
# as arguments turns the contract into a signature.
def desk_date_sql(publication: str = "p", draft: str = "d") -> str:
    """SQL for the calendar day a material counts for, under the given aliases."""

    return (
        f"COALESCE({publication}.post_date, {draft}.scheduled_post_date, "
        f"local_date({draft}.created_at))"
    )


# Kept for the default aliases used across the desk queries.
DESK_DATE_SQL = desk_date_sql()

# States the editorial desk lists. `draft_created` is transient and never reaches the
# queue, so it is absent here as it is from the desk query itself.
DESK_STATES: tuple[str, ...] = (
    "awaiting_moderation",
    "approved",
    "rejected",
    "expired_sla",
    "published",
    "skipped",
    "superseded",
    # Not a member of `DraftState`; kept so a legacy row carrying it stays visible.
    "suspended",
)


# Per-thread depth of the two locks below, so `generating` can tell a nested
# call (fine) from a generation *starting* under `db.lock` (refused).
_lock_state = threading.local()


def synchronized(method: ServiceMethod) -> ServiceMethod:
    """Run the method under `db.lock`: the database, and nothing slower."""

    @wraps(method)
    def wrapper(self: "AINewsService", *args: object, **kwargs: object) -> Any:
        with self.db.lock:
            _lock_state.db_depth = getattr(_lock_state, "db_depth", 0) + 1
            try:
                return method(self, *args, **kwargs)
            finally:
                _lock_state.db_depth -= 1

    return wrapper  # type: ignore[return-value]


def generating(method: ServiceMethod) -> ServiceMethod:
    """Run the method under `generation_lock`: one model conversation at a time.

    The generator keeps per-call state (the prompt log, the last editorial
    review, the last error), so two generations must not interleave. Until now
    `db.lock` did that job by accident, at the price of stopping every reader
    of SQLite for the minutes a digest takes to write. The lock order is
    generator -> database: a generating method may take `db.lock` for its
    reads and its commit, a `@synchronized` method must never be the one to
    start a generation. That is refused here rather than left to deadlock.
    """

    @wraps(method)
    def wrapper(self: "AINewsService", *args: object, **kwargs: object) -> Any:
        depth = getattr(_lock_state, "gen_depth", 0)
        if depth == 0 and getattr(_lock_state, "db_depth", 0) > 0:
            raise RuntimeError(
                f"{method.__name__}: a generation must not start under db.lock; "
                "the lock order is generation_lock -> db.lock"
            )
        with self.generation_lock:
            _lock_state.gen_depth = depth + 1
            try:
                return method(self, *args, **kwargs)
            finally:
                _lock_state.gen_depth = depth

    return wrapper  # type: ignore[return-value]


def normalize_source_links(raw: object) -> list[SourceLink]:
    if not isinstance(raw, list):
        return []
    links: list[SourceLink] = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            url = item.strip()
            links.append({"title": url, "url": url})
            continue
        if isinstance(item, dict):
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            title = str(item.get("title") or "").strip() or url
            link: SourceLink = {"title": title, "url": url}
            # Optional keys are carried through untouched: dropping them here
            # would strip the English titles from every stored publication on
            # the next read.
            title_en = str(item.get("title_en") or "").strip()
            if title_en:
                link["title_en"] = title_en
            language = str(item.get("language") or "").strip().lower()
            if language in {"ru", "en"}:
                link["language"] = cast(Language, language)
            links.append(link)
    return unique_source_links(links)


class AINewsService:
    def __init__(
        self,
        settings: Settings,
        db: Database,
        generator: ContentGenerator,
    ) -> None:
        self.settings = settings
        self.db = db
        self.generator = generator
        # Held for every conversation with the models, by this class and by the
        # surface adaptation worker alike; see `generating`.
        self.generation_lock = threading.RLock()
        self.sources = SourceClient(settings)
        # Publication to Telegram, Dzen and MAX. A collaborator rather than more
        # methods here: this class is already the largest in the service, and
        # surface publication shares nothing with draft generation but the
        # database handle -- and the generator lock.
        self.surfaces = SurfaceService(settings, db, generator, generation_lock=self.generation_lock)
        # One process, one TLS policy: every outbound call reads it from
        # `http_client`, and this constructor is the one place both `app.main`
        # and every test pass through.
        configure_tls(
            ca_bundle=settings.tls_ca_bundle,
            credential_insecure_retry=settings.tls_insecure_retry,
        )
        # Stage 1 keeps the last generation failure in memory only; it is lost on restart.
        self.last_pipeline_error: str | None = None
        # Moderator's topic catalogue and weekday schedule; loaded from
        # `runtime_settings` below and refreshed after every save.
        self._topic_plan: TopicPlan
        self.db.init_schema()
        self.db.register_local_date(settings.timezone)
        self.db.seed_usage_rates()
        # Every paid request goes to the ledger as it completes. The lock is a
        # RLock, so the sink is safe both under `@synchronized` and from the
        # surface service, which calls the model outside the lock.
        self.generator.usage_sink = self._store_usage
        self._reconcile_persisted_data()
        self._apply_stored_provider_settings()
        self._apply_stored_generation_profile()
        self._apply_stored_topic_plan()
        self._apply_stored_publish_time()
        self._apply_stored_language_quota()
        self._bootstrap_moderator_account()

    def _store_usage(self, record: UsageRecord) -> None:
        with self.db.lock:
            self.db.insert_usage(record)

    # --- Price list upkeep ------------------------------------------------

    def sync_usage_rates_if_due(self, now: datetime | None = None) -> list[usage_rate_sync.RateCheck] | None:
        """The daily price check. Called from the scheduler loop, outside the tick."""

        return usage_rate_sync.check_if_due(self.db, self.settings, now=now, lock=self.db.lock)

    def sync_usage_rates(self, *, actor: str) -> list[usage_rate_sync.RateCheck]:
        """The price check on demand, from the console."""

        return usage_rate_sync.check_all(self.db, self.settings, lock=self.db.lock, actor=actor)

    def add_usage_rate(self, payload: dict[str, object], *, actor: str) -> dict[str, object]:
        """A price typed in by an administrator; the ledger is repriced from its date.

        The row is appended, never edited: the list stays a history. Repricing
        covers the rate's `effective_from` up to today so the tab reflects the
        new price at once, without a separate call.
        """

        rate = usage_rate_sync.validate_rate_fields(
            provider=payload.get("provider"),
            model=payload.get("model"),
            unit=payload.get("unit"),
            window=payload.get("window"),
            currency=payload.get("currency"),
            price=payload.get("price"),
            effective_from=payload.get("effective_from"),
            note=str(payload.get("note") or "")[:200],
        )
        with self.db.lock:
            # A later row for the same key keeps winning from its own date: the
            # list is a history, and a price entered "from the 1st" does not
            # erase what the built-in list says from the 14th. Say so.
            later = [
                r.effective_from for r in self.db.list_usage_rates(rate.provider)
                if r.model == rate.model and r.unit == rate.unit and r.window == rate.window
                and r.effective_from > rate.effective_from
            ]
            rate_id = self.db.insert_usage_rate(rate, source=usage_rate_sync.SOURCE_MANUAL, created_by=actor)
            from_day = local_date_from_utc(rate.effective_from, self.settings.timezone) or rate.effective_from[:10]
            today = local_date_from_utc(utc_now_naive().isoformat(), self.settings.timezone) or from_day
            repriced = self.db.reprice_usage(from_day, today) if from_day <= today else 0
        return {
            "rate_id": rate_id,
            "repriced": repriced,
            "rate": rate,
            "superseded_from": min(later) if later else None,
        }

    # --- Moderator accounts -----------------------------------------------

    @synchronized
    def _bootstrap_moderator_account(self) -> None:
        """Seed the first account from `.env`, once.

        Does nothing when a row already exists, so a restart cannot resurrect a
        password the moderator has since changed. `MODERATOR_BOOTSTRAP_RESET` is
        the deliberate exception: it re-seeds the credentials and ends every
        session for that account, which is how an operator who can restart the
        container but not open a shell inside it recovers access. Production
        configuration refuses the flag.
        """

        if self.settings.moderator_bootstrap_reset:
            result = reset_account_from_env(self.db, self.settings)
            record_event(
                self.db,
                EVENT_ACCOUNT_RESET_FROM_ENV,
                OUTCOME_SUCCESS,
                account_id=result.account_id,
                login_attempted=result.login,
                auth_method="bootstrap",
                reason=result.reason,
            )
            return

        result = bootstrap_account(self.db, self.settings)
        if result.created:
            record_event(
                self.db,
                EVENT_ACCOUNT_BOOTSTRAPPED,
                OUTCOME_SUCCESS,
                account_id=result.account_id,
                login_attempted=result.login,
                auth_method="bootstrap",
                reason=result.reason,
            )
            return

        self._reconcile_admin_email()

    def _reconcile_admin_email(self) -> None:
        """Догнать адрес администратора за `ADMIN_EMAIL` из `.env`.

        Посев срабатывает только на пустой таблице, поэтому без этой сверки
        правка `ADMIN_EMAIL` после первого запуска не доходила бы до базы: код
        при входе продолжал бы уходить на прежний ящик.
        """

        outcome = reconcile_admin_email(self.db, self.settings)
        if outcome.changed:
            record_event(
                self.db,
                EVENT_ADMIN_EMAIL_CHANGED,
                OUTCOME_SUCCESS,
                account_id=outcome.account_id,
                auth_method="bootstrap",
                reason=outcome.reason,
                # Полные адреса в журнал не попадают; видно только сам факт и
                # сколько сессий пришлось закрыть.
                payload={"revoked_sessions": outcome.revoked_sessions},
            )
        elif outcome.reason not in {"already in sync", "no administrator account"}:
            # Расхождение осталось: администратор продолжает получать код на
            # прежний ящик, и об этом должен остаться след.
            record_event(
                self.db,
                EVENT_ADMIN_EMAIL_CHANGED,
                OUTCOME_FAILURE,
                account_id=outcome.account_id,
                auth_method="bootstrap",
                reason=outcome.reason,
            )

    # --- Publication time chosen by the moderator -------------------------

    def _apply_stored_publish_time(self) -> None:
        """Restore the moderator's publication time after a restart.

        A stored time governs every following day until it is changed again, so this
        runs once at startup and after every save. An unreadable stored value falls
        back to `.env` rather than stopping the service: the scheduler has to keep
        running even if the row was edited by hand into nonsense.
        """
        stored = self.db.read_runtime_setting(PUBLISH_TIME_SETTING_KEY)
        if stored is None:
            self._publish_time = self.settings.publish_time
            return
        try:
            self._publish_time = normalize_publish_time(stored)
        except ValueError:
            self._publish_time = self.settings.publish_time

    @property
    def publish_time(self) -> str:
        """The time the service publishes at: the moderator's, else `.env`.

        Every scheduler and deadline calculation reads this rather than
        `settings.publish_time`, which is now only the seed.
        """
        return self._publish_time

    def publication_schedule(self) -> dict[str, object]:
        """Current publication time, where it came from, and what it implies."""
        row = self.db.conn.execute(
            "SELECT value, updated_at, updated_by FROM runtime_settings WHERE key = ?",
            (PUBLISH_TIME_SETTING_KEY,),
        ).fetchone()
        return {
            "publish_time": self._publish_time,
            "env_publish_time": self.settings.publish_time,
            "is_custom": row is not None,
            "updated_at": str(row["updated_at"]) if row is not None else None,
            "updated_by": str(row["updated_by"] or "") if row is not None else None,
            "timezone": self.settings.timezone,
            # The draft window follows the publication time, so the console can say
            # when the day's material will start being prepared.
            "draft_window_opens_at": draft_generation_time(
                self._publish_time, self.settings.draft_lead_time_hours
            ).strftime("%H:%M"),
            "draft_lead_time_hours": self.settings.draft_lead_time_hours,
        }

    @synchronized
    def update_publish_time(self, value: str, actor: str | None = None) -> dict[str, object]:
        """Persist the publication time for every following day."""
        normalized = normalize_publish_time(value)
        self.db.write_runtime_setting(PUBLISH_TIME_SETTING_KEY, normalized, actor)
        self._apply_stored_publish_time()
        return self.publication_schedule()

    @synchronized
    def reset_publish_time(self, actor: str | None = None) -> dict[str, object]:
        """Drop the moderator's time and fall back to `PUBLISH_TIME` from `.env`."""
        _ = actor
        self.db.conn.execute(
            "DELETE FROM runtime_settings WHERE key = ?", (PUBLISH_TIME_SETTING_KEY,)
        )
        self.db.conn.commit()
        self._apply_stored_publish_time()
        return self.publication_schedule()

    # --- Language quota chosen by the moderator ---------------------------

    def _apply_stored_language_quota(self) -> None:
        """Restore the moderator's language quota after a restart.

        Only the Russian share is stored; the English one is its complement, so the
        two can never be persisted into a state where they disagree. An unreadable
        stored value falls back to `.env` rather than stopping the service.
        """
        stored = self.db.read_runtime_setting(LANGUAGE_QUOTA_SETTING_KEY)
        if stored is None:
            self._ru_percent = ru_percent_from_ratio(self.settings.ru_ratio)
            return
        try:
            self._ru_percent = normalize_ru_percent(stored)
        except ValueError:
            self._ru_percent = ru_percent_from_ratio(self.settings.ru_ratio)

    @property
    def ru_percent(self) -> int:
        """Russian share as a whole percent, the form the console and labels use."""
        return self._ru_percent

    @property
    def ru_ratio(self) -> float:
        """Share of Russian material in a post: the moderator's, else `.env`."""
        return self._ru_percent / 100

    @property
    def en_ratio(self) -> float:
        """Complement of `ru_ratio`; the pair always sums to exactly 1."""
        return 1 - self._ru_percent / 100

    def language_quota(self) -> dict[str, object]:
        """Current quota, where it came from, and what it means for a post."""
        row = self.db.conn.execute(
            "SELECT value, updated_at, updated_by FROM runtime_settings WHERE key = ?",
            (LANGUAGE_QUOTA_SETTING_KEY,),
        ).fetchone()
        items = self.settings.items_per_post
        # The same arithmetic `select_items_with_ratio()` performs, so the console
        # promises exactly the split the selector will produce.
        target_ru = round(items * self.ru_ratio)
        return {
            "ru_percent": self._ru_percent,
            "en_percent": 100 - self._ru_percent,
            "ru_ratio": self.ru_ratio,
            "en_ratio": self.en_ratio,
            "env_ru_percent": ru_percent_from_ratio(self.settings.ru_ratio),
            "env_en_percent": 100 - ru_percent_from_ratio(self.settings.ru_ratio),
            "is_custom": row is not None,
            "updated_at": str(row["updated_at"]) if row is not None else None,
            "updated_by": str(row["updated_by"] or "") if row is not None else None,
            "items_per_post": items,
            "target_ru_items": target_ru,
            "target_en_items": items - target_ru,
            "min_ru_percent": MIN_RU_PERCENT,
            "max_ru_percent": MAX_RU_PERCENT,
        }

    @synchronized
    def update_language_quota(self, ru_percent: object, actor: str | None = None) -> dict[str, object]:
        """Persist the language quota for every following generation."""
        normalized = normalize_ru_percent(ru_percent)
        self.db.write_runtime_setting(LANGUAGE_QUOTA_SETTING_KEY, str(normalized), actor)
        self._apply_stored_language_quota()
        return self.language_quota()

    @synchronized
    def reset_language_quota(self, actor: str | None = None) -> dict[str, object]:
        """Drop the moderator's quota and fall back to `RU_RATIO`/`EN_RATIO` from `.env`."""
        _ = actor
        self.db.conn.execute(
            "DELETE FROM runtime_settings WHERE key = ?", (LANGUAGE_QUOTA_SETTING_KEY,)
        )
        self.db.conn.commit()
        self._apply_stored_language_quota()
        return self.language_quota()

    # --- Generation providers selected by the moderator -------------------

    def _apply_stored_provider_settings(self) -> None:
        """Restore the moderator's provider selection after a restart."""
        self.generator.set_provider_overrides(
            content_provider=self.db.read_runtime_setting(CONTENT_PROVIDER_SETTING_KEY),
            image_provider=self.db.read_runtime_setting(IMAGE_PROVIDER_SETTING_KEY),
        )

    def provider_settings(self) -> dict[str, object]:
        """Current selection, the provider it resolves to, and the available options."""
        content_selection = self.generator.content_provider_override or "auto"
        image_selection = self.generator.image_provider_override or "auto"
        return {
            "content_provider": content_selection,
            "image_provider": image_selection,
            "effective_content_provider": self.generator.resolve_content_provider(),
            "effective_image_provider": self.generator.resolve_image_provider(),
            "env_content_provider": self.settings.content_provider,
            "env_image_provider": self.settings.image_provider,
            "content_options": [
                {
                    "value": value,
                    "available": self.generator.content_provider_available(value),
                }
                for value in CONTENT_PROVIDER_CHOICES
            ],
            "image_options": [
                {
                    "value": value,
                    "available": self.generator.image_provider_available(value),
                }
                for value in IMAGE_PROVIDER_CHOICES
            ],
        }

    @synchronized
    def update_provider_settings(
        self,
        *,
        content_provider: str | None = None,
        image_provider: str | None = None,
        actor: str | None = None,
    ) -> dict[str, object]:
        """Persist a provider selection; unusable providers are rejected, not silently ignored."""
        if content_provider is not None:
            if content_provider not in CONTENT_PROVIDER_CHOICES:
                raise ValueError(
                    f"unsupported content provider '{content_provider}'; "
                    f"allowed: {', '.join(CONTENT_PROVIDER_CHOICES)}"
                )
            if not self.generator.content_provider_available(content_provider):
                raise ValueError(
                    f"content provider '{content_provider}' has no API key configured"
                )
        if image_provider is not None:
            if image_provider not in IMAGE_PROVIDER_CHOICES:
                raise ValueError(
                    f"unsupported image provider '{image_provider}'; "
                    f"allowed: {', '.join(IMAGE_PROVIDER_CHOICES)}"
                )
            if not self.generator.image_provider_available(image_provider):
                raise ValueError(
                    f"image provider '{image_provider}' has no API key configured"
                )
        if content_provider is not None:
            self.db.write_runtime_setting(
                CONTENT_PROVIDER_SETTING_KEY, content_provider, actor
            )
        if image_provider is not None:
            self.db.write_runtime_setting(
                IMAGE_PROVIDER_SETTING_KEY, image_provider, actor
            )
        self._apply_stored_provider_settings()
        return self.provider_settings()

    # --- Model and parameter presets chosen by the moderator --------------

    def _apply_stored_generation_profile(self) -> None:
        """Restore the moderator's tuning presets after a restart.

        Only the profile is applied here. The network the active preset pins is
        already in the provider keys, because activating a preset writes them --
        which keeps `_apply_stored_provider_settings()` the single path that
        decides which network runs, restart or not.
        """
        stored = read_stored_profile(
            self.db.read_runtime_setting(GENERATION_PROFILE_SETTING_KEY),
            self.settings,
        )
        self._generation_profile = stored.profile
        # Kept for the console and logged here: a preset a stricter validator
        # no longer accepts used to disappear without a word, and the next save
        # wrote the loss back over the row.
        self._generation_profile_error = stored.error
        if stored.error:
            logger.warning(
                "stored generation profile not applied as saved (%s dropped): %s",
                ", ".join(stored.dropped) or "nothing",
                stored.error,
            )
        self.generator.set_generation_profile(self._generation_profile)

    def generation_profile(self) -> dict[str, object]:
        """Presets, the standard one, the specs to render them, and provenance."""
        row = self.db.conn.execute(
            "SELECT updated_at, updated_by FROM runtime_settings WHERE key = ?",
            (GENERATION_PROFILE_SETTING_KEY,),
        ).fetchone()
        active = self._generation_profile.active(self.settings)
        return {
            **self._generation_profile.as_dict(),
            "active_preset": active.as_dict(),
            "default_preset": default_preset(self.settings).as_dict(),
            # The console renders its inputs from these and hardcodes no bound,
            # so the range it enforces and the range the server enforces are the
            # same table read twice rather than two tables kept in step by hand.
            "parameter_specs": {
                "text": [spec.as_dict(self.settings) for spec in text_parameter_specs()],
                "image": [spec.as_dict(self.settings) for spec in image_parameter_specs()],
            },
            "editor_preset": hydrate_preset_for_editor(
                default_preset(self.settings), self.settings
            ).as_dict(),
            "model_options": {
                provider: [dict(model) for model in builtin_models(provider)]
                for provider in ("deepseek", "gigachat", "yandexart")
            },
            "effective_models": {
                "deepseek": effective_text_preset(
                    self._generation_profile, self.settings
                ).model_for("deepseek", self.settings),
                "gigachat": effective_text_preset(
                    self._generation_profile, self.settings
                ).model_for("gigachat", self.settings),
                "yandexart": effective_image_preset(
                    self._generation_profile, self.settings
                ).model_for("yandexart", self.settings),
            },
            "limits": {
                "max_presets": MAX_PRESETS,
                "max_name_chars": MAX_NAME_CHARS,
                "thinking_safe_max_tokens": THINKING_SAFE_MAX_TOKENS,
            },
            "is_custom": row is not None,
            "updated_at": str(row["updated_at"]) if row is not None else None,
            "updated_by": (
                str(row["updated_by"]) if row is not None and row["updated_by"] else None
            ),
            # Why the stored document is not what the console shows, or `None`.
            "profile_error": self._generation_profile_error,
        }

    @synchronized
    def update_generation_profile(
        self,
        payload: dict[str, object],
        *,
        actor: str | None = None,
    ) -> dict[str, object]:
        """Validate and persist the whole preset document; invalid is rejected.

        The document is replaced rather than patched, for the reason the topic
        plan is: `active_preset_id` and the preset list have to stay consistent,
        and a partial write could leave the active preset pointing at something
        the same request deleted.
        """
        profile = validate_profile_payload(payload, self.settings, hydrate=True)
        self.db.write_runtime_setting(
            GENERATION_PROFILE_SETTING_KEY, serialize_profile(profile), actor
        )
        self._apply_stored_generation_profile()
        # Saving may have edited the preset that is currently switched on, and
        # that preset carries the network, so the selection has to follow.
        self._apply_preset_providers(actor=actor)
        return self.generation_profile()

    def _generation_provenance(self) -> dict[str, str]:
        """Model ids and preset this generation ran under, as metadata entries.

        Recorded even when the preset is the standard one, because "which model
        wrote this" stopped being answerable from `.env` the moment a moderator
        could change it -- and a retired model id that nobody could see in the
        record is what made this worth writing down.
        """
        preset = self.generator.active_preset()
        text_provider = self.generator.last_content_provider or ""
        image_provider = self.generator.last_image_provider or ""
        return {
            "content_model": (
                self.generator.active_model(text_provider) if text_provider else ""
            ),
            "image_model": (
                self.generator.active_model(image_provider) if image_provider else ""
            ),
            "generation_preset": preset.name,
            "generation_preset_id": preset.id,
        }

    def _apply_preset_providers(self, *, actor: str | None = None) -> None:
        """Push the active preset's networks into the provider keys.

        The standard preset pins nothing, so returning to it leaves the network
        selection exactly where the moderator last put it -- resetting the
        tuning is not a reason to also undo an unrelated choice. A locked engine
        (`apply_text` / `apply_image` false) is the same: that side stays on
        the desk selection and the standard model/parameters.
        """
        active = self._generation_profile.active(self.settings)
        if active.is_default:
            return
        wrote = False
        if active.apply_text:
            self.db.write_runtime_setting(
                CONTENT_PROVIDER_SETTING_KEY, active.content_provider, actor
            )
            wrote = True
        if active.apply_image:
            self.db.write_runtime_setting(
                IMAGE_PROVIDER_SETTING_KEY, active.image_provider, actor
            )
            wrote = True
        if wrote:
            self._apply_stored_provider_settings()

    @synchronized
    def activate_generation_preset(
        self,
        preset_id: str,
        *,
        actor: str | None = None,
    ) -> dict[str, object]:
        """Switch presets without resending the document.

        A separate operation because switching is the frequent one: making the
        console round-trip the whole list to change one field would let a stale
        tab silently revert somebody else's edit.
        """
        wanted = str(preset_id or "").strip().lower() or DEFAULT_PRESET_ID
        if wanted != DEFAULT_PRESET_ID and self._generation_profile.preset(wanted) is None:
            raise ValueError(f"пресет «{wanted}» отсутствует в списке")
        candidate = (
            default_preset(self.settings)
            if wanted == DEFAULT_PRESET_ID
            else self._generation_profile.preset(wanted)
        )
        assert candidate is not None  # guarded above
        # Credentials are checked here rather than at save time: a preset may be
        # written before its key is configured, but switching to one that cannot
        # run would break the next generation with no warning.
        if not candidate.is_default:
            if candidate.apply_text and not self.generator.content_provider_available(
                candidate.content_provider
            ):
                raise ValueError(
                    f"content provider '{candidate.content_provider}' has no API key configured"
                )
            if candidate.apply_image and not self.generator.image_provider_available(
                candidate.image_provider
            ):
                raise ValueError(
                    f"image provider '{candidate.image_provider}' has no API key configured"
                )
        updated = GenerationProfile(
            active_preset_id=wanted,
            presets=list(self._generation_profile.presets),
        )
        self.db.write_runtime_setting(
            GENERATION_PROFILE_SETTING_KEY, serialize_profile(updated), actor
        )
        self._apply_stored_generation_profile()
        self._apply_preset_providers(actor=actor)
        return self.generation_profile()

    @synchronized
    def reset_generation_profile(self, actor: str | None = None) -> dict[str, object]:
        """Drop every saved preset and go back to the standard one.

        The row is removed rather than overwritten, so `is_custom` goes back to
        reporting that the configuration is what is in effect.
        """
        _ = actor
        self.db.conn.execute(
            "DELETE FROM runtime_settings WHERE key = ?", (GENERATION_PROFILE_SETTING_KEY,)
        )
        self.db.conn.commit()
        self._apply_stored_generation_profile()
        return self.generation_profile()

    # --- Weekly topics defined by the moderator ---------------------------

    def _apply_stored_topic_plan(self) -> None:
        """Restore the moderator's topic plan after a restart.

        A saved plan governs every future week until it is edited again -- there is
        no weekly re-approval -- so this runs once at startup and after every save.
        """
        self._topic_plan = parse_plan(
            self.db.read_runtime_setting(TOPIC_PLAN_SETTING_KEY),
            self.settings,
        )
        self.generator.set_topic_catalogue(self._topic_plan)

    def topic_plan(self) -> dict[str, object]:
        """Current plan, the weekday rows to render it against, and its provenance."""
        row = self.db.conn.execute(
            "SELECT updated_at, updated_by FROM runtime_settings WHERE key = ?",
            (TOPIC_PLAN_SETTING_KEY,),
        ).fetchone()
        return {
            **self._topic_plan.as_dict(),
            "is_custom": row is not None,
            "updated_at": str(row["updated_at"]) if row is not None else None,
            "updated_by": (str(row["updated_by"]) if row is not None and row["updated_by"] else None),
            "weekdays": weekday_options(),
            "weekdays_en": weekday_options("en"),
        }

    @synchronized
    def update_topic_plan(
        self,
        payload: dict[str, object],
        *,
        actor: str | None = None,
    ) -> dict[str, object]:
        """Validate and persist a topic plan; an invalid plan is rejected, not trimmed.

        The new plan applies to the next generation run. Material already generated
        keeps the topic and the labels frozen into its `metadata_json`, so a rename
        never rewrites what has already been published.
        """
        plan = validate_plan_payload(payload)
        self.db.write_runtime_setting(
            TOPIC_PLAN_SETTING_KEY, serialize_plan(plan), actor
        )
        self._apply_stored_topic_plan()
        return self.topic_plan()

    @synchronized
    def reset_topic_plan(self) -> dict[str, object]:
        """Drop the moderator's plan and fall back to the `.env` topics.

        The stored revision is removed rather than overwritten, so `is_custom`
        goes back to reporting that the configuration is in effect.
        """
        self.db.conn.execute(
            "DELETE FROM runtime_settings WHERE key = ?", (TOPIC_PLAN_SETTING_KEY,)
        )
        self.db.conn.commit()
        self._apply_stored_topic_plan()
        return self.topic_plan()

    def _reconcile_persisted_data(self) -> None:
        """Upgrade records created by older service versions without losing content."""
        self.db.conn.execute(
            "UPDATE post_drafts SET state = 'superseded' WHERE state = 'suspended'"
        )
        self.db.conn.execute(
            "UPDATE published_posts SET visibility = 'public' "
            "WHERE visibility IS NULL OR visibility NOT IN ('public', 'unpublished', 'hidden')"
        )
        self.db.conn.execute(
            "UPDATE weekly_summaries SET visibility = 'public' "
            "WHERE visibility IS NULL OR visibility NOT IN ('public', 'unpublished', 'hidden')"
        )
        self.db.conn.execute(
            """
            UPDATE weekly_summaries
            SET state = CASE
              WHEN visibility IN ('public', 'hidden') THEN 'published'
              ELSE 'awaiting_moderation'
            END
            WHERE state IS NULL OR state NOT IN (
              'awaiting_moderation', 'approved', 'rejected', 'expired_sla',
              'superseded', 'published', 'skipped'
            )
            """
        )
        self.db.conn.execute(
            """
            UPDATE weekly_summaries
            SET state = 'awaiting_moderation'
            WHERE visibility = 'unpublished' AND state = 'published'
            """
        )
        duplicate_dates = self.db.conn.execute(
            """
            SELECT post_date, MAX(id) AS keep_id
            FROM published_posts
            WHERE visibility = 'public'
            GROUP BY post_date
            HAVING COUNT(*) > 1
            """
        ).fetchall()
        for duplicate in duplicate_dates:
            self.db.conn.execute(
                """
                UPDATE published_posts
                SET visibility = 'unpublished'
                WHERE post_date = ? AND visibility = 'public' AND id != ?
                """,
                (duplicate["post_date"], duplicate["keep_id"]),
            )
        self.db.conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS uq_published_posts_public_date
            ON published_posts(post_date)
            WHERE visibility = 'public'
            """
        )
        for table in ("post_drafts", "published_posts", "weekly_summaries"):
            rows = self.db.conn.execute(
                f"SELECT rowid AS _rowid, source_links_json FROM {table}"
            ).fetchall()
            for row in rows:
                enriched = self.resolve_source_links_json(row["source_links_json"])
                self.db.conn.execute(
                    f"UPDATE {table} SET source_links_json = ? WHERE rowid = ?",
                    (json.dumps(enriched, ensure_ascii=False), row["_rowid"]),
                )
        for table in ("post_drafts", "published_posts"):
            rows = self.db.conn.execute(
                f"SELECT rowid AS _rowid, body_ru, body_en FROM {table}"
            ).fetchall()
            for row in rows:
                body = self.generator.enforce_body_length(row["body_ru"])
                if body != row["body_ru"]:
                    self.db.conn.execute(
                        f"UPDATE {table} SET body_ru = ? WHERE rowid = ?",
                        (body, row["_rowid"]),
                    )
                # Rows written before the bilingual feature keep `body_en` NULL and
                # are never translated here: startup must not call a provider.
                if not row["body_en"]:
                    continue
                body_en = self.generator.enforce_body_length(row["body_en"], language="en")
                if body_en != row["body_en"]:
                    self.db.conn.execute(
                        f"UPDATE {table} SET body_en = ? WHERE rowid = ?",
                        (body_en, row["_rowid"]),
                    )
        self.db.conn.commit()

    def resolve_source_links_json(self, value: str | None) -> list[SourceLink]:
        if not value:
            return []
        try:
            raw = json.loads(value)
        except json.JSONDecodeError:
            return []
        links = normalize_source_links(raw)
        resolved: list[SourceLink] = []
        for link in links:
            title = link["title"]
            if title == link["url"]:
                row = self.db.conn.execute(
                    """
                    SELECT title
                    FROM news_normalized
                    WHERE canonical_url = ?
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (link["url"],),
                ).fetchone()
                if row is None:
                    row = self.db.conn.execute(
                        """
                        SELECT title
                        FROM news_raw
                        WHERE url = ? OR rtrim(url, '/') = rtrim(?, '/')
                        ORDER BY id DESC
                        LIMIT 1
                        """,
                        (link["url"], link["url"]),
                    ).fetchone()
                if row is not None and row["title"]:
                    title = str(row["title"])
            recovered: SourceLink = {**link, "title": title}
            resolved.append(recovered)
        return unique_source_links(resolved)

    @staticmethod
    def normalize_state(state: str) -> DraftState:
        normalized = "superseded" if state == "suspended" else state
        return cast(DraftState, normalized)

    def actions_for_state(self, state: str) -> tuple[str, ...]:
        return allowed_actions(self.normalize_state(state))

    def actions_for_publication(
        self,
        state: str,
        visibility: str | None,
        *,
        scheduled: bool = False,
    ) -> tuple[str, ...]:
        return allowed_publication_actions(
            self.normalize_state(state), visibility, scheduled=scheduled
        )

    def _ensure_draft_image(self, draft_id: str) -> str:
        """Generate and persist a missing cover before approval or publication."""
        return self._apply_draft_cover(draft_id, force=False)

    @usage_owned(IMAGE_OWNER_DRAFT, "draft_id")
    def _apply_draft_cover(self, draft_id: str, *, force: bool) -> str:
        """Generate a cover from the stored `body_ru` and persist it on the draft.

        With `force=False` an existing cover is kept as-is. With `force=True` the
        moderator asked for a new cover for unchanged text: the previous cover is
        replaced only when the provider returns a new one, so a provider failure
        never leaves the draft without an image.

        A moderator's recommendation for the cover and a hand-written image prompt
        are read from the draft's own metadata rather than passed in, so every
        route that regenerates a cover -- the button, an approval that repairs a
        missing one, a save from the edit form -- obeys them without having to
        remember to forward them.
        """
        row = self.db.conn.execute(
            """
            SELECT body_ru, image_url, metadata_json
            FROM post_drafts
            WHERE draft_id = ?
            """,
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        if row["image_url"] and not force:
            return str(row["image_url"])

        try:
            metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
        except json.JSONDecodeError:
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}
        topic = str(metadata.get("topic") or self.resolve_topic_for_date())

        self.generator.drain_prompt_logs()
        image_url = self._persist_cover(
            self.generator.generate_image(
                row["body_ru"],
                topic=topic,
                guidance=metadata.get(IMAGE_GUIDANCE_METADATA_KEY),
                prompt_override=metadata.get(IMAGE_PROMPT_METADATA_KEY),
            ),
            owner_kind=IMAGE_OWNER_DRAFT,
            owner_id=draft_id,
        )
        new_logs = self.generator.drain_prompt_logs()
        merge_prompt_logs(metadata, new_logs)
        metadata["image_provider"] = (
            self.generator.last_image_provider or self.generator.resolve_image_provider()
        )
        # The prompt that produced the cover in force, so the console can show it
        # beside the image without joining against the history table.
        if self.generator.last_image_prompt:
            metadata["image_prompt"] = self.generator.last_image_prompt
            metadata["image_prompt_source"] = self.generator.last_image_prompt_source or ""

        if not image_url:
            detail = self.generator.last_image_error or "unknown provider error"
            metadata["image_generation_error"] = detail
            self.db.conn.execute(
                "UPDATE post_drafts SET metadata_json = ? WHERE draft_id = ?",
                (json.dumps(metadata, ensure_ascii=False), draft_id),
            )
            self.db.conn.commit()
            raise ValueError(f"image generation failed: {detail}")

        metadata.pop("image_generation_error", None)
        # A freshly generated cover is no longer an inherited one.
        metadata.pop("image_fallback", None)
        metadata.pop("image_inherited_from", None)
        self.db.conn.execute(
            """
            UPDATE post_drafts
            SET image_url = ?, metadata_json = ?
            WHERE draft_id = ?
            """,
            (image_url, json.dumps(metadata, ensure_ascii=False), draft_id),
        )
        # Keep an existing publication of the same draft in sync with its cover.
        self.db.conn.execute(
            "UPDATE published_posts SET image_url = ? WHERE draft_id = ?",
            (image_url, draft_id),
        )
        self.db.conn.commit()
        return image_url

    @generating
    @usage_scoped("regenerate_image")
    @synchronized
    def regenerate_draft_image(
        self,
        draft_id: str,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
    ) -> dict[str, str]:
        """Replace only the cover of a draft; `body_ru` and its sources stay untouched."""
        existing = self._event_for_request(request_id)
        if existing is not None:
            row = self.db.conn.execute(
                "SELECT state, image_url FROM post_drafts WHERE draft_id = ?",
                (existing["draft_id"],),
            ).fetchone()
            if row is None:
                raise ValueError("draft not found")
            return {
                "draft_id": existing["draft_id"],
                "state": row["state"],
                "image_url": row["image_url"] or "",
            }

        row = self.db.conn.execute(
            "SELECT state FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        current = self.normalize_state(row["state"])
        if "regenerate_image" not in self.actions_for_state(current):
            raise ValueError(f"action 'regenerate_image' is unavailable for status '{current}'")

        image_url = self._apply_draft_cover(draft_id, force=True)
        self.db.conn.execute(
            """
            INSERT INTO moderation_events(draft_id, request_id, action, actor, comment_text, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (
                draft_id,
                request_id,
                "regenerate_image",
                actor,
                comment_text,
                utc_now_naive().isoformat(),
            ),
        )
        self.db.conn.commit()
        return {"draft_id": draft_id, "state": current, "image_url": image_url}

    def _draft_translation(self, draft_id: str) -> str | None:
        """English edition of an existing draft, including the published copy."""
        row = self.db.conn.execute(
            """
            SELECT COALESCE(NULLIF(d.body_en, ''), NULLIF(p.body_en, '')) AS body_en
            FROM post_drafts d
            LEFT JOIN published_posts p ON p.draft_id = d.draft_id
            WHERE d.draft_id = ?
            """,
            (draft_id,),
        ).fetchone()
        if row is None or not row["body_en"]:
            return None
        return str(row["body_en"])

    def _ensure_draft_translation(self, draft_id: str) -> str:
        """Translate a draft that has no English text yet, before publication."""
        return self._apply_draft_translation(draft_id, force=False)

    @usage_owned(IMAGE_OWNER_DRAFT, "draft_id")
    def _apply_draft_translation(self, draft_id: str, *, force: bool) -> str:
        """Translate the stored `body_ru` and persist it as `body_en`.

        With `force=False` an existing translation is kept. With `force=True` the
        moderator asked for a new English edition of unchanged text: the previous
        translation is replaced only when the provider returns a new one, so a
        failure never leaves the draft without an English version.
        """
        row = self.db.conn.execute(
            """
            SELECT body_ru, body_en, source_links_json, metadata_json
            FROM post_drafts
            WHERE draft_id = ?
            """,
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        if row["body_en"] and not force:
            return str(row["body_en"])

        try:
            metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
        except json.JSONDecodeError:
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}

        self.generator.drain_prompt_logs()
        topic = str(metadata.get("topic") or "")
        body_en = self.generator.translate_to_en(
            row["body_ru"],
            topic_label=str(
                metadata.get("topic_label") or self.generator.topic_label(topic)
            ),
            topic_label_en=str(
                metadata.get("topic_label_en") or self.generator.topic_label(topic, "en")
            ),
        )
        # The English headlines of the sources belong to the same edition, so a
        # rebuild refreshes them together with the body.
        source_links = self.generator.translate_source_titles(
            self.resolve_source_links_json(row["source_links_json"]),
            force=force,
        )
        new_logs = self.generator.drain_prompt_logs()
        merge_prompt_logs(metadata, new_logs)
        metadata["translation_provider"] = self.generator.last_translation_provider or ""

        if not body_en:
            detail = self.generator.last_translation_error or "unknown provider error"
            metadata["translation_error"] = detail
            self.db.conn.execute(
                "UPDATE post_drafts SET metadata_json = ? WHERE draft_id = ?",
                (json.dumps(metadata, ensure_ascii=False), draft_id),
            )
            self.db.conn.commit()
            raise ValueError(f"translation failed: {detail}")

        metadata.pop("translation_error", None)
        # A freshly generated translation is no longer an inherited one.
        metadata.pop("translation_fallback", None)
        metadata.pop("translation_inherited_from", None)
        source_links_json = json.dumps(source_links, ensure_ascii=False)
        self.db.conn.execute(
            """
            UPDATE post_drafts
            SET body_en = ?, source_links_json = ?, metadata_json = ?
            WHERE draft_id = ?
            """,
            (body_en, source_links_json, json.dumps(metadata, ensure_ascii=False), draft_id),
        )
        # Keep an existing publication of the same draft in sync with its text.
        self.db.conn.execute(
            "UPDATE published_posts SET body_en = ?, source_links_json = ? WHERE draft_id = ?",
            (body_en, source_links_json, draft_id),
        )
        self.db.conn.commit()
        return body_en

    @usage_owned(IMAGE_OWNER_DRAFT, "draft_id")
    def _apply_draft_review(self, draft_id: str, *, rounds: int) -> dict[str, object]:
        """Send the stored `body_ru` through `rounds` more author/editor cycles.

        The sources are the ones the post was written from: this is another pass over
        the same evidence, not a new selection. The cover is left alone -- the review
        revises text -- and the English edition is rebuilt afterwards, because Russian
        is the source of truth and a translation of the superseded text would
        contradict the post it sits under.

        A recommendation the moderator stored on this draft is read from its own
        metadata and carried into the loop, so it applies to this pass and to every
        later one until it is cleared.
        """
        row = self.db.conn.execute(
            """
            SELECT body_ru, body_en, source_links_json, metadata_json
            FROM post_drafts
            WHERE draft_id = ?
            """,
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")

        try:
            metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
        except json.JSONDecodeError:
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}

        if not self.settings.editorial_review_enabled:
            raise ValueError(
                "editorial review is disabled: set EDITORIAL_REVIEW_ENABLED=true to run extra cycles"
            )
        provider = self.generator.resolve_review_provider()
        if provider not in LLM_TEXT_PROVIDERS:
            # The offline provider has no critic, so the loop would return the text
            # untouched and the moderator would read that as a review that passed.
            raise ValueError(
                f"editorial review needs a DeepSeek or GigaChat provider; current is '{provider}'"
            )

        body = str(row["body_ru"] or "")
        if not body.strip():
            raise ValueError("draft has no Russian text to review")

        topic = str(metadata.get("topic") or self.resolve_topic_for_date())
        source_links = self.resolve_source_links_json(row["source_links_json"])

        self.generator.drain_prompt_logs()
        reviewed = self.generator.run_editorial_review(
            body,
            topic=topic,
            sources=self.generator.source_digest_from_links(source_links),
            max_rounds=rounds,
            moderator_notes=metadata.get(TEXT_GUIDANCE_METADATA_KEY),
        )
        review = self.generator.last_editorial_review
        new_logs = self.generator.drain_prompt_logs()

        merge_prompt_logs(metadata, new_logs)

        if not review.get("enabled"):
            detail = str(review.get("error") or "the editor returned no readable verdict")
            metadata["editorial_review_error"] = detail
            self.db.conn.execute(
                "UPDATE post_drafts SET metadata_json = ? WHERE draft_id = ?",
                (json.dumps(metadata, ensure_ascii=False), draft_id),
            )
            self.db.conn.commit()
            raise ValueError(f"editorial review failed: {detail}")

        new_body = self.generator.enforce_body_length(reviewed)
        body_changed = new_body.strip() != body.strip()
        metadata.update(editorial_review_metadata(review))
        # How much work this material has had in total, across every manual request.
        # `editorial_review_rounds` is the last run alone and would keep resetting.
        previous_cycles = 0
        try:
            previous_cycles = int(str(metadata.get("editorial_review_manual_cycles") or 0))
        except ValueError:
            previous_cycles = 0
        metadata["editorial_review_manual_cycles"] = str(previous_cycles + int(review.get("rounds") or 0))

        self.db.conn.execute(
            "UPDATE post_drafts SET body_ru = ?, metadata_json = ? WHERE draft_id = ?",
            (new_body, json.dumps(metadata, ensure_ascii=False), draft_id),
        )
        self.db.conn.execute(
            "UPDATE published_posts SET body_ru = ? WHERE draft_id = ?",
            (new_body, draft_id),
        )
        self.db.conn.commit()

        translation_error = ""
        if body_changed:
            try:
                self._apply_draft_translation(draft_id, force=True)
            except ValueError as exc:
                # The Russian edition is already reviewed and stored; losing the
                # translation must not undo that. The previous English text stays in
                # place and the moderator is told it is now behind.
                translation_error = str(exc)

        return {
            "draft_id": draft_id,
            "body_ru": new_body,
            "body_changed": body_changed,
            "rounds": int(review.get("rounds") or 0),
            "verdict": str(review.get("verdict") or ""),
            "ready": bool(review.get("ready")),
            "fact_check_ran": bool(review.get("fact_check_ran")),
            "revisions_applied": int(review.get("revisions_applied") or 0),
            "translation_error": translation_error,
        }

    @staticmethod
    def _clean_moderator_note(value: str | None, *, field: str) -> str | None:
        """One free-text field of the edit form, or `None` when it was not sent.

        An empty string is not the same as an absent one and must not be folded
        into it: absent means "leave the stored instruction alone", empty means
        "withdraw it". Without that distinction a moderator could type a
        recommendation but never take it back, and it would keep steering every
        later review of the post.
        """

        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) > MAX_MODERATOR_NOTE_CHARS:
            raise ValueError(
                f"{field} must be at most {MAX_MODERATOR_NOTE_CHARS} characters"
            )
        return cleaned

    @staticmethod
    def _apply_note_metadata(metadata: dict[str, str], key: str, value: str | None) -> None:
        if value is None:
            return
        if value:
            metadata[key] = value
        else:
            metadata.pop(key, None)

    @generating
    @usage_scoped("edit")
    @synchronized
    def edit_draft(
        self,
        draft_id: str,
        request_id: str,
        actor: str,
        *,
        body_ru: str | None = None,
        body_en: str | None = None,
        text_guidance: str | None = None,
        image_guidance: str | None = None,
        image_prompt: str | None = None,
        run_review: bool = False,
        rounds: int = 1,
        regenerate_image: bool = False,
        comment_text: str | None = None,
    ) -> dict[str, object]:
        """Moderator corrections to a draft, in one atomic save.

        Four kinds of correction, deliberately in one call rather than four
        endpoints: they are one editorial decision, and a moderator who rewrites
        a paragraph *and* asks for a new cover means the cover to be generated
        from the rewritten text. Split across calls, the order would be theirs to
        get right, and getting it wrong would be silent.

        - `body_ru` / `body_en` replace the text outright. A human wrote it, so it
          is stored verbatim: no length enforcement, no structure repair, no
          rewrite. `enforce_body_length()` pads a short body with a canned
          paragraph, which is exactly what a moderator editing by hand does not
          want done to their words.
        - `text_guidance` is a recommendation for the author/editor/fact-check
          loop, `image_guidance` one for the art director, and `image_prompt` a
          finished prompt that replaces the art director entirely. All three are
          stored on the draft and keep applying to later runs until cleared, so
          `""` withdraws one and `None` leaves it as it is.
        - `run_review` sends the result through the loop; `regenerate_image`
          rebuilds the cover. Both read the instructions just saved.

        The text is committed before either of those runs, and a failure in
        either is reported rather than raised: the moderator's own words are
        already saved, and losing them because a provider was down would be the
        worse outcome. The caller sees `review_error` / `image_error` and can
        retry the generation alone.
        """

        if rounds < 1 or rounds > MAX_MANUAL_REVIEW_ROUNDS:
            raise ValueError(
                f"review rounds must be between 1 and {MAX_MANUAL_REVIEW_ROUNDS}"
            )

        existing = self._event_for_request(request_id)
        if existing is not None:
            return self._draft_edit_result(existing["draft_id"])

        row = self.db.conn.execute(
            """
            SELECT state, body_ru, body_en, metadata_json
            FROM post_drafts
            WHERE draft_id = ?
            """,
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        current = self.normalize_state(row["state"])
        if "edit" not in self.actions_for_state(current):
            raise ValueError(f"action 'edit' is unavailable for status '{current}'")

        try:
            metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
        except json.JSONDecodeError:
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}

        text_guidance = self._clean_moderator_note(text_guidance, field="text_guidance")
        image_guidance = self._clean_moderator_note(image_guidance, field="image_guidance")
        image_prompt = self._clean_moderator_note(image_prompt, field="image_prompt")

        stored_ru = str(row["body_ru"] or "")
        stored_en = str(row["body_en"] or "")
        # A body is never legitimately empty, so a blank field can only mean "I am
        # not editing this one" -- unlike a recommendation, where blank is how a
        # moderator takes one back.
        new_ru = (body_ru or "").strip()
        new_en = (body_en or "").strip()
        for field, value in (("body_ru", new_ru), ("body_en", new_en)):
            if len(value) > MAX_MANUAL_BODY_CHARS:
                raise ValueError(f"{field} must be at most {MAX_MANUAL_BODY_CHARS} characters")

        body_changed = bool(new_ru) and new_ru != stored_ru.strip()
        translation_edited = bool(new_en) and new_en != stored_en.strip()

        if body_changed:
            metadata["manual_edit_at"] = utc_now_naive().isoformat()
            metadata["manual_edit_by"] = actor
            try:
                edits = int(str(metadata.get("manual_edit_count") or 0))
            except ValueError:
                edits = 0
            metadata["manual_edit_count"] = str(edits + 1)
            # The stored verdict was passed on a text that no longer exists.
            # Leaving it would show the moderator an approval of someone else's
            # words next to their own.
            for key in EDITORIAL_REVIEW_VERDICT_KEYS:
                metadata.pop(key, None)
        if translation_edited:
            metadata["translation_provider"] = "moderator"
            metadata.pop("translation_error", None)
            metadata.pop("translation_fallback", None)
            metadata.pop("translation_inherited_from", None)

        self._apply_note_metadata(metadata, TEXT_GUIDANCE_METADATA_KEY, text_guidance)
        self._apply_note_metadata(metadata, IMAGE_GUIDANCE_METADATA_KEY, image_guidance)
        self._apply_note_metadata(metadata, IMAGE_PROMPT_METADATA_KEY, image_prompt)

        final_ru = new_ru if body_changed else stored_ru
        final_en = new_en if translation_edited else (stored_en or None)
        self.db.conn.execute(
            """
            UPDATE post_drafts
            SET body_ru = ?, body_en = ?, metadata_json = ?
            WHERE draft_id = ?
            """,
            (final_ru, final_en, json.dumps(metadata, ensure_ascii=False), draft_id),
        )
        # A published material carries a copy of the text, so an edit that does not
        # follow it there would leave the site showing the version the moderator
        # just replaced. Every other text-changing path in this service does the
        # same.
        self.db.conn.execute(
            "UPDATE published_posts SET body_ru = ?, body_en = ? WHERE draft_id = ?",
            (final_ru, final_en, draft_id),
        )
        self.db.conn.execute(
            """
            INSERT INTO moderation_events(draft_id, request_id, action, actor, comment_text, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (draft_id, request_id, "edit", actor, comment_text, utc_now_naive().isoformat()),
        )
        self.db.conn.commit()

        review: dict[str, object] | None = None
        review_error = ""
        translation_error = ""
        image_error = ""

        if run_review:
            try:
                review = self._apply_draft_review(draft_id, rounds=rounds)
                translation_error = str(review.get("translation_error") or "")
            except ValueError as exc:
                review_error = str(exc)
        elif body_changed and not translation_edited:
            # The English edition now translates a text that is gone. Rebuilding it
            # is best effort: the Russian edition is the source of truth and is
            # already saved, so a translation failure downgrades the post to
            # "English is behind" rather than undoing the edit.
            try:
                self._apply_draft_translation(draft_id, force=True)
            except ValueError as exc:
                translation_error = str(exc)

        if regenerate_image:
            try:
                self._apply_draft_cover(draft_id, force=True)
            except ValueError as exc:
                image_error = str(exc)

        result = self._draft_edit_result(draft_id)
        result.update(
            {
                "body_changed": body_changed or bool(review and review.get("body_changed")),
                "review": review,
                "review_error": review_error,
                "translation_error": translation_error,
                "image_error": image_error,
            }
        )
        return result

    def _draft_edit_result(self, draft_id: str) -> dict[str, object]:
        """The draft as the edit form should redraw it after a save."""

        row = self.db.conn.execute(
            """
            SELECT state, body_ru, body_en, image_url, metadata_json
            FROM post_drafts
            WHERE draft_id = ?
            """,
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        try:
            metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
        except json.JSONDecodeError:
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}
        return {
            "draft_id": draft_id,
            "state": self.normalize_state(row["state"]),
            "body_ru": row["body_ru"] or "",
            "body_en": row["body_en"] or "",
            "image_url": row["image_url"] or "",
            "text_guidance": str(metadata.get(TEXT_GUIDANCE_METADATA_KEY) or ""),
            "image_guidance": str(metadata.get(IMAGE_GUIDANCE_METADATA_KEY) or ""),
            "image_prompt": str(metadata.get(IMAGE_PROMPT_METADATA_KEY) or ""),
            "body_changed": False,
            "review": None,
            "review_error": "",
            "translation_error": "",
            "image_error": "",
        }

    @generating
    @usage_scoped("review")
    @synchronized
    def review_draft_again(
        self,
        draft_id: str,
        request_id: str,
        actor: str,
        rounds: int,
        comment_text: str | None = None,
    ) -> dict[str, object]:
        """Extra editorial cycles asked for by a moderator on a finished post."""
        if rounds < 1 or rounds > MAX_MANUAL_REVIEW_ROUNDS:
            raise ValueError(
                f"review rounds must be between 1 and {MAX_MANUAL_REVIEW_ROUNDS}"
            )

        existing = self._event_for_request(request_id)
        if existing is not None:
            row = self.db.conn.execute(
                "SELECT state, body_ru, metadata_json FROM post_drafts WHERE draft_id = ?",
                (existing["draft_id"],),
            ).fetchone()
            if row is None:
                raise ValueError("draft not found")
            try:
                stored = json.loads(row["metadata_json"] or "{}")
            except json.JSONDecodeError:
                stored = {}
            return {
                "draft_id": existing["draft_id"],
                "state": row["state"],
                "body_ru": row["body_ru"] or "",
                "body_changed": False,
                "rounds": int(str(stored.get("editorial_review_rounds") or 0) or 0),
                "verdict": str(stored.get("editorial_review_verdict") or ""),
                "ready": str(stored.get("editorial_review_ready") or "") == "true",
                "fact_check_ran": False,
                "revisions_applied": 0,
                "translation_error": "",
            }

        row = self.db.conn.execute(
            "SELECT state FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        current = self.normalize_state(row["state"])
        if "review" not in self.actions_for_state(current):
            raise ValueError(f"action 'review' is unavailable for status '{current}'")

        result = self._apply_draft_review(draft_id, rounds=rounds)
        self.db.conn.execute(
            """
            INSERT INTO moderation_events(draft_id, request_id, action, actor, comment_text, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (
                draft_id,
                request_id,
                "review",
                actor,
                comment_text,
                utc_now_naive().isoformat(),
            ),
        )
        self.db.conn.commit()
        return {**result, "state": current}

    @generating
    @usage_scoped("regenerate_translation")
    @synchronized
    def regenerate_draft_translation(
        self,
        draft_id: str,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
    ) -> dict[str, str]:
        """Replace only the English edition; `body_ru`, cover and sources stay put."""
        existing = self._event_for_request(request_id)
        if existing is not None:
            row = self.db.conn.execute(
                "SELECT state, body_en FROM post_drafts WHERE draft_id = ?",
                (existing["draft_id"],),
            ).fetchone()
            if row is None:
                raise ValueError("draft not found")
            return {
                "draft_id": existing["draft_id"],
                "state": row["state"],
                "body_en": row["body_en"] or "",
            }

        row = self.db.conn.execute(
            "SELECT state FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        current = self.normalize_state(row["state"])
        if "regenerate_translation" not in self.actions_for_state(current):
            raise ValueError(
                f"action 'regenerate_translation' is unavailable for status '{current}'"
            )

        body_en = self._apply_draft_translation(draft_id, force=True)
        self.db.conn.execute(
            """
            INSERT INTO moderation_events(draft_id, request_id, action, actor, comment_text, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (
                draft_id,
                request_id,
                "regenerate_translation",
                actor,
                comment_text,
                utc_now_naive().isoformat(),
            ),
        )
        self.db.conn.commit()
        return {"draft_id": draft_id, "state": current, "body_en": body_en}

    @generating
    @usage_scoped("ingest")
    def ingest_from_sources(
        self,
        scheduled_post_date: str | None = None,
        *,
        moderation_deadline_floor: datetime | None = None,
        actor: str | None = None,
        parent_draft_id: str | None = None,
        regenerate_attempts: int = 0,
        extra_metadata: dict[str, str] | None = None,
        fallback_image_url: str | None = None,
    ) -> Draft:
        topic = self.resolve_topic_for_date(scheduled_post_date)
        gnews_query = self._build_gnews_query_for_topic(topic)
        rss_items = self.sources.fetch_rss(self.settings.rss_urls)
        source_warnings = list(self.sources.fetch_warnings)
        gnews_items = self.sources.fetch_gnews(
            self.settings.gnews_api_key,
            query=gnews_query,
        )
        source_warnings.extend(self.sources.fetch_warnings)
        return self.ingest_and_prepare(
            rss_items + gnews_items,
            scheduled_post_date=scheduled_post_date,
            topic=topic,
            source_warnings=source_warnings,
            moderation_deadline_floor=moderation_deadline_floor,
            parent_draft_id=parent_draft_id,
            regenerate_attempts=regenerate_attempts,
            extra_metadata=extra_metadata,
            fallback_image_url=fallback_image_url,
        )

    @generating
    def ingest_and_prepare(
        self,
        raw_items: list[RawNewsItem],
        scheduled_post_date: str | None = None,
        topic: str | None = None,
        source_warnings: list[str] | None = None,
        *,
        parent_draft_id: str | None = None,
        regenerate_attempts: int = 0,
        moderation_deadline_at: datetime | None = None,
        moderation_deadline_floor: datetime | None = None,
        extra_metadata: dict[str, str] | None = None,
        persist_raw_items: bool = True,
        fallback_image_url: str | None = None,
        fallback_body_en: str | None = None,
    ) -> Draft:
        from app.ingestion import normalize_items

        resolved_topic = topic or self.resolve_topic_for_date(scheduled_post_date)
        normalized = unique_news_items(normalize_items(raw_items), by_title=True)
        if persist_raw_items:
            # The only database work before the models: the feed as fetched and
            # as normalised. Locked on its own so the generation below -- minutes
            # of model calls -- runs with `db.lock` free (`tests/test_lock_contention.py`).
            with self.db.lock:
                for item in raw_items:
                    self.db.insert_raw_news(
                        item.source_name,
                        item.title,
                        item.url,
                        item.language,
                        item.published_at,
                    )
                self.db.insert_normalized_news(normalized)
        # Minted before any model call, not just before the cover: the spend
        # ledger names every request after the draft it is for, and a draft
        # that fails validation after the model answered is still a bill.
        draft_id = str(uuid.uuid4())
        with usage_owner(IMAGE_OWNER_DRAFT, draft_id):
            self.generator.drain_prompt_logs()
            # Semantic selection ranks; it does not close the pool. A short LLM cut
            # (typical of GigaChat) used to become the only input to the language
            # quota, so a bilingual day still produced four Russian links.
            pool_limit = max(
                self.settings.items_per_post * 3,
                self.settings.topic_selection_min_items,
            )
            thematic_candidates, thematic_reason = self.generator.select_items_for_topic(
                normalized,
                topic=resolved_topic,
                limit=pool_limit,
            )
            candidate_pool, expand_reason = self.generator.expand_topic_pool(
                thematic_candidates,
                normalized,
                resolved_topic,
                target_size=pool_limit,
                ru_ratio=self.ru_ratio,
                minimum=self.settings.topic_selection_min_items,
            )
            if expand_reason:
                thematic_reason = (
                    f"{thematic_reason}; {expand_reason}" if thematic_reason else expand_reason
                )
            selected, fallback_reason = select_items_with_ratio(
                candidate_pool,
                items_per_post=self.settings.items_per_post,
                ru_ratio=self.ru_ratio,
            )

            rss_count = sum(1 for item in raw_items if item.source_name != "gnews")
            gnews_count = sum(1 for item in raw_items if item.source_name == "gnews")
            body, source_links = self.generator.generate_post(selected, topic=resolved_topic)
            editorial_review = self.generator.last_editorial_review
            source_links = self.generator.translate_source_titles(source_links)
            body_en = self.generator.translate_to_en(
                body,
                topic_label=self.generator.topic_label(resolved_topic),
                topic_label_en=self.generator.topic_label(resolved_topic, "en"),
            )
            translation_error = self.generator.last_translation_error
            translation_inherited = False
            if not body_en and fallback_body_en:
                # A regeneration whose translation failed keeps the parent's English
                # edition rather than losing the language entirely.
                body_en = fallback_body_en
                translation_inherited = True
            image_url = self._persist_cover(
                self.generator.generate_image(body, topic=resolved_topic),
                owner_kind=IMAGE_OWNER_DRAFT,
                owner_id=draft_id,
            )
        image_error = self.generator.last_image_error
        prompt_logs = self.generator.drain_prompt_logs()
        image_inherited = False
        if self.settings.image_required and not image_url:
            if fallback_image_url:
                image_url = fallback_image_url
                image_inherited = True
                # The new draft did not commission this cover, but it is the cover
                # it will be published with, so it belongs in its history.
                self._link_inherited_cover(
                    image_url, owner_kind=IMAGE_OWNER_DRAFT, owner_id=draft_id
                )
            else:
                detail = image_error or "image provider returned no cover"
                raise ValueError(f"image generation failed: {detail}")
        if self.settings.translation_required and not body_en:
            detail = translation_error or "translation provider returned no text"
            raise ValueError(f"translation failed: {detail}")

        metadata = {
            "topic": resolved_topic,
            "topic_label": self.generator.topic_label(resolved_topic),
            "topic_label_en": self.generator.topic_label(resolved_topic, "en"),
            "topic_selection_reason": thematic_reason or "",
            "quota_fallback_reason": fallback_reason or "",
            # Snapshot, like `topic_label`: the moderator can change the quota later,
            # and the daily brief of this material must keep describing the split it
            # was actually built to -- otherwise a stored fallback reason would be
            # read against a quota that never produced it.
            "quota_ru_percent": str(self.ru_percent),
            "feed_ru": str(sum(1 for item in normalized if item.language == "ru")),
            "feed_en": str(sum(1 for item in normalized if item.language == "en")),
            "pool_ru": str(sum(1 for item in candidate_pool if item.language == "ru")),
            "pool_en": str(sum(1 for item in candidate_pool if item.language == "en")),
            "selected_ru": str(sum(1 for item in selected if item.language == "ru")),
            "selected_en": str(sum(1 for item in selected if item.language == "en")),
            "rss_count": str(rss_count),
            "gnews_count": str(gnews_count),
            "selected_count": str(len(source_links)),
            "source_warnings": " | ".join(source_warnings or [])[:1000],
            "prompt_logs_json": json.dumps(prompt_logs, ensure_ascii=False),
            "content_provider": self.generator.last_content_provider
            or self.generator.resolve_content_provider(),
            "image_provider": self.generator.last_image_provider
            or self.generator.resolve_image_provider(),
            "image_prompt": self.generator.last_image_prompt or "",
            "image_prompt_source": self.generator.last_image_prompt_source or "",
            # Frozen for the same reason `topic_label` and `quota_ru_percent`
            # are: a preset gets renamed, retuned or deleted, and the record of
            # what actually produced this material must not move with it. The
            # name is what a human reads back, the id is what correlates.
            **self._generation_provenance(),
            "translation_provider": self.generator.last_translation_provider or "",
            **editorial_review_metadata(editorial_review),
        }
        if self.generator.last_content_error:
            metadata["content_generation_error"] = self.generator.last_content_error
        if image_error:
            metadata["image_generation_error"] = image_error
        if translation_error:
            metadata["translation_error"] = translation_error
        if translation_inherited:
            metadata["translation_fallback"] = "inherited_parent_translation"
            if parent_draft_id:
                metadata["translation_inherited_from"] = parent_draft_id
        if image_inherited:
            metadata["image_fallback"] = "inherited_parent_cover"
            if parent_draft_id:
                metadata["image_inherited_from"] = parent_draft_id
        if extra_metadata:
            metadata.update(extra_metadata)

        created_at = utc_now_naive()
        deadline = moderation_deadline_at or (
            created_at + timedelta(minutes=self.settings.moderation_sla_minutes)
        )
        if moderation_deadline_floor is not None and moderation_deadline_floor > deadline:
            # A draft prepared ahead of PUBLISH_TIME must stay reviewable until publication.
            deadline = moderation_deadline_floor
        draft = Draft(
            draft_id=draft_id,
            state="draft_created",
            body_ru=body,
            body_en=body_en,
            image_url=image_url,
            source_links=source_links,
            created_at=created_at,
            moderation_deadline_at=deadline,
            regenerate_attempts=regenerate_attempts,
            metadata=metadata,
            scheduled_post_date=scheduled_post_date,
            parent_draft_id=parent_draft_id,
        )
        draft.state = self.transition_state(draft.state, "awaiting_moderation")
        with self.db.lock:
            self._save_draft(draft)
        return draft

    @generating
    @usage_scoped("", actor=ACTOR_SCHEDULER)
    def run_scheduler_tick(self, now: datetime | None = None) -> dict[str, str]:
        """One pass of the calendar: SLA, reminders, due publications, the day's material.

        Not `@synchronized`: the pass generates the daily draft and the Sunday
        digest, and each of those is minutes of model calls. Every write it
        makes goes through a helper that takes `db.lock` for exactly that
        write; the decisions between them read the database the way the API
        does. The generator lock keeps two passes, or a pass and a moderator's
        regeneration, from interleaving.
        """
        now_local = self._resolve_local_now(now)
        today = now_local.date()
        result = {"date": today.isoformat(), "action": "none"}

        self._apply_moderation_sla(now=utc_now_naive())
        self._run_moderation_reminders(now=utc_now_naive())
        # Retention for the security journal rides the tick that already runs.
        # It rate-limits itself to once an hour, so this costs one settings read
        # on every other pass.
        with self.db.lock:
            purge_if_due(self.db, self.settings)

        # A manually scheduled publication is honoured before the calendar rules and
        # regardless of them: the moderator may aim at a Saturday, a Sunday, or an hour
        # that has nothing to do with PUBLISH_TIME.
        manual = self.publish_due_scheduled(now=now_local.astimezone(UTC).replace(tzinfo=None))
        if manual:
            result["scheduled_published"] = ",".join(
                item["draft_id"] for item in manual if item["state"] == "published"
            )
            failures = [item for item in manual if item["state"] == "failed"]
            if failures:
                result["scheduled_publish_failed"] = ",".join(
                    item["draft_id"] for item in failures
                )
                result["scheduled_publish_error"] = failures[0].get("error", "")

        publish_time = parse_publish_time(self.publish_time)
        generation_time = draft_generation_time(
            self.publish_time,
            self.settings.draft_lead_time_hours,
        )
        decision = day_decision(today)
        if decision.should_skip_day:
            # Saturday carries no generation, but a manual Saturday post that the
            # moderator has approved is published at the common PUBLISH_TIME like
            # any other approved post of the day: an approval with no publication
            # behind it is not what "approved" means to the person who pressed it.
            if result.get("scheduled_published"):
                # A manually timed publication has just gone out above; that is
                # the news of this tick.
                result["action"] = "scheduled_published"
                return result
            manual_day = self._manual_day_publication(today, now_local, publish_time)
            if manual_day is not None:
                result.update(manual_day)
                return result
            # Nothing approved for the day: it stays skipped.
            result["action"] = "skip_day"
            return result

        if decision.should_publish_daily:
            if now_local.time() < generation_time:
                result["action"] = "waiting_draft_window"
                result["draft_window_opens_at"] = generation_time.strftime("%H:%M")
                return result
            try:
                draft_id = self._ensure_daily_draft(today.isoformat())
            except Exception as exc:
                result["action"] = "daily_generation_failed"
                result["error"] = str(exc)
                return result
            draft_state = self._draft_state(draft_id)
            if now_local.time() < publish_time:
                # Lead-time window: the draft is ready, publication still waits for PUBLISH_TIME.
                result["action"] = "daily_draft_prepared"
                result["state"] = draft_state
                result["draft_id"] = draft_id
                return result
            # The version the moderator cleared wins over the newest one: a
            # reopened and approved older version must not sit behind a newer
            # draft that is still awaiting moderation.
            approved_id = self._approved_daily_draft(today.isoformat())
            if approved_id is not None and approved_id != draft_id:
                draft_id = approved_id
                draft_state = "approved"
            manual_moment = self._scheduled_publish_at(draft_id)
            if (
                self.settings.scheduler_auto_publish_approved
                and draft_state == "approved"
                and manual_moment is None
            ):
                # Scheduler may auto-publish once; moderator can still unpublish/republish manually.
                if self._is_post_published_for_date(today.isoformat()):
                    result["action"] = "already_published"
                else:
                    state = self.publish_if_approved(draft_id, today.isoformat())
                    result["action"] = f"daily_{state}"
            elif manual_moment is not None:
                # The moderator replaced PUBLISH_TIME with an explicit moment for this
                # draft; the tick above publishes it once that moment arrives.
                result["action"] = "waiting_manual_publish_time"
                result["state"] = draft_state
                result["scheduled_publish_at"] = manual_moment.isoformat()
                result["scheduled_publish_at_local"] = format_local_datetime(
                    manual_moment, self.settings.timezone
                )
            else:
                result["action"] = f"daily_{draft_state}"
            result["draft_id"] = draft_id
            return result

        if decision.should_publish_digest:
            if now_local.time() < publish_time:
                result["action"] = "waiting_publish_time"
                return result
            existing_digest = self.db.conn.execute(
                "SELECT state FROM weekly_summaries WHERE week_key = ?",
                (today.isoformat(),),
            ).fetchone()
            if existing_digest is not None:
                result["action"] = f"digest_{existing_digest['state']}"
                result["state"] = existing_digest["state"]
                return result
            week_dates = digest_window_dates(today)
            try:
                digest_body = self.build_weekly_digest(
                    week_key=today.isoformat(),
                    post_dates=[d.isoformat() for d in week_dates],
                )
            except Exception as exc:
                result["action"] = "digest_generation_failed"
                result["error"] = str(exc)
                return result
            result["action"] = "digest_built" if digest_body else "digest_no_posts"
            if digest_body:
                result["state"] = "awaiting_moderation"
            return result

        return result

    @generating
    @usage_scoped("generate_now")
    def generate_daily_draft_now(
        self,
        now: datetime | None = None,
        *,
        allow_skipped_day: bool = False,
        actor: str | None = None,
    ) -> dict[str, str]:
        """Create the daily draft on moderator demand, without waiting for PUBLISH_TIME.

        An already generated draft is never a blocker: the new version is written next to
        the previous one, becomes the current draft of the day and inherits its cover if
        the image provider fails. The replaced draft moves to `superseded` and stays
        reopenable, so nothing generated earlier is lost.

        `allow_skipped_day=True` is the moderator's explicit decision to also run on a day
        the calendar skips (Saturday). The scheduler still skips that day, so such a post
        is prepared and published manually. Sunday stays reserved for the digest.
        """
        today = self._resolve_local_now(now).date()
        post_date = today.isoformat()
        decision = day_decision(today)
        manual_day = False
        if not decision.should_publish_daily:
            if not (allow_skipped_day and decision.allows_manual_post):
                raise ValueError(f"daily post is not scheduled for {post_date}")
            manual_day = True
        previous_draft_id = self._existing_daily_draft(post_date)
        draft_id = self._create_daily_draft(
            post_date,
            parent_draft_id=previous_draft_id,
            extra_metadata={"manual_day_post": "true"} if manual_day else None,
        )
        return {
            "draft_id": draft_id,
            "state": self._draft_state(draft_id),
            "post_date": post_date,
            "previous_draft_id": previous_draft_id or "",
            "manual_day_post": "true" if manual_day else "",
        }

    def transition_state(self, current: DraftState, target: DraftState) -> DraftState:
        ensure_transition(current, target)
        return target

    @synchronized
    def moderation_deadline_action(self, draft_id: str) -> str:
        row = self.db.conn.execute(
            "SELECT state, moderation_deadline_at FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        state = row["state"]
        deadline = datetime.fromisoformat(row["moderation_deadline_at"])
        if state == "awaiting_moderation" and utc_now_naive() > deadline:
            next_state = self.transition_state("awaiting_moderation", "expired_sla")
            self._set_state(draft_id, next_state, skip_reason="moderation SLA expired")
            return next_state
        return state

    @synchronized
    def due_moderation_reminders(self, now: datetime | None = None) -> list[tuple[str, int]]:
        now = now or utc_now_naive()
        rows = self.db.conn.execute(
            """
            SELECT draft_id, moderation_deadline_at
            FROM post_drafts
            WHERE state = 'awaiting_moderation'
            """
        ).fetchall()
        due: list[tuple[str, int]] = []
        for row in rows:
            deadline = datetime.fromisoformat(row["moderation_deadline_at"])
            remaining_minutes = int((deadline - now).total_seconds() // 60)
            if remaining_minutes in set(self.settings.moderation_reminders_minutes):
                due.append((row["draft_id"], remaining_minutes))
        return due

    @generating
    @usage_scoped("moderate")
    @synchronized
    def moderate(
        self,
        draft_id: str,
        request_id: str,
        action: str,
        actor: str,
        comment_text: str | None = None,
    ) -> str:
        result = self.moderate_with_result(
            draft_id=draft_id,
            request_id=request_id,
            action=action,
            actor=actor,
            comment_text=comment_text,
        )
        return result["state"]

    @generating
    @usage_scoped("moderate")
    def moderate_with_result(
        self,
        draft_id: str,
        request_id: str,
        action: str,
        actor: str,
        comment_text: str | None = None,
    ) -> dict[str, str | None]:
        """Apply a moderator's decision; `regenerate` writes a new version of the day.

        The state changes run under `db.lock` as one unit. A regeneration is a
        whole day's generation -- source fetch, 5-13 model calls, a cover -- so
        it runs between two locked parts: the checks, then the record. The
        parent draft is superseded only once the replacement exists.
        """
        if action != "regenerate":
            return self._moderate_locked(draft_id, request_id, action, actor, comment_text)
        checked = self._moderate_locked(draft_id, request_id, action, actor, comment_text)
        if "state" in checked:
            return checked  # an already answered request_id
        new_draft = self._regenerate_from_sources(
            scheduled_post_date=str(checked["target_date"]),
            topic=str(checked["topic"]),
            parent_draft_id=draft_id,
            regenerate_attempts=int(str(checked["attempts"])) + 1,
        )
        return self._record_regeneration_locked(draft_id, new_draft, request_id, actor, comment_text)

    @synchronized
    def _record_regeneration_locked(
        self, draft_id: str, new_draft: Draft, request_id: str, actor: str, comment_text: str | None
    ) -> dict[str, str | None]:
        self._supersede_draft(draft_id)
        self.surfaces.request_auto_adaptation(ENTITY_POST, new_draft.draft_id, actor=actor)
        self._record_publication_event(draft_id, request_id, "regenerate", actor, comment_text)
        self.db.conn.commit()
        return {"state": self._draft_state(new_draft.draft_id), "effective_draft_id": new_draft.draft_id}

    @synchronized
    def _moderate_locked(
        self,
        draft_id: str,
        request_id: str,
        action: str,
        actor: str,
        comment_text: str | None = None,
    ) -> dict[str, str | None]:
        existing = self._event_for_request(request_id)
        if existing is not None:
            row = self.db.conn.execute(
                "SELECT state FROM post_drafts WHERE draft_id = ?",
                (existing["draft_id"],),
            ).fetchone()
            if row is None:
                raise ValueError("draft not found")
            return {"state": row["state"], "effective_draft_id": existing["draft_id"]}

        row = self.db.conn.execute(
            """
            SELECT state, regenerate_attempts, moderation_deadline_at, body_ru, image_url,
                   source_links_json, metadata_json, scheduled_post_date, created_at
            FROM post_drafts
            WHERE draft_id = ?
            """,
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        current = self.normalize_state(row["state"])

        # Soft SLA: mark expired, but do not block moderator from continuing the cycle.
        if current == "awaiting_moderation":
            deadline = datetime.fromisoformat(row["moderation_deadline_at"])
            if utc_now_naive() > deadline:
                current = self.moderation_deadline_action(draft_id)

        same_state = {
            "approve": "approved",
            "reject": "rejected",
            "reopen": "awaiting_moderation",
        }
        if same_state.get(action) == current:
            raise ValueError(f"publication is already in status '{current}'")
        if action not in self.actions_for_state(current):
            raise ValueError(f"action '{action}' is unavailable for status '{current}'")

        effective_draft_id = draft_id
        if action == "approve":
            if self.settings.image_required:
                self._ensure_draft_image(draft_id)
            if current == "expired_sla":
                current = self.transition_state(current, "awaiting_moderation")
                self._set_state(draft_id, current)
            target = self.transition_state(current, "approved")
            self._set_state(draft_id, target)
        elif action == "reject":
            if current == "expired_sla":
                current = self.transition_state(current, "awaiting_moderation")
                self._set_state(draft_id, current)
            target = self.transition_state(current, "rejected")
            self._set_state(draft_id, target, skip_reason="rejected")
        elif action == "reopen":
            target = self.transition_state(current, "awaiting_moderation")
            self._set_state(
                draft_id,
                target,
                skip_reason=None,
                refresh_deadline=True,
                update_skip_reason=True,
            )
        elif action == "regenerate":
            # Only the inputs of the generation are decided here; the generation
            # itself runs in `moderate_with_result`, outside this lock.
            metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
            publication = self.db.conn.execute(
                "SELECT post_date FROM published_posts WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
            target_date = row["scheduled_post_date"] or (
                publication["post_date"] if publication is not None else None
            )
            if not target_date:
                created_at = datetime.fromisoformat(row["created_at"])
                if created_at.tzinfo is None:
                    created_at = created_at.replace(tzinfo=UTC)
                target_date = created_at.astimezone(ZoneInfo(self.settings.timezone)).date().isoformat()
            topic = str(metadata.get("topic") or self.resolve_topic_for_date(target_date))
            return {
                "target_date": str(target_date),
                "topic": topic,
                "attempts": str(int(row["regenerate_attempts"])),
            }
        else:
            raise ValueError("unsupported action")

        self.db.conn.execute(
            """
            INSERT INTO moderation_events(draft_id, request_id, action, actor, comment_text, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (draft_id, request_id, action, actor, comment_text, utc_now_naive().isoformat()),
        )
        self.db.conn.commit()
        state_row = self.db.conn.execute(
            "SELECT state FROM post_drafts WHERE draft_id = ?",
            (effective_draft_id,),
        ).fetchone()
        state = state_row["state"] if state_row else "unknown"
        return {"state": state, "effective_draft_id": effective_draft_id}

    def _regenerate_from_sources(
        self,
        *,
        scheduled_post_date: str,
        topic: str,
        parent_draft_id: str,
        regenerate_attempts: int,
    ) -> Draft:
        target_date = date.fromisoformat(scheduled_post_date)
        local_tz = ZoneInfo(self.settings.timezone)
        normalized_rows = self.db.conn.execute(
            """
            SELECT source_name, title, canonical_url AS url, language, published_at
            FROM news_normalized
            ORDER BY quality_score DESC, id DESC
            """
        ).fetchall()
        corpus: list[RawNewsItem] = []
        for item in normalized_rows:
            published_at = datetime.fromisoformat(item["published_at"])
            if published_at.tzinfo is None:
                # Source timestamps are persisted as naive UTC for compatibility
                # with the rest of the SQLite schema.
                published_at = published_at.replace(tzinfo=UTC)
            local_published_at = published_at.astimezone(local_tz)
            if local_published_at.date() != target_date:
                continue
            language = "ru" if item["language"] == "ru" else "en"
            corpus.append(
                RawNewsItem(
                    source_name=item["source_name"],
                    title=item["title"],
                    url=item["url"],
                    language=language,
                    published_at=local_published_at.replace(tzinfo=None),
                )
            )
        if not corpus:
            raw_rows = self.db.conn.execute(
                """
                SELECT source_name, title, url, language, published_at
                FROM news_raw
                ORDER BY id DESC
                """
            ).fetchall()
            for item in raw_rows:
                published_at = datetime.fromisoformat(item["published_at"])
                if published_at.tzinfo is None:
                    published_at = published_at.replace(tzinfo=UTC)
                local_published_at = published_at.astimezone(local_tz)
                if local_published_at.date() != target_date:
                    continue
                language = "ru" if item["language"] == "ru" else "en"
                corpus.append(
                    RawNewsItem(
                        source_name=item["source_name"],
                        title=item["title"],
                        url=item["url"],
                        language=language,
                        published_at=local_published_at.replace(tzinfo=None),
                    )
                )
        if not corpus:
            raise ValueError(
                f"cannot regenerate: news corpus is empty for {scheduled_post_date} "
                f"in timezone {self.settings.timezone}"
            )
        fallback_image_url = self._draft_cover_url(parent_draft_id)
        fallback_body_en = self._draft_translation(parent_draft_id)
        return self.ingest_and_prepare(
            corpus,
            scheduled_post_date=scheduled_post_date,
            topic=topic,
            source_warnings=[],
            parent_draft_id=parent_draft_id,
            regenerate_attempts=regenerate_attempts,
            moderation_deadline_at=utc_now_naive()
            + timedelta(minutes=self.settings.moderation_sla_minutes),
            moderation_deadline_floor=self._daily_moderation_deadline_floor(scheduled_post_date),
            extra_metadata={"regenerated_from": parent_draft_id},
            persist_raw_items=False,
            fallback_image_url=fallback_image_url,
            fallback_body_en=fallback_body_en,
        )

    def _scheduled_publish_at(self, draft_id: str) -> datetime | None:
        row = self.db.conn.execute(
            "SELECT scheduled_publish_at FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None or not row["scheduled_publish_at"]:
            return None
        return datetime.fromisoformat(str(row["scheduled_publish_at"]))

    def _publication_post_date(self, row: object, fallback: date) -> str:
        """Calendar date a publication is filed under.

        A manual publish moment moves *when* the material goes public, not the day it
        reports on, so the draft's own `scheduled_post_date` still wins. `fallback` is
        used only by legacy rows that carry neither a planned date nor a publication.
        """
        planned = row["scheduled_post_date"]
        if planned:
            return str(planned)
        publication = self.db.conn.execute(
            "SELECT post_date FROM published_posts WHERE draft_id = ?",
            (row["draft_id"],),
        ).fetchone()
        if publication is not None and publication["post_date"]:
            return str(publication["post_date"])
        return fallback.isoformat()

    def scheduled_publication_result(self, draft_id: str) -> dict[str, str]:
        """Schedule fields shared by every schedule-related response."""
        row = self.db.conn.execute(
            """
            SELECT draft_id, state, scheduled_post_date, scheduled_publish_at
            FROM post_drafts
            WHERE draft_id = ?
            """,
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        scheduled_at = (
            datetime.fromisoformat(str(row["scheduled_publish_at"]))
            if row["scheduled_publish_at"]
            else None
        )
        return {
            "draft_id": draft_id,
            "state": row["state"],
            "scheduled_publish_at": scheduled_at.isoformat() if scheduled_at else "",
            "scheduled_publish_at_local": format_local_datetime(
                scheduled_at, self.settings.timezone
            ),
            "post_date": self._publication_post_date(
                row, self._resolve_local_now(None).date()
            ),
            "timezone": self.settings.timezone,
        }

    @synchronized
    def schedule_publication(
        self,
        draft_id: str,
        publish_at: str,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, str]:
        """Arm a moderator-chosen publication moment for an approved draft.

        `publish_at` is the local wall-clock value typed in the console; it is stored as
        naive UTC so a tick can compare it without knowing the console's timezone. The
        moment must be in the future: a past value would publish on the very next tick,
        which is what the Publish button already does explicitly.

        `now` is naive UTC and exists for the same reason as on `run_scheduler_tick()`:
        a simulated clock. Callers from the API leave it unset.
        """
        row = self.db.conn.execute(
            "SELECT draft_id, state, scheduled_post_date FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        current = self.normalize_state(row["state"])
        if "schedule" not in self.actions_for_state(current):
            raise ValueError(f"action 'schedule' is unavailable for status '{current}'")
        moment = parse_local_datetime(publish_at, self.settings.timezone)
        now = now or utc_now_naive()
        if moment <= now:
            raise ValueError("publish time must be in the future")
        if moment > now + timedelta(days=MAX_MANUAL_SCHEDULE_DAYS):
            raise ValueError(
                f"publish time must be within {MAX_MANUAL_SCHEDULE_DAYS} days from now"
            )
        self.db.conn.execute(
            "UPDATE post_drafts SET scheduled_publish_at = ? WHERE draft_id = ?",
            (moment.isoformat(), draft_id),
        )
        self._record_publication_event(draft_id, request_id, "schedule", actor, comment_text)
        self.db.conn.commit()
        return self.scheduled_publication_result(draft_id)

    @synchronized
    def cancel_scheduled_publication(
        self,
        draft_id: str,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
    ) -> dict[str, str]:
        """Disarm the manual publication moment; the draft stays approved."""
        row = self.db.conn.execute(
            "SELECT draft_id, scheduled_publish_at FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        if not row["scheduled_publish_at"]:
            raise ValueError("publication has no scheduled publish time")
        self.db.conn.execute(
            "UPDATE post_drafts SET scheduled_publish_at = NULL WHERE draft_id = ?",
            (draft_id,),
        )
        self._record_publication_event(draft_id, request_id, "unschedule", actor, comment_text)
        self.db.conn.commit()
        return self.scheduled_publication_result(draft_id)

    @synchronized
    def due_scheduled_publications(self, now: datetime | None = None) -> list[str]:
        """Approved drafts whose manual publication moment has arrived."""
        moment = now or utc_now_naive()
        rows = self.db.conn.execute(
            """
            SELECT draft_id FROM post_drafts
            WHERE state = 'approved'
              AND scheduled_publish_at IS NOT NULL
              AND scheduled_publish_at <= ?
            ORDER BY scheduled_publish_at ASC, created_at ASC
            """,
            (moment.isoformat(),),
        ).fetchall()
        return [str(row["draft_id"]) for row in rows]

    @generating
    @usage_scoped("publish")
    def publish_due_scheduled(self, now: datetime | None = None) -> list[dict[str, str]]:
        """Publish every draft whose manual moment has arrived, earliest plan first.

        A failure of one publication must not stop the others, so the provider reason is
        reported per draft and the schedule is kept armed: the next tick retries it.
        """
        moment = now or utc_now_naive()
        published: list[dict[str, str]] = []
        for draft_id in self.due_scheduled_publications(moment):
            row = self.db.conn.execute(
                "SELECT draft_id, scheduled_post_date FROM post_drafts WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
            if row is None:
                continue
            local_moment = moment.replace(tzinfo=UTC).astimezone(ZoneInfo(self.settings.timezone))
            post_date = self._publication_post_date(row, local_moment.date())
            try:
                state = self.publish_if_approved(draft_id, post_date)
            except Exception as exc:  # a provider failure must not abort the whole tick
                published.append(
                    {
                        "draft_id": draft_id,
                        "post_date": post_date,
                        "state": "failed",
                        "error": str(exc),
                    }
                )
                continue
            published.append({"draft_id": draft_id, "post_date": post_date, "state": state})
        return published

    @generating
    @usage_scoped("publish")
    def publish_if_approved(
        self, draft_id: str, post_date: str, *, actor: str | None = None
    ) -> str:
        """Publish an approved draft, generating what it is still missing.

        Deliberately not `@synchronized`: the two things a publication may still
        have to produce -- a cover and an English edition -- are network calls
        whose budget is minutes, and holding `db.lock` across them stops every
        other request that touches SQLite. They are prepared here, outside the
        lock; only the state change below runs inside it.

        Preparing outside the lock means the draft could change underneath us,
        so `_publish_if_approved_locked` re-reads the row and re-checks the state
        rather than trusting anything read here.
        """

        self._prepare_publication_assets(draft_id)
        state = self._publish_if_approved_locked(draft_id, post_date)
        if state == "published":
            # The week's digest, if it exists, is rebuilt from the new set of
            # public posts: model calls, so outside the lock like the assets.
            self._refresh_digest_for_date(post_date)
        return state

    def _prepare_publication_assets(self, draft_id: str) -> None:
        """Fill in a missing cover and translation before the lock is taken.

        Silent about failures on purpose: the locked path re-checks both and
        raises the message a caller expects. Reporting here as well would turn a
        best-effort preparation into a second, differently worded failure mode.
        """

        row = self.db.conn.execute(
            "SELECT state, image_url, body_en FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None or self.normalize_state(row["state"]) != "approved":
            return
        if self.settings.image_required and not row["image_url"]:
            try:
                self._ensure_draft_image(draft_id)
            except ValueError:
                return
        if self.settings.translation_required and not row["body_en"]:
            try:
                self._ensure_draft_translation(draft_id)
            except ValueError:
                return

    @synchronized
    def _publish_if_approved_locked(self, draft_id: str, post_date: str) -> str:
        row = self.db.conn.execute("SELECT * FROM post_drafts WHERE draft_id = ?", (draft_id,)).fetchone()
        if row is None:
            raise ValueError("draft not found")
        state = self.normalize_state(row["state"])
        if state != "approved":
            return state
        if self.settings.image_required and not row["image_url"]:
            self._ensure_draft_image(draft_id)
            row = self.db.conn.execute(
                "SELECT * FROM post_drafts WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
            if row is None or not row["image_url"]:
                raise ValueError("image missing: cannot publish draft without cover image")
        if self.settings.translation_required and not row["body_en"]:
            # Drafts created before the bilingual feature reach publication without a
            # translation; recover it from the stored Russian body instead of failing.
            self._ensure_draft_translation(draft_id)
            row = self.db.conn.execute(
                "SELECT * FROM post_drafts WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
            if row is None or not row["body_en"]:
                raise ValueError("translation missing: cannot publish draft without English text")

        existing = self.db.conn.execute(
            "SELECT id FROM published_posts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        replaced = self.db.conn.execute(
            """
            SELECT draft_id
            FROM published_posts
            WHERE post_date = ? AND visibility = 'public' AND draft_id != ?
            """,
            (post_date, draft_id),
        ).fetchall()
        self.db.conn.execute(
            """
            UPDATE published_posts
            SET visibility = 'unpublished'
            WHERE post_date = ? AND visibility = 'public' AND draft_id != ?
            """,
            (post_date, draft_id),
        )
        for previous in replaced:
            self.db.conn.execute(
                "UPDATE post_drafts SET state = 'superseded' WHERE draft_id = ? AND state = 'published'",
                (previous["draft_id"],),
            )
        if existing is not None:
            self.db.conn.execute(
                """
                UPDATE published_posts
                SET post_date = ?, body_ru = ?, body_en = ?, image_url = ?,
                    source_links_json = ?, created_at = ?, visibility = 'public'
                WHERE draft_id = ?
                """,
                (
                    post_date,
                    row["body_ru"],
                    row["body_en"],
                    row["image_url"],
                    row["source_links_json"],
                    utc_now_naive().isoformat(),
                    draft_id,
                ),
            )
        else:
            self.db.conn.execute(
                """
                INSERT INTO published_posts(
                  draft_id, post_date, body_ru, body_en, image_url, source_links_json,
                  created_at, visibility
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, 'public')
                """,
                (
                    draft_id,
                    post_date,
                    row["body_ru"],
                    row["body_en"],
                    row["image_url"],
                    row["source_links_json"],
                    utc_now_naive().isoformat(),
                ),
            )
        self.db.conn.execute(
            "UPDATE post_drafts SET state = 'published', scheduled_publish_at = NULL WHERE draft_id = ?",
            (draft_id,),
        )
        self.db.conn.commit()
        return "published"

    def _event_for_request(self, request_id: str) -> Any:
        """The moderation event already recorded for `request_id`, if any.

        Every reversible action is idempotent by `request_id`: a repeat must
        return the current state rather than act twice. Eight call sites used to
        inline this lookup with three different column lists for the same
        question, which is how they drifted -- some returned `state`, some
        `visibility`, for what is one contract.
        """

        return self.db.conn.execute(
            "SELECT draft_id, action FROM moderation_events WHERE request_id = ?",
            (request_id,),
        ).fetchone()

    def _persist_cover(
        self,
        image_url: str | None,
        *,
        owner_kind: str,
        owner_id: str,
    ) -> str | None:
        """Store a freshly generated cover and bind it to the material it is for.

        The generator hands back a `data:` URI because that is what a provider
        returns and because it has no business knowing about the database. This
        is the one place that decides where those bytes live, so every path --
        daily draft, digest, either regeneration -- stores them the same way, and
        it is therefore also the one place that can record *whose* cover this is.

        `post_images` is keyed by content hash and deliberately anonymous; the
        owner, the prompt and the provider go into `post_image_links`, which
        keeps the full history of covers a material has had rather than only the
        one its `image_url` currently points at.

        Anything that is not a `data:` URI passes through untouched: an already
        converted `/api/images/...` reference, an external URL, or `None` when
        generation failed. None of those are bytes this service produced, so
        none of them are linked.
        """

        if not image_url or not image_url.startswith("data:"):
            return image_url
        header, _, payload = image_url.partition(",")
        media_type = header[5:].split(";")[0] or "application/octet-stream"
        try:
            raw = base64.b64decode("".join(payload.split()), validate=True)
        except Exception:
            # Undecodable bytes are not a cover. Returning the value unchanged
            # keeps the existing failure path -- the caller still sees a string
            # and reports it -- rather than inventing a new one here.
            return image_url
        image_id = self.db.store_image(raw, media_type)
        self.db.link_image(
            image_id,
            owner_kind=owner_kind,
            owner_id=owner_id,
            image_prompt=self.generator.last_image_prompt,
            prompt_source=self.generator.last_image_prompt_source,
            provider=self.generator.last_image_provider,
        )
        return f"/api/images/{image_id}"

    def _link_inherited_cover(
        self,
        image_url: str | None,
        *,
        owner_kind: str,
        owner_id: str,
    ) -> None:
        """Bind a cover a material inherited rather than generated.

        Without this the gallery of a regenerated draft is empty while a cover is
        on screen under it -- the one state in which "every cover is bound to its
        post" stops being true. The prompt is copied from the binding those bytes
        already have, because the prompt describes the bytes; `prompt_source`
        says the draft inherited them rather than commissioning them.
        """

        if not image_url or not image_url.startswith("/api/images/"):
            return
        suffix = image_url.rsplit("/", 1)[-1]
        if not suffix.isdigit():
            return
        image_id = int(suffix)
        origin = self.db.image_origin(image_id)
        self.db.link_image(
            image_id,
            owner_kind=owner_kind,
            owner_id=owner_id,
            image_prompt=origin["image_prompt"] if origin is not None else None,
            prompt_source=IMAGE_PROMPT_SOURCE_INHERITED,
            provider=origin["provider"] if origin is not None else None,
        )

    def current_cover_url(self, owner_kind: str, owner_id: str) -> str | None:
        """The cover a material is wearing right now, as the stored reference."""

        if owner_kind == IMAGE_OWNER_DIGEST:
            row = self.db.conn.execute(
                "SELECT image_url FROM weekly_summaries WHERE week_key = ?",
                (owner_id,),
            ).fetchone()
        else:
            row = self.db.conn.execute(
                "SELECT image_url FROM post_drafts WHERE draft_id = ?",
                (owner_id,),
            ).fetchone()
        if row is None or not row["image_url"]:
            return None
        return str(row["image_url"])

    def cover_history(self, owner_kind: str, owner_id: str) -> list[dict[str, object]]:
        """Every cover generated for one material, newest first.

        This is everything that was ever tried, with the prompt each attempt came
        from, and `is_current` marks the one the material is wearing. A moderator
        rejecting a cover reads the prompt to see what the generator was actually
        asked for -- the difference between rewriting the prompt and rolling the
        dice again -- and picks a better one from the same list instead of
        regenerating in the hope of getting the earlier one back.

        `is_current` is decided here rather than by comparing URLs in the console,
        because the console sees absolutised URLs and the rows store relative
        ones; a comparison across that boundary would silently stop matching the
        day `PUBLIC_API_BASE_URL` changes.
        """

        current = self.current_cover_url(owner_kind, owner_id)
        return [
            {
                "image_id": int(row["image_id"]),
                "image_url": f"/api/images/{int(row['image_id'])}",
                "image_prompt": row["image_prompt"] or "",
                "prompt_source": row["prompt_source"] or "",
                "provider": row["provider"] or "",
                "media_type": row["media_type"],
                "byte_size": int(row["byte_size"] or 0),
                "created_at": row["created_at"],
                "is_current": f"/api/images/{int(row['image_id'])}" == current,
            }
            for row in self.db.images_for_owner(owner_kind, owner_id)
        ]

    @synchronized
    def select_draft_cover(
        self,
        draft_id: str,
        image_id: int,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
    ) -> dict[str, str]:
        """Put a cover the post already has back in force.

        Regenerating is destructive in the only way that matters to a moderator:
        the previous cover stops being the one on the post, and the only way back
        used to be to roll the dice until something as good came out. The bytes
        never went anywhere -- `post_image_links` has kept every cover the post
        was given -- so switching between them is a pointer move, not a
        generation, and it costs no provider call.

        Only a cover in *this* post's history can be chosen. The link is the
        authorisation boundary: an id alone would otherwise let any image in the
        database be pinned to any post.
        """

        existing = self._event_for_request(request_id)
        if existing is not None:
            row = self.db.conn.execute(
                "SELECT state, image_url FROM post_drafts WHERE draft_id = ?",
                (existing["draft_id"],),
            ).fetchone()
            if row is None:
                raise ValueError("draft not found")
            return {
                "draft_id": existing["draft_id"],
                "state": row["state"],
                "image_url": row["image_url"] or "",
            }

        row = self.db.conn.execute(
            "SELECT state, metadata_json FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        current = self.normalize_state(row["state"])
        if "select_image" not in self.actions_for_state(current):
            raise ValueError(f"action 'select_image' is unavailable for status '{current}'")

        link = self.db.image_link_for_owner(image_id, IMAGE_OWNER_DRAFT, draft_id)
        if link is None:
            raise ValueError("image is not in this post's cover history")

        try:
            metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
        except json.JSONDecodeError:
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}

        image_url = f"/api/images/{image_id}"
        # The prompt, its source and the provider describe the cover in force, and
        # the provider also feeds the public credit line -- so all three follow the
        # selection, or the byline would credit whoever made the cover that was
        # just replaced. A backfilled row knows none of them; then the stored
        # values stay, because an empty string is not a better answer than a stale
        # one that at least came from a real generation.
        if link["image_prompt"]:
            metadata["image_prompt"] = str(link["image_prompt"])
        if link["prompt_source"]:
            metadata["image_prompt_source"] = str(link["prompt_source"])
        if link["provider"]:
            metadata["image_provider"] = str(link["provider"])
        # A post with a cover its moderator chose has no outstanding image
        # problem, and it is no longer wearing an automatic fallback -- even when
        # the cover they chose is the one that was inherited, because choosing it
        # is what the fallback marker denies happened.
        metadata.pop("image_generation_error", None)
        metadata.pop("image_fallback", None)
        metadata.pop("image_inherited_from", None)
        metadata["image_selected_at"] = utc_now_naive().isoformat()
        metadata["image_selected_by"] = actor

        self.db.conn.execute(
            "UPDATE post_drafts SET image_url = ?, metadata_json = ? WHERE draft_id = ?",
            (image_url, json.dumps(metadata, ensure_ascii=False), draft_id),
        )
        # A published post carries its own copy of the cover reference, so the
        # site would otherwise keep showing the one the moderator just rejected.
        self.db.conn.execute(
            "UPDATE published_posts SET image_url = ? WHERE draft_id = ?",
            (image_url, draft_id),
        )
        self.db.conn.execute(
            """
            INSERT INTO moderation_events(draft_id, request_id, action, actor, comment_text, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (
                draft_id,
                request_id,
                "select_image",
                actor,
                comment_text,
                utc_now_naive().isoformat(),
            ),
        )
        self.db.conn.commit()
        return {"draft_id": draft_id, "state": current, "image_url": image_url}

    @generating
    @usage_scoped("publication_state")
    def unpublish(self, draft_id: str, request_id: str, actor: str) -> str:
        result, post_date = self._unpublish_locked(draft_id, request_id, actor)
        if post_date is not None:
            self._refresh_digest_for_date(post_date)
        return result

    @synchronized
    def _unpublish_locked(self, draft_id: str, request_id: str, actor: str) -> tuple[str, str | None]:
        """The state change alone; returns the post's date when the week's digest must follow."""

        existing = self._event_for_request(request_id)
        if existing is not None:
            row = self.db.conn.execute(
                "SELECT state FROM post_drafts WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
            if row is None:
                raise ValueError("draft not found")
            return row["state"], None

        row = self.db.conn.execute(
            """
            SELECT d.state, p.post_date, p.visibility
            FROM post_drafts d
            LEFT JOIN published_posts p ON p.draft_id = d.draft_id
            WHERE d.draft_id = ?
            """,
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft not found")
        state = self.normalize_state(row["state"])
        if row["visibility"] != "public":
            raise ValueError(f"publication is already in visibility '{row['visibility']}'")

        self.db.conn.execute(
            "UPDATE published_posts SET visibility = 'unpublished' WHERE draft_id = ?",
            (draft_id,),
        )
        next_state: DraftState = "awaiting_moderation"
        if state != next_state:
            self.transition_state(state, next_state)
        self._set_state(
            draft_id,
            next_state,
            skip_reason=None,
            refresh_deadline=True,
            update_skip_reason=True,
        )
        self.db.conn.execute(
            """
            INSERT INTO moderation_events(draft_id, request_id, action, actor, comment_text, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (draft_id, request_id, "unpublish", actor, None, utc_now_naive().isoformat()),
        )
        self.db.conn.commit()
        return next_state, row["post_date"]

    @generating
    @usage_scoped("publication_state")
    def hide(self, draft_id: str, request_id: str, actor: str) -> str:
        result, post_date = self._hide_locked(draft_id, request_id, actor)
        if post_date is not None:
            self._refresh_digest_for_date(post_date)
        return result

    @synchronized
    def _hide_locked(self, draft_id: str, request_id: str, actor: str) -> tuple[str, str | None]:
        """The state change alone; returns the post's date when the week's digest must follow."""

        existing = self._event_for_request(request_id)
        if existing is not None:
            row = self.db.conn.execute(
                "SELECT visibility FROM published_posts WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
            if row is None:
                raise ValueError("publication not found")
            return row["visibility"], None
        row = self.db.conn.execute(
            "SELECT post_date, visibility FROM published_posts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("publication not found")
        if row["visibility"] == "hidden":
            raise ValueError("publication is already in visibility 'hidden'")
        self.db.conn.execute(
            "UPDATE published_posts SET visibility = 'hidden' WHERE draft_id = ?",
            (draft_id,),
        )
        self._record_publication_event(draft_id, request_id, "hide", actor)
        self.db.conn.commit()
        return "hidden", row["post_date"]

    @generating
    @usage_scoped("publication_state")
    def restore(self, draft_id: str, request_id: str, actor: str) -> str:
        result, post_date = self._restore_locked(draft_id, request_id, actor)
        if post_date is not None:
            self._refresh_digest_for_date(post_date)
        return result

    @synchronized
    def _restore_locked(self, draft_id: str, request_id: str, actor: str) -> tuple[str, str | None]:
        """The state change alone; returns the post's date when the week's digest must follow."""

        existing = self._event_for_request(request_id)
        if existing is not None:
            row = self.db.conn.execute(
                "SELECT visibility FROM published_posts WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
            if row is None:
                raise ValueError("publication not found")
            return row["visibility"], None
        row = self.db.conn.execute(
            "SELECT post_date, visibility FROM published_posts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("publication not found")
        if row["visibility"] != "hidden":
            raise ValueError(f"publication is already in visibility '{row['visibility']}'")
        replaced = self.db.conn.execute(
            """
            SELECT draft_id FROM published_posts
            WHERE post_date = ? AND visibility = 'public' AND draft_id != ?
            """,
            (row["post_date"], draft_id),
        ).fetchall()
        self.db.conn.execute(
            """
            UPDATE published_posts SET visibility = 'unpublished'
            WHERE post_date = ? AND visibility = 'public' AND draft_id != ?
            """,
            (row["post_date"], draft_id),
        )
        for previous in replaced:
            self.db.conn.execute(
                "UPDATE post_drafts SET state = 'superseded' WHERE draft_id = ? AND state = 'published'",
                (previous["draft_id"],),
            )
        self.db.conn.execute(
            "UPDATE published_posts SET visibility = 'public' WHERE draft_id = ?",
            (draft_id,),
        )
        self.db.conn.execute(
            "UPDATE post_drafts SET state = 'published' WHERE draft_id = ?",
            (draft_id,),
        )
        self._record_publication_event(draft_id, request_id, "restore", actor)
        self.db.conn.commit()
        return "public", row["post_date"]

    def _record_publication_event(
        self,
        draft_id: str,
        request_id: str,
        action: str,
        actor: str,
        comment_text: str | None = None,
    ) -> None:
        self.db.conn.execute(
            """
            INSERT INTO moderation_events(draft_id, request_id, action, actor, comment_text, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (draft_id, request_id, action, actor, comment_text, utc_now_naive().isoformat()),
        )

    @generating
    @usage_scoped("digest")
    @usage_owned(IMAGE_OWNER_DIGEST, "week_key")
    def build_weekly_digest(
        self,
        week_key: str,
        post_dates: list[str],
        *,
        force_image: bool = False,
        require_image: bool | None = None,
    ) -> str:
        """Rebuild the Sunday digest from the public posts of `post_dates`.

        The cover is generated only when the digest has none yet or when
        `force_image=True`; a refresh triggered by another moderation action keeps
        the stored cover so it does not call the image provider on every publish.

        Three phases: the week's posts and the stored row are read under
        `db.lock`; the text, the translation and the cover are produced under
        the generator lock alone; the row is written under `db.lock` again.
        The posts could change between the phases -- a moderator hides one while
        the model writes -- and that action triggers its own rebuild, so the
        last one to finish describes the week as it then is.
        """
        inputs = self._digest_inputs_locked(week_key, post_dates)
        if inputs is None:
            return ""
        rows, metadata, image_url = inputs

        links: list[SourceLink] = []
        bodies: list[str] = []
        for row in rows:
            bodies.append(row["body_ru"])
            links.extend(normalize_source_links(json.loads(row["source_links_json"])))
        links = unique_source_links(links)

        self.generator.drain_prompt_logs()
        # Links inherited from already translated posts keep their English
        # headline; only the ones still missing it cost a provider call.
        links = self.generator.translate_source_titles(links)
        body = self.generator.generate_weekly_digest(bodies, week_key=week_key)
        metadata["content_provider"] = (
            self.generator.last_content_provider or self.generator.resolve_content_provider()
        )
        # A rebuild that reached the network must not leave the previous
        # rebuild's failure standing next to a body the model did write.
        if self.generator.last_content_error:
            metadata["content_generation_error"] = self.generator.last_content_error
        else:
            metadata.pop("content_generation_error", None)
        # A rebuild that skipped the review must not leave the previous
        # rebuild's verdict standing next to a body it never saw.
        for key in EDITORIAL_REVIEW_VERDICT_KEYS:
            metadata.pop(key, None)
        metadata.update(editorial_review_metadata(self.generator.last_editorial_review))
        body_en = self.generator.translate_to_en(
            body,
            kind="digest_translation",
            digest=True,
        )
        metadata["translation_provider"] = self.generator.last_translation_provider or ""
        if self.generator.last_translation_error:
            metadata["translation_error"] = self.generator.last_translation_error
        else:
            metadata.pop("translation_error", None)
        if self.settings.translation_required and not body_en:
            detail = self.generator.last_translation_error or "translation provider returned no text"
            raise ValueError(f"digest translation failed: {detail}")
        if force_image or not image_url:
            new_image = self._persist_cover(
                self.generator.generate_image(
                    body,
                    topic=WEEKLY_DIGEST_TOPIC,
                    guidance=metadata.get(IMAGE_GUIDANCE_METADATA_KEY),
                    prompt_override=metadata.get(IMAGE_PROMPT_METADATA_KEY),
                ),
                owner_kind=IMAGE_OWNER_DIGEST,
                owner_id=week_key,
            )
            # Only a real attempt updates the recorded cover provider; a kept cover
            # keeps the provider that actually produced it.
            metadata["image_provider"] = (
                self.generator.last_image_provider or self.generator.resolve_image_provider()
            )
            if new_image:
                image_url = new_image
                metadata.pop("image_generation_error", None)
                metadata.pop("image_fallback", None)
                metadata.pop("image_inherited_from", None)
            else:
                detail = self.generator.last_image_error or "image provider returned no cover"
                metadata["image_generation_error"] = detail
                if not image_url:
                    # The text the model has just written must not be thrown
                    # away because the cover failed: a Sunday tick used to
                    # abort here, save nothing, and try the whole build again
                    # on the next pass -- paying for the digest text every
                    # time and never producing one while the image provider
                    # was down. The digest borrows the cover of the latest
                    # post of its week instead, the way a regenerated draft
                    # borrows its parent's, and says so in its metadata; the
                    # moderator can regenerate the cover from the console.
                    inherited = self._latest_post_cover(rows)
                    if inherited is not None:
                        image_url, source_draft = inherited
                        self._link_inherited_cover(
                            image_url, owner_kind=IMAGE_OWNER_DIGEST, owner_id=week_key
                        )
                        metadata["image_fallback"] = "inherited_post_cover"
                        metadata["image_inherited_from"] = source_draft
                    else:
                        required = (
                            self.settings.image_required
                            if require_image is None
                            else require_image
                        )
                        if required:
                            raise ValueError(f"digest image generation failed: {detail}")
        metadata["prompt_logs_json"] = json.dumps(
            self.generator.drain_prompt_logs(),
            ensure_ascii=False,
        )
        metadata["post_count"] = str(len(rows))
        self._store_digest_locked(week_key, body, body_en, image_url, links, metadata)
        return body

    @synchronized
    def _digest_inputs_locked(
        self, week_key: str, post_dates: list[str]
    ) -> tuple[list[Any], dict[str, str], str | None] | None:
        """The week's public posts and what the stored digest already carries.

        `None` when the week has no public posts: the stored digest, if any, is
        then taken back to moderation here, and there is nothing to build.
        """
        placeholders = ",".join(["?"] * len(post_dates))
        rows = self.db.conn.execute(
            f"""
            SELECT draft_id, body_ru, source_links_json, image_url
            FROM published_posts
            WHERE post_date IN ({placeholders}) AND visibility = 'public'
            ORDER BY post_date, id
            """,
            tuple(post_dates),
        ).fetchall()
        if not rows:
            self.db.conn.execute(
                """
                UPDATE weekly_summaries
                SET state = 'awaiting_moderation', visibility = 'unpublished', created_at = ?
                WHERE week_key = ?
                """,
                (utc_now_naive().isoformat(), week_key),
            )
            self.surfaces.disarm_if_unpublishable(ENTITY_DIGEST, week_key)
            self.db.conn.commit()
            return None

        existing = self.db.conn.execute(
            """
            SELECT state, visibility, image_url, metadata_json
            FROM weekly_summaries
            WHERE week_key = ?
            """,
            (week_key,),
        ).fetchone()
        metadata = self._digest_metadata(existing["metadata_json"] if existing else None)
        image_url = str(existing["image_url"]) if existing and existing["image_url"] else None
        return rows, metadata, image_url

    @synchronized
    def _store_digest_locked(
        self,
        week_key: str,
        body: str,
        body_en: str,
        image_url: str | None,
        links: list[SourceLink],
        metadata: dict[str, str],
    ) -> None:
        self.db.conn.execute(
            """
            INSERT INTO weekly_summaries(
              week_key, state, body_ru, body_en, image_url, source_links_json, created_at,
              visibility, metadata_json
            )
            VALUES(?, 'awaiting_moderation', ?, ?, ?, ?, ?, 'unpublished', ?)
            ON CONFLICT(week_key) DO UPDATE SET
              body_ru = excluded.body_ru,
              body_en = excluded.body_en,
              image_url = excluded.image_url,
              source_links_json = excluded.source_links_json,
              created_at = excluded.created_at,
              metadata_json = excluded.metadata_json
            """,
            (
                week_key,
                body,
                body_en,
                image_url,
                json.dumps(links, ensure_ascii=False),
                utc_now_naive().isoformat(),
                json.dumps(metadata, ensure_ascii=False),
            ),
        )
        self.db.conn.commit()
        # Every rebuild changes the text the surfaces carry, so every rebuild
        # re-adapts it; the versions are then ready when the digest is opened.
        self.surfaces.request_auto_adaptation(ENTITY_DIGEST, week_key, actor=current_actor())

    @staticmethod
    def _latest_post_cover(rows: list[Any]) -> tuple[str, str] | None:
        """`(image_url, draft_id)` of the newest public post of the week that has a cover."""
        for row in reversed(rows):
            image_url = str(row["image_url"] or "")
            if image_url:
                return image_url, str(row["draft_id"])
        return None

    @staticmethod
    def _digest_metadata(value: str | None) -> dict[str, str]:
        return parse_metadata(value)

    @staticmethod
    @staticmethod
    def _validate_digest_week_key(week_key: str) -> date:
        try:
            sunday = date.fromisoformat(week_key)
        except ValueError as exc:
            raise ValueError("week_key must use YYYY-MM-DD") from exc
        if sunday.weekday() != 6:
            raise ValueError("week_key must be a Sunday")
        return sunday

    def _digest_row(self, week_key: str):
        row = self.db.conn.execute(
            """
            SELECT state, visibility, body_ru, body_en, image_url
            FROM weekly_summaries
            WHERE week_key = ?
            """,
            (week_key,),
        ).fetchone()
        if row is None:
            raise ValueError("digest not found")
        return row

    def _ensure_digest_action(self, week_key: str, action: str):
        row = self._digest_row(week_key)
        state = self.normalize_state(row["state"])
        if action not in self.actions_for_publication(state, row["visibility"]):
            raise ValueError(f"action '{action}' is unavailable for status '{state}'")
        return row

    @synchronized
    def moderate_weekly_digest(
        self,
        week_key: str,
        request_id: str,
        action: str,
        actor: str,
        comment_text: str | None = None,
    ) -> dict[str, str]:
        """Apply the daily-post decision transitions to a stored weekly digest."""
        if self._digest_event(request_id) is not None:
            return self._digest_result(week_key)
        self._validate_digest_week_key(week_key)
        row = self._digest_row(week_key)
        current = self.normalize_state(row["state"])
        same_state = {
            "approve": "approved",
            "reject": "rejected",
            "reopen": "awaiting_moderation",
        }
        if same_state.get(action) == current:
            raise ValueError(f"publication is already in status '{current}'")
        self._ensure_digest_action(week_key, action)
        if action not in {"approve", "reject", "reopen"}:
            raise ValueError("unsupported action")
        if current == "expired_sla":
            current = self.transition_state(current, "awaiting_moderation")
        target: DraftState
        if action == "approve":
            target = self.transition_state(current, "approved")
        elif action == "reject":
            target = self.transition_state(current, "rejected")
        else:
            target = self.transition_state(current, "awaiting_moderation")
        self.db.conn.execute(
            "UPDATE weekly_summaries SET state = ? WHERE week_key = ?",
            (target, week_key),
        )
        self.surfaces.disarm_if_unpublishable(ENTITY_DIGEST, week_key)
        self._record_digest_event(week_key, request_id, action, actor, comment_text)
        return self._digest_result(week_key)

    @synchronized
    def publish_weekly_digest(
        self,
        week_key: str,
        request_id: str,
        actor: str,
    ) -> dict[str, str]:
        if self._digest_event(request_id) is not None:
            return self._digest_result(week_key)
        self._validate_digest_week_key(week_key)
        row = self._digest_row(week_key)
        state = self.normalize_state(row["state"])
        if state == "published" and row["visibility"] == "public":
            raise ValueError("publication is already in status 'published'")
        self._ensure_digest_action(week_key, "publish")
        if self.settings.image_required and not row["image_url"]:
            raise ValueError("image missing: cannot publish digest without cover image")
        self.transition_state(state, "published")
        self.db.conn.execute(
            """
            UPDATE weekly_summaries
            SET state = 'published', visibility = 'public', created_at = ?
            WHERE week_key = ?
            """,
            (utc_now_naive().isoformat(), week_key),
        )
        self._record_digest_event(week_key, request_id, "publish", actor)
        return self._digest_result(week_key)

    @synchronized
    def unpublish_weekly_digest(
        self,
        week_key: str,
        request_id: str,
        actor: str,
    ) -> dict[str, str]:
        if self._digest_event(request_id) is not None:
            return self._digest_result(week_key)
        self._validate_digest_week_key(week_key)
        row = self._digest_row(week_key)
        state = self.normalize_state(row["state"])
        if row["visibility"] != "public":
            raise ValueError(f"publication is already in visibility '{row['visibility']}'")
        self._ensure_digest_action(week_key, "unpublish")
        self.transition_state(state, "awaiting_moderation")
        self.db.conn.execute(
            """
            UPDATE weekly_summaries
            SET state = 'awaiting_moderation', visibility = 'unpublished'
            WHERE week_key = ?
            """,
            (week_key,),
        )
        self.surfaces.disarm_if_unpublishable(ENTITY_DIGEST, week_key)
        self._record_digest_event(week_key, request_id, "unpublish", actor)
        return self._digest_result(week_key)

    @synchronized
    def hide_weekly_digest(
        self,
        week_key: str,
        request_id: str,
        actor: str,
    ) -> dict[str, str]:
        if self._digest_event(request_id) is not None:
            return self._digest_result(week_key)
        self._validate_digest_week_key(week_key)
        row = self._digest_row(week_key)
        if row["visibility"] == "hidden":
            raise ValueError("publication is already in visibility 'hidden'")
        self._ensure_digest_action(week_key, "hide")
        self.db.conn.execute(
            "UPDATE weekly_summaries SET visibility = 'hidden' WHERE week_key = ?",
            (week_key,),
        )
        self._record_digest_event(week_key, request_id, "hide", actor)
        return self._digest_result(week_key)

    @synchronized
    def restore_weekly_digest(
        self,
        week_key: str,
        request_id: str,
        actor: str,
    ) -> dict[str, str]:
        if self._digest_event(request_id) is not None:
            return self._digest_result(week_key)
        self._validate_digest_week_key(week_key)
        row = self._digest_row(week_key)
        if row["visibility"] != "hidden":
            raise ValueError(f"publication is already in visibility '{row['visibility']}'")
        self._ensure_digest_action(week_key, "restore")
        self.db.conn.execute(
            """
            UPDATE weekly_summaries
            SET state = 'published', visibility = 'public'
            WHERE week_key = ?
            """,
            (week_key,),
        )
        self._record_digest_event(week_key, request_id, "restore", actor)
        return self._digest_result(week_key)

    @generating
    @usage_scoped("regenerate_digest")
    def regenerate_weekly_digest(
        self,
        week_key: str,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
    ) -> dict[str, str]:
        """Rebuild the digest post and its cover from the week's public posts."""
        with self.db.lock:
            existing_event = self._digest_event(request_id)
            if existing_event is not None:
                return self._digest_result(week_key)
            sunday = self._validate_digest_week_key(week_key)
            existing = self.db.conn.execute(
                "SELECT 1 FROM weekly_summaries WHERE week_key = ?",
                (week_key,),
            ).fetchone()
            if existing is not None:
                self._ensure_digest_action(week_key, "regenerate")
        window = [item.isoformat() for item in digest_window_dates(sunday)]
        body = self.build_weekly_digest(week_key, window, force_image=True)
        if not body:
            raise ValueError(f"week {week_key} has no public posts to build a digest from")
        return self._record_digest_regeneration(week_key, request_id, actor, comment_text)

    @synchronized
    def _record_digest_regeneration(
        self, week_key: str, request_id: str, actor: str, comment_text: str | None
    ) -> dict[str, str]:
        self._return_digest_to_moderation(week_key)
        self._record_digest_event(week_key, request_id, "regenerate_digest", actor, comment_text)
        return self._digest_result(week_key)

    @usage_owned(IMAGE_OWNER_DIGEST, "week_key")
    def _apply_digest_cover(self, week_key: str, *, force: bool) -> str:
        """Generate a cover from the stored digest text and persist it.

        Same contract as `_apply_draft_cover`: `force=False` keeps an existing
        cover, `force=True` asks the provider for a new one and only replaces the
        stored URL when it answers. Standing image guidance and a hand-written
        prompt are read from this week's metadata so every cover path -- the
        regenerate-image button, a save from the edit form -- obeys them.
        """
        row = self.db.conn.execute(
            "SELECT body_ru, image_url, metadata_json FROM weekly_summaries WHERE week_key = ?",
            (week_key,),
        ).fetchone()
        if row is None:
            raise ValueError("digest not found")
        if row["image_url"] and not force:
            return str(row["image_url"])

        metadata = self._digest_metadata(row["metadata_json"])
        self.generator.drain_prompt_logs()
        image_url = self._persist_cover(
            self.generator.generate_image(
                row["body_ru"],
                topic=WEEKLY_DIGEST_TOPIC,
                guidance=metadata.get(IMAGE_GUIDANCE_METADATA_KEY),
                prompt_override=metadata.get(IMAGE_PROMPT_METADATA_KEY),
            ),
            owner_kind=IMAGE_OWNER_DIGEST,
            owner_id=week_key,
        )
        merge_prompt_logs(metadata, self.generator.drain_prompt_logs())
        metadata["image_provider"] = (
            self.generator.last_image_provider or self.generator.resolve_image_provider()
        )
        if self.generator.last_image_prompt:
            metadata["image_prompt"] = self.generator.last_image_prompt
            metadata["image_prompt_source"] = self.generator.last_image_prompt_source or ""
        if not image_url:
            detail = self.generator.last_image_error or "image provider returned no cover"
            metadata["image_generation_error"] = detail
            self.db.conn.execute(
                "UPDATE weekly_summaries SET metadata_json = ? WHERE week_key = ?",
                (json.dumps(metadata, ensure_ascii=False), week_key),
            )
            self.db.conn.commit()
            raise ValueError(f"digest image generation failed: {detail}")
        metadata.pop("image_generation_error", None)
        # A cover of its own replaces the one borrowed from a post of the week.
        metadata.pop("image_fallback", None)
        metadata.pop("image_inherited_from", None)
        self.db.conn.execute(
            "UPDATE weekly_summaries SET image_url = ?, metadata_json = ? WHERE week_key = ?",
            (image_url, json.dumps(metadata, ensure_ascii=False), week_key),
        )
        self.db.conn.commit()
        return image_url

    @generating
    @usage_scoped("regenerate_digest_image")
    @synchronized
    def regenerate_weekly_digest_image(
        self,
        week_key: str,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
    ) -> dict[str, str]:
        """Replace only the digest cover; the digest text stays untouched."""
        existing_event = self._digest_event(request_id)
        if existing_event is not None:
            return self._digest_result(week_key)
        self._validate_digest_week_key(week_key)
        self._ensure_digest_action(week_key, "regenerate_image")
        self._apply_digest_cover(week_key, force=True)
        self._record_digest_event(
            week_key, request_id, "regenerate_digest_image", actor, comment_text
        )
        self.db.conn.commit()
        return self._digest_result(week_key)

    @generating
    @usage_scoped("regenerate_digest_translation")
    @synchronized
    def regenerate_weekly_digest_translation(
        self,
        week_key: str,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
    ) -> dict[str, str]:
        """Replace only the English digest edition; the Russian text stays untouched."""
        existing_event = self._digest_event(request_id)
        if existing_event is not None:
            return self._digest_result(week_key)
        self._validate_digest_week_key(week_key)
        self._ensure_digest_action(week_key, "regenerate_translation")
        self._apply_digest_translation(week_key)
        self._record_digest_event(
            week_key, request_id, "regenerate_digest_translation", actor, comment_text
        )
        self.db.conn.commit()
        return self._digest_result(week_key)

    @usage_owned(IMAGE_OWNER_DIGEST, "week_key")
    def _apply_digest_translation(self, week_key: str) -> str:
        """Rebuild the English digest edition from the stored Russian one.

        Extracted so an extra review cycle can bring the translation along without
        writing a second decision into the history: a moderator asked for a review,
        not for a translation rebuild. `regenerate_weekly_digest_translation()` is
        the same work with an event attached, exactly as `_apply_draft_translation()`
        relates to `regenerate_draft_translation()`.
        """
        row = self.db.conn.execute(
            """
            SELECT body_ru, body_en, source_links_json, metadata_json
            FROM weekly_summaries
            WHERE week_key = ?
            """,
            (week_key,),
        ).fetchone()
        if row is None:
            raise ValueError("digest not found")
        metadata = self._digest_metadata(row["metadata_json"])
        self.generator.drain_prompt_logs()
        body_en = self.generator.translate_to_en(
            row["body_ru"],
            kind="digest_translation",
            digest=True,
        )
        source_links = self.generator.translate_source_titles(
            self.resolve_source_links_json(row["source_links_json"]),
            force=True,
        )
        merge_prompt_logs(metadata, self.generator.drain_prompt_logs())
        metadata["translation_provider"] = self.generator.last_translation_provider or ""
        if not body_en:
            detail = (
                self.generator.last_translation_error
                or "translation provider returned no text"
            )
            metadata["translation_error"] = detail
            self.db.conn.execute(
                "UPDATE weekly_summaries SET metadata_json = ? WHERE week_key = ?",
                (json.dumps(metadata, ensure_ascii=False), week_key),
            )
            self.db.conn.commit()
            raise ValueError(f"digest translation failed: {detail}")
        metadata.pop("translation_error", None)
        self.db.conn.execute(
            """
            UPDATE weekly_summaries
            SET body_en = ?, source_links_json = ?, metadata_json = ?
            WHERE week_key = ?
            """,
            (
                body_en,
                json.dumps(source_links, ensure_ascii=False),
                json.dumps(metadata, ensure_ascii=False),
                week_key,
            ),
        )
        self.db.conn.commit()
        return body_en

    @usage_owned(IMAGE_OWNER_DIGEST, "week_key")
    def _apply_digest_review(self, week_key: str, *, rounds: int) -> dict[str, object]:
        """Send the stored digest through `rounds` more author/editor cycles.

        Sources are the week's published posts, the same evidence the digest was
        written from. No event is recorded here: `review_weekly_digest_again`
        writes `review_digest`, and `edit_weekly_digest` already wrote `edit`.
        """
        sunday = self._validate_digest_week_key(week_key)
        row = self.db.conn.execute(
            "SELECT body_ru, metadata_json FROM weekly_summaries WHERE week_key = ?",
            (week_key,),
        ).fetchone()
        if row is None:
            raise ValueError("digest not found")

        if not self.settings.editorial_review_enabled:
            raise ValueError(
                "editorial review is disabled: set EDITORIAL_REVIEW_ENABLED=true to run extra cycles"
            )
        provider = self.generator.resolve_review_provider()
        if provider not in LLM_TEXT_PROVIDERS:
            raise ValueError(
                f"editorial review needs a DeepSeek or GigaChat provider; current is '{provider}'"
            )

        stored_body = str(row["body_ru"] or "")
        if not stored_body.strip():
            raise ValueError("digest has no Russian text to review")

        window = [item.isoformat() for item in digest_window_dates(sunday)]
        placeholders = ",".join(["?"] * len(window))
        source_rows = self.db.conn.execute(
            f"""
            SELECT body_ru FROM published_posts
            WHERE post_date IN ({placeholders}) AND visibility = 'public'
            ORDER BY post_date
            """,
            tuple(window),
        ).fetchall()

        metadata = self._digest_metadata(row["metadata_json"])
        self.generator.drain_prompt_logs()
        reviewed = self.generator.run_editorial_review(
            stored_body,
            topic=WEEKLY_DIGEST_TOPIC,
            sources=[str(item["body_ru"])[:600] for item in source_rows],
            digest=True,
            max_rounds=rounds,
            moderator_notes=metadata.get(TEXT_GUIDANCE_METADATA_KEY),
        )
        review = self.generator.last_editorial_review
        merge_prompt_logs(metadata, self.generator.drain_prompt_logs())

        if not review.get("enabled"):
            detail = str(review.get("error") or "the editor returned no readable verdict")
            metadata["editorial_review_error"] = detail
            self.db.conn.execute(
                "UPDATE weekly_summaries SET metadata_json = ? WHERE week_key = ?",
                (json.dumps(metadata, ensure_ascii=False), week_key),
            )
            self.db.conn.commit()
            raise ValueError(f"editorial review failed: {detail}")

        new_body = ensure_prefixed_headline(
            reviewed,
            WEEKLY_DIGEST_HEADER,
            fallback_title=DIGEST_TITLE_FALLBACK,
        )
        new_body = self.generator.enforce_body_length(new_body)
        body_changed = new_body.strip() != stored_body.strip()
        metadata.update(editorial_review_metadata(review))
        previous_cycles = 0
        try:
            previous_cycles = int(str(metadata.get("editorial_review_manual_cycles") or 0))
        except ValueError:
            previous_cycles = 0
        metadata["editorial_review_manual_cycles"] = str(
            previous_cycles + int(review.get("rounds") or 0)
        )

        self.db.conn.execute(
            "UPDATE weekly_summaries SET body_ru = ?, metadata_json = ? WHERE week_key = ?",
            (new_body, json.dumps(metadata, ensure_ascii=False), week_key),
        )
        self.db.conn.commit()

        translation_error = ""
        if body_changed:
            try:
                self._apply_digest_translation(week_key)
            except ValueError as exc:
                translation_error = str(exc)

        return {
            "week_key": week_key,
            "body_ru": new_body,
            "body_changed": body_changed,
            "rounds": int(review.get("rounds") or 0),
            "verdict": str(review.get("verdict") or ""),
            "ready": bool(review.get("ready")),
            "fact_check_ran": bool(review.get("fact_check_ran")),
            "revisions_applied": int(review.get("revisions_applied") or 0),
            "translation_error": translation_error,
        }

    @generating
    @usage_scoped("digest_review")
    @synchronized
    def review_weekly_digest_again(
        self,
        week_key: str,
        request_id: str,
        actor: str,
        rounds: int,
        comment_text: str | None = None,
    ) -> dict[str, str]:
        """Extra editorial cycles on the stored digest, the counterpart of `review`.

        The digest is checked against the week's published posts, exactly as it was
        when it was written: those posts are its sources.
        """
        if rounds < 1 or rounds > MAX_MANUAL_REVIEW_ROUNDS:
            raise ValueError(
                f"review rounds must be between 1 and {MAX_MANUAL_REVIEW_ROUNDS}"
            )
        existing_event = self._digest_event(request_id)
        if existing_event is not None:
            return self._digest_result(week_key)
        self._validate_digest_week_key(week_key)
        self._ensure_digest_action(week_key, "review")
        review = self._apply_digest_review(week_key, rounds=rounds)
        self._record_digest_event(week_key, request_id, "review_digest", actor, comment_text)
        self.db.conn.commit()
        result = self._digest_result(week_key)
        result["translation_error"] = str(review.get("translation_error") or "")
        return result

    @generating
    @usage_scoped("digest_edit")
    @synchronized
    def edit_weekly_digest(
        self,
        week_key: str,
        request_id: str,
        actor: str,
        *,
        body_ru: str | None = None,
        body_en: str | None = None,
        text_guidance: str | None = None,
        image_guidance: str | None = None,
        image_prompt: str | None = None,
        run_review: bool = False,
        rounds: int = 1,
        regenerate_image: bool = False,
        comment_text: str | None = None,
    ) -> dict[str, object]:
        """Moderator corrections to a weekly digest, the counterpart of `edit_draft`.

        The digest has no `post_drafts` row: instructions live on
        `weekly_summaries.metadata_json` under the same keys a daily post uses.
        Public APIs read that same row, so a published digest shows the edit
        without a second table to keep in step.
        """
        if rounds < 1 or rounds > MAX_MANUAL_REVIEW_ROUNDS:
            raise ValueError(
                f"review rounds must be between 1 and {MAX_MANUAL_REVIEW_ROUNDS}"
            )

        existing = self._digest_event(request_id)
        if existing is not None:
            return self._digest_edit_result(week_key)

        self._validate_digest_week_key(week_key)
        self._ensure_digest_action(week_key, "edit")
        row = self.db.conn.execute(
            """
            SELECT body_ru, body_en, metadata_json
            FROM weekly_summaries
            WHERE week_key = ?
            """,
            (week_key,),
        ).fetchone()
        if row is None:
            raise ValueError("digest not found")

        metadata = self._digest_metadata(row["metadata_json"])
        text_guidance = self._clean_moderator_note(text_guidance, field="text_guidance")
        image_guidance = self._clean_moderator_note(image_guidance, field="image_guidance")
        image_prompt = self._clean_moderator_note(image_prompt, field="image_prompt")

        stored_ru = str(row["body_ru"] or "")
        stored_en = str(row["body_en"] or "")
        new_ru = (body_ru or "").strip()
        new_en = (body_en or "").strip()
        for field, value in (("body_ru", new_ru), ("body_en", new_en)):
            if len(value) > MAX_MANUAL_BODY_CHARS:
                raise ValueError(f"{field} must be at most {MAX_MANUAL_BODY_CHARS} characters")

        body_changed = bool(new_ru) and new_ru != stored_ru.strip()
        translation_edited = bool(new_en) and new_en != stored_en.strip()

        if body_changed:
            metadata["manual_edit_at"] = utc_now_naive().isoformat()
            metadata["manual_edit_by"] = actor
            try:
                edits = int(str(metadata.get("manual_edit_count") or 0))
            except ValueError:
                edits = 0
            metadata["manual_edit_count"] = str(edits + 1)
            for key in EDITORIAL_REVIEW_VERDICT_KEYS:
                metadata.pop(key, None)
        if translation_edited:
            metadata["translation_provider"] = "moderator"
            metadata.pop("translation_error", None)
            metadata.pop("translation_fallback", None)
            metadata.pop("translation_inherited_from", None)

        self._apply_note_metadata(metadata, TEXT_GUIDANCE_METADATA_KEY, text_guidance)
        self._apply_note_metadata(metadata, IMAGE_GUIDANCE_METADATA_KEY, image_guidance)
        self._apply_note_metadata(metadata, IMAGE_PROMPT_METADATA_KEY, image_prompt)

        final_ru = new_ru if body_changed else stored_ru
        final_en = new_en if translation_edited else (stored_en or None)
        self.db.conn.execute(
            """
            UPDATE weekly_summaries
            SET body_ru = ?, body_en = ?, metadata_json = ?
            WHERE week_key = ?
            """,
            (final_ru, final_en, json.dumps(metadata, ensure_ascii=False), week_key),
        )
        self._record_digest_event(week_key, request_id, "edit", actor, comment_text)

        review: dict[str, object] | None = None
        review_error = ""
        translation_error = ""
        image_error = ""

        if run_review:
            try:
                review = self._apply_digest_review(week_key, rounds=rounds)
                translation_error = str(review.get("translation_error") or "")
            except ValueError as exc:
                review_error = str(exc)
        elif body_changed and not translation_edited:
            try:
                self._apply_digest_translation(week_key)
            except ValueError as exc:
                translation_error = str(exc)

        if regenerate_image:
            try:
                self._apply_digest_cover(week_key, force=True)
            except ValueError as exc:
                image_error = str(exc)

        result = self._digest_edit_result(week_key)
        result.update(
            {
                "body_changed": body_changed or bool(review and review.get("body_changed")),
                "review": review,
                "review_error": review_error,
                "translation_error": translation_error,
                "image_error": image_error,
            }
        )
        return result

    def _digest_edit_result(self, week_key: str) -> dict[str, object]:
        """The digest as the edit form should redraw it after a save."""

        row = self.db.conn.execute(
            """
            SELECT state, body_ru, body_en, image_url, metadata_json
            FROM weekly_summaries
            WHERE week_key = ?
            """,
            (week_key,),
        ).fetchone()
        if row is None:
            raise ValueError("digest not found")
        metadata = self._digest_metadata(row["metadata_json"])
        return {
            "week_key": week_key,
            "state": self.normalize_state(row["state"]),
            "body_ru": row["body_ru"] or "",
            "body_en": row["body_en"] or "",
            "image_url": row["image_url"] or "",
            "text_guidance": str(metadata.get(TEXT_GUIDANCE_METADATA_KEY) or ""),
            "image_guidance": str(metadata.get(IMAGE_GUIDANCE_METADATA_KEY) or ""),
            "image_prompt": str(metadata.get(IMAGE_PROMPT_METADATA_KEY) or ""),
            "body_changed": False,
            "review": None,
            "review_error": "",
            "translation_error": "",
            "image_error": "",
        }

    @synchronized
    def select_digest_cover(
        self,
        week_key: str,
        image_id: int,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
    ) -> dict[str, str]:
        """Put a cover this week's digest already has back in force."""

        existing = self._digest_event(request_id)
        if existing is not None:
            return self._digest_result(week_key)

        self._validate_digest_week_key(week_key)
        row = self._ensure_digest_action(week_key, "select_image")
        link = self.db.image_link_for_owner(image_id, IMAGE_OWNER_DIGEST, week_key)
        if link is None:
            raise ValueError("image is not in this digest's cover history")

        metadata = self._digest_metadata(
            self.db.conn.execute(
                "SELECT metadata_json FROM weekly_summaries WHERE week_key = ?",
                (week_key,),
            ).fetchone()["metadata_json"]
        )
        image_url = f"/api/images/{image_id}"
        if link["image_prompt"]:
            metadata["image_prompt"] = str(link["image_prompt"])
        if link["prompt_source"]:
            metadata["image_prompt_source"] = str(link["prompt_source"])
        if link["provider"]:
            metadata["image_provider"] = str(link["provider"])
        metadata.pop("image_generation_error", None)
        metadata.pop("image_fallback", None)
        metadata.pop("image_inherited_from", None)
        metadata["image_selected_at"] = utc_now_naive().isoformat()
        metadata["image_selected_by"] = actor

        self.db.conn.execute(
            "UPDATE weekly_summaries SET image_url = ?, metadata_json = ? WHERE week_key = ?",
            (image_url, json.dumps(metadata, ensure_ascii=False), week_key),
        )
        self._record_digest_event(week_key, request_id, "select_image", actor, comment_text)
        self.db.conn.commit()
        return {
            "week_key": week_key,
            "state": self.normalize_state(row["state"]),
            "image_url": image_url,
        }

    def _digest_event(self, request_id: str) -> str | None:
        row = self._event_for_request(request_id)
        return str(row["draft_id"]) if row is not None else None

    def _record_digest_event(
        self,
        week_key: str,
        request_id: str,
        action: str,
        actor: str,
        comment_text: str | None = None,
    ) -> None:
        # Digest audit reuses `moderation_events` with `digest:<week_key>` as the subject id.
        self.db.conn.execute(
            """
            INSERT INTO moderation_events(draft_id, request_id, action, actor, comment_text, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (
                f"digest:{week_key}",
                request_id,
                action,
                actor,
                comment_text,
                utc_now_naive().isoformat(),
            ),
        )
        self.db.conn.commit()

    def _digest_result(self, week_key: str) -> dict[str, str]:
        row = self.db.conn.execute(
            """
            SELECT state, body_ru, body_en, image_url, visibility
            FROM weekly_summaries
            WHERE week_key = ?
            """,
            (week_key,),
        ).fetchone()
        if row is None:
            raise ValueError("digest not found")
        return {
            "week_key": week_key,
            "state": row["state"],
            "body_ru": row["body_ru"],
            "body_en": row["body_en"] or "",
            "image_url": row["image_url"] or "",
            "visibility": row["visibility"],
        }

    @generating
    def _refresh_digest_for_date(self, post_date: str) -> None:
        """Rebuild the digest of the week `post_date` falls in, if there is one.

        Called after a publication, an unpublish, a hide or a restore, once the
        action itself has committed; the model calls run under the generator
        lock only, and the row is taken back to moderation under `db.lock`.
        """
        target = date.fromisoformat(post_date)
        sunday = week_key_for_date(target)
        with self.db.lock:
            existing = self.db.conn.execute(
                "SELECT visibility FROM weekly_summaries WHERE week_key = ?",
                (sunday.isoformat(),),
            ).fetchone()
        if existing is None:
            return
        if existing["visibility"] == "hidden":
            # Hide/restore is a reversible visibility operation. Keep the exact hidden
            # snapshot until the moderator explicitly restores or regenerates it.
            return
        window = [item.isoformat() for item in digest_window_dates(sunday)]
        # A refresh must never fail the moderation action that triggered it, so a missing
        # cover is reported in digest metadata instead of raising.
        body = self.build_weekly_digest(sunday.isoformat(), window, require_image=False)
        if body:
            # The aggregate changed, so the new digest text must pass the same gate as
            # any other regenerated publication before it can return to the public site.
            self._return_digest_to_moderation(sunday.isoformat())

    @synchronized
    def _return_digest_to_moderation(self, week_key: str) -> None:
        self.db.conn.execute(
            """
            UPDATE weekly_summaries
            SET state = 'awaiting_moderation', visibility = 'unpublished'
            WHERE week_key = ?
            """,
            (week_key,),
        )
        self.surfaces.disarm_if_unpublishable(ENTITY_DIGEST, week_key)
        self.db.conn.commit()

    def _save_draft(self, draft: Draft) -> None:
        self.db.conn.execute(
            """
            INSERT INTO post_drafts(
              draft_id, state, body_ru, body_en, image_url, source_links_json, created_at,
              moderation_deadline_at, regenerate_attempts, skip_reason, metadata_json, scheduled_post_date,
              scheduled_publish_at, parent_draft_id
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                draft.draft_id,
                draft.state,
                draft.body_ru,
                draft.body_en,
                draft.image_url,
                json.dumps(draft.source_links, ensure_ascii=False),
                draft.created_at.isoformat(),
                draft.moderation_deadline_at.isoformat(),
                draft.regenerate_attempts,
                draft.skip_reason,
                json.dumps(draft.metadata, ensure_ascii=False),
                draft.scheduled_post_date,
                draft.scheduled_publish_at.isoformat() if draft.scheduled_publish_at else None,
                draft.parent_draft_id,
            ),
        )
        self.db.conn.commit()

    def _set_state(
        self,
        draft_id: str,
        state: DraftState,
        skip_reason: str | None = None,
        *,
        refresh_deadline: bool = False,
        update_skip_reason: bool = False,
    ) -> None:
        fields = ["state = ?"]
        params: list[object] = [state]
        if state != "approved":
            # A manual publish moment belongs to the approved material it was armed for.
            # Rejecting, reopening or superseding that material disarms it, so a later
            # tick can never publish a version the moderator has taken back.
            fields.append("scheduled_publish_at = NULL")
        if update_skip_reason or skip_reason is not None or is_final_state(state):
            fields.append("skip_reason = ?")
            params.append(skip_reason)
        if refresh_deadline:
            fields.append("moderation_deadline_at = ?")
            params.append(
                (
                    utc_now_naive() + timedelta(minutes=self.settings.moderation_sla_minutes)
                ).isoformat()
            )
        params.append(draft_id)
        # Leaving the publishable states takes the material's scheduled surface
        # publications off the calendar too; see `SurfaceService.disarm_if_unpublishable`.
        disarm_surfaces = state not in ("approved", "published")
        self.db.conn.execute(
            f"UPDATE post_drafts SET {', '.join(fields)} WHERE draft_id = ?",
            tuple(params),
        )
        self.db.conn.commit()
        if disarm_surfaces:
            self.surfaces.disarm_if_unpublishable(ENTITY_POST, draft_id)

    def _resolve_local_now(self, now: datetime | None) -> datetime:
        if now is None:
            return datetime.now(tz=ZoneInfo(self.settings.timezone))
        if now.tzinfo is None:
            return now.replace(tzinfo=ZoneInfo(self.settings.timezone))
        return now.astimezone(ZoneInfo(self.settings.timezone))

    def _is_post_published_for_date(self, post_date: str) -> bool:
        row = self.db.conn.execute(
            "SELECT 1 FROM published_posts WHERE post_date = ? AND visibility = 'public' LIMIT 1",
            (post_date,),
        ).fetchone()
        return row is not None

    def _draft_state(self, draft_id: str) -> str:
        row = self.db.conn.execute(
            "SELECT state FROM post_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        return row["state"] if row else "unknown"

    def _existing_daily_draft(self, post_date: str) -> str | None:
        row = self.db.conn.execute(
            """
            SELECT draft_id FROM post_drafts
            WHERE scheduled_post_date = ?
              AND state != 'superseded'
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (post_date,),
        ).fetchone()
        return row["draft_id"] if row else None

    def _approved_daily_draft(self, post_date: str) -> str | None:
        """The version of the day cleared for publication, whatever its position.

        `_existing_daily_draft` names the newest version, which is right for
        "is there a draft to moderate". It is wrong for "is there something to
        publish": a moderator may reopen and approve an older version while a
        newer one is still awaiting moderation, and the tick then waited on the
        newer one instead of publishing the approved one.
        """
        row = self.db.conn.execute(
            """
            SELECT draft_id FROM post_drafts
            WHERE scheduled_post_date = ?
              AND state = 'approved'
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (post_date,),
        ).fetchone()
        return row["draft_id"] if row else None

    def _manual_day_publication(
        self, today: date, now_local: datetime, publish_time: time
    ) -> dict[str, str] | None:
        """Tick outcome for an approved manual post on a day the calendar skips.

        `None` when the day has nothing approved, so the caller falls back to
        `skip_day`. A manual publication moment is still honoured by
        `publish_due_scheduled` before this runs; until it arrives the tick
        reports it the way a weekday does.
        """
        post_date = today.isoformat()
        if not self.settings.scheduler_auto_publish_approved:
            return None
        if self._is_post_published_for_date(post_date):
            return {"action": "already_published"}
        draft_id = self._approved_daily_draft(post_date)
        if draft_id is None:
            return None
        outcome: dict[str, str] = {"draft_id": draft_id, "state": "approved"}
        manual_moment = self._scheduled_publish_at(draft_id)
        if manual_moment is not None:
            outcome["action"] = "waiting_manual_publish_time"
            outcome["scheduled_publish_at"] = manual_moment.isoformat()
            outcome["scheduled_publish_at_local"] = format_local_datetime(
                manual_moment, self.settings.timezone
            )
            return outcome
        if now_local.time() < publish_time:
            outcome["action"] = "waiting_publish_time"
            return outcome
        state = self.publish_if_approved(draft_id, post_date)
        outcome["action"] = f"daily_{state}"
        outcome["state"] = state
        return outcome

    def _daily_moderation_deadline_floor(self, post_date: str) -> datetime:
        """Publish moment of the day, as naive UTC, used as the SLA floor for early drafts."""
        publish_moment = publish_moment_for_date(
            date.fromisoformat(post_date),
            self.publish_time,
            self.settings.timezone,
        )
        return publish_moment.astimezone(UTC).replace(tzinfo=None)

    def _draft_cover_url(self, draft_id: str) -> str | None:
        """Cover of an existing draft, including the one kept by its publication."""
        row = self.db.conn.execute(
            """
            SELECT COALESCE(NULLIF(d.image_url, ''), NULLIF(p.image_url, '')) AS image_url
            FROM post_drafts d
            LEFT JOIN published_posts p ON p.draft_id = d.draft_id
            WHERE d.draft_id = ?
            """,
            (draft_id,),
        ).fetchone()
        if row is None or not row["image_url"]:
            return None
        return str(row["image_url"])

    def _supersede_draft(self, draft_id: str) -> str:
        """Mark a replaced draft as `superseded`; the moderator can still reopen it."""
        current = self.normalize_state(self._draft_state(draft_id))
        if current == "superseded":
            return current
        if not can_transition(current, "superseded"):
            # Legacy or unknown row: the newer draft already wins by created_at, so keep the
            # old state instead of failing a generation that has produced a valid draft.
            return current
        self._set_state(draft_id, "superseded")
        return "superseded"

    @usage_scoped("scheduled")
    def _create_daily_draft(
        self,
        post_date: str,
        *,
        parent_draft_id: str | None = None,
        extra_metadata: dict[str, str] | None = None,
    ) -> str:
        """Generate the daily draft from live sources, optionally replacing a previous version."""
        attempts = 0
        metadata = dict(extra_metadata or {})
        fallback_image_url: str | None = None
        if parent_draft_id:
            row = self.db.conn.execute(
                "SELECT regenerate_attempts FROM post_drafts WHERE draft_id = ?",
                (parent_draft_id,),
            ).fetchone()
            attempts = int(row["regenerate_attempts"]) + 1 if row else 1
            metadata["regenerated_from"] = parent_draft_id
            fallback_image_url = self._draft_cover_url(parent_draft_id)
        try:
            draft = self.ingest_from_sources(
                scheduled_post_date=post_date,
                moderation_deadline_floor=self._daily_moderation_deadline_floor(post_date),
                parent_draft_id=parent_draft_id,
                regenerate_attempts=attempts,
                extra_metadata=metadata or None,
                fallback_image_url=fallback_image_url,
            )
        except Exception as exc:
            self.last_pipeline_error = f"{post_date}: {exc}"
            raise
        self.last_pipeline_error = None
        # Supersede only after the replacement exists: a failed run must keep the old draft current.
        if parent_draft_id:
            with self.db.lock:
                self._supersede_draft(parent_draft_id)
        # The surface versions are written by the same run that wrote the post,
        # so a moderator who opens the draft finds Telegram and Dzen already
        # prepared rather than a button to press for each of them.
        self.surfaces.request_auto_adaptation(
            ENTITY_POST, draft.draft_id, actor=current_actor()
        )
        return draft.draft_id

    def _ensure_daily_draft(self, post_date: str) -> str:
        existing = self._existing_daily_draft(post_date)
        if existing:
            return existing
        return self._create_daily_draft(post_date)

    def _apply_moderation_sla(self, now: datetime) -> None:
        rows = self.db.conn.execute(
            """
            SELECT draft_id FROM post_drafts
            WHERE state = 'awaiting_moderation' AND moderation_deadline_at < ?
            """,
            (now.isoformat(),),
        ).fetchall()
        for row in rows:
            self.moderation_deadline_action(row["draft_id"])

    def _run_moderation_reminders(self, now: datetime) -> None:
        due = self.due_moderation_reminders(now=now)
        if not due:
            return
        reminders = "; ".join([f"{draft_id}:{minutes}m" for draft_id, minutes in due])
        # stdout only -- an external delivery channel is still planned/future.
        # Going through the logger at least gives the reminder a level and a
        # timestamp, so it can be found in the container log after the fact.
        logger.info("moderation reminders due: %s", reminders)

    def resolve_topic_for_date(self, scheduled_post_date: str | None = None) -> str:
        """Topic the plan assigns to a date, in the service timezone.

        Saturday is clamped onto Friday's topic by `TopicPlan.topic_for_weekday()`,
        which is the same positional rule the `.env` mapping applied; Sunday never
        reaches here because it builds a digest.
        """
        if scheduled_post_date:
            target_date = date.fromisoformat(scheduled_post_date)
        else:
            target_date = datetime.now(tz=ZoneInfo(self.settings.timezone)).date()
        topic = self._topic_plan.topic_for_weekday(target_date.weekday())
        return topic or "ai_news"

    def _build_gnews_query_for_topic(self, topic: str) -> str:
        topic_keywords = self.generator.topic_keywords(topic)
        if topic_keywords:
            return " OR ".join(topic_keywords)
        return self.settings.gnews_query
