# Design: owner-schema-v3

Решения — `docs/platform/adr/ADR-001-owner-is-account.md`; здесь только механика.

## Порядок внутри `init_schema`

`CREATE TABLE IF NOT EXISTS` описывает новую форму для свежей БД; `_ensure_column` добавляет
аддитивные колонки в существующую; затем `apply_pending` выполняет шаг v3 под `db.lock`
(`app/db.py:621-626`). `apply_pending` коммитит после каждого шага, поэтому v3 открывает
собственную транзакцию `BEGIN IMMEDIATE` и делает `ROLLBACK` при любой ошибке; `executescript`
не используется — он коммитит перед выполнением.

## Перестройка `weekly_summaries`

По процедуре sqlite.org/lang_altertable.html §7: новая таблица `weekly_summaries__v3` с явным
списком колонок (в легаси-БД часть колонок добавлена `_ensure_column`), копирование строк с
сохранением `id` (сохраняет `sqlite_sequence`), `owner_account_id = администратор`,
`digest_id = week_key`; `DROP` старой, `RENAME`, индексы. Шаг выполняется только когда
`PRAGMA index_list('weekly_summaries')` показывает одноколоночный autoindex по `week_key` — свежая
БД уже в новой форме и шаг пропускается; в начале — `DROP TABLE IF EXISTS weekly_summaries__v3`
для повторного запуска после сбоя.

## Владелец по умолчанию

`SELECT account_id FROM moderator_accounts WHERE role='admin' ORDER BY created_at, account_id
LIMIT 1`. В легаси-фикстурах строки может не быть — тогда backfill пропускается, а
`AINewsService._adopt_ownerless_material()` (после `_bootstrap_moderator_account`) выполняет
`UPDATE … SET owner_account_id = ? WHERE owner_account_id IS NULL` для четырёх таблиц идемпотентно
под `db.lock`. Писатели никогда не пишут `NULL` владельца.

## Откат

Старый код на новой схеме стартует, но `INSERT … ON CONFLICT(week_key)` (`app/digest_desk.py:274`)
не найдёт ограничение — воскресный дайджест перестанет писаться. Откат — только восстановлением
pre-deploy бэкапа (`deploy/restore-backend.sh`), в тихий час, с актом счётчиков до и после.

## Снимок схемы

`tests/snapshots/schema_v2.sql` (форма до v3) — фикстура теста миграции и гейт дрейфа;
`schema_v3.sql` — снимок после.
