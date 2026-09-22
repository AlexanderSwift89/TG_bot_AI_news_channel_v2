# Design: owner-scheduler-v1

Решения — `docs/platform/adr/ADR-002-single-generator-owner-settings.md` (контекст владельца в тике).

## Разделение тика

Волна 1 без изменения поведения: `run_scheduler_tick` = общие шаги (SLA, напоминания, очистка
журнала, публикации сайта по расписанию) + `_tick_for_owner(owner, now_local, allow_generation)`
с прежними ветками (суббота, будни, воскресенье). Цикл — по `[admin]`; результат — словарь
администратора без новых ключей; `last_pipeline_error` становится словарём по владельцу с
property-шимом для прежних читателей.

## Алгоритм по владельцам

```
owners = [admin] + [m: role == 'moderator', status == 'active', daily_schedule_enabled]   # порядок created_at
generation_spent = False; per_owner = {}
for owner in owners:
    try:
        with owner_generation(owner, budget=(owner != admin)):
            outcome = _tick_for_owner(owner, now_local, allow_generation=not generation_spent)
    except BudgetExhausted as exc:
        outcome = {"action": "budget_exhausted"}; last_pipeline_errors[owner] = str(exc)
    generation_spent |= outcome.pop("generated", False)
    per_owner[owner] = outcome
result = {"date": ..., **per_owner[admin]}
if len(owners) > 1: result["owners"] = per_owner
```

`_tick_for_owner`: `publish_time`/`generation_time` владельца; календарь общий (`day_decision`).
Будни: окно закрыто → `waiting_draft_window`; черновик дня владельца есть → прежние ветки;
нет и `allow_generation` → `_create_daily_draft(date, owner)`; нет и генерация уже была →
`daily_generation_deferred`. Администратор после `publish_time` — публикация на сайт как сегодня;
модератор — `surfaces.schedule_many` для его поверхностей без решения → `daily_surfaces_scheduled`,
иначе `daily_<state>`. Воскресенье: дайджест владельца по паре `(owner, week_key)`.

## Потолок

Одна генерация за проход: K владельцев с одним `publish_time` получают черновики за
≈ K × (t_gen + 30 с); при t_gen ≈ 4 мин и десяти владельцах последний готов через ≈ 45 мин после
открытия окна, что покрывается `DRAFT_LEAD_TIME_HOURS = 3`. Число записывается в
`deployment-guide.ru.md` как ограничение.

## Статус выпуска по владельцу

`Serializers.load_pipeline_status(run_id, owner)`: новейший `post_drafts` владельца,
`last_pipeline_errors[owner]`; стадия `publish` для модератора — из `surfaces.describe_all` его
материала (сайт для него не существует).
