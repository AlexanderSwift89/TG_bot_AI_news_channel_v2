"""The monthly ceiling on what one owner's material may cost.

Decision 9 of `openspec/specs/product-decisions.md`: the administrator sets a
monthly limit in roubles per account, and a moderator whose material has spent
it is refused *before* the next paid call rather than after it. The ledger
already knows what each account's material cost (`generation_usage.account_id`);
this module turns that into a number to compare with the limit, and the
comparison into a refusal.

Three things are deliberately simple.

The month is the desk's month: `generation_usage.local_day` is stamped in the
service timezone at insert time, so "September" here is the September the
moderator lived through, not a UTC window.

Money never goes through a float. Costs are micros of their currency, the
limit is micros of a rouble, and the conversion rate is a `Decimal` read from
one setting. A currency with no rate is *not* silently counted as zero: it is
reported separately (`BudgetState.unconverted`), so a console can say "this
much is not in the total" instead of showing a total that is wrong.

The check happens once per generation, on the way in
(`AINewsService.owner_generation`). A run that started under the limit is never
interrupted, so an owner can overspend by at most the cost of one run -- the
alternative is a half-written post, and a partial post costs the same as a
whole one. That limit is recorded in the deployment guide.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

from app.db import Database
from app.usage_pricing import MICRO, format_micros

# `runtime_settings` key holding the USD -> RUB rate the administrator enters.
# Process-wide, not per owner: it is a fact about money, not an editorial
# setting, and two owners must not be billed against different rates.
BUDGET_FX_SETTING_KEY = "budget_fx_usd_rub"

RUB = "RUB"
USD = "USD"


class BudgetExhausted(ValueError):
    """The owner's monthly limit is spent. A `ValueError`, so the transport
    turns it into `budget_exhausted` (409) the way it does every other refusal
    the service voices."""


@dataclass(frozen=True, slots=True)
class BudgetState:
    """What an owner has, what they have spent, and what is left of it.

    `limit_micros` is `None` when the account has no ceiling, which is the
    default and the administrator's normal state; `remaining_micros` is then
    `None` too rather than a large number that means "no limit".
    """

    account_id: str | None
    month: str
    limit_micros: int | None
    spent_micros: int
    unconverted: dict[str, int] = field(default_factory=dict)
    unpriced_calls: int = 0
    fx_usd_rub: str | None = None
    fx_updated_at: str | None = None

    @property
    def remaining_micros(self) -> int | None:
        if self.limit_micros is None:
            return None
        return max(self.limit_micros - self.spent_micros, 0)

    @property
    def exhausted(self) -> bool:
        return self.limit_micros is not None and self.spent_micros >= self.limit_micros

    def as_dict(self) -> dict[str, object]:
        """The card the console reads: money as fixed-point strings, never floats."""

        return {
            "month": self.month,
            "limit_rub": format_micros(self.limit_micros),
            "spent_rub": format_micros(self.spent_micros) or "0.000000",
            "remaining_rub": format_micros(self.remaining_micros),
            "exhausted": self.exhausted,
            # Currencies the total does not include, because no rate was stored
            # for them. Present so the console can say the total is partial.
            "unconverted": {
                currency: format_micros(value) for currency, value in sorted(self.unconverted.items())
            },
            "unpriced_calls": self.unpriced_calls,
            "fx": {"usd_rub": self.fx_usd_rub, "updated_at": self.fx_updated_at},
        }


def month_key(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


def month_bounds(month: str) -> tuple[str, str]:
    """The first and last local day of `YYYY-MM`, as the ledger stores them."""

    year, _, number = month.partition("-")
    first = date(int(year), int(number), 1)
    next_first = date(first.year + (first.month == 12), first.month % 12 + 1, 1)
    last = date.fromordinal(next_first.toordinal() - 1)
    return first.isoformat(), last.isoformat()


def month_spend(
    db: Database, account_id: str | None, month: str
) -> tuple[dict[str, int], int]:
    """What this account's material cost in `month`, per currency, and how many
    calls carry no price at all.

    The unpriced count is part of the answer rather than a detail: a month whose
    provider has no rate row would otherwise look free, and the console has to
    be able to say why the total is lower than the person expects.
    """

    from_day, to_day = month_bounds(month)
    rows = db.usage_totals(from_day, to_day, None, account_id)
    spend: dict[str, int] = {}
    for row in rows:
        currency = str(row["currency"] or "")
        if not currency:
            continue
        spend[currency] = spend.get(currency, 0) + int(row["cost_micros"] or 0)
    unpriced = db.usage_unpriced_count(from_day, to_day, account_id)
    return spend, unpriced


def parse_fx(value: str | None) -> Decimal | None:
    """The stored USD -> RUB rate, or `None` when there is none to trust."""

    text = (value or "").strip()
    if not text:
        return None
    try:
        rate = Decimal(text)
    except InvalidOperation:
        return None
    return rate if rate > 0 else None


def to_rub(spend: dict[str, int], fx: Decimal | None) -> tuple[int, dict[str, int]]:
    """Roubles of `spend`, and what could not be converted into them.

    Roubles pass through untouched, dollars are multiplied by the stored rate,
    and anything else -- or dollars with no rate -- comes back in the second
    value. Nothing is dropped and nothing is guessed.
    """

    total = int(spend.get(RUB, 0))
    unconverted: dict[str, int] = {}
    for currency, micros in spend.items():
        if currency == RUB:
            continue
        if currency == USD and fx is not None:
            total += int((Decimal(micros) * fx).to_integral_value())
            continue
        unconverted[currency] = int(micros)
    return total, unconverted


def limit_micros_for(db: Database, account_id: str | None) -> int | None:
    """The account's monthly ceiling in micro-roubles, `None` when it has none."""

    if not account_id:
        return None
    row = db.find_account(account_id)
    if row is None:
        return None
    keys = set(row.keys())
    if "monthly_budget_rub_micros" not in keys:
        return None
    value = row["monthly_budget_rub_micros"]
    return int(value) if value is not None else None


def budget_state(
    db: Database,
    account_id: str | None,
    today: date,
    *,
    fx_value: str | None = None,
    fx_updated_at: str | None = None,
) -> BudgetState:
    """This account's budget as it stands today."""

    month = month_key(today)
    spend, unpriced = month_spend(db, account_id, month)
    spent, unconverted = to_rub(spend, parse_fx(fx_value))
    return BudgetState(
        account_id=account_id,
        month=month,
        limit_micros=limit_micros_for(db, account_id),
        spent_micros=spent,
        unconverted=unconverted,
        unpriced_calls=unpriced,
        fx_usd_rub=(fx_value or None),
        fx_updated_at=fx_updated_at,
    )


def ensure_budget(state: BudgetState) -> None:
    """Refuse the generation this state belongs to, if the month is spent.

    Called on the way into `owner_generation`, before the first paid call, so a
    refusal costs nothing and leaves no half-written material behind.
    """

    if not state.exhausted:
        return
    limit = format_micros(state.limit_micros)
    spent = format_micros(state.spent_micros)
    raise BudgetExhausted(
        f"budget exhausted: {spent} of {limit} RUB spent in {state.month}"
    )


def rub_micros_from_text(value: str) -> int:
    """A limit as a person types it (`"300"`, `"300.50"`) in micro-roubles.

    Raises `ValueError` with a message the transport shows as it is, like every
    other rejection of a submitted field.
    """

    text = value.strip()
    if not text:
        raise ValueError("monthly budget must be a number of roubles")
    try:
        roubles = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError("monthly budget must be a number of roubles") from exc
    if roubles < 0:
        raise ValueError("monthly budget must not be negative")
    return int((roubles * MICRO).to_integral_value())
