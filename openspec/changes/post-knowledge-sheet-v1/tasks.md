# Tasks: post-knowledge-sheet-v1

Один коммит со строкой `Registry: none`, после `editorial-chain-handoff-v1`.

- [x] 1. `app/prompts/knowledge.py` — промпт `post_knowledge` (JSON-схема, ограждение источников),
      блок листа для автора, контекст для правки и фактчекера; `app/prompts/voice.py` — голос
      техноблогера только у издания ИИ.
- [x] 2. `app/knowledge.py` — разбор ответа через вето, ограничения, `KnowledgeSheet` с записью в
      метаданные и чтением обратно.
- [x] 3. Генератор: лист после квоты и до автора, сбой — без листа; контекст листа — правке и
      фактчекеру; статус `background` с вето Python; `post_knowledge` в `STRUCTURED_CHAT_KINDS`,
      таймауте по длине и стадии прогресса «пишем текст»; выключатель `EDITORIAL_KNOWLEDGE_ENABLED`.
- [x] 4. `metadata_json.knowledge_json`; повторная редактура передаёт контекст сохранённого листа.
- [x] 5. Кабинет: строка «Лист знаний» в панели качества, статус «контекст редакции» у утверждений.
- [x] 6. Проверка: `tests/test_knowledge_sheet.py`; каталог (18 промптов, примеры новых ветвей),
      трассы и `EXPECTED_CALLS` перезаписаны.
- [x] 7. Документы: `CHANGELOG.md`, `.env*.example`, `docs/deployment/04-content-providers.ru.md`,
      строка конвейера в `openspec/config.yaml`.

## Выкладка

- [ ] Деплой образа после зелёных CI (3.11 и 3.13) и ruff; первые черновики — сверить лист знаний в
      панели качества и в блоке промптов.
