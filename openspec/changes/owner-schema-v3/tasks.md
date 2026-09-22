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

- [x] T6a. `deploy/db_counters.py` — счётчики базы и их сверка одной командой (`--compare`); кладётся на ВМ
      тем же workflow, что и остальные `deploy/*`. Роли 10, 12.
      Проверка: `tests/test_db_counters.py` — сверка на мигрированной базе, обнаружение потери, коды возврата.
- [x] T6b. Репетиция на копии прод-базы дважды, акт счётчиков «до/после» — проведена 2026-09-22,
      акт в §11.2 руководства (бэкап `service-20260922T194038Z-rehearsal.sqlite3`, образ `drill-cab5809`,
      оба прогона — код `0`). Роль 10 — владелец.
- [x] T7. `deployment-guide.ru.md` §11.2: порядок миграции, команды счётчиков, окно, откат; v3 аддитивна,
      откат образом. Роль 4.
