# Tasks: owner-digest-v1

## Волна 1 (`main`, поведение прежнее)

- [ ] T1. `digest_id` как вычисляемый алиас `week_key`: `_digest_row` возвращает `digest_id`, внутренние
      вызовы (`load_material`, события, обложки, адаптация) идут через `row["digest_id"]`. Роль 6.
      Проверка: тесты дайджеста без правок.

## Волна 3 (`platform`, после `owner-schema-v3`)

- [ ] T2. `_digest_inputs_locked(owner, week_key, dates)` и `_apply_digest_review`: администратор — прежний запрос;
      модератор — одобренные черновики окна, новейшая версия на день. Роль 6.
      Проверка: `tests/test_owner_digest.py` (три одобренных из пяти; `digest_no_posts`).
- [ ] T3. `_store_digest_locked`: `owner_account_id`, `digest_id` по правилу, `ON CONFLICT(owner_account_id, week_key)`;
      `load_material('digest', key)` по `digest_id`; `IMAGE_OWNER_DIGEST`, `moderation_events`,
      `request_auto_adaptation` — `digest_id`. Роль 6. Проверка: две сборки одной недели; прежние ссылки
      администратора не меняются (`test_cover_binding.py`, `test_surface_publications.py`).
- [ ] T4. `api/digests.py`: действия через `(scope.viewing, week_key)`; ответ несёт `digest_id`; публичные маршруты —
      только дайджест администратора. Роль 5. Проверка: `test_owner_isolation.py`, `test_api_shapes.py` (`DIGEST` + `digest_id`).
- [ ] T5. Тест «одобрение поста модератора не пересобирает дайджест и не пишет леджер». Роль 12.
