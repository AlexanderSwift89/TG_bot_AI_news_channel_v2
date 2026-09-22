# Design: owner-budget-v1

Решения — `docs/platform/adr/ADR-003-budget-rub-with-admin-fx.md`.

## Владелец расхода

`app/usage_tracking.py`: contextvar `_account`, менеджер `usage_account(account_id)`,
`current_account()`, `stamp_scope` пишет `UsageRecord.account_id`. Владелец устанавливается в
`owner_generation` (ADR-002) — так и ручной вызов администратора над материалом модератора, и
планировщик записывают расход на владельца материала, а `actor` продолжает говорить, кто нажал.
`Database.insert_usage` сохраняет колонку; `usage_totals/usage_breakdown/usage_by_actor/series`
получают параметр `account_id`; `usage_reports.overview/summary/series` пробрасывают его.

## `app/budget.py`

`month_spend(db, account_id, month) -> {currency: micros}` по `local_day` (та же граница месяца,
что в отчётах); `to_rub(spend, fx) -> (rub_micros, unconverted: {currency: micros})`;
`BudgetState(limit, spent, remaining, unconverted, unpriced_calls, fx)`; `ensure_budget(owner)`
поднимает `BudgetExhausted` (наследник `ValueError`), которую маршруты переводят в 409
`budget_exhausted`, а тик — в результат владельца. Администратор без лимита — проверка пропускается.

## Где проверка

В `owner_generation`, до `ingest_from_sources` (RSS/GNews бесплатны, но без бюджета бессмысленны)
и до любого вызова модели. Проверка одна на действие: прогон, начавшийся при остатке > 0,
доводится до конца — иначе `translation_required` выбросил бы оплаченный текст.

## Курс

`runtime_settings.budget_fx_usd_rub` с `updated_at`; ответ бюджета несёт возраст курса, кабинет
предупреждает при возрасте > 30 дней. Установка конечного лимита владельцу, у которого разрешён
долларовый провайдер, при пустом курсе → 422 `budget_fx_required`. Валюты без курса не обнуляются
молча — идут полем `unconverted`.
