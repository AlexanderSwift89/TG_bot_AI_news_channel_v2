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
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta

from app.calendar_logic import week_key_for_date
from app.db import Database
from app.usage_pricing import Rate, format_micros
from app.usage_tracking import STATUS_EMPTY, STATUS_FAILED, STATUS_NO_USAGE, STATUS_OK

GRANULARITIES: tuple[str, ...] = ("day", "week", "month", "year")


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


def _period_totals(db: Database, period: Period, actor: str | None) -> dict[str, object]:
    rows = db.usage_totals(period.from_day, period.to_day, actor)
    return {
        "totals": _money(rows),
        "calls": sum(int(row["calls"]) for row in rows),
    }


def overview(db: Database, today: date, actor: str | None) -> dict[str, object]:
    """The four tiles: the current day, week, month and year."""

    return {
        "tracking_since": db.usage_tracking_since(),
        "periods": {
            granularity: {**period_for(granularity, today).as_dict(), **_period_totals(db, period_for(granularity, today), actor)}
            for granularity in GRANULARITIES
        },
    }


def _timeline_buckets(period: Period, today: date) -> list[Period]:
    """The sub-periods a period is broken down into: days of a week or a month,
    months of a year. A day has no breakdown. Buckets that start after today
    are left out -- the future is not a row of zeros.

    Only whole calendar buckets are produced, so the sum of the rows is the
    period's own total: the first thing an owner checks against the tiles.
    """

    first = date.fromisoformat(period.from_day)
    last = date.fromisoformat(period.to_day)
    buckets: list[Period] = []
    if period.granularity in ("week", "month"):
        day = first
        while day <= last and day <= today:
            buckets.append(period_for("day", day))
            day += timedelta(days=1)
    elif period.granularity == "year":
        month_start = first
        while month_start <= last and month_start <= today:
            buckets.append(period_for("month", month_start))
            month_start = (month_start.replace(day=28) + timedelta(days=4)).replace(day=1)
    return buckets


def timeline(db: Database, period: Period, *, actor: str | None, today: date) -> list[dict[str, object]]:
    """Spend per day (inside a week or a month) or per month (inside a year)."""

    buckets = _timeline_buckets(period, today)
    # Buckets that closed before the first ledger row are not history, they are
    # the time before the feature existed: a fresh install's year starts at the
    # month tracking began, not at January.
    since = db.usage_tracking_since()
    if since:
        buckets = [bucket for bucket in buckets if bucket.to_day >= since]
    if not buckets:
        return []
    rows = db.usage_by_day(period.from_day, period.to_day, actor)
    per_day: dict[str, list] = {}
    for row in rows:
        per_day.setdefault(str(row["local_day"]), []).append(row)
    result: list[dict[str, object]] = []
    for bucket in buckets:
        micros: dict[str, int] = {}
        calls = 0
        unpriced = 0
        day = date.fromisoformat(bucket.from_day)
        end = date.fromisoformat(bucket.to_day)
        while day <= end:
            for row in per_day.get(day.isoformat(), []):
                calls += int(row["calls"])
                unpriced += int(row["unpriced"] or 0)
                if row["currency"]:
                    micros[row["currency"]] = micros.get(row["currency"], 0) + int(row["cost_micros"] or 0)
            day += timedelta(days=1)
        result.append({
            **bucket.as_dict(),
            "totals": {c: format_micros(v) or "0.000000" for c, v in sorted(micros.items())},
            "calls": calls,
            "unpriced": unpriced,
        })
    return result


def _actor_label(actor: str) -> str:
    """`admin:alexa` -> `alexa`; the role is not what a person is called."""

    if ":" in actor:
        role, login = actor.split(":", 1)
        if role in {"admin", "moderator", "guest"} and login:
            return login
    return actor


def summary(
    db: Database,
    period: Period,
    *,
    actor: str | None,
    today: date,
    include_actors: bool,
) -> dict[str, object]:
    rows = db.usage_breakdown(period.from_day, period.to_day, actor)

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
        target["images"] += int(row["images"] or 0)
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

    result: dict[str, object] = {
        "period": {**period.as_dict(), "is_current": period == period_for(period.granularity, today)},
        "tracking_since": db.usage_tracking_since(),
        "totals": {c: format_micros(v) or "0.000000" for c, v in sorted(totals.items())},
        "calls": calls,
        "by_category": [finish(entry) for _, entry in sorted(by_category.items())],
        "by_model": [finish(entry) for _, entry in sorted(by_model.items())],
        "by_period": timeline(db, period, actor=actor, today=today),
    }
    if include_actors:
        actors: dict[str, dict[str, object]] = {}
        for row in db.usage_by_actor(period.from_day, period.to_day):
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
