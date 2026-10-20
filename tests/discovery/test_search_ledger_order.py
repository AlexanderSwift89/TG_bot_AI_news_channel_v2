"""A paid deferred request has its row of the ledger even when its journal row cannot be written (G-S2 A-10).

`SearchClient._submit_one` wrote the operation's id into the journal of 13.53
(`discovery_queries`) before the row of the ledger: a database refusing that
write left a request the provider had accepted -- and billed -- without a
line of spend, which the budget and the reconciliation with the bill never
see. The money comes first now; the journal's write failing is a defect the
caller sees, and the batch counts as sent (I-D9).

Red team G-S2, role 3, finding A-10. No network: the fake provider of
`tests/discovery/test_search_client.py`.
"""

from __future__ import annotations

import sqlite3

import pytest

from app.config import Settings
from tests.discovery.test_search_client import _ledger, _operations, _submit, _world, submitted


def test_a_request_the_provider_accepted_is_on_the_ledger_though_its_journal_row_failed(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _world(settings)
    world.api.answer("async", submitted("spp0000000000042"))
    update = world.client._update

    def journal_refuses(table, row_id, values, **kwargs):
        if table == "discovery_queries" and "operation_id" in values:
            raise sqlite3.OperationalError("database is locked")
        return update(table, row_id, values, **kwargs)

    monkeypatch.setattr(world.client, "_update", journal_refuses)

    with pytest.raises(sqlite3.OperationalError):
        _submit(world)

    [row] = _operations(world.service)
    assert (row["state"], row["operation_id"]) == ("submitted", "spp0000000000042")
    [line] = _ledger(world.service)
    assert (line["kind"], line["status"], line["model"]) == ("search_submit", "ok", "web-async")
    assert line["cost_micros"] is not None
