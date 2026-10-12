"""The retention of Discovery v2: the search file, and the journals v2 keeps in the main database.

A duty of the `discovery` job that does not depend on the switches of v2
(plan §2.4, ADR-D01 item 3): it runs with `DISCOVERY_ENABLED=false` too, and
on every rung of the rollback (plan §6), because the texts of the search file
may not outlive decision R-D7 and the journals have terms of their own
(plan §2.3; `openspec/changes/topic-policy-v1`, «Журналы политики хранятся по
сроку»):

- the search file (`app/discovery/store.py`): candidates and stories after 14
  days, texts by the decision on their draft and after seven days at most,
  vectors and `robots.txt` by their own moments, feed caches after seven days,
  the fetch log after 14 -- then the free pages and the log are given back;
- `policy_sync_runs` after 90 days; `discovery_queries` after twelve months,
  never aggregated (R-D42); `policy_decisions` after twelve months, and the
  raw input of a refused topic after 90 days, its category and hash staying
  (POL-03, `app/discovery/policy/decisions.py`);
- `discovery_runs` and `discovery_operations` after 90 days, the day counters
  `discovery_quota_days` after 30.

Each statement holds its own file's lock and nothing else: the main database
under `db.lock`, the search file under its own, one after the other. What was
dropped is logged by table, at INFO: a lower count in the counters act of a
release is explained by that line (`docs/deployment/deployment-guide.ru.md`
§11.2). The counts are numbers only -- no address, query or brief (I-D12).
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from app.db import Database
from app.discovery.policy import decisions
from app.time_utils import local_date_from_utc, utc_now_naive

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.service import AINewsService

logger = logging.getLogger(__name__)

# A pass at most this often: the terms are days, and a turn of the job comes
# every 30 seconds.
RETENTION_INTERVAL_SECONDS = 3600.0

SYNC_RUNS_DAYS = 90
QUERIES_DAYS = 365
RUNS_DAYS = 90
OPERATIONS_DAYS = 90
QUOTA_DAYS = 30


def _delete(db: Database, sql: str, before: str) -> int:
    with db.lock:
        cursor = db.conn.execute(sql, (before,))
        db.conn.commit()
    return int(cursor.rowcount or 0)


def purge_journals(db: Database, *, timezone: str, now: datetime | None = None) -> dict[str, int]:
    """Drop the rows of the main database's v2 journals past their terms. Rows by table."""

    moment = now or utc_now_naive()

    def days_ago(days: int) -> str:
        return (moment - timedelta(days=days)).isoformat()

    # The day counters are filed by the service's local day, as they were reserved.
    today = local_date_from_utc(moment.isoformat(), timezone) or moment.date().isoformat()
    oldest_day = (datetime.fromisoformat(today) - timedelta(days=QUOTA_DAYS)).date().isoformat()
    return {
        "policy_sync_runs": _delete(db, "DELETE FROM policy_sync_runs WHERE started_at < ?", days_ago(SYNC_RUNS_DAYS)),
        "discovery_queries": _delete(db, "DELETE FROM discovery_queries WHERE created_at < ?", days_ago(QUERIES_DAYS)),
        "policy_decisions": decisions.purge_decisions(db, now=moment),
        "policy_decisions_input_cleared": decisions.purge_refused_inputs(db, now=moment),
        "discovery_runs": _delete(db, "DELETE FROM discovery_runs WHERE created_at < ?", days_ago(RUNS_DAYS)),
        "discovery_operations": _delete(
            db, "DELETE FROM discovery_operations WHERE created_at < ?", days_ago(OPERATIONS_DAYS)
        ),
        "discovery_quota_days": _delete(db, "DELETE FROM discovery_quota_days WHERE local_day < ?", oldest_day),
    }


def run_retention(service: AINewsService, now: datetime | None = None) -> dict[str, int]:
    """One pass: the main database's journals, then the search file if there is one. Rows by table."""

    moment = now or utc_now_naive()
    counts = purge_journals(service.db, timezone=service.settings.timezone, now=moment)
    store = service.discovery_store
    if store is not None:
        counts.update({f"store.{name}": value for name, value in store.purge(moment).items()})
    dropped = {name: value for name, value in counts.items() if value}
    if dropped:
        logger.info(
            "discovery retention: %s", ", ".join(f"{name} {value}" for name, value in sorted(dropped.items()))
        )
    return counts
