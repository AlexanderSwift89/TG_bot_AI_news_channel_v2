"""Provider price lists and the arithmetic that turns tokens, images and requests into money.

Prices live in code and are seeded into `usage_rates` on start. A change of
price is a new row with a new `effective_from`, never an edit: the ledger keeps
the counts, and `reprice` recomputes cost from them, so a rate that arrives
late corrects the past instead of leaving a permanent hole.

Money is integer micro-units of the provider's own currency (1e-6 USD or RUB).
Rates are per 1 000 000 tokens, per one image or per 1 000 requests -- each in
the quantity the provider's price list is printed in -- also in micro-units,
so a cost is `tokens * rate // 1_000_000` or `requests * rate // 1_000` with
half-even rounding -- no float ever touches a sum, and a year of rows adds up
to the same number every time.

What the counts of a row are priced in is a property of the pair (provider,
model), `price_form`: tokens, input tokens alone, images or requests. The row
has no column for it (decision R-D28 of `docs/discovery/stage2/plan.md`,
ADR-D04): the pair is already in every row, a column would repeat it and could
contradict it, and a form read wrong is put right by repricing, not by
rewriting rows.

DeepSeek bills by the hour of the day: peak on weekdays 01:00-04:00 and
06:00-10:00 UTC, half price otherwise. The scheduler generates the daily post
at about 03:00 UTC, squarely inside the peak window, so the window is part of
the rate key rather than a footnote. Yandex Search API bills a cheaper night,
00:00:00-07:59:59 Moscow time every day, by the same key.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Iterable
from zoneinfo import ZoneInfo

from app.usage_tracking import STATUS_EMPTY, STATUS_OK, UsageRecord

MICRO = 1_000_000

UNIT_INPUT = "input"
UNIT_INPUT_CACHED = "input_cached"
UNIT_OUTPUT = "output"
UNIT_IMAGE = "image"
UNIT_REQUEST = "request"

WINDOW_ANY = "any"
WINDOW_PEAK = "peak"
WINDOW_OFFPEAK = "offpeak"
WINDOW_DAY = "day"
WINDOW_NIGHT = "night"

CURRENCY_USD = "USD"
CURRENCY_RUB = "RUB"

# A token rate is per million tokens and a request rate per thousand requests:
# the quantities the providers print their prices in. A rate kept in the
# provider's own terms can be checked against the page by eye, while a price
# typed per single request is a fraction of a kopeck -- the place where a price
# ends up a thousand times wrong, in either direction.
TOKENS_PER_RATE = 1_000_000
REQUESTS_PER_RATE = 1_000

# What the counts of a row are priced in.
FORM_TOKENS = "tokens"              # `input` and `output`, `input_cached` when it has a rate
FORM_INPUT_TOKENS = "input_tokens"  # `input` alone: embeddings have no output to price
FORM_IMAGE = "image"                # `units` images
FORM_REQUESTS = "requests"          # `units` requests

FORM_UNITS: dict[str, tuple[str, ...]] = {
    FORM_TOKENS: (UNIT_INPUT, UNIT_INPUT_CACHED, UNIT_OUTPUT),
    FORM_INPUT_TOKENS: (UNIT_INPUT,),
    FORM_IMAGE: (UNIT_IMAGE,),
    FORM_REQUESTS: (UNIT_REQUEST,),
}

# (provider, model prefix, form): the first match wins; "" matches every model
# of the provider, and a pair nobody listed is sold by the token, like every
# language model so far.
PRICE_FORMS: tuple[tuple[str, str, str], ...] = (
    ("yandexart", "", FORM_IMAGE),
    ("yandexsearch", "", FORM_REQUESTS),
    # AI Studio embeddings, both generations (`docs/discovery/05-ranking.md` §1.1).
    ("yandexai", "text-embeddings-", FORM_INPUT_TOKENS),
    ("yandexai", "text-search-", FORM_INPUT_TOKENS),
    # GigaChat's embedding models -- `Embeddings`, `Embeddings-2`, `EmbeddingsGigaR`
    # -- the reserve adapter of step DS-3.1: billed by the tokens of the input, one
    # price for all three (developers.sber.ru, «Создать эмбеддинг», 2026-10-07).
    # No built-in rate: until an administrator enters one, `require_billing`
    # keeps the adapter off.
    ("gigachat", "Embeddings", FORM_INPUT_TOKENS),
)

# The billing windows a rate of a pair may name: (provider, model prefix,
# windows), the first match wins, as in `PRICE_FORMS`; a pair nobody listed has
# one price round the clock, `any`. Search API sells web search at a day price
# and a night price and has none for the whole day, so its modes take no
# `any`: `select_rates` lets a window's row beat `any` whatever their dates,
# and an `any` row typed beside the built-in day and night would be stored,
# reported as added, and read by no call. DeepSeek keeps `any` beside its
# windows, as it always has -- the rule of `select_rates` was written for it,
# and a model id its list does not window yet is priced round the clock.
PRICE_WINDOWS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("deepseek", "", (WINDOW_ANY, WINDOW_PEAK, WINDOW_OFFPEAK)),
    ("yandexsearch", "web-", (WINDOW_DAY, WINDOW_NIGHT)),
    ("yandexsearch", "", (WINDOW_ANY, WINDOW_DAY, WINDOW_NIGHT)),
)

_MOSCOW = ZoneInfo("Europe/Moscow")
# Search API's night is 00:00:00-07:59:59 Moscow time, every day of the week.
_SEARCH_NIGHT_ENDS = 8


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

# Yandex Search API and AI Studio for Discovery v2: roubles with VAT, as checked
# on 2026-10-05 (`docs/discovery/11-cost-and-ops.md` O3.1, O5-5). Both price pages
# are drawn in the browser and answer a robot with a captcha, so the figures
# are the stage brief's of 2026-10-04, confirmed against the provider's dollar
# price list: USD x 100 x 1.22 (VAT) gives the rouble price to the kopeck.
# - Search API, per 1 000 requests; the night is 00:00:00-07:59:59 Moscow time.
#   Wordstat has one price round the clock, and only the dollar list confirms
#   it: in the documentation snapshot of 2026-03-03 Wordstat was a free preview.
# - Embeddings, per million input tokens (0.0101 per thousand), one price for
#   every dimension and both generations; `text-search-*` is the older one,
#   the reserve of `docs/discovery/05-ranking.md` §1.5.
# - Alice AI LLM Flash, per million tokens: from the brief alone, not checked
#   again on 2026-10-05, and its model id is not in the documentation snapshot.
#   A call under another id stays unpriced until a rate is entered for it.
_OCT_2026 = "2026-10-05T00:00:00"
_SEARCH_API = (
    ("web-async", WINDOW_DAY, "30.50"),
    ("web-async", WINDOW_NIGHT, "25.41"),
    ("web-sync", WINDOW_DAY, "488"),
    ("web-sync", WINDOW_NIGHT, "366"),
    ("wordstat-top", WINDOW_ANY, "20"),
    ("wordstat-dynamics", WINDOW_ANY, "20"),
    ("wordstat-regions", WINDOW_ANY, "50"),
)
_EMBEDDING_MODELS = ("text-embeddings-v2-doc", "text-embeddings-v2-query", "text-search-doc", "text-search-query")
_ALICE_LLM_FLASH = (
    (UNIT_INPUT, "100"),
    (UNIT_INPUT_CACHED, "25"),
    (UNIT_OUTPUT, "200"),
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
    *(
        Rate("yandexsearch", model, UNIT_REQUEST, CURRENCY_RUB, _rub(price), _OCT_2026, window,
             "11-cost-and-ops.md O3.1, per 1000 requests incl. VAT")
        for model, window, price in _SEARCH_API
    ),
    *(
        Rate("yandexai", model, UNIT_INPUT, CURRENCY_RUB, _rub("10.10"), _OCT_2026, WINDOW_ANY,
             "11-cost-and-ops.md O3.1, per 1M input tokens incl. VAT")
        for model in _EMBEDDING_MODELS
    ),
    *(
        Rate("yandexai", "aliceai-llm-flash", unit, CURRENCY_RUB, _rub(price), _OCT_2026, WINDOW_ANY,
             "11-cost-and-ops.md O3.1 (brief of 2026-10-04), per 1M tokens incl. VAT; model id to verify")
        for unit, price in _ALICE_LLM_FLASH
    ),
)


def price_form(provider: str, model: str) -> str:
    """What the counts of a call by this pair are priced in: one of `FORM_*`."""

    for known, prefix, form in PRICE_FORMS:
        if provider == known and model.startswith(prefix):
            return form
    return FORM_TOKENS


def units_for(provider: str, model: str) -> tuple[str, ...]:
    """The rate units a call by this pair is priced with."""

    return FORM_UNITS[price_form(provider, model)]


def windows_for(provider: str, model: str) -> tuple[str, ...]:
    """The billing windows a rate of this pair may name (`PRICE_WINDOWS`)."""

    for known, prefix, windows in PRICE_WINDOWS:
        if provider == known and model.startswith(prefix):
            return windows
    return (WINDOW_ANY,)


def billing_window(provider: str, created_at: str) -> str:
    """The window a call is billed in, or `any` for a provider without windows.

    DeepSeek: `peak` / `offpeak` by the UTC clock. Search API: `night` /
    `day` by the Moscow clock -- the provider's night, whatever timezone the
    desk runs in. A deferred search is billed by its submission: its row is
    written when the provider accepts it, and the time it finished processing
    is not known then (ADR-D04 keeps it so until a billing statement shows
    otherwise). A moment that cannot be read gets the dearer window.
    """

    if provider == "yandexsearch":
        try:
            moment = datetime.fromisoformat(created_at)
        except ValueError:
            return WINDOW_DAY
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        return WINDOW_NIGHT if moment.astimezone(_MOSCOW).hour < _SEARCH_NIGHT_ENDS else WINDOW_DAY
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
    A pair sold by window alone takes no `any` row at all (`PRICE_WINDOWS`).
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
    """An image rate is per image, a request rate per 1 000 requests, a token rate per million tokens."""

    if rate.unit == UNIT_IMAGE:
        return quantity * rate.price_micros
    per = REQUESTS_PER_RATE if rate.unit == UNIT_REQUEST else TOKENS_PER_RATE
    value = (Decimal(quantity) * rate.price_micros / per).to_integral_value(ROUND_HALF_EVEN)
    return int(value)


def cost_for(record: UsageRecord, rates: dict[str, Rate]) -> tuple[str | None, int | None, list[int]]:
    """`(currency, cost_micros, rate_ids)`; `(None, None, [])` when it cannot be priced.

    A failed or usage-less call costs nothing we can name. What is counted is
    read from the pair (`price_form`), never from which counts happen to be
    filled in: images or requests in `units`, input tokens alone, or input and
    output tokens. A call with counts but a unit without a rate is unpriced as
    a whole: half a price is a wrong price.
    """

    if record.status not in (STATUS_OK, STATUS_EMPTY):
        return None, None, []
    form = price_form(record.provider, record.model)
    if form in (FORM_IMAGE, FORM_REQUESTS):
        rate = rates.get(UNIT_IMAGE if form == FORM_IMAGE else UNIT_REQUEST)
        # A row that counted nothing is left unpriced rather than free.
        if rate is None or record.units <= 0:
            return None, None, []
        return rate.currency, _micro_cost(record.units, rate), [rate.rate_id or 0]
    if form == FORM_INPUT_TOKENS:
        # Embeddings: the provider counts the tokens of the text and returns
        # no output, so no output rate stands between the row and its price.
        rate = rates.get(UNIT_INPUT)
        if rate is None or record.input_tokens is None:
            return None, None, []
        return rate.currency, _micro_cost(record.input_tokens, rate), [rate.rate_id or 0]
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
