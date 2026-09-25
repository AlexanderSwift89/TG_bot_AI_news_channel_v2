"""The switch of the «Для бизнеса» page (`presale-landing-leads-v1`, decision 12).

The page is static: the deploy uploads it to REG.RU, and nothing on this
service can take the files down again. What the service holds is the switch.
The administrator flips it from the console; every page of the site asks
`GET /api/public/landing` on load -- the landing sends a visitor to the
showcase while it is off, and links to it stay hidden -- and the intake of
applications is closed while the page is off, on top of `LEADS_ENABLED`.

A publication switch, not an access control: the HTML stays public on the
static host, and a visitor whose browser cannot reach the service sees the
page. Taking the page down for good is a deploy (or a redirect in the hosting
panel), `docs/deployment/deployment-guide.ru.md` §7.1.

Off by default, so the page is launched on purpose rather than by a deploy.
The value lives in `runtime_settings` -- one row, no schema change -- and is
kept in memory as well, because every page view of the site reads it and
must not queue behind a write that holds `db.lock`.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.db import Database

LANDING_SETTING_KEY = "landing_enabled"
_ON = "true"
_OFF = "false"


@dataclass(frozen=True, slots=True)
class LandingState:
    enabled: bool
    updated_at: str | None
    updated_by: str | None


def read_landing_state(db: Database) -> LandingState:
    row = db.read_runtime_setting_entry(LANDING_SETTING_KEY)
    if row is None:
        return LandingState(enabled=False, updated_at=None, updated_by=None)
    return LandingState(
        enabled=str(row["value"]) == _ON,
        updated_at=row["updated_at"],
        updated_by=row["updated_by"],
    )


def store_landing_enabled(db: Database, enabled: bool, by: str | None) -> LandingState:
    """Write the switch and read it back.

    `write_runtime_setting` commits on the shared connection and expects its
    caller to hold the lock; the console's request holds none, so this does.
    """

    with db.lock:
        db.write_runtime_setting(LANDING_SETTING_KEY, _ON if enabled else _OFF, updated_by=by)
    return read_landing_state(db)


class LandingSwitch:
    """The switch as the routes read it: loaded once, rewritten on every flip.

    One process serves the site (a single API replica, README), so the copy in
    memory cannot drift from the row: the only writer is `set`, which writes the
    row first and then replaces the copy. Replacing a reference is atomic, so a
    reader on another thread sees either the old state or the new one.
    """

    def __init__(self, db: Database) -> None:
        self._db = db
        self._state = read_landing_state(db)

    @property
    def state(self) -> LandingState:
        return self._state

    @property
    def enabled(self) -> bool:
        return self._state.enabled

    def set(self, enabled: bool, by: str | None) -> LandingState:
        self._state = store_landing_enabled(self._db, enabled, by)
        return self._state
