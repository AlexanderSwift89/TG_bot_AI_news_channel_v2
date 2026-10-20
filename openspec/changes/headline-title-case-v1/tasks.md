# Tasks: headline-title-case-v1

Один коммит со строкой `Registry: none`.

- [x] 1. Тесты-ожидания на строке из черновика 2026-10-19 (`tests/test_post_structure.py`,
      `tests/test_headline_prefix.py`) написаны до правки и падали на старом коде.
- [x] 2. `app/editorial_review.py`: `looks_like_headline`; `_normalize_block` не режет первую строку
      первого блока такой формы.
- [x] 3. `app/content_generation.py`: `ensure_prefixed_headline` возвращает в заголовок строку-сироту
      после голой рубрики или запасного названия (`_orphaned_title`).
- [x] 4. Рендереры `app/static/app.js` и `app/static/channel-showcase.js` — то же правило; тест в
      node сверяет их с Python.
- [x] 5. Дополнительный цикл черновика (`app/draft_desk.py`) чинит сироту до редактора
      (`restore_orphaned_title`), не трогая другие первые строки.
- [x] 6. `CHANGELOG.md`.

## Выкладка

- [ ] Деплой образа. Миграции нет. Черновики, сохранённые с запасным названием, чинятся при
      следующем цикле редактуры.
