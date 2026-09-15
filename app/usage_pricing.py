"""Provider price lists and the arithmetic that turns tokens into money.

Prices live in code and are seeded into `usage_rates` on start. A change of
price is a new row with a new `effective_from`, never an edit: the ledger keeps
the tokens, and `reprice` recomputes cost from them, so a rate that arrives
late corrects the past instead of leaving a permanent hole.

Money is integer micro-units of the provider's own currency (1e-6 USD or RUB).
Rates are per 1 000 000 tokens or per one image, also in micro-units, so a
cost is `tokens * rate // 1_000_000` with half-even rounding -- no float ever
touches a sum, and a year of rows adds up to the same number every time.

DeepSeek bills by the hour of the day: peak on weekdays 01:00-04:00 and
06:00-10:00 UTC, half price otherwise. The scheduler generates the daily post
at about 03:00 UTC, squarely inside the peak window, so the window is part of
the rate key rather than a footnote.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Iterable

from app.usage_tracking import STATUS_EMPTY, STATUS_OK, UsageRecord

MICRO = 1_000_000

UNIT_INPUT = "input"
UNIT_INPUT_CACHED = "input_cached"
UNIT_OUTPUT = "output"
UNIT_IMAGE = "image"

WINDOW_ANY = "any"
WINDOW_PEAK = "peak"
WINDOW_OFFPEAK = "offpeak"

CURRENCY_USD = "USD"
CURRENCY_RUB = "RUB"


@dataclass(frozen=True, slots=True)
class Rate:
    provider: str
    model: str
    unit: str
    currency: str
    price_micros: int
    effective_from: str
    window: str = WINDOW_ANY
    note: str = ""
    rate_id: int | None = None


def _usd(dollars: str) -> int:
    return int((Decimal(dollars) * MICRO).to_integral_value(ROUND_HALF_EVEN))


def _rub(rubles: str) -> int:
    return _usd(rubles)


# Prices as published on 2026-09-14. DeepSeek: api-docs.deepseek.com/quick_start/pricing
# (the page lists `deepseek-flash`; this project pins `deepseek-v4-flash`, which the
# `/models` endpoint still serves -- both ids get the flash price). Alice AI ART:
# aistudio.yandex.ru/docs/ru/ai-studio/pricing, 2.23 RUB per generated image incl.
# VAT. GigaChat: Sber's tariff pages were unreachable at the time of writing; the
# GigaChat-2-Max figures are from a third-party quote and are marked as such.
_SEP_2026 = "2026-09-14T00:00:00"
_DEEPSEEK_FLASH = (
    (UNIT_INPUT_CACHED, WINDOW_PEAK, "0.006"),
    (UNIT_INPUT_CACHED, WINDOW_OFFPEAK, "0.003"),
    (UNIT_INPUT, WINDOW_PEAK, "0.30"),
    (UNIT_INPUT, WINDOW_OFFPEAK, "0.15"),
    (UNIT_OUTPUT, WINDOW_PEAK, "1.20"),
    (UNIT_OUTPUT, WINDOW_OFFPEAK, "0.60"),
)
_DEEPSEEK_PRO = (
    (UNIT_INPUT_CACHED, WINDOW_PEAK, "0.044"),
    (UNIT_INPUT_CACHED, WINDOW_OFFPEAK, "0.022"),
    (UNIT_INPUT, WINDOW_PEAK, "1.32"),
    (UNIT_INPUT, WINDOW_OFFPEAK, "0.66"),
    (UNIT_OUTPUT, WINDOW_PEAK, "3.96"),
    (UNIT_OUTPUT, WINDOW_OFFPEAK, "1.98"),
)

BUILTIN_RATES: tuple[Rate, ...] = (
    *(
        Rate("deepseek", model, unit, CURRENCY_USD, _usd(price), _SEP_2026, window,
             "api-docs.deepseek.com, per 1M tokens")
        for model in ("deepseek-v4-flash", "deepseek-flash")
        for unit, window, price in _DEEPSEEK_FLASH
    ),
    *(
        Rate("deepseek", "deepseek-v4-pro", unit, CURRENCY_USD, _usd(price), _SEP_2026, window,
             "api-docs.deepseek.com, per 1M tokens")
        for unit, window, price in _DEEPSEEK_PRO
    ),
    Rate("gigachat", "GigaChat-2-Max", UNIT_INPUT, CURRENCY_RUB, _rub("1380"), _SEP_2026, WINDOW_ANY,
         "third-party quote (xtool.ru); verify against developers.sber.ru"),
    Rate("gigachat", "GigaChat-2-Max", UNIT_OUTPUT, CURRENCY_RUB, _rub("2760"), _SEP_2026, WINDOW_ANY,
         "third-party quote (xtool.ru); verify against developers.sber.ru"),
    Rate("yandexart", "aliceai-image-art-3.0", UNIT_IMAGE, CURRENCY_RUB, _rub("2.23"), _SEP_2026, WINDOW_ANY,
         "aistudio.yandex.ru pricing, per image incl. VAT"),
    Rate("yandexart", "*", UNIT_IMAGE, CURRENCY_RUB, _rub("2.23"), _SEP_2026, WINDOW_ANY,
         "one price for every image model in AI Studio"),
)


def billing_window(provider: str, created_at: str) -> str:
    """`peak` / `offpeak` for DeepSeek by UTC clock; `any` for everyone else."""

    if provider != "deepseek":
        return WINDOW_ANY
    try:
        moment = datetime.fromisoformat(created_at)
    except ValueError:
        return WINDOW_PEAK
    if moment.weekday() >= 5:
        return WINDOW_OFFPEAK
    hour = moment.hour
    if 1 <= hour < 4 or 6 <= hour < 10:
        return WINDOW_PEAK
    return WINDOW_OFFPEAK


def select_rates(candidates: Iterable[Rate], provider: str, model: str, created_at: str) -> dict[str, Rate]:
    """The rate per unit in force for this call, or nothing for a unit without one.

    Exact model beats the provider's `*`; a window-specific row beats `any`;
    only then does the newest `effective_from` decide. So a later `any` row
    never retires an older `peak`/`offpeak` pair: if a provider drops its
    windows, add a new pair with equal prices rather than a single `any` row.
    """

    window = billing_window(provider, created_at)
    chosen: dict[str, Rate] = {}

    def better(candidate: Rate, current: Rate | None) -> bool:
        if current is None:
            return True
        exact_new, exact_old = candidate.model != "*", current.model != "*"
        if exact_new != exact_old:
            return exact_new
        win_new, win_old = candidate.window != WINDOW_ANY, current.window != WINDOW_ANY
        if win_new != win_old:
            return win_new
        return candidate.effective_from > current.effective_from

    for rate in candidates:
        if rate.provider != provider or rate.effective_from > created_at:
            continue
        if rate.model not in (model, "*"):
            continue
        if rate.window not in (WINDOW_ANY, window):
            continue
        if better(rate, chosen.get(rate.unit)):
            chosen[rate.unit] = rate
    return chosen


def _micro_cost(quantity: int, rate: Rate) -> int:
    """Token rates are per million tokens; an image rate is per image."""

    if rate.unit == UNIT_IMAGE:
        return quantity * rate.price_micros
    value = (Decimal(quantity) * rate.price_micros / MICRO).to_integral_value(ROUND_HALF_EVEN)
    return int(value)


def cost_for(record: UsageRecord, rates: dict[str, Rate]) -> tuple[str | None, int | None, list[int]]:
    """`(currency, cost_micros, rate_ids)`; `(None, None, [])` when it cannot be priced.

    A failed or usage-less call costs nothing we can name. A call with tokens
    but a unit without a rate is unpriced as a whole: half a price is a wrong
    price.
    """

    if record.status not in (STATUS_OK, STATUS_EMPTY):
        return None, None, []
    if record.units > 0:
        rate = rates.get(UNIT_IMAGE)
        if rate is None:
            return None, None, []
        return rate.currency, _micro_cost(record.units, rate), [rate.rate_id or 0]
    if record.input_tokens is None and record.output_tokens is None:
        return None, None, []
    total = 0
    used: list[Rate] = []
    cached = record.input_cached_tokens or 0
    plain_input = max((record.input_tokens or 0) - cached, 0)
    if record.provider == "gigachat":
        # GigaChat reports precached tokens beside `prompt_tokens`, not inside it.
        plain_input = record.input_tokens or 0
    lines = [(UNIT_INPUT, plain_input), (UNIT_OUTPUT, record.output_tokens or 0)]
    if cached:
        lines.append((UNIT_INPUT_CACHED, cached))
    for unit, quantity in lines:
        rate = rates.get(unit)
        if rate is None:
            if unit == UNIT_INPUT_CACHED:
                # A provider that reports a cache but prices nothing for it
                # (GigaChat) is not charging for those tokens.
                continue
            return None, None, []
        used.append(rate)
        if quantity > 0:
            total += _micro_cost(quantity, rate)
    currencies = {rate.currency for rate in used}
    if len(currencies) != 1:
        return None, None, []
    # Zero billable tokens with a rate in force is a zero, not an unpriced call.
    return currencies.pop(), total, [rate.rate_id or 0 for rate in used]


def format_micros(value: int | None) -> str | None:
    """`1234567` -> `"1.234567"`: a fixed-point string, never a float."""

    if value is None:
        return None
    sign = "-" if value < 0 else ""
    value = abs(value)
    return f"{sign}{value // MICRO}.{value % MICRO:06d}"
