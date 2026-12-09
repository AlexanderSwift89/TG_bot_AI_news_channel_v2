"""The effective mode of an owner and who pays for it (`app/discovery/modes.py`, plan §2.4 and §2.6).

One function answers for the tick, the run, the payer and the routes; its
rules apply in order, the first that applies deciding. The table below runs
every combination of the five inputs and computes the expected mode from the
plan's wording, rule by rule, independently of the code under test.
"""

from __future__ import annotations

import itertools

import pytest

from app.discovery import modes
from tests._topic_policy import add_moderator, discovery_service

STORED = (None, "", "off", "shadow", "live", "LIVE", "something")


def _expected(stored, enabled: bool, switch: bool, live: bool, admin: bool) -> str:
    mode = stored if stored in ("off", "shadow", "live") else "off"
    # 1. Stored off, the environment's off, or the administrator's switch off.
    if mode == "off" or not enabled or not switch:
        return "off"
    # 2. A stored live of anybody but the administrator before the lawyer's answers.
    if mode == "live" and not admin and not live:
        return "shadow"
    # 3. Otherwise the stored mode.
    return mode


@pytest.mark.parametrize(
    ("stored", "enabled", "switch", "live", "admin"),
    list(itertools.product(STORED, (False, True), (False, True), (False, True), (False, True))),
)
def test_every_combination_follows_the_first_rule_that_applies(stored, enabled, switch, live, admin) -> None:
    assert modes.effective_mode(
        stored=stored, discovery_enabled=enabled, switch_on=switch, live_enabled=live, is_admin=admin
    ) == _expected(stored, enabled, switch, live, admin)


def test_the_stored_mode_is_off_until_the_administrator_writes_one(settings) -> None:
    service = discovery_service(settings)
    owner = add_moderator(service)
    modes.store_switch(service, True, by="test")

    assert modes.read_stored_mode(service, owner) == modes.MODE_OFF
    assert modes.mode_for(service, owner) == modes.MODE_OFF

    modes.store_mode(service, owner, modes.MODE_SHADOW, by="admin:test")
    assert modes.mode_for(service, owner) == modes.MODE_SHADOW


def test_the_switch_is_off_until_it_is_flipped(settings) -> None:
    service = discovery_service(settings)
    owner = add_moderator(service)
    modes.store_mode(service, owner, modes.MODE_SHADOW, by="admin:test")

    assert not modes.switch_is_on(service)
    assert modes.mode_for(service, owner) == modes.MODE_OFF
    modes.store_switch(service, True, by="admin:test")
    assert modes.mode_for(service, owner) == modes.MODE_SHADOW
    modes.store_switch(service, False, by="admin:test")
    assert modes.mode_for(service, owner) == modes.MODE_OFF


def test_a_moderators_live_acts_as_shadow_and_the_administrators_as_live(settings) -> None:
    service = discovery_service(settings)
    owner = add_moderator(service)
    modes.store_switch(service, True, by="admin:test")
    modes.store_mode(service, owner, modes.MODE_LIVE, by="admin:test")
    modes.store_mode(service, service.admin_account_id, modes.MODE_LIVE, by="admin:test")

    assert modes.mode_for(service, owner) == modes.MODE_SHADOW
    assert modes.mode_for(service, service.admin_account_id) == modes.MODE_LIVE
    # `None` is the administrator, as everywhere in the service.
    assert modes.mode_for(service, None) == modes.MODE_LIVE


def test_an_unknown_mode_is_not_stored(settings) -> None:
    service = discovery_service(settings)
    owner = add_moderator(service)

    with pytest.raises(ValueError, match="discovery mode must be one of"):
        modes.store_mode(service, owner, "everything", by="admin:test")


def test_the_payer_follows_the_effective_mode(settings) -> None:
    """Plan §2.6: the platform -- the administrator's account -- pays in the
    shadow, the owner in `live`; in `off` nothing paid starts."""

    service = discovery_service(settings)
    owner = add_moderator(service)

    assert modes.payer_for(service, owner, modes.MODE_SHADOW) == service.admin_account_id
    assert modes.payer_for(service, owner, modes.MODE_LIVE) == owner
    with pytest.raises(modes.DiscoveryOff):
        modes.payer_for(service, owner, modes.MODE_OFF)
