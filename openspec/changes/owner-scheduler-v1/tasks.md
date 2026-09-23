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
- [x] T3. Автовыдача модератора: `surfaces.schedule_many` по поверхностям владельца без решения →
      `daily_surfaces_scheduled` — **после** теста-ожидания T-S5 из `owner-surfaces-v1`. Роль 6.
- [x] T4a. `Serializers.load_pipeline_status(run_id, owner)`: новейший черновик владельца, его
      `last_pipeline_errors[owner]`, его время публикации; маршруты `/api/pipeline/status/*` через
      `MODERATOR_SCOPE`. Роль 5. Проверка: `test_owner_isolation.py` (строка контроля выпуска).
- [x] T4b. Стадия публикации модератора — из `surfaces.describe_all` его поверхностей. Выходит вместе с
      `owner-surfaces-v1`: до него `describe_all` не знает владельца, и стадия показала бы каналы
      администратора. Роль 5.
- [x] T5. `deployment-guide.ru.md`: ограничение «одна генерация за проход» с расчётом потолка. Роль 4.
