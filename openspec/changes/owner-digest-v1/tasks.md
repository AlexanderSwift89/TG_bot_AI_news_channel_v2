# Tasks: owner-digest-v1

## Волна 1 (`main`, поведение прежнее)

- [x] T1. `material.digest_material_key(week_key)` (= `week_key` сегодня): обложки, события `digest:<key>`,
      адаптация и история обложек идут через него; `_digest_row` отдаёт `digest_id`. Роль 6.
      Проверка: тесты дайджеста без правок.

## Волна 3 (`platform`, после `owner-schema-v3`)

- [ ] T2. `_digest_inputs_locked(owner, week_key, dates)` и `_apply_digest_review`: администратор — прежний запрос;
      модератор — одобренные черновики окна, новейшая версия на день. Роль 6.
      Проверка: `tests/test_owner_digest.py` (три одобренных из пяти; `digest_no_posts`).
- [ ] T2a. Миграция v4: перестройка `weekly_summaries` по sqlite.org/lang_altertable.html §7 —
      `UNIQUE(owner_account_id, week_key)` вместо `week_key`, явный список колонок, копирование с
      сохранением `id`. **В одном коммите с T3**, иначе `ON CONFLICT(week_key)` перестаёт находить
      ограничение. Роль 5. Проверка: `tests/test_migration_v4.py` по образцу v3 + откат бэкапом в runbook.
- [ ] T3. `_store_digest_locked`: `owner_account_id`, `digest_id` по правилу, `ON CONFLICT(owner_account_id, week_key)`;
      `load_material('digest', key)` по `digest_id`; `IMAGE_OWNER_DIGEST`, `moderation_events`,
      `request_auto_adaptation` — `digest_id`. Роль 6. Проверка: две сборки одной недели; прежние ссылки
      администратора не меняются (`test_cover_binding.py`, `test_surface_publications.py`).
- [ ] T4. `api/digests.py`: действия через `(scope.viewing, week_key)`; ответ несёт `digest_id`; публичные маршруты —
      только дайджест администратора. Роль 5. Проверка: `test_owner_isolation.py`, `test_api_shapes.py` (`DIGEST` + `digest_id`).
- [ ] T5. Тест «одобрение поста модератора не пересобирает дайджест и не пишет леджер». Роль 12.
