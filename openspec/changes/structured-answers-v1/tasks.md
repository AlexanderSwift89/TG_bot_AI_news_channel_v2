# Tasks: structured-answers-v1

Два коммита со строкой `Registry: none`, после `post-length-fit-v1`: чтение ответов, затем JSON-режим провайдера.

- [x] 1. Тесты-ожидания `tests/test_structured_answers.py` написаны до правки и падали на старом коде.
- [x] 2. `parse_json_object`: ограждения, висячие запятые, сбалансированные объекты, последний
      читаемый; словари ключей редактора, фактчекера и листа.
- [x] 3. Вердикт, важность (неизвестная → `major`), критерий по названию; статусы утверждений
      (неизвестный → `unverifiable` с пояснением); нечитаемый непустой список → фактчек не завершён.
- [x] 4. Причина отсутствия листа (`knowledge_json.reason`); дубликат `_parse_json_object`
      генератора заменён общим разбором.
- [x] 5. Кабинет: поле `knowledge` черновика, раскрывающийся «Лист знаний», «Сбой проверки»; ключи
      `review.failed`, `review.sheet.*` в обоих словарях; стиль `is-skipped` удалён.
- [x] 6. Отчёт лаборатории — причины отсутствия листа.
- [x] 7. `CHANGELOG.md`; `docs/runbook-local*.md`, `docs/manual-scenarios-checklist.md`.

## JSON-режим провайдера

- [x] 8. Тесты-ожидания `tests/test_structured_output.py` написаны до правки.
- [x] 9. `LLM_STRUCTURED_OUTPUT`; `response_format_for` (DeepSeek `json_object`, GigaChat `json_schema` +
      `strict`, `strict_schema`); схема редактора с оценками по критериям (`editor_verdict_schema`);
      отказ 400/422 — повтор без формата и память о провайдере; один повтор нечитаемого ответа
      (`app/prompts/repair.py`). Заглушки `_complete_text` в тестах принимают новый аргумент.
- [x] 10. `.env.example`, `.env.production.example`, `CHANGELOG.md`.

## Выкладка

- [ ] Деплой образа. Миграции нет.
