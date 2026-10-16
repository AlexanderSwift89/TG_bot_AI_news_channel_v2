"""A refusal for money names the asker's own sums only (G-S2, finding I-3).

Wave 2 put the platform's ceiling of the day into `discovery_billing`
(`app/discovery/paid.py`, step DS-2.2): a paid step the platform pays for -- a
moderator's parse or save of a brief in the shadow -- asks `ensure_platform_cap`
first, and the route answers a refusal with its text. That text named what the
platform spent today on v2 -- every other owner's shadows and briefs, the
administrator's own -- and the operator's ceiling. The same way, with a
monthly limit on the administrator, the refusal of the payer's month named the
administrator's month, v1 included (`app/budget.py`).

Now the refusal of a bill that is not the asker's says that the limit is
reached and nothing more; the sums are in the log. An owner who pays for their
own step is told their own month, as before, and the administrator -- the
platform itself -- the platform's day.
"""

from __future__ import annotations

import logging
import uuid

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.budget import BUDGET_FX_SETTING_KEY, BudgetExhausted
from app.config import Settings
from app.discovery import limits, modes, paid
from app.discovery.limits import PLATFORM_LIMIT_DETAIL, PlatformLimitReached
from app.discovery.paid import PAYER_BUDGET_DETAIL
from app.moderation_api import build_app
from app.usage_tracking import STATUS_OK, UsageRecord, stamp_scope, usage_account, usage_owner
from tests._topic_policy import discovery_service

PASSWORD = "rt-iso-platform-pass-01"
PARSE = "/api/moderation/discovery/briefs/parse"
TOPIC = {"level": "topic", "topic_slug": "housing", "source_text": "Новости рынка жилья Казани и решения застройщиков"}


def _ledger(service, *, account: str, owner_kind: str, owner_id: str, units: int) -> None:
    with usage_account(account), usage_owner(owner_kind, owner_id):
        record = stamp_scope(
            UsageRecord(call_id=uuid.uuid4().hex, kind="search_submit", provider="yandexsearch", model="web-async", status=STATUS_OK, units=units)
        )
    service.db.insert_usage(record)


def _moderator(service, login: str = "editor.spy") -> str:
    moderator = new_account_id()
    service.db.insert_account(
        account_id=moderator, login=login, role=ROLE_MODERATOR, password_hash=hash_password(PASSWORD), email=f"{login}@ainewsdesk.ru"
    )
    modes.store_switch(service, True, by="test")
    modes.store_mode(service, moderator, modes.MODE_SHADOW, by="test")
    return moderator


def _client(service, sign_in) -> TestClient:
    client = TestClient(build_app(settings=service.settings, service=service))
    sign_in(client, "editor.spy", PASSWORD)
    return client


def _no_sums(detail: str) -> bool:
    return "RUB" not in detail and not any(character.isdigit() for character in detail)


def test_a_moderators_parse_is_not_told_the_platforms_spend_of_the_day(settings: Settings, sign_in, caplog) -> None:
    service = discovery_service(settings)
    _moderator(service)
    limits.store_platform_cap(service.db, "1", by="test")
    # Another owner's shadow run of today, paid by the platform: 1000 deferred requests.
    _ledger(service, account=str(service.admin_account_id), owner_kind="discovery_run", owner_id="run-of-another-owner", units=1000)

    with caplog.at_level(logging.WARNING, logger="app.discovery.limits"):
        answer = _client(service, sign_in).post(PARSE, json=TOPIC)

    assert answer.status_code == 409 and answer.json()["code"] == "platform_limit_reached"
    assert answer.json()["detail"] == PLATFORM_LIMIT_DETAIL and _no_sums(PLATFORM_LIMIT_DETAIL)
    # The operator still reads the sums, in the log.
    assert "of 1.000000 RUB spent on search today" in caplog.text


def test_nor_the_administrators_month_when_it_has_a_limit(settings: Settings, sign_in, caplog) -> None:
    """The payer of a shadow step is the platform; `owner_billing` checks the payer's month first, and its
    refusal named the administrator's spend of the month -- v1 included."""

    service = discovery_service(settings)
    _moderator(service)
    admin = str(service.admin_account_id)
    with service.db.lock:
        service.db.conn.execute("UPDATE moderator_accounts SET monthly_budget_rub_micros = 1000000 WHERE account_id = ?", (admin,))
        service.db.conn.commit()
    # The administrator's own v1 spend of the month.
    _ledger(service, account=admin, owner_kind="draft", owner_id="draft-1", units=1000)

    with caplog.at_level(logging.WARNING, logger="app.discovery.paid"):
        answer = _client(service, sign_in).post(PARSE, json=TOPIC)

    assert answer.status_code == 409 and answer.json()["code"] == "budget_exhausted"
    assert answer.json()["detail"] == PAYER_BUDGET_DETAIL and _no_sums(PAYER_BUDGET_DETAIL)
    assert " of 1.000000 RUB spent in " in caplog.text


def test_an_owner_paying_for_their_own_step_is_told_their_own_month(settings: Settings) -> None:
    """The one change of v1's text is none: the owner who pays sees their own limit, as v1 shows it."""

    service = discovery_service(settings)
    moderator = _moderator(service)
    with service.db.lock:
        service.db.conn.execute(
            "UPDATE moderator_accounts SET monthly_budget_rub_micros = 1000000 WHERE account_id = ?", (moderator,)
        )
        service.db.conn.commit()
    _ledger(service, account=moderator, owner_kind="draft", owner_id="draft-1", units=1000)

    with pytest.raises(BudgetExhausted) as through_v2:
        with paid.discovery_billing(service, moderator, payer=moderator):
            pass
    with pytest.raises(BudgetExhausted) as through_v1:
        with service.owner_billing(moderator):
            pass

    assert str(through_v2.value) == str(through_v1.value)
    assert str(through_v2.value).startswith("budget exhausted: ") and " of 1.000000 RUB spent in " in str(through_v2.value)


def test_the_administrator_is_told_the_platforms_day(settings: Settings) -> None:
    service = discovery_service(settings)
    admin = str(service.admin_account_id)
    limits.store_platform_cap(service.db, "1", by="test")
    _ledger(service, account=admin, owner_kind="discovery_run", owner_id="run-1", units=1000)

    with pytest.raises(PlatformLimitReached, match=r"of 1\.000000 RUB spent on search today"):
        with paid.discovery_billing(service, admin, payer=admin):
            pass
    # Anybody else's step the platform pays for: the ceiling, no sum.
    with pytest.raises(PlatformLimitReached) as refused:
        with paid.discovery_billing(service, "acct-moderator", payer=admin):
            pass
    assert str(refused.value) == PLATFORM_LIMIT_DETAIL


def test_a_missing_dollar_rate_still_says_so(settings: Settings) -> None:
    """U-2: the refusal for a missing rate names no sum, and the operator needs to read why."""

    service = discovery_service(settings)
    with service.db.lock:
        service.db.conn.execute("DELETE FROM runtime_settings WHERE key = ?", (BUDGET_FX_SETTING_KEY,))
        service.db.conn.commit()

    with pytest.raises(PlatformLimitReached, match="no USD -> RUB rate"):
        with paid.discovery_billing(service, "acct-moderator", payer=str(service.admin_account_id)):
            pass
