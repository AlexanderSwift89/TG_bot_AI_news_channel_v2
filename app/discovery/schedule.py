"""The moments of a run's day by the owner's draft window: `runtime_settings.discovery_schedule` (step DS-3.9).

`docs/discovery/stage2/plan.md` §2.1, §2.3 and §5; decision R-D40 and
clarification U-1; `99` C4, `11` O4.1. A run's day is set by `G`, the owner's
draft window (`draft_generation_time`), and counted back from it in minutes:

- `submit_min` -- `S`, the plan of L2 and the deferred search: 60 by default.
  R-D40's variant is 90, for when the p95 of the deferred search's readiness is
  over 45 minutes;
- `cutoff_min` -- the cutoff into the pool: 10;
- `site_min` -- the `site:` queries to the catalogue's sources the run does not
  read by a feed, out of the draft's window: 180;
- `grace_min` -- not a moment of the run but of the tick (step DS-3.6b, plan
  §5): how long past `G` the tick of an owner in `live` waits for a run still
  going before it takes the owner's fallback, 20 by default
  (`app/discovery/desk.py`).

A parameter of the platform: the operator sets it (`python -m
app.discovery.schedule`), every value is checked against the bounds below
before anything is written, and the run reads it through one function,
`load_schedule` (`DayRuns.day_of`, `app/discovery/runs.py`). The run takes its
moments at its claim: a schedule changed later moves the runs claimed after it,
not today's. The three moments depend on one another, so a schedule is taken
whole or not at all: a stored value the bounds no longer accept -- a row written
by hand, an older release's -- is logged, and the defaults are in force.

The bounds, each with its reason:

- the cutoff 5 to 30 minutes before `G`: the turn that cuts needs a moment of
  its own, and the tick waits for a pool only a short grace past `G`;
- `S` at least 30 minutes before the cutoff -- what is sent later is not read
  before it (U-1: the run goes by its feeds) -- and at most 180 minutes before
  `G`: an earlier search leaves the morning's news out of the day;
- `site:` no later than `S` -- the run plans its `site:` batch with the main
  one, and `day_moments` never puts it after `S` -- and at most 360 minutes
  before `G`;
- the grace 5 to 60 minutes past `G`: less, and a cutoff late by a turn or two
  sends a day with a pool on its way to the fallback; more, and the hour of the
  moderator's review before the publication (`DRAFT_LEAD_TIME_HOURS`) is spent
  waiting.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

from app.db import Database

logger = logging.getLogger(__name__)

SCHEDULE_SETTING_KEY = "discovery_schedule"

SUBMIT_NAME = "submit_min"
CUTOFF_NAME = "cutoff_min"
SITE_NAME = "site_min"
GRACE_NAME = "grace_min"
NAMES = (SUBMIT_NAME, CUTOFF_NAME, SITE_NAME, GRACE_NAME)

# R-D40: `S` at G - 60, the cutoff at G - 10; `99` C4: `site:` at G - 3 h.
DEFAULT_SUBMIT_MIN = 60
DEFAULT_CUTOFF_MIN = 10
DEFAULT_SITE_MIN = 180
# Step DS-3.6b, plan §5: the tick waits for a run still going until `G` plus this.
DEFAULT_GRACE_MIN = 20
# R-D40's variant of `S`, when the deferred search is slow.
SLOW_SEARCH_SUBMIT_MIN = 90

CUTOFF_RANGE = (5, 30)
SUBMIT_MAX = 180
SITE_MAX = 360
GRACE_RANGE = (5, 60)
# U-1: a batch that would leave less than this before the cutoff is not sent.
# The same 30 minutes as `MIN_SEARCH_WINDOW` of `app/discovery/runs.py`, which
# imports this module and so cannot be imported by it
# (`tests/discovery/test_schedule.py` holds the two together).
SEARCH_WINDOW_MIN = 30


@dataclass(frozen=True, slots=True)
class DaySchedule:
    """How many minutes before `G` each moment of a run's day comes -- and how long past it the tick waits."""

    submit_min: int = DEFAULT_SUBMIT_MIN
    cutoff_min: int = DEFAULT_CUTOFF_MIN
    site_min: int = DEFAULT_SITE_MIN
    grace_min: int = DEFAULT_GRACE_MIN

    @property
    def submit_lead(self) -> timedelta:
        return timedelta(minutes=self.submit_min)

    @property
    def cutoff_lead(self) -> timedelta:
        return timedelta(minutes=self.cutoff_min)

    @property
    def site_lead(self) -> timedelta:
        return timedelta(minutes=self.site_min)

    @property
    def grace(self) -> timedelta:
        return timedelta(minutes=self.grace_min)

    def as_dict(self) -> dict[str, int]:
        return asdict(self)


DEFAULT_SCHEDULE = DaySchedule()


def _minutes(name: str, value: object) -> int:
    text = str(value).strip() if isinstance(value, (int, str)) and not isinstance(value, bool) else ""
    if not text.isascii() or not text.isdigit():
        raise ValueError(f"discovery schedule {name} must be a whole number of minutes before the draft window")
    return int(text)


def checked_schedule(values: Mapping[str, object]) -> DaySchedule:
    """A whole schedule out of `values`, the defaults for what they do not name. `ValueError` past a bound."""

    unknown = sorted(set(values) - set(NAMES))
    if unknown:
        raise ValueError(f"no discovery schedule value is called {', '.join(unknown)}; the values are {', '.join(NAMES)}")
    found = {**DEFAULT_SCHEDULE.as_dict(), **{name: _minutes(name, value) for name, value in values.items()}}
    schedule = DaySchedule(**found)
    low, high = CUTOFF_RANGE
    if not low <= schedule.cutoff_min <= high:
        raise ValueError(f"discovery schedule {CUTOFF_NAME} must be {low} to {high} minutes before the draft window")
    if not schedule.cutoff_min + SEARCH_WINDOW_MIN <= schedule.submit_min <= SUBMIT_MAX:
        raise ValueError(
            f"discovery schedule {SUBMIT_NAME} must be {SEARCH_WINDOW_MIN} minutes or more before the cutoff "
            f"({schedule.cutoff_min + SEARCH_WINDOW_MIN} or more) and at most {SUBMIT_MAX}"
        )
    if not schedule.submit_min <= schedule.site_min <= SITE_MAX:
        raise ValueError(
            f"discovery schedule {SITE_NAME} must be no later than {SUBMIT_NAME} "
            f"({schedule.submit_min} or more) and at most {SITE_MAX}"
        )
    low, high = GRACE_RANGE
    if not low <= schedule.grace_min <= high:
        raise ValueError(f"discovery schedule {GRACE_NAME} must be {low} to {high} minutes past the draft window")
    return schedule


def _stored(db: Database) -> dict[str, Any]:
    with db.lock:
        raw = db.read_runtime_setting(SCHEDULE_SETTING_KEY)
    if not raw:
        return {}
    try:
        stored = json.loads(raw)
    except ValueError:
        logger.warning("discovery schedule: the stored value is not JSON; the defaults are in force")
        return {}
    if not isinstance(stored, dict):
        logger.warning("discovery schedule: the stored value is not an object; the defaults are in force")
        return {}
    return stored


def load_schedule(db: Database) -> DaySchedule:
    """The schedule in force: what the operator stored, checked whole, else R-D40's and `99` C4's defaults."""

    stored = _stored(db)
    if not stored:
        return DEFAULT_SCHEDULE
    try:
        return checked_schedule(stored)
    except ValueError as exc:
        logger.warning("discovery schedule: %s; the defaults are in force", exc)
        return DEFAULT_SCHEDULE


def store_schedule(db: Database, changes: Mapping[str, object], *, by: str | None) -> DaySchedule:
    """Set values of the schedule, the whole checked before anything is written. The schedule in force after."""

    with db.lock:
        merged = {**load_schedule(db).as_dict(), **dict(changes)}
        schedule = checked_schedule(merged)
        db.write_runtime_setting(SCHEDULE_SETTING_KEY, json.dumps(schedule.as_dict(), sort_keys=True), updated_by=by)
    return schedule


def reset_schedule(db: Database) -> DaySchedule:
    """Back to the defaults: the stored row goes."""

    with db.lock:
        db.conn.execute("DELETE FROM runtime_settings WHERE key = ?", (SCHEDULE_SETTING_KEY,))
        db.conn.commit()
    return DEFAULT_SCHEDULE


# --- the operator's command -----------------------------------------------------------------


def _database(path: str | None) -> Database:
    from app.config import Settings

    target = path or Settings().sqlite_path
    if target == ":memory:" or not Path(target).is_file():
        raise SystemExit(f"database not found: {target} (this command never creates one)")
    return Database(target)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="The moments of a Discovery v2 run's day, in minutes before the draft window, and the tick's grace past it."
    )
    parser.add_argument("--database", default=None, help="the SQLite file; SQLITE_PATH by default")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("show", help="print the schedule in force")
    setter = commands.add_parser("set", help=f"set values, NAME=MINUTES ...: {', '.join(NAMES)}")
    setter.add_argument("values", nargs="+", metavar="NAME=MINUTES")
    commands.add_parser("reset", help="back to the defaults")
    args = parser.parse_args(argv)

    db = _database(args.database)
    if args.command == "set":
        changes: dict[str, str] = {}
        for item in args.values:
            name, sep, value = item.partition("=")
            if not sep:
                raise SystemExit(f"not NAME=MINUTES: {item}")
            changes[name] = value
        try:
            store_schedule(db, changes, by="operator")
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
    elif args.command == "reset":
        reset_schedule(db)
    for name, value in load_schedule(db).as_dict().items():
        print(f"{name}: {value}")
    return 0


if __name__ == "__main__":  # pragma: no cover - entry point
    sys.exit(main())
