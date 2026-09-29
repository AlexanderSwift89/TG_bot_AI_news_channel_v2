# Tasks: moderator-empty-topic-plan-v1

Замечание OR-5 (`docs/platform/00-registry.md`), релиз R2 серии OR: ветка `owner-remarks-r2` от
`main` (Р-П12), коммиты перенесены из `owner-remarks`. Номера шагов — поток TOPICS плана серии
(шаги 9–14). Перед выкладкой — проверки P-4(b) и P-5 плана серии: какие модераторы получат посев,
и проходит ли план конфигурации на ВМ валидатор плана; команды — §11.2 руководства по деплою.

## Сервер

- [x] T1. Ошибка подготовки дня пишется и снимается в слоте владельца (`_create_daily_draft`).
      Проверка: `tests/test_owner_scheduler.py` — тесты красные до правки.
- [x] T2. Разовый посев действующим модераторам при старте: проверка плана конфигурации, одна
      транзакция под `db.lock`, отметка `runtime_settings.topic_plan_moderators_seeded`, автор
      `system:configuration`, сброс кэша настроек; счётчики `deploy/db_counters.py`.
      Проверка: `tests/test_topic_plan_seed.py`, `tests/test_db_counters.py`.
- [x] T3. Пустой план модератора без записи; нечитаемая запись — конфигурация и `plan_error`;
      `default_source` и `template` в ответе; `409 topic_plan_empty` у «Собрать черновик дня» и
      `ingest_from_sources`; `no_topics` в тике; отказ пустого плана — не сбой в карточке «Контроль
      выпуска»; фикстуры модераторов, которые генерируют, сохраняют план.
      Проверка: `tests/test_empty_topic_plan.py`, `tests/test_api_error_codes.py`.
- [x] T4. Включение автовыпуска на пустом плане — `409 topic_plan_empty`, выключение — всегда.
      Проверка: `tests/test_empty_topic_plan.py`; фикстуры, включающие автовыпуск модератору.

## Кабинет

- [x] T5. «Взять темы из шаблона» (при `default_source = empty`, с подтверждением над непустой
      формой, без запроса), «Вернуть из конфигурации» только при `configuration`, подсказка пустого
      плана, удаление последней несохранённой темы при пустом сохранённом плане, `plan_error` в
      подсказке. Проверка: `tests/test_topic_plan.py`, `tests/test_owner_console_ui.py`,
      `tests/test_bilingual_ui.py`, снимок идентификаторов документа.

## Документы

- [x] T6. Глоссарий (`account_settings.topic_plan`, отметка посева), `docs/platform/01-acceptance.md`
      П-2, `docs/deployment/deployment-guide.ru.md` §11.2 (ожидания счётчиков R2, запросы до и после),
      README «Topic configuration», `docs/runbook-local*.md` §7.8, контракт §5.4b, `CHANGELOG.md`;
      `openspec validate --all`.

## Выкладка (владелец или SRE)

- [x] T7. До выкладки: P-4(b) по живой базе (`mode=ro`), P-5 в работающем контейнере — сборку
      плана из конфигурации и валидатор R2 не меняет. После: акт счётчиков (§11.2), повтор
      P-4(b) — ни одного модератора без плана, у засеянных `updated_by = system:configuration`.
      Сделано 2026-09-29, акт — §11.2 руководства (посев записал `0` планов).
