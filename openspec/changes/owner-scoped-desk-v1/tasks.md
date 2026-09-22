# Tasks: owner-scoped-desk-v1

## Волна 1 (`main`, поведение прежнее)

- [x] T1. `app/api/owner_scope.py`: `OwnerScope`, `resolve_owner_scope`, `owner_scope_for(gate)` (имя без `_auth`);
      `service.admin_account_id`. Маршруты берут `scope` параметром в T3 — вместе с фильтрами, которые его читают,
      под матрицей изоляции. Роль 5. Проверка: `tests/test_owner_scope.py`; счётчики `test_auth_matrix.py` не изменились.
- [x] T2. `state_machine.allowed_publication_actions(..., site_allowed=True)` и `SITE_ACTIONS`; сериализаторы
      передают умолчание. Роль 5. Проверка: `tests/test_state_machine.py` (параметризация по `site_allowed`).

## Волна 3 (`platform`)

- [ ] T3. Читатели по владельцу: `DraftStore.existing_daily/approved_daily(post_date, owner)`, `DESK_COLUMNS`
      += `d.owner_account_id`, фильтры в `dates/pending/publications`, 404 в `events/prompts/images/jobs`,
      `moderation_week_keys(service, owner)`, `job_progress` со владельцем; сериализаторы `owner`, `site_allowed`,
      `digest_id`. Роль 5. Проверка: `tests/test_owner_isolation.py` (матрица §8.1 плана), `test_api_shapes.py`
      (аддитивные ключи), `test_desk_date_grouping.py`.
- [ ] T4. Site-actions → `admin_auth` (посты: `publish/unpublish/hide/restore/schedule/unschedule`; дайджесты:
      `publish/unpublish/hide/restore`); отказ `site_not_allowed` в `SitePublisher` и `DigestDesk`; код в
      `api/errors.py`; словарь `error.site_not_allowed` RU/EN. Роль 5. Проверка: `test_auth_matrix.py`
      (`{moderator_auth}` 50→46, `{account_auth, moderator_account_auth}` 26→20, `{account_auth, admin_auth}` 16→26
      в том же коммите), `test_moderation_api_auth.py`, `test_publication_archive.py`, `test_api_error_codes.py`.
- [ ] T5. Самолечение I-2 в `_reconcile_persisted_data`: публичные дайджесты не-администратора → `unpublished`.
      Роль 6. Проверка: тест на фикстуре с чужим публичным дайджестом.
- [x] T6. `tests/test_owner_isolation.py` — инвентарь: пять классов (`public`, `account`, `platform`,
      `global`, `owned`), классификация всех 138 маршрутов, счётчики классов, «каждый owned-маршрут под
      ролевым гейтом»; плюс матрица владения как `xfail(strict)`-ожидания (очередь модератора, 404 на
      чужое, `?owner=` у администратора, site-actions только администратору, `site_allowed` в форме).
      Ожидания снимаются коммитами T3 и T4. Роль 12.
