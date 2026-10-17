"""Publication to surfaces other than this website.

Three rules shape everything here, and each of them exists because of something
this service already learned:

**Network never runs under `db.lock`.** `publish_if_approved` was split for this
reason and `tests/test_lock_contention.py` pins the result; a surface dispatch
sends more outbound requests than a publication ever did, so it follows the same
claim / call / record shape -- take the lock to claim, drop it to talk to
Telegram or MAX, take it again to write down what happened.

**An interrupted dispatch is never retried on its own.** Telegram and MAX have
no idempotency key. A row stuck in `claimed` means the process died somewhere
  around the send, and nothing on our side can tell "never sent" from "sent, and
  the reply was lost". Retrying resolves that ambiguity by guessing, and half the
  guesses put a second copy of a post in a public channel. So it stops and asks a
  human, who can look at the channel in two seconds.

**The website is not one of these surfaces.** Its publication is
`published_posts.visibility`, written by the path that has always written it.
`site_entry()` renders it in the same shape as a real surface so the console has
one uniform list, but nothing here writes it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import threading
import uuid
from collections import OrderedDict, deque
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from app.ai_disclosure import ai_disclosure_ru
from app.calendar_logic import week_key_for_date
from app.config import Settings
from app.content_generation import LLM_TEXT_PROVIDERS
from app.db import Database, synchronized
from app.discovery.policy import mention_check
from app.discovery.policy.post_level import (
    DISPATCH_MARK_MISSING,
    DISPATCH_MENTION_PENDING,
    DISPATCH_SOURCE_EXCLUDED,
    PostLevel,
)
from app.job_progress import STAGES_SURFACE_ADAPT, JobRegistry, job_progress
from app.material import (
    EDITORIAL_REVIEW_METADATA_KEYS,
    ENTITY_DIGEST,
    ENTITY_POST,
    editorial_review_metadata,
    load_material,
    merge_prompt_logs,
    parse_editorial_review,
    row_metadata,
)
from app.policy_marks import RegisterFootnotes, material_marks, material_texts
from app.security_audit import (
    EVENT_SURFACE_CHECKED,
    EVENT_SURFACE_DELETED,
    EVENT_SURFACE_FAILED,
    EVENT_SURFACE_PUBLISHED,
    EVENT_SURFACE_RETRACTED,
    EVENT_SURFACE_SAVED,
    OUTCOME_FAILURE,
    OUTCOME_SUCCESS,
    record_event,
)
from app.surface_secrets import (
    SurfaceSecretError,
    key_problem,
    seal,
    secret_hint,
    unseal,
)
from app.surfaces import build_publisher, spec_for
from app.surfaces.base import (
    MAX_SPEC,
    SURFACE_KINDS,
    TELEGRAM_SPEC,
    CredentialCheck,
    PublicationReceipt,
    SurfaceError,
    SurfacePayload,
    TransientSurfaceError,
)
from app.time_utils import format_local_datetime, utc_now_naive
from app.usage_tracking import usage_owned, usage_scope, usage_scoped

logger = logging.getLogger(__name__)


def _surface_owner(arguments: dict[str, Any]) -> str:
    return f"{arguments.get('surface_id')}:{arguments.get('entity_kind')}:{arguments.get('entity_key')}"


# Messengers send a reader to the SPA archive. Dzen needs a resolvable
# `/news/{slug}` page of its own, so it does not share this set.
MESSENGER_KINDS = frozenset({TELEGRAM_SPEC.kind, MAX_SPEC.kind})

# What a messenger post says over the link when the material is not on the site:
# the reader is going to a page of this material -- its channel's showcase, or
# its own `/news` page -- not to the brand's archive, and the label must not
# promise the second (`SurfacePayload.link_label`). Both targets read the same:
# the label names what the reader gets, the full text (decision 15,
# channel-showcase-v1 design D6).
READ_IN_FULL_LABEL = "Читать полностью"

# The editorial gate, as the owner set it (2026-09-18): a material may reach a
# channel once the desk has approved it, or once it is already on the site.
# Checked where a publication is armed *and* again at the moment of sending --
# a schedule set while approved must not fire after the material was reopened.
PUBLISHABLE_STATES = frozenset({"approved", "published"})

STATE_IDLE = "idle"
STATE_SCHEDULED = "scheduled"
STATE_CLAIMED = "claimed"
STATE_PUBLISHED = "published"
STATE_FAILED = "failed"
STATE_RETRACTED = "retracted"


ADAPTATION_PENDING = "pending"
ADAPTATION_RUNNING = "running"
ADAPTATION_DONE = "done"
ADAPTATION_FAILED = "failed"

# How the automatic adaptation is named in the spend ledger: the same text
# LLM calls as a moderator's "adapt", started by the run that wrote the post.
TRIGGER_AUTO_ADAPT = "surface_auto_adapt"


@dataclass(slots=True)
class AdaptationJob:
    """One material being adapted for every surface that has a version of its own.

    Lives in memory only. A restart in the middle of a job leaves the
    remaining surfaces on the inherited text, exactly as they were before the
    job started, and the console's "Adapt" button covers that case; a job
    table would outlive the process only to answer "did it finish?" for work
    that is cheap to see in `surface_content` anyway.
    """

    entity_kind: str
    entity_key: str
    actor: str
    surface_ids: list[str]
    labels: dict[str, str]
    # Whose material is being adapted: the worker enters their context, so the
    # model call runs under their preset and the spend lands on their account.
    owner_account_id: str | None = None
    status: str = ADAPTATION_PENDING
    done: int = 0
    current_surface_id: str = ""
    errors: dict[str, str] = field(default_factory=dict)
    requested_at: str = field(default_factory=lambda: utc_now_naive().isoformat())
    started_at: str = ""
    finished_at: str = ""

    @property
    def total(self) -> int:
        return len(self.surface_ids)

    @property
    def active(self) -> bool:
        return self.status in (ADAPTATION_PENDING, ADAPTATION_RUNNING)

    def as_dict(self) -> dict[str, Any]:
        return {
            "entity_kind": self.entity_kind,
            "entity_key": self.entity_key,
            "status": self.status,
            "total": self.total,
            "done": self.done,
            "current_surface_id": self.current_surface_id,
            "current_surface": self.labels.get(self.current_surface_id, ""),
            "surfaces": [
                {
                    "surface_id": surface_id,
                    "label": self.labels.get(surface_id, surface_id),
                    "error": self.errors.get(surface_id, ""),
                }
                for surface_id in self.surface_ids
            ],
            "errors": dict(self.errors),
            "requested_at": self.requested_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


def _canonical_fingerprint(entity: Any) -> str:
    """Hash of the site text a surface version was made from.

    Stored on the version when it is written and compared on every read: an
    adaptation made from a draft that was corrected on the site afterwards is
    stale, and the console must say so before the stale text goes to a channel.
    """

    if entity is None:
        return ""
    body = str(entity["body_ru"] or "")
    return hashlib.sha256(body.encode("utf-8")).hexdigest() if body else ""


def _version_is_stale(override: Any, entity: Any) -> bool:
    if override is None or not override["body_override"] or entity is None:
        return False
    recorded = str(row_metadata(override).get("canonical_sha256") or "")
    if not recorded:
        # Versions written before fingerprints existed: nothing to compare,
        # and claiming "stale" for every old version would be noise.
        return False
    return recorded != _canonical_fingerprint(entity)


# What a moderator may do to a surface publication in each state. Mirrors the
# shape of `app/state_machine.py` for drafts: the console asks rather than
# deciding for itself, so one table answers both sides.
# "publish" on a published row is a republication: the message already in the
# channel is taken down and the current version goes out in its place (see
# `dispatch_one`); "schedule" is the same replacement at a later moment, which
# is what "запланировать везде" asks of a surface that already went out.
# Adapting and editing never stop being available -- a moderator who spots a
# mistake after the post went out fixes the version and republishes, in any
# state but the seconds a dispatch is in flight.
SURFACE_ACTIONS: dict[str, tuple[str, ...]] = {
    STATE_IDLE: ("publish", "schedule", "adapt", "edit"),
    STATE_SCHEDULED: ("unschedule", "publish", "adapt", "edit"),
    STATE_CLAIMED: (),
    STATE_PUBLISHED: ("publish", "schedule", "retract", "adapt", "edit"),
    # No "retry" here: a failed dispatch is retried by the scheduler while
    # `next_attempt_at` is set, or re-armed by "publish"/"schedule". A separate
    # action existed in this table only -- no route, no button, no test.
    STATE_FAILED: ("publish", "schedule", "adapt", "edit"),
    STATE_RETRACTED: ("publish", "schedule", "adapt", "edit"),
}


def publication_slug(post_date: str, key: str) -> str:
    """The stable, readable last segment of a publication's public address.

    Dzen keys an article by its URL and refuses to treat two URLs as one
    material, so this has to stay the same for the life of a publication. It is
    built from the calendar date and a prefix of the draft id: the date makes it
    legible, the id makes it unique on a day that carries a replacement.
    """

    return f"{post_date}-{key[:8]}" if post_date else key[:8]


def archive_week_key(post_date: str) -> str:
    """Sunday ISO date of the week that contains `post_date`, or empty if it is not a day."""

    if not post_date:
        return ""
    try:
        return week_key_for_date(date.fromisoformat(post_date)).isoformat()
    except ValueError:
        return ""


def reader_archive_url(
    origin: str, *, week_key: str = "", fragment: str = ""
) -> str:
    """The shareable SPA address of a card on the public weekly archive.

    The static REG.RU document only routes `/` and `/en/`. Query `week` plus a
    `#post-{id}` / `#digest` hash is the same URL the «Поделиться» button copies.
    A Dzen slug (`/news/{date}-{draft_id[:8]}`) is not a page on that site.
    """

    base = (origin or "").rstrip("/")
    if not base:
        return ""
    if not week_key:
        return f"{base}/"
    url = f"{base}/?week={week_key}"
    return f"{url}#{fragment}" if fragment else url


def _no_owner_context(owner_account_id: str | None, *, budget: bool = True):  # pragma: no cover - replaced by the facade
    """The context this service uses when nobody wired one: no owner, no change."""

    del owner_account_id, budget
    return nullcontext()


def _no_showcase_link(row: Any, anchor: str, *, create: bool = False) -> str:  # pragma: no cover - replaced by the facade
    """The channel showcase this service links to when nobody wired one: none."""

    del row, anchor, create
    return ""


def _no_post_level() -> PostLevel | None:  # pragma: no cover - replaced by the facade
    """Level P when nobody wired it: the hand list's footnotes alone, no source excluded."""

    return None


def copy_texts(body: str, source_links: list[dict[str, str]], *, title: str, messenger: bool) -> list[str | None]:
    """What a copy on a surface shows of its material: a messenger its own text, Dzen its headline, text and sources."""

    if messenger:
        return [body]
    texts, _urls = material_texts(body, source_links, title=title)
    return texts


def copy_marks(
    body: str,
    source_links: list[dict[str, str]],
    *,
    title: str,
    messenger: bool,
    register: RegisterFootnotes | None,
) -> tuple[str, ...]:
    """The footnotes a copy on a surface must carry, by what the copy shows (`app/policy_marks.py`).

    A messenger shows its own text -- the sources stay behind the reading
    link; Dzen shows its headline, its text and its sources. `register` adds
    the entries of the registers in force to the hand list -- for one
    material, with the administrator's decisions on its doubtful matches
    (step DS-4.4b, `mention_check.copy_marking`). One function for building a
    payload and for checking it before a channel, so the two read the same
    texts.
    """

    if messenger:
        return material_marks(body, language="ru", register=register)
    return material_marks(body, source_links, language="ru", title=title, register=register)


class SurfaceService:
    """Everything about publishing to Telegram, Dzen and MAX.

    Constructed by `AINewsService`, which exposes it as `service.surfaces`. Holds
    no state of its own beyond its collaborators: the database is the truth.
    """

    def __init__(
        self,
        settings: Settings,
        db: Database,
        generator: Any,
        *,
        generation_lock: threading.RLock | None = None,
        jobs: JobRegistry | None = None,
        default_owner: Callable[[], str | None] = lambda: None,
        owner_generation: Callable[..., AbstractContextManager[None]] = _no_owner_context,
        showcase_link: Callable[..., str] = _no_showcase_link,
        post_level: Callable[[], PostLevel | None] = _no_post_level,
    ) -> None:
        self.settings = settings
        self.db = db
        self.generator = generator
        # Whose channel a row with no owner is, and whose material the site's is:
        # the administrator. A callable, resolved per call, because the account
        # does not exist yet when this is constructed.
        self.default_owner = default_owner
        # Enters the owner of the material before a model call: their preset and
        # their account on the bill. An adaptation is a paid call like any other.
        self.owner_generation = owner_generation
        # The address of a moderator channel's showcase at one material, or ""
        # (`ChannelShowcaseDesk.link_for`, channel-showcase-v1). Database only,
        # under its own `db.lock`; `create=True` is passed by the send alone.
        self.showcase_link = showcase_link
        # Level P of the topic policy over the registers in force
        # (`AINewsService.post_level`, step DS-4.4b): the footnotes every copy
        # carries, and the check of a payload before it becomes a message.
        # Database only, under `db.lock`, briefly.
        self.post_level = post_level
        # The console's progress registry (`app/job_progress.py`); a manual
        # "adapt" is one job in it, keyed by material and surface.
        self.jobs = jobs
        # Automatic adaptation. One worker thread drains `_adapt_queue` in
        # order; `_adapt_jobs` keeps the latest job per material so the
        # console can draw its progress and read what went wrong. `_adapt_call`
        # serialises the model calls themselves: the generator keeps per-call
        # state (prompt log, last editorial review), and a moderator's manual
        # "adapt" must not interleave with the worker's -- nor with a draft or
        # digest being written, which is why the service hands over the one
        # lock it holds for every conversation with the models.
        self._adapt_state = threading.Lock()
        self._adapt_call = generation_lock if generation_lock is not None else threading.RLock()
        # Answers already given to a `request_id`, so a retried click is the
        # same click. Process-local on purpose: the service runs as one
        # replica, a retry comes within seconds, and a table for this would be
        # a schema change the freeze does not allow yet.
        self._recent_requests: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._recent_requests_lock = threading.Lock()
        self._adapt_queue: deque[AdaptationJob] = deque()
        self._adapt_jobs: dict[tuple[str, str], AdaptationJob] = {}
        self._adapt_thread: threading.Thread | None = None
        self._adapt_idle = threading.Event()
        self._adapt_idle.set()
        # Tests and scripts flip this to run the job on the calling thread.
        self.adapt_inline = False

    # -- addresses -----------------------------------------------------------

    def _public_base(self) -> str:
        """Where a reader's copy of a publication lives.

        Delegates to `Settings.public_base_url` so the fallback has exactly one
        definition; this method stays because it reads better at its call sites
        than the settings attribute does.
        """

        return self.settings.public_base_url

    def public_post_url(self, post_date: str, draft_id: str) -> str:
        base = self._public_base()
        if not base:
            return ""
        return f"{base}/news/{publication_slug(post_date, draft_id)}"

    def public_digest_url(self, week_key: str) -> str:
        base = self._public_base()
        if not base:
            return ""
        return f"{base}/digest/{week_key}"

    def reader_origin(self) -> str:
        """Origin of the public SPA — the site a messenger reader is sent to.

        `FRONTEND_BASE_URL` is the REG.RU document (`ainewsdesk.ru`). Dzen may
        address `/news/{slug}` on the API origin when that domain is the one
        verified with it; a messenger post still names the brand site.
        """

        return (self.settings.frontend_base_url or self._public_base() or "").rstrip("/")

    def reader_post_url(self, post_date: str, post_id: int | None) -> str:
        week = archive_week_key(post_date)
        fragment = f"post-{int(post_id)}" if post_id is not None else ""
        return reader_archive_url(self.reader_origin(), week_key=week, fragment=fragment)

    def reader_digest_url(self, week_key: str) -> str:
        try:
            parsed = date.fromisoformat(week_key)
        except ValueError:
            parsed = None
        safe = parsed.isoformat() if parsed is not None and parsed.isoformat() == week_key else ""
        return reader_archive_url(
            self.reader_origin(),
            week_key=safe,
            fragment="digest" if safe else "",
        )

    @synchronized
    def publication_by_slug(self, slug: str) -> Any:
        """The material a `/news/<slug>` address refers to.

        The slug carries a date and an id prefix, but the lookup keys on the
        prefix alone: a replacement published for the same day gets its own slug
        from its own id, and matching on the date as well would make an
        otherwise valid address stop resolving when a moderator moved the post
        to another calendar day.

        Two sources, in order. A post on the site, which is the administrator's
        showcase and the case this route was written for. Then a post of anybody
        else that is actually out on a channel: they have no site, so the link in
        their message points here, and the page exists exactly as long as the
        message does -- approved material with a live publication, nothing before
        that and nothing after a retraction.
        """

        prefix = (slug or "").rsplit("-", 1)[-1]
        if len(prefix) < 6:
            return None
        published = self.db.conn.execute(
            """
            SELECT p.*, d.metadata_json
            FROM published_posts p
            LEFT JOIN post_drafts d ON d.draft_id = p.draft_id
            WHERE p.visibility = 'public' AND p.draft_id LIKE ?
            LIMIT 1
            """,
            (f"{prefix}%",),
        ).fetchone()
        if published is not None:
            return published
        return self.db.conn.execute(
            f"""
            SELECT d.draft_id, d.body_ru, d.image_url, d.source_links_json, d.metadata_json,
                   d.scheduled_post_date AS post_date
            FROM post_drafts d
            WHERE d.draft_id LIKE ?
              AND d.state IN ('approved', 'published')
              AND d.owner_account_id IS NOT NULL
              AND d.owner_account_id IS NOT ?
              AND EXISTS (
                SELECT 1 FROM surface_publications sp
                WHERE sp.entity_kind = ? AND sp.entity_key = d.draft_id
                  AND sp.state IN ('{STATE_CLAIMED}', '{STATE_PUBLISHED}')
              )
            LIMIT 1
            """,
            (f"{prefix}%", self.default_owner(), ENTITY_POST),
        ).fetchone()

    @synchronized
    def digest_by_key(self, digest_key: str) -> Any:
        """The digest a `/digest/<key>` address refers to, by the same two rules.

        The administrator's is on the site, so the site decides; anybody else's
        exists while a channel carries it.
        """

        row = self.db.conn.execute(
            """
            SELECT week_key, body_ru, image_url, source_links_json, metadata_json,
                   visibility, owner_account_id, digest_id
            FROM weekly_summaries WHERE digest_id = ?
            """,
            (digest_key,),
        ).fetchone()
        if row is None:
            return None
        if self.owner_of_surface(row) == self.default_owner():
            return row if str(row["visibility"]) == "public" else None
        return row if self.has_live_publication(ENTITY_DIGEST, digest_key) else None

    def has_live_publication(self, entity_kind: str, entity_key: str, kind: str = "") -> bool:
        """Whether a channel is carrying this material right now.

        `kind` narrows it to one sort of channel -- `dzen` for the question the
        page's `X-Robots-Tag` asks. A claimed row counts: the dispatcher is
        mid-send, and the reader may already have the link.
        """

        query = (
            "SELECT 1 FROM surface_publications sp "
            "JOIN surface_accounts sa ON sa.surface_id = sp.surface_id "
            "WHERE sp.entity_kind = ? AND sp.entity_key = ? AND sp.state IN (?, ?)"
        )
        params: list[Any] = [entity_kind, entity_key, STATE_CLAIMED, STATE_PUBLISHED]
        if kind:
            query += " AND sa.kind = ?"
            params.append(kind)
        return self.db.conn.execute(f"{query} LIMIT 1", params).fetchone() is not None

    def absolute_image_url(self, image_url: str | None) -> str | None:
        """A cover address a third party can actually fetch.

        Telegram downloads the photo itself and Dzen fetches the `enclosure`, so
        the stored `/api/images/<id>` reference is useless to both. This is the
        same prefixing `public_cover_url()` does for the console, kept separate
        because the console may legitimately fall back to a relative URL and an
        outbound surface may not.
        """

        if not image_url:
            return None
        if image_url.startswith(("http://", "https://")):
            return image_url
        base = (self.settings.public_api_base_url or "").rstrip("/")
        if not base:
            return None
        return f"{base}{image_url}"

    def feed_url(self, surface_id: str) -> str:
        row = self.account(surface_id)
        if row is None:
            return ""
        base = self._public_base()
        if not base:
            return ""
        token = ""
        try:
            token = (self._secrets(row).get("feed_token") or "").strip()
        except (SurfaceError, SurfaceSecretError):
            token = ""
        return f"{base}/feeds/dzen/{token}.xml" if token else f"{base}/feeds/dzen.xml"

    def storage_problem(self) -> str:
        """Why credentials cannot be stored right now, or `""` when they can.

        Surfaces can be switched on without a key: the hardening rule that
        demands one only runs for `APP_ENV=production`, so a development or
        staging install starts happily and fails at the first save. Reported
        here so the console can say so before anyone types a token, and so
        `app/main.py` can log it at startup.
        """

        if not self.settings.surfaces_enabled:
            return ""
        return key_problem(self.settings.surface_secret_key)

    # -- accounts ------------------------------------------------------------

    def account(self, surface_id: str) -> Any:
        return self.db.conn.execute(
            "SELECT * FROM surface_accounts WHERE surface_id = ?", (surface_id,)
        ).fetchone()

    def _secrets(self, row: Any) -> dict[str, str]:
        blob = row["secret_ciphertext"]
        if not blob:
            return {}
        return unseal(
            bytes(blob),
            key_material=self.settings.surface_secret_key,
            surface_id=str(row["surface_id"]),
            kind=str(row["kind"]),
        )

    def _config(self, row: Any) -> dict[str, str]:
        try:
            parsed = json.loads(row["config_json"] or "{}")
        except json.JSONDecodeError:
            return {}
        return {str(k): str(v) for k, v in parsed.items()} if isinstance(parsed, dict) else {}

    def _publisher(self, row: Any):
        config = self._config(row)
        timeout = str(self.settings.surface_request_timeout_seconds)
        if row["kind"] == "telegram":
            # Network route, not editorial configuration: it comes from `.env`,
            # so an operator changes how the service reaches Telegram without
            # touching any channel's stored credentials.
            config = {
                **config,
                "api_base_url": self.settings.telegram_api_base_url,
                "proxy_url": self.settings.telegram_proxy_url,
                "request_timeout": timeout,
            }
        if row["kind"] == "max":
            # Same split as Telegram: the API host is an installation decision,
            # not a per-channel field, and it must not land in `config_json`.
            config = {
                **config,
                "api_base_url": self.settings.max_api_base_url,
                "request_timeout": timeout,
            }
        if row["kind"] == "dzen":
            # The feed address is derived, not stored: it depends on the secret
            # path segment, and duplicating it in `config_json` would let the two
            # disagree after a token change.
            config = {**config, "feed_url": self.feed_url(str(row["surface_id"]))}
        return build_publisher(
            str(row["kind"]),
            secrets=self._secrets(row),
            config=config,
        )

    @synchronized
    def list_accounts(self, owner_account_id: str | None = None) -> list[dict[str, Any]]:
        """This owner's channels. Nobody sees anybody else's, the administrator included."""

        rows = self.db.conn.execute(
            "SELECT * FROM surface_accounts ORDER BY kind ASC, title ASC"
        ).fetchall()
        return [self.serialize_account(row) for row in self._owned_rows(rows, owner_account_id)]

    def serialize_account(self, row: Any) -> dict[str, Any]:
        """The public shape of a surface account.

        `secret_ciphertext` is never in it, in any form. The console shows
        `secret_hint` -- four trailing characters -- which is enough to tell one
        pasted token from another and not enough to be one.
        """

        kind = str(row["kind"])
        spec = SURFACE_KINDS.get(kind)
        return {
            "surface_id": str(row["surface_id"]),
            "kind": kind,
            "title": str(row["title"]),
            "enabled": bool(row["enabled"]),
            "config": self._config(row),
            "secret_hint": str(row["secret_hint"] or ""),
            "secret_updated_at": str(row["secret_updated_at"] or ""),
            "has_secret": bool(row["secret_ciphertext"]),
            "status": str(row["status"] or "unverified"),
            "status_detail": str(row["status_detail"] or ""),
            # Scheduled publications waiting on this surface: what "disable"
            # would cancel, and what the console asks about before it does.
            "pending_count": self._pending_count(str(row["surface_id"])),
            "status_checked_at": str(row["status_checked_at"] or ""),
            "delivery": spec.delivery if spec else "push",
            "body_limit": spec.body_limit if spec else 0,
            "supports_retract": spec.supports_retract if spec else False,
            "feed_url": self.feed_url(str(row["surface_id"])) if kind == "dzen" else "",
        }

    @synchronized
    def save_account(
        self,
        *,
        surface_id: str | None,
        kind: str,
        title: str,
        enabled: bool,
        config: dict[str, str],
        secrets: dict[str, str] | None,
        actor: str,
        owner_account_id: str | None = None,
    ) -> dict[str, Any]:
        """Create or update a surface, sealing any credential that came with it.

        `secrets` of `None` means "leave the stored credential alone": the form
        cannot show a secret, so it cannot send one back unchanged, and treating
        an empty field as a deletion would wipe a working token on every edit of
        an unrelated field.
        """

        spec = spec_for(kind)
        title = (title or "").strip()
        if not title:
            raise ValueError("surface title is required")
        for config_field in spec.config_fields:
            if config_field.required and not (config.get(config_field.name) or "").strip():
                raise ValueError(f"'{config_field.label_ru}' is required for {spec.title_ru}")
        if kind == "max":
            # MAX rejects `@name` at the API. Catch it at save so the form
            # does not store a value that every later check and publish will
            # refuse without leaving the process.
            from app.surfaces.max import parse_chat_id

            config = {**config, "chat_id": str(parse_chat_id(config.get("chat_id") or ""))}

        now = utc_now_naive().isoformat()
        existing = self.account(surface_id) if surface_id else None
        target_id = str(existing["surface_id"]) if existing is not None else uuid.uuid4().hex

        if secrets is not None:
            for field in spec.secret_fields:
                if field.required and not (secrets.get(field.name) or "").strip():
                    raise ValueError(f"'{field.label_ru}' is required for {spec.title_ru}")
            cleaned = {k: v for k, v in secrets.items() if v}
            blob = seal(
                cleaned, key_material=self.settings.surface_secret_key,
                surface_id=target_id, kind=kind,
            ) if cleaned else None
            primary = spec.secret_fields[0].name if spec.secret_fields else ""
            hint = secret_hint(cleaned.get(primary, "")) if primary else ""
        elif existing is not None:
            blob = existing["secret_ciphertext"]
            hint = str(existing["secret_hint"] or "")
        else:
            blob, hint = None, ""

        config_json = json.dumps(config, ensure_ascii=False, sort_keys=True)
        if existing is None:
            try:
                self.db.conn.execute(
                    """
                    INSERT INTO surface_accounts(
                      surface_id, kind, title, enabled, config_json, secret_ciphertext,
                      secret_hint, secret_updated_at, status, created_at, updated_at, created_by,
                      owner_account_id
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, 'unverified', ?, ?, ?, ?)
                    """,
                    (target_id, kind, title, int(enabled), config_json, blob, hint,
                     now if blob else None, now, now, actor,
                     owner_account_id or self.default_owner()),
                )
            except sqlite3.IntegrityError as exc:
                # `UNIQUE(kind, title)` spans the whole service and the owner
                # model did not rebuild it, so two owners can want one title.
                # Without this the second one gets a traceback: an
                # `IntegrityError` is not a `ValueError`, and nothing in the
                # transport would turn it into an answer. The refusal names the
                # title -- which the asker typed -- and not the channel that
                # holds it.
                raise ValueError("surface title is already taken") from exc
        else:
            # The owner is not in the UPDATE: a channel does not change hands.
            # Its credential, its history and its scheduled publications all
            # belong to whoever attached it.
            self.db.conn.execute(
                """
                UPDATE surface_accounts
                SET kind = ?, title = ?, enabled = ?, config_json = ?, secret_ciphertext = ?,
                    secret_hint = ?, secret_updated_at = ?, updated_at = ?,
                    status = CASE WHEN ? THEN 'unverified' ELSE status END
                WHERE surface_id = ?
                """,
                (kind, title, int(enabled), config_json, blob, hint,
                 now if secrets is not None else existing["secret_updated_at"],
                 now, 1 if secrets is not None else 0, target_id),
            )
        if not enabled:
            self._disarm_surface(target_id)
        self.db.conn.commit()
        record_event(
            self.db, EVENT_SURFACE_SAVED, OUTCOME_SUCCESS, account_id=actor,
            reason=f"{kind}:{title}",
            payload={"surface_id": target_id, "credentials_changed": secrets is not None},
        )
        return self.serialize_account(self.account(target_id))

    def _pending_count(self, surface_id: str) -> int:
        row = self.db.conn.execute(
            "SELECT COUNT(*) FROM surface_publications WHERE surface_id = ? AND state = ?",
            (surface_id, STATE_SCHEDULED),
        ).fetchone()
        return int(row[0]) if row else 0

    def _disarm_surface(self, surface_id: str) -> int:
        """Cancel every scheduled publication on one surface.

        Disabling used to hide the surface from the desk while its rows stayed
        `scheduled`; re-enabling a week later fired every overdue one at once
        (`_due_ids` is `scheduled_at <= now`). "Disable" now means stop.
        """

        now = utc_now_naive().isoformat()
        cursor = self.db.conn.execute(
            """
            UPDATE surface_publications
            SET state = CASE WHEN external_id IS NULL OR external_id = '' THEN ? ELSE ? END,
                scheduled_at = NULL, next_attempt_at = NULL, updated_at = ?
            WHERE surface_id = ? AND state = ?
            """,
            (STATE_IDLE, STATE_PUBLISHED, now, surface_id, STATE_SCHEDULED),
        )
        return cursor.rowcount or 0

    @synchronized
    def delete_account(self, surface_id: str, actor: str) -> None:
        row = self.account(surface_id)
        if row is None:
            raise ValueError("surface not found")
        self.db.conn.execute("DELETE FROM surface_accounts WHERE surface_id = ?", (surface_id,))
        self.db.conn.execute("DELETE FROM surface_publications WHERE surface_id = ?", (surface_id,))
        self.db.conn.execute("DELETE FROM surface_content WHERE surface_id = ?", (surface_id,))
        self.db.conn.commit()
        record_event(
            self.db, EVENT_SURFACE_DELETED, OUTCOME_SUCCESS, account_id=actor,
            reason=f"{row['kind']}:{row['title']}", payload={"surface_id": surface_id},
        )

    def check_account(self, surface_id: str, actor: str) -> dict[str, Any]:
        """Ask the surface whether it accepts us, without holding the lock.

        Split the same way a publication is: the row is read under the lock, the
        provider is called outside it, and the verdict is written back under it.
        """

        with self.db.lock:
            row = self.account(surface_id)
            if row is None:
                raise ValueError("surface not found")
            publisher = self._publisher(row)

        try:
            verdict = publisher.check()
        except SurfaceError as exc:
            verdict = CredentialCheck(ok=False, detail=str(exc))

        with self.db.lock:
            self.db.conn.execute(
                "UPDATE surface_accounts SET status = ?, status_detail = ?, status_checked_at = ? "
                "WHERE surface_id = ?",
                ("ok" if verdict.ok else "failed", verdict.detail,
                 utc_now_naive().isoformat(), surface_id),
            )
            self.db.conn.commit()
            record_event(
                self.db, EVENT_SURFACE_CHECKED,
                OUTCOME_SUCCESS if verdict.ok else OUTCOME_FAILURE,
                account_id=actor, reason=verdict.detail[:200],
                payload={"surface_id": surface_id},
            )
            return self.serialize_account(self.account(surface_id))

    # -- content -------------------------------------------------------------

    def _entity_row(self, entity_kind: str, entity_key: str) -> Any:
        return load_material(self.db.conn, entity_kind, entity_key)

    # -- owners --------------------------------------------------------------
    #
    # A channel belongs to whoever attached it, a material to whoever owns it,
    # and the two must match for one to reach the other. That is invariant I-3
    # of the owner model, and it is the one invariant whose failure cannot be
    # undone by a deploy: a message in somebody else's channel stays sent.
    # So it is checked where a publication is armed *and* again inside the
    # dispatcher, under `db.lock`, for a row that reached the table another way.

    def owner_of_surface(self, row: Any) -> str | None:
        """Whose channel this is. A row from before the owner model is the site's."""

        if row is None:
            return None
        try:
            owner = row["owner_account_id"]
        except (IndexError, KeyError):
            owner = None
        return str(owner) if owner else self.default_owner()

    def owner_of_material(self, entity_kind: str, entity_key: str) -> str | None:
        """Whose material this is, by the same rule."""

        row = self._entity_row(entity_kind, entity_key)
        if row is None:
            return self.default_owner()
        try:
            owner = row["owner_account_id"]
        except (IndexError, KeyError):
            owner = None
        return str(owner) if owner else self.default_owner()

    def _owned_rows(self, rows: list[Any], owner_account_id: str | None) -> list[Any]:
        wanted = owner_account_id or self.default_owner()
        return [row for row in rows if self.owner_of_surface(row) == wanted]

    def account_of_owner(self, surface_id: str, owner_account_id: str | None) -> Any:
        """The surface, if it is this owner's; otherwise `None`.

        A channel of somebody else's does not exist for them -- the callers turn
        this into `ValueError("surface not found")`, which the transport answers
        with 404. Naming a channel that is not yours must not confirm that it is
        anybody's.
        """

        row = self.account(surface_id)
        if row is None:
            return None
        wanted = owner_account_id or self.default_owner()
        return row if self.owner_of_surface(row) == wanted else None

    def _ensure_own_surface(self, surface_id: str, entity_kind: str, entity_key: str) -> Any:
        """The surface, if the material may go to it. Invariant I-3, arming side."""

        owner = self.owner_of_material(entity_kind, entity_key)
        row = self.account_of_owner(surface_id, owner)
        if row is None:
            raise ValueError("surface not found")
        return row

    def _ensure_publishable(self, entity_kind: str, entity_key: str) -> Any:
        """The material row, or a `ValueError` naming why it may not go out.

        One function for both moments -- arming and sending -- so the two can
        never drift apart the way the site's own gate and the surfaces' did.
        """

        entity = self._entity_row(entity_kind, entity_key)
        if entity is None:
            raise ValueError("material not found")
        state = str(entity["state"] or "")
        if state not in PUBLISHABLE_STATES:
            raise ValueError(
                f"material is not approved for publication on surfaces (state: {state})"
            )
        return entity

    def disarm_if_unpublishable(self, entity_kind: str, entity_key: str) -> int:
        """Take a material's scheduled publications off the calendar when it
        leaves the publishable states.

        Called by the desk after every state change. A row armed while the
        material was approved goes back to what the channel shows -- `published`
        if a message is out there, `idle` otherwise -- exactly like an explicit
        "unschedule". Returns the number of rows disarmed.
        """

        with self.db.lock:
            entity = self._entity_row(entity_kind, entity_key)
            if entity is not None and str(entity["state"] or "") in PUBLISHABLE_STATES:
                return 0
            now = utc_now_naive().isoformat()
            cursor = self.db.conn.execute(
                """
                UPDATE surface_publications
                SET state = CASE WHEN external_id IS NULL OR external_id = '' THEN ? ELSE ? END,
                    scheduled_at = NULL, next_attempt_at = NULL, updated_at = ?
                WHERE entity_kind = ? AND entity_key = ? AND state = ?
                """,
                (STATE_IDLE, STATE_PUBLISHED, now, entity_kind, entity_key, STATE_SCHEDULED),
            )
            self.db.conn.commit()
            return cursor.rowcount or 0

    def _override(self, surface_id: str, entity_kind: str, entity_key: str) -> Any:
        return self.db.conn.execute(
            "SELECT * FROM surface_content WHERE surface_id = ? AND entity_kind = ? AND entity_key = ?",
            (surface_id, entity_kind, entity_key),
        ).fetchone()

    def ensure_own_version(self, surface_id: str) -> None:
        """Refuse to write a version for a surface that publishes another's.

        The console does not offer the buttons, but the route exists, and a
        version written here would be silently ignored at dispatch. Saying so
        is better than storing text nobody will ever read.
        """

        row = self.account(surface_id)
        if row is None:
            raise ValueError("surface not found")
        holder = self._version_holder(row)
        if holder is not None:
            raise ValueError(
                f"версия общая с {spec_for(str(holder['kind'])).title_ru} "
                f"«{holder['title']}» — адаптируйте и правьте её там"
            )

    def _version_holder(self, row: Any) -> Any:
        """The enabled surface whose version this one publishes, if any.

        `MAX_SPEC.shares_version_with = "telegram"`: while an enabled Telegram
        surface exists, MAX carries the Telegram version and has none of its
        own. The first by title is chosen so two Telegram channels resolve the
        same way every time. Without such a surface the kind stands alone.
        """

        spec = SURFACE_KINDS.get(str(row["kind"]))
        if spec is None or not spec.shares_version_with:
            return None
        candidates = self.db.conn.execute(
            "SELECT * FROM surface_accounts WHERE kind = ? AND enabled = 1 ORDER BY title, surface_id",
            (spec.shares_version_with,),
        ).fetchall()
        # Within one owner: the administrator's Telegram channel does not hold
        # the version of a moderator's MAX channel, and never writes into it.
        owned = self._owned_rows(candidates, self.owner_of_surface(row))
        return owned[0] if owned else None

    def _resolve_body(
        self, row: Any, entity_kind: str, entity_key: str, entity: Any
    ) -> tuple[str, Any, dict[str, str] | None]:
        """The text this surface will publish, and where it came from.

        Returns `(body, override_row, shared_from)`. `override_row` is the
        `surface_content` row the body was read from (this surface's own, or
        the holder's when the version is shared) so the caller can take the
        title and cover from the same row; `shared_from` names the holder
        surface when the text is inherited from it, else `None`.
        """

        holder = self._version_holder(row)
        shared: dict[str, str] | None = None
        if holder is not None:
            holder_spec = spec_for(str(holder["kind"]))
            shared = {
                "kind": str(holder["kind"]),
                "kind_title_ru": holder_spec.title_ru,
                "kind_title_en": holder_spec.title_en,
                "surface_id": str(holder["surface_id"]),
                "title": str(holder["title"]),
            }
        source = holder if holder is not None else row
        override = self._override(str(source["surface_id"]), entity_kind, entity_key)
        body = (override["body_override"] if override is not None else None) or entity["body_ru"]
        return str(body or ""), override, shared

    def build_payload(
        self, row: Any, entity_kind: str, entity_key: str, *, sending: bool = False
    ) -> SurfacePayload:
        """Resolve canonical content plus overrides into one payload.

        Inheritance is applied here and nowhere else: by the time an adapter sees
        a payload, a `NULL` override has already become the canonical value, and
        a surface that shares another's version has already been handed that
        version. That is what lets `TelegramPublisher.render` stay ignorant of
        the fact that per-surface versions exist at all.

        `sending` is the dispatcher's alone: the payload is about to become a
        message, so a moderator channel that has no showcase yet gets one here
        (channel-showcase-v1 design D5). Every other caller -- adapting, a
        review, the Dzen feed -- leaves it off and creates nothing.
        """

        entity = self._entity_row(entity_kind, entity_key)
        if entity is None:
            raise ValueError("material not found")
        body, override, _shared = self._resolve_body(row, entity_kind, entity_key, entity)

        image_url = (
            (override["image_url_override"] if override is not None else None)
            or entity["image_url"]
        )
        try:
            source_links = json.loads(entity["source_links_json"] or "[]")
        except json.JSONDecodeError:
            source_links = []
        try:
            metadata = json.loads(entity["metadata_json"] or "{}")
        except (json.JSONDecodeError, IndexError, KeyError):
            metadata = {}

        headline = (body or "").strip().splitlines()[0] if (body or "").strip() else ""
        title = (override["title_override"] if override is not None else None) or headline

        published = self.db.conn.execute(
            "SELECT id, created_at, post_date FROM published_posts WHERE draft_id = ?",
            (entity_key,),
        ).fetchone() if entity_kind == ENTITY_POST else None

        for_messenger = str(row["kind"]) in MESSENGER_KINDS
        # The site is the administrator's showcase, so a messenger post of
        # anybody else's material cannot send a reader there. It points at the
        # showcase of the channel it goes to, at this material -- or, when that
        # channel has no showcase to show (switched off, not created yet, no
        # site origin), at the material's own page on the API origin -- under a
        # label that does not name a site the reader will not see
        # (`openspec/specs/product-decisions.md`, decisions 7, 11 and 15).
        # Dzen keys an article by its URL and keeps `/news/{slug}`: it never
        # carries a showcase token.
        own_site = self.owner_of_material(entity_kind, entity_key) == self.default_owner()
        link_label = "" if own_site else READ_IN_FULL_LABEL
        channel_showcase = for_messenger and not own_site
        if entity_kind == ENTITY_DIGEST:
            if for_messenger and own_site:
                public_url = self.reader_digest_url(entity_key)
            else:
                showcase = (
                    self.showcase_link(row, f"digest-{entity['week_key']}", create=sending)
                    if channel_showcase else ""
                )
                public_url = showcase or self.public_digest_url(entity_key)
        else:
            post_date = str(
                (published["post_date"] if published is not None else None)
                or entity["scheduled_post_date"]
                or ""
            )
            if for_messenger and own_site:
                post_id = int(published["id"]) if published is not None else None
                public_url = self.reader_post_url(post_date, post_id)
            else:
                # The anchor is the `/news` segment: the showcase finds the post
                # by its id prefix, even after it moved to another day.
                showcase = (
                    self.showcase_link(row, publication_slug(post_date, entity_key), create=sending)
                    if channel_showcase else ""
                )
                public_url = showcase or self.public_post_url(post_date, entity_key)

        image_absolute_url = self.absolute_image_url(image_url)
        links = source_links if isinstance(source_links, list) else []
        level = self.post_level()
        register = (
            mention_check.copy_marking(
                self.db,
                level,
                entity_kind,
                entity_key,
                copy_texts(body, links, title=title, messenger=for_messenger),
                row=entity,
            )
            if level is not None
            else None
        )
        return SurfacePayload(
            entity_kind=entity_kind,
            entity_key=entity_key,
            title=title,
            body=body or "",
            image_url=image_url,
            image_absolute_url=image_absolute_url,
            source_links=links,
            public_url=public_url,
            link_label=link_label,
            # The footnotes on organisations from the registers, by what this
            # copy shows (`copy_marks`, decision R-D46, step DS-4.4b): a
            # messenger its own text -- the sources stay behind the reading
            # link -- and Dzen its headline, text and sources. Read from the
            # text at hand and the registers in force on every build: whatever
            # version names an organisation is marked, and a person or a
            # one-word name it names only doubtfully is marked when the
            # administrator marked it in the material.
            policy_marks=copy_marks(body, links, title=title, messenger=for_messenger, register=register),
            topic=str(metadata.get("topic") or ""),
            topic_label=str(metadata.get("topic_label") or ""),
            # The last line of every copy says a model prepared it, never which
            # one (`app/ai_disclosure.py`). A cover counts only when the surface
            # can fetch it: without an address the message goes out without
            # the picture, and must not call one the work of AI.
            credit=ai_disclosure_ru(
                str(metadata.get("content_provider") or ""),
                str(metadata.get("image_provider") or ""),
                has_cover=bool(image_absolute_url),
            ),
            published_at=str(
                (published["created_at"] if published is not None else None)
                or utc_now_naive().isoformat()
            ),
            site_host=self.site_host(),
        )

    def site_host(self) -> str:
        """The bare host of the public site, for "Читать на ainewsdesk.ru"."""

        origin = self.reader_origin()
        return (urlsplit(origin).hostname or "") if origin else ""

    @synchronized
    def save_override(
        self, *, surface_id: str, entity_kind: str, entity_key: str,
        title: str | None, body: str | None, image_url: str | None,
        adapted_by: str, actor: str,
        metadata: dict[str, str] | None = None,
        merge_metadata: bool = True,
        strip_review: bool | None = None,
    ) -> dict[str, Any]:
        now = utc_now_naive().isoformat()
        existing = self._override(surface_id, entity_kind, entity_key)
        stored = row_metadata(existing) if merge_metadata else {}
        if metadata:
            stored.update(metadata)
        if strip_review is None:
            strip_review = adapted_by == "manual"
        if strip_review:
            for key in EDITORIAL_REVIEW_METADATA_KEYS:
                stored.pop(key, None)
        if body is not None:
            # Which site text this version answers to. `None` body means
            # "restore inheritance": nothing to fingerprint.
            stored["canonical_sha256"] = _canonical_fingerprint(
                self._entity_row(entity_kind, entity_key)
            )
        payload = json.dumps(stored, ensure_ascii=False)
        self.db.conn.execute(
            """
            INSERT INTO surface_content(
              surface_id, entity_kind, entity_key, title_override, body_override,
              image_url_override, adapted_by, adapted_at, metadata_json,
              updated_at, updated_by
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(surface_id, entity_kind, entity_key) DO UPDATE SET
              title_override = excluded.title_override,
              body_override = excluded.body_override,
              image_url_override = excluded.image_url_override,
              adapted_by = excluded.adapted_by,
              adapted_at = excluded.adapted_at,
              metadata_json = excluded.metadata_json,
              updated_at = excluded.updated_at,
              updated_by = excluded.updated_by
            """,
            (surface_id, entity_kind, entity_key, title, body, image_url,
             adapted_by, now, payload, now, actor),
        )
        self.db.conn.commit()
        return self.describe(surface_id, entity_kind, entity_key)

    @synchronized
    def clear_override(self, *, surface_id: str, entity_kind: str, entity_key: str) -> dict[str, Any]:
        self.db.conn.execute(
            "DELETE FROM surface_content WHERE surface_id = ? AND entity_kind = ? AND entity_key = ?",
            (surface_id, entity_kind, entity_key),
        )
        self.db.conn.commit()
        return self.describe(surface_id, entity_kind, entity_key)

    @usage_scoped("surface_adapt")
    @usage_owned("surface", _surface_owner)
    def adapt(self, *, surface_id: str, entity_kind: str, entity_key: str, actor: str) -> dict[str, Any]:
        """Rewrite the canonical text to this surface's shape, with the model.

        Outside the lock, like every other provider call: adaptation is an LLM
        round trip with the same budget as generation. Telegram/MAX then run the
        messenger editorial loop; the protocol is stored on the version.
        """

        with self.db.lock:
            self.ensure_own_version(surface_id)
            row = self._ensure_own_surface(surface_id, entity_kind, entity_key)
            spec = spec_for(str(row["kind"]))
            payload = self.build_payload(row, entity_kind, entity_key)
            entity = self._entity_row(entity_kind, entity_key)
            canonical = str(entity["body_ru"])

        # The owner of the material pays for its adaptation and it runs under
        # their preset, whoever pressed «Адаптировать» -- and a spent month stops
        # it here, before the call, with the message landing on the job.
        # Lock first, owner second: `owner_generation` writes the owner's
        # settings into the shared generator, which serves whoever holds the
        # lock -- entered while still waiting for it, it would re-point a
        # generation running for somebody else. The job comes last: the
        # provider it shows is read from the generator, which names this
        # owner's only once their settings are in it.
        with (
            self._adapt_call,
            self.owner_generation(self.owner_of_material(entity_kind, entity_key)),
            job_progress(
                self.jobs, "surface_adapt", f"{entity_kind}/{entity_key}/{surface_id}",
                STAGES_SURFACE_ADAPT, provider=str(self.generator.resolve_content_provider()),
                rounds=int(self.settings.messenger_editorial_review_max_rounds),
            ),
        ):
            self.generator.drain_prompt_logs()
            adapted = self.generator.adapt_for_surface(
                canonical,
                surface_kind=spec.kind,
                limit_chars=spec.adapt_budget,
                topic_label=payload.topic_label,
            )
            metadata = editorial_review_metadata(self.generator.last_editorial_review)
            logs = self.generator.drain_prompt_logs()
        if logs:
            metadata["prompt_logs_json"] = json.dumps(logs, ensure_ascii=False)
        return self.save_override(
            surface_id=surface_id, entity_kind=entity_kind, entity_key=entity_key,
            title=None, body=adapted, image_url=None,
            adapted_by=spec.kind, actor=actor,
            metadata=metadata, merge_metadata=False, strip_review=False,
        )

    # -- automatic adaptation ------------------------------------------------

    def adaptation_targets(self, owner_account_id: str | None = None) -> list[tuple[str, str]]:
        """`(surface_id, label)` of this owner's enabled surfaces that carry their own version.

        A follower of a shared version (MAX next to an enabled Telegram) is
        left out: adapting the holder is adapting it.
        """

        rows = self._owned_rows(
            self.db.conn.execute(
                "SELECT * FROM surface_accounts WHERE enabled = 1 "
                "ORDER BY CASE kind WHEN 'telegram' THEN 0 WHEN 'max' THEN 1 ELSE 2 END, kind, title"
            ).fetchall(),
            owner_account_id,
        )
        targets: list[tuple[str, str]] = []
        for row in rows:
            if self._version_holder(row) is not None:
                continue
            spec = SURFACE_KINDS.get(str(row["kind"]))
            title = spec.title_ru if spec else str(row["kind"])
            targets.append((str(row["surface_id"]), f"{title} · {row['title']}"))
        return targets

    def request_auto_adaptation(
        self, entity_kind: str, entity_key: str, *, actor: str
    ) -> dict[str, Any] | None:
        """Queue the adaptation of one material for every surface with its own version.

        Called by the paths that write a new text -- a daily draft, a
        regeneration, a digest build -- from inside `db.lock`. The work itself
        is model round trips and runs on the worker thread, which takes the
        lock only to read the material and to store each version, so the
        caller's lock is released long before the first call goes out and a
        generation is never made to wait for its own adaptation.

        Returns the job as the console will see it, or `None` when there is
        nothing to adapt: surfaces off, the switch off, or no surface that
        keeps a version of its own.
        """

        if not self.settings.surfaces_enabled or not self.settings.surface_auto_adapt:
            return None
        owner = self.owner_of_material(entity_kind, entity_key)
        targets = self.adaptation_targets(owner)
        if not targets:
            return None
        job = AdaptationJob(
            entity_kind=entity_kind,
            entity_key=entity_key,
            actor=actor,
            surface_ids=[surface_id for surface_id, _label in targets],
            labels=dict(targets),
            owner_account_id=owner,
        )
        with self._adapt_state:
            self._adapt_jobs[(entity_kind, entity_key)] = job
            self._adapt_queue.append(job)
            self._adapt_idle.clear()
        if self.adapt_inline:
            self._drain_adaptations()
        else:
            self._ensure_adapt_worker()
        return job.as_dict()

    def adaptation_status(self, entity_kind: str, entity_key: str) -> dict[str, Any] | None:
        """The latest automatic adaptation of a material, or `None` if there was none."""

        with self._adapt_state:
            job = self._adapt_jobs.get((entity_kind, entity_key))
            return job.as_dict() if job is not None else None

    def adaptation_error(self, surface_id: str, entity_kind: str, entity_key: str) -> str:
        """What the last automatic adaptation of this surface's version reported."""

        with self._adapt_state:
            job = self._adapt_jobs.get((entity_kind, entity_key))
            if job is None:
                return ""
            return job.errors.get(surface_id, "")

    def wait_for_adaptations(self, timeout: float | None = None) -> bool:
        """Block until the queue is empty; `False` when `timeout` ran out first."""

        return self._adapt_idle.wait(timeout)

    def _ensure_adapt_worker(self) -> None:
        with self._adapt_state:
            if self._adapt_thread is not None and self._adapt_thread.is_alive():
                return
            self._adapt_thread = threading.Thread(
                target=self._drain_adaptations, name="ai-news-surface-adapt", daemon=True
            )
            self._adapt_thread.start()

    def _drain_adaptations(self) -> None:
        while True:
            with self._adapt_state:
                if not self._adapt_queue:
                    self._adapt_idle.set()
                    return
                job = self._adapt_queue.popleft()
            try:
                self._run_adaptation(job)
            except Exception:  # pragma: no cover - defensive: the worker must survive
                logger.exception(
                    "automatic adaptation of %s %s failed", job.entity_kind, job.entity_key
                )
                with self._adapt_state:
                    job.status = ADAPTATION_FAILED
                    job.finished_at = utc_now_naive().isoformat()

    def _run_adaptation(self, job: AdaptationJob) -> None:
        with self._adapt_state:
            # A newer job for the same material has replaced this one in the
            # map: its text is the current one, so this run would only be
            # overwritten. Skip it rather than spend on a version nobody reads.
            if self._adapt_jobs.get((job.entity_kind, job.entity_key)) is not job:
                job.status = ADAPTATION_DONE
                job.finished_at = utc_now_naive().isoformat()
                return
            job.status = ADAPTATION_RUNNING
            job.started_at = utc_now_naive().isoformat()
        with usage_scope(actor=job.actor, trigger=TRIGGER_AUTO_ADAPT):
            for surface_id in job.surface_ids:
                with self._adapt_state:
                    job.current_surface_id = surface_id
                try:
                    self.adapt(
                        surface_id=surface_id, entity_kind=job.entity_kind,
                        entity_key=job.entity_key, actor=job.actor,
                    )
                except Exception as exc:
                    # One surface's failure must not cost the others their
                    # version. The message stays on the job for the console.
                    logger.warning(
                        "automatic adaptation for %s of %s %s failed: %s",
                        surface_id, job.entity_kind, job.entity_key, exc,
                    )
                    with self._adapt_state:
                        job.errors[surface_id] = str(exc)
                with self._adapt_state:
                    job.done += 1
        with self._adapt_state:
            job.current_surface_id = ""
            job.status = ADAPTATION_FAILED if job.errors else ADAPTATION_DONE
            job.finished_at = utc_now_naive().isoformat()

    @usage_scoped("surface_review")
    @usage_owned("surface", _surface_owner)
    def review(
        self, *, surface_id: str, entity_kind: str, entity_key: str,
        actor: str, rounds: int, request_id: str,
    ) -> dict[str, Any]:
        """Extra messenger editorial cycles on a saved surface version."""

        from app.service import MAX_MANUAL_REVIEW_ROUNDS

        if rounds < 1 or rounds > MAX_MANUAL_REVIEW_ROUNDS:
            raise ValueError(
                f"review rounds must be between 1 and {MAX_MANUAL_REVIEW_ROUNDS}"
            )

        with self.db.lock:
            self.ensure_own_version(surface_id)
            row = self.account(surface_id)
            spec = spec_for(str(row["kind"]))
            if spec.kind not in {"telegram", "max"}:
                raise ValueError("editorial review is only for messenger surfaces")
            override = self._override(surface_id, entity_kind, entity_key)
            stored = row_metadata(override)
            if (
                request_id
                and stored.get("editorial_review_request_id") == request_id
            ):
                described = self.describe(surface_id, entity_kind, entity_key)
                described["body_changed"] = False
                described["rounds"] = int(str(stored.get("editorial_review_rounds") or 0) or 0)
                described["verdict"] = str(stored.get("editorial_review_verdict") or "")
                described["ready"] = str(stored.get("editorial_review_ready") or "") == "true"
                described["fact_check_ran"] = False
                described["revisions_applied"] = 0
                return described
            body = str((override["body_override"] if override is not None else "") or "")
            if not body.strip():
                raise ValueError("surface version has no text to review")
            if not self.settings.editorial_review_enabled:
                raise ValueError(
                    "editorial review is disabled: set EDITORIAL_REVIEW_ENABLED=true to run extra cycles"
                )
            entity = self._entity_row(entity_kind, entity_key)
            if entity is None:
                raise ValueError("material not found")
            canonical = str(entity["body_ru"] or "")
            payload = self.build_payload(row, entity_kind, entity_key)
            previous_cycles = int(str(stored.get("editorial_review_manual_cycles") or 0) or 0)

        # Same discipline as `adapt()`: the generator keeps per-call state
        # (`_prompt_logs`, `last_editorial_review`), and the adaptation worker
        # thread uses the same instance. Without the lock a manual review could
        # drain the worker's prompt logs into this material's metadata. And the
        # same owner, entered inside the lock as there: extra editorial cycles
        # are paid calls, billed to whoever owns the material rather than to
        # whoever asked for them, and run under that owner's settings.
        with self._adapt_call, self.owner_generation(self.owner_of_material(entity_kind, entity_key)):
            # Whether there is an editor is the owner's provider, and only from
            # here on does the shared generator name it: before the lock it held
            # whoever ran last. The offline provider has no critic -- the loop
            # would hand the text back untouched, read as a review that passed.
            provider = self.generator.resolve_review_provider()
            if provider not in LLM_TEXT_PROVIDERS:
                raise ValueError(
                    f"editorial review needs a DeepSeek or GigaChat provider; current is '{provider}'"
                )
            self.generator.drain_prompt_logs()
            reviewed = self.generator.run_messenger_editorial_review(
                body,
                canonical=canonical,
                topic_label=payload.topic_label,
                limit_chars=spec.adapt_budget,
                max_rounds=rounds,
            )
            reviewed = self.generator.fit_messenger_limit(reviewed, spec.adapt_budget)
            protocol = dict(self.generator.last_editorial_review)
            logs = self.generator.drain_prompt_logs()
        metadata = editorial_review_metadata(protocol)
        if logs:
            merge_prompt_logs(stored, logs)
            metadata["prompt_logs_json"] = stored["prompt_logs_json"]
        metadata["editorial_review_manual_cycles"] = str(previous_cycles + 1)
        metadata["editorial_review_request_id"] = request_id
        described = self.save_override(
            surface_id=surface_id, entity_kind=entity_kind, entity_key=entity_key,
            title=None, body=reviewed, image_url=None,
            adapted_by=spec.kind, actor=actor,
            metadata=metadata, merge_metadata=True, strip_review=False,
        )
        described["body_changed"] = reviewed != body
        described["rounds"] = int(protocol.get("rounds") or 0)
        described["verdict"] = str(protocol.get("verdict") or "")
        described["ready"] = bool(protocol.get("ready"))
        described["fact_check_ran"] = bool(protocol.get("fact_check_ran"))
        described["revisions_applied"] = int(protocol.get("revisions_applied") or 0)
        return described

    # -- publication records -------------------------------------------------

    def _record(self, surface_id: str, entity_kind: str, entity_key: str) -> Any:
        return self.db.conn.execute(
            "SELECT * FROM surface_publications "
            "WHERE surface_id = ? AND entity_kind = ? AND entity_key = ?",
            (surface_id, entity_kind, entity_key),
        ).fetchone()

    def _ensure_record(self, surface_id: str, entity_kind: str, entity_key: str) -> Any:
        row = self._record(surface_id, entity_kind, entity_key)
        if row is not None:
            return row
        now = utc_now_naive().isoformat()
        self.db.conn.execute(
            "INSERT INTO surface_publications(surface_id, entity_kind, entity_key, state, "
            "created_at, updated_at) VALUES(?, ?, ?, 'idle', ?, ?)",
            (surface_id, entity_kind, entity_key, now, now),
        )
        self.db.conn.commit()
        return self._record(surface_id, entity_kind, entity_key)

    def describe(self, surface_id: str, entity_kind: str, entity_key: str) -> dict[str, Any]:
        account = self.account(surface_id)
        if account is None:
            raise ValueError("surface not found")
        record = self._record(surface_id, entity_kind, entity_key)
        state = str(record["state"]) if record is not None else STATE_IDLE
        spec = SURFACE_KINDS.get(str(account["kind"]))

        # The same resolution the dispatcher will do, so the console shows the
        # text that will actually go out -- and, for a surface that shares
        # another's version, whose text that is. Such a surface keeps "adapt"
        # and "edit" in its actions: the console routes them to the holder of
        # the version (`shared_from`), so the buttons stay where the moderator
        # is looking while the text stays one.
        entity = self._entity_row(entity_kind, entity_key)
        if entity is not None:
            effective_body, override, shared_from = self._resolve_body(
                account, entity_kind, entity_key, entity
            )
        else:
            effective_body, override, shared_from = "", None, None
        actions = list(SURFACE_ACTIONS.get(state, ()))

        scheduled_at = record["scheduled_at"] if record is not None else None
        return {
            "surface_id": surface_id,
            "kind": str(account["kind"]),
            "kind_title_ru": spec.title_ru if spec else str(account["kind"]),
            "kind_title_en": spec.title_en if spec else str(account["kind"]),
            "title": str(account["title"]),
            "enabled": bool(account["enabled"]),
            "delivery": spec.delivery if spec else "push",
            "body_limit": spec.body_limit if spec else 0,
            "adapt_budget": spec.adapt_budget if spec else 0,
            "state": state,
            "actions": actions,
            "shared_from": shared_from,
            "effective_body": effective_body,
            "scheduled_at": str(scheduled_at or ""),
            "scheduled_at_local": format_local_datetime(
                datetime.fromisoformat(scheduled_at) if scheduled_at else None,
                self.settings.timezone,
            ),
            "published_at": str((record["published_at"] if record is not None else "") or ""),
            "external_url": str((record["external_url"] if record is not None else "") or ""),
            "external_id": str((record["external_id"] if record is not None else "") or ""),
            "attempts": int(record["attempts"]) if record is not None else 0,
            "last_error": str((record["last_error"] if record is not None else "") or ""),
            "has_override": override is not None and bool(override["body_override"]),
            "override_body": str((override["body_override"] if override is not None else "") or ""),
            "override_title": str((override["title_override"] if override is not None else "") or ""),
            "adapted_by": str((override["adapted_by"] if override is not None else "") or ""),
            "adapted_at": str((override["adapted_at"] if override is not None else "") or ""),
            # What the last automatic adaptation reported for this surface; empty
            # when it succeeded or never ran. Kept apart from `last_error`, which
            # is about delivery.
            "adapt_error": self.adaptation_error(surface_id, entity_kind, entity_key),
            "editorial_review": parse_editorial_review(row_metadata(override)),
            # The version was made from a site text that has since changed: a
            # correction on the desk does not reach the channel by itself.
            "stale": _version_is_stale(override, entity),
        }

    @synchronized
    def describe_all(self, entity_kind: str, entity_key: str) -> list[dict[str, Any]]:
        # The surface that holds the shared version comes before the ones that
        # follow it, so the console reads top-down: Telegram, then MAX which
        # says "same text as Telegram", then the rest.
        rows = self._owned_rows(
            self.db.conn.execute(
                "SELECT * FROM surface_accounts WHERE enabled = 1 "
                "ORDER BY CASE kind WHEN 'telegram' THEN 0 WHEN 'max' THEN 1 ELSE 2 END, kind, title"
            ).fetchall(),
            self.owner_of_material(entity_kind, entity_key),
        )
        return [self.describe(str(row["surface_id"]), entity_kind, entity_key) for row in rows]

    # -- scheduling ----------------------------------------------------------

    @synchronized
    def schedule(
        self, *, surface_id: str, entity_kind: str, entity_key: str,
        publish_at: datetime | None, now: datetime | None = None,
    ) -> dict[str, Any]:
        """Arm a surface's own moment. `None` means "as soon as the next pass runs"."""

        self._ensure_publishable(entity_kind, entity_key)
        self._ensure_own_surface(surface_id, entity_kind, entity_key)
        row = self._ensure_record(surface_id, entity_kind, entity_key)
        if str(row["state"]) == STATE_CLAIMED:
            # The dispatcher is mid-send. Overwriting the row here used to turn
            # a second click into a second message in the channel.
            raise ValueError("surface publication is claimed: отправка уже идёт, дождитесь результата")
        moment = publish_at or (now or utc_now_naive())
        self.db.conn.execute(
            "UPDATE surface_publications SET state = ?, scheduled_at = ?, next_attempt_at = NULL, "
            "last_error = NULL, updated_at = ? "
            "WHERE surface_id = ? AND entity_kind = ? AND entity_key = ?",
            (STATE_SCHEDULED, moment.isoformat(), utc_now_naive().isoformat(),
             surface_id, entity_kind, entity_key),
        )
        self.db.conn.commit()
        return self.describe(surface_id, entity_kind, entity_key)

    @synchronized
    def unschedule(self, *, surface_id: str, entity_kind: str, entity_key: str) -> dict[str, Any]:
        """Disarm the moment. The state goes back to what the channel shows.

        A scheduled republication still has its message in the channel, so
        cancelling it returns the row to `published` -- with "retract" on
        offer -- rather than to `idle`, which would hide a live message behind
        a state that says nothing was ever sent.
        """

        row = self._record(surface_id, entity_kind, entity_key)
        if row is None or str(row["state"]) != STATE_SCHEDULED:
            raise ValueError("surface publication is not scheduled")
        restored = STATE_PUBLISHED if row["external_id"] else STATE_IDLE
        self.db.conn.execute(
            "UPDATE surface_publications SET state = ?, scheduled_at = NULL, updated_at = ? "
            "WHERE surface_id = ? AND entity_kind = ? AND entity_key = ?",
            (restored, utc_now_naive().isoformat(), surface_id, entity_kind, entity_key),
        )
        self.db.conn.commit()
        return self.describe(surface_id, entity_kind, entity_key)

    @synchronized
    def schedule_many(
        self, *, surface_ids: list[str], entity_kind: str, entity_key: str,
        publish_at: datetime | None, now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """The fan-out: one moment, several surfaces, one transaction.

        This is "синхронно" in the request. Delivery is still per surface -- a
        Telegram failure must not stop a Dzen or MAX publication of the same
        post -- so what is shared here is the intent and the moment, not the
        outcome.
        """

        return [
            self.schedule(
                surface_id=surface_id, entity_kind=entity_kind, entity_key=entity_key,
                publish_at=publish_at, now=now,
            )
            for surface_id in surface_ids
        ]

    # -- dispatch ------------------------------------------------------------

    @synchronized
    def _release_expired_claims(self, now: datetime) -> int:
        """Take back claims whose dispatch never came home, without retrying them.

        `next_attempt_at` is deliberately left NULL: this row is not eligible for
        the automatic retry that a transient failure gets. Someone has to look at
        the channel and say whether the post is there.
        """

        cutoff = (now - timedelta(seconds=self.settings.surface_claim_lease_seconds)).isoformat()
        cursor = self.db.conn.execute(
            "UPDATE surface_publications SET state = ?, last_error = ?, next_attempt_at = NULL, "
            "updated_at = ? WHERE state = ? AND claimed_at IS NOT NULL AND claimed_at <= ?",
            (STATE_FAILED,
             "отправка прервана: неизвестно, дошла ли публикация — проверьте канал вручную",
             now.isoformat(), STATE_CLAIMED, cutoff),
        )
        self.db.conn.commit()
        return cursor.rowcount or 0

    @synchronized
    def _claim(self, record_id: int, now: datetime) -> Any:
        """Compare-and-set a due row to `claimed`, or return None if someone won.

        The `WHERE` clause repeats the eligibility test rather than trusting the
        scan that selected the row: between the scan and here the lock has not
        been dropped today, but it will be the moment this class grows a second
        caller, and a claim that is only correct by accident is worse than no
        claim at all.
        """

        key = uuid.uuid4().hex
        cursor = self.db.conn.execute(
            """
            UPDATE surface_publications
            SET state = ?, claimed_at = ?, attempts = attempts + 1,
                idempotency_key = ?, updated_at = ?
            WHERE id = ?
              AND state IN (?, ?)
              AND (scheduled_at IS NULL OR scheduled_at <= ?)
              AND (next_attempt_at IS NULL OR next_attempt_at <= ?)
            """,
            (STATE_CLAIMED, now.isoformat(), key, now.isoformat(), record_id,
             STATE_SCHEDULED, STATE_FAILED, now.isoformat(), now.isoformat()),
        )
        self.db.conn.commit()
        if not cursor.rowcount:
            return None
        return self.db.conn.execute(
            "SELECT * FROM surface_publications WHERE id = ?", (record_id,)
        ).fetchone()

    @synchronized
    def _due_ids(self, now: datetime) -> list[int]:
        rows = self.db.conn.execute(
            """
            SELECT p.id FROM surface_publications p
            JOIN surface_accounts a ON a.surface_id = p.surface_id
            WHERE a.enabled = 1
              AND (
                    (p.state = ? AND p.scheduled_at IS NOT NULL AND p.scheduled_at <= ?)
                 OR (p.state = ? AND p.next_attempt_at IS NOT NULL AND p.next_attempt_at <= ?)
              )
            ORDER BY p.scheduled_at ASC, p.id ASC
            """,
            (STATE_SCHEDULED, now.isoformat(), STATE_FAILED, now.isoformat()),
        ).fetchall()
        return [int(row["id"]) for row in rows]

    @synchronized
    def _previous_receipt(self, record: Any) -> PublicationReceipt | None:
        """The message a republication has to take down first, if there is one."""

        if not record["external_id"]:
            return None
        try:
            followup_ids = json.loads(record["followup_ids_json"] or "[]")
        except json.JSONDecodeError:
            followup_ids = []
        return PublicationReceipt(
            external_id=str(record["external_id"]),
            external_url=str(record["external_url"] or "") or None,
            published_at=str(record["published_at"] or ""),
            followup_ids=tuple(str(item) for item in followup_ids if item),
        )

    @synchronized
    def _forget_message(self, record_id: int) -> None:
        """The channel no longer has this message; stop pointing at it."""

        self.db.conn.execute(
            "UPDATE surface_publications SET external_id = NULL, external_url = NULL, "
            "followup_ids_json = NULL, updated_at = ? WHERE id = ?",
            (utc_now_naive().isoformat(), record_id),
        )
        self.db.conn.commit()

    def _prepare_dispatch(self, record: Any) -> tuple[Any, Any, Any]:
        entity_kind = str(record["entity_kind"])
        entity_key = str(record["entity_key"])
        with self.db.lock:
            self._ensure_publishable(entity_kind, entity_key)
            # Invariant I-3, the second place: a row that pairs one owner's
            # material with another's channel is refused here, before the
            # publisher exists. Not retryable -- a retry would send it.
            owner = self.owner_of_material(entity_kind, entity_key)
            crossed = self.account_of_owner(str(record["surface_id"]), owner) is None
        if crossed:
            raise SurfaceError(
                "материал и поверхность принадлежат разным владельцам — публикация отменена"
            )
        account = self.account(str(record["surface_id"]))
        if account is None:
            raise SurfaceError("поверхность удалена")
        publisher = self._publisher(account)
        # The one place a payload becomes a message: a moderator channel's
        # showcase is created here if it has none yet, while this row is
        # claimed -- so no new token or switch-off can slip in before the send.
        payload = self.build_payload(
            account, str(record["entity_kind"]), str(record["entity_key"]), sending=True
        )
        self._ensure_level_p(account, payload)
        return account, publisher, payload

    def _ensure_level_p(self, account: Any, payload: SurfacePayload) -> None:
        """Level P on the payload that becomes the message (step DS-4.4b, invariant I-D10).

        Checked again here, for a post of v1 as for one of v2, against the
        registers as they are at the moment of sending -- not as they were at
        «Одобрить», and not trusting whatever built the payload: a source a
        register has excluded since, a name the message matches only
        doubtfully that the administrator has not decided on -- an adapted
        version may name someone its material does not -- or a footnote the
        text calls for and the payload lacks, and the message is not sent. A
        `SurfaceError`, so the publication fails without a retry: a retry
        would meet the same rule.
        """

        level = self.post_level()
        messenger = str(account["kind"]) in MESSENGER_KINDS
        register: RegisterFootnotes | None = None
        if level is not None:
            if level.excluded_sources(payload.source_links):
                raise SurfaceError(DISPATCH_SOURCE_EXCLUDED)
            material = mention_check.material_level(self.db, level, payload.entity_kind, payload.entity_key)
            texts = copy_texts(payload.body, payload.source_links, title=payload.title, messenger=messenger)
            if level.pending_in(texts, material):
                raise SurfaceError(DISPATCH_MENTION_PENDING)
            register = level.marking(material.marked)
        required = copy_marks(
            payload.body, payload.source_links, title=payload.title, messenger=messenger, register=register
        )
        if any(mark not in payload.policy_marks for mark in required):
            raise SurfaceError(DISPATCH_MARK_MISSING)

    @synchronized
    def _record_success(self, record_id: int, receipt: PublicationReceipt, content_hash: str, actor: str) -> None:
        now = utc_now_naive().isoformat()
        # A warning is a publication with a caveat -- the post is in the channel,
        # a follow-up is not -- so it is kept in `last_error` for the console to
        # show, without turning the state into a retry that would post twice.
        self.db.conn.execute(
            "UPDATE surface_publications SET state = ?, published_at = ?, external_id = ?, "
            "external_url = ?, last_error = ?, next_attempt_at = NULL, claimed_at = NULL, "
            "content_hash = ?, followup_ids_json = ?, updated_at = ? WHERE id = ?",
            (STATE_PUBLISHED, now, receipt.external_id, receipt.external_url or "",
             receipt.warning or None, content_hash,
             json.dumps(list(receipt.followup_ids)), now, record_id),
        )
        self.db.conn.commit()
        record_event(
            self.db, EVENT_SURFACE_PUBLISHED, OUTCOME_SUCCESS, account_id=actor,
            reason=(receipt.warning or receipt.detail)[:200], payload={"record_id": record_id},
        )

    @synchronized
    def _record_failure(self, record_id: int, message: str, *, retryable: bool, actor: str) -> None:
        row = self.db.conn.execute(
            "SELECT attempts FROM surface_publications WHERE id = ?", (record_id,)
        ).fetchone()
        attempts = int(row["attempts"]) if row is not None else 1
        now = utc_now_naive()
        next_attempt = None
        if retryable and attempts < self.settings.surface_max_attempts:
            delay = min(
                self.settings.surface_retry_base_seconds * (2 ** max(attempts - 1, 0)),
                3600,
            )
            next_attempt = (now + timedelta(seconds=delay)).isoformat()
        self.db.conn.execute(
            "UPDATE surface_publications SET state = ?, last_error = ?, next_attempt_at = ?, "
            "claimed_at = NULL, updated_at = ? WHERE id = ?",
            (STATE_FAILED, message[:500], next_attempt, now.isoformat(), record_id),
        )
        self.db.conn.commit()
        record_event(
            self.db, EVENT_SURFACE_FAILED, OUTCOME_FAILURE, account_id=actor,
            reason=message[:200], payload={"record_id": record_id, "retry_at": next_attempt or ""},
        )

    def dispatch_one(self, record_id: int, now: datetime | None = None, actor: str = "scheduler") -> dict[str, Any]:
        """Claim, deliver, record -- with the lock held only for the first and last."""

        moment = now or utc_now_naive()
        record = self._claim(record_id, moment)
        if record is None:
            return {"record_id": record_id, "state": "skipped"}

        try:
            _account, publisher, payload = self._prepare_dispatch(record)
            rendered = publisher.render(payload)
            # A republication replaces the message already in the channel: the
            # old one is taken down before the new one goes out, so the channel
            # never shows two versions of one post. Past the surface's window
            # the old message cannot be removed by the bot; the new one still
            # goes out -- that is what the moderator asked for -- and the
            # publication says so, so someone removes the old one by hand.
            # Not for a text over the surface's limit: `publish` refuses it
            # before the network, and taking the old message down first left
            # the channel with neither version and the row without its
            # message. The old one stays; the refusal is the surface's own.
            warning = ""
            previous = self._previous_receipt(record)
            if previous is not None and not rendered.over_budget:
                try:
                    publisher.retract(previous)
                except SurfaceError as exc:
                    warning = f"прежнее сообщение не удалено ({exc}) — удалите его в канале вручную"
                self._forget_message(int(record["id"]))
            receipt = publisher.publish(
                rendered, idempotency_key=str(record["idempotency_key"] or "")
            )
            receipt.published_at = utc_now_naive().isoformat()
            if warning:
                receipt.warning = "; ".join(part for part in (warning, receipt.warning) if part)
        except TransientSurfaceError as exc:
            self._record_failure(record_id, str(exc), retryable=True, actor=actor)
            return {"record_id": record_id, "state": STATE_FAILED, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001 - one surface must not stop the others
            self._record_failure(record_id, str(exc), retryable=False, actor=actor)
            return {"record_id": record_id, "state": STATE_FAILED, "error": str(exc)}

        digest = hashlib.sha256(rendered.text.encode("utf-8")).hexdigest()
        self._record_success(record_id, receipt, digest, actor)
        return {
            "record_id": record_id,
            "state": STATE_PUBLISHED,
            "external_url": receipt.external_url or "",
        }

    def dispatch_due(self, now: datetime | None = None) -> list[dict[str, Any]]:
        """Every surface publication whose moment has come.

        Called by the `surface_dispatch` job of `SchedulerRuntime`, on its own
        thread, **not** from `run_scheduler_tick`: a tick holds the generator
        lock for the length of a generation, and a Telegram round trip has no
        business waiting for a digest to be written. Nothing here runs under
        `db.lock` either -- `tests/test_surface_lock_contention.py`.
        """

        if not self.settings.surfaces_enabled:
            return []
        moment = now or utc_now_naive()
        self._release_expired_claims(moment)
        return [self.dispatch_one(record_id, moment) for record_id in self._due_ids(moment)]

    def recall_request(self, request_id: str) -> dict[str, Any] | None:
        """The answer already given to this `request_id`, if any."""

        if not request_id:
            return None
        with self._recent_requests_lock:
            return self._recent_requests.get(request_id)

    def remember_request(self, request_id: str, answer: dict[str, Any]) -> None:
        if not request_id:
            return
        with self._recent_requests_lock:
            self._recent_requests[request_id] = answer
            self._recent_requests.move_to_end(request_id)
            while len(self._recent_requests) > 256:
                self._recent_requests.popitem(last=False)

    def publish_now(
        self, *, surface_id: str, entity_kind: str, entity_key: str, actor: str,
    ) -> dict[str, Any]:
        """The console's "Опубликовать" for one surface: arm it and send it now."""

        self.schedule(
            surface_id=surface_id, entity_kind=entity_kind, entity_key=entity_key,
            publish_at=utc_now_naive(),
        )
        with self.db.lock:
            record = self._record(surface_id, entity_kind, entity_key)
        outcome = self.dispatch_one(int(record["id"]), actor=actor)
        result = self.describe(surface_id, entity_kind, entity_key)
        result["dispatch"] = outcome
        return result

    def retract(self, *, surface_id: str, entity_kind: str, entity_key: str, actor: str) -> dict[str, Any]:
        with self.db.lock:
            account = self.account(surface_id)
            record = self._record(surface_id, entity_kind, entity_key)
            if account is None or record is None:
                raise ValueError("surface publication not found")
            if str(record["state"]) != STATE_PUBLISHED:
                raise ValueError("surface publication is not published")
            publisher = self._publisher(account)
            receipt = self._previous_receipt(record) or PublicationReceipt(external_id="")

        publisher.retract(receipt)

        with self.db.lock:
            # The identifiers go with the message: a later publication of this
            # row must not try to take down what is already gone.
            self.db.conn.execute(
                "UPDATE surface_publications SET state = ?, external_id = NULL, external_url = NULL, "
                "followup_ids_json = NULL, updated_at = ? WHERE id = ?",
                (STATE_RETRACTED, utc_now_naive().isoformat(), int(record["id"])),
            )
            self.db.conn.commit()
            record_event(
                self.db, EVENT_SURFACE_RETRACTED, OUTCOME_SUCCESS, account_id=actor,
                payload={"surface_id": surface_id, "entity_key": entity_key},
            )
            return self.describe(surface_id, entity_kind, entity_key)

    # -- the Dzen feed -------------------------------------------------------

    @synchronized
    def dzen_feed_rows(self, surface_id: str) -> list[tuple[Any, str, str]]:
        rows = self.db.conn.execute(
            """
            SELECT entity_kind, entity_key, published_at
            FROM surface_publications
            WHERE surface_id = ? AND state = ?
            ORDER BY published_at DESC
            LIMIT ?
            """,
            (surface_id, STATE_PUBLISHED, self.settings.dzen_feed_max_items),
        ).fetchall()
        return [(row, str(row["entity_kind"]), str(row["entity_key"])) for row in rows]

    @synchronized
    def dzen_account(self, token: str = "") -> Any:
        """The enabled Dzen surface whose feed token matches the requested path.

        A mismatched token is not an authorization failure -- the feed is public
        by necessity, since Dzen fetches it unauthenticated -- it is simply not
        this surface's address, and the caller turns it into a 404.
        """

        rows = self.db.conn.execute(
            "SELECT * FROM surface_accounts WHERE kind = 'dzen' AND enabled = 1"
        ).fetchall()
        for row in rows:
            try:
                stored = (self._secrets(row).get("feed_token") or "").strip()
            except (SurfaceError, SurfaceSecretError):
                continue
            if stored == token.strip():
                return row
        return None
