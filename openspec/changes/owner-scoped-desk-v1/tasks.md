# Tasks: owner-scoped-desk-v1

## Волна 1 (`main`, поведение прежнее)

- [x] T1. `app/api/owner_scope.py`: `OwnerScope`, `resolve_owner_scope`, `owner_scope_for(gate)` (имя без `_auth`);
      `service.admin_account_id`. Маршруты берут `scope` параметром в T3 — вместе с фильтрами, которые его читают,
      под матрицей изоляции. Роль 5. Проверка: `tests/test_owner_scope.py`; счётчики `test_auth_matrix.py` не изменились.
- [x] T2. `state_machine.allowed_publication_actions(..., site_allowed=True)` и `SITE_ACTIONS`; сериализаторы
      передают умолчание. Роль 5. Проверка: `tests/test_state_machine.py` (параметризация по `site_allowed`).

## Волна 3 (`platform`)

- [x] T3. Читатели по владельцу: `existing_daily/approved_daily(post_date, owner)`, `DESK_COLUMNS` += владелец
      и его логин (join), фильтр `owner_filter` в `dates/pending/publications`, охранники `own_draft` /
      `own_draft_signed` на всех 18 маршрутах с `{draft_id}` → 404 на чужое; сериализатор отдаёт `owner` и
      `site_allowed`. Роль 5. Проверка: `tests/test_owner_isolation.py` (четыре ожидания сняты),
      `test_api_shapes.py` (`DRAFT` += два ключа), `test_owner_writers.py`.
      **Не сделано:** `moderation_week_keys` и `job_progress` по владельцу — дайджест уезжает в `owner-digest-v1`
      (там же миграция v4), прогресс задач требует владельца в `JobProgress` — сделано в T7.
- [x] T4. Site-actions → `admin_auth` (посты: `publish/unpublish/hide/restore/schedule/unschedule`; дайджесты:
      `publish/unpublish/hide/restore`); отказ `site_not_allowed` в `SitePublisher._ensure_site_material`;
      `/ops/publish-approved` ищет одобренный черновик **администратора**; код в `api/errors.py`; словарь RU/EN.
      Счётчики матрицы 46 / 20 / 26 — в том же коммите, с причиной каждого перехода. Роль 5.
      Проверка: `test_auth_matrix.py`, `test_owner_isolation.py` (последнее ожидание снято),
      `test_scheduled_publication.py` (пять тестов подписываются администратором), `test_api_error_codes.py`.
      **Отказ дайджеста** (`DigestDesk`) — в `owner-digest-v1`: там появляется владелец у дайджеста.
- [x] T5. Самолечение I-2 — `_enforce_showcase_owner()` после усыновления (не в `_reconcile_persisted_data`:
      тот выполняется до создания администратора): публичный дайджест не-администратора → `unpublished`. Роль 6.
- [x] T6. `tests/test_owner_isolation.py` — инвентарь: пять классов (`public`, `account`, `platform`,
      `global`, `owned`), классификация всех 138 маршрутов, счётчики классов, «каждый owned-маршрут под
      ролевым гейтом»; плюс матрица владения как `xfail(strict)`-ожидания (очередь модератора, 404 на
      чужое, `?owner=` у администратора, site-actions только администратору, `site_allowed` в форме).
      Ожидания снимаются коммитами T3 и T4. Роль 12.
- [x] T7. Прогресс задач по владельцу (2026-10-10, найдено при планировании этапа 2 Discovery v2):
      `JobProgress.owner_account_id` берётся из счёта (`usage_account`, его открывает `owner_generation`),
      ключ реестра — `(owner, kind, entity_key)`; `/api/moderation/jobs/*` читают через `OwnerScope`
      (`scope_owners`), чужое задание — `404`. Проверка: `tests/test_owner_isolation.py` (три теста),
      `tests/test_job_progress.py` (два), `tests/test_lock_contention.py` без правок.
