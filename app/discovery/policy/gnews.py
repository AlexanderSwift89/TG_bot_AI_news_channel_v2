"""The gates of the topic policy on the GNews queries of v1 (step DS-1.4, decision R-D19).

Today any rubric of a moderator leaves for GNews as its keywords joined by
`OR` (`AINewsService._build_gnews_query_for_topic`) -- the risk of article
13.53 of the Code of Administrative Offences that plan §1 names. From this step
every such query passes gates Q3(a)-(d) before it is sent, and its results
pass Q6 before they are read (`app.discovery.policy.gates`); a GNews query has
no window, so Q3(e) does not apply to it.

**The mode** -- `runtime_settings.policy_gnews_mode`, stored as the switch of the
landing page is (`app/landing.py`): one row, no schema, a default when there is
none.

- `log` (the default) -- the query is sent as before and the decision is
  written to the journal; a result Q6 would drop is kept and counted. This is
  the dry run of gate G-S1: a week of it shows every rubric in use.
- `enforce` -- a query a gate blocks is not sent, and the day is made from the
  feeds; a result Q6 drops is not read. While a mandatory register is stale
  (I-D11), no GNews query leaves at all.
- `off` -- no gate and no journal: v1 exactly as it was, the way back if the
  gates themselves misbehave.

The mode is read from the database at every query -- once a day per owner, not
on every page view -- so a change made by the operator's command below takes
effect at the next query, with no restart. A value the code does not know is
read as `enforce`: a typo in a policy switch fails closed.

**The journal** -- one row of `discovery_queries` per query actually meant for
GNews (with a key, or `SOURCE_PROVIDER=real`): the owner, the rubric, the
policy version, the query as it was sent or held back -- the evidence -- the
mode, each gate's decision, the outcome (`sent`, `would_block` in `log`,
`blocked`), the number of results and of those Q6 dropped or would drop. The
offline corpus of a local run asks nothing of anybody and is not journaled.

**The operator's switch**, in the container that owns the database:

    docker compose --env-file .release.env -f compose.production.yml exec api python -m app.discovery.policy.gnews show
    docker compose --env-file .release.env -f compose.production.yml exec api python -m app.discovery.policy.gnews set enforce

The change is journaled in the security journal as `policy_gnews_mode_set`.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from app.discovery.journal import (
    CHANNEL_GNEWS,
    GATE_MODE_ENFORCE,
    GATE_MODE_LOG,
    KIND_QUERY,
    OUTCOME_BLOCKED,
    OUTCOME_SENT,
    OUTCOME_WOULD_BLOCK,
    PURPOSE_V1_DAY,
)
from app.discovery.policy.catalogue import POLICY_VERSION
from app.discovery.policy.freshness import RegisterFreshness
from app.discovery.policy.gates import QueryGates
from app.discovery.policy.index import load_index
from app.time_utils import utc_now_naive

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.db import Database
    from app.models import RawNewsItem

logger = logging.getLogger(__name__)

POLICY_GNEWS_MODE_KEY = "policy_gnews_mode"
MODE_OFF = "off"
# A mode that journals is written as the row's gate mode, by the journal's words.
MODE_LOG = GATE_MODE_LOG
MODE_ENFORCE = GATE_MODE_ENFORCE
MODES = (MODE_OFF, MODE_LOG, MODE_ENFORCE)
DEFAULT_MODE = MODE_LOG

# What the desk shows when a query was held back: that it was, not why -- the
# words that matched are the administrator's (step 1.7).
HELD_BACK_WARNING = "gnews: the query was held back by the topic policy"


@dataclass(frozen=True, slots=True)
class GnewsModeState:
    mode: str
    updated_at: str | None
    updated_by: str | None


def read_gnews_mode(db: Database) -> GnewsModeState:
    """The mode in force; `log` when none was ever set, `enforce` for a value the code does not know."""

    row = db.read_runtime_setting_entry(POLICY_GNEWS_MODE_KEY)
    if row is None:
        return GnewsModeState(DEFAULT_MODE, None, None)
    value = str(row["value"])
    return GnewsModeState(value if value in MODES else MODE_ENFORCE, row["updated_at"], row["updated_by"])


def store_gnews_mode(db: Database, mode: str, by: str | None) -> GnewsModeState:
    """Write the mode and read it back. The caller holds no lock; this takes it."""

    if mode not in MODES:
        raise ValueError(f"the GNews mode is one of {MODES}, got {mode!r}")
    with db.lock:
        db.write_runtime_setting(POLICY_GNEWS_MODE_KEY, mode, updated_by=by)
    return read_gnews_mode(db)


Send = Callable[[str], tuple[list["RawNewsItem"], list[str]]]


class GnewsGuard:
    """Gates Q3(a)-(d) and Q6 around one GNews query of v1, in the mode in force, with its journal row."""

    def __init__(self, db: Database, freshness: RegisterFreshness, *, clock: Callable = utc_now_naive) -> None:
        self.db = db
        self.freshness = freshness
        self.clock = clock

    def mode(self) -> str:
        return read_gnews_mode(self.db).mode

    def fetch(
        self,
        *,
        owner: str,
        topic: str | None,
        query: str,
        send: Send,
        external: bool,
        params: dict[str, object] | None = None,
    ) -> tuple[list[RawNewsItem], list[str]]:
        """The items and warnings of `send(query)`, or none of them where the mode holds the query back.

        `external` -- whether `send` reaches GNews at all; the offline corpus
        does not, and passes untouched.
        """

        mode = self.mode()
        if mode == MODE_OFF or not external:
            return send(query)
        now = self.clock()
        gates = QueryGates(load_index(self.db))
        decision = gates.check_gnews(query)
        stale = self.freshness.stale(now)
        held = mode == MODE_ENFORCE and (not decision.allowed or bool(stale))
        journal = {**decision.journal(), "registers": {"stale": list(stale)}}
        if held:
            self._journal(owner, topic, query, mode, journal, OUTCOME_BLOCKED, params, now=now)
            logger.warning(
                "gnews: the query of %s for %s was held back (%s)",
                owner,
                topic,
                ", ".join(f"{gate.gate}:{gate.reason}" for gate in decision.blocking) or "registers_stale",
            )
            return [], [HELD_BACK_WARNING]
        items, warnings = send(query)
        kept, q6 = gates.q6([(item.url, item.title) for item in items])
        journal["Q6"] = {"outcome": q6.outcome, **({"refs": list(q6.refs)} if q6.refs else {})}
        dropped = len(items) - len(kept)
        outcome = OUTCOME_SENT if decision.allowed and not stale else OUTCOME_WOULD_BLOCK
        self._journal(owner, topic, query, mode, journal, outcome, params, results=len(items), dropped=dropped, now=now)
        if mode == MODE_ENFORCE and dropped:
            items = [items[position] for position in kept]
        return items, warnings

    def _journal(
        self,
        owner: str,
        topic: str | None,
        query: str,
        mode: str,
        gates: dict[str, object],
        outcome: str,
        params: dict[str, object] | None,
        *,
        results: int | None = None,
        dropped: int | None = None,
        now,
    ) -> None:
        with self.db.lock:
            try:
                self.db.conn.execute(
                    """
                    INSERT INTO discovery_queries(
                      created_at, kind, channel, purpose, account_id, topic_slug, policy_version,
                      query_text, params_json, gate_mode, gates_json, outcome, results, dropped
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        now.isoformat(),
                        KIND_QUERY,
                        CHANNEL_GNEWS,
                        PURPOSE_V1_DAY,
                        owner,
                        topic,
                        POLICY_VERSION,
                        query,
                        json.dumps(params or {}, ensure_ascii=False, sort_keys=True),
                        mode,
                        json.dumps(gates, ensure_ascii=False, sort_keys=True),
                        outcome,
                        results,
                        dropped,
                    ),
                )
                self.db.conn.commit()
            except Exception:
                self.db.conn.rollback()
                raise


def query_journal(
    db: Database,
    *,
    account_id: str | None = None,
    channel: str | None = None,
    outcome: str | None = None,
    before_id: int | None = None,
    limit: int = 50,
) -> list[dict[str, object]]:
    """The journal of the open web for the administrator, newest first: every column, the JSON read.

    Every GNews query of v1 today, the searches and the page loads of v2 from
    wave 2 (plan §2.3). The whole row -- the query as it was sent or held back
    is the evidence (`07` §5.4) -- and so for the administrator's route alone
    (`app/api/discovery.py`); nothing of it reaches `/readyz` (I-D12).
    """

    query = "SELECT * FROM discovery_queries WHERE 1 = 1"
    params: list[object] = []
    for column, value in (("account_id", account_id), ("channel", channel), ("outcome", outcome)):
        if value is not None:
            query += f" AND {column} = ?"
            params.append(value)
    if before_id is not None:
        query += " AND id < ?"
        params.append(before_id)
    query += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    with db.lock:
        rows = db.conn.execute(query, tuple(params)).fetchall()
    found = []
    for row in rows:
        entry = dict(row)
        for column in ("params_json", "gates_json"):
            try:
                entry[column.removesuffix("_json")] = json.loads(entry.pop(column) or "{}")
            except ValueError:
                entry[column.removesuffix("_json")] = {}
        found.append(entry)
    return found


# --- the operator's command -------------------------------------------------------------------


def _database(path: str | None) -> Database:
    from app.config import Settings
    from app.db import Database

    target = path or Settings().sqlite_path
    if target == ":memory:" or not Path(target).is_file():
        raise SystemExit(f"database not found: {target} (this command never creates one)")
    return Database(target)


def main(argv: list[str] | None = None) -> int:
    from app.security_audit import EVENT_POLICY_GNEWS_MODE_SET, OUTCOME_SUCCESS, record_event

    parser = argparse.ArgumentParser(description="The mode of the topic policy's gates on GNews queries.")
    parser.add_argument("--database", default=None, help="the SQLite file; SQLITE_PATH by default")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("show", help="print the mode in force")
    setter = commands.add_parser("set", help="set the mode")
    setter.add_argument("mode", choices=MODES)
    args = parser.parse_args(argv)

    db = _database(args.database)
    state = read_gnews_mode(db)
    if args.command == "set":
        before = state.mode
        state = store_gnews_mode(db, args.mode, by="operator")
        record_event(
            db,
            EVENT_POLICY_GNEWS_MODE_SET,
            OUTCOME_SUCCESS,
            auth_method="cli",
            payload={"mode": state.mode, "previous": before},
        )
    print(f"policy_gnews_mode: {state.mode} (set {state.updated_at or 'never'} by {state.updated_by or '-'})")
    return 0


if __name__ == "__main__":  # pragma: no cover - entry point
    sys.exit(main())
