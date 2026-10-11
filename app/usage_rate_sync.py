"""Keeping the price list current: a daily check per provider, and the truth about it.

None of the providers publishes prices through an API. DeepSeek renders its
price table server-side, so it can be read and parsed; Yandex draws the price
pages of AI Studio and Search API in the browser and Sber's tariff pages are
unreachable from here, so for the others the only machine source is a JSON
feed the owner points the service at (`USAGE_PRICE_FEED_<PROVIDER>`, where
the settings have one) -- and, failing that, a person typing the price in.

Every check leaves a row in `usage_rate_checks`: what was tried, whether it
worked, what it found. The tab reads the latest row per provider and says
plainly "checked this morning", "check failed: <why>", or "no source -- enter
by hand", instead of showing a price and letting the reader assume it is
current. A fetched price that differs from the one in force becomes a new
`usage_rates` row effective from the moment of the check; the old row stays.

The feed format is deliberately small:

    {"rates": [{"model": "GigaChat-2-Max", "unit": "input", "window": "any",
                "currency": "RUB", "price": "1380", "effective_from": "2026-09-14"}]}

`price` is in the provider's currency, per 1 000 000 tokens, per one image or
per 1 000 requests -- the quantity the provider's own price list is printed in,
so 30.50 for Search API is 30.50 roubles for a thousand searches. The unit and
the window must be ones the pair is sold in (`app/usage_pricing.py`).
"""

from __future__ import annotations

import json
import logging
import re
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from html.parser import HTMLParser
from typing import TYPE_CHECKING, Any

from app.http_client import get_bytes, short_error
from app.time_utils import utc_now_naive
from app.usage_pricing import (
    CURRENCY_RUB,
    CURRENCY_USD,
    MICRO,
    UNIT_IMAGE,
    UNIT_INPUT,
    UNIT_INPUT_CACHED,
    UNIT_OUTPUT,
    UNIT_REQUEST,
    WINDOW_ANY,
    WINDOW_DAY,
    WINDOW_NIGHT,
    WINDOW_OFFPEAK,
    WINDOW_PEAK,
    Rate,
    units_for,
    windows_for,
)

if TYPE_CHECKING:
    from app.config import Settings
    from app.db import Database

logger = logging.getLogger(__name__)

# `yandexsearch` is Search API (searches and Wordstat), `yandexai` the AI Studio
# models Discovery v2 calls (embeddings, Alice AI LLM Flash); covers stay `yandexart`.
PROVIDERS: tuple[str, ...] = ("deepseek", "gigachat", "yandexart", "yandexsearch", "yandexai")
UNITS: tuple[str, ...] = (UNIT_INPUT, UNIT_INPUT_CACHED, UNIT_OUTPUT, UNIT_IMAGE, UNIT_REQUEST)
WINDOWS: tuple[str, ...] = (WINDOW_ANY, WINDOW_PEAK, WINDOW_OFFPEAK, WINDOW_DAY, WINDOW_NIGHT)
CURRENCIES: tuple[str, ...] = (CURRENCY_USD, CURRENCY_RUB)

SOURCE_BUILTIN = "builtin"
SOURCE_MANUAL = "manual"
SOURCE_FEED = "feed"
SOURCE_PAGE = "page"

CHECK_OK = "ok"
CHECK_FAILED = "failed"
CHECK_UNSUPPORTED = "unsupported"

FRESH = "fresh"
STALE = "stale"
FAILED = "failed"
MANUAL = "manual"

SYNC_SETTING_KEY = "usage_rates_synced_at"

# The page lists `deepseek-flash`; this service pins `deepseek-v4-flash`, which
# the `/models` endpoint still serves at the flash price.
DEEPSEEK_MODEL_ALIASES: dict[str, tuple[str, ...]] = {
    "deepseek-flash": ("deepseek-flash", "deepseek-v4-flash"),
}

MODEL_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_PRICE_LIMIT_MICROS = 1_000_000 * MICRO  # 1 000 000 currency units: nothing costs more


@dataclass(frozen=True, slots=True)
class RateCheck:
    provider: str
    status: str
    detail: str
    source: str
    rates_found: int = 0
    rates_added: int = 0
    checked_at: str = ""


def _micros(text: str) -> int:
    cleaned = str(text).strip().replace(" ", "").replace(" ", "").replace(",", ".")
    cleaned = cleaned.lstrip("$₽").rstrip("$₽")
    value = Decimal(cleaned)
    # Infinity would reach `int()` below and raise OverflowError -- a 500 on
    # the manual form -- and NaN raises on the comparison (form-input-contracts-v1).
    if not value.is_finite():
        raise ValueError("price must be a finite number")
    if value < 0:
        raise ValueError("price must not be negative")
    micros = int((value * MICRO).to_integral_value())
    # Six decimals stay, because a price per million tokens can be below a
    # kopeck; a non-zero price that rounds to no micro-unit would be stored as free.
    if value > 0 and micros == 0:
        raise ValueError("price is below one millionth of a unit")
    if micros > _PRICE_LIMIT_MICROS:
        raise ValueError("price is implausibly large")
    return micros


# --- DeepSeek: the documented price table ---------------------------------------


class _TableText(HTMLParser):
    """Rows of cell texts for every `<table>` on the page; tags are noise here."""

    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag == "table":
            self.tables.append([])
        elif tag == "tr" and self.tables:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
        elif tag == "br" and self._cell is not None:
            self._cell.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None and self.tables:
            self.tables[-1].append(self._row)
            self._row = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)


_SUP_NOTE = re.compile(r"\(\d+\)$")


def parse_deepseek_pricing(html: str, *, effective_from: str) -> list[Rate]:
    """Rates from api-docs.deepseek.com/quick_start/pricing.

    The table has a `MODEL` row naming the columns and, under `PRICING`, three
    unit rows each split into `OFF-PEAK` / `PEAK`. Anything that does not look
    exactly like that is a parse failure, not a guess: a changed page must
    surface as "check failed", never as a silently wrong price.
    """

    parser = _TableText()
    parser.feed(html)
    for table in parser.tables:
        models: list[str] = []
        for row in table:
            if row and row[0].upper() == "MODEL":
                models = [_SUP_NOTE.sub("", cell).strip() for cell in row[1:] if cell.strip()]
                break
        if not models:
            continue
        rates: list[Rate] = []
        unit: str | None = None
        for row in table:
            cells = [cell for cell in row if cell]
            if not cells:
                continue
            label = " ".join(cells).upper()
            if "INPUT TOKENS" in label and "CACHE HIT" in label:
                unit = UNIT_INPUT_CACHED
            elif "INPUT TOKENS" in label and "CACHE MISS" in label:
                unit = UNIT_INPUT
            elif "OUTPUT TOKENS" in label:
                unit = UNIT_OUTPUT
            elif not any(cell.upper() in ("OFF-PEAK", "PEAK") for cell in cells):
                continue
            window_cell = next((cell for cell in cells if cell.upper() in ("OFF-PEAK", "PEAK")), None)
            if unit is None or window_cell is None:
                continue
            window = WINDOW_PEAK if window_cell.upper() == "PEAK" else WINDOW_OFFPEAK
            prices = [cell for cell in cells if cell.startswith("$")]
            if len(prices) != len(models):
                raise ValueError(f"expected {len(models)} prices in a {unit} row, found {len(prices)}")
            for page_model, price in zip(models, prices):
                for model in DEEPSEEK_MODEL_ALIASES.get(page_model, (page_model,)):
                    rates.append(Rate(
                        "deepseek", model, unit, CURRENCY_USD, _micros(price), effective_from,
                        window, "api-docs.deepseek.com, per 1M tokens",
                    ))
        if rates:
            expected = 3 * 2 * len(models)
            if len({(r.model, r.unit, r.window) for r in rates}) < expected:
                raise ValueError("the price table is missing rows")
            return rates
    raise ValueError("no price table found on the page")


# --- JSON feeds --------------------------------------------------------------------


def parse_rate_feed(payload: dict[str, Any], provider: str, *, effective_from: str) -> list[Rate]:
    """Rates from the owner's feed; every field is checked, nothing is inferred."""

    entries = payload.get("rates")
    if not isinstance(entries, list) or not entries:
        raise ValueError("feed has no `rates` list")
    rates: list[Rate] = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("a feed entry is not an object")
        rates.append(validate_rate_fields(
            provider=provider,
            model=entry.get("model"),
            unit=entry.get("unit"),
            window=entry.get("window") or WINDOW_ANY,
            currency=entry.get("currency"),
            price=entry.get("price"),
            effective_from=entry.get("effective_from") or effective_from,
            note="owner's price feed",
        ))
    return rates


def validate_rate_fields(
    *,
    provider: object,
    model: object,
    unit: object,
    window: object,
    currency: object,
    price: object,
    effective_from: object,
    note: str = "",
) -> Rate:
    """One rate from untrusted fields (a feed or a form); raises ValueError with a readable reason."""

    provider_text = str(provider or "").strip()
    if provider_text not in PROVIDERS:
        raise ValueError(f"provider must be one of {', '.join(PROVIDERS)}")
    model_text = str(model or "").strip()
    if model_text != "*" and not MODEL_PATTERN.match(model_text):
        raise ValueError("model must be an id of up to 128 letters, digits, dots, dashes or `*`")
    unit_text = str(unit or "").strip()
    if unit_text not in UNITS:
        raise ValueError(f"unit must be one of {', '.join(UNITS)}")
    window_text = str(window or WINDOW_ANY).strip() or WINDOW_ANY
    if window_text not in WINDOWS:
        raise ValueError(f"window must be one of {', '.join(WINDOWS)}")
    # A unit or a window the pair is not sold in makes a row no call ever
    # reads: the search a person meant to price would stay unpriced, silently.
    sold_in = units_for(provider_text, model_text)
    if unit_text not in sold_in:
        raise ValueError(f"unit for {provider_text} {model_text} must be one of {', '.join(sold_in)}")
    billed_in = windows_for(provider_text, model_text)
    if window_text not in billed_in:
        if WINDOW_ANY not in billed_in:
            # Search API's web search: a day price and a night price, none for
            # the whole day. The reason names the pair and its windows, and the
            # console reads it by its own code (`app/api/errors.py`).
            raise ValueError(
                f"window for {provider_text} {model_text} must be one of {', '.join(billed_in)}: "
                "the pair is sold by window and has no price round the clock"
            )
        raise ValueError(f"window for {provider_text} must be one of {', '.join(billed_in)}")
    currency_text = str(currency or "").strip().upper()
    if currency_text not in CURRENCIES:
        raise ValueError(f"currency must be one of {', '.join(CURRENCIES)}")
    try:
        micros = _micros(str(price))
    # ArithmeticError covers InvalidOperation and the Overflow of an absurd
    # exponent such as 1e999999.
    except (ArithmeticError, ValueError, TypeError) as exc:
        raise ValueError(
            "price must be a non-negative number per 1M tokens, per image or per 1000 requests"
        ) from exc
    stamp = str(effective_from or "").strip()
    try:
        moment = datetime.fromisoformat(stamp)
    except ValueError as exc:
        raise ValueError("effective_from must be an ISO date or date-time") from exc
    if moment.tzinfo is not None:
        moment = moment.replace(tzinfo=None)
    if moment < datetime(2024, 1, 1) or moment > utc_now_naive() + timedelta(days=1):
        raise ValueError("effective_from must be between 2024-01-01 and tomorrow")
    return Rate(
        provider_text, model_text, unit_text, currency_text, micros,
        moment.isoformat(timespec="seconds"), window_text, note[:200],
    )


# --- The check ------------------------------------------------------------------------


def _feed_url(settings: "Settings", provider: str) -> str:
    return str(getattr(settings, f"usage_price_feed_{provider}", "") or "").strip()


def fetch_rates(settings: "Settings", provider: str, *, effective_from: str) -> tuple[list[Rate], str]:
    """`(rates, source)`; raises on failure, returns `([], "")` when nothing is configured."""

    feed = _feed_url(settings, provider)
    if feed:
        raw = get_bytes(feed, timeout=settings.usage_price_fetch_timeout_seconds)
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("feed is not a JSON object")
        return parse_rate_feed(payload, provider, effective_from=effective_from), SOURCE_FEED
    if provider == "deepseek" and settings.usage_price_source_deepseek:
        raw = get_bytes(settings.usage_price_source_deepseek, timeout=settings.usage_price_fetch_timeout_seconds)
        return parse_deepseek_pricing(raw.decode("utf-8", errors="replace"), effective_from=effective_from), SOURCE_PAGE
    return [], ""


def reconcile(db: "Database", provider: str, fetched: list[Rate], *, source: str, now: str) -> int:
    """Add the fetched rates that differ from the row in force. Returns how many.

    Compared per (model, unit, window) against the latest row not after `now`;
    an identical price is a confirmation and adds nothing, so a daily check on
    an unchanged page leaves the list exactly as it was.
    """

    known = db.list_usage_rates(provider)
    added = 0
    for rate in fetched:
        same = [
            r for r in known
            if r.model == rate.model and r.unit == rate.unit and r.window == rate.window
            and r.effective_from <= now
        ]
        latest = max(same, key=lambda r: r.effective_from) if same else None
        if latest is not None and latest.currency == rate.currency and latest.price_micros == rate.price_micros:
            continue
        db.insert_usage_rate(rate, source=source, created_by="scheduler")
        added += 1
    return added


def check_provider(
    db: "Database",
    settings: "Settings",
    provider: str,
    *,
    now: datetime | None = None,
    lock=None,
) -> RateCheck:
    """Fetch, compare, record. The network call happens outside `lock`, the writes inside it.

    The scheduler thread holds `db.lock` for a whole tick; a 20-second fetch
    inside it would stall every request in the console, so the check is driven
    from the loop next to the surface dispatch, with the same discipline.
    """

    moment = now or utc_now_naive()
    stamp = moment.isoformat(timespec="seconds")
    guard = lock if lock is not None else nullcontext()
    try:
        fetched, source = fetch_rates(settings, provider, effective_from=stamp)
    except Exception as exc:  # noqa: BLE001 - every failure becomes a row the tab can show
        detail = short_error(exc) if not isinstance(exc, ValueError) else str(exc)
        check = RateCheck(provider, CHECK_FAILED, detail[:300], _source_name(settings, provider), checked_at=stamp)
        with guard:
            db.insert_rate_check(check)
        logger.warning("price check failed: provider=%s detail=%s", provider, detail[:120])
        return check
    with guard:
        if not source:
            check = RateCheck(
                provider, CHECK_UNSUPPORTED, "no machine-readable price source; enter rates by hand", "",
                checked_at=stamp,
            )
            db.insert_rate_check(check)
            return check
        added = reconcile(db, provider, fetched, source=source, now=stamp)
        check = RateCheck(provider, CHECK_OK, "", source, rates_found=len(fetched), rates_added=added, checked_at=stamp)
        db.insert_rate_check(check)
        return check


def _source_name(settings: "Settings", provider: str) -> str:
    if _feed_url(settings, provider):
        return SOURCE_FEED
    if provider == "deepseek" and settings.usage_price_source_deepseek:
        return SOURCE_PAGE
    return ""


def check_all(
    db: "Database", settings: "Settings", *, now: datetime | None = None, lock=None, actor: str = "scheduler"
) -> list[RateCheck]:
    moment = now or utc_now_naive()
    checks = [check_provider(db, settings, provider, now=moment, lock=lock) for provider in PROVIDERS]
    with (lock if lock is not None else nullcontext()):
        db.write_runtime_setting(SYNC_SETTING_KEY, moment.isoformat(timespec="seconds"), updated_by=actor)
    return checks


def check_if_due(
    db: "Database", settings: "Settings", *, now: datetime | None = None, lock=None
) -> list[RateCheck] | None:
    """Run the daily check when the last one is older than the configured interval."""

    moment = now or utc_now_naive()
    with (lock if lock is not None else nullcontext()):
        last = db.read_runtime_setting(SYNC_SETTING_KEY)
    if last:
        try:
            if moment - datetime.fromisoformat(last) < timedelta(hours=settings.usage_rates_sync_hours):
                return None
        except (TypeError, ValueError):
            pass
    return check_all(db, settings, now=moment, lock=lock)


# --- Freshness, as the tab reports it -----------------------------------------------


def freshness(db: "Database", settings: "Settings", *, now: datetime | None = None) -> list[dict[str, object]]:
    """Per provider: is the price list something to trust today?

    `fresh` -- a source confirmed the prices within the stale window;
    `failed` -- the last check did not work (the detail says why), the prices
    shown are the last known; `stale` -- a source exists but has not confirmed
    anything recently; `manual` -- no source at all, the prices are whatever a
    person last entered. The last manual entry is reported alongside, since for
    `manual` that date is the freshness.
    """

    moment = now or utc_now_naive()
    latest = {row["provider"]: row for row in db.latest_rate_checks()}
    last_ok = {row["provider"]: row for row in db.latest_rate_checks(status=CHECK_OK)}
    manual = {row["provider"]: row for row in db.latest_manual_rates()}
    result: list[dict[str, object]] = []
    for provider in PROVIDERS:
        check = latest.get(provider)
        ok = last_ok.get(provider)
        entry: dict[str, object] = {
            "provider": provider,
            "source": _source_name(settings, provider),
            "last_checked_at": check["checked_at"] if check else None,
            "last_ok_at": ok["checked_at"] if ok else None,
            "detail": (check["detail"] if check else "") or "",
            "manual_at": manual[provider]["created_at"] if provider in manual else None,
            "manual_by": manual[provider]["created_by"] if provider in manual else None,
        }
        if not entry["source"]:
            entry["status"] = MANUAL
        elif check is not None and check["status"] == CHECK_FAILED:
            entry["status"] = FAILED
        elif ok is not None and moment - datetime.fromisoformat(ok["checked_at"]) <= timedelta(hours=settings.usage_rates_stale_hours):
            entry["status"] = FRESH
        else:
            entry["status"] = STALE
        result.append(entry)
    return result
