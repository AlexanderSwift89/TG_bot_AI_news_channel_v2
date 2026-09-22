# Change Proposal: owner-schema-v3

## Почему

Решение владельца 2026-09-21 (`openspec/specs/product-decisions.md`, решение 6): модератор ведёт
собственную линию публикаций в одном инстансе. Сегодня ни у одной таблицы материала нет владельца:
`post_drafts`, `weekly_summaries` (`week_key UNIQUE`), `surface_accounts` (`UNIQUE(kind, title)`),
`generation_usage` хранит только `actor` (кто нажал), а редакционные настройки — шесть ключей
плоского `runtime_settings`. Без измерения «владелец» ни один из последующих changes
(`owner-scoped-desk-v1`, `owner-digest-v1`, `owner-scheduler-v1`, `owner-budget-v1`,
`owner-surfaces-v1`) невозможен.

## Что меняется

- Колонка `owner_account_id TEXT` на `post_drafts`, `weekly_summaries`, `surface_accounts`;
  колонка `account_id TEXT` на `generation_usage`; колонка `monthly_budget_rub_micros INTEGER`
  на `moderator_accounts`.
- Новая таблица `account_settings(account_id, key, value, updated_at, updated_by,
  PRIMARY KEY(account_id, key))`; шесть редакционных ключей администратора копируются туда из
  `runtime_settings` (копии в `runtime_settings` сохраняются до отдельной миграции).
- Колонка `digest_id` на `weekly_summaries` с уникальным индексом (= `week_key` для существующих
  строк) — ключ, под которым дайджест записан в обложках, событиях и публикациях на поверхности.
- Backfill: весь существующий материал, поверхности и строки леджера получают владельца —
  учётную запись администратора; идемпотентный проход усыновления на старте для БД без строки
  администратора.
- Индексы владельца: `post_drafts(owner_account_id, scheduled_post_date, created_at)`,
  `generation_usage(account_id, local_day)`, `surface_accounts(owner_account_id, kind, title)`.

Это change **только схемы и backfill**: ни один читатель или писатель не меняет поведения
(правило CLAUDE.md «миграция схемы ↔ код, который её использует — не смешивать»).

## Non-goals

- **Смена уникальности `weekly_summaries` с `week_key` на `(owner_account_id, week_key)`** —
  миграция v4 вместе с писателями дайджеста (`owner-digest-v1`). Отдельно её выполнить нельзя:
  `digest_desk` делает `INSERT … ON CONFLICT(week_key)`, а SQLite отказывает, если цель конфликта
  не совпадает ни с одним ограничением, — работающий код сломался бы в момент применения миграции.
  Пока уникальность прежняя, v3 аддитивна: прежний образ продолжает работать на мигрированном файле.
- Перестройка `surface_accounts UNIQUE(kind, title)`: уникальность заголовка остаётся глобальной,
  конфликт → 409 `surface_title_taken` (`owner-surfaces-v1`).
- Колонка владельца на `published_posts`: на сайт публикуется только материал администратора,
  инвариант держится отказом (`owner-scoped-desk-v1`).
- Удаление копий редакционных ключей из `runtime_settings` — отдельная миграция после того, как
  каждый читатель перейдёт на `account_settings`; до неё откат образом остаётся возможным.

## Предусловие

Миграция применяется только после акта учения по восстановлению
(`docs/deployment/deployment-guide.ru.md` §11.1; правило владельца «схему не менять до учения»).
