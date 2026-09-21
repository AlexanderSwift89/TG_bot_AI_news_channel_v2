# Tasks: owner-schema-v3

Предусловие: акт учения по восстановлению в `deployment-guide.ru.md` §11.1 (шаг 0.1 плана).

## Снимок формы v2 (волна 1, `main`)

- [x] T1. `tests/snapshots/schema_v2.sql` и `tests/test_schema_snapshot.py`: `SELECT type, name, tbl_name, sql
      FROM sqlite_schema ORDER BY name` свежей базы после `init_schema()` равен снимку. Роль 12.
      Проверка: новый тест зелёный; снимок используется фикстурой T3.

## Миграция (волна 2, `platform`)

- [ ] T2. `app/db.py`: DDL новой формы для свежей базы (`post_drafts`, `weekly_summaries` с `owner_account_id`,
      `digest_id`, `UNIQUE(owner_account_id, week_key)`; `surface_accounts`, `generation_usage`,
      `moderator_accounts`, `account_settings`); `_ensure_column` для четырёх аддитивных колонок;
      `_ACCOUNT_UPDATABLE_COLUMNS` += `monthly_budget_rub_micros`; индексы владельца. Роль 5.
- [ ] T3. `app/migrations.py`: `Migration(3, "owner dimension", _owner_dimension_v3)` по `design.md`
      (транзакция, владелец по умолчанию, копия ключей, backfill, перестройка `weekly_summaries` по
      проверке формы, индексы). Роль 5.
      Проверка: `tests/test_migration_v3.py` — база из `schema_v2.sql` со строками во всех таблицах →
      `init_schema()` → `user_version == 3`, `integrity_check == 'ok'`, равенство прежних колонок,
      владельцы = администратор, `digest_id == week_key`, `account_settings` = 6 строк, индексы;
      уникальность по паре; идемпотентность; легаси-база без администратора.
- [ ] T4. `AINewsService._adopt_ownerless_material()` после `_bootstrap_moderator_account`: идемпотентный
      `UPDATE … WHERE owner_account_id IS NULL` для `post_drafts`, `weekly_summaries`, `surface_accounts`
      и `account_id IS NULL` для `generation_usage`, под `db.lock`. Роль 6.
      Проверка: тест из T3 (легаси-база) и старт на фикстурах `test_cover_binding.py:205-261`.
- [ ] T5. `tests/snapshots/schema_v3.sql` и обновление гейта дрейфа. Роль 12.

## Прод (волна 6)

- [ ] T6. Репетиция на копии прод-базы на стенде дважды; акт счётчиков «до/после» по §6 плана
      (`docs/platform/plan-owner-model.md`). Роль 10.
- [ ] T7. `deployment-guide.ru.md`: раздел «Миграция v3» (порядок, счётчики, откат бэкапом), запись в §11.1. Роль 4.
