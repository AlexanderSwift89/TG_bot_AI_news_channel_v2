"""The stand's cost journal: every paid call priced, and a hard stop at the owner's budget.

The owner allowed up to 500 rubles per measurement (2026-10-19). The guard
runs *before* a paid call with an estimate, the line is written *after* it
with the price of the tokens the provider reported -- the order the product
keeps for an owner's budget (`app/budget.py`). No budget means no paid calls.
A replayed answer is free and leaves no line.

Prices are the service's own built-in rates (`app/usage_pricing.py`); DeepSeek
is priced in dollars and converted at `usd_rub`, an assumption the report
states. One journal per lab machine; it holds no secrets and no texts.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.usage_pricing import BUILTIN_RATES, CURRENCY_USD, UNIT_INPUT, UNIT_OUTPUT, cost_for, select_rates
from app.usage_tracking import UsageRecord

DEFAULT_USD_RUB = 85.0
# What a call is assumed to cost before it is made: the characters it sends
# as tokens (Russian runs about three characters a token) and an answer of
# this many tokens -- a long article's revision, the dearest call of a post.
CHARS_PER_TOKEN = 3.0
PLANNED_OUTPUT_TOKENS = 2500


class BudgetStop(RuntimeError):
    """A paid call would cross the budget, or no budget is set."""


@dataclass(frozen=True)
class Price:
    rub: float
    priced: bool


def price_record(record: UsageRecord, *, usd_rub: float = DEFAULT_USD_RUB) -> Price:
    """Rubles of one ledger record by the built-in rates; unpriced when no rate fits."""

    rates = select_rates(BUILTIN_RATES, record.provider, record.model, record.created_at)
    currency, micros, _ids = cost_for(record, rates)
    if currency is None or micros is None:
        return Price(0.0, False)
    rub = micros / 1_000_000
    if currency == CURRENCY_USD:
        rub *= usd_rub
    return Price(round(rub, 6), True)


def planned_rub(provider: str, model: str, prompt_chars: int, *, usd_rub: float = DEFAULT_USD_RUB) -> float:
    """A generous estimate of one call before it is made; 0 when the model has no rate."""

    created_at = datetime.now(UTC).replace(tzinfo=None).isoformat()
    rates = select_rates(BUILTIN_RATES, provider, model, created_at)
    if UNIT_INPUT not in rates or UNIT_OUTPUT not in rates:
        return 0.0
    rub = 0.0
    for unit, tokens in ((UNIT_INPUT, prompt_chars / CHARS_PER_TOKEN), (UNIT_OUTPUT, PLANNED_OUTPUT_TOKENS)):
        rate = rates[unit]
        value = tokens * rate.price_micros / 1_000_000 / 1_000_000
        rub += value * (usd_rub if rate.currency == CURRENCY_USD else 1.0)
    return round(rub, 6)


class CostJournal:
    """JSON lines: `ts`, `run`, `variant`, `case`, `kind`, `provider`, `model`, tokens, `rub`."""

    def __init__(self, path: Path, *, budget_rub: float | None) -> None:
        if budget_rub is not None and budget_rub <= 0:
            raise ValueError(f"budget must be a positive number of rubles, got {budget_rub!r}")
        self.path = Path(path)
        self.budget_rub = budget_rub

    def rows(self) -> list[dict[str, object]]:
        if not self.path.is_file():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def spent_rub(self, run: str | None = None) -> float:
        return round(sum(float(row["rub"]) for row in self.rows() if run is None or row.get("run") == run), 6)

    def guard(self, planned: float, *, run: str, what: str = "paid call") -> None:
        """Refuse a paid call that would cross the budget of this run (or any, with no budget)."""

        if self.budget_rub is None:
            raise BudgetStop(f"{what}: no budget set; pass --budget-rub (the owner allowed up to 500 per measurement)")
        spent = self.spent_rub(run)
        if spent + max(planned, 0.0) > self.budget_rub:
            raise BudgetStop(
                f"{what}: budget stop -- spent {spent:.2f} RUB + planned {planned:.2f} RUB "
                f"> {self.budget_rub:.2f} RUB of run {run}"
            )

    def append(self, row: dict[str, object]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        entry = {"ts": datetime.now(UTC).isoformat(timespec="seconds"), **row}
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
