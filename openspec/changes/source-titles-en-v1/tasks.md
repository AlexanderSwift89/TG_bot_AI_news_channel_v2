# Tasks: source-titles-en-v1

## Модель и хранение

- [x] T1. Расширить `SourceLink` необязательными ключами `title_en` и `language` с документированием того, что `language` — язык статьи, а не заголовка.
- [x] T2. Сохранять оба ключа в `unique_source_links`, `normalize_source_links` и `resolve_source_links_json`.
      Причина: `_reconcile_persisted_data` перезаписывает `source_links_json` через `resolve_source_links_json` на каждом старте и иначе стёр бы переводы.
      Проверка: `tests/test_source_title_translation.py::test_optional_keys_survive_storage_round_trip`.
- [x] T3. Добавить `source_link_language()` с приоритетом записанного значения и проверкой письменности для легаси-ссылок.
      Проверка: `::test_language_of_a_legacy_link_is_inferred_from_the_headline`.

## Генерация

- [x] T4. Записывать `language` в `_source_links_from_items` из `NormalizedNewsItem.language`.
      Проверка: `::test_language_is_recorded_on_every_source_link`.
- [x] T5. Добавить `SOURCE_TITLES_SYSTEM_PROMPT` и `translate_source_titles(links, force=False)` с одним пакетным вызовом, разбором JSON и пропуском уже переведённых ссылок.
      Проверка: `::test_only_russian_titles_are_sent_for_translation`, `::test_already_translated_links_are_not_retranslated`.
- [x] T6. Деградировать при сбое: сохранять оригинальные заголовки, писать причину в `last_source_titles_error`, не блокировать выпуск.
      Проверка: `::test_failed_title_translation_degrades_to_the_original`.

## Сервисный слой

- [x] T7. Вызывать `translate_source_titles` в `ingest_and_prepare` и в `build_weekly_digest` (без `force`, чтобы дайджест наследовал заголовки постов).
- [x] T8. Пересобирать заголовки в `_apply_draft_translation` и `regenerate_weekly_digest_translation`, синхронизируя существующую публикацию.
      Проверка: `::test_regenerate_translation_refreshes_source_titles`.

## API

- [x] T9. Отдавать `language` у каждой ссылки и `title_en` — только у переведённой.
      Проверка: `::test_translated_titles_reach_the_public_payload`, `::test_api_marks_a_legacy_russian_link_without_a_translation`.

## Интерфейс

- [x] T10. Добавить `localizedSourceLink()`: английский заголовок в английской версии, пометка по языку статьи.
- [x] T11. Выводить пометку `source-note` рядом со ссылкой с поясняющей подсказкой; добавить ключи словаря в обе локали и стиль бейджа.
- [x] T12. Сохранить дедупликацию по оригинальному `title`.
      Проверка: `tests/test_source_links_ui.py::test_source_dedup_still_keys_on_the_original_title`, `::test_english_edition_translates_and_marks_russian_sources`, `::test_russian_edition_keeps_original_titles_and_adds_no_note`.

## Документация

- [x] T13. Дополнить раздел «Bilingual RU/EN» в `README.md` правилами для заголовков источников и обновить описание `source_links` в контрактах.
- [x] T14. Добавить проверку заголовков в `docs/runbook-local.md` и `docs/runbook-local.ru.md`.
- [x] T15. Добавить ручной сценарий «English source headlines and the Russian-original badge» в `docs/manual-scenarios-checklist.md`.

## Верификация

- [x] T16. `python -m pytest -q` — вся сюита зелёная.
- [x] T17. Проверка в браузере: английская версия показывает переведённые заголовки с пометкой, англоязычные источники — без неё, русская версия — оригиналы без пометок.
- [ ] T18. Ручная приёмка с реальным провайдером: качество перевода заголовков, сохранность имён собственных и чисел, отсутствие слияния и переупорядочивания записей. *Перенесено в «Приёмка Stage 1» (сценарий `docs/manual-scenarios-checklist.md:337`), ревью 2026-09-18.*
