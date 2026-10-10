# Tasks: registration-consent-v1

Найдено 2026-10-11 при правке политики (шаг DS-1.11 этапа 2 Discovery v2). Сделано по просьбе
владельца отдельной веткой от `main`. Коммиты — по одному на задачу, `Registry: none`.

- [x] T1. `docs(openspec)`: proposal, design, tasks, дельта `specs/service-v1/spec.md`.
      Проверка: `openspec validate --all` — change валиден.
- [x] T2. `feat(schema)`: колонки `privacy_consent_version` и `privacy_consent_at` у
      `moderator_accounts` (`_ensure_column`), `insert_account` и список обновляемых колонок; снимок
      `schema_v7.sql` и `CURRENT`; строка `moderator_accounts` в `openspec/config.yaml`; абзац
      `docs/deployment/deployment-guide.ru.md` §11.2. Проверка: `tests/test_schema_snapshot.py`, тест
      записи согласия в `tests/test_moderator_accounts.py`.
- [ ] T3. `feat(accounts)`: `consent`/`consent_version` у регистрации и принятия приглашения, запись
      в учётную запись и в журнал; отметка, ссылка и отказ в кабинете (RU и EN); строка в
      `CHANGELOG.md`. Проверка: `tests/test_registration_consent.py` красный до кода и зелёный после;
      существующие тесты регистрации и приглашений несут согласие; полный `pytest -q`, `ruff`, сборка
      фронтенда.

## Выкладка

- [ ] Слияние PR = выкладка образа и кабинета; в будний день после поста MAX. Схема аддитивна:
      после деплоя — сверка счётчиков по §11.2 (таблицы и строки не меняются).
