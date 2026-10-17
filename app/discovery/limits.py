"""The day limits of Discovery v2, and the money ceilings of a run and of the platform.

Step DS-2.2 of `docs/discovery/stage2/plan.md` (invariants I-D3 and I-D6,
decisions R-D21 and R-D26, clarification U-2; change discovery-retrieval-v1).

**Day limits** (R-D21): what an owner's v2 may do in a local day of the
service -- 150 Search API requests, 30 of them synchronous; 10 Wordstat
requests; 3 previews, 2 of them instant; 20 parses and 10 saves of a brief;
2 rebuilds and 10 additions of a catalogue, per topic; 2 «Искать заново» and
1 «Собрать всё равно». The administrator changes them
(`runtime_settings.discovery_limits`; `python -m app.discovery.limits`). A
limit is the owner's -- the owner of the material, never the payer: a shadow
run the platform pays for spends its owner's day, and the searches of a
catalogue being built and of a shadow run are among the 150.

A unit is *reserved* before the request leaves (`reserve`): under `db.lock`,
one conditional `UPDATE ... SET used = used + n WHERE ... AND used + n <= cap`
per counter, so of two threads racing for the last unit -- a click in the
console and the job -- exactly one passes; the other is refused with
`search_limit_reached` (409). The counters of one step are taken together or
not at all: a synchronous request takes one of the 150 and one of the 30. A
reservation goes back (`release`) only when its request certainly never
reached the provider -- no connection was made, nothing was sent. A request
the provider may have received keeps it, the `unknown` operation of a
restart among them (I-D9): it may have been paid for.

**Money ceilings** (R-D26, I-D3). A run of the shadow may cost `run_cap_rub`,
15 ₽ by default -- its rows of owner kind `discovery_run` in the ledger, in
roubles -- and `check_run_caps` is asked before each paid step of a run, since
the steps run with `budget=False` once the month was checked at the claim. The
ceiling is the shadow's alone (clarification U-14): the platform pays for a
shadow and has no monthly limit, so the ceiling is what bounds it; a run in
`live` is bounded by its owner's monthly budget, checked at its claim, and
overspends it by one run at most (ADR-003 §5). The mode is the one the run was
claimed in, read from its row. The platform -- the administrator's account,
which pays for the shadow and for the briefs of existing topics -- may spend
`runtime_settings.discovery_platform_cap` a local day on v2, 300 ₽ by
default: every paid context of `app/discovery/*` that checks the budget and
bills the platform asks `ensure_platform_cap` first (`app/discovery/paid.py`),
and a run the platform pays for asks again before each step. Without the
administrator's dollar rate (`budget_fx_usd_rub`) the spend of DeepSeek
cannot be measured in roubles, so a step the platform pays for does not
start at all (U-2). `app.preflight` reads no database and cannot see the
rate; the refusal says it, in the log and in its code.

**The administrator's own `live`** (clarification U-15) is billed to the same
account and is not the platform's spend: the ceiling bounds what the platform
pays for somebody -- the shadow, the administrator's own among it, and the
briefs of existing topics -- while the administrator has no limit (R-D26).
So a step of the administrator's own material in the administrator's `live`
is neither stopped by the ceiling (`administrators_own_live`) nor counted in
it (`platform_spend`), and a run in `live` -- the platform's account pays one
only when it is the administrator's own -- is not asked it at all
(`check_run_caps`).
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.budget import BUDGET_FX_SETTING_KEY, BudgetExhausted, parse_fx, rub_micros_from_text, to_rub
from app.db import Database
from app.discovery.modes import MODE_LIVE, mode_for
from app.time_utils import local_date_from_utc, utc_now_naive
from app.usage_pricing import format_micros

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.service import AINewsService

logger = logging.getLogger(__name__)

# What is counted (`discovery_quota_days.kind`).
KIND_SEARCH = "search"
KIND_WORDSTAT = "wordstat"
KIND_PREVIEW = "preview"
KIND_BRIEF_PARSE = "brief_parse"
KIND_BRIEF_SAVE = "brief_save"
KIND_CATALOG_REBUILD = "catalog_rebuild"
KIND_CATALOG_ADD = "catalog_add"
KIND_SEARCH_AGAIN = "search_again"
KIND_BUILD_ANYWAY = "build_anyway"

# How (`discovery_quota_days.mode`): every one of a kind, and the synchronous among them.
MODE_ALL = "all"
MODE_SYNC = "sync"

# The kinds counted per topic rather than per owner (R-D21: «на тему»).
PER_TOPIC = frozenset({KIND_CATALOG_REBUILD, KIND_CATALOG_ADD})

# The names the administrator sets the limits by, the counter each one caps,
# and R-D21's number.
DAILY_LIMITS: dict[str, tuple[str, str]] = {
    "search": (KIND_SEARCH, MODE_ALL),
    "search_sync": (KIND_SEARCH, MODE_SYNC),
    "wordstat": (KIND_WORDSTAT, MODE_ALL),
    "preview": (KIND_PREVIEW, MODE_ALL),
    "preview_sync": (KIND_PREVIEW, MODE_SYNC),
    "brief_parse": (KIND_BRIEF_PARSE, MODE_ALL),
    "brief_save": (KIND_BRIEF_SAVE, MODE_ALL),
    "catalog_rebuild": (KIND_CATALOG_REBUILD, MODE_ALL),
    "catalog_add": (KIND_CATALOG_ADD, MODE_ALL),
    "search_again": (KIND_SEARCH_AGAIN, MODE_ALL),
    "build_anyway": (KIND_BUILD_ANYWAY, MODE_ALL),
}
DEFAULT_DAILY: dict[str, int] = {
    "search": 150,
    "search_sync": 30,
    "wordstat": 10,
    "preview": 3,
    "preview_sync": 2,
    "brief_parse": 20,
    "brief_save": 10,
    "catalog_rebuild": 2,
    "catalog_add": 10,
    "search_again": 2,
    "build_anyway": 1,
}
_NAME_OF = {counter: name for name, counter in DAILY_LIMITS.items()}
# A day limit the administrator types is a whole number up to this; the quota
# of the Search API itself is 35 000 deferred requests an hour.
MAX_DAILY = 100_000

# R-D26: a run's ceiling, and the platform's ceiling of a day.
DEFAULT_RUN_CAP_RUB_MICROS = 15_000_000
DEFAULT_PLATFORM_CAP_RUB_MICROS = 300_000_000

LIMITS_SETTING_KEY = "discovery_limits"
PLATFORM_CAP_SETTING_KEY = "discovery_platform_cap"
RUN_CAP_NAME = "run_cap_rub"
PLATFORM_CAP_NAME = "platform_cap_rub"

# The owner kinds every paid step of v2 bills under (`usage_owner`): the spend
# the platform's ceiling counts. A step that bills under a new kind names it
# here -- `tests/test_discovery_limits.py` reads every `usage_owner` of
# `app/discovery` and fails on one this list does not have. `query_plan` is a
# version of a brief's plan and its Wordstat requests (step DS-2.7): a step of
# the brief, outside a run's ceiling (plan §2.6). `discovery_catalog` is the
# search of a topic's catalogue being built (step DS-2.8): outside a run's
# ceiling too, inside the platform's (R-D26).
OWNER_KIND_RUN = "discovery_run"
OWNER_KIND_CATALOG = "discovery_catalog"
V2_OWNER_KINDS = ("topic_brief", "topic_policy", OWNER_KIND_RUN, "query_plan", OWNER_KIND_CATALOG)

# Why a run's paid steps stop (`RunCapReached.code`): codes for its trace.
CAP_RUN = "run_cap"
CAP_PLATFORM = "platform_cap"
CAP_FX_MISSING = "fx_missing"


class SearchLimitReached(ValueError):
    """A day limit of v2 is spent for this owner. A `ValueError`, so the
    transport answers `search_limit_reached` (409)."""


class PlatformLimitReached(BudgetExhausted):
    """The platform's ceiling of the day is reached, or cannot be measured (U-2).

    A `BudgetExhausted`, so whatever stops on a spent month stops on it too --
    the job's reclassification among them; its text starts otherwise, so the
    transport answers `platform_limit_reached` (409). `code` says which:
    `platform_cap`, or `fx_missing` without the administrator's dollar rate --
    a waiting build names it (`app/discovery/catalog.py`)."""

    def __init__(self, detail: str, code: str = CAP_PLATFORM) -> None:
        super().__init__(detail)
        self.code = code


class RunCapReached(RuntimeError):
    """A ceiling stops the rest of a run's paid steps: the pool is made of what there is (`partial`)."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code


@dataclass(frozen=True, slots=True)
class Limits:
    """The day limits by name, and a run's ceiling in micro-roubles."""

    daily: Mapping[str, int]
    run_cap_rub_micros: int

    def cap(self, kind: str, mode: str) -> int | None:
        name = _NAME_OF.get((kind, mode))
        return int(self.daily[name]) if name is not None else None

    def as_dict(self) -> dict[str, object]:
        return {**dict(self.daily), RUN_CAP_NAME: format_micros(self.run_cap_rub_micros)}


DEFAULT_LIMITS = Limits(daily=dict(DEFAULT_DAILY), run_cap_rub_micros=DEFAULT_RUN_CAP_RUB_MICROS)


def _whole(name: str, value: object) -> int:
    text = str(value).strip() if isinstance(value, (int, str)) and not isinstance(value, bool) else ""
    if not text.isascii() or not text.isdigit() or int(text) > MAX_DAILY:
        raise ValueError(f"discovery limit {name} must be a whole number from 0 to {MAX_DAILY}")
    return int(text)


def _roubles(name: str, value: object) -> int:
    try:
        return rub_micros_from_text(str(value))
    except ValueError as exc:
        raise ValueError(f"discovery limit {name} must be a sum in roubles, like 15 or 12.50") from exc


def _checked(name: str, value: object) -> object:
    """A value as stored: whole for a day limit, roubles to the kopeck for the run's ceiling."""

    if name == RUN_CAP_NAME:
        return format_micros(_roubles(name, value))
    if name in DAILY_LIMITS:
        return _whole(name, value)
    raise ValueError(f"no discovery limit is called {name}")


def _stored(db: Database) -> dict[str, Any]:
    with db.lock:
        raw = db.read_runtime_setting(LIMITS_SETTING_KEY)
    if not raw:
        return {}
    try:
        stored = json.loads(raw)
    except ValueError:
        logger.warning("discovery limits: the stored value is not JSON; the defaults are in force")
        return {}
    if not isinstance(stored, dict):
        logger.warning("discovery limits: the stored value is not an object; the defaults are in force")
        return {}
    return stored


def load_limits(db: Database) -> Limits:
    """The limits in force: R-D21 and R-D26, with what the administrator stored over them.

    A stored value that is not a limit, or not one's form, is logged and
    skipped: its default stays.
    """

    daily = dict(DEFAULT_DAILY)
    run_cap = DEFAULT_RUN_CAP_RUB_MICROS
    for name, value in _stored(db).items():
        try:
            if name == RUN_CAP_NAME:
                run_cap = _roubles(name, value)
            elif name in DAILY_LIMITS:
                daily[name] = _whole(name, value)
            else:
                raise ValueError(f"no discovery limit is called {name}")
        except ValueError as exc:
            logger.warning("discovery limits: %s; the default stays", exc)
    return Limits(daily=daily, run_cap_rub_micros=run_cap)


def store_limits(db: Database, changes: Mapping[str, object], *, by: str | None) -> Limits:
    """Set limits by name, each checked before any is written. What is in force after."""

    checked = {name: _checked(name, value) for name, value in changes.items()}
    with db.lock:
        stored = _stored(db)
        stored.update(checked)
        db.write_runtime_setting(LIMITS_SETTING_KEY, json.dumps(stored, sort_keys=True), updated_by=by)
    return load_limits(db)


# --- the day limits -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Spend:
    """What a step is about to take of its owner's day: `n` of `kind`, synchronous or not, for a topic."""

    kind: str
    n: int = 1
    sync: bool = False
    topic: str = ""


@dataclass(slots=True)
class Reservation:
    """What `reserve` took -- the counters and the local day -- and whether it went back."""

    account_id: str
    local_day: str
    items: tuple[tuple[str, str, str, int], ...]
    released: bool = False


def local_day(timezone: str, now: datetime | None = None) -> str:
    """The service's local day of a moment: the day a counter and the ledger are filed under."""

    moment = now or utc_now_naive()
    return local_date_from_utc(moment.isoformat(), timezone) or moment.date().isoformat()


def _counters(spends: Iterable[Spend], limits: Limits) -> list[tuple[str, str, str, int, int]]:
    """(kind, mode, topic, n, cap) of every counter the spends take, each counter once."""

    merged: dict[tuple[str, str, str], int] = {}
    for spend in spends:
        if spend.n < 1:
            raise ValueError("a reservation is of one unit or more")
        if limits.cap(spend.kind, MODE_ALL) is None:
            raise ValueError(f"no day limit counts {spend.kind}")
        topic = spend.topic if spend.kind in PER_TOPIC else ""
        if spend.kind in PER_TOPIC and not topic:
            raise ValueError(f"the day limit of {spend.kind} is per topic: name the topic")
        modes = (MODE_ALL, MODE_SYNC) if spend.sync and limits.cap(spend.kind, MODE_SYNC) is not None else (MODE_ALL,)
        for mode in modes:
            merged[(spend.kind, mode, topic)] = merged.get((spend.kind, mode, topic), 0) + spend.n
    return [(kind, mode, topic, n, int(limits.cap(kind, mode) or 0)) for (kind, mode, topic), n in merged.items()]


def reserve(
    db: Database,
    owner: str,
    spends: Iterable[Spend],
    *,
    timezone: str,
    now: datetime | None = None,
    limits: Limits | None = None,
) -> Reservation:
    """Take the spends from the owner's day before the request leaves, or refuse with `SearchLimitReached`.

    `owner` is the owner of the material -- never the payer (I-D6). Every
    counter or none: a refusal gives back what this call had taken, in the
    same transaction. Takes `db.lock` itself; callers come from HTTP threads
    and from the job.
    """

    if not owner:
        raise ValueError("a day limit is an owner's: name the owner of the material")
    moment = now or utc_now_naive()
    day = local_day(timezone, moment)
    stamp = moment.isoformat()
    counters = _counters(spends, limits if limits is not None else load_limits(db))
    taken: list[tuple[str, str, str, int]] = []
    with db.lock:
        for kind, mode, topic, n, cap in counters:
            db.conn.execute(
                "INSERT INTO discovery_quota_days(account_id, local_day, mode, kind, topic_slug, updated_at) "
                "VALUES(?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (owner, day, mode, kind, topic, stamp),
            )
            cursor = db.conn.execute(
                "UPDATE discovery_quota_days SET used = used + ?, updated_at = ? "
                "WHERE account_id = ? AND local_day = ? AND mode = ? AND kind = ? AND topic_slug = ? "
                "AND used + ? <= ?",
                (n, stamp, owner, day, mode, kind, topic, n, cap),
            )
            if cursor.rowcount != 1:
                for back_kind, back_mode, back_topic, back_n in taken:
                    db.conn.execute(
                        "UPDATE discovery_quota_days SET used = used - ? "
                        "WHERE account_id = ? AND local_day = ? AND mode = ? AND kind = ? AND topic_slug = ?",
                        (back_n, owner, day, back_mode, back_kind, back_topic),
                    )
                db.conn.commit()
                which = f"{kind}, synchronous" if mode == MODE_SYNC else kind
                where = f" for topic {topic}" if topic else ""
                raise SearchLimitReached(f"search limit reached: {which}, {cap} a day{where}")
            taken.append((kind, mode, topic, n))
        db.conn.commit()
    return Reservation(account_id=owner, local_day=day, items=tuple(taken))


def release(db: Database, reservation: Reservation, *, now: datetime | None = None) -> None:
    """Give a reservation back -- only for a request that certainly never reached the provider. Once."""

    if reservation.released:
        return
    stamp = (now or utc_now_naive()).isoformat()
    with db.lock:
        for kind, mode, topic, n in reservation.items:
            db.conn.execute(
                "UPDATE discovery_quota_days SET used = used - ?, returned = returned + ?, updated_at = ? "
                "WHERE account_id = ? AND local_day = ? AND mode = ? AND kind = ? AND topic_slug = ? "
                "AND used >= ?",
                (n, n, stamp, reservation.account_id, reservation.local_day, mode, kind, topic, n),
            )
        db.conn.commit()
    reservation.released = True


def used_today(db: Database, owner: str, *, timezone: str, now: datetime | None = None) -> dict[str, int]:
    """The owner's counters of the local day, by limit name (`name:topic` for a limit per topic)."""

    with db.lock:
        rows = db.conn.execute(
            "SELECT kind, mode, topic_slug, used FROM discovery_quota_days WHERE account_id = ? AND local_day = ?",
            (owner, local_day(timezone, now)),
        ).fetchall()
    used: dict[str, int] = {}
    for row in rows:
        name = _NAME_OF.get((row["kind"], row["mode"]))
        if name is not None:
            used[f"{name}:{row['topic_slug']}" if row["topic_slug"] else name] = int(row["used"])
    return used


# --- the money ceilings ---------------------------------------------------------------------


def platform_cap_micros(db: Database) -> int:
    """The platform's ceiling of the day in micro-roubles: the administrator's, else R-D26's 300 ₽."""

    with db.lock:
        raw = db.read_runtime_setting(PLATFORM_CAP_SETTING_KEY)
    if not raw:
        return DEFAULT_PLATFORM_CAP_RUB_MICROS
    try:
        return rub_micros_from_text(raw)
    except ValueError:
        logger.warning("discovery platform cap: the stored value is not a sum in roubles; 300 RUB is in force")
        return DEFAULT_PLATFORM_CAP_RUB_MICROS


def store_platform_cap(db: Database, value: object, *, by: str | None) -> int:
    """Set the platform's ceiling of the day, in roubles. Micro-roubles in force after."""

    micros = _roubles(PLATFORM_CAP_NAME, value)
    with db.lock:
        db.write_runtime_setting(PLATFORM_CAP_SETTING_KEY, format_micros(micros) or "0", updated_by=by)
    return micros


def _fx(db: Database) -> Decimal | None:
    with db.lock:
        return parse_fx(db.read_runtime_setting(BUDGET_FX_SETTING_KEY))


def _spend(db: Database, sql: str, params: tuple[Any, ...]) -> dict[str, int]:
    with db.lock:
        rows = db.conn.execute(sql, params).fetchall()
    return {str(row["currency"]): int(row["cost"] or 0) for row in rows if row["currency"]}


def platform_spend(db: Database, platform: str, day: str, *, own_live: bool = False) -> dict[str, int]:
    """What the platform's account spent on v2 for somebody in a local day, by currency, in micros.

    Not the administrator's own `live` (clarification U-15), billed to the
    same account: the rows of a run in `live` -- a run carries the mode it
    was claimed in, and the platform's account pays a run in `live` only when
    it is the administrator's own --, and, while the administrator is in
    `live` (`own_live`), the rows of the administrator's own material outside
    a run: the brief, the votes, the plan, the catalogue. Those carry no mode
    of their own, so they are counted by the administrator's mode now -- a
    day the mode changed in is counted by the mode it is in. Everything else
    the account pays for in v2 is the platform's: the shadow of every owner,
    the administrator's own among it, and the briefs of existing topics
    (plan §2.6). The material of an owner outside a run is named
    `<owner>:<topic>` in the ledger (`usage_owner`).
    """

    marks = ", ".join("?" for _ in V2_OWNER_KINDS)
    own = f"{platform}:"
    return _spend(
        db,
        "SELECT u.currency AS currency, SUM(u.cost_micros) AS cost FROM generation_usage u "
        f"WHERE u.account_id = ? AND u.local_day = ? AND u.owner_kind IN ({marks}) "
        "AND NOT EXISTS (SELECT 1 FROM discovery_runs r "
        "WHERE u.owner_kind = ? AND r.run_id = u.owner_id AND r.mode = ?) "
        "AND NOT (? AND u.owner_kind <> ? AND substr(u.owner_id, 1, ?) = ?) "
        "GROUP BY u.currency",
        (platform, day, *V2_OWNER_KINDS, OWNER_KIND_RUN, MODE_LIVE, int(own_live), OWNER_KIND_RUN, len(own), own),
    )


def run_spend(db: Database, run_id: str) -> dict[str, int]:
    """What a run has cost so far, by currency, in micros: its rows of owner kind `discovery_run`.

    The building of a catalogue bills its own owner kind, so it is not a
    run's cost, whatever day it runs on (R-D26).
    """

    return _spend(
        db,
        "SELECT currency, SUM(cost_micros) AS cost FROM generation_usage "
        "WHERE owner_kind = ? AND owner_id = ? GROUP BY currency",
        (OWNER_KIND_RUN, run_id),
    )


def _platform_refusal(service: AINewsService, now: datetime | None) -> tuple[str, str] | None:
    """`None` when the platform may start a paid step now; else the code and the reason."""

    db = service.db
    fx = _fx(db)
    if fx is None:
        return CAP_FX_MISSING, (
            "platform limit reached: no USD -> RUB rate is set, so the platform's spend on search "
            "cannot be measured against its ceiling in roubles"
        )
    platform = service.admin_account_id
    if platform is None:
        return None
    own_live = mode_for(service, platform) == MODE_LIVE
    spent, unconverted = to_rub(
        platform_spend(db, platform, local_day(service.settings.timezone, now), own_live=own_live), fx
    )
    cap = platform_cap_micros(db)
    if unconverted or spent >= cap:
        return CAP_PLATFORM, (
            f"platform limit reached: {format_micros(spent)} of {format_micros(cap)} RUB spent on search today"
        )
    return None


# What the refusal says to an owner whose step the platform pays for. The
# sums are the platform's spend of the day on everybody's shadows and briefs
# and the operator's ceiling -- nobody's own cost but the platform's (G-S2,
# finding I-3) -- so they go to the log, and the answer says only that the
# ceiling is reached; the administrator, the platform itself, is told the sums.
PLATFORM_LIMIT_DETAIL = "platform limit reached: the platform's day of search is spent"


def administrators_own_live(service: AINewsService, owner: str | None) -> bool:
    """Whether a step is of the administrator's own material while the administrator is in `live` (U-15).

    Such a step is billed to the platform's account -- the administrator's --
    and is not the platform's spend for anybody: the administrator has no
    limit (R-D26), so the ceiling of the day neither stops it nor counts it.
    `owner` is whose material the step is for; `None` is the administrator's,
    as in `app/discovery/modes.py`. The mode is the effective one, read now.
    """

    admin = service.admin_account_id
    if admin is None or (owner or admin) != admin:
        return False
    return mode_for(service, admin) == MODE_LIVE


def ensure_platform_cap(service: AINewsService, *, now: datetime | None = None, asker: str | None = None) -> None:
    """Refuse a step the platform is about to pay for when its ceiling of the day is reached, or unmeasurable.

    `asker` -- whose material the step is for: the sums are in the refusal
    only when it is the platform's own; anybody else's refusal is
    `PLATFORM_LIMIT_DETAIL` (a missing dollar rate names no sum and stays as it is).
    """

    refusal = _platform_refusal(service, now)
    if refusal is not None:
        code, reason = refusal
        logger.warning("discovery: a step the platform pays for did not start (%s): %s", code, reason)
        own = asker is not None and asker == service.admin_account_id
        detail = reason if own or code == CAP_FX_MISSING else PLATFORM_LIMIT_DETAIL
        raise PlatformLimitReached(detail, code)


def check_run_caps(
    service: AINewsService,
    *,
    run_id: str,
    now: datetime | None = None,
    limits: Limits | None = None,
) -> int:
    """Before each paid step of a run: the shadow's ceiling, and the platform's when the platform pays. Its cost so far.

    The mode and the payer are the run's own, fixed at its claim
    (`discovery_runs`, ADR-D02 item 4): a run of the shadow stops at
    `run_cap_rub`; a run in `live` has no ceiling of its own -- its owner's
    month was checked at the claim (clarification U-14). The platform's
    ceiling of the day is asked of a run of the shadow the platform pays
    for: a run in `live` is its owner's, and the one the platform's account
    pays for is the administrator's own, which has no limit (U-15).

    `RunCapReached` with a code for the run's trace; the rest of the run's
    paid steps do not start and the pool is made of what there is. The cost,
    in micro-roubles, is also the run's snapshot `cost_rub_micros` (ADR-D02
    item 5). A cost in a currency without a rate cannot be measured against
    a ceiling in roubles, and counts as the ceiling reached in the shadow.
    `LookupError` for a run the main database does not have.
    """

    db = service.db
    with db.lock:
        row = db.conn.execute("SELECT mode, payer_account_id FROM discovery_runs WHERE run_id = ?", (run_id,)).fetchone()
    if row is None:
        raise LookupError("run not found")
    spent, unconverted = to_rub(run_spend(db, run_id), _fx(db))
    if not unconverted:
        with db.lock:
            db.conn.execute(
                "UPDATE discovery_runs SET cost_rub_micros = ?, updated_at = ? WHERE run_id = ?",
                (spent, (now or utc_now_naive()).isoformat(), run_id),
            )
            db.conn.commit()
    if row["mode"] != MODE_LIVE:
        ceiling = (limits if limits is not None else load_limits(db)).run_cap_rub_micros
        if unconverted or spent >= ceiling:
            unmeasured = " and a cost in another currency without a rate" if unconverted else ""
            raise RunCapReached(
                CAP_RUN, f"run cap reached: {format_micros(spent)} of {format_micros(ceiling)} RUB{unmeasured}"
            )
    if row["mode"] != MODE_LIVE and row["payer_account_id"] == service.admin_account_id:
        refusal = _platform_refusal(service, now)
        if refusal is not None:
            raise RunCapReached(*refusal)
    return spent


# --- the operator's command -----------------------------------------------------------------


def _database(path: str | None) -> Database:
    from app.config import Settings

    target = path or Settings().sqlite_path
    if target == ":memory:" or not Path(target).is_file():
        raise SystemExit(f"database not found: {target} (this command never creates one)")
    return Database(target)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The day limits of Discovery v2, a run's and the platform's ceilings.")
    parser.add_argument("--database", default=None, help="the SQLite file; SQLITE_PATH by default")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("show", help="print the limits in force")
    setter = commands.add_parser("set", help="set limits, NAME=VALUE ...")
    setter.add_argument("values", nargs="+", metavar="NAME=VALUE")
    args = parser.parse_args(argv)

    db = _database(args.database)
    if args.command == "set":
        changes: dict[str, str] = {}
        platform: str | None = None
        for item in args.values:
            name, sep, value = item.partition("=")
            if not sep:
                raise SystemExit(f"not NAME=VALUE: {item}")
            if name == PLATFORM_CAP_NAME:
                platform = value
            else:
                changes[name] = value
        try:
            # Both checked before either is written.
            checked = {name: _checked(name, value) for name, value in changes.items()}
            if platform is not None:
                _roubles(PLATFORM_CAP_NAME, platform)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        if checked:
            store_limits(db, checked, by="operator")
        if platform is not None:
            store_platform_cap(db, platform, by="operator")
    shown = {**load_limits(db).as_dict(), PLATFORM_CAP_NAME: format_micros(platform_cap_micros(db))}
    for name, value in shown.items():
        print(f"{name}: {value}")
    return 0


if __name__ == "__main__":  # pragma: no cover - entry point
    sys.exit(main())
