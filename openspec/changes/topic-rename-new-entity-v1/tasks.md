# Tasks: topic-rename-new-entity-v1

Замечание OR-4 (`docs/platform/00-registry.md`), релиз R1 серии OR (ветка `owner-remarks`).
Номера шагов — поток TOPICS плана серии.

## Сервер

- [x] T1. Промпт обложки называет тему: `_generate_image_prompt_via_llm` и `_build_image_prompt`
      получают `topic_label(topic)` вместо идентификатора.
      Проверка: `tests/test_topic_rename.py` (промпт арт-директора, локальный промпт, обложка
      дайджеста) — тесты красные до правки.
- [x] T2. Рубрика черновика: `TopicSnapshot`, `topic_snapshot()` и правило разрешения рубрики в
      `app/topic_plan.py`; ключ `topic_keywords_json` в `app/material.py`;
      `ContentGenerator.pinned_topic()`; перегенерация, раунды редактуры и обложка черновика идут
      под его рубрикой; новые черновики записывают `topic_keywords_json`.
      Проверка: `tests/test_topic_rename.py` (слепок, перегенерация после переименования, правка
      ключевых слов живой рубрики, занятый идентификатор, раунды редактуры, обложка, возврат
      каталога после исключения), `tests/test_api_shapes.py` (27 ключей метаданных).

## Кабинет

- [ ] T3. `uniqueTopicSlug`: суффикс помещается в 40 символов, `weekly_digest` занят; `run_node`
      с таймаутом. Проверка: node-тест в `tests/test_topic_plan.py` заканчивается в пределах
      таймаута.
- [ ] T4. Идентификатор выводится из русского названия и показан текстом; переименование — новая
      рубрика, дни недели переходят; возврат прежнего названия до сохранения возвращает прежний
      идентификатор; регистр и пробелы названия идентификатор не меняют.
      Проверка: `tests/test_topic_plan.py`, `tests/test_bilingual_ui.py`,
      `tests/test_material_console_gates.py`.
- [ ] T5. `data-owner-single` на кнопках плана тем (гейтинг — change
      `admin-rights-owner-overview-v1`). Проверка: `tests/test_owner_console_ui.py`.

## Документы

- [ ] T6. Глоссарий (`topic` / `topic_label` / `topic_label_en`, `topic_keywords_json`), чек-лист
      ручных сценариев, `docs/design/material-guide.ru.md` (строка рубрики), README «Topic
      configuration», `docs/runbook-local*.md` §7.8, `CHANGELOG.md`; `openspec validate --all`.
