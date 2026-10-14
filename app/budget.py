"""The monthly ceiling on what one owner's material may cost.

Decision 8 of `openspec/specs/product-decisions.md`: the administrator sets a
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

The check happens once per run, on the way in (`AINewsService.owner_billing`,
the core of `owner_generation` and of `discovery_billing`). A run that started
under the limit is never interrupted, so an owner can overspend by at most the
cost of one run -- the alternative is a half-written post, and a partial post
costs the same as a whole one. That limit is recorded in the deployment guide.
"""

from __future__ import annotations

import re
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

# How a limit and a rate are typed (`form-input-contracts-v1`). A limit is
# roubles to the kopeck; the ceiling is far above any real month of this
# service and far below where micro-roubles stop fitting SQLite's 64-bit
# INTEGER. The console repeats these numbers in `FIELD_LIMITS`.
MAX_MONTHLY_BUDGET_RUB = 10_000_000
BUDGET_FRACTION_DIGITS = 2
FX_MIN_USD_RUB = 1
FX_MAX_USD_RUB = 1000
FX_FRACTION_DIGITS = 4

# A *stored* rate is read more leniently than a typed one, so a value saved
# before the input rule keeps working -- but not past this: beyond it the
# multiplication in `to_rub` overflows `decimal`'s context, and a rate that
# large is not a rate anyway.
_FX_READ_MAX = Decimal(1_000_000)

# ASCII digits only: `\d` would take full-width and other Unicode digits.
_AMOUNT = re.compile(r"([0-9]+)(?:\.([0-9]+))?")
_GROUPING_SPACES = (" ", "\u00a0", "\u2009", "\u202f")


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
    """The stored USD -> RUB rate, or `None` when there is none to trust.

    Lenient on purpose: this reads what is already in the database, and the
    route once accepted anything `Decimal` could parse. A value like `1e2` keeps
    working; `Infinity`, `NaN` or `1e999999` is "no rate" rather than an
    exception on every budget read -- including the check on the way into a paid
    generation. `is_finite()` comes first because comparing NaN raises.
    """

    text = (value or "").strip()
    if not text:
        return None
    try:
        rate = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    if not rate.is_finite() or rate <= 0 or rate > _FX_READ_MAX:
        return None
    return rate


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
    fx = parse_fx(fx_value)
    spent, unconverted = to_rub(spend, fx)
    # A stored rate that does not read as one is shown as no rate at all: the
    # card must not quote a number the total was not measured with.
    return BudgetState(
        account_id=account_id,
        month=month,
        limit_micros=limit_micros_for(db, account_id),
        spent_micros=spent,
        unconverted=unconverted,
        unpriced_calls=unpriced,
        fx_usd_rub=(fx_value or None) if fx is not None else None,
        fx_updated_at=fx_updated_at if fx is not None else None,
    )


def ensure_budget(state: BudgetState) -> None:
    """Refuse the generation this state belongs to, if the month is spent.

    Called on the way into `owner_billing`, before the first paid call, so a
    refusal costs nothing and leaves no half-written material behind.
    """

    if not state.exhausted:
        return
    limit = format_micros(state.limit_micros)
    spent = format_micros(state.spent_micros)
    raise BudgetExhausted(
        f"budget exhausted: {spent} of {limit} RUB spent in {state.month}"
    )


def _typed_amount(value: str) -> str:
    """A sum as a person writes it, reduced to digits and at most one dot.

    Grouping spaces are dropped -- the plain one, and the no-break, thin and
    narrow no-break ones that a figure copied from a document or a Russian
    locale's formatter brings along -- as is one trailing rouble sign. One
    comma is the decimal separator a Russian keypad types. Nothing else is
    forgiven: what is left must match `_AMOUNT` exactly.
    """

    text = value.strip()
    for space in _GROUPING_SPACES:
        text = text.replace(space, "")
    return text.removesuffix("₽").replace(",", ".", 1)


def rub_micros_from_text(value: str) -> int:
    """A limit as a person types it (`"1 500,50"`, `"300.50"`) in micro-roubles.

    Refused, never rounded: more than two decimals is a mistake the person
    should see, not a sum quietly changed. Zeros at the end of the fraction
    are not decimals in that sense -- the budget answers with six of them
    (`format_micros`, `"1500.000000"`), and that must save back unchanged --
    so they are dropped before the count; `"300.505"` and `"300.5050001"` are
    still refused.

    `Decimal` alone would read an exponent, a sign, full-width digits and
    underscores as numbers, and raise `InvalidOperation` or `OverflowError` --
    a 500 -- on NaN and Infinity, so it is only reached once the text is plain
    ASCII digits within the ceiling.

    Every refusal is a `ValueError` starting with "monthly budget must", which
    the transport answers as `budget_invalid` (`app/api/errors.py`).
    """

    text = _typed_amount(value)
    if not text:
        raise ValueError("monthly budget must be a number of roubles")
    if text.startswith("-") and _AMOUNT.fullmatch(text[1:]):
        raise ValueError("monthly budget must not be negative")
    match = _AMOUNT.fullmatch(text)
    if match is None:
        raise ValueError("monthly budget must be a number of roubles, like 1500.50")
    if len((match.group(2) or "").rstrip("0")) > BUDGET_FRACTION_DIGITS:
        raise ValueError("monthly budget must have at most two decimal places")
    roubles = Decimal(text)
    if roubles > MAX_MONTHLY_BUDGET_RUB:
        raise ValueError(f"monthly budget must not exceed {MAX_MONTHLY_BUDGET_RUB} roubles")
    # Exact: at most 10 000 000 with two decimals, far inside Decimal's precision.
    return int(roubles * MICRO)


def fx_from_text(value: str) -> str:
    """The USD -> RUB rate as the administrator types it, as canonical text.

    Typed like money (`"92,5"` -> `"92.5"`), with the four decimals a central
    bank quotes and a range no real rouble has left. Zeros at the end of the
    fraction are not counted and not kept (`"92.500000"` -> `"92.5"`), so a
    rate saved before this rule saves back and one rate has one text.

    The refusal keeps the "monthly budget must" prefix: the rate exists only
    to measure a budget, and `budget_invalid` is the code the console already
    maps for this form.
    """

    text = _typed_amount(value)
    match = _AMOUNT.fullmatch(text)
    fraction = (match.group(2) or "").rstrip("0") if match is not None else ""
    if match is not None and len(fraction) <= FX_FRACTION_DIGITS:
        if FX_MIN_USD_RUB <= Decimal(text) <= FX_MAX_USD_RUB:
            whole = match.group(1).lstrip("0") or "0"
            return f"{whole}.{fraction}" if fraction else whole
    raise ValueError(
        f"monthly budget must be measured with a rate from {FX_MIN_USD_RUB} to {FX_MAX_USD_RUB} "
        "roubles per dollar, at most four decimals"
    )
