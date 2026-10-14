"""A request `require_billing` stopped at its transport never left, and is booked so (G-S2 A-2).

Every transport of `SearchClient` opens with `require_billing` (ADR-D02): under
a service lock, without a context, or when the price list cannot be read
within `PRICE_LIST_WAIT_SECONDS` (`db.lock` busy), it refuses before a byte is
built -- with `paid.BillingRefused`, a class of its own. The client reads it
as a request that certainly never reached the provider: the operation is
`failed`/`not_sent`, the unit of the owner's day goes back (I-D6), the
journal of 13.53 says `not_sent`, the breaker counts no failure of the
provider, and the rest of the batch stays -- the next request would be refused
the same way. A synchronous search and a Wordstat request give theirs back
the same way, and a Wordstat request so refused is none of its version's three.

Red team G-S2, role 3, finding A-2 (the test was
`tests/test_rt_a_transport_refusal.py`). The trigger is the real one: `db.lock`
held by another thread for longer than the price list may wait, between the
operation's row and the request. No network: the fake provider of
`tests/discovery/test_search_client.py`.
"""

from __future__ import annotations

import threading
import time

import pytest

from app.config import Settings
from app.discovery import paid
from app.discovery import search_client as sc
from tests.discovery.test_search_client import World, _journal, _operations, _query, _submit, _used, _world, submitted


def _contend(world: World, holders: list[threading.Thread], seconds: float = 0.6) -> None:
    """Another thread's write that holds `db.lock` longer than the price list may wait."""

    held = threading.Event()

    def hold() -> None:
        with world.service.db.lock:
            held.set()
            time.sleep(seconds)

    holder = threading.Thread(target=hold, daemon=True)
    holder.start()
    holders.append(holder)
    held.wait(5)


def test_a_request_refused_before_the_wire_gives_its_unit_back(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    world = _world(settings)
    world.api.answer("async", submitted())
    monkeypatch.setattr(paid, "PRICE_LIST_WAIT_SECONDS", 0.2)
    holders: list[threading.Thread] = []
    insert = world.client._insert_submitting

    def insert_then_contend(*args, **kwargs):
        written = insert(*args, **kwargs)
        _contend(world, holders)
        return written

    monkeypatch.setattr(world.client, "_insert_submitting", insert_then_contend)

    try:
        [outcome] = _submit(world)
    finally:
        for holder in holders:
            holder.join(5)

    # Nothing reached the provider: `require_billing` refused at the transport.
    assert world.api.sent("async") == []
    [row] = _operations(world.service)
    [query] = _journal(world.service)
    assert (outcome.outcome, outcome.code, row["state"], row["reason"]) == (
        sc.NOT_SENT, sc.CODE_BILLING_REFUSED, "failed", sc.CODE_NOT_SENT
    ), f"booked as {outcome.outcome}/{row['state']}/{row['reason']} -- a request that may have been paid for"
    assert _used(world.service, world.owner) == (0, 1), "the unit of the day of a request that never left went back"
    assert (query["outcome"], query["error"]) == ("not_sent", sc.CODE_BILLING_REFUSED)
    assert world.client.breakers["web"]._consecutive == 0
    assert world.client.hourly["async"].used() == 0
    # Nothing was asked of anybody: no row of the ledger.
    assert world.service.db.conn.execute("SELECT COUNT(*) FROM generation_usage").fetchone()[0] == 0


def test_the_rest_of_a_batch_stays_once_a_request_was_refused(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    world = _world(settings)
    world.api.answer("async", submitted())
    calls = {"count": 0}
    real = paid.require_billing

    def refuse_the_first(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 2:  # the first is the payer's check at the entry, the second the first request's
            raise paid.BillingRefused("require_billing: the price list was not readable in time")
        return real(*args, **kwargs)

    monkeypatch.setattr(sc, "require_billing", refuse_the_first)

    outcomes = _submit(world, _query("ипотека Казань"), _query("новостройки Казань"), _query("ипотека ставки Казань"))

    assert world.api.sent("async") == []
    assert [(outcome.outcome, outcome.code) for outcome in outcomes] == [(sc.NOT_SENT, sc.CODE_BILLING_REFUSED)] * 3
    # One row was written before its request was refused; the other two were never tried.
    assert [(row["state"], row["reason"]) for row in _operations(world.service)] == [("failed", sc.CODE_NOT_SENT)]
    assert _used(world.service, world.owner) == (0, 3)


def test_a_synchronous_search_and_wordstat_refused_at_their_transport_never_left(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _world(settings)
    real = paid.require_billing
    calls = {"count": 0}

    def refuse_at_the_transport(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] % 2 == 0:  # every call's second check: its transport's
            raise paid.BillingRefused("require_billing: the price list was not readable in time")
        return real(*args, **kwargs)

    monkeypatch.setattr(sc, "require_billing", refuse_at_the_transport)

    with world.billing():
        with pytest.raises(paid.BillingRefused):
            world.client.search_sync(_query(), world.scope())
        with pytest.raises(paid.BillingRefused):
            world.client.wordstat_top("ипотека Казань", world.scope(purpose=sc.PURPOSE_PLAN, run_id=None))

    assert world.api.calls == []
    assert [(row["channel"], row["outcome"], row["error"]) for row in _journal(world.service)] == [
        ("search_sync", "not_sent", sc.CODE_BILLING_REFUSED),
        ("wordstat", "not_sent", sc.CODE_BILLING_REFUSED),
    ]
    assert _used(world.service, world.owner) == (0, 1)
    assert _used(world.service, world.owner, "search", "sync") == (0, 1)
    assert _used(world.service, world.owner, "wordstat") == (0, 1)
    # A Wordstat request that never left is none of the version's three.
    assert world.client._wordstat_asked(world.scope(purpose=sc.PURPOSE_PLAN, run_id=None)) == 0
    assert world.client.breakers["web"]._consecutive == 0 and world.client.breakers["wordstat"]._consecutive == 0
