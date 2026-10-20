"""The effective mode of an owner: one answer for the tick, the run, the payer and the routes.

Plan §2.4 of `docs/discovery/stage2/plan.md` (ADR-D01 item 4, ADR-D02 item 4).
A mode is stored per owner -- `off`, `shadow` or `live`, in
`account_settings.discovery_mode`, written by the administrator -- and what
acts is the effective mode, the first rule that applies:

1. the stored mode is `off`, or `DISCOVERY_ENABLED=false`, or the
   administrator's switch of new paid steps is off -> `off`. An owner whose
   stored mode is `live` then gets their `fallback` in the tick (step 3.6b);
2. a stored `live` of anybody but the administrator while
   `DISCOVERY_LIVE_ENABLED=false` -> `shadow` (decision R-D27: no client in
   `live` before the lawyer answers);
3. otherwise the stored mode.

Who pays follows the effective mode, never the stored one (plan §2.6): in the
shadow the platform -- the administrator's account -- in `live` the owner; in
`off` nothing paid starts at all, so there is no payer to name.

Built in step DS-1.5 rather than 1.7, because the votes of level T are the
first paid steps that need a payer; the route that writes the stored mode, and
its refusal of `live` before step 4.4b (`LIVE_NOT_AVAILABLE_DETAIL`), are step
1.7's (`app/api/discovery.py`). The administrator's switch is a row of
`runtime_settings`, like the switch of the landing page (`app/landing.py`):
flipped without a deploy, off by default.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.owner_settings import AccountSettingsStore

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.service import AINewsService

MODE_OFF = "off"
MODE_SHADOW = "shadow"
MODE_LIVE = "live"
MODES = (MODE_OFF, MODE_SHADOW, MODE_LIVE)

# `account_settings`: the stored mode of one owner.
MODE_SETTING_KEY = "discovery_mode"
# `runtime_settings`: the administrator's switch of new paid steps of v2.
SWITCH_SETTING_KEY = "discovery_enabled"
_ON = "true"
_OFF = "false"

# The refusal of a paid step of v2 for an owner whose effective mode is `off`.
DISCOVERY_OFF_DETAIL = "discovery is off for this owner"
# Every route of v2 while `DISCOVERY_ENABLED` is off (`app/api/discovery.py`).
DISCOVERY_DISABLED_DETAIL = "discovery is disabled on this service"
# The route of the stored mode refuses `live` to everybody, the administrator
# included, until level P stands (step 4.4b, decision R-D27): a post of v2 must
# not reach the one production channel before its marks are checked. The
# function below keeps accepting it -- the tests of the payer need a stored
# `live`, and step 4.4b lifts the route's refusal, not this module's.
LIVE_NOT_AVAILABLE_DETAIL = "discovery mode live is not available before level P (step 4.4b)"


class DiscoveryOff(ValueError):
    """A step of v2 was asked of an owner whose effective mode is `off`; nothing was sent."""

    def __init__(self, detail: str = DISCOVERY_OFF_DETAIL) -> None:
        super().__init__(detail)


def stored_mode(value: str | None) -> str:
    """A stored value as a mode: anything that is not a mode reads as `off`."""

    text = (value or "").strip()
    return text if text in MODES else MODE_OFF


def effective_mode(
    *,
    stored: str | None,
    discovery_enabled: bool,
    switch_on: bool,
    live_enabled: bool,
    is_admin: bool,
) -> str:
    """The mode that acts, by the first rule of plan §2.4 that applies. A pure function."""

    mode = stored_mode(stored)
    if mode == MODE_OFF or not discovery_enabled or not switch_on:
        return MODE_OFF
    if mode == MODE_LIVE and not is_admin and not live_enabled:
        return MODE_SHADOW
    return mode


def _owner(service: AINewsService, owner: str | None) -> str | None:
    return owner or service.admin_account_id


def read_stored_mode(service: AINewsService, owner: str | None) -> str:
    account = _owner(service, owner)
    if account is None:
        return MODE_OFF
    with service.db.lock:
        return stored_mode(AccountSettingsStore(service.db, account).read(MODE_SETTING_KEY))


def switch_is_on(service: AINewsService) -> bool:
    with service.db.lock:
        return service.db.read_runtime_setting(SWITCH_SETTING_KEY) == _ON


def switch_state(service: AINewsService) -> dict[str, object]:
    """The administrator's switch as the console shows it: on or off, and who flipped it when."""

    with service.db.lock:
        row = service.db.read_runtime_setting_entry(SWITCH_SETTING_KEY)
    if row is None:
        return {"enabled": False, "updated_at": None, "updated_by": None}
    return {"enabled": row["value"] == _ON, "updated_at": row["updated_at"], "updated_by": row["updated_by"]}


def mode_for(service: AINewsService, owner: str | None) -> str:
    """The effective mode of `owner` (the administrator for `None`), read now.

    Reads two rows under `db.lock` and releases it: the caller goes on to the
    network outside both service locks.
    """

    account = _owner(service, owner)
    return effective_mode(
        stored=read_stored_mode(service, account),
        discovery_enabled=bool(service.settings.discovery_enabled),
        switch_on=switch_is_on(service),
        live_enabled=bool(service.settings.discovery_live_enabled),
        is_admin=account is not None and account == service.admin_account_id,
    )


def store_mode(service: AINewsService, owner: str, mode: str, *, by: str | None) -> None:
    """Write an owner's stored mode. The administrator's action: its route is step 1.7."""

    if mode not in MODES:
        raise ValueError(f"discovery mode must be one of {', '.join(MODES)}")
    with service.db.lock:
        AccountSettingsStore(service.db, owner).write(MODE_SETTING_KEY, mode, by)


def store_switch(service: AINewsService, enabled: bool, *, by: str | None) -> None:
    """Flip the administrator's switch of new paid steps of v2."""

    with service.db.lock:
        service.db.write_runtime_setting(SWITCH_SETTING_KEY, _ON if enabled else _OFF, updated_by=by)


def payer_for(service: AINewsService, owner: str | None, mode: str) -> str:
    """Whose bill a paid step of the owner's goes on (plan §2.6): the platform in the shadow, the owner in `live`.

    The platform is the administrator's account (ADR-D02 item 4). In `off`
    there is no paid step to bill: `DiscoveryOff`.
    """

    if mode == MODE_OFF:
        raise DiscoveryOff()
    account = _owner(service, owner)
    platform = service.admin_account_id
    if mode == MODE_SHADOW:
        if platform is None:
            raise ValueError("the platform has no administrator to bill a shadow step to")
        return platform
    if account is None:
        raise ValueError("a live step needs its owner")
    return account
