# Tasks: owner-scheduler-v1

## Волна 1 (`main`, поведение прежнее)

- [x] T1. `run_scheduler_tick` = общие шаги + `_scheduled_owners()` + `_tick_for_owner(owner, now_local,
      scheduled_published=…)`; цикл по `[admin]`; `last_pipeline_error` → словарь по владельцу с property-шимом;
      `admin_account_id`. Роль 6.
      Проверка: `test_scheduler_tick.py`, `test_manual_saturday_post.py`, `test_scheduled_publication.py`,
      `test_manual_draft_generation.py` — без правок.

## Волна 4 (`platform`)

- [x] T2. `_scheduled_owners()` (администратор + активные модераторы с `daily_schedule_enabled`), цикл с
      `owner_generation`, одна генерация за проход, `daily_generation_deferred`, `owners` в результате только
      при участии модератора; `budget_exhausted` как результат владельца. Роль 6.
      Проверка: `tests/test_owner_scheduler.py` (сценарии а–ж §8.2 плана); `test_scheduler_tick.py` без правок.
- [ ] T3. Автовыдача модератора: `surfaces.schedule_many` по поверхностям владельца без решения →
      `daily_surfaces_scheduled` — **после** теста-ожидания T-S5 из `owner-surfaces-v1`. Роль 6.
- [ ] T4. `Serializers.load_pipeline_status(run_id, owner)`: строка владельца, `last_pipeline_errors[owner]`,
      стадия публикации модератора из `surfaces.describe_all`. Роль 5. Проверка: `test_api_shapes.py`, новый тест статуса.
- [ ] T5. `deployment-guide.ru.md`: ограничение «одна генерация за проход» с расчётом потолка. Роль 4.
