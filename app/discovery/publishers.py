"""The publisher's refusal: a site out of the service's reach, and nothing of it kept (step DS-2.8).

The crawler's page promises it (`/bot`, `bot.contact.*` of `app/static/landing.i18n.js`):
a publisher who writes is excluded and the stored texts of their pages are
deleted -- `docs/discovery/07-topic-policy.md` §2.2 item 8, decision R-D7. The
administrator enters the site into the manual register of the policy
(`policy_denylist`, register `manual`) by a route of theirs (`admin_auth`, an
event in the security journal, `app/api/discovery.py`), and at once:

- **level S refuses it** from the next pass on: a pass of the fetcher reads the
  registers' index when it starts (`Fetcher.for_service`), the cached entries
  of a feed are served through today's index (`app/discovery/feeds.py`), the
  search client reads its gates again at once (`index_changed`) and drops
  results on the site at gate Q6, a run's cutoff asks level S of every
  candidate -- and the fetcher refuses a page of it whatever brought the
  address;
- **the search file forgets the site** (`DiscoveryStore.drop_site`, after the
  pattern of `drop_material`): its texts, its candidates in every run, the
  cached feeds that carried its entries, its `robots.txt`; its addresses in
  `fetch_log` keep their hash alone, as a page level S refused does (gate Q6);
- **every owner's catalogue lets it go**: its sources are `refused` with
  `excluded_address` now rather than at their next check.

A pass of the job under way when the refusal came holds the index it started
with, and may keep a text of the site after the drop: the job drops the site
again at its next turn (`DiscoveryJob.request_site_drop`). A restart in
between ends that pass too; what it kept goes by its term (R-D7, seven days at
most).

The address is a domain -- the site with its subdomains -- or a domain with a
path, a section: the prefix of its pages (`07` §7.2). Entered again it is the
same row, active again if it had been removed. The texts are found by the
addresses the search file knows -- its candidates, its log, the entries of its
cached feeds: a text is keyed by the hash of an address, never by its site.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from app.discovery.catalog import ADDRESS_INVALID, CHECKED_STATES, KIND_CATALOG, RECHECK, STATE_REFUSED, CatalogError
from app.discovery.policy.index import DOMAIN, URL_PREFIX, address_key, index_changed
from app.time_utils import utc_now_naive

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.service import AINewsService

# The register of the administrator's own rows (`content/sources.py`): a
# synchronisation never touches it.
MANUAL = "manual"
NOTE_MAX_CHARS = 500


@dataclass(frozen=True, slots=True)
class PublisherRefusal:
    """A refusal as entered: the row's address and kind, whether it was in force already, what was forgotten."""

    address: str
    kind: str
    already: bool
    dropped: Mapping[str, int]
    sources: int


def site_matcher(address: str) -> tuple[str, str, Callable[[str], bool]]:
    """`(the row's address, its kind, whether an address is the site's)` of a domain or of a URL prefix.

    As level S compares them (`PolicyIndex.excluded`): a domain takes its
    subdomains; a prefix takes its pages, `/news` and `/news/…`, never `/newsroom`.
    """

    key = address_key(address)
    if key is None:
        raise CatalogError(ADDRESS_INVALID)
    host, path = key

    def matches(url: str) -> bool:
        found = address_key(url)
        if found is None:
            return False
        other_host, other_path = found
        if other_host != host and not other_host.endswith("." + host):
            return False
        return not path or (other_host == host and (other_path == path or other_path.startswith(path + "/")))

    return (host + path if path else host), (URL_PREFIX if path else DOMAIN), matches


def refuse_publisher(
    service: AINewsService, address: str, *, actor: str, note: str | None = None, now: datetime | None = None
) -> PublisherRefusal:
    """Enter a publisher's site into the manual register, then forget it everywhere v2 kept it.

    The row first and committed -- what refuses the site from now on -- then
    the search file (its own lock, never under `db.lock`), then the
    catalogues (`db.lock`), then the job's second drop.
    """

    value, kind, matches = site_matcher(address)
    at = now or utc_now_naive()
    moment = at.isoformat()
    text = " ".join((note or "").split())[:NOTE_MAX_CHARS] or None
    db = service.db
    with db.lock:
        try:
            row = db.conn.execute(
                "SELECT status FROM policy_denylist WHERE address = ? AND kind = ? AND register = ?", (value, kind, MANUAL)
            ).fetchone()
            already = row is not None and row["status"] == "active"
            if not already:
                db.conn.execute(
                    """
                    INSERT INTO policy_denylist(address, kind, register, entry_name, status, added_at, added_by, note)
                    VALUES(?, ?, ?, ?, 'active', ?, ?, ?)
                    ON CONFLICT(address, kind, register) DO UPDATE SET
                      status = 'active', added_at = excluded.added_at, added_by = excluded.added_by,
                      note = excluded.note, removed_at = NULL, removed_by = NULL
                    """,
                    (value, kind, MANUAL, "publisher_refusal", moment, actor, text),
                )
                db.conn.commit()
        except Exception:
            db.conn.rollback()
            raise
    # The search client's gates read the register again at once: for up to
    # five minutes gate Q6 would let the site's results back into a run (G-S2 A-3).
    index_changed()
    store = service.discovery_store
    dropped = store.drop_site(matches) if store is not None else {}
    sources = _refuse_sources(service, matches, at, actor)
    service.discovery_job.request_site_drop(value)
    return PublisherRefusal(value, kind, already, dropped, sources)


def _refuse_sources(service: AINewsService, matches: Callable[[str], bool], at: datetime, actor: str) -> int:
    """Every owner's source on the site out of its catalogue: `refused`, `excluded_address`, looked at again in a week.

    As the machine refuses one by level S (`app/discovery/catalog.py`): while
    the register holds the site, the next look refuses it again without a request.
    """

    db = service.db
    marks = ", ".join("?" for _ in CHECKED_STATES)
    with db.lock:
        try:
            rows = db.conn.execute(
                f"SELECT id, url FROM owner_sources WHERE kind = ? AND state IN ({marks})", (KIND_CATALOG, *CHECKED_STATES)
            ).fetchall()
            ids = [int(row["id"]) for row in rows if matches(str(row["url"]))]
            db.conn.executemany(
                "UPDATE owner_sources SET state = ?, error = 'excluded_address', feed_status = NULL, failures = 0, "
                "checked_at = ?, next_check_at = ?, updated_at = ?, updated_by = ? WHERE id = ?",
                [(STATE_REFUSED, at.isoformat(), (at + RECHECK).isoformat(), at.isoformat(), actor, row_id) for row_id in ids],
            )
            db.conn.commit()
        except Exception:
            db.conn.rollback()
            raise
    return len(ids)
