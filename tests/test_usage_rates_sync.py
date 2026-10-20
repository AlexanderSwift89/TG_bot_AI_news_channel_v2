"""Keeping prices current: the daily check, its honesty about failure, and the hand-entered fallback.

No provider offers a price API. DeepSeek's page can be parsed; a changed page
must fail loudly rather than price silently wrong; a provider with no source
must say "enter by hand"; and a price typed in by an administrator must
reprice the ledger from its date and leave a journal row.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.db import Database
from app.moderation_api import build_app
from app.service import AINewsService
from app.usage_pricing import select_rates
from app.usage_rate_sync import (
    CHECK_FAILED,
    CHECK_OK,
    CHECK_UNSUPPORTED,
    FAILED,
    FRESH,
    MANUAL,
    STALE,
    check_all,
    check_if_due,
    check_provider,
    freshness,
    parse_deepseek_pricing,
    parse_rate_feed,
    validate_rate_fields,
)
from app.usage_reports import series, series_points
from app.usage_tracking import STATUS_OK, UsageRecord

# A faithful skeleton of api-docs.deepseek.com/quick_start/pricing as fetched on 2026-09-15.
DEEPSEEK_PAGE = """
<html><body><table style="text-align:center">
<tr><td colspan="3">MODEL</td><td>deepseek-flash<sup>(1)</sup></td><td>deepseek-v4-pro<sup>(2)</sup></td></tr>
<tr><td colspan="3">CONTEXT LENGTH</td><td colspan="2">1M</td></tr>
<tr><td rowspan="6">PRICING<sup>(3)</sup></td><td rowspan="2">1M INPUT TOKENS<br>(CACHE HIT)</td><td>OFF-PEAK</td><td>$0.003</td><td>$0.022</td></tr>
<tr><td>PEAK</td><td>$0.006</td><td>$0.044</td></tr>
<tr><td rowspan="2">1M INPUT TOKENS<br>(CACHE MISS)</td><td>OFF-PEAK</td><td>$0.15</td><td>$0.66</td></tr>
<tr><td>PEAK</td><td>$0.3</td><td>$1.32</td></tr>
<tr><td rowspan="2">1M OUTPUT TOKENS</td><td>OFF-PEAK</td><td>$0.6</td><td>$1.98</td></tr>
<tr><td>PEAK</td><td>$1.2</td><td>$3.96</td></tr>
</table></body></html>
"""


def fresh_db() -> Database:
    db = Database(":memory:")
    db.init_schema()
    db.register_local_date("Europe/Moscow")
    db.seed_usage_rates()
    return db


# --- Parsing --------------------------------------------------------------------------


def test_the_deepseek_page_parses_into_both_windows_for_every_model() -> None:
    rates = parse_deepseek_pricing(DEEPSEEK_PAGE, effective_from="2026-09-15T06:00:00")
    keyed = {(r.model, r.unit, r.window): r.price_micros for r in rates}
    assert keyed[("deepseek-flash", "input", "peak")] == 300_000
    assert keyed[("deepseek-v4-flash", "input", "peak")] == 300_000, "the pinned alias gets the flash price"
    assert keyed[("deepseek-v4-pro", "output", "offpeak")] == 1_980_000
    assert keyed[("deepseek-v4-pro", "input_cached", "peak")] == 44_000
    assert len(rates) == 18 and all(r.currency == "USD" for r in rates)


def test_a_changed_page_is_a_failure_not_a_guess() -> None:
    with pytest.raises(ValueError):
        parse_deepseek_pricing("<html><body><p>Pricing moved.</p></body></html>", effective_from="2026-09-15T06:00:00")
    broken = DEEPSEEK_PAGE.replace("<td>$1.2</td><td>$3.96</td>", "<td>$1.2</td>")
    with pytest.raises(ValueError, match="expected 2 prices"):
        parse_deepseek_pricing(broken, effective_from="2026-09-15T06:00:00")


def test_a_feed_is_validated_field_by_field() -> None:
    rates = parse_rate_feed(
        {"rates": [{"model": "GigaChat-2-Max", "unit": "input", "currency": "rub", "price": "1 950,50"}]},
        "gigachat", effective_from="2026-09-15T06:00:00",
    )
    assert rates[0].price_micros == 1_950_500_000 and rates[0].currency == "RUB" and rates[0].window == "any"
    with pytest.raises(ValueError, match="unit"):
        parse_rate_feed({"rates": [{"model": "x", "unit": "tokens", "currency": "RUB", "price": "1"}]}, "gigachat", effective_from="2026-09-15T06:00:00")
    with pytest.raises(ValueError, match="rates"):
        parse_rate_feed({"prices": []}, "gigachat", effective_from="2026-09-15T06:00:00")


def test_manual_fields_refuse_nonsense() -> None:
    with pytest.raises(ValueError, match="provider"):
        validate_rate_fields(provider="openai", model="x", unit="input", window="any", currency="USD", price="1", effective_from="2026-09-01")
    with pytest.raises(ValueError, match="price"):
        validate_rate_fields(provider="deepseek", model="x", unit="input", window="any", currency="USD", price="-1", effective_from="2026-09-01")
    with pytest.raises(ValueError, match="effective_from"):
        validate_rate_fields(provider="deepseek", model="x", unit="input", window="any", currency="USD", price="1", effective_from="2031-01-01")
    with pytest.raises(ValueError, match="model"):
        validate_rate_fields(provider="deepseek", model="x y", unit="input", window="any", currency="USD", price="1", effective_from="2026-09-01")


def _price(price: str):
    return validate_rate_fields(
        provider="deepseek", model="x", unit="input", window="any", currency="USD",
        price=price, effective_from="2026-09-01",
    )


@pytest.mark.parametrize(
    "price", ["Infinity", "-Infinity", "inf", "NaN", "sNaN", "1e999999", "0.0000001", "0,0000004"],
)
def test_a_price_that_is_not_finite_or_below_one_micro_unit_is_refused(price: str) -> None:
    """Infinity used to reach `int()` and raise `OverflowError` -- a 500 on the
    manual form -- and a price below one micro-unit was stored as free."""

    with pytest.raises(ValueError, match="price"):
        _price(price)


def test_zero_and_one_micro_unit_are_still_prices() -> None:
    """Six decimals stay: a price per million tokens can be below a kopeck."""

    assert _price("0").price_micros == 0
    assert _price("0.000001").price_micros == 1
    assert _price("$0,28").price_micros == 280_000


def test_the_forms_take_search_and_ai_studio_prices_in_their_own_unit_and_window() -> None:
    """Search API is sold per 1 000 requests, by day and by night; embeddings by
    input tokens alone. A unit or a window the pair is not sold in would be a
    row no call ever reads, so it is refused like any other nonsense."""

    sync_night = validate_rate_fields(
        provider="yandexsearch", model="web-sync", unit="request", window="night", currency="RUB",
        price="366", effective_from="2026-10-05",
    )
    assert (sync_night.unit, sync_night.window, sync_night.price_micros) == ("request", "night", 366_000_000)
    (wordstat,) = parse_rate_feed(
        {"rates": [{"model": "wordstat-top", "unit": "request", "currency": "RUB", "price": "20"}]},
        "yandexsearch", effective_from="2026-10-05T06:00:00",
    )
    assert (wordstat.window, wordstat.price_micros) == ("any", 20_000_000)
    embeddings = validate_rate_fields(
        provider="yandexai", model="text-embeddings-v2-doc", unit="input", window="any", currency="RUB",
        price="10,1", effective_from="2026-10-05",
    )
    assert embeddings.price_micros == 10_100_000

    def refused(match: str, **fields: str) -> None:
        typed = {
            "provider": "yandexsearch", "model": "web-async", "unit": "request", "window": "day",
            "currency": "RUB", "price": "30.5", "effective_from": "2026-10-05", **fields,
        }
        with pytest.raises(ValueError, match=match):
            validate_rate_fields(**typed)

    refused("unit", unit="input")  # a search is not sold by the token
    refused("unit", provider="yandexai", model="text-embeddings-v2-doc", unit="output", window="any")
    refused("unit", provider="deepseek", model="deepseek-v4-flash", unit="request", window="any")
    refused("unit", provider="yandexart", model="*", unit="request", window="any")
    refused("window", window="peak")  # the search night is not DeepSeek's off-peak
    refused("window", provider="deepseek", model="deepseek-v4-flash", unit="input", window="night")
    refused("window", provider="yandexai", model="aliceai-llm-flash", unit="input", window="day")


def test_the_rate_form_offers_exactly_what_the_service_accepts() -> None:
    from app.usage_rate_sync import PROVIDERS, UNITS, WINDOWS
    from tests import _frontend as fe

    html = fe.index()

    def options(select_id: str) -> list[str]:
        start = html.index(f'id="{select_id}"')
        return re.findall(r'<option value="([^"]+)"', html[start:html.index("</select>", start)])

    assert options("usageRateProvider") == list(PROVIDERS)
    assert options("usageRateUnit") == list(UNITS)
    assert options("usageRateWindow") == list(WINDOWS)
    assert {"yandexsearch", "yandexai"} <= set(PROVIDERS)
    assert "request" in UNITS and {"day", "night"} <= set(WINDOWS)


def test_a_web_search_mode_takes_a_day_and_a_night_price_and_no_round_the_clock_one(service: AINewsService) -> None:
    """Search API sells web search at a day price and a night price and has
    none for the whole day. `select_rates` lets a window's row beat `any`
    whatever their dates, so an `any` row typed beside the built-in day and
    night was stored, reported as added and read by no call: the searches went
    on at 30.50 and 25.41. Refused now in the form, in a feed and in the
    service, with a reason that names the two windows; Wordstat, sold round
    the clock, and DeepSeek, whose windows sit beside `any`, take what they
    took."""

    def fields(**changed: str) -> dict[str, str]:
        return {
            "provider": "yandexsearch", "model": "web-async", "unit": "request", "window": "any",
            "currency": "RUB", "price": "35.00", "effective_from": "2026-10-06", **changed,
        }

    for typed in (fields(), fields(model="web-sync"), fields(window="peak")):
        with pytest.raises(ValueError, match="must be one of day, night: "):
            validate_rate_fields(**typed)
    with pytest.raises(ValueError, match="must be one of day, night: "):
        parse_rate_feed(
            {"rates": [{"model": "web-async", "unit": "request", "currency": "RUB", "price": "35"}]},
            "yandexsearch", effective_from="2026-10-06T06:00:00",
        )
    rates_before = len(service.db.list_usage_rates())
    with pytest.raises(ValueError, match="must be one of day, night: "):
        service.add_usage_rate(fields(), actor="admin:test")
    assert len(service.db.list_usage_rates()) == rates_before

    # The day and the night go in as they did; so does every other pair.
    assert validate_rate_fields(**fields(window="day")).window == "day"
    assert validate_rate_fields(**fields(model="web-sync", window="night")).window == "night"
    assert validate_rate_fields(**fields(model="wordstat-top")).window == "any"
    assert validate_rate_fields(**fields(model="wordstat-top", window="night")).window == "night"
    assert validate_rate_fields(**fields(model="*")).window == "any"
    for window in ("any", "peak", "offpeak"):
        typed = fields(provider="deepseek", model="deepseek-v4-flash", unit="input", window=window, currency="USD")
        assert validate_rate_fields(**typed).window == window


def test_the_console_offers_the_windows_the_service_takes_for_every_pair() -> None:
    """The window select is read from the pair the way the service reads it
    (`windows_for`): the console's copy of the rule and the service's agree on
    every pair the price list names, on a provider's `*` and on an id nobody
    lists yet."""

    from app.usage_pricing import BUILTIN_RATES, windows_for
    from app.usage_rate_sync import PROVIDERS
    from tests import _frontend as fe

    pairs = sorted(
        {(rate.provider, rate.model) for rate in BUILTIN_RATES}
        | {(provider, model) for provider in PROVIDERS for model in ("*", "web-new", "a-model-of-tomorrow")}
    )
    harness = fe.function_body(fe.script(), "function usageRateWindows(", "// One model's price line") + (
        f"console.log(JSON.stringify({json.dumps(pairs)}.map(([provider, model]) => usageRateWindows(provider, model))));\n"
    )

    assert json.loads(fe.run_node(harness)) == [list(windows_for(provider, model)) for provider, model in pairs]


def test_the_window_select_follows_the_pair_and_a_new_provider_starts_over() -> None:
    """Web search is offered the day and the night and nothing else; a model
    sold round the clock gets `any` back, a typed id is read as typed, and a
    new provider starts from the first window it is sold in -- where the form
    used to put `any` whatever the provider, the one window web search lacks."""

    from tests import _frontend as fe

    script = fe.script()
    harness = (
        "const USAGE_CUSTOM_MODEL = '__custom__';\n"
        "const field = (value) => ({ value });\n"
        "const usageRateProvider = field('deepseek');\n"
        "const usageRateModel = field('deepseek-v4-flash');\n"
        "const usageRateModelCustom = field('');\n"
        "const usageRateWindow = { value: 'any', options: ['any', 'peak', 'offpeak', 'day', 'night']"
        ".map((value) => ({ value, hidden: false, disabled: false })) };\n"
        + fe.function_body(script, "function usageRateWindows(", "// One model's price line")
        + fe.function_body(script, "function applyUsageRateWindows(", "usageRateProvider.addEventListener(")
        + """
const seen = [];
const offered = () => usageRateWindow.options.filter((option) => !option.hidden && !option.disabled).map((option) => option.value);
const look = () => seen.push([usageRateWindow.value, offered()]);
usageRateProvider.value = 'yandexsearch'; usageRateModel.value = 'web-async'; applyUsageRateWindows(true); look();
usageRateWindow.value = 'night'; usageRateModel.value = 'wordstat-top'; applyUsageRateWindows(false); look();
usageRateWindow.value = 'any'; usageRateModel.value = USAGE_CUSTOM_MODEL; usageRateModelCustom.value = ' web-sync ';
applyUsageRateWindows(false); look();
usageRateProvider.value = 'deepseek'; usageRateModel.value = 'deepseek-v4-flash'; applyUsageRateWindows(true); look();
usageRateWindow.value = 'peak'; usageRateProvider.value = 'gigachat'; usageRateModel.value = 'GigaChat-2-Max';
applyUsageRateWindows(false); look();
console.log(JSON.stringify(seen));
"""
    )

    assert json.loads(fe.run_node(harness)) == [
        ["day", ["day", "night"]],
        ["night", ["any", "day", "night"]],
        ["day", ["day", "night"]],
        ["any", ["any", "peak", "offpeak"]],
        ["any", ["any"]],
    ]

    # Wired wherever the pair changes: a new provider, a model picked or
    # typed, the model list drawn again, a "no rate" badge filling the form.
    handlers = fe.function_body(script, 'usageRateProvider.addEventListener("change"', "// Fill the form with what")
    assert "applyUsageRateWindows(true)" in handlers and 'usageRateWindow.value = "any"' not in handlers
    assert handlers.count("applyUsageRateWindows(false)") == 2, "the model select and the typed id"
    models = fe.function_body(script, "function renderUsageRateModels(", "function applyUsageRateWindows(")
    assert "applyUsageRateWindows(false)" in models
    prefill = fe.function_body(script, "function prefillUsageRate(", "async function syncUsageRates(")
    assert "applyUsageRateWindows(false)" in prefill


# --- The check --------------------------------------------------------------------------


def test_an_unchanged_page_confirms_and_a_changed_price_adds_one_row(settings, monkeypatch) -> None:
    db = fresh_db()
    monkeypatch.setattr("app.usage_rate_sync.get_bytes", lambda url, **kw: DEEPSEEK_PAGE.encode())
    now = datetime(2026, 9, 15, 6, 0, 0)

    first = check_provider(db, settings, "deepseek", now=now)
    assert first.status == CHECK_OK and first.rates_found == 18 and first.rates_added == 0, (
        "the built-in list already carries these prices; a confirmation adds nothing"
    )

    dearer = DEEPSEEK_PAGE.replace("<td>$1.2</td><td>$3.96</td>", "<td>$1.5</td><td>$3.96</td>")
    monkeypatch.setattr("app.usage_rate_sync.get_bytes", lambda url, **kw: dearer.encode())
    later = now + timedelta(days=1)
    second = check_provider(db, settings, "deepseek", now=later)
    assert second.status == CHECK_OK and second.rates_added == 2, "flash and its alias"
    in_force = select_rates(db.list_usage_rates("deepseek"), "deepseek", "deepseek-v4-flash", later.isoformat())
    assert in_force["output"].price_micros == 1_500_000
    before = select_rates(db.list_usage_rates("deepseek"), "deepseek", "deepseek-v4-flash", now.isoformat())
    assert before["output"].price_micros == 1_200_000, "the old price still prices the old calls"


def test_a_network_failure_is_a_failed_check_with_a_reason(settings, monkeypatch) -> None:
    db = fresh_db()

    def boom(url, **kw):
        raise TimeoutError("timed out")

    monkeypatch.setattr("app.usage_rate_sync.get_bytes", boom)
    check = check_provider(db, settings, "deepseek", now=datetime(2026, 9, 15, 6))
    assert check.status == CHECK_FAILED and "timed out" in check.detail
    assert db.list_usage_rates("deepseek"), "the last known prices stay in force"


def test_a_provider_without_a_source_asks_for_the_price_by_hand(settings) -> None:
    db = fresh_db()
    check = check_provider(db, settings, "gigachat", now=datetime(2026, 9, 15, 6))
    assert check.status == CHECK_UNSUPPORTED
    report = {row["provider"]: row for row in freshness(db, settings, now=datetime(2026, 9, 15, 7))}
    assert report["gigachat"]["status"] == MANUAL


def test_a_feed_replaces_the_page_and_the_check_runs_once_a_day(settings, monkeypatch) -> None:
    feed_settings = settings.model_copy(update={"usage_price_feed_yandexart": "https://feeds.test/yandex.json"})
    db = fresh_db()
    monkeypatch.setattr(
        "app.usage_rate_sync.get_bytes",
        lambda url, **kw: b'{"rates": [{"model": "aliceai-image-art-3.0", "unit": "image", "currency": "RUB", "price": "2.50"}]}'
        if "yandex" in url else DEEPSEEK_PAGE.encode(),
    )
    now = datetime(2026, 9, 15, 6)
    checks = check_if_due(db, feed_settings, now=now)
    assert checks is not None and {c.provider: c.status for c in checks} == {
        "deepseek": CHECK_OK, "gigachat": CHECK_UNSUPPORTED, "yandexart": CHECK_OK,
        "yandexsearch": CHECK_UNSUPPORTED, "yandexai": CHECK_UNSUPPORTED,
    }
    assert select_rates(db.list_usage_rates("yandexart"), "yandexart", "aliceai-image-art-3.0", now.isoformat())["image"].price_micros == 2_500_000
    assert check_if_due(db, feed_settings, now=now + timedelta(hours=5)) is None, "not due yet"
    assert check_if_due(db, feed_settings, now=now + timedelta(hours=25)) is not None


def test_freshness_turns_stale_then_failed(settings, monkeypatch) -> None:
    db = fresh_db()
    monkeypatch.setattr("app.usage_rate_sync.get_bytes", lambda url, **kw: DEEPSEEK_PAGE.encode())
    checked = datetime(2026, 9, 15, 6)
    check_all(db, settings, now=checked)
    by = lambda at: {r["provider"]: r["status"] for r in freshness(db, settings, now=at)}  # noqa: E731
    assert by(checked + timedelta(hours=1))["deepseek"] == FRESH
    assert by(checked + timedelta(hours=40))["deepseek"] == STALE

    def boom(url, **kw):
        raise TimeoutError("timed out")

    monkeypatch.setattr("app.usage_rate_sync.get_bytes", boom)
    check_all(db, settings, now=checked + timedelta(days=2))
    report = {r["provider"]: r for r in freshness(db, settings, now=checked + timedelta(days=2, hours=1))}
    assert report["deepseek"]["status"] == FAILED and "timed out" in report["deepseek"]["detail"]
    assert report["deepseek"]["last_ok_at"] == checked.isoformat(timespec="seconds")


# --- The chart series -----------------------------------------------------------------


def test_the_series_buckets_local_hours_and_fills_the_gaps() -> None:
    db = fresh_db()
    for stamp in ("2026-09-14T21:30:00", "2026-09-14T21:45:00", "2026-09-15T02:10:00"):
        db.insert_usage(UsageRecord(
            call_id=stamp, kind="image_generation", provider="yandexart", model="aliceai-image-art-3.0",
            status=STATUS_OK, units=1, created_at=stamp,
        ))
    out = series(db, datetime(2026, 9, 14, 20), datetime(2026, 9, 15, 3), "hour", actor=None, timezone="Europe/Moscow")
    assert out["from"] == "2026-09-14T23:00" and out["to"] == "2026-09-15T06:00"
    keys = [p["key"] for p in out["points"]]
    assert keys == ["2026-09-14T23:00", "2026-09-15T00:00", "2026-09-15T01:00", "2026-09-15T02:00", "2026-09-15T03:00", "2026-09-15T04:00", "2026-09-15T05:00"]
    busy = {p["key"]: (p["calls"], p["totals"]) for p in out["points"] if p["calls"]}
    assert busy == {"2026-09-15T00:00": (2, {"RUB": "4.460000"}), "2026-09-15T05:00": (1, {"RUB": "2.230000"})}
    assert series_points(datetime(2026, 1, 1), datetime(2026, 12, 31), "hour", "Europe/Moscow") > 1000
    assert series_points(datetime(2026, 1, 1), datetime(2026, 12, 31), "month", "Europe/Moscow") == 12


# --- API: manual entry, on-demand check, series --------------------------------------


@pytest.fixture()
def rates_app(settings, service, email_outbox):
    return build_app(settings=settings, service=service)


def test_an_admin_enters_a_price_by_hand_and_the_ledger_is_repriced(rates_app, settings, service: AINewsService, sign_in) -> None:
    service.db.insert_usage(UsageRecord(
        call_id="g", kind="post_summary", provider="gigachat", model="GigaChat-2-Pro", status=STATUS_OK,
        input_tokens=1_000_000, output_tokens=0, created_at="2026-09-14T12:00:00",
    ))
    admin = TestClient(rates_app)
    sign_in(admin, settings.moderator_login, settings.moderator_password)

    refused = admin.post("/api/moderation/usage/rates", json={
        "provider": "gigachat", "model": "GigaChat-2-Pro", "unit": "input", "currency": "RUB",
        "price": "abc", "effective_from": "2026-09-01",
    })
    assert refused.status_code == 422 and "price" in refused.json()["detail"]

    added = admin.post("/api/moderation/usage/rates", json={
        "provider": "gigachat", "model": "GigaChat-2-Pro", "unit": "input", "currency": "RUB",
        "price": "700", "effective_from": "2026-09-01",
    })
    assert added.status_code == 200, added.text
    out = admin.post("/api/moderation/usage/rates", json={
        "provider": "gigachat", "model": "GigaChat-2-Pro", "unit": "output", "currency": "RUB",
        "price": "1400", "effective_from": "2026-09-01",
    })
    assert out.status_code == 200 and out.json()["repriced"] == 1
    row = service.db.conn.execute("SELECT currency, cost_micros FROM generation_usage WHERE call_id = 'g'").fetchone()
    assert (row["currency"], row["cost_micros"]) == ("RUB", 700_000_000)
    event = service.db.conn.execute("SELECT event_type FROM security_events ORDER BY id DESC LIMIT 1").fetchone()
    assert event["event_type"] == "usage_rate_added"

    duplicate = admin.post("/api/moderation/usage/rates", json={
        "provider": "gigachat", "model": "GigaChat-2-Pro", "unit": "output", "currency": "RUB",
        "price": "1400", "effective_from": "2026-09-01",
    })
    assert duplicate.status_code == 422

    listing = admin.get("/api/moderation/usage/rates").json()
    assert {c["provider"] for c in listing["checks"]} == {"deepseek", "gigachat", "yandexart", "yandexsearch", "yandexai"}
    gigachat = next(c for c in listing["checks"] if c["provider"] == "gigachat")
    assert gigachat["status"] == MANUAL and gigachat["manual_by"] == f"admin:{settings.moderator_login}"


def test_a_price_that_is_not_a_number_is_a_422_and_nothing_is_stored(
    rates_app, settings, service: AINewsService, sign_in
) -> None:
    admin = TestClient(rates_app)
    sign_in(admin, settings.moderator_login, settings.moderator_password)
    rates_before = len(service.db.list_usage_rates())

    for price in ("Infinity", "NaN", "1e999999", "0.0000001"):
        refused = admin.post("/api/moderation/usage/rates", json={
            "provider": "gigachat", "model": "GigaChat-2-Pro", "unit": "input", "currency": "RUB",
            "price": price, "effective_from": "2026-09-01",
        })
        assert refused.status_code == 422, (price, refused.status_code, refused.text)
        assert "price" in refused.json()["detail"]

    assert len(service.db.list_usage_rates()) == rates_before
    assert service.db.conn.execute(
        "SELECT COUNT(*) FROM security_events WHERE event_type = 'usage_rate_added'"
    ).fetchone()[0] == 0


def test_an_admin_types_a_search_price_per_thousand_and_the_search_is_repriced(
    rates_app, settings, service: AINewsService, sign_in
) -> None:
    service.db.insert_usage(UsageRecord(
        call_id="q", kind="search_submit", provider="yandexsearch", model="web-async", status=STATUS_OK,
        units=1, created_at="2026-10-06T12:00:00",  # 15:00 in Moscow: the day price
    ))
    admin = TestClient(rates_app)
    sign_in(admin, settings.moderator_login, settings.moderator_password)

    added = admin.post("/api/moderation/usage/rates", json={
        "provider": "yandexsearch", "model": "web-async", "unit": "request", "window": "day",
        "currency": "RUB", "price": "31,00", "effective_from": "2026-10-06",
    })

    assert added.status_code == 200, added.text
    assert added.json()["repriced"] == 1
    row = service.db.conn.execute("SELECT currency, cost_micros FROM generation_usage WHERE call_id = 'q'").fetchone()
    assert (row["currency"], row["cost_micros"]) == ("RUB", 31_000), "31 roubles per 1 000 requests, 0.031 per request"
    by_token = admin.post("/api/moderation/usage/rates", json={
        "provider": "yandexsearch", "model": "web-async", "unit": "input", "window": "day",
        "currency": "RUB", "price": "31", "effective_from": "2026-10-07",
    })
    assert by_token.status_code == 422 and "unit" in by_token.json()["detail"]


def test_a_round_the_clock_web_search_price_is_a_coded_refusal_and_nothing_is_stored(
    rates_app, settings, service: AINewsService, sign_in
) -> None:
    """`yandexsearch / web-async / request / any / 35.00`, typed as the form
    used to offer it after the provider was picked: "rate added", and the
    searches priced by the built-in day and night as before. Now a 422 with a
    code, so the console says why in the reader's language; the form's other
    refusals stay what they were, a 422 with the detail."""

    service.db.insert_usage(UsageRecord(
        call_id="q", kind="search_submit", provider="yandexsearch", model="web-async", status=STATUS_OK,
        units=1, created_at="2026-10-06T12:00:00",  # 15:00 in Moscow: the day price
    ))
    admin = TestClient(rates_app)
    sign_in(admin, settings.moderator_login, settings.moderator_password)
    rates_before = len(service.db.list_usage_rates())

    refused = admin.post("/api/moderation/usage/rates", json={
        "provider": "yandexsearch", "model": "web-async", "unit": "request", "window": "any",
        "currency": "RUB", "price": "35.00", "effective_from": "2026-10-06",
    })

    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "rate_window_day_night"
    assert len(service.db.list_usage_rates()) == rates_before
    row = service.db.conn.execute("SELECT cost_micros FROM generation_usage WHERE call_id = 'q'").fetchone()
    assert row["cost_micros"] == 30_500, "the built-in day price, 30.50 per 1 000 requests"
    assert service.db.conn.execute(
        "SELECT COUNT(*) FROM security_events WHERE event_type = 'usage_rate_added'"
    ).fetchone()[0] == 0
    unit = admin.post("/api/moderation/usage/rates", json={
        "provider": "yandexsearch", "model": "web-async", "unit": "input", "window": "day",
        "currency": "RUB", "price": "31", "effective_from": "2026-10-07",
    })
    assert unit.status_code == 422 and "code" not in unit.json()


def test_only_an_admin_may_enter_prices_or_run_the_check(rates_app, settings, service, sign_in, monkeypatch) -> None:
    from app.auth_accounts import ROLE_MODERATOR, new_account_id
    from app.auth_passwords import hash_password

    service.db.insert_account(
        account_id=new_account_id(), login="editor.two", role=ROLE_MODERATOR,
        password_hash=hash_password("a-moderator-password"), email="editor.two@ainewsdesk.ru",
    )
    moderator = TestClient(rates_app)
    sign_in(moderator, "editor.two", "a-moderator-password")
    body = {"provider": "gigachat", "model": "x", "unit": "input", "currency": "RUB", "price": "1", "effective_from": "2026-09-01"}
    assert moderator.post("/api/moderation/usage/rates", json=body).status_code == 403
    assert moderator.post("/api/moderation/usage/rates/sync").status_code == 403

    monkeypatch.setattr("app.usage_rate_sync.get_bytes", lambda url, **kw: DEEPSEEK_PAGE.encode())
    admin = TestClient(rates_app)
    sign_in(admin, settings.moderator_login, settings.moderator_password)
    response = admin.post("/api/moderation/usage/rates/sync")
    assert response.status_code == 200, response.text
    assert {c["provider"]: c["status"] for c in response.json()["checks"]} == {
        "deepseek": CHECK_OK, "gigachat": CHECK_UNSUPPORTED, "yandexart": CHECK_UNSUPPORTED,
        "yandexsearch": CHECK_UNSUPPORTED, "yandexai": CHECK_UNSUPPORTED,
    }
    event = service.db.conn.execute("SELECT event_type FROM security_events ORDER BY id DESC LIMIT 1").fetchone()
    assert event["event_type"] == "usage_rates_checked"


def test_the_series_endpoint_validates_and_filters(rates_app, settings, service, sign_in) -> None:
    service.db.insert_usage(UsageRecord(
        call_id="a", kind="image_generation", provider="yandexart", model="aliceai-image-art-3.0",
        status=STATUS_OK, units=1, actor="scheduler",
        # Whose material the call was for: the chart is read by owner now, and
        # the administrator's own view is the one this test signs in as.
        account_id=service.admin_account_id,
        created_at="2026-09-14T09:00:00",
    ))
    admin = TestClient(rates_app)
    sign_in(admin, settings.moderator_login, settings.moderator_password)
    ok = admin.get("/api/moderation/usage/series", params={"bucket": "day", "from": "2026-09-13", "to": "2026-09-15"})
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["bucket"] == "day" and [p["key"] for p in body["points"]] == ["2026-09-13", "2026-09-14", "2026-09-15"]
    assert body["points"][1]["calls"] == 1 and body["points"][1]["totals"] == {"RUB": "2.230000"}
    assert admin.get("/api/moderation/usage/series", params={"bucket": "minute"}).status_code == 422
    assert admin.get("/api/moderation/usage/series", params={"bucket": "hour", "from": "2026-01-01", "to": "2026-09-01"}).status_code == 422
    assert admin.get("/api/moderation/usage/series", params={"from": "2026-09-15", "to": "2026-09-01"}).status_code == 422
    assert admin.get("/api/moderation/usage/series", params={"from": "not-a-date"}).status_code == 422
    scoped = admin.get("/api/moderation/usage/series", params={"bucket": "day", "from": "2026-09-13", "to": "2026-09-15", "actor": "nobody"}).json()
    assert sum(p["calls"] for p in scoped["points"]) == 0
    token = TestClient(rates_app)
    assert token.get("/api/moderation/usage/series", headers={"X-Moderator-Token": settings.moderator_token}).status_code == 403
