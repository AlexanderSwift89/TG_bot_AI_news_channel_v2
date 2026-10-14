"""The sites of the administrator's manual register, as the day of v1 leaves them out (G-S2 P-3).

The crawler's page promises a publisher «исключим ваш сайт» (`/bot`), and the
administrator's route keeps it by entering the site into the manual register
of the policy (`policy_denylist`, register `manual`; `app/discovery/
publishers.py`). Level S keeps v2 off the site from then on. v1 never read the
registers: its feeds -- `RSS_URLS` or an owner's «Источники дня» -- are fetched
by `SourceClient` with a browser's User-Agent, and its GNews results on a site
are dropped by gate Q6 only in `enforce`. So the day of v1 asks this register
too (`AINewsService.ingest_from_sources`, `ingest_and_prepare`): a feed on a
refused site is not asked, and an item whose address is on one -- from any
feed, from GNews in any mode, from the stored corpus a regeneration reads --
makes no draft.

Only this register, never the others: the sites of the registers of the
Ministry of Justice and the platforms are level S's business in v2, and
otherwise v1 keeps its sources as they were listed -- the refusal is what
`/bot` promised, nothing more of v1 changes. A domain takes its subdomains, a
URL prefix its pages -- as level S compares them (`PolicyIndex.excluded`). An
address that is not one is never matched.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING

from app.discovery.policy.index import DOMAIN, URL_PREFIX, PolicyIndex
from app.models import RawNewsItem

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.db import Database

# The register of the administrator's own rows, a publisher's refusal among
# them (`app/discovery/publishers.py`, `MANUAL`), and the name a refusal's row
# carries there: the catalogue window says «Издатель отказался» for its sources.
MANUAL_REGISTER = "manual"
PUBLISHER_REFUSAL = "publisher_refusal"


@dataclass(frozen=True, slots=True)
class ManualSites:
    """The manual register's sites in force at one moment."""

    index: PolicyIndex

    def __bool__(self) -> bool:
        return bool(self.index.domains or self.index.prefixes)

    def excludes(self, url: str) -> bool:
        return bool(self) and self.index.excluded(url) is not None

    def feeds(self, urls: Iterable[str]) -> list[str]:
        """The feeds of a day, those on a site of the register left out: none of them is asked."""

        return [url for url in urls if not self.excludes(url)]

    def items(self, items: Sequence[RawNewsItem]) -> list[RawNewsItem]:
        """The items of a day, those whose address is on a site of the register left out."""

        if not self:
            return list(items)
        return [item for item in items if not self.excludes(item.url)]


def load_manual_sites(db: Database, *, entry_name: str | None = None) -> ManualSites:
    """The manual register's domains and URL prefixes in force -- or only its rows of `entry_name` -- read under `db.lock`."""

    query = "SELECT address, kind FROM policy_denylist WHERE status = 'active' AND register = ? AND kind IN (?, ?)"
    params: list[str] = [MANUAL_REGISTER, DOMAIN, URL_PREFIX]
    if entry_name is not None:
        query += " AND entry_name = ?"
        params.append(entry_name)
    with db.lock:
        rows = db.conn.execute(query, tuple(params)).fetchall()
    domains = {str(row["address"]): MANUAL_REGISTER for row in rows if row["kind"] == DOMAIN}
    prefixes = tuple(sorted((str(row["address"]), MANUAL_REGISTER) for row in rows if row["kind"] == URL_PREFIX))
    return ManualSites(
        PolicyIndex(
            domains=MappingProxyType(domains),
            prefixes=prefixes,
            names=(),
            titles=(),
            platforms=frozenset(),
        )
    )
