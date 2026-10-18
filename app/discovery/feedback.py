"""The sources of a draft written from a pool, on the desk: what each one is, the owner's marks, what they change (step DS-4.2).

`docs/discovery/stage2/plan.md` §2.3 (`discovery_feedback`), §2.5 (I-D1, I-D7),
§3 step 4.2; decision R-D24; FB-01 ... FB-09 of `docs/discovery/02-product.md`;
`12-topic-intake-ux.md` U2 (г); `05-ranking.md` §3.7, §6.3; change
`discovery-feedback-v1`. `FeedbackDesk` is the facade's collaborator
(`AINewsService.discovery_feedback`).

**The field `discovery` of the desk** (`draft_view`) -- only for a draft the
pool of a run wrote (its metadata names the run, `discovery_run_id`) and only
while its owner's effective mode is `live`: a draft of v1, and a draft of a
pool whose owner is no longer in `live`, keep the desk they always had
(`None`), and `source_links` never changes. For each source of the draft, by
its address: the site, how old the news is, its language (FB-01); how many
more sources the run found of the same story; «почему» -- the codes the
ranking wrote (`features.why`, step DS-3.3): the grade, the aspect of the brief
as the owner wrote it, at most two signals (`05` §3.7: no number like «0,73»,
no words of a model); whether the site is outside the topic's catalogue, or
excluded; and the owner's mark in force on the address. A source of the open
web is never more than its address, its site and those codes here: the title
the desk shows is `source_links`', and no text of a source enters this field
(I-D7). The pool is read with its run and its owner checked (ADR-D03 item 5);
a pool gone -- fourteen days, a lost search file -- leaves the addresses, the
sites and the marks.

**The owner's actions** -- each on a source of their own draft, another
owner's draft does not exist for the asker (I-D1, FB-06): `404 not_found`:

- «Не по теме…» with one of FB-03's six reasons (`mark`); «Другое…» may carry
  up to 200 characters of the owner's words. One mark in force on an address
  of an issue (the database's partial index): every draft of the day that
  carries the source shows it; «Отменить» (`withdraw`) writes who and when,
  the row stays -- the marks are kept for good (plan §2.3);
- «Исключить сайт…» (`exclude`) -- the catalogue's own action
  (`CatalogDesk.exclude_site`), from the run's topic or the whole niche; a row
  here says which source of which draft asked for it;
- «Добавить в каталог» (`add_to_catalog`) for a site outside the catalogue --
  «Добавить свой» of the catalogue with the source's site;
- «Перегенерировать без отмеченных» (`regeneration_without`): the addresses a
  regeneration from the same pool leaves out -- those marked in force on the
  issue, and those of a site excluded since -- for `DiscoveryDesk.regenerate`;
  no search (COST-02, FB-09).

Every action needs the owner's effective `live` (`discovery_not_live`
otherwise) and a draft of a pool (`discovery_not_pool_draft`).

**What the marks change** (R-D24), only in the selection of their owner's
next runs -- never another owner's (I-D1): an excluded site at once, by the
catalogue's rule -- nothing of it is fetched or kept for the topic (step 2.8);
«не по теме» and «ненадёжный источник» lower the trust of a site, feature A of
the formula (`05` §3.2, §6.3), from the sixth address of the site marked so by
its owner (`trusted`); the other four reasons are the owner's labels for the
weights of a later stage, which change nothing before an owner has 200 of them
(R-D24) -- and nothing in this stage learns weights at all.

**Locks.** Everything here runs on a request's thread with no service lock
held: `db.lock` and the search file's lock are taken one after the other,
never one inside the other, and the catalogue takes its own.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from app.discovery import modes
from app.discovery import ranking as rk
from app.discovery.brief import NICHE_SLUG
from app.discovery.catalog import CHECKED_STATES, KIND_CATALOG, CatalogSource, host_matches
from app.discovery.desk import META_RUN, NOT_LIVE_DETAIL, POOL_GONE_DETAIL, entry_language
from app.discovery.feeds import host_of
from app.discovery.runs import DayRun
from app.discovery.store import POOL_STATES, PoolEntry, read_pool
from app.material import normalize_source_links, parse_metadata
from app.time_utils import utc_now_naive

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.service import AINewsService

logger = logging.getLogger(__name__)

# What a row of `discovery_feedback` is (`kind`).
KIND_OFF_TOPIC = "off_topic"
KIND_EXCLUDE_SITE = "exclude_site"
KIND_CATALOG_ADD = "catalog_add"
# The six reasons of «Не по теме…» (FB-03; `12` U2 (г)), in the menu's order.
REASONS = ("off_topic", "outdated", "advertising", "duplicate", "unreliable", "other")
REASON_OTHER = "other"
# The owner's words of «Другое…» (`12` U2 (г)): a field of 200 characters.
NOTE_MAX_CHARS = 200
# Where «Исключить сайт…» excludes the site: the run's topic, or every topic of the niche.
SCOPE_TOPIC = "topic"
SCOPE_NICHE = "niche"
SCOPES = (SCOPE_TOPIC, SCOPE_NICHE)

# R-D24: «не по теме» changes the trust of a site from six marks of its owner
# on it; `05` §6.3 counts «не по теме» and «ненадёжный источник» there -- the
# two reasons that speak of the site rather than of one piece (an outdated
# piece, an advertisement, a repeat of a story). Each address counts once,
# however many issues showed it. The trust is the posterior of a beta prior
# of strength `TRUST_STRENGTH` around the tier's prior (`05` §6.3), every
# address marked one failure; nothing in this stage counts a success.
TRUST_MARKS_MIN = 6
TRUST_STRENGTH = 10
TRUST_REASONS = ("off_topic", "unreliable")
# «свежее» among the signals of «почему»: published within these hours of the run's cutoff.
FRESH_HOURS = 12

# The signals of «почему», at most two a source, in this order (`05` §3.7).
SIGNAL_FIRST_HAND = "first_hand"
SIGNAL_FRESH = "fresh"
SIGNAL_TOP_UP = "top_up"
SIGNAL_LANGUAGE_FILLED = "language_filled"
SIGNALS_MAX = 2
# The grades the ranking writes into `features.why.grade` that a source of an issue can carry.
GRADES = ("main", "on_topic", "model_unavailable")
# The catalogue's word on a source's site, for the desk: in it (or on its way in), or not.
CATALOG_IN = "in"
CATALOG_OUT = "out"

# The refusals, each with its code in `app/api/errors.py`.
NOT_POOL_DRAFT_DETAIL = "discovery sources are only on a draft written from the search"
NOTHING_MARKED_DETAIL = "no source of the draft is marked"
MARK_INVALID = "source mark is invalid"
NOTE_WITHOUT_OTHER = f"{MARK_INVALID}: the owner's words go with the reason other alone"
DRAFT_NOT_FOUND = "draft not found"
SOURCE_NOT_FOUND = "source not found"
MARK_NOT_FOUND = "mark not found"


@dataclass(frozen=True, slots=True)
class DraftSources:
    """A draft of a pool as the actions read it: its owner, its run, its sources' addresses and the issue they are of."""

    draft_id: str
    owner: str
    state: str
    run: DayRun
    urls: tuple[str, ...]

    @property
    def post_date(self) -> str:
        return self.run.post_date

    @property
    def topic(self) -> str:
        return self.run.topic_slug


@dataclass(frozen=True, slots=True)
class Mark:
    """A mark in force -- «Не по теме…» with its reason -- as the desk shows it."""

    id: int
    url: str
    reason: str
    note: str | None
    created_at: str

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id, "reason": self.reason, "note": self.note, "at": self.created_at}


# --- R-D24: the trust of a site ---------------------------------------------------------------------


def trusted(prior: float, marks: int) -> float:
    """Feature A of a site: its tier's prior, lowered once its owner marked six of its addresses (R-D24).

    The posterior mean of `Beta(prior * m, (1 - prior) * m + marks)`, m =
    `TRUST_STRENGTH` (`05` §6.3): six marks take an unknown site from 0.5 to
    0.31 and a first-hand one from 0.85 to 0.53 -- no longer the lead's tier.
    Fewer than six change nothing.
    """

    if marks < TRUST_MARKS_MIN:
        return prior
    alpha = prior * TRUST_STRENGTH
    beta = (1.0 - prior) * TRUST_STRENGTH + marks
    return alpha / (alpha + beta)


# --- the view of a draft -----------------------------------------------------------------------------


def _moment(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None
    if moment is not None and moment.tzinfo is not None:
        moment = moment.astimezone(UTC).replace(tzinfo=None)
    return moment


def _hours(later: datetime, earlier: datetime) -> float:
    return (later - earlier).total_seconds() / 3600


class FeedbackDesk:
    """The sources of a draft of a pool: the desk's field `discovery`, the owner's marks and what they change."""

    def __init__(self, service: AINewsService) -> None:
        self.service = service

    @property
    def db(self):
        return self.service.db

    def clock(self) -> datetime:
        return utc_now_naive()

    # --- R-D24 -----------------------------------------------------------------------------------

    def site_marks(self, owner: str) -> dict[str, int]:
        """How many addresses of each site the owner marked «не по теме» or «ненадёжный источник», in force (R-D24).

        The owner's own marks alone: another owner's say nothing of this one's
        selection (I-D1). Read under `db.lock` and released.
        """

        reasons = ", ".join("?" for _ in TRUST_REASONS)
        with self.db.lock:
            rows = self.db.conn.execute(
                "SELECT source_host, COUNT(DISTINCT source_url) AS marked FROM discovery_feedback "
                f"WHERE account_id = ? AND kind = ? AND withdrawn_at IS NULL AND reason IN ({reasons}) "
                "GROUP BY source_host",
                (owner, KIND_OFF_TOPIC, *TRUST_REASONS),
            ).fetchall()
        return {str(row["source_host"]): int(row["marked"]) for row in rows}

    def trust_of(self, owner: str) -> Callable[[str, float], float]:
        """Feature A as the owner's marks leave it: `(site, the tier's prior) -> trust`, the marks read once (R-D24).

        What the ranking of the owner's run asks of every candidate's site
        (`RunScoring._authority`); a site the owner marked on fewer than six
        addresses keeps its prior.
        """

        marked = self.site_marks(owner)

        def trust(host: str, prior: float) -> float:
            return trusted(prior, marked.get(host, 0))

        return trust

    # --- reading a draft ---------------------------------------------------------------------------

    def _run_of(self, owner: str, metadata: Mapping[str, Any]) -> DayRun | None:
        """The run a draft names, when it is the owner's: another owner's run is no pool of this draft (I-D1)."""

        run_id = str(metadata.get(META_RUN) or "")
        run = self.service.runs.run(run_id) if run_id else None
        return run if run is not None and run.account_id == owner else None

    def draft_sources(self, owner: str, draft_id: str) -> DraftSources:
        """The owner's draft of a pool, for an action: refused -- `ValueError` with the reason -- before anything is written.

        Another owner's draft, or none: `draft not found`, 404 (I-D1). Not in
        the effective `live`: `discovery_not_live`. A draft of v1:
        `discovery_not_pool_draft`.
        """

        with self.db.lock:
            row = self.db.conn.execute(
                "SELECT draft_id, owner_account_id, state, metadata_json, source_links_json FROM post_drafts WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
        if row is None or (row["owner_account_id"] or self.service.admin_account_id) != owner:
            raise ValueError(DRAFT_NOT_FOUND)
        if modes.mode_for(self.service, owner) != modes.MODE_LIVE:
            raise ValueError(NOT_LIVE_DETAIL)
        run = self._run_of(owner, parse_metadata(row["metadata_json"]))
        if run is None:
            raise ValueError(NOT_POOL_DRAFT_DETAIL)
        return DraftSources(
            draft_id=str(row["draft_id"]),
            owner=owner,
            state=str(row["state"]),
            run=run,
            urls=tuple(self._urls(row["source_links_json"])),
        )

    @staticmethod
    def _urls(value: str | None) -> list[str]:
        try:
            raw = json.loads(value or "[]")
        except ValueError:
            return []
        return [str(link["url"]) for link in normalize_source_links(raw)]

    def _pool(self, run: DayRun) -> list[PoolEntry] | None:
        """The run's pool for its owner, checked in the main database first (ADR-D03 item 5); `None` once it is gone.

        A search file that cannot be read -- damaged, half-moved by the
        operator (plan §4) -- reads as a pool gone: the desk lists every
        draft, of v1 too, rather than none, and a regeneration without the
        marked is refused with `discovery_pool_gone`.
        """

        if run.state not in POOL_STATES:
            return None
        try:
            return read_pool(self.db, self.service.discovery_store, run_id=run.run_id, account_id=run.account_id)
        except sqlite3.DatabaseError:
            logger.warning("discovery feedback: the pool of a run could not be read; it reads as gone", exc_info=True)
            return None

    def marks(self, owner: str, post_date: str, topic: str) -> dict[str, Mark]:
        """The marks in force on the addresses of an owner's issue, by address."""

        with self.db.lock:
            rows = self.db.conn.execute(
                "SELECT id, source_url, reason, note, created_at FROM discovery_feedback "
                "WHERE account_id = ? AND post_date = ? AND topic_slug = ? AND kind = ? AND withdrawn_at IS NULL",
                (owner, post_date, topic, KIND_OFF_TOPIC),
            ).fetchall()
        return {
            str(row["source_url"]): Mark(int(row["id"]), str(row["source_url"]), str(row["reason"]), row["note"], str(row["created_at"]))
            for row in rows
        }

    def _catalog(self, owner: str, topic: str) -> tuple[list[str], frozenset[str]]:
        """The sites of the topic's catalogue -- the niche's too -- checked or on their way in; the sites excluded."""

        catalog = self.service.source_catalog
        slugs = (topic,) if topic == NICHE_SLUG else (topic, NICHE_SLUG)
        rows: list[CatalogSource] = catalog.rows(owner, slugs, kind=KIND_CATALOG)
        return [row.host for row in rows if row.state in CHECKED_STATES], catalog.excluded_hosts(owner, topic)

    def _aspects(self, run: DayRun) -> list[tuple[str, str]]:
        """The aspects of the brief the run searched by, in its own numbering (`include`, 1-based)."""

        version = self.service.briefs.version(run.account_id, run.topic_slug, run.brief_version)
        include = version.brief.get("include") if version is not None else None
        return [
            (str(entry.get("text_ru") or ""), str(entry.get("text_en") or ""))
            for entry in include or []
            if isinstance(entry, Mapping)
        ]

    def draft_view(self, row: Any, *, regenerate_allowed: bool = False) -> dict[str, Any] | None:
        """The field `discovery` of a draft as the desk reads it, or `None`: a draft of v1, an owner not in `live`.

        `row` -- the draft's row with `owner_account_id`, `metadata_json` and
        `source_links_json`; `regenerate_allowed` -- whether the draft's state
        lets it be regenerated at all.
        """

        keys = set(row.keys())
        owner = (row["owner_account_id"] if "owner_account_id" in keys else None) or self.service.admin_account_id
        if owner is None:
            return None
        metadata = parse_metadata(row["metadata_json"] if "metadata_json" in keys else None)
        if not metadata.get(META_RUN) or modes.mode_for(self.service, owner) != modes.MODE_LIVE:
            return None
        run = self._run_of(owner, metadata)
        if run is None:
            return None
        return self._view(owner, run, self._urls(row["source_links_json"]), regenerate_allowed=regenerate_allowed)

    def view_of(self, sources: DraftSources) -> dict[str, Any]:
        """The field `discovery` of a draft an action was taken on, its state's regeneration asked anew."""

        allowed = "regenerate" in self.service.actions_for_state(self.service.normalize_state(sources.state))
        return self._view(sources.owner, sources.run, list(sources.urls), regenerate_allowed=allowed)

    def _view(self, owner: str, run: DayRun, urls: Sequence[str], *, regenerate_allowed: bool) -> dict[str, Any]:
        pool = self._pool(run)
        by_url = {entry.url: entry for entry in pool or []}
        catalogued, excluded = self._catalog(owner, run.topic_slug)
        marks = self.marks(owner, run.post_date, run.topic_slug)
        lowered = self.site_marks(owner)
        aspects = self._aspects(run) if pool is not None else []
        now = self.clock()
        window = selection_window(run)
        sources = []
        dropped = 0
        for url in urls:
            entry = by_url.get(url)
            host = entry.host if entry is not None and entry.host else (host_of(url) or "")
            site_excluded = bool(host) and host_matches(host, excluded)
            mark = marks.get(url)
            if mark is not None or site_excluded:
                dropped += 1
            sources.append(
                {
                    "url": url,
                    "host": host,
                    "language": entry_language(entry) if entry is not None else None,
                    "age_hours": _age(entry, now),
                    "story_more": _story_more(entry),
                    "why": _why(entry, aspects, run),
                    "catalog": CATALOG_IN if host and host_matches(host, catalogued) else CATALOG_OUT,
                    "site_excluded": site_excluded,
                    # R-D24 seen (FB-07): the owner's marks that lower the site's trust; six and more lower it.
                    "site_marks": lowered.get(host, 0),
                    "mark": mark.as_dict() if mark is not None else None,
                }
            )
        return {
            "run_id": run.run_id,
            "attempt": run.attempt,
            "topic": run.topic_slug,
            "post_date": run.post_date,
            "pool": pool is not None,
            "window_hours": window,
            "sources": sources,
            "marked": dropped,
            "can_regenerate_without": bool(regenerate_allowed and pool is not None and dropped),
        }

    # --- the owner's actions -------------------------------------------------------------------

    def _source(self, sources: DraftSources, url: str) -> str:
        """An address of the draft's sources, as the draft links it; another one is no source of it (404)."""

        address = str(url or "").strip()
        if address not in sources.urls:
            raise ValueError(SOURCE_NOT_FOUND)
        return address

    def _entry(self, sources: DraftSources, url: str) -> PoolEntry | None:
        pool = self._pool(sources.run)
        return next((entry for entry in pool or [] if entry.url == url), None)

    def _insert(
        self,
        sources: DraftSources,
        url: str,
        host: str,
        *,
        kind: str,
        actor: str,
        story_id: str | None = None,
        reason: str | None = None,
        note: str | None = None,
        scope: str | None = None,
    ) -> int:
        """Under `db.lock`: one row of the journal of an action; committed. Its id."""

        cursor = self.db.conn.execute(
            """
            INSERT INTO discovery_feedback(
              account_id, draft_id, run_id, post_date, topic_slug, brief_version, source_url, source_host, story_id,
              kind, reason, note, scope, created_by, created_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sources.owner, sources.draft_id, sources.run.run_id, sources.post_date, sources.topic,
                sources.run.brief_version, url, host, story_id, kind, reason, note, scope, actor,
                self.clock().isoformat(),
            ),
        )
        self.db.conn.commit()
        return int(cursor.lastrowid or 0)

    def mark(self, owner: str, draft_id: str, url: str, reason: str, *, note: str | None, actor: str) -> DraftSources:
        """«Не по теме…» with its reason on a source of the owner's draft; the first mark in force on its address stands.

        A second mark of the same address of the issue -- another tab, a
        draft of the same day -- changes nothing: «Отменить» first.
        """

        if reason not in REASONS:
            raise ValueError(f"{MARK_INVALID}: the reason must be one of {', '.join(REASONS)}")
        words = " ".join(str(note or "").split()) or None
        if words is not None and reason != REASON_OTHER:
            raise ValueError(NOTE_WITHOUT_OTHER)
        if words is not None and len(words) > NOTE_MAX_CHARS:
            raise ValueError(f"{MARK_INVALID}: the note must be at most {NOTE_MAX_CHARS} characters")
        sources = self.draft_sources(owner, draft_id)
        address = self._source(sources, url)
        entry = self._entry(sources, address)
        host = entry.host if entry is not None and entry.host else (host_of(address) or "")
        with self.db.lock:
            if address in self._marks_locked(sources):
                return sources
            try:
                self._insert(
                    sources, address, host, kind=KIND_OFF_TOPIC, actor=actor,
                    story_id=entry.story_id if entry is not None else None, reason=reason, note=words,
                )
            except sqlite3.IntegrityError:
                # A mark of the same address written a moment before, through another request.
                self.db.conn.rollback()
        return sources

    def _marks_locked(self, sources: DraftSources) -> set[str]:
        rows = self.db.conn.execute(
            "SELECT source_url FROM discovery_feedback WHERE account_id = ? AND post_date = ? AND topic_slug = ? "
            "AND kind = ? AND withdrawn_at IS NULL",
            (sources.owner, sources.post_date, sources.topic, KIND_OFF_TOPIC),
        ).fetchall()
        return {str(row["source_url"]) for row in rows}

    def withdraw(self, owner: str, draft_id: str, mark_id: int, *, actor: str) -> DraftSources:
        """«Отменить»: the mark stops counting; its row stays, with who withdrew it and when. A mark withdrawn already -- nothing.

        A mark of another owner, of another issue, or none: `mark not found`, 404.
        """

        sources = self.draft_sources(owner, draft_id)
        with self.db.lock:
            row = self.db.conn.execute(
                "SELECT id, withdrawn_at FROM discovery_feedback WHERE id = ? AND account_id = ? AND post_date = ? "
                "AND topic_slug = ? AND kind = ?",
                (int(mark_id), owner, sources.post_date, sources.topic, KIND_OFF_TOPIC),
            ).fetchone()
            if row is None:
                raise ValueError(MARK_NOT_FOUND)
            if row["withdrawn_at"] is None:
                self.db.conn.execute(
                    "UPDATE discovery_feedback SET withdrawn_at = ?, withdrawn_by = ? WHERE id = ? AND withdrawn_at IS NULL",
                    (self.clock().isoformat(), actor, int(row["id"])),
                )
                self.db.conn.commit()
        return sources

    def exclude(self, owner: str, draft_id: str, url: str, scope: str, *, actor: str) -> tuple[DraftSources, CatalogSource, int]:
        """«Исключить сайт…» of a source: the catalogue's exclusion of its site from the run's topic or the niche (FB-04).

        The rule is the catalogue's row (`CatalogDesk.exclude_site`), which the
        catalogue's window shows and cancels (FB-07); the row here says which
        source of which draft asked for it. The excluded row and how many
        sources of the catalogue left.
        """

        if scope not in SCOPES:
            raise ValueError(f"{MARK_INVALID}: the scope must be one of {', '.join(SCOPES)}")
        sources = self.draft_sources(owner, draft_id)
        address = self._source(sources, url)
        entry = self._entry(sources, address)
        host = entry.host if entry is not None and entry.host else (host_of(address) or "")
        if not host:
            raise ValueError("catalog address must be a site's address: a domain name, with a path for a section")
        excluded, left = self.service.source_catalog.exclude_site(
            owner, sources.topic, host, niche=scope == SCOPE_NICHE, actor=actor
        )
        with self.db.lock:
            self._insert(
                sources, address, host, kind=KIND_EXCLUDE_SITE, actor=actor,
                story_id=entry.story_id if entry is not None else None, scope=scope,
            )
        return sources, excluded, left

    def add_to_catalog(self, owner: str, draft_id: str, url: str, *, actor: str) -> tuple[DraftSources, CatalogSource, bool]:
        """«Добавить в каталог»: the source's site, as «Добавить свой» of the catalogue takes it, for the run's topic.

        The catalogue's limits and refusals hold (R-D21): ten additions a day,
        forty sources, no site the policy or the owner excluded. The row, and
        whether it was new; a site already there is no addition.
        """

        sources = self.draft_sources(owner, draft_id)
        address = self._source(sources, url)
        entry = self._entry(sources, address)
        host = entry.host if entry is not None and entry.host else (host_of(address) or "")
        if not host:
            raise ValueError("catalog address must be a site's address: a domain name, with a path for a section")
        scheme = "http" if address.lower().startswith("http://") else "https"
        catalog = self.service.source_catalog
        slug = catalog.require_topic(owner, sources.topic)
        source, added = catalog.add_source(owner, slug, f"{scheme}://{host}/", actor=actor)
        if added:
            with self.db.lock:
                self._insert(
                    sources, address, host, kind=KIND_CATALOG_ADD, actor=actor,
                    story_id=entry.story_id if entry is not None else None,
                )
        return sources, source, added

    def regeneration_without(self, owner: str, draft_id: str) -> frozenset[str]:
        """«Перегенерировать без отмеченных»: what a regeneration from the same pool leaves out (FB-09).

        Every address of the issue with a mark in force -- of this draft or an
        earlier one of the day, so a source marked once does not come back from
        the pool's reserve -- and the addresses of the pool on a site excluded
        since. Refused: no source of this draft among them
        (`discovery_nothing_marked`); the pool gone (`discovery_pool_gone`).
        """

        sources = self.draft_sources(owner, draft_id)
        pool = self._pool(sources.run)
        if pool is None:
            raise ValueError(POOL_GONE_DETAIL)
        _catalogued, excluded = self._catalog(owner, sources.topic)
        marked = set(self.marks(owner, sources.post_date, sources.topic))
        hosts = {entry.url: entry.host for entry in pool}
        without = {
            url for url in {*marked, *hosts, *sources.urls}
            if url in marked or host_matches(hosts.get(url) or host_of(url) or "", excluded)
        }
        if not without & set(sources.urls):
            raise ValueError(NOTHING_MARKED_DETAIL)
        return frozenset(without)


# --- the codes of a source ------------------------------------------------------------------------------


def selection_window(run: DayRun) -> int:
    """The window of the owner's profile the run selected by, in hours: what «старше N ч» says a source is past."""

    selection = run.params.get("selection")
    value = selection.get("window_hours") if isinstance(selection, Mapping) else None
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return rk.DEFAULT_WINDOW_HOURS


def _age(entry: PoolEntry | None, now: datetime) -> int | None:
    """How many whole hours ago the source was published, by its page; `None` when its date is not known."""

    if entry is None:
        return None
    published = _moment(entry.published_at)
    if published is None:
        return None
    return max(int(_hours(now, published)), 0)


def _story_more(entry: PoolEntry | None) -> int:
    """How many more sources the run found of the source's story: «ещё N о том же» (FB-01)."""

    why = entry.features.get("why") if entry is not None else None
    size = why.get("story_size") if isinstance(why, Mapping) else None
    if isinstance(size, int) and not isinstance(size, bool) and size > 1:
        return size - 1
    return 0


def _why(entry: PoolEntry | None, aspects: Sequence[tuple[str, str]], run: DayRun) -> dict[str, Any] | None:
    """«Почему» from the ranking's codes (`features.why`, `05` §3.7): the grade, the brief's aspect, two signals at most.

    The aspect is the owner's own words in their brief, never a source's;
    nothing of a model's text and no number of the formula.
    """

    if entry is None:
        return None
    why = entry.features.get("why")
    why = why if isinstance(why, Mapping) else {}
    grade = why.get("grade") if why.get("grade") in GRADES else None
    aspect = None
    for number in why.get("aspects") or []:
        if isinstance(number, int) and not isinstance(number, bool) and 1 <= number <= len(aspects):
            ru, en = aspects[number - 1]
            if ru or en:
                aspect = {"ru": ru, "en": en}
                break
    signals = []
    if why.get("tier") == "first_hand":
        signals.append(SIGNAL_FIRST_HAND)
    published = _moment(entry.published_at)
    cutoff = run.cutoff_at or run.generate_at
    if published is not None and cutoff is not None and why.get("date") != "unknown" and _hours(cutoff, published) <= FRESH_HOURS:
        signals.append(SIGNAL_FRESH)
    if entry.features.get("round"):
        signals.append(SIGNAL_TOP_UP)
    if why.get("language_filled"):
        signals.append(SIGNAL_LANGUAGE_FILLED)
    return {
        "grade": grade,
        "aspect": aspect,
        "signals": signals[:SIGNALS_MAX],
        "window_extended": bool(why.get("window_extended")),
    }
