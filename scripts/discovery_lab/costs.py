"""The cost journal: every paid call of the stage, and the 80 % budget stop.

Brief §4 rule 3: each paid call is a line (provider, model, units, rubles, role,
experiment); at 80 % of the stage budget (decision Р-Д5) paid calls stop and
role 1 decides. The guard runs *before* a call with its estimate, the line is
written *after* it with the actual amount -- the same order the product keeps
for an owner's budget (`app/budget.py`, `owner_generation`).

No budget set means no paid calls: Р-Д5 is not decided yet, and a lab that
spends while the limit is unknown is the failure this module exists to stop.
One journal per lab machine; it holds no secrets and no texts.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from scripts.discovery_lab.contract import COST_FIELDS, append_jsonl, iso_utc, read_jsonl, validate_cost_row
from scripts.discovery_lab.errors import BudgetStop, ContractError

STOP_SHARE = 0.8
SUMMARY_KEYS: tuple[str, ...] = ("role", "experiment", "provider", "model", "unit", "day")


@dataclass(frozen=True)
class BudgetStatus:
    spent_rub: float
    budget_rub: float | None
    stop_share: float = STOP_SHARE

    @property
    def stop_at_rub(self) -> float | None:
        return None if self.budget_rub is None else self.budget_rub * self.stop_share

    @property
    def share(self) -> float | None:
        if not self.budget_rub:
            return None
        return self.spent_rub / self.budget_rub

    @property
    def stopped(self) -> bool:
        return self.budget_rub is None or self.spent_rub >= (self.stop_at_rub or 0.0)


def normalize_cost_row(row: Mapping[str, Any], *, now: datetime | None = None) -> dict[str, Any]:
    """A journal line in contract order; `ts` defaults to now, `note` to ""."""
    values = dict(row)
    values.setdefault("ts", iso_utc(now or datetime.now(UTC)))
    values.setdefault("note", "")
    if "role" in values and not isinstance(values["role"], str):
        values["role"] = str(values["role"])
    return {name: values.get(name) for name in COST_FIELDS}


class CostJournal:
    def __init__(self, path: Path, *, budget_rub: float | None = None, stop_share: float = STOP_SHARE) -> None:
        if budget_rub is not None and (not math.isfinite(budget_rub) or budget_rub <= 0):
            raise ContractError("budget", [f"expected a positive number of rubles, got {budget_rub!r}"])
        self.path = Path(path)
        self.budget_rub = budget_rub
        self.stop_share = stop_share

    def rows(self) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        rows = read_jsonl(self.path)
        problems = [f"line {number}: {problem}" for number, row in enumerate(rows, start=1) for problem in validate_cost_row(row)]
        if problems:
            raise ContractError(str(self.path), problems)
        return rows

    def spent_rub(self) -> float:
        return round(sum(float(row["rub"]) for row in self.rows()), 6)

    def status(self) -> BudgetStatus:
        return BudgetStatus(self.spent_rub(), self.budget_rub, self.stop_share)

    def guard(self, planned_rub: float, *, what: str = "paid call") -> None:
        """Refuse a paid call that would cross the stop line (or any, with no budget)."""
        if self.budget_rub is None:
            raise BudgetStop(
                f"{what}: no lab budget is set (decision Р-Д5); paid calls are refused. "
                "Set DISCOVERY_LAB_BUDGET_RUB in .env.lab or pass --budget-rub once the owner decides"
            )
        spent = self.spent_rub()
        stop_at = self.budget_rub * self.stop_share
        if spent + max(planned_rub, 0.0) > stop_at:
            raise BudgetStop(
                f"{what}: lab budget stop -- spent {spent:.2f} RUB + planned {planned_rub:.2f} RUB "
                f"> {self.stop_share:.0%} of {self.budget_rub:.2f} RUB; decision of role 1 required (brief §4 rule 3)"
            )

    def append(self, row: Mapping[str, Any]) -> dict[str, Any]:
        entry = normalize_cost_row(row)
        problems = validate_cost_row(entry)
        if problems:
            raise ContractError("cost entry", problems)
        append_jsonl(self.path, entry)
        return entry

    def append_many(self, rows: Iterable[Mapping[str, Any]], **common: Any) -> list[dict[str, Any]]:
        return [self.append({**common, **row}) for row in rows]


def summarize(rows: Sequence[Mapping[str, Any]], by: Sequence[str]) -> list[dict[str, Any]]:
    """Totals per group: rubles, journal lines, quantity per unit."""
    unknown = [key for key in by if key not in SUMMARY_KEYS]
    if unknown:
        raise ContractError("summary", [f"cannot group by {', '.join(unknown)}; choose from {', '.join(SUMMARY_KEYS)}"])
    groups: dict[tuple[str, ...], dict[str, Any]] = {}
    quantities: dict[tuple[str, ...], dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for row in rows:
        key = tuple(str(row["ts"])[:10] if name == "day" else str(row[name]) for name in by)
        group = groups.setdefault(key, {**dict(zip(by, key, strict=True)), "rub": 0.0, "lines": 0})
        group["rub"] += float(row["rub"])
        group["lines"] += 1
        quantities[key][str(row["unit"])] += float(row["quantity"])
    result = []
    for key in sorted(groups):
        group = groups[key]
        group["rub"] = round(group["rub"], 2)
        group["quantity"] = {unit: round(value, 3) for unit, value in sorted(quantities[key].items())}
        result.append(group)
    return result


def render_summary(rows: Sequence[Mapping[str, Any]], by: Sequence[str], status: BudgetStatus) -> str:
    lines = []
    if status.budget_rub is None:
        lines.append(f"Spent: {status.spent_rub:.2f} RUB; budget: not set (decision Р-Д5) -- paid calls are refused.")
    else:
        lines.append(
            f"Spent: {status.spent_rub:.2f} RUB of {status.budget_rub:.2f} RUB ({(status.share or 0):.1%}); "
            f"stop at {status.stop_share:.0%} = {status.stop_at_rub:.2f} RUB" + (" -- STOPPED" if status.stopped else "")
        )
    lines.append("")
    header = [*by, "RUB", "lines", "quantity"]
    lines.append("| " + " | ".join(header) + " |")
    lines.append("|" + "---|" * len(header))
    summary = summarize(rows, by)
    for group in summary:
        quantity = ", ".join(f"{unit} {value:g}" for unit, value in group["quantity"].items())
        cells = [str(group[name]) for name in by] + [f"{group['rub']:.2f}", str(group["lines"]), quantity]
        lines.append("| " + " | ".join(cells) + " |")
    if not summary:
        lines.append("| " + " | ".join(["-"] * len(header)) + " |")
    return "\n".join(lines) + "\n"
