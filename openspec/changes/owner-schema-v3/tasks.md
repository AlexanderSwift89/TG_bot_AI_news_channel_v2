# Tasks: owner-schema-v3

Предусловие: акт учения по восстановлению в `deployment-guide.ru.md` §11.1 (шаг 0.1 плана).

## Снимок формы v2 (волна 1, `main`)

- [x] T1. `tests/snapshots/schema_v2.sql` и `tests/test_schema_snapshot.py`: `SELECT type, name, tbl_name, sql
      FROM sqlite_schema ORDER BY name` свежей базы после `init_schema()` равен снимку. Роль 12.
      Проверка: новый тест зелёный; снимок используется фикстурой T3.

## Миграция (волна 2, `platform`)

- [x] T2. `app/db.py`: шесть колонок через `_ensure_column` (так свежая и мигрированная база получают
      один порядок колонок), таблица `account_settings`, индексы владельца и уникальный индекс по
      `digest_id`; `_ACCOUNT_UPDATABLE_COLUMNS` += `monthly_budget_rub_micros`. Роль 5.
      Перестройка `weekly_summaries` — в v4 вместе с писателями (`design.md`, «Почему в v3 нет перестройки»).
- [x] T3. `app/migrations.py`: `Migration(3, "owner dimension", _owner_dimension)` — только данные:
      backfill владельцев, `digest_id = week_key`, копия шести редакционных ключей в `account_settings`
      (оригиналы остаются). Роль 5.
      Проверка: `tests/test_migration_v3.py` — база из `schema_v2.sql` со строками во всех затронутых
      таблицах → `init_schema()` → `user_version == 3`, `integrity_check == 'ok'`, равенство прежних
      значений, владельцы = администратор, `digest_id == week_key`, шесть ключей скопированы и оригиналы
      на месте, идемпотентность, легаси-база без администратора, равенство формы с свежей базой,
      уникальность `digest_id`.
- [x] T4. `AINewsService._adopt_ownerless_material()` после `_bootstrap_moderator_account`: идемпотентные
      `UPDATE … WHERE … IS NULL` для четырёх колонок и `digest_id`, под `db.lock`. Роль 6.
- [x] T5. `tests/snapshots/schema_v3.sql`, гейт дрейфа переведён на него; `schema_v2.sql` остаётся
      фикстурой теста миграции. Роль 12.

## Прод (волна 6)

- [ ] T6. Репетиция на копии прод-базы на стенде дважды; акт счётчиков «до/после» по §6 плана
      (`docs/platform/plan-owner-model.md`). Роль 10.
- [ ] T7. `deployment-guide.ru.md`: раздел «Миграция v3» (порядок, счётчики, откат бэкапом), запись в §11.1. Роль 4.
