from __future__ import annotations

import json
import logging
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app import usage_rate_sync
from app.auth_accounts import (
    ROLE_MODERATOR,
    STATUS_ACTIVE,
    bootstrap_account,
    find_admin_account,
    reconcile_admin_email,
    reset_account_from_env,
)
from app.body_length import BODY_LENGTH_METADATA_KEY, normalize_body_length
from app.body_length import ORIGIN_OVERRIDE as BODY_LENGTH_OVERRIDE
from app.body_length import metadata_value as body_length_metadata
from app.budget import BUDGET_FX_SETTING_KEY, BudgetExhausted, BudgetState, budget_state, ensure_budget
from app.calendar_logic import (
    day_decision,
    digest_window_dates,
    draft_generation_time,
    parse_publish_time,
    publish_moment_for_date,
)
from app.channel_showcase import ChannelShowcaseDesk
from app.config import Settings
from app.content_generation import (
    ContentGenerator,
    query_keyword,
)
from app.covers import (  # noqa: F401 -- the owner kinds are re-exported for the routers and the tests
    IMAGE_GUIDANCE_METADATA_KEY,
    IMAGE_OWNER_DIGEST,
    IMAGE_OWNER_DRAFT,
    IMAGE_PROMPT_METADATA_KEY,
    IMAGE_PROMPT_SOURCE_INHERITED,
    CoverStore,
)
from app.db import Database, generating, generating_for, synchronized  # noqa: F401 -- generating and synchronized are re-exported for the tests
from app.dedup import (
    select_items_with_ratio,
    unique_news_items,
)
from app.digest_desk import DigestDesk
from app.discovery.brief import BriefDesk
from app.discovery.catalog import CatalogDesk
from app.discovery.desk import (
    ACTION_NO_DRAFT,
    ACTION_WAITING,
    KIND_NO_DRAFT,
    KIND_POOL,
    KIND_WAIT,
    META_BUILT_ANYWAY,
    DiscoveryDesk,
    chosen_items,
    clip_source_runs,
)
from app.discovery.embeddings import EmbeddingClient
from app.discovery.extract import AUTHOR_LEAD_MAX
from app.discovery.feedback import FeedbackDesk
from app.discovery.job import DiscoveryJob
from app.discovery.limits import KIND_BUILD_ANYWAY
from app.discovery.planner import ClientWordstat, QueryPlanner
from app.discovery.policy.freshness import RegisterFreshness
from app.discovery.policy.gnews import GnewsGuard
from app.discovery.policy.manual_sites import load_manual_sites
from app.discovery.policy.post_level import PostLevelCache
from app.discovery.policy.topic_level import TOPIC_SUSPENDED_DETAIL, TopicLevel, suspended_detail
from app.discovery.runs import DayRun, DayRuns, PooledDay
from app.discovery.search_client import SearchClient
from app.discovery.store import open_store
from app.draft_desk import DraftDesk
from app.draft_store import DraftStore
from app.edition import AI_EDITION
from app.editorial_settings import (  # noqa: F401 -- the setting keys are re-exported for the tests
    CONTENT_PROVIDER_SETTING_KEY,
    GENERATION_PROFILE_SETTING_KEY,
    IMAGE_PROVIDER_SETTING_KEY,
    LANGUAGE_QUOTA_SETTING_KEY,
    PUBLISH_TIME_SETTING_KEY,
    TOPIC_PLAN_SEED_ACTOR,
    TOPIC_PLAN_SEED_MARKER,
    TOPIC_PLAN_SETTING_KEY,
    EditorialSettings,
)
from app.http_client import configure_tls
from app.job_progress import (
    STAGE_SAVE,
    STAGE_SOURCES,
    STAGES_GENERATE,
    JobRegistry,
    job_progress,
    report_stage,
    set_result,
)
from app.knowledge import KNOWLEDGE_METADATA_KEY
from app.material import (  # noqa: F401 -- MAX_MODERATOR_NOTE_CHARS and normalize_source_links are re-exported
    EDITORIAL_REVIEW_VERDICT_KEYS,
    ENTITY_DIGEST,
    ENTITY_POST,
    MAX_MANUAL_BODY_CHARS,
    MAX_MANUAL_REVIEW_ROUNDS,
    MAX_MODERATOR_NOTE_CHARS,
    SOURCE_DIGEST_METADATA_KEY,
    TEXT_GUIDANCE_METADATA_KEY,
    TOPIC_KEYWORDS_METADATA_KEY,
    apply_note_metadata,
    clean_moderator_note,
    editorial_review_metadata,
    event_for_request,
    merge_prompt_logs,
    normalize_source_links,
    parse_metadata,
    record_moderation_event,
    resolve_source_links_json,
)
from app.models import Draft, DraftState, RawNewsItem, SourceLink
from app.owner_settings import AccountSettingsStore, OwnerEditorialSettings, RuntimeSettingsStore
from app.security_audit import (
    EVENT_ACCOUNT_BOOTSTRAPPED,
    EVENT_ACCOUNT_RESET_FROM_ENV,
    EVENT_ADMIN_EMAIL_CHANGED,
    OUTCOME_FAILURE,
    OUTCOME_SUCCESS,
    purge_if_due,
    record_event,
)
from app.site_publisher import MAX_MANUAL_SCHEDULE_DAYS, SitePublisher  # noqa: F401 -- the bound is re-exported
from app.sources import SourceClient
from app.state_machine import (
    actions_for_publication,
    actions_for_state,
    normalize_state,
    transition_state,
)
from app.surface_service import SurfaceService
from app.time_utils import (
    format_local_datetime,
    local_date_from_utc,
    utc_now_naive,
)
from app.topic_plan import EMPTY_PLAN_DETAIL, TopicSnapshot, default_plan, serialize_plan, validate_plan_payload
from app.usage_tracking import (
    ACTOR_SCHEDULER,
    UsageRecord,
    current_actor,
    usage_account,
    usage_owner,
    usage_scoped,
)

logger = logging.getLogger(__name__)

# `MAX_MANUAL_REVIEW_ROUNDS`, `MAX_MANUAL_BODY_CHARS`, `MAX_MODERATOR_NOTE_CHARS`
# and `TEXT_GUIDANCE_METADATA_KEY` live in `app.material`, shared by both desks,
# and are re-exported here.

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
        # Where each long job is, for the console's progress bar
        # (`app/job_progress.py`); in memory, its own lock.
        self.jobs = JobRegistry()
        self.sources = SourceClient(settings)
        # The public page of each moderator channel in MAX and Telegram
        # (channel-showcase-v1): who has one, its address, what it shows.
        # Database only, no network; the reader's site is asked of the surface
        # service per call, and nothing is read at construction.
        self.channel_showcases = ChannelShowcaseDesk(
            settings, db,
            default_owner=lambda: self.admin_account_id,
            origin=lambda: self.surfaces.reader_origin(),
        )
        # Level P of the topic policy (step DS-4.4b, invariant I-D10): the
        # registers in force as one compiled snapshot, built again when a
        # synchronisation moved them. Every public copy takes its footnotes
        # from it, the desks ask it before «Одобрить», the dispatcher before a
        # channel. Database only, read on the first use.
        self.post_level = PostLevelCache(db)
        # Publication to Telegram, Dzen and MAX. A collaborator rather than more
        # methods here: this class is already the largest in the service, and
        # surface publication shares nothing with draft generation but the
        # database handle -- and the generator lock. A moderator's messenger
        # post links to its channel's showcase, asked of the desk
        # above for every message.
        self.surfaces = SurfaceService(
            settings, db, generator,
            generation_lock=self.generation_lock, jobs=self.jobs,
            default_owner=lambda: self.admin_account_id,
            owner_generation=self.owner_generation,
            showcase_link=self.channel_showcases.link_for,
            post_level=self.post_level.current,
        )
        # One process, one TLS policy: every outbound call reads it from
        # `http_client`, and this constructor is the one place both `app.main`
        # and every test pass through.
        configure_tls(
            ca_bundle=settings.tls_ca_bundle,
            credential_insecure_retry=settings.tls_insecure_retry,
        )
        # Stage 1 keeps the last generation failure in memory only; it is lost on
        # restart. Kept per owner, because the tick prepares each owner's
        # material in turn and one owner's failure is not another's news; the
        # `last_pipeline_error` property reads and writes the administrator's
        # entry, which is what every reader of the attribute meant so far.
        self._pipeline_errors: dict[str | None, str | None] = {}
        self._admin_account_id: str | None = None
        # Moderator's topic catalogue and weekday schedule; loaded from
        # `runtime_settings` below and refreshed after every save.
        self.db.init_schema()
        self.db.register_local_date(settings.timezone)
        self.db.seed_usage_rates()
        # Every paid request goes to the ledger as it completes. The lock is a
        # RLock, so the sink is safe both under `@synchronized` and from the
        # surface service, which calls the model outside the lock.
        self.generator.usage_sink = self._store_usage
        self._reconcile_persisted_data()
        # The editorial settings -- publication time, language quota,
        # providers, tuning presets, topic plan -- belong to whoever owns the
        # material: one set per account, over `account_settings`, no network, no
        # material. The facade keeps one-line delegates for the administrator's
        # set so the routes and the tests read as before.
        self.editorial_by_owner = OwnerEditorialSettings(
            self._build_editorial_settings,
            default_owner=lambda: self.admin_account_id,
        )
        # What belongs to the process rather than to an owner: when the prices
        # were last synced, when the journal was last pruned, the exchange rate
        # a budget in roubles is measured with.
        self.runtime_settings = RuntimeSettingsStore(db)
        # Discovery v2 (docs/discovery/stage2/plan.md §2.4): how fresh the
        # policy's mandatory registers are, in memory for `/readyz` and the
        # gates (I-D11), and the fourth background job that keeps them.
        self.register_freshness = RegisterFreshness(db)
        # The search file (ADR-D03): a second SQLite file with its own
        # connection and lock, made only while v2 is enabled and opened
        # whenever it exists -- the job's retention reaches the texts an
        # earlier day of v2 left there. `None` without a file and with v2 off.
        self.discovery_store = open_store(settings)
        # The Search API (step DS-2.6): deferred and synchronous web search and
        # Wordstat. One client a process, because the quotas are the cloud's:
        # its limiters and breakers are the process's. The job polls through
        # it what was paid for, whatever the switches of v2 say.
        self.search_client = SearchClient(self)
        # The vectors of the candidates and of the briefs' facets (step DS-3.1):
        # AI Studio's quota is the cloud's, so the limiter is the process's, and
        # the cache of the search file is shared by the owners.
        self.embeddings = EmbeddingClient(self)
        self.discovery_job = DiscoveryJob(self)
        # The gates of the topic policy on the GNews query of a v1 day
        # (step DS-1.4, decision R-D19), in the mode the operator set.
        self.gnews_guard = GnewsGuard(db, self.register_freshness)
        # Level T of the topic policy (step DS-1.5): the dictionaries over the
        # rubrics of v1 -- each save of a plan, each day's rubric, the pass
        # below -- and the two votes over a topic of v2, sent through the
        # direct transport (gate Q5) and never «разрешено» while a register
        # above is stale (I-D11).
        self.topic_level = TopicLevel(self)
        # The briefs of topics (step DS-1.6): parsed from the owner's words,
        # kept by version with their verdicts in `topic_briefs`, the niche's
        # edition for a moderator's prompts (U-12), and the reclassification
        # the `discovery` job runs after a new policy version (POL-07).
        self.briefs = BriefDesk(self, topic_level=self.topic_level)
        # The plan of search queries of a brief's version in force (step
        # DS-2.7): the model's words or the templates', every operator and
        # window the code's, every query through the gates before it leaves.
        # Its Wordstat goes through the search client above, which keeps the
        # whole of a request's account: one reservation, one journal row, one
        # ledger row a request.
        self.query_planner = QueryPlanner(self, wordstat=ClientWordstat(self))
        # The catalogues of the topics' sources (step DS-2.8): built and checked
        # by the `discovery` job one fetch at a time, kept by their owners --
        # «Добавить свой», «Не подходит», «Исключить сайт», a rebuild at its price.
        self.source_catalog = CatalogDesk(self)
        # The runs of the owners' days (step DS-2.9): claimed with their payer,
        # their queries sent before the draft's window, what they find kept in
        # the search file and cut into a pool ten minutes before the draft.
        self.runs = DayRuns(self)
        # The day of an owner in `live` (step DS-3.6b): what the tick does with
        # it -- the draft from the pool, a wait, the owner's fallback -- and the
        # texts a decision on such a draft keeps 72 hours more.
        self.discovery_desk = DiscoveryDesk(self)
        # The sources of a draft of a pool on the desk (step DS-4.2): what each one
        # is, the owner's marks on them, and the rules the marks make for the
        # owner's next runs (R-D24) -- the trust of a site the ranking reads.
        self.discovery_feedback = FeedbackDesk(self)
        # Covers: the bytes, their binding to a draft or a digest, the history.
        self.covers = CoverStore(settings, db, generator, default_topic=self.resolve_topic_for_date)
        # The Sunday digest: built from the week's public posts, moderated, edited.
        self.digests = DigestDesk(
            settings, db, generator, self.surfaces, self.covers,
            generation_lock=self.generation_lock, jobs=self.jobs,
            default_owner=lambda: self.admin_account_id,
            owner_generation=self.owner_generation,
            post_level=self.post_level.current,
        )
        # The rows of `post_drafts`: saved, moved between states, looked up by day.
        self.draft_store = DraftStore(settings, db, self.surfaces)
        # The draft desk: the moderator's actions over a post. A regeneration is
        # a whole day's generation, which stays with the facade (the tick owns
        # it); the desk gets it, the day's topic and the SLA floor as callables
        # -- and, for a draft of a pool of Discovery v2, the regeneration from
        # that pool (step DS-3.7).
        self.drafts = DraftDesk(
            settings, db, generator, self.surfaces, self.covers, self.draft_store,
            ingest=self.ingest_and_prepare,
            topic_for_date=self.resolve_topic_for_date,
            deadline_floor=self._daily_moderation_deadline_floor,
            generation_lock=self.generation_lock,
            jobs=self.jobs,
            owner_generation=self.owner_generation,
            post_level=self.post_level.current,
            regenerate_from_pool=self.discovery_desk.regenerate,
        )
        # Publication to the site: publish, schedule, unpublish, hide, restore.
        self.publisher = SitePublisher(
            settings, db, self.covers, self.digests, self.draft_store,
            ensure_translation=self.drafts.ensure_translation, generation_lock=self.generation_lock,
            site_owner=lambda: self.admin_account_id,
            owner_generation=self.owner_generation,
        )
        self._bootstrap_moderator_account()
        self._adopt_ownerless_material()
        self._seed_moderator_topic_plans()
        # Every plan in force through the dictionaries of the topic policy: a
        # rubric saved before they checked it, and found forbidden now, is
        # journalled and reported once (clarification U-4).
        self.topic_level.run_plan_pass()
        # The administrator's settings are what the generator starts with, as
        # before. Every generation re-applies its own owner's (`owner_generation`),
        # so this is the state of an idle process rather than a promise.
        self.editorial.apply_to(generator)

    def _adopt_ownerless_material(self) -> None:
        """Give the administrator every row that has no owner yet.

        Migration v3 backfills what was in the database when it ran, but it
        cannot cover two cases: a database that had no administrator at the
        time (legacy fixtures seed accounts later), and rows written between
        the migration and the release that teaches the writers to set an owner.
        Both end up here, once per start, as four `UPDATE ... WHERE ... IS
        NULL` -- idempotent, so a database that is already in order pays four
        indexed lookups and writes nothing.

        Nothing else may claim these rows: the administrator is the only owner
        there has ever been, and the site showcase is theirs.
        """

        owner = self.admin_account_id
        if owner is None:
            return
        adopted = 0
        with self.db.lock:
            for table, column in (
                ("post_drafts", "owner_account_id"),
                ("weekly_summaries", "owner_account_id"),
                ("surface_accounts", "owner_account_id"),
                ("generation_usage", "account_id"),
            ):
                cursor = self.db.conn.execute(
                    f"UPDATE {table} SET {column} = ? WHERE {column} IS NULL", (owner,)
                )
                adopted += cursor.rowcount or 0
            # A digest of the administrator is filed under its week, which is
            # what every cover, event and surface publication already points at.
            cursor = self.db.conn.execute(
                "UPDATE weekly_summaries SET digest_id = week_key WHERE digest_id IS NULL"
            )
            adopted += cursor.rowcount or 0
            self.db.conn.commit()
        if adopted:
            logger.info("adopted %d ownerless rows for the administrator", adopted)
        self._enforce_showcase_owner()

    def _seed_moderator_topic_plans(self) -> None:
        """Give every moderator who has no plan of their own the configured one, once.

        A moderator's missing plan is an empty plan (`moderator-empty-topic-plan-v1`,
        decision 14): a new desk builds its own line. The moderators already
        working read the configuration until this release, so they are given
        it as their own plan on the first start, and their days stay what they
        were -- the pilot among them. The administrator gets no row: their
        missing plan still means the configuration.

        A start step rather than a migration: a migration sees the connection
        and not `.env`, and production has topic keywords of its own. The plan
        is validated first, because the configuration's validator is weaker
        than the plan's; a plan nobody can read back must not be written, and
        without the mark the next start, with `.env` fixed, tries again. The
        rows and the mark are one transaction, and the mark is what makes the
        step run once: a moderator registered afterwards starts empty.
        """

        with self.db.lock:
            if self.db.read_runtime_setting(TOPIC_PLAN_SEED_MARKER) is not None:
                return
        try:
            plan = validate_plan_payload(default_plan(self.settings).as_dict())
        except ValueError as exc:
            logger.error(
                "moderators' topic plans not seeded: the configured topics do not make "
                "a valid topic plan (%s); fix DAILY_TOPICS/TOPIC_KEYWORDS and restart",
                exc,
            )
            return
        value = serialize_plan(plan)
        with self.db.lock:
            try:
                cursor = self.db.conn.execute(
                    """
                    INSERT INTO account_settings(account_id, key, value, updated_at, updated_by)
                    SELECT account_id, ?, ?, ?, ?
                    FROM moderator_accounts
                    WHERE role = ?
                      AND NOT EXISTS (
                        SELECT 1 FROM account_settings AS stored
                        WHERE stored.account_id = moderator_accounts.account_id
                          AND stored.key = ?
                      )
                    """,
                    (
                        TOPIC_PLAN_SETTING_KEY,
                        value,
                        utc_now_naive().isoformat(),
                        TOPIC_PLAN_SEED_ACTOR,
                        ROLE_MODERATOR,
                        TOPIC_PLAN_SETTING_KEY,
                    ),
                )
                seeded = max(cursor.rowcount or 0, 0)
                # Commits the rows above together with the mark.
                self.db.write_runtime_setting(
                    TOPIC_PLAN_SEED_MARKER, str(seeded), TOPIC_PLAN_SEED_ACTOR
                )
            except Exception:
                self.db.conn.rollback()
                raise
        # A set read before the rows existed must not outlive them.
        self.editorial_by_owner.invalidate()
        if seeded:
            logger.info("gave %d moderator(s) the configured topics as their own plan", seeded)

    def _enforce_showcase_owner(self) -> None:
        """Take any digest that is not the administrator's off the public site.

        There should be none: publication refuses such material, and a moderator
        cannot reach the route at all. It runs anyway, once per start, because
        the showcase is the one place where a wrong row is visible to readers --
        and a row written by a version that did not know the rule would stay
        there forever otherwise.
        """

        owner = self.admin_account_id
        if owner is None:
            return
        with self.db.lock:
            cursor = self.db.conn.execute(
                """
                UPDATE weekly_summaries
                SET visibility = 'unpublished'
                WHERE visibility = 'public'
                  AND owner_account_id IS NOT NULL
                  AND owner_account_id != ?
                """,
                (owner,),
            )
            self.db.conn.commit()
        if cursor.rowcount:
            logger.warning(
                "took %d digest(s) of another owner off the public site", cursor.rowcount
            )

    def _store_usage(self, record: UsageRecord) -> None:
        with self.db.lock:
            self.db.insert_usage(record)

    def _build_editorial_settings(self, owner_account_id: str | None) -> EditorialSettings:
        """One owner's editorial settings, loaded.

        `None` is the database that has no administrator yet -- legacy fixtures
        -- and reads the process-wide rows, which is where everything lived
        before the owner model. Every real owner reads their own.
        """

        store = (
            AccountSettingsStore(self.db, owner_account_id)
            if owner_account_id
            else RuntimeSettingsStore(self.db)
        )
        editorial = EditorialSettings(
            self.settings,
            self.db,
            self.generator,
            store=store,
            # The administrator's day has always been published automatically;
            # a moderator turns it on when their desk is ready.
            default_daily_schedule=owner_account_id in (None, self.admin_account_id),
            # The same line for the topics: the administrator's missing plan is
            # the configuration, a moderator builds their own
            # (`moderator-empty-topic-plan-v1`, decision 14).
            seed_topics_from_config=owner_account_id in (None, self.admin_account_id),
            # And for the niche of the prompts: the administrator's is AI, the
            # one this service has always written for; a moderator's prompts
            # name the rubric of the day until the brief of their niche may go
            # out, and then the niche (step DS-0.7b, clarification У-5; step
            # DS-1.6, U-12). A niche brief that comes into force or loses it
            # drops this set, so the next generation reads it again.
            edition=(
                AI_EDITION
                if owner_account_id in (None, self.admin_account_id)
                else self.briefs.edition_for(owner_account_id)
            ),
            # Every rubric a save adds or changes passes the dictionaries of the
            # topic policy first; a forbidden one refuses the save (U-4).
            plan_check=lambda plan, previous, actor: self.topic_level.check_plan(
                owner_account_id, plan, previous, actor=actor
            ),
            # And for the top-up of a short day with other AI material: the
            # administrator's niche is AI, nobody else's is assumed to be --
            # the administrator switches it on for an owner who wants it
            # (step DS-0b.2, decision R-D41).
            default_ai_top_up=owner_account_id in (None, self.admin_account_id),
        )
        editorial.load()
        return editorial

    def editorial_for(self, owner_account_id: str | None) -> EditorialSettings:
        """The editorial settings in force for `owner_account_id`'s material."""
        return self.editorial_by_owner.for_owner(owner_account_id)

    def _require_topics(self, owner_account_id: str | None) -> None:
        """Refuse a day for an owner whose plan has no topics, before anything is spent.

        Without it the day's topic falls back to the literal `ai_news`, and a
        moderator's empty desk would pay for a rubric nobody defined. In memory:
        no database write, no network (`moderator-empty-topic-plan-v1`).
        """

        if not self.editorial_for(owner_account_id).plan.topics:
            raise ValueError(EMPTY_PLAN_DETAIL)

    @property
    def editorial(self) -> EditorialSettings:
        """The administrator's set: what the delegates of this facade speak for."""
        return self.editorial_for(None)

    @contextmanager
    def owner_billing(
        self, owner_account_id: str | None, *, payer: str | None = None, budget: bool = True
    ) -> Iterator[str | None]:
        """Bill a block to its payer: their month checked first, their account on every row.

        The core both paid contexts stand on (ADR-D02). `owner_generation` adds
        the owner's settings on the shared generator and is entered under the
        generation lock; `discovery_billing` (`app/discovery/paid.py`) adds the
        guard against both service locks for the clients of `app/discovery/*`.
        This core has neither: it takes no lock but `db.lock` for the budget
        read, and refuses nothing but a spent month -- v1 enters it under
        `generation_lock`, lock first and context second (`generating_for`).

        The payer is `payer`, else the owner of the material, else the
        administrator. The two differ when the platform pays for an owner's
        material: a shadow run, a brief for an existing topic
        (`docs/discovery/stage2/plan.md` §2.6). Yields the payer.
        """

        account = payer or owner_account_id or self.admin_account_id
        if budget:
            ensure_budget(self.budget_state(account))
        with usage_account(account):
            yield account

    @contextmanager
    def owner_generation(self, owner_account_id: str | None, *, budget: bool = True) -> Iterator[None]:
        """Run a generation as `owner_account_id`: their settings, their bill.

        `owner_billing` with the owner as the payer, and the one thing only the
        shared generator needs. The month's ceiling is checked before anything
        is applied, so a refusal costs nothing and leaves no half-written
        material. The owner's provider selection, tuning preset and topic plan
        are pushed into the shared generator, which serves one owner at a time
        under the generation lock. And the spend of every call inside is booked
        to that account, whoever pressed the button.

        `budget=False` is for a method that exists to decide rather than to
        spend (`generating_for`): a moderator whose month is spent must still be
        able to reject a draft.

        Entered by every method that reaches a model; the inventory test in
        `tests/test_owner_settings.py` fails on one that does not. Entered
        inside the generation lock, never before it: a caller still waiting
        for the lock would re-point the generation that holds it
        (`tests/test_surface_lock_contention.py`).
        """

        owner = owner_account_id or self.admin_account_id
        with self.owner_billing(owner, budget=budget):
            self.editorial_for(owner).apply_to(self.generator)
            yield

    @synchronized
    def budget_state(self, owner_account_id: str | None = None) -> BudgetState:
        """This owner's monthly budget as it stands today.

        The exchange rate is the administrator's single setting: a budget is in
        roubles, some providers bill in dollars, and two owners must not be
        measured against different rates (`app/budget.py`).

        Under `db.lock`, whoever asks: the check on the way into a paid call
        runs from HTTP threads, the tick and the discovery job at once, and the
        month's sums, the calls with no price, the limit and the rate are reads
        of the one connection every thread shares
        (`tests/test_owner_billing.py`).
        """

        owner = owner_account_id or self.admin_account_id
        row = self.runtime_settings.row(BUDGET_FX_SETTING_KEY)
        return budget_state(
            self.db,
            owner,
            datetime.now(tz=ZoneInfo(self.settings.timezone)).date(),
            fx_value=str(row["value"]) if row is not None else None,
            fx_updated_at=str(row["updated_at"]) if row is not None else None,
        )

    @property
    def admin_account_id(self) -> str | None:
        """The administrator's account: the owner of everything that has no other owner.

        Resolved once and kept: the role follows `ADMIN_EMAIL` and cannot be
        handed out from the console, so the account does not change while the
        process runs. `None` only on a database that has accounts but no
        administrator among them -- legacy fixtures; the bootstrap seeds one
        into an empty table.
        """
        if self._admin_account_id is None:
            row = find_admin_account(self.db)
            self._admin_account_id = str(row["account_id"]) if row is not None else None
        return self._admin_account_id

    def pipeline_error_for(self, owner_account_id: str | None = None) -> str | None:
        """What went wrong the last time this owner's day was prepared.

        One entry per owner: a moderator whose budget ran out must not see the
        administrator's last failure, and the administrator must not see theirs.

        The scheduler's empty-plan refusal is a state of the owner's settings,
        and only the scheduler writes it, so it is read against them: gone as
        soon as the plan has topics, and gone for a moderator who switched
        automation off -- the scheduler no longer visits them and would never
        clear it (`moderator-empty-topic-plan-v1`). The administrator is on
        every pass whatever their switch says.
        """

        owner = owner_account_id or self.admin_account_id
        error = self._pipeline_errors.get(owner)
        if error == EMPTY_PLAN_DETAIL:
            editorial = self.editorial_for(owner)
            if editorial.plan.topics or (
                owner != self.admin_account_id and not editorial.daily_schedule_enabled
            ):
                return None
        if error is not None and error.startswith(TOPIC_SUSPENDED_DETAIL):
            # The same for a suspended rubric: history as soon as today's
            # rubric of the plan may run -- edited, replaced in the schedule,
            # or allowed by a new policy version (clarification U-4).
            today = datetime.now(tz=ZoneInfo(self.settings.timezone)).date().isoformat()
            if self.topic_level.suspension(owner, self.resolve_topic_for_date(today, owner)) is None:
                return None
        return error

    @property
    def last_pipeline_error(self) -> str | None:
        return self._pipeline_errors.get(self.admin_account_id)

    @last_pipeline_error.setter
    def last_pipeline_error(self, value: str | None) -> None:
        self._pipeline_errors[self.admin_account_id] = value

    # --- Price list upkeep ------------------------------------------------

    def sync_usage_rates_if_due(self, now: datetime | None = None) -> list[usage_rate_sync.RateCheck] | None:
        """The daily price check. Called from the scheduler loop, outside the tick."""

        return usage_rate_sync.check_if_due(self.db, self.settings, now=now, lock=self.db.lock)

    def run_discovery_turn(self) -> dict[str, object]:
        """One turn of the `discovery` job (`app/discovery/job.py`), on its own thread, outside both locks."""

        return self.discovery_job.run_turn()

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

    # --- The moderator's settings: delegated to `EditorialSettings` -------

    @property
    def publish_time(self) -> str:
        return self.editorial.publish_time

    @property
    def ru_percent(self) -> int:
        return self.editorial.ru_percent

    @property
    def ru_ratio(self) -> float:
        return self.editorial.ru_ratio

    @property
    def en_ratio(self) -> float:
        return self.editorial.en_ratio

    def publication_schedule(self) -> dict[str, object]:
        return self.editorial.publication_schedule()

    def update_publish_time(self, value: str, actor: str | None = None) -> dict[str, object]:
        return self.editorial.update_publish_time(value, actor)

    def reset_publish_time(self, actor: str | None = None) -> dict[str, object]:
        return self.editorial.reset_publish_time(actor)

    def language_quota(self) -> dict[str, object]:
        return self.editorial.language_quota()

    def update_language_quota(self, ru_percent: object, actor: str | None = None) -> dict[str, object]:
        return self.editorial.update_language_quota(ru_percent, actor)

    def reset_language_quota(self, actor: str | None = None) -> dict[str, object]:
        return self.editorial.reset_language_quota(actor)

    def provider_settings(self) -> dict[str, object]:
        return self.editorial.provider_settings()

    def update_provider_settings(
        self,
        *,
        content_provider: str | None = None,
        image_provider: str | None = None,
        actor: str | None = None,
    ) -> dict[str, object]:
        return self.editorial.update_provider_settings(
            content_provider=content_provider, image_provider=image_provider, actor=actor
        )

    def generation_profile(self) -> dict[str, object]:
        return self.editorial.generation_profile()

    def update_generation_profile(self, payload: dict[str, object], *, actor: str | None = None) -> dict[str, object]:
        return self.editorial.update_generation_profile(payload, actor=actor)

    def activate_generation_preset(self, preset_id: str, *, actor: str | None = None) -> dict[str, object]:
        return self.editorial.activate_generation_preset(preset_id, actor=actor)

    def reset_generation_profile(self, actor: str | None = None) -> dict[str, object]:
        return self.editorial.reset_generation_profile(actor)

    def topic_plan(self) -> dict[str, object]:
        return self.editorial.topic_plan()

    def update_topic_plan(self, payload: dict[str, object], *, actor: str | None = None) -> dict[str, object]:
        return self.editorial.update_topic_plan(payload, actor=actor)

    def reset_topic_plan(self) -> dict[str, object]:
        return self.editorial.reset_topic_plan()

    def _generation_provenance(self, owner_account_id: str | None = None) -> dict[str, str]:
        """Model ids and preset this generation ran under, as metadata entries.

        Recorded even when the preset is the standard one, because "which model
        wrote this" stopped being answerable from `.env` the moment a moderator
        could change it -- and a retired model id that nobody could see in the
        record is what made this worth writing down.

        Which networks answered is the generator's own trace of the run; which
        preset named the model is the owner's setting, read from their set so
        the record does not depend on who generated last.
        """
        editorial = self.editorial_for(owner_account_id)
        preset = editorial.active_preset()
        text_provider = self.generator.last_content_provider or ""
        image_provider = self.generator.last_image_provider or ""
        return {
            "content_model": (
                editorial.active_model(text_provider) if text_provider else ""
            ),
            "image_model": (
                editorial.active_model(image_provider) if image_provider else ""
            ),
            "generation_preset": preset.name,
            "generation_preset_id": preset.id,
        }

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
        # The bodies are deliberately left alone. This loop used to pass every
        # `post_drafts` and `published_posts` body through `enforce_body_length`
        # with the `.env` range on every start. Every row an older version wrote
        # was normalised by the first start that ran it, so all the loop still
        # did was break promises: a moderator's text `edit_draft` stores as
        # typed was padded or cut on the next deploy, published site text
        # changed with it, and a post written under an owner's own length range
        # would be cut back to the `.env` maximum
        # (`openspec/changes/startup-keeps-material-text-v1`).
        self.db.conn.commit()

    def resolve_source_links_json(self, value: str | None) -> list[SourceLink]:
        return resolve_source_links_json(self.db, value)

    # The four state helpers are module functions of `app.state_machine`; the
    # facade keeps them as methods because the routes and the serializers call
    # them here.
    normalize_state = staticmethod(normalize_state)
    actions_for_state = staticmethod(actions_for_state)
    actions_for_publication = staticmethod(actions_for_publication)
    transition_state = staticmethod(transition_state)

    def cover_history(self, owner_kind: str, owner_id: str) -> list[dict[str, object]]:
        return self.covers.history(owner_kind, owner_id)

    def current_cover_url(self, owner_kind: str, owner_id: str) -> str | None:
        return self.covers.current_url(owner_kind, owner_id)

    # The owner's context opens before the sources are asked, not only before
    # the models: a spent month is refused ahead of any network call (ADR-003
    # §3), on `/ops/ingest` too -- the tick and "generate now" open it earlier.
    @generating_for(owner_is="owner_account_id")
    @usage_scoped("ingest")
    def ingest_from_sources(
        self,
        scheduled_post_date: str | None = None,
        *,
        moderation_deadline_floor: datetime | None = None,
        actor: str | None = None,
        owner_account_id: str | None = None,
        parent_draft_id: str | None = None,
        regenerate_attempts: int = 0,
        extra_metadata: dict[str, str] | None = None,
        fallback_image_url: str | None = None,
    ) -> Draft:
        # First: an empty plan asks no source for anything.
        self._require_topics(owner_account_id)
        topic = self.resolve_topic_for_date(scheduled_post_date, owner_account_id)
        # Nor does a rubric the topic policy suspended: neither the feeds nor
        # GNews hear of it (clarification U-4, I-D4).
        self.topic_level.refuse_if_suspended(owner_account_id, topic)
        gnews_query = self._build_gnews_query_for_topic(topic, owner_account_id)
        report_stage(STAGE_SOURCES)
        # A publisher's refusal (`/bot`) keeps their site out of the day of v1
        # too: a feed on it is not asked, and `ingest_and_prepare` drops what
        # another feed or GNews brings of it (G-S2 P-3).
        feeds = self.editorial_for(owner_account_id).day_feeds
        asked = load_manual_sites(self.db).feeds(feeds)
        if feeds and not asked:
            # Every feed of the day is on a refused site: none is asked, and the
            # offline corpus of `SourceClient.fetch_rss([])` does not stand in.
            rss_items: list[RawNewsItem] = []
            source_warnings: list[str] = []
        else:
            rss_items = self.sources.fetch_rss(asked)
            source_warnings = list(self.sources.fetch_warnings)
        # Gates Q3(a)-(d) and Q6 of the topic policy (step DS-1.4, R-D19): in
        # `log` the query leaves as it always did and the decision is
        # journaled; in `enforce` a blocked one does not leave at all.
        gnews_items, gnews_warnings = self.gnews_guard.fetch(
            owner=owner_account_id or self.admin_account_id or "",
            topic=topic,
            query=gnews_query,
            send=self._send_gnews,
            # `SourceClient.fetch_gnews` asks GNews with a key or with the
            # real provider, and reads its offline corpus otherwise.
            external=bool(self.settings.gnews_api_key) or self.settings.source_provider == "real",
            params={"lang": self.settings.gnews_language, "max": self.settings.gnews_max_items},
        )
        source_warnings.extend(gnews_warnings)
        return self.ingest_and_prepare(
            rss_items + gnews_items,
            scheduled_post_date=scheduled_post_date,
            owner_account_id=owner_account_id,
            topic=topic,
            source_warnings=source_warnings,
            moderation_deadline_floor=moderation_deadline_floor,
            parent_draft_id=parent_draft_id,
            regenerate_attempts=regenerate_attempts,
            extra_metadata=extra_metadata,
            fallback_image_url=fallback_image_url,
        )

    def _send_gnews(self, query: str) -> tuple[list[RawNewsItem], list[str]]:
        """One GNews query, as the day of v1 has always sent it: its items and the client's warnings."""

        items = self.sources.fetch_gnews(self.settings.gnews_api_key, query=query)
        return items, list(self.sources.fetch_warnings)

    @generating
    def ingest_and_prepare(
        self,
        raw_items: list[RawNewsItem],
        scheduled_post_date: str | None = None,
        topic: str | None = None,
        source_warnings: list[str] | None = None,
        *,
        owner_account_id: str | None = None,
        parent_draft_id: str | None = None,
        regenerate_attempts: int = 0,
        moderation_deadline_at: datetime | None = None,
        moderation_deadline_floor: datetime | None = None,
        extra_metadata: dict[str, str] | None = None,
        persist_raw_items: bool = True,
        fallback_image_url: str | None = None,
        fallback_body_en: str | None = None,
        topic_snapshot: TopicSnapshot | None = None,
        preselected: bool = False,
    ) -> Draft:
        """Write one draft from `raw_items` for `owner_account_id`'s desk.

        `topic_snapshot` is the rubric of the draft a regeneration replaces: the
        new version is written under the rubric the old one was written under
        when the owner's plan no longer holds it (`ContentGenerator.pinned_topic`).
        Without it the rubric is the plan's, as for every new day.

        `preselected` says the items are the post's sources already, in their
        order: the issue of an owner's pool of Discovery v2 (step DS-3.6b,
        `app/discovery/desk.py`). They reach the author as they come -- no
        normalisation, no selection of v1 -- and never the shared tables, which
        every regeneration of v1 reads (I-D1); the author and the fact-checker
        quote each source's lead whole (R-D29), and the prompt log, the review
        and the cover's prompt keep at most 300 characters of one source (I-D7).
        """
        from app.ingestion import normalize_items

        if preselected and persist_raw_items:
            raise ValueError("preselected items are a pool's issue and are never stored in the shared tables")
        # Nothing of a site of the manual register -- a publisher's refusal --
        # reaches a draft, from a day's feeds and GNews in any mode or from the
        # stored corpus a regeneration reads; nothing of it is stored either
        # (G-S2 P-3, `app/discovery/policy/manual_sites.py`). An empty register
        # leaves the items as they came.
        kept = load_manual_sites(self.db).items(raw_items)
        if len(kept) != len(raw_items):
            logger.info("v1 day: %d item(s) of the manual register's sites left out", len(raw_items) - len(kept))
        raw_items = kept
        # Whose material this is. The administrator owns everything that has no
        # other owner -- the scheduler's day, an `/ops/ingest` call, a caller
        # that predates the owner model -- and the spend of the run goes on the
        # same account, whoever pressed the button.
        owner = owner_account_id or self.admin_account_id
        # Read once: the quota and the plan of this run are the owner's, and the
        # metadata keeps the quota it was actually built to.
        editorial = self.editorial_for(owner)
        resolved_topic = topic or self.resolve_topic_for_date(scheduled_post_date, owner)
        if topic_snapshot is not None and topic_snapshot.slug != resolved_topic:
            # A snapshot speaks for the rubric it names and for no other.
            topic_snapshot = None
        if preselected:
            normalized = chosen_items(raw_items)
        else:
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
        with (
            self.owner_generation(owner),
            usage_owner(IMAGE_OWNER_DRAFT, draft_id),
            self.generator.pinned_topic(topic_snapshot) as pinned,
            self.generator.source_excerpts(AUTHOR_LEAD_MAX if preselected else None),
        ):
            # The rubric this draft is written under, frozen into it below: the
            # replaced draft's own when it was pinned, otherwise the owner's --
            # read from their settings, not from the shared generator.
            if pinned is not None:
                topic_label_ru = pinned.label("ru")
                topic_label_en = pinned.label("en")
                topic_keywords = list(pinned.keywords)
            else:
                topic_label_ru = editorial.topic_label(resolved_topic)
                topic_label_en = editorial.topic_label(resolved_topic, "en")
                topic_keywords = editorial.topic_keywords(resolved_topic)
            self.generator.drain_prompt_logs()
            if preselected:
                # The pool's issue is the selection (step DS-3.6b): no cut by
                # the topic, no top-up, no quota of v1 -- the run's ranking chose
                # these sources and their order.
                thematic_reason, fallback_reason = "", None
                candidate_pool = selected = normalized
            else:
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
                    ru_ratio=editorial.ru_ratio,
                    minimum=self.settings.topic_selection_min_items,
                )
                if expand_reason:
                    thematic_reason = (
                        f"{thematic_reason}; {expand_reason}" if thematic_reason else expand_reason
                    )
                selected, fallback_reason = select_items_with_ratio(
                    candidate_pool,
                    items_per_post=self.settings.items_per_post,
                    ru_ratio=editorial.ru_ratio,
                )

            rss_count = 0 if preselected else sum(1 for item in raw_items if item.source_name != "gnews")
            gnews_count = sum(1 for item in raw_items if item.source_name == "gnews")
            body, source_links = self.generator.generate_post(selected, topic=resolved_topic)
            editorial_review = self.generator.last_editorial_review
            source_links = self.generator.translate_source_titles(source_links)
            body_en = self.generator.translate_to_en(
                body,
                topic_label=topic_label_ru,
                topic_label_en=topic_label_en,
            )
            translation_error = self.generator.last_translation_error
            translation_inherited = False
            if not body_en and fallback_body_en:
                # A regeneration whose translation failed keeps the parent's English
                # edition rather than losing the language entirely.
                body_en = fallback_body_en
                translation_inherited = True
            image_url = self.covers.persist(
                self.generator.generate_image(body, topic=resolved_topic),
                owner_kind=IMAGE_OWNER_DRAFT,
                owner_id=draft_id,
            )
        image_error = self.generator.last_image_error
        report_stage(STAGE_SAVE)
        prompt_logs = self.generator.drain_prompt_logs()
        sources = [item.summary for item in normalized] if preselected else []
        if preselected:
            # I-D7: the author read up to 1 200 characters of each source; the
            # main database keeps no run longer than 300 of any one of them.
            prompt_logs = clip_source_runs(prompt_logs, sources)
            editorial_review = clip_source_runs(editorial_review, sources)
        image_inherited = False
        if self.settings.image_required and not image_url:
            if fallback_image_url:
                image_url = fallback_image_url
                image_inherited = True
                # The new draft did not commission this cover, but it is the cover
                # it will be published with, so it belongs in its history.
                self.covers.link_inherited(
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
            "topic_label": topic_label_ru,
            "topic_label_en": topic_label_en,
            # The vocabulary joins the names in the snapshot: a renamed topic is
            # a new topic, and a draft that outlives its rubric in the plan is
            # still rewritten by the words it was selected by.
            TOPIC_KEYWORDS_METADATA_KEY: json.dumps(topic_keywords, ensure_ascii=False),
            "topic_selection_reason": thematic_reason or "",
            "quota_fallback_reason": fallback_reason or "",
            # Snapshot, like `topic_label`: the moderator can change the quota later,
            # and the daily brief of this material must keep describing the split it
            # was actually built to -- otherwise a stored fallback reason would be
            # read against a quota that never produced it.
            "quota_ru_percent": str(editorial.ru_percent),
            # The length range this text was written to, frozen like the quota:
            # a review, a regeneration or a translation of this material keeps
            # working to it after the owner changes their range
            # (`post-body-length-range-v1`).
            BODY_LENGTH_METADATA_KEY: body_length_metadata(self.generator.body_length),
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
            # The evidence a later review checks this draft against (`editorial-chain-handoff-v1`).
            SOURCE_DIGEST_METADATA_KEY: json.dumps(self.generator.last_source_digest, ensure_ascii=False),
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
            **self._generation_provenance(owner),
            "translation_provider": self.generator.last_translation_provider or "",
            **editorial_review_metadata(editorial_review),
        }
        if preselected:
            # The cover's prompt is the model's reading of the post, sources and all.
            metadata["image_prompt"] = clip_source_runs(metadata["image_prompt"], sources)
        if self.generator.last_content_error:
            metadata["content_generation_error"] = self.generator.last_content_error
        if self.generator.last_knowledge:
            # The knowledge sheet the author wrote with (`post-knowledge-sheet-v1`):
            # a review of this draft hands its context on again. A switched-off
            # or failed sheet leaves its reason; the offline writer leaves nothing.
            metadata[KNOWLEDGE_METADATA_KEY] = json.dumps(self.generator.last_knowledge, ensure_ascii=False)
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
            owner_account_id=owner,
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

        # The day's material, owner by owner. The administrator's outcome *is*
        # the result, key for key -- the shape every reader of this dict relies
        # on (`tests/test_scheduler_tick.py` compares it whole) -- and a pass
        # that had moderators to prepare says so under `owners`.
        owners = self._scheduled_owners()
        per_owner: dict[str, dict[str, str]] = {}
        # One generation per pass, whoever gets it. A day's draft is minutes of
        # model calls under the generator lock, and the loop runs inside a
        # thread that has to come back: the owners who did not get this pass are
        # prepared by the next one, thirty seconds later. The ceiling this puts
        # on how long a desk waits is recorded in the deployment guide.
        generation_spent = False
        for owner in owners:
            try:
                with self.owner_generation(owner):
                    outcome = self._tick_for_owner(
                        owner,
                        now_local,
                        scheduled_published=bool(result.get("scheduled_published")),
                        allow_generation=not generation_spent,
                    )
            except BudgetExhausted as exc:
                # The month is spent: this owner's day is not prepared, and the
                # pass carries on. Recorded as their pipeline error, so the
                # console says why nothing was generated instead of showing an
                # empty desk.
                logger.warning("scheduler tick skipped an owner: %s", exc)
                self._pipeline_errors[owner] = str(exc)
                outcome = {"action": "budget_exhausted"}
            generation_spent = generation_spent or bool(outcome.pop("generated", False))
            per_owner[str(owner)] = outcome
        result.update(per_owner.get(str(self.admin_account_id), {}))
        if len(owners) > 1:
            # Only when somebody else took part, so a service with one owner
            # answers exactly as it did before the owner model.
            result["owners"] = per_owner
        return result

    def _arm_owner_surfaces(self, draft_id: str, owner: str | None) -> dict[str, str]:
        """Arm this owner's channels for their approved post, once.

        The site is the administrator's showcase, so the release of a
        moderator's day is a delivery to the channels they attached. Only those
        without a decision of their own are armed -- a publication already
        scheduled, sent or retracted is a decision, and the pass does not
        overrule it, which is also what keeps the next pass from sending the post
        a second time.

        Delivery itself is `dispatch_due()` on its own thread; this only sets the
        moment, so a tick never waits on a channel.
        """

        if not self.settings.surfaces_enabled:
            return {"action": "daily_approved", "draft_id": draft_id}
        pending = [
            str(entry["surface_id"])
            for entry in self.surfaces.describe_all(ENTITY_POST, draft_id)
            if str(entry["state"]) == "idle"
        ]
        if not pending:
            return {"action": "daily_surfaces_settled", "draft_id": draft_id}
        try:
            self.surfaces.schedule_many(
                surface_ids=pending, entity_kind=ENTITY_POST, entity_key=draft_id,
                publish_at=None,
            )
        except ValueError as exc:
            logger.warning("arming the surfaces of %s failed: %s", draft_id, exc)
            self._pipeline_errors[owner] = str(exc)
            return {"action": "daily_surfaces_failed", "error": str(exc)}
        return {"action": "daily_surfaces_scheduled", "surfaces": ",".join(pending)}

    def _scheduled_owners(self) -> list[str | None]:
        """Whose material this pass prepares: the administrator, then every
        moderator who asked for it.

        The administrator is always first and always present -- the site's day
        is the service's day, and their outcome is the result of the pass. A
        moderator joins when their account is active and they have turned
        «Автовыпуск по расписанию» on, because a pass that prepares a desk
        spends that owner's money without anybody pressing anything
        (`daily_schedule_enabled`, `owner-editorial-settings-v1`).
        """

        owners: list[str | None] = [self.admin_account_id]
        for row in self.db.list_accounts():
            account_id = str(row["account_id"])
            if account_id == self.admin_account_id:
                continue
            if str(row["role"]) != ROLE_MODERATOR or str(row["status"]) != STATUS_ACTIVE:
                continue
            if self.editorial_for(account_id).daily_schedule_enabled:
                owners.append(account_id)
        return owners

    def _tick_for_owner(
        self,
        owner: str | None,
        now_local: datetime,
        *,
        scheduled_published: bool,
        allow_generation: bool = True,
    ) -> dict[str, str]:
        """The calendar branches for one owner: the day's draft, its publication, the Sunday digest.

        `scheduled_published` says whether the common steps have just sent out a
        manually timed publication, which on a Saturday is the whole news of the
        pass. Every calendar decision here is this owner's: their publication
        time, their draft window, their topic plan, their quota, their digest.

        `allow_generation` is false once another owner has already used this
        pass's one generation. The outcome then says `daily_generation_deferred`
        (or `digest_generation_deferred`) rather than generating, and the next
        pass -- thirty seconds later -- picks it up. An outcome that did generate
        carries `generated`, which the caller pops before the dict is anybody's
        answer.
        """
        today = now_local.date()
        result: dict[str, str] = {"action": "none"}

        editorial = self.editorial_for(owner)
        if editorial.plan.topics and self._pipeline_errors.get(owner) == EMPTY_PLAN_DETAIL:
            # The plan has topics again: the refusal below is history.
            self._pipeline_errors[owner] = None
        publish_time = parse_publish_time(editorial.publish_time)
        generation_time = draft_generation_time(
            editorial.publish_time,
            self.settings.draft_lead_time_hours,
        )
        decision = day_decision(today)
        if decision.should_skip_day:
            # Saturday carries no generation, but a manual Saturday post that the
            # moderator has approved is published at the common PUBLISH_TIME like
            # any other approved post of the day: an approval with no publication
            # behind it is not what "approved" means to the person who pressed it.
            if scheduled_published:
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
            draft_id = self._existing_daily_draft(today.isoformat(), owner)
            if not draft_id:
                if not editorial.plan.topics:
                    # Nothing to write about: said on this owner's desk, the
                    # pass's generation stays free for the next owner, and the
                    # next pass asks the same in-memory question -- no network,
                    # no retry of a generation (`moderator-empty-topic-plan-v1`).
                    self._pipeline_errors[owner] = EMPTY_PLAN_DETAIL
                    result["action"] = "no_topics"
                    return result
                topic = self.resolve_topic_for_date(today.isoformat(), owner)
                suspension = self.topic_level.suspension(owner, topic)
                if suspension is not None:
                    # The day's rubric is one the topic policy suspended: the
                    # same answer as an empty plan -- said on this desk, the
                    # pass's generation left to the next owner, no source asked
                    # (clarification U-4).
                    self._pipeline_errors[owner] = suspended_detail(topic, suspension.primary)
                    result["action"] = "topic_suspended"
                    return result
                if not allow_generation:
                    # Somebody else's day is being generated on this pass.
                    result["action"] = "daily_generation_deferred"
                    return result
                # The seam of Discovery v2 (step DS-3.6b, `app/discovery/desk.py`):
                # an owner whose effective mode is `live` -- or whose stored
                # `live` meets a switched-off v2 -- gets an answer here; for
                # everybody else it is `None` and the day is v1's, as it was.
                try:
                    seam = self.discovery_desk.tick_decision(owner, today.isoformat(), topic, now_local, generation_time)
                except Exception as exc:
                    # One owner's day of v2 that cannot be read stops nobody
                    # else's pass; a code, never a word of the pool (I-D12).
                    logger.exception("scheduler tick: the day of discovery v2 of an owner could not be read")
                    self._pipeline_errors[owner] = f"{today.isoformat()}: discovery day could not be read ({type(exc).__name__})"
                    result["action"] = "daily_generation_failed"
                    result["error"] = type(exc).__name__
                    return result
                if seam is not None and seam.kind == KIND_WAIT:
                    # The day's run is still going: nothing is generated, and
                    # the pass's generation stays free for the next owner.
                    result["action"] = ACTION_WAITING
                    return result
                if seam is not None and seam.kind == KIND_NO_DRAFT:
                    # A thin day, or no pool under the fallback `thin_day`: said
                    # on this owner's desk, and the moderator decides.
                    self._pipeline_errors[owner] = seam.detail(today.isoformat())
                    result["action"] = ACTION_NO_DRAFT
                    result["reason"] = str(seam.reason)
                    return result
                try:
                    if seam is None:
                        draft_id = self._create_daily_draft(
                            today.isoformat(), owner_account_id=owner
                        )
                    else:
                        draft_id = self._create_daily_draft(
                            today.isoformat(),
                            owner_account_id=owner,
                            extra_metadata=seam.fallback_metadata,
                            pooled=seam.pooled if seam.kind == KIND_POOL else None,
                        )
                except Exception as exc:
                    result["action"] = "daily_generation_failed"
                    result["error"] = str(exc)
                    return result
                result["generated"] = "daily"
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
            approved_id = self._approved_daily_draft(today.isoformat(), owner)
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
                if owner != self.admin_account_id:
                    # A moderator has no site: their approved day goes to their
                    # own channels at their publication time, and to nobody
                    # else's (`_arm_owner_surfaces`).
                    result.update(self._arm_owner_surfaces(draft_id, owner))
                elif self._is_post_published_for_date(today.isoformat()):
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
                "SELECT state FROM weekly_summaries WHERE digest_id = ?",
                (self.digest_key(today.isoformat(), owner),),
            ).fetchone()
            if existing_digest is not None:
                result["action"] = f"digest_{existing_digest['state']}"
                result["state"] = existing_digest["state"]
                return result
            if not allow_generation:
                result["action"] = "digest_generation_deferred"
                return result
            week_dates = digest_window_dates(today)
            try:
                digest_body = self.build_weekly_digest(
                    week_key=today.isoformat(),
                    post_dates=[d.isoformat() for d in week_dates],
                    owner_account_id=owner,
                )
            except Exception as exc:
                result["action"] = "digest_generation_failed"
                result["error"] = str(exc)
                return result
            result["generated"] = "digest"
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
        owner_account_id: str | None = None,
        body_length: tuple[int, int] | None = None,
        remember_body_length: bool = False,
    ) -> dict[str, str]:
        """Create the daily draft on moderator demand, without waiting for PUBLISH_TIME.

        An already generated draft is never a blocker: the new version is written next to
        the previous one, becomes the current draft of the day and inherits its cover if
        the image provider fails. The replaced draft moves to `superseded` and stays
        reopenable, so nothing generated earlier is lost.

        `allow_skipped_day=True` is the moderator's explicit decision to also run on a day
        the calendar skips (Saturday). The scheduler still skips that day, so such a post
        is prepared and published manually. Sunday stays reserved for the digest.

        `body_length` is a one-off length range for this run
        (`post-body-length-range-v1`); with `remember_body_length` it is saved as
        the owner's range first, so this run and every later one use it. It is
        checked before anything is spent.
        """
        # The draft lands on the desk of whoever asked for it; a request with no
        # account behind it (the operations token) is the administrator's.
        owner = owner_account_id or self.admin_account_id
        one_off = (
            normalize_body_length(*body_length, origin=BODY_LENGTH_OVERRIDE)
            if body_length is not None
            else None
        )
        # Before the day check too: on a Saturday the console would otherwise
        # ask to confirm an off-schedule post only to be refused for this. And
        # before the budget, the job and the sources: an empty plan costs nothing.
        self._require_topics(owner)
        today = self._resolve_local_now(now).date()
        post_date = today.isoformat()
        decision = day_decision(today)
        manual_day = False
        if not decision.should_publish_daily:
            if not (allow_skipped_day and decision.allows_manual_post):
                raise ValueError(f"daily post is not scheduled for {post_date}")
            manual_day = True
        # A rubric the topic policy suspended is refused here as well, before
        # the budget, the job and the sources (clarification U-4).
        topic = self.resolve_topic_for_date(post_date, owner)
        self.topic_level.refuse_if_suspended(owner, topic)
        previous_draft_id = self._existing_daily_draft(post_date, owner)
        # Discovery v2 (step DS-3.7): an owner in `live` gets the day's newest
        # pool -- the top-up before this lock wrote one when there was none
        # (`prepare_day_generation`) -- or a refusal with the reason, before
        # anything is spent; `None` is the day of v1, as it always was.
        live = self.discovery_desk.manual_decision(owner, post_date, topic)
        metadata = {"manual_day_post": "true"} if manual_day else {}
        if live is not None and live.fallback_metadata:
            metadata.update(live.fallback_metadata)
        # The pool only when there is one: the day of v1 is asked for exactly as it always was.
        pooled = {"pooled": live.pooled} if live is not None and live.kind == KIND_POOL else {}
        if one_off is not None and remember_body_length:
            # Saved before the run: `owner_generation` then applies it like any
            # owner setting, and the scope below has nothing left to hold.
            self.editorial_for(owner).update_body_length(one_off.min_chars, one_off.max_chars, actor=actor)
            one_off = None
        # The scope is entered once around the whole job: the nested
        # `owner_generation` inside `_create_daily_draft` re-applies the owner's
        # settings, which a one-off range must survive.
        with self.owner_generation(owner), self.generator.body_length_scope(one_off), job_progress(
            self.jobs, "generate", post_date, STAGES_GENERATE,
            provider=self.generator.resolve_content_provider(),
            rounds=self.settings.editorial_review_max_rounds,
        ):
            draft_id = self._create_daily_draft(
                post_date,
                owner_account_id=owner,
                parent_draft_id=previous_draft_id,
                extra_metadata=metadata or None,
                **pooled,
            )
            set_result(draft_id=draft_id)
        return {
            "draft_id": draft_id,
            "state": self._draft_state(draft_id),
            "post_date": post_date,
            "previous_draft_id": previous_draft_id or "",
            "manual_day_post": "true" if manual_day else "",
        }

    def prepare_day_generation(
        self, *, owner_account_id: str | None = None, allow_skipped_day: bool = False, now: datetime | None = None
    ) -> str | None:
        """Before «Собрать черновик дня» takes the generation's lock: a day of `live` without a pool is topped up (R-D13).

        Not `@generating`: the synchronous search of Discovery v2 goes on the
        request's thread with neither service lock held (I-D2; ADR-D01 item 8),
        and `generate_daily_draft_now` then writes the draft from the pool it
        left (`app/discovery/desk.py`). Nothing for an owner in another mode,
        nor where the generation is refused anyway -- an empty plan, a day
        without a post, a suspended rubric: that refusal stays the
        generation's. What it did, as a code; the money's or the day's limits'
        refusal is the request's.
        """

        owner = owner_account_id or self.admin_account_id
        if owner is None or not self.editorial_for(owner).plan.topics:
            return None
        today = self._resolve_local_now(now).date()
        decision = day_decision(today)
        if not decision.should_publish_daily and not (allow_skipped_day and decision.allows_manual_post):
            return None
        post_date = today.isoformat()
        topic = self.resolve_topic_for_date(post_date, owner)
        if self.topic_level.suspension(owner, topic) is not None:
            return None
        try:
            return self.discovery_desk.top_up_before_generation(owner, post_date, topic)
        except ValueError:
            # The money, the day's limits, a click a moment before: the request's answer.
            raise
        except Exception:
            # A defect of the quick search costs the day nothing more: the run it
            # claimed failed, and the generation goes by what the day has.
            logger.exception("generate now: the quick search of discovery v2 failed")
            return "top_up_failed"

    @generating
    @usage_scoped("build_anyway")
    def build_day_anyway(
        self, run_id: str, *, owner_account_id: str | None = None, actor: str | None = None
    ) -> dict[str, str]:
        """«Собрать всё равно» (step DS-3.7, `12` Д3): the day's draft from a thin pool's issue, as it is.

        Only in the owner's effective `live` and from their own run's pool;
        one a day (R-D21); a new version of the day beside any draft it has,
        as «Собрать черновик дня» writes one. The unit of the day goes back
        when the month refuses the generation before it starts.
        """

        owner = owner_account_id or self.admin_account_id
        if owner is None:
            raise ValueError("owner not found")
        pooled = self.discovery_desk.anyway_pool(owner, run_id)
        post_date = pooled.run.post_date
        previous_draft_id = self._existing_daily_draft(post_date, owner)
        reservation = self.discovery_desk.reserve(owner, KIND_BUILD_ANYWAY)
        try:
            with self.owner_generation(owner), job_progress(
                self.jobs, "generate", post_date, STAGES_GENERATE,
                provider=self.generator.resolve_content_provider(),
                rounds=self.settings.editorial_review_max_rounds,
            ):
                draft_id = self._create_daily_draft(
                    post_date,
                    owner_account_id=owner,
                    parent_draft_id=previous_draft_id,
                    extra_metadata={META_BUILT_ANYWAY: "true"},
                    pooled=pooled,
                )
                set_result(draft_id=draft_id)
        except BudgetExhausted:
            self.discovery_desk.release(reservation)
            raise
        return {
            "draft_id": draft_id,
            "state": self._draft_state(draft_id),
            "post_date": post_date,
            "previous_draft_id": previous_draft_id or "",
        }

    def search_day_again(self, run_id: str, *, owner_account_id: str | None = None) -> DayRun:
        """«Искать заново» (step DS-3.7, M5): a later attempt of the day's run, worked by the `discovery` job.

        No generation and no network here: the attempt is claimed -- the
        owner's month checked, a unit of their day taken -- and the job sends
        its search; the tick waits for its pool (step DS-3.6b).
        """

        owner = owner_account_id or self.admin_account_id
        if owner is None:
            raise ValueError("owner not found")
        return self.discovery_desk.search_again(owner, run_id)

    # --- The draft desk: delegated to `DraftDesk` -----------------------------

    def _ensure_draft_image(self, draft_id: str) -> str:
        return self.drafts.ensure_image(draft_id)

    def _ensure_draft_translation(self, draft_id: str) -> str:
        return self.drafts.ensure_translation(draft_id)

    def regenerate_draft_image(
        self,
        draft_id: str,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
    ) -> dict[str, str]:
        return self.drafts.regenerate_draft_image(draft_id, request_id, actor, comment_text)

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
        return self.drafts.edit_draft(draft_id, request_id, actor, body_ru=body_ru, body_en=body_en, text_guidance=text_guidance, image_guidance=image_guidance, image_prompt=image_prompt, run_review=run_review, rounds=rounds, regenerate_image=regenerate_image, comment_text=comment_text)

    def review_draft_again(
        self,
        draft_id: str,
        request_id: str,
        actor: str,
        rounds: int,
        comment_text: str | None = None,
    ) -> dict[str, object]:
        # A draft of a pool of Discovery v2 is reviewed against its sources'
        # leads again while their texts are kept (step DS-3.7) -- read here,
        # with no lock held: the desk holds `db.lock` through its review.
        leads = self.discovery_desk.leads_of_draft(draft_id)
        if leads is None:
            return self.drafts.review_draft_again(draft_id, request_id, actor, rounds, comment_text)
        return self.drafts.review_draft_again(draft_id, request_id, actor, rounds, comment_text, source_leads=leads)

    def regenerate_draft_translation(
        self,
        draft_id: str,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
    ) -> dict[str, str]:
        return self.drafts.regenerate_draft_translation(draft_id, request_id, actor, comment_text)

    def moderation_deadline_action(self, draft_id: str) -> str:
        return self.drafts.moderation_deadline_action(draft_id)

    def due_moderation_reminders(self, now: datetime | None = None) -> list[tuple[str, int]]:
        return self.drafts.due_moderation_reminders(now)

    def moderate(
        self,
        draft_id: str,
        request_id: str,
        action: str,
        actor: str,
        comment_text: str | None = None,
    ) -> str:
        state = self.drafts.moderate(draft_id, request_id, action, actor, comment_text)
        # Outside the desk's locks: the search file's lock is never taken under `db.lock`.
        self.discovery_desk.decided(draft_id, action)
        return state

    def moderate_with_result(
        self,
        draft_id: str,
        request_id: str,
        action: str,
        actor: str,
        comment_text: str | None = None,
    ) -> dict[str, str | None]:
        result = self.drafts.moderate_with_result(draft_id, request_id, action, actor, comment_text)
        # A decision on a draft of a pool keeps its texts 72 hours more (R-D7, step DS-3.6b).
        self.discovery_desk.decided(draft_id, action)
        return result

    def regenerate_without_marked(
        self,
        draft_id: str,
        *,
        owner_account_id: str,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
    ) -> dict[str, str | None]:
        """«Перегенерировать без отмеченных» (step DS-4.2, FB-09): a regeneration of the owner's draft of a pool.

        The same regeneration as «Перегенерировать» -- a new version from the
        same pool, no new search (COST-02) -- with the addresses the owner marked
        «не по теме» on the issue, and those of a site excluded since, left out
        (`FeedbackDesk.regeneration_without`). Refused before anything is spent:
        another owner's draft (404), a draft of v1, an owner out of `live`, the
        pool gone, nothing of the draft marked.
        """

        without = self.discovery_feedback.regeneration_without(owner_account_id, draft_id)
        return self.drafts.moderate_with_result(
            draft_id, request_id, "regenerate", actor, comment_text, pool_without=without
        )

    def select_draft_cover(
        self,
        draft_id: str,
        image_id: int,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
    ) -> dict[str, str]:
        return self.drafts.select_draft_cover(draft_id, image_id, request_id, actor, comment_text)

    # --- Publication to the site: delegated to `SitePublisher` -------------

    def scheduled_publication_result(self, draft_id: str) -> dict[str, str]:
        return self.publisher.scheduled_publication_result(draft_id)

    def schedule_publication(
        self,
        draft_id: str,
        publish_at: str,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, str]:
        return self.publisher.schedule_publication(draft_id, publish_at, request_id, actor, comment_text, now)

    def cancel_scheduled_publication(
        self,
        draft_id: str,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
    ) -> dict[str, str]:
        return self.publisher.cancel_scheduled_publication(draft_id, request_id, actor, comment_text)

    def due_scheduled_publications(self, now: datetime | None = None) -> list[str]:
        return self.publisher.due_scheduled_publications(now)

    def publish_due_scheduled(self, now: datetime | None = None) -> list[dict[str, str]]:
        return self.publisher.publish_due_scheduled(now)

    def publish_if_approved(
        self, draft_id: str, post_date: str, *, actor: str | None = None
    ) -> str:
        return self.publisher.publish_if_approved(draft_id, post_date, actor=actor)

    def unpublish(self, draft_id: str, request_id: str, actor: str) -> str:
        return self.publisher.unpublish(draft_id, request_id, actor)

    def hide(self, draft_id: str, request_id: str, actor: str) -> str:
        return self.publisher.hide(draft_id, request_id, actor)

    def restore(self, draft_id: str, request_id: str, actor: str) -> str:
        return self.publisher.restore(draft_id, request_id, actor)

    # --- The Sunday digest: delegated to `DigestDesk` -----------------------

    def _refresh_digest_for_date(self, post_date: str) -> None:
        self.digests.refresh_for_date(post_date)

    def refresh_digest_for_date(self, post_date: str) -> None:
        """Rebuild the week's digest after a site action, budget permitting.

        A rebuild is a generation and obeys the ceiling, but it must not fail the
        publication that triggered it -- the post is already on the site by then.
        So a spent month is recorded as this owner's pipeline error and the action
        returns, exactly as a missing cover is reported rather than raised.
        """

        try:
            self.digests.refresh_for_date(post_date)
        except BudgetExhausted as exc:
            logger.warning("digest refresh skipped: %s", exc)
            self._pipeline_errors[self.admin_account_id] = str(exc)

    def build_weekly_digest(
        self,
        week_key: str,
        post_dates: list[str],
        *,
        force_image: bool = False,
        require_image: bool | None = None,
        owner_account_id: str | None = None,
    ) -> str:
        return self.digests.build_weekly_digest(week_key, post_dates, force_image=force_image, require_image=require_image, owner_account_id=owner_account_id)

    def digest_source_dates(self, week_key: str, owner_account_id: str | None = None) -> list[str]:
        """The days this owner's digest of that week is built from."""
        return self.digests.source_dates(week_key, owner_account_id)

    def digest_key(self, week_key: str, owner_account_id: str | None = None) -> str:
        """The key this owner's digest of that week is filed under."""
        return self.digests.digest_key(week_key, owner_account_id)

    def moderate_weekly_digest(
        self,
        week_key: str,
        request_id: str,
        action: str,
        actor: str,
        comment_text: str | None = None,
        owner_account_id: str | None = None,
    ) -> dict[str, str]:
        return self.digests.moderate_weekly_digest(week_key, request_id, action, actor, comment_text, owner_account_id)

    def publish_weekly_digest(
        self,
        week_key: str,
        request_id: str,
        actor: str,
        owner_account_id: str | None = None,
    ) -> dict[str, str]:
        return self.digests.publish_weekly_digest(week_key, request_id, actor, owner_account_id)

    def unpublish_weekly_digest(
        self,
        week_key: str,
        request_id: str,
        actor: str,
        owner_account_id: str | None = None,
    ) -> dict[str, str]:
        return self.digests.unpublish_weekly_digest(week_key, request_id, actor, owner_account_id)

    def hide_weekly_digest(
        self,
        week_key: str,
        request_id: str,
        actor: str,
        owner_account_id: str | None = None,
    ) -> dict[str, str]:
        return self.digests.hide_weekly_digest(week_key, request_id, actor, owner_account_id)

    def restore_weekly_digest(
        self,
        week_key: str,
        request_id: str,
        actor: str,
        owner_account_id: str | None = None,
    ) -> dict[str, str]:
        return self.digests.restore_weekly_digest(week_key, request_id, actor, owner_account_id)

    def regenerate_weekly_digest(
        self,
        week_key: str,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
        owner_account_id: str | None = None,
    ) -> dict[str, str]:
        return self.digests.regenerate_weekly_digest(week_key, request_id, actor, comment_text, owner_account_id)

    def regenerate_weekly_digest_image(
        self,
        week_key: str,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
        owner_account_id: str | None = None,
    ) -> dict[str, str]:
        return self.digests.regenerate_weekly_digest_image(week_key, request_id, actor, comment_text, owner_account_id)

    def regenerate_weekly_digest_translation(
        self,
        week_key: str,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
        owner_account_id: str | None = None,
    ) -> dict[str, str]:
        return self.digests.regenerate_weekly_digest_translation(week_key, request_id, actor, comment_text, owner_account_id)

    def review_weekly_digest_again(
        self,
        week_key: str,
        request_id: str,
        actor: str,
        rounds: int,
        comment_text: str | None = None,
        owner_account_id: str | None = None,
    ) -> dict[str, str]:
        return self.digests.review_weekly_digest_again(week_key, request_id, actor, rounds, comment_text, owner_account_id)

    def edit_weekly_digest(
        self,
        week_key: str,
        request_id: str,
        actor: str,
        *,
        owner_account_id: str | None = None,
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
        return self.digests.edit_weekly_digest(week_key, request_id, actor, owner_account_id=owner_account_id, body_ru=body_ru, body_en=body_en, text_guidance=text_guidance, image_guidance=image_guidance, image_prompt=image_prompt, run_review=run_review, rounds=rounds, regenerate_image=regenerate_image, comment_text=comment_text)

    def select_digest_cover(
        self,
        week_key: str,
        image_id: int,
        request_id: str,
        actor: str,
        comment_text: str | None = None,
        owner_account_id: str | None = None,
    ) -> dict[str, str]:
        return self.digests.select_digest_cover(week_key, image_id, request_id, actor, comment_text, owner_account_id)

    # --- Draft rows: delegated to `DraftStore` ------------------------------

    def _save_draft(self, draft: Draft) -> None:
        self.draft_store.save(draft)

    def _set_state(
        self,
        draft_id: str,
        state: DraftState,
        skip_reason: str | None = None,
        *,
        refresh_deadline: bool = False,
        update_skip_reason: bool = False,
    ) -> None:
        self.draft_store.set_state(
            draft_id, state, skip_reason, refresh_deadline=refresh_deadline, update_skip_reason=update_skip_reason
        )

    def _draft_state(self, draft_id: str) -> str:
        return self.draft_store.state(draft_id)

    def _supersede_draft(self, draft_id: str) -> str:
        return self.draft_store.supersede(draft_id)

    def _existing_daily_draft(self, post_date: str, owner_account_id: str | None = None) -> str | None:
        return self.draft_store.existing_daily(post_date, owner_account_id)

    def _approved_daily_draft(self, post_date: str, owner_account_id: str | None = None) -> str | None:
        return self.draft_store.approved_daily(post_date, owner_account_id)

    def _is_post_published_for_date(self, post_date: str) -> bool:
        return self.draft_store.is_post_published_for_date(post_date)

    def _draft_cover_url(self, draft_id: str) -> str | None:
        return self.draft_store.cover_url(draft_id)

    def _draft_translation(self, draft_id: str) -> str | None:
        return self.draft_store.translation(draft_id)

    def _scheduled_publish_at(self, draft_id: str) -> datetime | None:
        return self.draft_store.scheduled_publish_at(draft_id)

    def _publication_post_date(self, row: object, fallback: date) -> str:
        return self.draft_store.publication_post_date(row, fallback)

    def _resolve_local_now(self, now: datetime | None) -> datetime:
        if now is None:
            return datetime.now(tz=ZoneInfo(self.settings.timezone))
        if now.tzinfo is None:
            return now.replace(tzinfo=ZoneInfo(self.settings.timezone))
        return now.astimezone(ZoneInfo(self.settings.timezone))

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
        # The site's day is the administrator's day: a moderator's approved
        # draft of the same date is not a candidate for the showcase.
        draft_id = self._approved_daily_draft(post_date, self.admin_account_id)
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

    def _daily_moderation_deadline_floor(
        self,
        post_date: str,
        owner_account_id: str | None = None,
    ) -> datetime:
        """Publish moment of the day, as naive UTC, used as the SLA floor for early drafts.

        The moment is the owner's: a draft prepared ahead of *their* publication
        time must stay reviewable until *they* publish.
        """
        publish_moment = publish_moment_for_date(
            date.fromisoformat(post_date),
            self.editorial_for(owner_account_id).publish_time,
            self.settings.timezone,
        )
        return publish_moment.astimezone(UTC).replace(tzinfo=None)

    @usage_scoped("scheduled")
    def _create_daily_draft(
        self,
        post_date: str,
        *,
        owner_account_id: str | None = None,
        parent_draft_id: str | None = None,
        extra_metadata: dict[str, str] | None = None,
        pooled: PooledDay | None = None,
    ) -> str:
        """Generate the daily draft from live sources, optionally replacing a previous version.

        `pooled` -- the owner's pool of Discovery v2 for the day: its issue is
        the draft's sources instead of v1's feeds and GNews (step DS-3.6b).
        """
        # The failure and its clearing belong to the desk whose day this is:
        # `last_pipeline_error` is the administrator's slot, and writing through
        # it put a moderator's failure on the administrator's release card and
        # let a moderator's good day wipe the administrator's own failure.
        owner = owner_account_id or self.admin_account_id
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
            if pooled is None:
                draft = self.ingest_from_sources(
                    scheduled_post_date=post_date,
                    moderation_deadline_floor=self._daily_moderation_deadline_floor(
                        post_date, owner_account_id
                    ),
                    owner_account_id=owner_account_id,
                    parent_draft_id=parent_draft_id,
                    regenerate_attempts=attempts,
                    extra_metadata=metadata or None,
                    fallback_image_url=fallback_image_url,
                )
            else:
                draft = self.discovery_desk.write_draft(
                    pooled,
                    scheduled_post_date=post_date,
                    owner_account_id=owner_account_id,
                    moderation_deadline_floor=self._daily_moderation_deadline_floor(post_date, owner_account_id),
                    parent_draft_id=parent_draft_id,
                    regenerate_attempts=attempts,
                    extra_metadata=metadata or None,
                    fallback_image_url=fallback_image_url,
                )
        except Exception as exc:
            self._pipeline_errors[owner] = f"{post_date}: {exc}"
            raise
        self._pipeline_errors[owner] = None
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

    def _ensure_daily_draft(self, post_date: str, owner_account_id: str | None = None) -> str:
        existing = self._existing_daily_draft(post_date, owner_account_id)
        if existing:
            return existing
        return self._create_daily_draft(post_date, owner_account_id=owner_account_id)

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

    def resolve_topic_for_date(
        self,
        scheduled_post_date: str | None = None,
        owner_account_id: str | None = None,
    ) -> str:
        """Topic `owner_account_id`'s plan assigns to a date, in the service timezone.

        Saturday is clamped onto Friday's topic by `TopicPlan.topic_for_weekday()`,
        which is the same positional rule the `.env` mapping applied; Sunday never
        reaches here because it builds a digest. The plan is the owner's: two
        desks run different rubrics on the same weekday.
        """
        if scheduled_post_date:
            target_date = date.fromisoformat(scheduled_post_date)
        else:
            target_date = datetime.now(tz=ZoneInfo(self.settings.timezone)).date()
        plan = self.editorial_for(owner_account_id).plan
        topic = plan.topic_for_weekday(target_date.weekday())
        return topic or "ai_news"

    def _build_gnews_query_for_topic(self, topic: str, owner_account_id: str | None = None) -> str:
        # The owner's vocabulary, read from their settings rather than from the
        # shared generator, whose catalogue is only the owner's inside their
        # generation context.
        topic_keywords = self.editorial_for(owner_account_id).topic_keywords(topic)
        if topic_keywords:
            # Without the forms mark: it is the selection's syntax, not GNews's.
            return " OR ".join(query_keyword(word) for word in topic_keywords)
        return self.settings.gnews_query
