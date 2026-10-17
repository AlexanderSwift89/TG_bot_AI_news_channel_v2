"""The schedule of a run's day, `runtime_settings.discovery_schedule` (step DS-3.9).

`docs/discovery/stage2/plan.md` §2.3, §5, decision R-D40 and clarification U-1:
`S`, the cutoff and `site:` are minutes before the owner's draft window `G`,
the platform's parameter, checked against bounds before anything is written,
read by the run through one function; the tick's grace past `G` (step DS-3.6b)
is the same parameter's. Nothing here reaches a network.
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pytest

from app.config import Settings
from app.db import Database
from app.discovery import runs as rn
from app.discovery import schedule as sch
from tests._topic_policy import discovery_service

TUESDAY = date(2026, 10, 13)
# 04:00 in Moscow, Tuesday: the day of a run whose `G` is 06:00 (publication 09:00, three hours before).
NIGHT = datetime(2026, 10, 13, 1, 0)


def _stored(db: Database) -> object:
    raw = db.read_runtime_setting(sch.SCHEDULE_SETTING_KEY)
    return json.loads(raw) if raw else None


def test_the_defaults_are_the_plans() -> None:
    """R-D40: `S` at G - 60 and the cutoff at G - 10; `99` C4: `site:` at G - 3 h; U-1: 30 minutes."""

    assert sch.DEFAULT_SCHEDULE == sch.DaySchedule(submit_min=60, cutoff_min=10, site_min=180, grace_min=20)
    # Step DS-3.6b, plan §5: the tick of `live` waits for a run still going until G + 20 min.
    assert sch.DEFAULT_SCHEDULE.grace == timedelta(minutes=20)
    assert sch.SLOW_SEARCH_SUBMIT_MIN == 90
    assert rn.MIN_SEARCH_WINDOW == timedelta(minutes=sch.SEARCH_WINDOW_MIN)
    assert rn.day_moments(TUESDAY, time(6, 0), "Europe/Moscow") == rn.day_moments(
        TUESDAY, time(6, 0), "Europe/Moscow", sch.DEFAULT_SCHEDULE
    )


def test_nothing_stored_reads_as_the_defaults(settings: Settings) -> None:
    service = discovery_service(settings)

    assert sch.load_schedule(service.db) == sch.DEFAULT_SCHEDULE


def test_the_slow_search_variant_is_stored_and_read_whole(settings: Settings) -> None:
    service = discovery_service(settings)

    stored = sch.store_schedule(service.db, {"submit_min": "90"}, by="operator")

    assert stored == sch.DaySchedule(submit_min=90, cutoff_min=10, site_min=180)
    assert sch.load_schedule(service.db) == stored
    assert _stored(service.db) == {"submit_min": 90, "cutoff_min": 10, "site_min": 180, "grace_min": 20}
    row = service.db.read_runtime_setting_entry(sch.SCHEDULE_SETTING_KEY)
    assert row["updated_by"] == "operator"


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"cutoff_min": 4}, "cutoff_min must be 5 to 30"),
        ({"cutoff_min": 31, "submit_min": 90}, "cutoff_min must be 5 to 30"),
        ({"submit_min": 39}, "submit_min must be 30 minutes or more before the cutoff"),
        ({"cutoff_min": 30, "submit_min": 59}, "submit_min must be 30 minutes or more before the cutoff"),
        ({"submit_min": 181, "site_min": 200}, "at most 180"),
        ({"site_min": 59}, "site_min must be no later than submit_min"),
        ({"site_min": 361}, "at most 360"),
        ({"submit_min": "1.5"}, "whole number of minutes"),
        ({"submit_min": "-60"}, "whole number of minutes"),
        ({"submit_min": True}, "whole number of minutes"),
        ({"grace_min": 4}, "grace_min must be 5 to 60"),
        ({"grace_min": 61}, "grace_min must be 5 to 60"),
        ({"lead_min": 20}, "no discovery schedule value is called lead_min"),
    ],
)
def test_a_value_past_its_bound_is_refused_and_nothing_is_written(
    settings: Settings, changes: dict[str, object], message: str
) -> None:
    service = discovery_service(settings)
    sch.store_schedule(service.db, {"submit_min": 90}, by="operator")

    with pytest.raises(ValueError, match=message):
        sch.store_schedule(service.db, changes, by="operator")

    assert _stored(service.db) == {"submit_min": 90, "cutoff_min": 10, "site_min": 180, "grace_min": 20}


def test_the_tick_reads_its_grace_from_the_same_schedule(settings: Settings) -> None:
    """Step DS-3.6b: the grace is set like the moments, whole and within its bounds, and read with them."""

    service = discovery_service(settings)

    stored = sch.store_schedule(service.db, {"grace_min": "35"}, by="operator")

    assert stored.grace == timedelta(minutes=35)
    assert sch.load_schedule(service.db).grace_min == 35
    # A row of an older release, without the grace: its moments in force, the grace by default.
    service.db.write_runtime_setting(
        sch.SCHEDULE_SETTING_KEY, json.dumps({"submit_min": 90, "cutoff_min": 10, "site_min": 180}), updated_by="hand"
    )
    assert sch.load_schedule(service.db) == sch.DaySchedule(submit_min=90, grace_min=20)


def test_a_stored_row_the_bounds_refuse_reads_as_the_defaults(settings: Settings, caplog: pytest.LogCaptureFixture) -> None:
    """A row written by hand, or by an older release: the three moments depend on one another, so whole or not at all."""

    service = discovery_service(settings)
    service.db.write_runtime_setting(
        sch.SCHEDULE_SETTING_KEY, json.dumps({"submit_min": 20, "cutoff_min": 10}), updated_by="hand"
    )

    with caplog.at_level(logging.WARNING, logger="app.discovery.schedule"):
        assert sch.load_schedule(service.db) == sch.DEFAULT_SCHEDULE

    assert any("the defaults are in force" in record.getMessage() for record in caplog.records)


def test_the_run_reads_its_moments_from_the_schedule(settings: Settings) -> None:
    """`DayRuns.day_of` -- the claim of a run -- takes `S`, the cutoff and `site:` from the stored schedule."""

    service = discovery_service(settings)
    owner = str(service.admin_account_id)
    g = datetime(2026, 10, 13, 3, 0)  # 06:00 in Moscow

    default = service.runs.day_of(owner, NIGHT)
    assert default is not None
    assert (default.submit_at, default.cutoff_at, default.site_at, default.generate_at) == (
        g - timedelta(minutes=60), g - timedelta(minutes=10), g - timedelta(hours=3), g
    )

    sch.store_schedule(service.db, {"submit_min": 90, "cutoff_min": 15, "site_min": 240}, by="operator")
    moved = service.runs.day_of(owner, NIGHT)

    assert moved is not None
    assert (moved.submit_at, moved.cutoff_at, moved.site_at, moved.generate_at) == (
        g - timedelta(minutes=90), g - timedelta(minutes=15), g - timedelta(hours=4), g
    )


def test_the_operators_command_shows_sets_and_resets(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "service.sqlite3"
    database = Database(str(path))
    database.init_schema()
    database.conn.close()

    assert sch.main(["--database", str(path), "show"]) == 0
    assert capsys.readouterr().out.splitlines() == ["submit_min: 60", "cutoff_min: 10", "site_min: 180", "grace_min: 20"]

    assert sch.main(["--database", str(path), "set", "submit_min=90"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "submit_min: 90"

    with pytest.raises(SystemExit, match="cutoff_min must be 5 to 30"):
        sch.main(["--database", str(path), "set", "cutoff_min=40"])

    assert sch.main(["--database", str(path), "reset"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "submit_min: 60"


def test_the_command_never_makes_a_database(tmp_path: Path) -> None:
    missing = tmp_path / "nothing.sqlite3"

    with pytest.raises(SystemExit, match="database not found"):
        sch.main(["--database", str(missing), "show"])

    assert not missing.exists()
