# Tasks: owner-budget-v1

## Волна 1 (`main`, поведение прежнее)

- [x] T1. `usage_tracking.py`: contextvar `_account`, `usage_account()`, `current_account()`, `stamp_scope`;
      `UsageRecord.account_id` (пока не сохраняется в базу). Роль 6.
      Проверка: `tests/test_usage_ledger.py` — случай «владелец расхода устанавливается внешним контекстом».

## Волна 4 (`platform`, после `owner-schema-v3` и `owner-editorial-settings-v1`)

- [ ] T2. `Database.insert_usage` сохраняет `account_id`; `usage_totals/usage_breakdown/usage_by_actor/series`
      + параметр `account_id`; `usage_reports.overview/summary/series` пробрасывают его. Роль 6.
      Проверка: `tests/test_usage_ledger.py` (фильтры), `test_api_shapes.py` (`USAGE_*` без изменения формы).
- [ ] T3. `app/budget.py`: `month_spend`, `to_rub`, `BudgetState`, `ensure_budget`, `BudgetExhausted`;
      вызов из `owner_generation`; тик — `budget_exhausted` для владельца. Роль 6.
      Проверка: `tests/test_owner_budget.py` — отказ без строки леджера и без вызова генератора (monkeypatch),
      лимит не исчерпан → генерация проходит, месяц по `local_day`, конвертация USD, `unconverted`.
- [ ] T4. Маршруты: `GET /api/moderation/budget` (`moderator_account_auth`, `?owner=` для администратора),
      `PUT /api/admin/accounts/{account_id}/budget`, `PUT /api/admin/budget/fx`; коды `budget_exhausted` 409,
      `budget_fx_required` 422; `serialize_account(include_admin_fields)` += `monthly_budget_rub`;
      `api/usage.py::_usage_actor_filter` → фильтр по `account_id` для модератора. Роль 5.
      Проверка: `test_auth_matrix.py` (`{account_auth, moderator_account_auth}` +1, `{account_auth, admin_auth}` +2),
      `test_api_error_codes.py`, `test_owner_isolation.py` (расходы).
- [ ] T5. Словарь кабинета `error.budget_exhausted`, `error.budget_fx_required`; карточка бюджета — `owner-console-v1`. Роль 9.
- [ ] T6. `deployment-guide.ru.md`: ограничение «перерасход в пределах одного прогона», курс администратора. Роль 4.
