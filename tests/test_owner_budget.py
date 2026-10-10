"""The monthly ceiling: refused before the call, never in the middle of one.

Decision 8 of `openspec/specs/product-decisions.md`. What matters here is the
*moment* of the refusal -- the generator must not be reached and the ledger must
not gain a line -- and the arithmetic behind the number the refusal quotes: the
desk's month, no floats, and a currency with no exchange rate reported instead
of counted as nothing. How a limit and a rate are typed, and what is refused
rather than rounded, is `form-input-contracts-v1`.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from app.api.errors import moderation_error_code
from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.budget import (
    BUDGET_FX_SETTING_KEY,
    BudgetExhausted,
    ensure_budget,
    fx_from_text,
    month_bounds,
    month_key,
    parse_fx,
    rub_micros_from_text,
    to_rub,
)
from app.service import AINewsService
from app.usage_pricing import MICRO, format_micros
from app.usage_tracking import STATUS_OK

# The month a budget is measured in is the month the desk is living through --
# `service.budget_state()` reads the service clock -- so a seeded line of the
# ledger has to be dated by that same clock rather than by a literal, or these
# tests would pass only in the month they were written.
FIXED = date(2026, 9, 23)


def _today(service: AINewsService) -> date:
    return datetime.now(tz=ZoneInfo(service.settings.timezone)).date()


@pytest.fixture()
def moderator_id(service: AINewsService) -> str:
    account_id = new_account_id()
    service.db.insert_account(
        account_id=account_id,
        login="editor.two",
        role=ROLE_MODERATOR,
        password_hash=hash_password("owner-budget-pass"),
        email="editor.two@ainewsdesk.ru",
    )
    return account_id


def _line(
    service: AINewsService,
    account_id: str,
    *,
    day: str,
    currency: str | None,
    cost_micros: int | None,
    suffix: str = "",
) -> None:
    """One line of the ledger against that account's material.

    Written straight into the table. What a budget reads is `local_day`,
    `currency` and `cost_micros`, and these tests need those exact -- how a call
    is priced from the rate list is `test_usage_ledger.py`'s subject, and going
    through it here would tie the arithmetic of a ceiling to the price of a model.
    """

    service.db.conn.execute(
        """
        INSERT INTO generation_usage(
          call_id, attempt, created_at, local_day, actor, trigger, owner_kind, owner_id,
          account_id, kind, category, round, provider, model, status, units,
          input_tokens, output_tokens, currency, cost_micros, rate_ids_json, raw_usage_json
        )
        VALUES(?, 1, ?, ?, 'scheduler', 'scheduled', 'draft', 'draft-one', ?, 'post_summary',
               'text', 0, 'gigachat', 'GigaChat-2-Max', ?, 0, 1000, 100, ?, ?, '[]', '{}')
        """,
        (
            f"{account_id}-{day}-{cost_micros}-{currency}{suffix}",
            f"{day}T12:00:00",
            day,
            account_id,
            STATUS_OK,
            currency,
            cost_micros,
        ),
    )
    service.db.conn.commit()


def _spend(
    service: AINewsService,
    account_id: str,
    roubles: int,
    *,
    day: str | None = None,
    currency: str = "RUB",
) -> None:
    """Spend on a day of the current month unless another day is named."""

    _line(
        service,
        account_id,
        day=day or _today(service).isoformat(),
        currency=currency,
        cost_micros=roubles * MICRO,
    )


def _limit(service: AINewsService, account_id: str, roubles: str | None) -> None:
    service.db.update_account(
        account_id,
        monthly_budget_rub_micros=rub_micros_from_text(roubles) if roubles is not None else None,
    )


def _count(service: AINewsService, table: str) -> int:
    return service.db.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def _trap_the_sources(monkeypatch: pytest.MonkeyPatch, service: AINewsService) -> None:
    """The feeds and GNews as traps rather than watched calls.

    Free today, but the ceiling is checked before any network call (ADR-003
    §3): a paid search standing where a feed stands now would otherwise be
    bought for a month that is already spent.
    """

    def trap(*args, **kwargs):
        raise AssertionError("the sources were asked after the budget ran out")

    monkeypatch.setattr(service.sources, "fetch_rss", trap)
    monkeypatch.setattr(service.sources, "fetch_gnews", trap)


# A plan of their own, so that a refusal is the budget's alone: a moderator
# registered today starts with no topics (`moderator-empty-topic-plan-v1`).
TOPIC_PLAN = {
    "topics": [
        {
            "slug": "pharma_rules",
            "label_ru": "Регуляторика фармрынка",
            "label_en": "Pharma regulation",
            "keywords": ["фарма", "регистрация"],
        }
    ],
    "schedule": {str(weekday): "pharma_rules" for weekday in range(5)},
}


# --- The arithmetic ---------------------------------------------------------------


def test_a_month_is_the_desks_month() -> None:
    assert month_key(FIXED) == "2026-09"
    assert month_bounds("2026-09") == ("2026-09-01", "2026-09-30")
    assert month_bounds("2026-02") == ("2026-02-01", "2026-02-28")
    assert month_bounds("2026-12") == ("2026-12-01", "2026-12-31")


def test_dollars_are_converted_and_anything_else_is_reported() -> None:
    """A currency the administrator has entered no rate for is not zero. It is
    money the total does not include, and the card has to be able to say so."""

    total, unconverted = to_rub({"RUB": 3 * MICRO, "USD": 2 * MICRO}, Decimal("90"))
    assert (total, unconverted) == (183 * MICRO, {})

    total, unconverted = to_rub({"RUB": 3 * MICRO, "USD": 2 * MICRO, "EUR": MICRO}, None)
    assert total == 3 * MICRO
    assert unconverted == {"USD": 2 * MICRO, "EUR": MICRO}

    assert parse_fx(None) is None and parse_fx("") is None
    assert parse_fx("nonsense") is None and parse_fx("-1") is None
    assert parse_fx("92.5") == Decimal("92.5")


def test_a_limit_is_read_as_a_person_types_it() -> None:
    """A Russian keypad types a comma, and a sum is grouped by spaces -- the
    plain one, or the no-break, thin and narrow no-break ones a copied figure
    brings along. None of that changes the amount."""

    assert rub_micros_from_text("300") == 300 * MICRO
    assert rub_micros_from_text(" 300.50 ") == 300_500_000
    for typed in (
        "1 500,50",
        " 1 500,50 ₽",
        "1\u00a0500,50",
        "1\u2009500,50",
        "1\u202f500,50",
        "1500.50",
        "1500,5",
    ):
        assert rub_micros_from_text(typed) == 1_500_500_000, typed
    # Zero is kept as "generation forbidden"; the ceiling itself is allowed.
    assert rub_micros_from_text("0") == 0
    assert rub_micros_from_text("10000000") == 10_000_000 * MICRO
    assert rub_micros_from_text("10 000 000,00") == 10_000_000 * MICRO
    with pytest.raises(ValueError, match="monthly budget must"):
        rub_micros_from_text("")
    with pytest.raises(ValueError, match="monthly budget must not be negative"):
        rub_micros_from_text("-5")


@pytest.mark.parametrize(
    "typed",
    [
        "300.505",
        "300,505",
        "1e5",
        "NaN",
        "sNaN",
        "Infinity",
        "-Infinity",
        "-0.01",
        "-0",
        "１２３",
        "1_000",
        "+5",
        ".5",
        "5.",
        "1,2,3",
        "1,500.50",
        "1.500,50",
        "10000000.01",
        "9" * 32,
        "₽",
        "abc",
    ],
)
def test_a_limit_is_refused_rather_than_rounded_or_crashed(typed: str) -> None:
    """Every refusal is a `ValueError` the transport reads as `budget_invalid`.

    `Decimal` alone would round the first one, read the exponent, full-width
    digits and underscores as numbers, and raise `InvalidOperation` or
    `OverflowError` -- a 500 -- on NaN and Infinity.
    """

    with pytest.raises(ValueError, match="^monthly budget must") as refused:
        rub_micros_from_text(typed)
    assert moderation_error_code(str(refused.value)) == "budget_invalid"


@pytest.mark.parametrize("kopecks", [0, 1, 10, 99, 100, 30_050, 150_000, 150_050, 150_001, 1_000_000_000])
def test_the_budgets_own_format_is_accepted_back(kopecks: int) -> None:
    """`limit_rub` in the budget answer is `format_micros`, six decimals.

    Sent back unchanged -- the console fills its field from it -- it must read
    as the same sum: zeros at the end of a fraction are not precision. That is
    not rounding, so a sum with a third significant decimal is still refused.
    """

    micros = kopecks * (MICRO // 100)
    assert rub_micros_from_text(format_micros(micros)) == micros
    assert rub_micros_from_text(format_micros(micros).replace(".", ",")) == micros


def test_zeros_at_the_end_do_not_hide_a_third_decimal() -> None:
    for typed in ("300.505000", "300.5050001", "300,5050"):
        with pytest.raises(ValueError, match="at most two decimal places"):
            rub_micros_from_text(typed)


def test_each_refusal_of_a_limit_says_what_is_wrong() -> None:
    with pytest.raises(ValueError, match="at most two decimal places"):
        rub_micros_from_text("300.505")
    with pytest.raises(ValueError, match="must not exceed 10000000 roubles"):
        rub_micros_from_text("10000000.01")
    with pytest.raises(ValueError, match="must not be negative"):
        rub_micros_from_text("-0")
    with pytest.raises(ValueError, match="like 1500.50"):
        rub_micros_from_text("1e5")


def test_a_rate_is_typed_like_money_and_stored_as_canonical_text() -> None:
    assert fx_from_text("92,5") == "92.5"
    assert fx_from_text(" 92.5 ") == "92.5"
    # Canonical: zeros at the end of the fraction are not kept, so one rate
    # typed two ways is stored as one text, and a legacy stored "92.500000"
    # can be saved back.
    assert fx_from_text("092,5000") == "92.5"
    assert fx_from_text("92.500000") == "92.5"
    assert fx_from_text("92.123400") == "92.1234"
    assert fx_from_text("92.0000") == "92"
    assert fx_from_text("1") == "1"
    assert fx_from_text("1000") == "1000"
    for typed in (
        "", "0", "0.99", "1000.0001", "92.12345", "92.123450", "Infinity", "NaN", "1e-30", "1e2", "-92", "９２",
    ):
        with pytest.raises(ValueError, match="^monthly budget must") as refused:
            fx_from_text(typed)
        assert moderation_error_code(str(refused.value)) == "budget_invalid", typed


def test_a_stored_rate_is_read_leniently_but_never_as_infinity() -> None:
    """A rate saved before the input rule keeps working; one that is not a
    sane finite number is "no rate", never an exception on every budget read."""

    assert parse_fx("92.5") == Decimal("92.5")
    assert parse_fx("1e2") == Decimal("100")
    for stored in ("Infinity", "-Infinity", "NaN", "sNaN", "1e999999", "0", "-1", "abc"):
        assert parse_fx(stored) is None, stored


# --- The state --------------------------------------------------------------------


def test_no_limit_means_no_ceiling(service: AINewsService, moderator_id: str) -> None:
    _spend(service, moderator_id, 1000)

    state = service.budget_state(moderator_id)

    assert state.limit_micros is None
    assert state.remaining_micros is None
    assert state.exhausted is False
    assert state.as_dict()["limit_rub"] is None
    assert state.as_dict()["spent_rub"] == "1000.000000"


def test_the_state_counts_only_this_owners_material(service: AINewsService, moderator_id: str) -> None:
    _spend(service, moderator_id, 7)
    _spend(service, str(service.admin_account_id), 11)

    assert service.budget_state(moderator_id).spent_micros == 7 * MICRO
    assert service.budget_state().spent_micros == 11 * MICRO


def test_a_month_ends(service: AINewsService, moderator_id: str) -> None:
    """Last month's spend is last month's. The ledger stamps `local_day` in the
    service timezone, so the boundary is the desk's midnight."""

    first_of_this_month = _today(service).replace(day=1)
    last_month = first_of_this_month - timedelta(days=1)
    _spend(service, moderator_id, 500, day=last_month.isoformat())
    _spend(service, moderator_id, 3)

    assert service.budget_state(moderator_id).spent_micros == 3 * MICRO


def test_the_dollar_half_of_a_bill_needs_the_administrators_rate(
    service: AINewsService, moderator_id: str
) -> None:
    _spend(service, moderator_id, 2, currency="USD")

    without = service.budget_state(moderator_id)
    assert without.spent_micros == 0
    assert without.unconverted == {"USD": 2 * MICRO}
    assert without.as_dict()["unconverted"] == {"USD": "2.000000"}

    service.runtime_settings.write(BUDGET_FX_SETTING_KEY, "90", "admin:alexa")
    with_rate = service.budget_state(moderator_id)

    assert with_rate.spent_micros == 180 * MICRO
    assert with_rate.unconverted == {}
    assert with_rate.as_dict()["fx"] == {
        "usd_rub": "90",
        "updated_at": with_rate.fx_updated_at,
    }


@pytest.mark.parametrize("stored", ["Infinity", "NaN", "1e999999", "not a rate"])
def test_a_stored_rate_that_is_not_a_number_is_no_rate_rather_than_a_crash(
    service: AINewsService, moderator_id: str, stored: str
) -> None:
    """The route used to accept `Infinity`, and once stored it made every budget
    read raise -- the card and the check on the way into a paid generation. A
    value like that now reads as "no rate": dollars are reported, not converted."""

    service.runtime_settings.write(BUDGET_FX_SETTING_KEY, stored, "admin:alexa")
    _limit(service, moderator_id, "300")
    _spend(service, moderator_id, 2, currency="USD")

    state = service.budget_state(moderator_id)
    ensure_budget(state)

    assert state.spent_micros == 0
    assert state.unconverted == {"USD": 2 * MICRO}
    assert state.as_dict()["fx"] == {"usd_rub": None, "updated_at": None}


def test_a_generation_runs_while_a_broken_rate_is_stored(
    service: AINewsService, sample_raw_items, moderator_id: str
) -> None:
    service.runtime_settings.write(BUDGET_FX_SETTING_KEY, "Infinity", "admin:alexa")
    _limit(service, moderator_id, "300")
    _spend(service, moderator_id, 2, currency="USD")

    draft = service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date="2026-09-14", owner_account_id=moderator_id
    )

    assert draft.draft_id


def test_calls_with_no_price_are_counted_apart(service: AINewsService, moderator_id: str) -> None:
    """A provider with no rate row would otherwise make a month look free."""

    _line(service, moderator_id, day=_today(service).isoformat(), currency=None, cost_micros=None)

    state = service.budget_state(moderator_id)

    assert state.spent_micros == 0
    assert state.unpriced_calls == 1


# --- The refusal ------------------------------------------------------------------


def test_a_generation_under_the_limit_runs(
    service: AINewsService, sample_raw_items, moderator_id: str
) -> None:
    _limit(service, moderator_id, "300")
    _spend(service, moderator_id, 1)

    draft = service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date="2026-09-14", owner_account_id=moderator_id
    )

    assert draft.draft_id
    assert service.budget_state(moderator_id).remaining_micros == 299 * MICRO


def test_a_spent_month_is_refused_before_the_generator_is_touched(
    service: AINewsService, sample_raw_items, moderator_id: str, monkeypatch
) -> None:
    """The point of the whole feature: no model call, no ledger line, no draft.

    The generator is replaced by a trap rather than merely watched -- a refusal
    that happened after the first request would be a refusal that already cost
    money.
    """

    _limit(service, moderator_id, "10")
    _spend(service, moderator_id, 12)
    lines_before = service.db.conn.execute("SELECT COUNT(*) FROM generation_usage").fetchone()[0]

    def trap(*args, **kwargs):
        raise AssertionError("the generator was called after the budget ran out")

    monkeypatch.setattr(service.generator, "select_items_for_topic", trap)
    monkeypatch.setattr(service.generator, "generate_post", trap)

    with pytest.raises(BudgetExhausted, match="budget exhausted"):
        service.ingest_and_prepare(
            sample_raw_items, scheduled_post_date="2026-09-14", owner_account_id=moderator_id
        )

    assert service.db.conn.execute("SELECT COUNT(*) FROM generation_usage").fetchone()[0] == lines_before
    assert service.db.conn.execute("SELECT COUNT(*) FROM post_drafts").fetchone()[0] == 0


def test_a_spent_month_is_refused_before_the_sources_are_asked(
    service: AINewsService, moderator_id: str, monkeypatch
) -> None:
    """`ingest_from_sources` used to fetch RSS and GNews first and meet the
    ceiling only on the way into the models, in `ingest_and_prepare`."""

    service.editorial_for(moderator_id).update_topic_plan(TOPIC_PLAN, actor="moderator:editor.two")
    _limit(service, moderator_id, "10")
    _spend(service, moderator_id, 12)
    lines_before = _count(service, "generation_usage")
    _trap_the_sources(monkeypatch, service)

    with pytest.raises(BudgetExhausted, match="budget exhausted"):
        service.ingest_from_sources(scheduled_post_date="2026-09-14", owner_account_id=moderator_id)

    assert _count(service, "generation_usage") == lines_before
    assert _count(service, "news_raw") == 0
    assert _count(service, "post_drafts") == 0


def test_the_administrators_desk_is_not_stopped_by_a_moderators_month(
    service: AINewsService, sample_raw_items, moderator_id: str
) -> None:
    _limit(service, moderator_id, "10")
    _spend(service, moderator_id, 12)

    draft = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-09-14")

    assert draft.draft_id


def test_a_decision_is_still_possible_when_the_month_is_spent(
    service: AINewsService, sample_raw_items, moderator_id: str
) -> None:
    """A desk that cannot be cleared because its budget ran out is a worse
    failure than the ceiling is worth: rejecting a draft costs nothing."""

    draft = service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date="2026-09-14", owner_account_id=moderator_id
    )
    _limit(service, moderator_id, "1")
    _spend(service, moderator_id, 5)

    state = service.moderate(
        draft.draft_id, request_id="reject-when-spent", action="reject", actor="moderator:editor.two"
    )

    assert state == "rejected"
    # But a regeneration of the same draft is a generation, and it is refused.
    with pytest.raises(BudgetExhausted):
        service.drafts.regenerate_draft_translation(
            draft_id=draft.draft_id, request_id="regen-when-spent", actor="moderator:editor.two"
        )


def test_the_tick_skips_the_owner_whose_month_is_spent(
    service: AINewsService, moderator_id: str, monkeypatch
) -> None:
    """One owner's exhausted budget must not stop the pass: the administrator's
    day is still prepared, and the reason is recorded as that owner's error."""

    _limit(service, str(service.admin_account_id), "1")
    _spend(service, str(service.admin_account_id), 5)

    result = service.run_scheduler_tick(now=None)

    assert result["action"] == "budget_exhausted"
    assert "budget exhausted" in str(service.last_pipeline_error)


# --- The routes -------------------------------------------------------------------


@pytest.fixture()
def budget_app(settings, service, email_outbox):
    from app.moderation_api import build_app

    return build_app(settings=settings, service=service)


def _clients(budget_app, settings, service, sign_in, moderator_id: str):
    """The administrator and the moderator, both signed in."""

    from fastapi.testclient import TestClient

    del service, moderator_id  # the accounts exist; these are the sessions
    admin = TestClient(budget_app)
    sign_in(admin, settings.moderator_login, settings.moderator_password)
    theirs = TestClient(budget_app)
    sign_in(theirs, "editor.two", "owner-budget-pass")
    return admin, theirs


def test_ops_ingest_answers_budget_exhausted_before_the_sources(
    budget_app, settings, service: AINewsService, monkeypatch
) -> None:
    """The operations token has no account: `/ops/ingest` prepares the
    administrator's day, so it is the administrator's month that refuses it."""

    from fastapi.testclient import TestClient

    admin = str(service.admin_account_id)
    _limit(service, admin, "1")
    _spend(service, admin, 5)
    lines_before = _count(service, "generation_usage")
    _trap_the_sources(monkeypatch, service)

    response = TestClient(budget_app).post("/ops/ingest", headers={"X-Moderator-Token": settings.moderator_token})

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "budget_exhausted"
    assert _count(service, "generation_usage") == lines_before
    assert _count(service, "news_raw") == 0
    assert _count(service, "post_drafts") == 0


def test_the_card_is_the_owners_own(budget_app, settings, service, sign_in, moderator_id) -> None:
    admin, theirs = _clients(budget_app, settings, service, sign_in, moderator_id)
    service.db.update_account(moderator_id, monthly_budget_rub_micros=300 * MICRO)
    _spend(service, moderator_id, 20)

    mine = admin.get("/api/moderation/budget").json()
    own = theirs.get("/api/moderation/budget").json()
    by_owner = admin.get("/api/moderation/budget", params={"owner": moderator_id}).json()

    assert mine["limit_rub"] is None and mine["spent_rub"] == "0.000000"
    assert (own["limit_rub"], own["spent_rub"], own["remaining_rub"]) == (
        "300.000000", "20.000000", "280.000000",
    )
    assert own["exhausted"] is False
    assert by_owner == own
    # A moderator may not read anybody else's, and "everybody" is not an owner.
    assert theirs.get("/api/moderation/budget", params={"owner": str(service.admin_account_id)}).status_code == 404
    everyone = admin.get("/api/moderation/budget", params={"owner": "all"})
    assert everyone.status_code == 422 and everyone.json()["code"] == "owner_required"


def test_only_the_administrator_sets_a_ceiling(budget_app, settings, service, sign_in, moderator_id) -> None:
    admin, theirs = _clients(budget_app, settings, service, sign_in, moderator_id)

    refused = theirs.put(f"/api/admin/accounts/{moderator_id}/budget", json={"monthly_budget_rub": "300"})
    assert refused.status_code == 403

    saved = admin.put(f"/api/admin/accounts/{moderator_id}/budget", json={"monthly_budget_rub": "300.50"})
    assert saved.status_code == 200, saved.text
    assert saved.json()["account"]["monthly_budget_rub"] == "300.500000"
    assert saved.json()["budget"]["limit_rub"] == "300.500000"
    assert theirs.get("/api/moderation/budget").json()["limit_rub"] == "300.500000"

    # Removed again, and journaled both times.
    cleared = admin.put(f"/api/admin/accounts/{moderator_id}/budget", json={"monthly_budget_rub": None})
    assert cleared.status_code == 200
    assert cleared.json()["account"]["monthly_budget_rub"] is None
    events = [
        row["event_type"]
        for row in service.db.conn.execute(
            "SELECT event_type FROM security_events WHERE event_type = 'account_budget_set'"
        )
    ]
    assert len(events) == 2

    nonsense = admin.put(f"/api/admin/accounts/{moderator_id}/budget", json={"monthly_budget_rub": "-5"})
    assert nonsense.status_code == 422 and nonsense.json()["code"] == "budget_invalid"
    missing = admin.put("/api/admin/accounts/nobody/budget", json={"monthly_budget_rub": "300"})
    assert missing.status_code == 404


def test_a_rouble_ceiling_needs_a_rate_while_a_provider_bills_in_dollars(
    budget_app, settings, service, sign_in, moderator_id
) -> None:
    """Half the spend would be outside the comparison, so the rate comes first."""

    from fastapi.testclient import TestClient

    from app.moderation_api import build_app

    app = build_app(settings=settings.model_copy(update={"deepseek_api_key": "a-key"}), service=service)
    admin = TestClient(app)
    sign_in(admin, settings.moderator_login, settings.moderator_password)

    refused = admin.put(f"/api/admin/accounts/{moderator_id}/budget", json={"monthly_budget_rub": "300"})
    assert refused.status_code == 422
    assert refused.json()["code"] == "budget_fx_required"

    rate = admin.put("/api/admin/budget/fx", json={"usd_rub": "92.5"})
    assert rate.status_code == 200, rate.text
    assert rate.json()["budget"]["fx"]["usd_rub"] == "92.5"

    saved = admin.put(f"/api/admin/accounts/{moderator_id}/budget", json={"monthly_budget_rub": "300"})
    assert saved.status_code == 200, saved.text

    bad_rate = admin.put("/api/admin/budget/fx", json={"usd_rub": "0"})
    assert bad_rate.status_code == 422 and bad_rate.json()["code"] == "budget_invalid"
    assert service.db.conn.execute(
        "SELECT COUNT(*) FROM security_events WHERE event_type = 'budget_fx_set'"
    ).fetchone()[0] == 1


def _events(service: AINewsService, event_type: str) -> int:
    return service.db.conn.execute(
        "SELECT COUNT(*) FROM security_events WHERE event_type = ?", (event_type,)
    ).fetchone()[0]


def test_a_limit_is_saved_as_typed_and_refused_without_a_500(
    budget_app, settings, service, sign_in, moderator_id
) -> None:
    admin, theirs = _clients(budget_app, settings, service, sign_in, moderator_id)

    saved = admin.put(f"/api/admin/accounts/{moderator_id}/budget", json={"monthly_budget_rub": "1 500,50"})
    assert saved.status_code == 200, saved.text
    assert saved.json()["budget"]["limit_rub"] == "1500.500000"
    assert theirs.get("/api/moderation/budget").json()["limit_rub"] == "1500.500000"
    journaled = _events(service, "account_budget_set")

    for typed in ("300.505", "1e5", "NaN", "Infinity", "１２３", "10000000.01", "9" * 32):
        refused = admin.put(f"/api/admin/accounts/{moderator_id}/budget", json={"monthly_budget_rub": typed})
        assert refused.status_code == 422, (typed, refused.status_code, refused.text)
        assert refused.json()["code"] == "budget_invalid", typed
    assert service.db.find_account(moderator_id)["monthly_budget_rub_micros"] == 1_500_500_000
    assert _events(service, "account_budget_set") == journaled


def test_the_limit_the_budget_answers_with_saves_back_unchanged(
    budget_app, settings, service, sign_in, moderator_id
) -> None:
    admin, _ = _clients(budget_app, settings, service, sign_in, moderator_id)
    first = admin.put(f"/api/admin/accounts/{moderator_id}/budget", json={"monthly_budget_rub": "1500"})
    answered = first.json()["budget"]["limit_rub"]
    assert answered == "1500.000000"

    again = admin.put(f"/api/admin/accounts/{moderator_id}/budget", json={"monthly_budget_rub": answered})

    assert again.status_code == 200, again.text
    assert again.json()["budget"]["limit_rub"] == answered
    assert service.db.find_account(moderator_id)["monthly_budget_rub_micros"] == 1_500 * MICRO


def test_the_rate_is_stored_as_canonical_text_and_an_absurd_one_is_refused(
    budget_app, settings, service, sign_in, moderator_id
) -> None:
    admin, _ = _clients(budget_app, settings, service, sign_in, moderator_id)

    rate = admin.put("/api/admin/budget/fx", json={"usd_rub": "92,5"})
    assert rate.status_code == 200, rate.text
    assert rate.json()["budget"]["fx"]["usd_rub"] == "92.5"
    assert service.runtime_settings.read(BUDGET_FX_SETTING_KEY) == "92.5"
    journal = service.db.conn.execute(
        "SELECT payload_json FROM security_events WHERE event_type = 'budget_fx_set' ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    assert '"92.5"' in journal

    for typed in ("Infinity", "NaN", "1e-30", "1000.0001", "92.12345", "0.99"):
        refused = admin.put("/api/admin/budget/fx", json={"usd_rub": typed})
        assert refused.status_code == 422, (typed, refused.status_code, refused.text)
        assert refused.json()["code"] == "budget_invalid", typed
    assert service.runtime_settings.read(BUDGET_FX_SETTING_KEY) == "92.5"
    assert _events(service, "budget_fx_set") == 1


def test_a_broken_stored_rate_is_no_rate_for_the_card_and_for_a_new_ceiling(
    settings, service, sign_in, moderator_id
) -> None:
    """A rate stored before the input rule that is not a number is "no rate":
    the card answers, and a finite ceiling asks for a real rate while a
    provider bills in dollars."""

    from fastapi.testclient import TestClient

    from app.moderation_api import build_app

    app = build_app(settings=settings.model_copy(update={"deepseek_api_key": "a-key"}), service=service)
    admin = TestClient(app)
    sign_in(admin, settings.moderator_login, settings.moderator_password)
    theirs = TestClient(app)
    sign_in(theirs, "editor.two", "owner-budget-pass")
    service.runtime_settings.write(BUDGET_FX_SETTING_KEY, "Infinity", "admin:alexa")
    _spend(service, moderator_id, 2, currency="USD")

    card = theirs.get("/api/moderation/budget")
    assert card.status_code == 200, card.text
    assert card.json()["fx"]["usd_rub"] is None
    assert card.json()["unconverted"] == {"USD": "2.000000"}

    refused = admin.put(f"/api/admin/accounts/{moderator_id}/budget", json={"monthly_budget_rub": "300"})
    assert refused.status_code == 422 and refused.json()["code"] == "budget_fx_required"


# --- Discovery v2: every paid call of the stage has a price (DS-0.5) ---------------

# One call of each pair stage 2 pays for, with the built-in price it must carry
# (`docs/discovery/11-cost-and-ops.md` O3.1, roubles with VAT). The calls are made
# at 15:00 Moscow time, so a search pays the day price.
STAGE_CALLS = [
    pytest.param("search_submit", "yandexsearch", "web-async", {"units": 1}, 30_500, id="web-async"),
    pytest.param("search_sync", "yandexsearch", "web-sync", {"units": 1}, 488_000, id="web-sync"),
    pytest.param("wordstat", "yandexsearch", "wordstat-top", {"units": 1}, 20_000, id="wordstat-top"),
    pytest.param("wordstat", "yandexsearch", "wordstat-dynamics", {"units": 1}, 20_000, id="wordstat-dynamics"),
    pytest.param("wordstat", "yandexsearch", "wordstat-regions", {"units": 1}, 50_000, id="wordstat-regions"),
    pytest.param("embedding", "yandexai", "text-embeddings-v2-doc", {"input_tokens": 10_000}, 101_000, id="embeddings-doc"),
    pytest.param("embedding", "yandexai", "text-embeddings-v2-query", {"input_tokens": 1_000}, 10_100, id="embeddings-query"),
    pytest.param(
        "query_plan", "yandexai", "aliceai-llm-flash",
        {"input_tokens": 10_000, "input_cached_tokens": 4_000, "output_tokens": 2_000}, 1_100_000,
        id="alice-ai-llm-flash",
    ),
]


@pytest.mark.parametrize(("kind", "provider", "model", "counts", "micros"), STAGE_CALLS)
def test_every_paid_call_of_the_stage_is_priced_and_counted_in_the_month(
    service: AINewsService, moderator_id: str, kind: str, provider: str, model: str, counts: dict, micros: int
) -> None:
    """I-D8 of the stage 2 plan: no row of v2 without a price. An unpriced row
    stays out of the month (`month_spend`), and the ceiling would let the next
    run through on a total that is too low."""

    from app.usage_tracking import UsageRecord

    service.db.insert_usage(UsageRecord(
        call_id=f"stage-{model}", kind=kind, provider=provider, model=model, status=STATUS_OK,
        account_id=moderator_id, created_at=f"{_today(service).isoformat()}T12:00:00", **counts,
    ))

    state = service.budget_state(moderator_id)

    assert state.unpriced_calls == 0
    assert state.spent_micros == micros
