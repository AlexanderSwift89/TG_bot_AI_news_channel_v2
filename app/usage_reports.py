"""Calendar periods and the spend figures the console shows for them.

Periods are the service's own calendar, not the browser's and not UTC: a
request at 23:30 Moscow time on 30 June is June's, even though DeepSeek will
bill it on 1 July. Weeks are Monday-Sunday and keyed by the Sunday, like the
digest's `week_key`, so "this week" is the same seven days everywhere in the
console (the digest's own content window is Monday-Saturday; the Sunday it is
built on belongs to the same week here).

Sums are integer micro-units per currency and never cross currencies: DeepSeek
bills in dollars, GigaChat and Alice AI ART in roubles, and adding them by any
exchange rate would be a number nobody is invoiced for.

The summary the tab is built from covers one half-open range of moments. A
calendar period (a tile or an arrow) resolves to such a range in the service
timezone; the reader can also name the range directly with the chart's from /
to fields. Either way the chart, the per-bucket rows and the breakdowns by kind,
model and initiator are computed from the same range, so they always agree.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.calendar_logic import week_key_for_date
from app.db import Database
from app.usage_pricing import (
    FORM_IMAGE,
    FORM_INPUT_TOKENS,
    FORM_REQUESTS,
    UNIT_IMAGE,
    UNIT_INPUT,
    UNIT_OUTPUT,
    UNIT_REQUEST,
    Rate,
    billing_window,
    format_micros,
    price_form,
    select_rates,
)
from app.usage_tracking import STATUS_EMPTY, STATUS_FAILED, STATUS_NO_USAGE, STATUS_OK

GRANULARITIES: tuple[str, ...] = ("day", "week", "month", "year")

# The spend of the search by the topic's description, one line a step it pays
# for, in the order the tab shows them (Discovery v2, step DS-4.3; `02-product.md`
# COST-04): the deferred requests of the Search API, the synchronous ones,
# Wordstat, the vectors, the grades of the ranking (L3) with the pairs of its
# grey zone, and the brief of a topic with its votes and its plan of queries.
# Its kinds of call are its own (`app/usage_tracking.py`, `app/discovery/*`).
DISCOVERY_LINES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("search", ("search_submit",)),
    ("search_sync", ("search_sync",)),
    ("wordstat", ("wordstat",)),
    ("embedding", ("embedding",)),
    ("grades", ("candidate_grades", "story_pairs")),
    ("topic", ("topic_brief", "policy_check", "query_plan")),
)


@dataclass(frozen=True, slots=True)
class Period:
    granularity: str
    key: str
    from_day: str
    to_day: str

    def as_dict(self) -> dict[str, str]:
        return {
            "granularity": self.granularity,
            "key": self.key,
            "from": self.from_day,
            "to": self.to_day,
        }


def period_for(granularity: str, anchor: date) -> Period:
    if granularity == "day":
        return Period("day", anchor.isoformat(), anchor.isoformat(), anchor.isoformat())
    if granularity == "week":
        sunday = week_key_for_date(anchor)
        monday = sunday - timedelta(days=6)
        return Period("week", sunday.isoformat(), monday.isoformat(), sunday.isoformat())
    if granularity == "month":
        last = calendar.monthrange(anchor.year, anchor.month)[1]
        return Period(
            "month",
            f"{anchor.year:04d}-{anchor.month:02d}",
            anchor.replace(day=1).isoformat(),
            anchor.replace(day=last).isoformat(),
        )
    if granularity == "year":
        return Period(
            "year",
            f"{anchor.year:04d}",
            date(anchor.year, 1, 1).isoformat(),
            date(anchor.year, 12, 31).isoformat(),
        )
    raise ValueError(f"unknown granularity {granularity!r}")


def _money(rows, key: str = "currency") -> dict[str, str]:
    """`{currency: "1.234567"}` from grouped rows; a currency with nothing in it is absent."""

    totals: dict[str, int] = {}
    for row in rows:
        currency = row[key]
        if not currency:
            continue
        totals[currency] = totals.get(currency, 0) + int(row["cost_micros"] or 0)
    return {currency: format_micros(value) or "0.000000" for currency, value in sorted(totals.items())}


def _period_totals(
    db: Database, period: Period, actor: str | None, account_id: str | None = None
) -> dict[str, object]:
    rows = db.usage_totals(period.from_day, period.to_day, actor, account_id)
    return {
        "totals": _money(rows),
        "calls": sum(int(row["calls"]) for row in rows),
    }


def overview(
    db: Database, today: date, actor: str | None, account_id: str | None = None
) -> dict[str, object]:
    """The four tiles: the current day, week, month and year.

    `actor` narrows to who pressed the button, `account_id` to whose material
    was generated. A moderator reads their own material's bill, which includes
    what the scheduler spent on their day.
    """

    return {
        "tracking_since": db.usage_tracking_since(),
        "periods": {
            granularity: {
                **period_for(granularity, today).as_dict(),
                **_period_totals(db, period_for(granularity, today), actor, account_id),
            }
            for granularity in GRANULARITIES
        },
    }


SERIES_BUCKETS: tuple[str, ...] = ("hour", "day", "month", "year")
# The chart is drawn in the browser; more points than this is a table, not a chart.
SERIES_MAX_POINTS = 1000


def _bucket_start(moment: datetime, bucket: str) -> datetime:
    if bucket == "hour":
        return moment.replace(minute=0, second=0, microsecond=0)
    if bucket == "day":
        return moment.replace(hour=0, minute=0, second=0, microsecond=0)
    if bucket == "month":
        return moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if bucket == "year":
        return moment.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
    raise ValueError(f"unknown bucket {bucket!r}")


def _bucket_next(start: datetime, bucket: str) -> datetime:
    if bucket == "hour":
        return start + timedelta(hours=1)
    if bucket == "day":
        return start + timedelta(days=1)
    if bucket == "month":
        return (start.replace(day=28) + timedelta(days=4)).replace(day=1)
    return start.replace(year=start.year + 1)


def _bucket_key(start: datetime, bucket: str) -> str:
    if bucket == "hour":
        return start.strftime("%Y-%m-%dT%H:00")
    if bucket == "day":
        return start.strftime("%Y-%m-%d")
    if bucket == "month":
        return start.strftime("%Y-%m")
    return start.strftime("%Y")


def series_points(from_utc: datetime, to_utc: datetime, bucket: str, timezone: str) -> int:
    """How many buckets a range would produce -- checked before any query runs."""

    tz = ZoneInfo(timezone)
    start = _bucket_start(from_utc.replace(tzinfo=UTC).astimezone(tz), bucket)
    end = to_utc.replace(tzinfo=UTC).astimezone(tz)
    count = 0
    while start < end:
        count += 1
        start = _bucket_next(start, bucket)
        if count > SERIES_MAX_POINTS:
            break
    return count


def series(
    db: Database,
    from_utc: datetime,
    to_utc: datetime,
    bucket: str,
    *,
    actor: str | None,
    timezone: str,
    account_id: str | None = None,
) -> dict[str, object]:
    """Spend over time for the chart: contiguous buckets in the service timezone.

    The range is given in naive UTC (the schema's timestamp convention) and
    the buckets are local wall-clock hours, days, months or years, so a bar
    for "Monday" is the Moscow Monday. Empty buckets are present with zero
    calls: a gap in the timeline is information, not a missing point.
    """

    if bucket not in SERIES_BUCKETS:
        raise ValueError(f"unknown bucket {bucket!r}")
    tz = ZoneInfo(timezone)
    local_from = from_utc.replace(tzinfo=UTC).astimezone(tz)
    local_to = to_utc.replace(tzinfo=UTC).astimezone(tz)
    starts: list[datetime] = []
    cursor = _bucket_start(local_from, bucket)
    while cursor < local_to:
        starts.append(cursor)
        cursor = _bucket_next(cursor, bucket)
    index = {_bucket_key(start, bucket): i for i, start in enumerate(starts)}
    micros: list[dict[str, int]] = [{} for _ in starts]
    calls = [0 for _ in starts]
    unpriced = [0 for _ in starts]
    for row in db.usage_moments(from_utc.isoformat(), to_utc.isoformat(), actor, account_id):
        try:
            moment = datetime.fromisoformat(str(row["created_at"])).replace(tzinfo=UTC).astimezone(tz)
        except ValueError:
            continue
        position = index.get(_bucket_key(_bucket_start(moment, bucket), bucket))
        if position is None:
            continue
        calls[position] += 1
        if row["currency"]:
            micros[position][row["currency"]] = micros[position].get(row["currency"], 0) + int(row["cost_micros"] or 0)
        elif row["cost_micros"] is None:
            unpriced[position] += 1
    points = []
    for i, start in enumerate(starts):
        points.append({
            "key": _bucket_key(start, bucket),
            "from": start.replace(tzinfo=None).isoformat(timespec="minutes"),
            "to": _bucket_next(start, bucket).replace(tzinfo=None).isoformat(timespec="minutes"),
            "totals": {c: format_micros(v) or "0.000000" for c, v in sorted(micros[i].items())},
            "calls": calls[i],
            "unpriced": unpriced[i],
        })
    return {
        "bucket": bucket,
        "timezone": timezone,
        "from": local_from.replace(tzinfo=None).isoformat(timespec="minutes"),
        "to": local_to.replace(tzinfo=None).isoformat(timespec="minutes"),
        "points": points,
    }


# The breakdown a calendar period gets when the reader does not pick one:
# a day by the hour, a week and a month by the day, a year by the month.
DEFAULT_BUCKET: dict[str, str] = {"day": "hour", "week": "day", "month": "day", "year": "month"}
GRANULARITY_RANGE = "range"


@dataclass(frozen=True, slots=True)
class Range:
    """A half-open range of naive-UTC moments and how the console names it."""

    granularity: str
    key: str
    from_utc: datetime
    to_utc: datetime
    bucket: str
    is_current: bool

    def as_dict(self, timezone: str) -> dict[str, object]:
        tz = ZoneInfo(timezone)
        local_from = self.from_utc.replace(tzinfo=UTC).astimezone(tz)
        local_to = self.to_utc.replace(tzinfo=UTC).astimezone(tz)
        # The range is half-open, so the last day inside it ends one minute
        # before `to`; midnight belongs to the next day.
        last_inside = (local_to - timedelta(minutes=1)).date()
        return {
            "granularity": self.granularity,
            "key": self.key,
            "from": local_from.date().isoformat(),
            "to": last_inside.isoformat(),
            "from_at": local_from.replace(tzinfo=None).isoformat(timespec="minutes"),
            "to_at": local_to.replace(tzinfo=None).isoformat(timespec="minutes"),
            "bucket": self.bucket,
            "timezone": timezone,
            "is_current": self.is_current,
        }


def _local_midnight_utc(day: date, timezone: str) -> datetime:
    return datetime.combine(day, datetime.min.time(), ZoneInfo(timezone)).astimezone(UTC).replace(tzinfo=None)


def range_for_period(
    period: Period,
    *,
    bucket: str | None,
    timezone: str,
    now_utc: datetime,
    today: date,
    since: str | None,
) -> Range:
    """The calendar period as a range of moments.

    The current period ends now, not at its calendar end: the future is not a
    row of zeros. A period that began before the first ledger row starts with
    that row's day: a fresh install's year starts at the month tracking began,
    not at January, so the chart does not open with a run of empty months.
    """

    from_utc = _local_midnight_utc(date.fromisoformat(period.from_day), timezone)
    to_utc = _local_midnight_utc(date.fromisoformat(period.to_day) + timedelta(days=1), timezone)
    is_current = period == period_for(period.granularity, today)
    if to_utc > now_utc:
        to_utc = now_utc + timedelta(minutes=1)
    if since:
        since_utc = _local_midnight_utc(date.fromisoformat(since), timezone)
        if from_utc < since_utc < to_utc:
            from_utc = since_utc
    return Range(
        period.granularity, period.key, from_utc, to_utc,
        bucket or DEFAULT_BUCKET[period.granularity], is_current,
    )


def range_between(from_utc: datetime, to_utc: datetime, *, bucket: str, timezone: str, now_utc: datetime) -> Range:
    """A range the reader named with the from / to fields."""

    tz = ZoneInfo(timezone)
    key = "/".join(
        moment.replace(tzinfo=UTC).astimezone(tz).strftime("%Y-%m-%dT%H:%M") for moment in (from_utc, to_utc)
    )
    return Range(GRANULARITY_RANGE, key, from_utc, to_utc, bucket, to_utc >= now_utc)


def _actor_label(actor: str) -> str:
    """`admin:alexa` -> `alexa`; the role is not what a person is called."""

    if ":" in actor:
        role, login = actor.split(":", 1)
        if role in {"admin", "moderator", "guest"} and login:
            return login
    return actor


# Why a successful call has no cost, as the tab explains it on the badge.
REASON_NO_RATE = "no_rate"          # no price row for the model (or the provider's `*`) and unit at all
REASON_RATE_LATER = "rate_later"    # price rows exist, but every one starts after the call
REASON_WINDOW = "window"            # rows exist for the other billing window only
REASON_NO_TOKENS = "no_tokens"      # the provider's `usage` carried no token counts
REASON_CURRENCY = "currency_mix"    # the units are priced in different currencies


def _local_minutes(stamp: str, timezone: str) -> str:
    """A naive-UTC stamp as the desk's wall clock, `YYYY-MM-DDTHH:MM`, like the chart's points."""

    try:
        moment = datetime.fromisoformat(stamp)
    except ValueError:
        return stamp
    return moment.replace(tzinfo=UTC).astimezone(ZoneInfo(timezone)).replace(tzinfo=None).isoformat(timespec="minutes")


def unpriced_reasons(
    db: Database,
    spend_range: Range,
    *,
    actor: str | None,
    timezone: str,
    account_id: str | None = None,
) -> list[dict[str, object]]:
    """What is missing from the price list for every unpriced call in the range.

    Grouped by provider, model, kind of call and reason, with the units that
    have no price, the billing window that lacked one, how many calls and
    when. `rate_from` names the earliest price row that came too late, so the
    reader knows which date a new row must start from. Moments are the desk's
    wall clock, so the tab can compare them with its buckets as strings.
    """

    rows = db.usage_unpriced(
        spend_range.from_utc.isoformat(), spend_range.to_utc.isoformat(), actor, account_id
    )
    if not rows:
        return []
    rates_by_provider: dict[str, list[Rate]] = {}
    groups: dict[tuple, dict[str, object]] = {}
    for row in rows:
        provider, model = str(row["provider"]), str(row["model"])
        created = str(row["created_at"])
        if provider not in rates_by_provider:
            rates_by_provider[provider] = db.list_usage_rates(provider)
        rates = rates_by_provider[provider]
        in_force = select_rates(rates, provider, model, created)
        reason = ""
        rate_from = ""
        # What is missing follows what the pair is priced in (`price_form`),
        # as `cost_for` does: a search row lacks a price per request, not per image.
        form = price_form(provider, model)
        if form in (FORM_IMAGE, FORM_REQUESTS):
            if int(row["units"] or 0) > 0:
                needed = [UNIT_IMAGE if form == FORM_IMAGE else UNIT_REQUEST]
            else:
                needed, reason = [], REASON_NO_TOKENS
        elif row["input_tokens"] is None and (form == FORM_INPUT_TOKENS or row["output_tokens"] is None):
            needed, reason = [], REASON_NO_TOKENS
        elif form == FORM_INPUT_TOKENS:
            needed = [UNIT_INPUT]
        else:
            # Cached input never blocks a price: a provider without a cache
            # price is not charging for those tokens.
            needed = [UNIT_INPUT, UNIT_OUTPUT]
        missing = [unit for unit in needed if unit not in in_force]
        window = billing_window(provider, created)
        if not reason:
            if not missing:
                reason = REASON_CURRENCY
            else:
                candidates = [r for r in rates if r.model in (model, "*") and r.unit in missing]
                if not candidates:
                    reason = REASON_NO_RATE
                elif all(r.effective_from > created for r in candidates):
                    reason = REASON_RATE_LATER
                    rate_from = min(r.effective_from for r in candidates)
                else:
                    reason = REASON_WINDOW
        key = (provider, model, str(row["category"]), reason, tuple(missing), window if reason == REASON_WINDOW else "")
        group = groups.get(key)
        if group is None:
            group = groups[key] = {
                "provider": provider,
                "model": model,
                "category": str(row["category"]),
                "reason": reason,
                "units": list(missing),
                "window": window if reason == REASON_WINDOW else "",
                "calls": 0,
                "first_at": created,
                "last_at": created,
                "rate_from": rate_from,
            }
        group["calls"] = int(group["calls"]) + 1
        group["first_at"] = min(str(group["first_at"]), created)
        group["last_at"] = max(str(group["last_at"]), created)
        if rate_from and (not group["rate_from"] or rate_from < str(group["rate_from"])):
            group["rate_from"] = rate_from
    result = []
    for key in sorted(groups):
        group = groups[key]
        for field in ("first_at", "last_at", "rate_from"):
            if group[field]:
                group[field] = _local_minutes(str(group[field]), timezone)
        result.append(group)
    return result


def summary(
    db: Database,
    spend_range: Range,
    *,
    actor: str | None,
    timezone: str,
    include_actors: bool,
    account_id: str | None = None,
) -> dict[str, object]:
    """Everything the tab shows for one range: totals, the chart's buckets and the breakdowns."""

    from_at = spend_range.from_utc.isoformat()
    to_at = spend_range.to_utc.isoformat()
    rows = db.usage_breakdown(from_at, to_at, actor, account_id)

    calls = {"total": 0, STATUS_OK: 0, STATUS_EMPTY: 0, STATUS_NO_USAGE: 0, STATUS_FAILED: 0, "unpriced": 0}
    by_category: dict[str, dict[str, object]] = {}
    by_model: dict[tuple[str, str], dict[str, object]] = {}
    totals: dict[str, int] = {}

    def bucket(store: dict, key, seed: dict) -> dict:
        if key not in store:
            store[key] = {
                **seed,
                "_micros": {},
                "calls": 0,
                "input_tokens": 0,
                "input_cached_tokens": 0,
                "output_tokens": 0,
                "images": 0,
                "requests": 0,
                STATUS_NO_USAGE: 0,
                STATUS_FAILED: 0,
                "unpriced": 0,
            }
        return store[key]

    def add(target: dict, row) -> None:
        target["calls"] += int(row["calls"])
        target["input_tokens"] += int(row["input_tokens"] or 0)
        target["input_cached_tokens"] += int(row["input_cached_tokens"] or 0)
        target["output_tokens"] += int(row["output_tokens"] or 0)
        # `units` counts covers for one pair and searches for another; the
        # rows come grouped by provider and model, so each group says which.
        form = price_form(str(row["provider"]), str(row["model"]))
        if form == FORM_IMAGE:
            target["images"] += int(row["units"] or 0)
        elif form == FORM_REQUESTS:
            target["requests"] += int(row["units"] or 0)
        target["unpriced"] += int(row["unpriced"] or 0)
        if row["status"] == STATUS_NO_USAGE:
            target[STATUS_NO_USAGE] += int(row["calls"])
        if row["status"] == STATUS_FAILED:
            target[STATUS_FAILED] += int(row["calls"])
        if row["currency"]:
            micros = target["_micros"]
            micros[row["currency"]] = micros.get(row["currency"], 0) + int(row["cost_micros"] or 0)

    for row in rows:
        n = int(row["calls"])
        calls["total"] += n
        status = str(row["status"])
        if status in calls:
            calls[status] += n
        calls["unpriced"] += int(row["unpriced"] or 0)
        if row["currency"]:
            totals[row["currency"]] = totals.get(row["currency"], 0) + int(row["cost_micros"] or 0)
        add(bucket(by_category, row["category"], {"category": row["category"]}), row)
        add(
            bucket(
                by_model,
                (row["provider"], row["model"]),
                {"provider": row["provider"], "model": row["model"]},
            ),
            row,
        )

    def finish(entry: dict) -> dict:
        micros = entry.pop("_micros")
        entry["totals"] = {c: format_micros(v) or "0.000000" for c, v in sorted(micros.items())}
        return entry

    # The search by the topic's description, a line a step (step DS-4.3): the
    # same sums as the breakdowns above, of the same range and the same bill.
    line_of = {kind: line for line, kinds in DISCOVERY_LINES for kind in kinds}
    by_discovery: dict[str, dict[str, object]] = {}
    for row in db.usage_by_kind(from_at, to_at, tuple(line_of), actor, account_id):
        line = line_of[str(row["kind"])]
        add(bucket(by_discovery, line, {"line": line}), row)
    order = [line for line, _kinds in DISCOVERY_LINES]

    points = series(
        db,
        spend_range.from_utc,
        spend_range.to_utc,
        spend_range.bucket,
        actor=actor,
        timezone=timezone,
        account_id=account_id,
    )["points"]
    result: dict[str, object] = {
        "period": spend_range.as_dict(timezone),
        "tracking_since": db.usage_tracking_since(),
        "totals": {c: format_micros(v) or "0.000000" for c, v in sorted(totals.items())},
        "calls": calls,
        "by_category": [finish(entry) for _, entry in sorted(by_category.items())],
        "by_model": [finish(entry) for _, entry in sorted(by_model.items())],
        "by_discovery": [finish(by_discovery[line]) for line in order if line in by_discovery],
        "by_period": points,
        "unpriced_reasons": unpriced_reasons(
            db, spend_range, actor=actor, timezone=timezone, account_id=account_id
        ),
    }
    if include_actors:
        actors: dict[str, dict[str, object]] = {}
        for row in db.usage_by_actor(from_at, to_at, account_id):
            entry = actors.setdefault(
                row["actor"],
                {"actor": row["actor"], "label": _actor_label(row["actor"]), "_micros": {}, "calls": 0},
            )
            entry["calls"] += int(row["calls"])
            if row["currency"]:
                micros = entry["_micros"]
                micros[row["currency"]] = micros.get(row["currency"], 0) + int(row["cost_micros"] or 0)
        result["by_actor"] = [finish(entry) for entry in actors.values()]
    return result


def model_choices(
    db: Database, rates: list[Rate], configured: dict[str, str]
) -> dict[str, list[str]]:
    """Per provider, the model ids a price can sensibly be entered for.

    The configured model first -- it is the one being billed right now -- then
    every id the ledger has seen and every id the price list already names.
    The provider's `*` is not a model and is offered by the form on its own.
    """

    choices: dict[str, list[str]] = {}
    seen: dict[str, set[str]] = {}

    def add(provider: str, model: str) -> None:
        if not model or model == "*":
            return
        if model not in seen.setdefault(provider, set()):
            seen[provider].add(model)
            choices.setdefault(provider, []).append(model)

    for provider, model in configured.items():
        add(provider, model)
    for provider, model in db.usage_models():
        add(provider, model)
    for rate in rates:
        add(rate.provider, rate.model)
    return {provider: choices[provider] for provider in sorted(choices)}


def rates_payload(rates: list[Rate]) -> list[dict[str, object]]:
    return [
        {
            "provider": rate.provider,
            "model": rate.model,
            "unit": rate.unit,
            "window": rate.window,
            "currency": rate.currency,
            "price": format_micros(rate.price_micros),
            "effective_from": rate.effective_from,
            "note": rate.note,
        }
        for rate in rates
    ]
