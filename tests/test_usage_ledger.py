"""The spend ledger: one row per paid request, priced by the rates in force.

Money is the one place where "approximately right" is wrong, so these tests pin
the arithmetic and the attribution rather than the shape of the tab: two rows
for a retried call, a row for a draft that never got saved, the Moscow day for
a request that UTC would file under tomorrow, and the peak/off-peak split
DeepSeek bills by.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_GUEST, ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.content_generation import ContentGenerator, PromptLogEntry
from app.db import Database
from app.moderation_api import build_app
from app.service import AINewsService
from app.usage_pricing import (
    MICRO,
    UNIT_INPUT,
    UNIT_OUTPUT,
    WINDOW_ANY,
    Rate,
    billing_window,
    cost_for,
    format_micros,
    select_rates,
)
from app.usage_reports import (
    REASON_NO_RATE,
    REASON_RATE_LATER,
    REASON_WINDOW,
    overview,
    period_for,
    range_between,
    range_for_period,
    summary,
    unpriced_reasons,
)
from app.usage_tracking import (
    STATUS_EMPTY,
    STATUS_FAILED,
    STATUS_NO_USAGE,
    STATUS_OK,
    UsageRecord,
    usage_owner,
    usage_scope,
)


def chat_reply(text: str, *, usage: dict | None, finish: str = "stop", model: str = "deepseek-v4-flash") -> dict:
    reply: dict = {
        "model": model,
        "choices": [{"finish_reason": finish, "message": {"content": text}}],
    }
    if usage is not None:
        reply["usage"] = usage
    return reply


DEEPSEEK_USAGE = {
    "prompt_tokens": 1000,
    "prompt_cache_hit_tokens": 400,
    "prompt_cache_miss_tokens": 600,
    "completion_tokens": 200,
    "completion_tokens_details": {"reasoning_tokens": 50},
}


def deepseek_settings(settings, **overrides):
    # The fake provider answers every prompt in Russian, so the English edition
    # is switched off: these tests are about the bill, not the translation.
    return settings.model_copy(
        update={
            "content_provider": "deepseek",
            "deepseek_api_key": "k",
            "translation_required": False,
            **overrides,
        }
    )


# --- Generator: what one call leaves behind ---------------------------------------


def test_a_retried_completion_leaves_two_rows_sharing_the_call_id(settings) -> None:
    generator = ContentGenerator(settings=deepseek_settings(settings))
    calls: list[dict] = []

    def fake_post(url, payload, **kwargs):
        calls.append(payload)
        if "max_tokens" in payload:
            return chat_reply(
                "", usage={"prompt_tokens": 900, "completion_tokens": 4096,
                           "completion_tokens_details": {"reasoning_tokens": 4096}},
                finish="length",
            )
        return chat_reply("Готово.", usage=DEEPSEEK_USAGE)

    generator._post_json = fake_post  # type: ignore[method-assign]
    # A thinking preset with a budget is what triggers the retry without max_tokens.
    from app.generation_profile import validate_profile_payload
    from tests.test_generation_profile import preset_payload

    generator.set_generation_profile(
        validate_profile_payload(
            {"active_preset_id": "warm", "presets": [preset_payload(
                content_provider="deepseek", text_params={"thinking": "enabled", "max_tokens": 4096}
            )]},
            settings,
        )
    )

    assert generator._complete_text("deepseek", "s", "u", kind="post_summary") == "Готово."

    records = generator.drain_usage_records()
    assert [r.attempt for r in records] == [1, 2]
    assert len({r.call_id for r in records}) == 1
    assert records[0].status == STATUS_EMPTY
    assert records[0].output_tokens == 4096
    assert records[1].status == STATUS_OK
    assert records[1].input_cached_tokens == 400
    assert records[1].reasoning_tokens == 50
    assert records[1].model == "deepseek-v4-flash"
    assert records[0].kind == "post_summary" and records[0].category == "text"
    # The prompt log carries the same id, so a bill can be traced to its prompt.
    assert generator.drain_prompt_logs()[0]["call_id"] == records[0].call_id


def test_gigachat_is_priced_by_the_model_ordered_not_the_versioned_echo(settings) -> None:
    """GigaChat answers `"model": "GigaChat-2-Max:2.0.28.2"`; the price list names `GigaChat-2-Max`."""

    live = settings.model_copy(update={"content_provider": "gigachat", "gigachat_api_key": "k"})
    generator = ContentGenerator(settings=live)
    generator._gigachat_access_token = lambda: "token"  # type: ignore[method-assign]
    generator._post_json = lambda url, payload, **kw: chat_reply(  # type: ignore[method-assign]
        "Текст.", usage={"prompt_tokens": 1000, "completion_tokens": 100, "precached_prompt_tokens": 300},
        model="GigaChat-2-Max:2.0.28.2",
    )
    assert generator._complete_text("gigachat", "s", "u", kind="post_summary") == "Текст."
    (record,) = generator.drain_usage_records()
    assert record.model == "GigaChat-2-Max"
    db = Database(":memory:")
    db.init_schema()
    db.seed_usage_rates()
    row_id = db.insert_usage(record)
    row = db.conn.execute("SELECT currency, cost_micros FROM generation_usage WHERE id = ?", (row_id,)).fetchone()
    assert row["currency"] == "RUB"
    assert row["cost_micros"] == 1000 * 1380 + 100 * 2760


def test_a_success_with_zero_billable_tokens_costs_zero_not_unpriced() -> None:
    db = Database(":memory:")
    db.init_schema()
    db.seed_usage_rates()
    rates = select_rates(db.list_usage_rates("deepseek"), "deepseek", "deepseek-v4-flash", "2026-09-14T12:00:00")
    record = UsageRecord(
        call_id="c", kind="post_summary", provider="deepseek", model="deepseek-v4-flash",
        status=STATUS_OK, input_tokens=0, output_tokens=0,
    )
    assert cost_for(record, rates)[:2] == ("USD", 0)


def test_a_failing_ledger_sink_does_not_cost_the_post(settings, caplog) -> None:
    service = _live_text_service(settings)

    def broken(record):
        raise RuntimeError("disk full")

    service.generator.usage_sink = broken
    now = datetime(2026, 8, 3, 5, 30, tzinfo=ZoneInfo(settings.timezone))
    result = service.generate_daily_draft_now(now=now, actor="admin:alexa")
    assert result["state"] == "awaiting_moderation"
    assert "usage record dropped" in caplog.text


def test_a_200_without_usage_is_recorded_as_no_usage_not_zero(settings) -> None:
    generator = ContentGenerator(settings=deepseek_settings(settings))
    generator._post_json = lambda url, payload, **kw: chat_reply("Текст.", usage=None)  # type: ignore[method-assign]

    assert generator._complete_text("deepseek", "s", "u", kind="post_summary") == "Текст."
    (record,) = generator.drain_usage_records()
    assert record.status == STATUS_NO_USAGE
    assert record.input_tokens is None and record.output_tokens is None


def test_a_transport_failure_is_a_failed_row_with_a_short_reason(settings) -> None:
    generator = ContentGenerator(settings=deepseek_settings(settings))
    generator._post_json = lambda url, payload, **kw: None  # type: ignore[method-assign]
    generator._last_request_error = "HTTP 503"

    assert generator._complete_text("deepseek", "s", "u", kind="post_summary") is None
    (record,) = generator.drain_usage_records()
    assert record.status == STATUS_FAILED
    assert record.error == "HTTP 503"


def test_the_ledger_keeps_an_error_code_never_the_provider_body() -> None:
    from app.usage_tracking import error_code

    assert error_code('HTTP 429 Too Many Requests | {"error": "messages[0].content ..."}') == "HTTP 429"
    assert error_code("URLError: <urlopen error timed out>") == "URLError"
    assert error_code("TimeoutError: timed out") == "TimeoutError"
    assert error_code("provider returned nothing") == "request_failed"
    assert error_code(None) == "request_failed"


def test_the_local_provider_leaves_no_rows(settings) -> None:
    generator = ContentGenerator(settings=settings)
    body, _ = generator.generate_post([], topic="ai_business")
    assert body
    assert generator.generate_image(body, topic="ai_business")
    assert generator.drain_usage_records() == []


def test_the_art_director_prompt_counts_as_the_cover(settings) -> None:
    generator = ContentGenerator(settings=deepseek_settings(settings))
    generator._post_json = lambda url, payload, **kw: chat_reply("A poster.", usage=DEEPSEEK_USAGE)  # type: ignore[method-assign]
    generator._complete_text("deepseek", "s", "u", kind="image_prompt")
    (record,) = generator.drain_usage_records()
    assert record.category == "image"


def test_each_images_api_attempt_is_one_row_and_a_picture_is_one_unit(settings, monkeypatch) -> None:
    image_settings = settings.model_copy(
        update={"image_provider": "yandexart", "yandex_art_api_key": "k", "yandex_art_folder_id": "f"}
    )
    generator = ContentGenerator(settings=image_settings)
    answers = iter([None, {"data": [{"b64_json": "iVBORw0KGgoAAAAAAAAAAAAAAAAAAAAA"}]}])

    def fake_post(url, payload, **kwargs):
        answer = next(answers)
        if answer is None:
            generator._last_request_error = "HTTP 429 Too Many Requests"
        return answer

    generator._post_json = fake_post  # type: ignore[method-assign]
    monkeypatch.setattr("app.content_generation.time.sleep", lambda _s: None)
    generator._generate_image_prompt_via_llm = lambda **kw: "a poster"  # type: ignore[method-assign]

    assert generator.generate_image("body", topic="ai_business")

    records = generator.drain_usage_records()
    assert [(r.kind, r.attempt, r.status, r.units) for r in records] == [
        ("image_generation", 1, STATUS_FAILED, 0),
        ("image_generation", 2, STATUS_OK, 1),
    ]
    assert records[0].call_id == records[1].call_id
    assert records[1].model == "aliceai-image-art-3.0"
    assert records[1].provider == "yandexart"


def test_the_prompt_log_entry_exposes_its_call_id() -> None:
    entry = PromptLogEntry(kind="k", provider="p", system_prompt="s", user_prompt="u")
    assert entry.as_dict()["call_id"] == entry.call_id
    assert len(entry.call_id) == 32


# --- Pricing ----------------------------------------------------------------------


def test_deepseek_bills_peak_on_weekday_mornings_and_off_peak_otherwise() -> None:
    assert billing_window("deepseek", "2026-09-14T03:00:00") == "peak"      # Monday 03:00 UTC
    assert billing_window("deepseek", "2026-09-14T07:59:00") == "peak"
    assert billing_window("deepseek", "2026-09-14T05:00:00") == "offpeak"
    assert billing_window("deepseek", "2026-09-14T12:00:00") == "offpeak"
    assert billing_window("deepseek", "2026-09-12T03:00:00") == "offpeak"   # Saturday
    assert billing_window("gigachat", "2026-09-14T03:00:00") == WINDOW_ANY


@pytest.mark.parametrize("model", ["deepseek-v4-flash", "deepseek-flash"])
def test_deepseek_cost_splits_cache_hits_and_does_not_double_count_reasoning(settings, model: str) -> None:
    """`deepseek-flash`, the id of V4.1-Flash (step DS-0.8), costs what the pinned
    `deepseek-v4-flash` costs: moving a preset or `DISCOVERY_LLM_MODEL` to it
    changes no price."""
    db = Database(":memory:")
    db.init_schema()
    db.seed_usage_rates()
    rates = select_rates(db.list_usage_rates("deepseek"), "deepseek", model, "2026-09-14T03:00:00")
    record = UsageRecord(
        call_id="c", kind="post_summary", provider="deepseek", model=model,
        status=STATUS_OK, input_tokens=1_000_000, input_cached_tokens=400_000,
        output_tokens=100_000, reasoning_tokens=60_000,
    )
    currency, cost, used = cost_for(record, rates)
    # Peak: 400k cached at $0.006/M + 600k missed at $0.30/M + 100k out at $1.20/M.
    assert currency == "USD"
    assert cost == 2_400 + 180_000 + 120_000
    assert len(used) == 3

    off_peak = select_rates(db.list_usage_rates("deepseek"), "deepseek", model, "2026-09-14T12:00:00")
    assert cost_for(record, off_peak)[1] == (2_400 + 180_000 + 120_000) // 2


def test_gigachat_precached_tokens_are_beside_prompt_tokens_and_free() -> None:
    rates = {
        UNIT_INPUT: Rate("gigachat", "GigaChat-2-Max", UNIT_INPUT, "RUB", 1380 * MICRO, "2026-01-01", rate_id=1),
        UNIT_OUTPUT: Rate("gigachat", "GigaChat-2-Max", UNIT_OUTPUT, "RUB", 2760 * MICRO, "2026-01-01", rate_id=2),
    }
    record = UsageRecord(
        call_id="c", kind="post_summary", provider="gigachat", model="GigaChat-2-Max",
        status=STATUS_OK, input_tokens=1000, input_cached_tokens=500, output_tokens=100,
    )
    currency, cost, _ = cost_for(record, rates)
    assert currency == "RUB"
    assert cost == 1000 * 1380 + 100 * 2760


def test_an_image_costs_the_per_image_rate_and_a_failed_one_costs_nothing() -> None:
    db = Database(":memory:")
    db.init_schema()
    db.seed_usage_rates()
    rates = select_rates(db.list_usage_rates("yandexart"), "yandexart", "aliceai-image-art-3.0", "2026-09-14T03:00:00")
    ok = UsageRecord(call_id="c", kind="image_generation", provider="yandexart", model="aliceai-image-art-3.0", status=STATUS_OK, units=1)
    assert cost_for(ok, rates) == ("RUB", 2_230_000, [rates["image"].rate_id])
    failed = UsageRecord(call_id="c", kind="image_generation", provider="yandexart", model="aliceai-image-art-3.0", status=STATUS_FAILED)
    assert cost_for(failed, rates) == (None, None, [])
    # A model id Yandex adds tomorrow still prices through the provider's `*`.
    other = select_rates(db.list_usage_rates("yandexart"), "yandexart", "aliceai-image-art-4.0", "2026-09-14T03:00:00")
    assert other["image"].model == "*"


def test_an_unknown_model_is_unpriced_rather_than_free() -> None:
    db = Database(":memory:")
    db.init_schema()
    db.seed_usage_rates()
    record = UsageRecord(
        call_id="c", kind="post_summary", provider="deepseek", model="deepseek-v9",
        status=STATUS_OK, input_tokens=10, output_tokens=10,
    )
    row_id = db.insert_usage(record)
    row = db.conn.execute("SELECT currency, cost_micros FROM generation_usage WHERE id = ?", (row_id,)).fetchone()
    assert row["currency"] is None and row["cost_micros"] is None
    breakdown = db.usage_breakdown("2000-01-01T00:00:00", "2100-01-01T00:00:00")
    assert int(breakdown[0]["unpriced"]) == 1


def test_a_rate_added_later_reprices_stored_tokens_from_its_effective_date() -> None:
    db = Database(":memory:")
    db.init_schema()
    db.register_local_date("Europe/Moscow")
    early = UsageRecord(
        call_id="a", kind="post_summary", provider="deepseek", model="deepseek-v9", status=STATUS_OK,
        input_tokens=1_000_000, output_tokens=0, created_at="2026-09-01T12:00:00",
    )
    late = UsageRecord(
        call_id="b", kind="post_summary", provider="deepseek", model="deepseek-v9", status=STATUS_OK,
        input_tokens=1_000_000, output_tokens=0, created_at="2026-09-20T12:00:00",
    )
    db.insert_usage(early)
    db.insert_usage(late)
    db.seed_usage_rates([
        Rate("deepseek", "deepseek-v9", UNIT_INPUT, "USD", 500_000, "2026-09-10T00:00:00", WINDOW_ANY),
        Rate("deepseek", "deepseek-v9", UNIT_OUTPUT, "USD", 500_000, "2026-09-10T00:00:00", WINDOW_ANY),
    ])

    assert db.reprice_usage("2026-09-01", "2026-09-30") == 1

    rows = db.conn.execute(
        "SELECT call_id, cost_micros FROM generation_usage ORDER BY call_id"
    ).fetchall()
    assert [(r["call_id"], r["cost_micros"]) for r in rows] == [("a", None), ("b", 500_000)]


def test_seeding_the_price_list_twice_adds_nothing() -> None:
    db = Database(":memory:")
    db.init_schema()
    first = db.seed_usage_rates()
    assert first > 0
    assert db.seed_usage_rates() == 0


def test_money_is_formatted_as_fixed_point_text() -> None:
    assert format_micros(3_180_000) == "3.180000"
    assert format_micros(5) == "0.000005"
    assert format_micros(None) is None


# --- Search API and AI Studio: the unit comes from the pair (DS-0.5) --------------
#
# Decision R-D28 of `docs/discovery/stage2/plan.md` and ADR-D04: what the counts
# of a row mean -- tokens, images or requests -- is read from (provider, model),
# not from `units > 0`. The prices are the built-in list, roubles with VAT, from
# `docs/discovery/11-cost-and-ops.md` O3.1 and O5-5.


def _priced_ledger() -> Database:
    """A ledger with the built-in price list, filed by the Moscow day."""

    db = Database(":memory:")
    db.init_schema()
    db.register_local_date("Europe/Moscow")
    db.seed_usage_rates()
    return db


def _price_of(db: Database, record: UsageRecord) -> tuple[str | None, int | None]:
    row_id = db.insert_usage(record)
    row = db.conn.execute("SELECT currency, cost_micros FROM generation_usage WHERE id = ?", (row_id,)).fetchone()
    return row["currency"], row["cost_micros"]


def test_a_cover_and_a_text_call_keep_their_price_to_the_micro() -> None:
    """Covers and DeepSeek calls already in the ledger are priced as before:
    `generation_usage_cost_micros` is a preserved counter of the deploy act,
    and a reprice after the release must change nothing."""

    db = _priced_ledger()
    cover = UsageRecord(
        call_id="cover", kind="image_generation", provider="yandexart", model="aliceai-image-art-3.0",
        status=STATUS_OK, units=1, created_at="2026-09-14T03:00:00",
    )
    text = UsageRecord(
        call_id="text", kind="post_summary", provider="deepseek", model="deepseek-v4-flash", status=STATUS_OK,
        input_tokens=1_000_000, input_cached_tokens=400_000, output_tokens=100_000, created_at="2026-09-14T03:00:00",
    )

    assert _price_of(db, cover) == ("RUB", 2_230_000)
    assert _price_of(db, text) == ("USD", 2_400 + 180_000 + 120_000)
    assert db.reprice_usage("2026-09-01", "2026-09-30") == 0


@pytest.mark.parametrize(
    ("model", "created_at", "window", "micros"),
    [
        # 07:59:59 and 08:00:00 in Moscow: the last second of the night, the first of the day.
        ("web-async", "2026-10-06T04:59:59", "night", 25_410),
        ("web-async", "2026-10-06T05:00:00", "day", 30_500),
        # 23:59:59 and midnight in Moscow.
        ("web-async", "2026-10-06T20:59:59", "day", 30_500),
        ("web-async", "2026-10-06T21:00:00", "night", 25_410),
        # Every day of the week: Saturday at 06:00 Moscow is the night price too.
        ("web-async", "2026-10-10T03:00:00", "night", 25_410),
        ("web-sync", "2026-10-06T04:59:59", "night", 366_000),
        ("web-sync", "2026-10-06T05:00:00", "day", 488_000),
    ],
)
def test_a_search_is_one_request_at_the_moscow_day_or_night_price(
    model: str, created_at: str, window: str, micros: int
) -> None:
    """Search API bills the night from 00:00:00 to 07:59:59 Moscow time, every
    day; the moment is the row's `created_at` (naive UTC), the desk's own
    timezone plays no part."""

    db = _priced_ledger()
    search = UsageRecord(
        call_id="search", kind="search_submit", provider="yandexsearch", model=model, status=STATUS_OK,
        units=1, raw_usage={"requests": 1, "mode": "deferred"}, created_at=created_at,
    )

    assert billing_window("yandexsearch", created_at) == window
    assert _price_of(db, search) == ("RUB", micros)


@pytest.mark.parametrize(
    ("model", "micros"), [("wordstat-top", 20_000), ("wordstat-dynamics", 20_000), ("wordstat-regions", 50_000)]
)
def test_wordstat_is_one_request_at_one_price_day_and_night(model: str, micros: int) -> None:
    db = _priced_ledger()
    for created_at in ("2026-10-06T03:00:00", "2026-10-06T12:00:00"):  # 06:00 and 15:00 in Moscow
        call = UsageRecord(
            call_id=created_at, kind="wordstat", provider="yandexsearch", model=model, status=STATUS_OK,
            units=1, created_at=created_at,
        )
        assert _price_of(db, call) == ("RUB", micros), created_at


@pytest.mark.parametrize(
    "model", ["text-embeddings-v2-doc", "text-embeddings-v2-query", "text-search-doc", "text-search-query"]
)
def test_an_embeddings_batch_is_priced_by_its_input_tokens_alone(model: str) -> None:
    """One row per batch of at most 50 requests (R-D28): the tokens add up, the
    number of requests rides in `raw_usage`. Embeddings report no output, and
    no output rate is needed for a price -- a row without one would be left out
    of the month and of the owner's ceiling."""

    db = _priced_ledger()
    batch = UsageRecord(
        call_id="batch", kind="embedding", provider="yandexai", model=model, status=STATUS_OK,
        input_tokens=10_000, raw_usage={"requests": 50}, created_at="2026-10-06T12:00:00",
    )

    # 10 000 tokens at 10.10 roubles per million (0.0101 per thousand).
    assert _price_of(db, batch) == ("RUB", 101_000)
    assert db.usage_unpriced_count("2026-10-01", "2026-10-31") == 0
    assert batch.category == "embedding"


def test_alice_ai_llm_flash_is_priced_for_input_cache_and_output() -> None:
    from app.usage_tracking import chat_usage_record

    db = _priced_ledger()
    call = chat_usage_record(
        call_id="alice", kind="query_plan", provider="yandexai", model="aliceai-llm-flash", attempt=1, round=0,
        response={"usage": {
            "prompt_tokens": 10_000, "completion_tokens": 2_000, "prompt_tokens_details": {"cached_tokens": 4_000},
        }},
        error=None, has_text=True,
    )
    call.created_at = "2026-10-06T12:00:00"

    # 6 000 fresh tokens at 100, 4 000 cached at 25 and 2 000 out at 200 roubles per million.
    assert _price_of(db, call) == ("RUB", 600_000 + 100_000 + 400_000)
    assert call.category == "text"


def test_a_search_price_is_per_thousand_requests_and_one_request_costs_a_thousandth() -> None:
    """The ×1000 trap: the price list says 30.50 roubles for 1 000 requests,
    and that is what the form stores; one request costs 0.0305 roubles."""

    from app.usage_rate_sync import validate_rate_fields

    day = validate_rate_fields(
        provider="yandexsearch", model="web-async", unit="request", window="day", currency="RUB",
        price="30,5", effective_from="2026-10-05",
    )
    night = validate_rate_fields(
        provider="yandexsearch", model="web-async", unit="request", window="night", currency="RUB",
        price="25.41", effective_from="2026-10-05",
    )
    assert (day.price_micros, night.price_micros) == (30_500_000, 25_410_000)

    def search(units: int) -> UsageRecord:
        return UsageRecord(
            call_id="s", kind="search_submit", provider="yandexsearch", model="web-async", status=STATUS_OK, units=units,
        )

    currency, micros, _ = cost_for(search(1), {"request": day})
    assert (currency, format_micros(micros)) == ("RUB", "0.030500"), "not 30.5 and not 30 500 roubles"
    assert cost_for(search(1), {"request": night})[1] == 25_410
    assert cost_for(search(1_000), {"request": day})[1] == 30_500_000, "a thousand requests cost the list price"
    # A search row that counted no request is not free: it is unpriced.
    assert cost_for(search(0), {"request": day}) == (None, None, [])


def test_search_and_embeddings_are_their_own_kinds_of_spend() -> None:
    from app.usage_tracking import category_for_kind

    kinds = ("search_submit", "search_sync", "wordstat", "embedding", "query_plan", "post_summary", "image_prompt")
    assert {kind: category_for_kind(kind) for kind in kinds} == {
        "search_submit": "search",
        "search_sync": "search",
        "wordstat": "search",
        "embedding": "embedding",
        # A language model's task is text, whoever sells it.
        "query_plan": "text",
        "post_summary": "text",
        "image_prompt": "image",
    }


def test_search_rows_are_requests_not_covers_in_the_summary_and_the_reasons() -> None:
    db = _priced_ledger()
    db.seed_usage_rates([
        Rate("yandexsearch", "night-only", "request", "RUB", 25_410_000, "2026-10-01T00:00:00", "night"),
    ])
    for index, (kind, provider, model, counts) in enumerate((
        ("search_submit", "yandexsearch", "web-async", {"units": 1}),
        ("search_submit", "yandexsearch", "web-async", {"units": 1}),
        ("search_sync", "yandexsearch", "web-sync", {"units": 1}),
        ("image_generation", "yandexart", "aliceai-image-art-3.0", {"units": 1}),
        ("embedding", "yandexai", "text-embeddings-v2-doc", {"input_tokens": 10_000}),
        # No price for the day window, and no price at all.
        ("search_submit", "yandexsearch", "night-only", {"units": 1}),
        ("wordstat", "yandexsearch", "wordstat-unknown", {"units": 1}),
    )):
        db.insert_usage(UsageRecord(
            call_id=f"c{index}", kind=kind, provider=provider, model=model, status=STATUS_OK,
            created_at="2026-10-06T12:00:00", **counts,  # 15:00 in Moscow: the day price
        ))
    spend_range = range_between(
        datetime(2026, 10, 6), datetime(2026, 10, 7), bucket="day", timezone="Europe/Moscow",
        now_utc=datetime(2026, 10, 10),
    )

    body = summary(db, spend_range, actor=None, timezone="Europe/Moscow", include_actors=False)

    by_model = {(entry["provider"], entry["model"]): entry for entry in body["by_model"]}
    web = by_model[("yandexsearch", "web-async")]
    assert (web["requests"], web["images"], web["totals"]) == (2, 0, {"RUB": "0.061000"})
    cover = by_model[("yandexart", "aliceai-image-art-3.0")]
    assert (cover["images"], cover["requests"]) == (1, 0)
    by_category = {entry["category"]: entry for entry in body["by_category"]}
    assert set(by_category) == {"search", "image", "embedding"}
    assert (by_category["search"]["requests"], by_category["search"]["images"], by_category["search"]["unpriced"]) == (5, 0, 2)
    assert by_category["embedding"]["input_tokens"] == 10_000
    assert body["totals"] == {"RUB": format_micros(2 * 30_500 + 488_000 + 2_230_000 + 101_000)}
    assert body["calls"]["unpriced"] == 2
    # What is missing is a price per request -- never a price per image.
    assert [(r["model"], r["reason"], r["units"], r["window"]) for r in body["unpriced_reasons"]] == [
        ("night-only", REASON_WINDOW, ["request"], "day"),
        ("wordstat-unknown", REASON_NO_RATE, ["request"], ""),
    ]


def test_a_late_price_list_reprices_search_and_embeddings_by_their_pair() -> None:
    """`reprice_usage` rebuilds a row from its stored counts; the unit comes from
    the pair there too, so a search row is never repriced as a cover."""

    db = Database(":memory:")
    db.init_schema()
    db.register_local_date("Europe/Moscow")
    search = UsageRecord(
        call_id="s", kind="search_submit", provider="yandexsearch", model="web-async", status=STATUS_OK,
        units=1, created_at="2026-10-06T03:00:00",
    )
    batch = UsageRecord(
        call_id="e", kind="embedding", provider="yandexai", model="text-embeddings-v2-query", status=STATUS_OK,
        input_tokens=1_000_000, raw_usage={"requests": 50}, created_at="2026-10-06T03:00:00",
    )
    assert _price_of(db, search) == (None, None) and _price_of(db, batch) == (None, None)

    db.seed_usage_rates()

    assert db.reprice_usage("2026-10-01", "2026-10-31") == 2
    rows = db.conn.execute("SELECT call_id, currency, cost_micros FROM generation_usage").fetchall()
    # 06:00 in Moscow is the night price; a million tokens cost the list price.
    assert {r["call_id"]: (r["currency"], r["cost_micros"]) for r in rows} == {
        "s": ("RUB", 25_410), "e": ("RUB", 10_100_000),
    }
    assert db.reprice_usage("2026-10-01", "2026-10-31") == 0


# --- Calendar ---------------------------------------------------------------------


def test_a_late_evening_request_is_filed_under_the_moscow_day() -> None:
    db = Database(":memory:")
    db.init_schema()
    db.register_local_date("Europe/Moscow")
    record = UsageRecord(
        call_id="c", kind="post_summary", provider="deepseek", model="m", status=STATUS_NO_USAGE,
        created_at="2026-06-30T20:30:00",  # 23:30 in Moscow, still 30 June
    )
    db.insert_usage(record)
    record.created_at = "2026-06-30T21:30:00"  # 00:30 on 1 July in Moscow
    db.insert_usage(record)
    days = [r["local_day"] for r in db.conn.execute("SELECT local_day FROM generation_usage ORDER BY id")]
    assert days == ["2026-06-30", "2026-07-01"]


def test_periods_are_calendar_periods_and_the_week_is_the_digest_week() -> None:
    wednesday = date(2026, 6, 30)  # a Tuesday, in fact: 2026-06-30
    day = period_for("day", wednesday)
    assert (day.from_day, day.to_day, day.key) == ("2026-06-30", "2026-06-30", "2026-06-30")
    week = period_for("week", wednesday)
    assert (week.from_day, week.to_day, week.key) == ("2026-06-29", "2026-07-05", "2026-07-05")
    month = period_for("month", wednesday)
    assert (month.from_day, month.to_day, month.key) == ("2026-06-01", "2026-06-30", "2026-06")
    year = period_for("year", wednesday)
    assert (year.from_day, year.to_day, year.key) == ("2026-01-01", "2026-12-31", "2026")


def _ledger_with_days(days: list[tuple[str, int]]) -> Database:
    db = Database(":memory:")
    db.init_schema()
    db.register_local_date("Europe/Moscow")
    db.seed_usage_rates([
        Rate("yandexart", "aliceai-image-art-3.0", "image", "RUB", 2_000_000, "2020-01-01T00:00:00", WINDOW_ANY),
    ])
    for day, images in days:
        for _ in range(images):
            db.insert_usage(UsageRecord(
                call_id=day, kind="image_generation", provider="yandexart", model="aliceai-image-art-3.0",
                status=STATUS_OK, units=1, created_at=f"{day}T09:00:00",
            ))
    return db


def _range(granularity: str, anchor: date, *, now: datetime, bucket: str | None = None, since: str | None = None):
    return range_for_period(
        period_for(granularity, anchor), bucket=bucket, timezone="Europe/Moscow",
        now_utc=now, today=now.date(), since=since,
    )


def test_a_month_breaks_down_by_day_and_the_rows_add_up_to_the_range() -> None:
    db = _ledger_with_days([("2026-06-01", 2), ("2026-06-15", 3), ("2026-06-30", 1)])
    spend_range = _range("month", date(2026, 6, 10), now=datetime(2026, 9, 15, 12), since="2026-06-01")
    whole = summary(db, spend_range, actor=None, timezone="Europe/Moscow", include_actors=False)
    rows = whole["by_period"]
    assert [r["key"] for r in rows][:2] == ["2026-06-01", "2026-06-02"]
    assert len(rows) == 30, "a past month lists every day, idle ones included"
    by_key = {r["key"]: r for r in rows}
    assert by_key["2026-06-01"]["totals"] == {"RUB": "4.000000"}
    assert by_key["2026-06-02"]["totals"] == {} and by_key["2026-06-02"]["calls"] == 0
    total = sum(int(r["totals"].get("RUB", "0").replace(".", "")) for r in rows)
    assert total == int(whole["totals"]["RUB"].replace(".", ""))
    assert whole["period"] == {
        "granularity": "month", "key": "2026-06", "from": "2026-06-01", "to": "2026-06-30",
        "from_at": "2026-06-01T00:00", "to_at": "2026-07-01T00:00", "bucket": "day",
        "timezone": "Europe/Moscow", "is_current": False,
    }
    assert whole["unpriced_reasons"] == []


def test_a_year_breaks_down_by_month_from_tracking_start_up_to_now_only() -> None:
    db = _ledger_with_days([("2026-02-03", 1), ("2026-09-01", 2)])
    spend_range = _range("year", date(2026, 9, 15), now=datetime(2026, 9, 15, 12), since="2026-02-03")
    rows = summary(db, spend_range, actor=None, timezone="Europe/Moscow", include_actors=False)["by_period"]
    assert [r["key"] for r in rows] == [f"2026-{m:02d}" for m in range(2, 10)], (
        "months before tracking began are not rows; months after today are not either"
    )
    assert rows[0]["totals"] == {"RUB": "2.000000"} and rows[7]["totals"] == {"RUB": "4.000000"}
    assert spend_range.is_current and spend_range.bucket == "month"


def test_a_week_breaks_down_by_day_and_a_day_by_the_hour_and_the_reader_may_pick_the_bucket() -> None:
    db = _ledger_with_days([("2026-09-14", 1)])
    now = datetime(2026, 9, 15, 9)  # 12:00 in Moscow
    week = _range("week", date(2026, 9, 15), now=now)
    rows = summary(db, week, actor=None, timezone="Europe/Moscow", include_actors=False)["by_period"]
    assert [r["key"] for r in rows] == ["2026-09-14", "2026-09-15"], "future days are not rows of zeros"
    day = _range("day", date(2026, 9, 15), now=now)
    hours = summary(db, day, actor=None, timezone="Europe/Moscow", include_actors=False)["by_period"]
    assert [r["key"] for r in hours] == [f"2026-09-15T{h:02d}:00" for h in range(0, 13)]
    hourly_week = _range("week", date(2026, 9, 15), now=now, bucket="hour")
    assert hourly_week.bucket == "hour"


def test_a_leap_february_lists_29_days_and_a_moderator_sees_only_their_own_parts() -> None:
    db = _ledger_with_days([("2028-02-01", 1), ("2028-02-29", 1)])
    db.insert_usage(UsageRecord(
        call_id="mine", kind="image_generation", provider="yandexart", model="aliceai-image-art-3.0",
        status=STATUS_OK, units=1, actor="moderator:ivan", created_at="2028-02-10T09:00:00",
    ))
    spend_range = _range("month", date(2028, 2, 15), now=datetime(2029, 1, 1))
    everyone = summary(db, spend_range, actor=None, timezone="Europe/Moscow", include_actors=True)
    assert len(everyone["by_period"]) == 29 and everyone["by_period"][-1]["key"] == "2028-02-29"
    assert sum(int(r["calls"]) for r in everyone["by_period"]) == 3
    assert {a["actor"] for a in everyone["by_actor"]} == {"unknown", "moderator:ivan"}
    own = summary(db, spend_range, actor="moderator:ivan", timezone="Europe/Moscow", include_actors=False)
    assert [r["key"] for r in own["by_period"] if r["calls"]] == ["2028-02-10"]
    assert own["by_period"][9]["totals"] == {"RUB": "2.000000"}
    assert own["calls"]["total"] == 1 and own["by_category"][0]["images"] == 1


def test_a_named_range_is_half_open_and_its_breakdowns_agree_with_its_buckets() -> None:
    db = _ledger_with_days([("2026-09-14", 2), ("2026-09-15", 1)])
    # 15 September, 00:00-13:00 Moscow: the 14th is out, the 15th's 12:00 call is in.
    spend_range = range_between(
        datetime(2026, 9, 14, 21), datetime(2026, 9, 15, 10), bucket="hour",
        timezone="Europe/Moscow", now_utc=datetime(2026, 9, 15, 10, 30),
    )
    body = summary(db, spend_range, actor=None, timezone="Europe/Moscow", include_actors=False)
    assert body["period"]["granularity"] == "range" and body["period"]["key"] == "2026-09-15T00:00/2026-09-15T13:00"
    assert body["period"]["from"] == "2026-09-15" and body["period"]["to"] == "2026-09-15"
    assert body["period"]["is_current"] is False
    assert body["calls"]["total"] == 1
    assert sum(int(p["calls"]) for p in body["by_period"]) == body["calls"]["total"]
    assert len(body["by_period"]) == 13
    assert body["by_category"][0]["totals"] == body["totals"] == {"RUB": "2.000000"}


def test_unpriced_reasons_name_the_missing_unit_and_the_date_a_rate_must_start_from() -> None:
    db = Database(":memory:")
    db.init_schema()
    db.register_local_date("Europe/Moscow")
    db.seed_usage_rates()
    db.seed_usage_rates([
        Rate("deepseek", "peak-only", UNIT_INPUT, "USD", 1_000_000, "2020-01-01T00:00:00", "peak"),
        Rate("deepseek", "peak-only", UNIT_OUTPUT, "USD", 1_000_000, "2020-01-01T00:00:00", "peak"),
    ])
    for call_id, model, created in (
        ("unknown-1", "deepseek-v9", "2026-09-15T03:00:00"),
        ("unknown-2", "deepseek-v9", "2026-09-16T03:00:00"),
        ("early", "deepseek-v4-flash", "2026-09-10T03:00:00"),
        ("offpeak", "peak-only", "2026-09-15T12:00:00"),
        ("priced", "deepseek-v4-flash", "2026-09-15T03:00:00"),
    ):
        db.insert_usage(UsageRecord(
            call_id=call_id, kind="post_summary", provider="deepseek", model=model, status=STATUS_OK,
            input_tokens=10, output_tokens=10, created_at=created,
        ))
    spend_range = range_between(
        datetime(2026, 9, 1), datetime(2026, 9, 30), bucket="day", timezone="Europe/Moscow",
        now_utc=datetime(2026, 9, 30),
    )
    reasons = unpriced_reasons(db, spend_range, actor=None, timezone="Europe/Moscow")
    by_model = {r["model"]: r for r in reasons}
    assert set(by_model) == {"deepseek-v9", "deepseek-v4-flash", "peak-only"}
    unknown = by_model["deepseek-v9"]
    assert unknown["reason"] == REASON_NO_RATE and unknown["units"] == [UNIT_INPUT, UNIT_OUTPUT]
    # Moments are the desk's wall clock: 03:00 UTC is 06:00 in Moscow.
    assert unknown["calls"] == 2 and unknown["first_at"] == "2026-09-15T06:00" and unknown["last_at"] == "2026-09-16T06:00"
    early = by_model["deepseek-v4-flash"]
    assert early["reason"] == REASON_RATE_LATER and early["rate_from"] == "2026-09-14T03:00"
    assert early["units"] == [UNIT_INPUT, UNIT_OUTPUT] and early["calls"] == 1
    window = by_model["peak-only"]
    assert window["reason"] == REASON_WINDOW and window["window"] == "offpeak"
    body = summary(db, spend_range, actor=None, timezone="Europe/Moscow", include_actors=False)
    assert body["calls"]["unpriced"] == 4 and len(body["unpriced_reasons"]) == 3
    # A model with a rate for every call has nothing to explain.
    later = range_between(
        datetime(2026, 9, 15), datetime(2026, 9, 15, 6), bucket="hour", timezone="Europe/Moscow",
        now_utc=datetime(2026, 9, 30),
    )
    assert [r["model"] for r in unpriced_reasons(db, later, actor=None, timezone="Europe/Moscow")] == ["deepseek-v9"]


def test_the_rate_form_lists_the_configured_model_first_then_the_ledger_and_the_price_list() -> None:
    from app.usage_reports import model_choices

    db = Database(":memory:")
    db.init_schema()
    db.seed_usage_rates()
    db.insert_usage(UsageRecord(
        call_id="c", kind="post_summary", provider="gigachat", model="GigaChat-2-Pro", status=STATUS_OK,
        input_tokens=1, output_tokens=1,
    ))
    choices = model_choices(db, db.list_usage_rates(), {"gigachat": "GigaChat-Max", "deepseek": "deepseek-v4-flash"})
    assert choices["gigachat"] == ["GigaChat-Max", "GigaChat-2-Pro", "GigaChat-2-Max"]
    assert choices["deepseek"][0] == "deepseek-v4-flash" and "deepseek-v4-pro" in choices["deepseek"]
    assert "*" not in choices["yandexart"] and choices["yandexart"] == ["aliceai-image-art-3.0"]


# --- Service: attribution -------------------------------------------------------


def _live_text_service(settings) -> AINewsService:
    live = deepseek_settings(settings)
    db = Database(live.sqlite_path)
    generator = ContentGenerator(settings=live)
    generator._post_json = lambda url, payload, **kw: chat_reply(  # type: ignore[method-assign]
        "Заголовок: тестовый пост. " * 40, usage=DEEPSEEK_USAGE
    )
    return AINewsService(settings=live, db=db, generator=generator)


def test_manual_generation_is_billed_to_the_moderator_and_the_draft(settings) -> None:
    service = _live_text_service(settings)
    now = datetime(2026, 8, 3, 5, 30, tzinfo=ZoneInfo(settings.timezone))

    result = service.generate_daily_draft_now(now=now, actor="moderator:ivan")

    rows = service.db.conn.execute(
        "SELECT actor, trigger, owner_kind, owner_id, kind FROM generation_usage"
    ).fetchall()
    assert rows, "text calls went through a paid provider and must be in the ledger"
    assert {r["actor"] for r in rows} == {"moderator:ivan"}
    assert {r["trigger"] for r in rows} == {"generate_now"}
    assert {(r["owner_kind"], r["owner_id"]) for r in rows} == {("draft", result["draft_id"])}


def test_scheduled_generation_is_billed_to_the_scheduler(settings) -> None:
    service = _live_text_service(settings)
    now = datetime(2026, 8, 3, 6, 30, tzinfo=ZoneInfo(settings.timezone))

    tick = service.run_scheduler_tick(now=now)

    assert tick.get("draft_id")
    rows = service.db.conn.execute("SELECT DISTINCT actor, trigger FROM generation_usage").fetchall()
    assert [(r["actor"], r["trigger"]) for r in rows] == [("scheduler", "scheduled")]


def test_ops_ingest_and_publish_name_the_person_not_unknown(settings, monkeypatch, signed_client) -> None:
    """A publication may still buy a cover or a translation; `/ops/*` and Publish
    used to run the model under `actor=unknown`."""

    service = _live_text_service(settings)
    draft = service.ingest_from_sources(actor="moderator:ivan")
    rows = service.db.conn.execute(
        "SELECT DISTINCT actor, trigger FROM generation_usage WHERE owner_id = ?", (draft.draft_id,)
    ).fetchall()
    assert [(r["actor"], r["trigger"]) for r in rows] == [("moderator:ivan", "ingest")]

    from fastapi.testclient import TestClient as _Client

    seen: dict[str, object] = {}

    def fake_publish(draft_id, post_date, *, actor=None):
        seen.update(draft_id=draft_id, actor=actor)
        return "published"

    monkeypatch.setattr(service, "publish_if_approved", fake_publish)
    app = build_app(settings=settings, service=service)
    # The console's Publish is a named person's act (registry N-12, tier 2)...
    client = signed_client(app, service)
    response = client.post(f"/api/moderation/{draft.draft_id}/publish", json={"request_id": "r1"})
    assert response.status_code == 200, response.text
    assert seen["actor"] == "admin:moderator"
    # ...while `/ops/publish-approved` stays the operations token's break-glass path.
    headers = {"X-Moderator-Token": settings.moderator_token}
    response = _Client(app).post("/ops/publish-approved", json={"draft_id": draft.draft_id}, headers=headers)
    assert response.status_code == 200, response.text
    assert seen["actor"] == "moderator_api_user"


def test_a_draft_that_fails_after_the_model_answered_is_still_billed(settings) -> None:
    live = deepseek_settings(
        settings,
        image_provider="yandexart",
        yandex_art_api_key="k",
        yandex_art_folder_id="f",
        image_required=True,
    )
    db = Database(live.sqlite_path)
    generator = ContentGenerator(settings=live)

    def fake_post(url, payload, **kwargs):
        if url == live.yandex_art_images_url:
            generator._last_request_error = "HTTP 500"
            return None
        return chat_reply("Заголовок: тестовый пост. " * 40, usage=DEEPSEEK_USAGE)

    generator._post_json = fake_post  # type: ignore[method-assign]
    service = AINewsService(settings=live, db=db, generator=generator)
    now = datetime(2026, 8, 3, 5, 30, tzinfo=ZoneInfo(settings.timezone))

    with pytest.raises(ValueError, match="image generation failed"):
        service.generate_daily_draft_now(now=now, actor="admin:alexa")

    rows = service.db.conn.execute(
        "SELECT owner_kind, owner_id, kind, status FROM generation_usage"
    ).fetchall()
    assert any(r["kind"] == "post_summary" and r["status"] == "ok" for r in rows)
    assert any(r["kind"] == "image_generation" and r["status"] == "failed" for r in rows)
    owner_ids = {r["owner_id"] for r in rows}
    assert len(owner_ids) == 1
    saved = service.db.conn.execute(
        "SELECT COUNT(*) AS n FROM post_drafts WHERE draft_id = ?", (owner_ids.pop(),)
    ).fetchone()["n"]
    assert saved == 0, "the draft was never saved, the bill still was"


def test_scopes_are_outermost_wins_and_owners_innermost_wins() -> None:
    from app.usage_tracking import current_actor, current_owner, current_trigger

    with usage_scope(actor="admin:alexa", trigger="moderate"):
        with usage_scope(actor="scheduler", trigger="digest"):
            assert current_actor() == "admin:alexa"
            assert current_trigger() == "moderate"
        with usage_owner("draft", "d1"):
            with usage_owner("digest", "2026-09-20"):
                assert current_owner() == ("digest", "2026-09-20")
            assert current_owner() == ("draft", "d1")
    assert current_actor() == "unknown"
    assert current_owner() == ("none", "")


def test_the_paying_account_is_innermost_and_stamped_on_the_record() -> None:
    """The account is the owner of the material, set by the entry point that
    resolves it -- so it nests like the owner, not like the actor, and `None`
    clears rather than inherits."""

    from app.usage_tracking import current_account, stamp_scope, usage_account

    assert current_account() is None
    with usage_scope(actor="scheduler", trigger="scheduled"):
        with usage_account("acc-admin"):
            assert current_account() == "acc-admin"
            with usage_account("acc-moderator"):
                record = stamp_scope(UsageRecord(
                    call_id="c", kind="post_summary", provider="deepseek", model="m", status=STATUS_OK,
                ))
                assert (record.actor, record.trigger, record.account_id) == ("scheduler", "scheduled", "acc-moderator")
            with usage_account(None):
                assert current_account() is None
            assert current_account() == "acc-admin"
    assert current_account() is None
    assert stamp_scope(UsageRecord(call_id="c", kind="k", provider="p", model="m", status=STATUS_OK)).account_id is None


def test_the_ledger_reads_by_whose_material_it_was(service: AINewsService) -> None:
    """`actor` is who pressed the button; `account_id` is whose material it was.

    The scheduler generating a moderator's day writes `scheduler` as the actor
    and their account as the payer, so a bill filtered by actor would hide the
    larger half of what they owe.
    """

    for call_id, actor, account in (
        ("theirs-scheduled", "scheduler", "acc-moderator"),
        ("theirs-by-hand", "moderator:editor.two", "acc-moderator"),
        ("mine", "scheduler", "acc-admin"),
    ):
        service.db.insert_usage(UsageRecord(
            call_id=call_id, kind="post_summary", provider="deepseek", model="deepseek-v4-flash",
            status=STATUS_OK, input_tokens=1_000_000, output_tokens=100_000,
            actor=actor, account_id=account, created_at="2026-09-14T12:00:00",
        ))

    period = period_for("day", date(2026, 9, 14))
    theirs = service.db.usage_totals(period.from_day, period.to_day, None, "acc-moderator")
    mine = service.db.usage_totals(period.from_day, period.to_day, None, "acc-admin")
    by_hand = service.db.usage_totals(period.from_day, period.to_day, "moderator:editor.two", "acc-moderator")

    assert sum(int(row["calls"]) for row in theirs) == 2
    assert sum(int(row["calls"]) for row in mine) == 1
    assert sum(int(row["calls"]) for row in by_hand) == 1

    # The administrator's "who spent this" list narrows to one owner's material.
    actors = {
        row["actor"]
        for row in service.db.usage_by_actor(
            "2026-09-14T00:00:00", "2026-09-15T00:00:00", "acc-moderator"
        )
    }
    assert actors == {"scheduler", "moderator:editor.two"}

    tiles = overview(service.db, date(2026, 9, 14), None, "acc-moderator")
    assert tiles["periods"]["day"]["calls"] == 2


# --- API: who sees what -------------------------------------------------------------


@pytest.fixture()
def spend_app(settings, service, email_outbox):
    return build_app(settings=settings, service=service)


def _seed_ledger(service: AINewsService, account_id: str | None = None) -> None:
    """Four calls against one owner's material, by three different actors.

    The account is what the tab filters by now: a moderator's bill is their
    material's, whoever pressed the button, and the administrator's default view
    is their own material rather than the whole service
    (`docs/platform/plan-owner-model.md`, D1).
    """

    owner = account_id or str(service.admin_account_id)
    for actor, kind, provider, model, tokens in (
        ("scheduler", "post_summary", "deepseek", "deepseek-v4-flash", (1_000_000, 0, 100_000)),
        ("moderator:editor.two", "editorial_review", "deepseek", "deepseek-v4-flash", (500_000, 0, 50_000)),
        ("admin:moderator", "image_prompt", "deepseek", "deepseek-v4-flash", (100_000, 0, 10_000)),
    ):
        service.db.insert_usage(UsageRecord(
            call_id=f"{owner}-{actor}", kind=kind, provider=provider, model=model, status=STATUS_OK,
            input_tokens=tokens[0], input_cached_tokens=tokens[1], output_tokens=tokens[2],
            actor=actor, account_id=owner, created_at="2026-09-14T12:00:00",
        ))
    service.db.insert_usage(UsageRecord(
        call_id=f"{owner}-img", kind="image_generation", provider="yandexart",
        model="aliceai-image-art-3.0", status=STATUS_OK, units=1, actor="scheduler",
        account_id=owner, created_at="2026-09-14T12:00:00",
    ))


def _moderator(spend_app, service, sign_in) -> TestClient:
    return _moderator_account(spend_app, service, sign_in)[0]


def _moderator_account(spend_app, service, sign_in) -> tuple[TestClient, str]:
    """A signed-in moderator and their account id, which is what the tab filters by."""

    account_id = new_account_id()
    service.db.insert_account(
        account_id=account_id, login="editor.two", role=ROLE_MODERATOR,
        password_hash=hash_password("a-moderator-password"), email="editor.two@ainewsdesk.ru",
    )
    client = TestClient(spend_app)
    sign_in(client, "editor.two", "a-moderator-password")
    return client, account_id


def test_the_admin_sees_every_actor_and_the_moderator_only_themselves(spend_app, settings, service, sign_in) -> None:
    _seed_ledger(service)
    admin = TestClient(spend_app)
    sign_in(admin, settings.moderator_login, settings.moderator_password)

    response = admin.get("/api/moderation/usage/summary", params={"granularity": "day", "anchor": "2026-09-14"})
    assert response.status_code == 200, response.text
    body = response.json()
    # 2026-09-14 is the first day the built-in price list covers; whether it is
    # "today" depends on when the suite runs.
    from app.time_utils import local_date_from_utc, utc_now_naive

    today = local_date_from_utc(utc_now_naive().isoformat(), settings.timezone)
    period = body["period"]
    assert (period["granularity"], period["key"], period["from"], period["to"]) == ("day", "2026-09-14", "2026-09-14", "2026-09-14")
    assert period["from_at"] == "2026-09-14T00:00" and period["bucket"] == "hour"
    assert period["is_current"] == (today == "2026-09-14")
    assert body["calls"]["total"] == 4
    assert {a["actor"] for a in body["by_actor"]} == {"scheduler", "moderator:editor.two", "admin:moderator"}
    assert {c["category"] for c in body["by_category"]} == {"text", "image"}
    assert set(body["totals"]) == {"USD", "RUB"}
    assert body["totals"]["RUB"] == "2.230000"
    assert body["unpriced_reasons"] == []
    # A day is broken down by the hour; the 12:00 UTC calls sit in the 15:00 Moscow bucket.
    assert [p["key"] for p in body["by_period"]][:2] == ["2026-09-14T00:00", "2026-09-14T01:00"]
    assert sum(int(p["calls"]) for p in body["by_period"]) == 4
    assert next(p for p in body["by_period"] if p["calls"])["key"] == "2026-09-14T15:00"
    month = admin.get("/api/moderation/usage/summary", params={"granularity": "month", "anchor": "2026-09-14"}).json()
    # The ledger's first row is the 14th, so the month's timeline starts there.
    assert month["period"]["bucket"] == "day" and month["period"]["from"] == "2026-09-14"
    assert [row["key"] for row in month["by_period"]][0] == "2026-09-14"
    assert month["by_period"][0]["calls"] == 4
    # (12:00 UTC on a Monday is off-peak for DeepSeek: 1.6M in at $0.15 + 160k out at $0.60.)
    assert body["totals"]["USD"] == format_micros(1_600_000 * 150_000 // MICRO + 160_000 * 600_000 // MICRO)
    # The chart's own fields name the range directly; a bare date is the whole day.
    named = admin.get("/api/moderation/usage/summary", params={"from": "2026-09-14", "to": "2026-09-14", "bucket": "hour"})
    assert named.status_code == 200, named.text
    assert named.json()["period"]["granularity"] == "range" and named.json()["period"]["to_at"] == "2026-09-15T00:00"
    assert len(named.json()["by_period"]) == 24 and named.json()["calls"]["total"] == 4
    assert named.json()["totals"] == body["totals"]
    both = admin.get("/api/moderation/usage/summary", params={"granularity": "day", "from": "2026-09-14"})
    assert both.status_code == 422
    # A current year by the hour is fine (it starts where tracking began and ends now); a
    # named range of eight months by the hour is more points than a chart can show.
    assert admin.get("/api/moderation/usage/summary", params={"granularity": "year", "bucket": "hour", "anchor": "2026-09-14"}).status_code == 200
    assert admin.get("/api/moderation/usage/summary", params={"from": "2026-01-01", "to": "2026-09-01", "bucket": "hour"}).status_code == 422

    moderator, moderator_id = _moderator_account(spend_app, service, sign_in)
    _seed_ledger(service, moderator_id)

    response = moderator.get("/api/moderation/usage/summary", params={"granularity": "day", "anchor": "2026-09-14", "actor": "scheduler"})
    assert response.status_code == 200, response.text
    body = response.json()
    # Their material's whole bill: the scheduler's calls for their day are theirs
    # to pay, and the `actor` parameter is not theirs to use.
    assert body["calls"]["total"] == 4, "a moderator sees their material's bill, not their clicks"
    assert "by_actor" not in body

    # The administrator's default view is their own material; a moderator's is
    # reached by naming them, and everybody's by asking for everybody.
    mine = admin.get("/api/moderation/usage/summary", params={"granularity": "day", "anchor": "2026-09-14"}).json()
    theirs = admin.get(
        "/api/moderation/usage/summary",
        params={"granularity": "day", "anchor": "2026-09-14", "owner": moderator_id},
    ).json()
    everyone = admin.get(
        "/api/moderation/usage/summary",
        params={"granularity": "day", "anchor": "2026-09-14", "owner": "all"},
    ).json()
    assert (mine["calls"]["total"], theirs["calls"]["total"], everyone["calls"]["total"]) == (4, 4, 8)
    assert {entry["actor"] for entry in theirs["by_actor"]} == {
        "scheduler", "moderator:editor.two", "admin:moderator",
    }
    # And a moderator may not name anybody else.
    assert moderator.get(
        "/api/moderation/usage/summary",
        params={"granularity": "day", "anchor": "2026-09-14", "owner": str(service.admin_account_id)},
    ).status_code == 404

    overview = moderator.get("/api/moderation/usage/overview")
    assert overview.status_code == 200
    assert set(overview.json()["periods"]) == {"day", "week", "month", "year"}


def test_the_operations_token_and_a_guest_cannot_read_spend(spend_app, settings, service, sign_in) -> None:
    anonymous = TestClient(spend_app)
    assert anonymous.get("/api/moderation/usage/overview").status_code == 401

    token = TestClient(spend_app)
    assert token.get("/api/moderation/usage/overview", headers={"X-Moderator-Token": settings.moderator_token}).status_code == 403
    assert token.get("/api/moderation/usage/rates", headers={"X-Moderator-Token": settings.moderator_token}).status_code == 403

    service.db.insert_account(
        account_id=new_account_id(), login="visitor.one", role=ROLE_GUEST,
        password_hash=hash_password("a-guest-password-value"), email="visitor@ainewsdesk.ru",
    )
    guest = TestClient(spend_app)
    sign_in(guest, "visitor.one", "a-guest-password-value")
    assert guest.get("/api/moderation/usage/summary").status_code == 403


def test_only_the_admin_may_reprice_and_it_is_journaled(spend_app, settings, service, sign_in) -> None:
    moderator = _moderator(spend_app, service, sign_in)
    refused = moderator.post("/api/moderation/usage/reprice", json={"from": "2026-09-01", "to": "2026-09-14"})
    assert refused.status_code == 403

    admin = TestClient(spend_app)
    sign_in(admin, settings.moderator_login, settings.moderator_password)
    backwards = admin.post("/api/moderation/usage/reprice", json={"from": "2026-09-14", "to": "2026-09-01"})
    assert backwards.status_code == 422
    done = admin.post("/api/moderation/usage/reprice", json={"from": "2026-09-01", "to": "2026-09-14"})
    assert done.status_code == 200, done.text
    assert done.json()["changed"] == 0
    event = service.db.conn.execute(
        "SELECT event_type FROM security_events ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert event["event_type"] == "usage_repriced"


def test_the_summary_refuses_a_bad_granularity_and_a_far_anchor(spend_app, settings, sign_in) -> None:
    admin = TestClient(spend_app)
    sign_in(admin, settings.moderator_login, settings.moderator_password)
    assert admin.get("/api/moderation/usage/summary", params={"granularity": "decade"}).status_code == 422
    assert admin.get("/api/moderation/usage/summary", params={"anchor": "2019-01-01"}).status_code == 422
    assert admin.get("/api/moderation/usage/summary", params={"anchor": "not-a-date"}).status_code == 422
    assert admin.get("/api/moderation/usage/summary", params={"bucket": "minute"}).status_code == 422
    rates = admin.get("/api/moderation/usage/rates")
    assert rates.status_code == 200
    assert any(r["provider"] == "yandexart" and r["price"] == "2.230000" for r in rates.json()["rates"])
    models = rates.json()["models"]
    assert models["gigachat"][0] == settings.gigachat_model and models["deepseek"][0] == settings.deepseek_model
    assert models["yandexart"] == [settings.yandex_art_model]


def test_the_price_list_names_every_search_and_ai_studio_model(spend_app, settings, sign_in) -> None:
    """The operator sees the built-in prices of the new providers -- and that
    nothing confirms them by machine, so they are checked by hand."""

    admin = TestClient(spend_app)
    sign_in(admin, settings.moderator_login, settings.moderator_password)

    body = admin.get("/api/moderation/usage/rates").json()

    assert body["models"]["yandexsearch"] == ["web-async", "web-sync", "wordstat-dynamics", "wordstat-regions", "wordstat-top"]
    assert body["models"]["yandexai"] == [
        "aliceai-llm-flash", "text-embeddings-v2-doc", "text-embeddings-v2-query", "text-search-doc", "text-search-query",
    ]
    new = [rate for rate in body["rates"] if rate["provider"] in ("yandexsearch", "yandexai")]
    assert {rate["currency"] for rate in new} == {"RUB"}
    assert {(r["provider"], r["model"], r["unit"], r["window"]): r["price"] for r in new} == {
        ("yandexsearch", "web-async", "request", "day"): "30.500000",
        ("yandexsearch", "web-async", "request", "night"): "25.410000",
        ("yandexsearch", "web-sync", "request", "day"): "488.000000",
        ("yandexsearch", "web-sync", "request", "night"): "366.000000",
        ("yandexsearch", "wordstat-top", "request", "any"): "20.000000",
        ("yandexsearch", "wordstat-dynamics", "request", "any"): "20.000000",
        ("yandexsearch", "wordstat-regions", "request", "any"): "50.000000",
        ("yandexai", "text-embeddings-v2-doc", "input", "any"): "10.100000",
        ("yandexai", "text-embeddings-v2-query", "input", "any"): "10.100000",
        ("yandexai", "text-search-doc", "input", "any"): "10.100000",
        ("yandexai", "text-search-query", "input", "any"): "10.100000",
        ("yandexai", "aliceai-llm-flash", "input", "any"): "100.000000",
        ("yandexai", "aliceai-llm-flash", "input_cached", "any"): "25.000000",
        ("yandexai", "aliceai-llm-flash", "output", "any"): "200.000000",
    }
    checks = {check["provider"]: check["status"] for check in body["checks"]}
    assert (checks["yandexsearch"], checks["yandexai"]) == ("manual", "manual")


# --- Console: the spend tab reads the unit the service prices by -------------------


def test_the_spend_tab_shows_a_search_price_per_thousand_requests_and_counts_requests() -> None:
    from tests import _frontend as fe

    script = fe.script()
    harness = (
        "let currentLanguage = 'ru';\n"
        "const DATE_LOCALES = { ru: 'ru-RU', en: 'en-GB' };\n"
        "function t(key, params) { return params ? `${key}:${JSON.stringify(params)}` : key; }\n"
        + fe.function_body(script, "function dateLocale(", "function applyStaticTranslations(")
        + fe.function_body(script, "function usageMoney(", "function usageTotals(")
        + fe.function_body(script, "function usageTokens(", "function usageMomentLabel(")
        + fe.function_body(script, "function usageTokenLine(", "function usageUnitList(")
        + fe.function_body(script, "function usageRateUnitLabel(", "function renderUsageRates(")
        + """
const rate = (unit, window, price) => ({ provider: "p", model: "m", unit, window, price, currency: "RUB" });
console.log(JSON.stringify({
  search: usageRateLine([rate("request", "day", "30.500000"), rate("request", "night", "25.410000")]),
  wordstat: usageRateLine([rate("request", "any", "20.000000")]),
  embeddings: usageRateLine([rate("input", "any", "10.100000")]),
  cover: usageRateLine([rate("image", "any", "2.230000")]),
  deepseek: usageRateLine([rate("input", "peak", "0.300000"), rate("input", "offpeak", "0.150000")]),
  units: ["yandexsearch", "yandexart", "yandexai", "deepseek", "gigachat"].map(usageDefaultUnit),
  line: usageTokenLine({ calls: 3, input_tokens: 0, output_tokens: 0, images: 0, requests: 3 }),
}));
"""
    )

    seen = json.loads(fe.run_node(harness))

    # Day / night, per 1 000 requests -- the way the provider prints it.
    assert seen["search"].endswith(" usage.rates.perRequestsusage.rates.windowsNight"), seen["search"]
    assert "30,50" in seen["search"] and "25,41" in seen["search"] and " / " in seen["search"]
    assert seen["wordstat"].endswith(" usage.rates.perRequests") and "20,00" in seen["wordstat"]
    assert seen["embeddings"].startswith("usage.rates.unit.input ") and seen["embeddings"].endswith(" usage.rates.perMillion")
    assert seen["cover"].endswith(" usage.rates.perImage")
    assert seen["deepseek"].endswith(" usage.rates.perMillionusage.rates.windows")
    # The rate form opens on the unit the provider sells.
    assert seen["units"] == ["request", "image", "input", "input", "input"]
    # Three searches are three requests, not three pictures.
    assert seen["line"] == 'usage.calls.few:{"count":"3"} · usage.requests.few:{"count":"3"}'
