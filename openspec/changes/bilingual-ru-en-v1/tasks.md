# Tasks: bilingual-ru-en-v1

## Хранилище

- [x] T1. Добавить nullable-колонку `body_en` в `post_drafts`, `published_posts`, `weekly_summaries` в DDL и через `Database._ensure_column` для миграции живых баз.
      Результат: существующая база обновляется без потери данных, старые строки получают `NULL`.
- [x] T2. Добавить `Draft.body_en` и сохранение поля в `AINewsService._save_draft`.
- [x] T3. Расширить `_reconcile_persisted_data` нормализацией длины `body_en`, пропуская `NULL` и не обращаясь к провайдеру при старте.
      Проверка: `tests/test_bilingual_content.py::test_legacy_row_without_translation_survives_startup`.

## Генерация

- [x] T4. Добавить `ContentGenerator.TRANSLATION_SYSTEM_PROMPT` и метод `translate_to_en(body_ru, kind, digest)` с двумя попытками и без отката на офлайн-заглушку при выбранном внешнем провайдере.
- [x] T5. Сделать `enforce_body_length` языкозависимым: отдельный английский filler, иначе к английскому тексту дописывался бы русский.
      Проверка: длина английской версии остаётся в диапазоне 900–1400 без смешения языков.
- [x] T6. Добавить детерминированный `_translate_local`, прямо сообщающий о своём офлайн-происхождении.
      Проверка: `tests/test_bilingual_content.py::test_local_translation_is_deterministic_and_english`.
- [x] T7. Добавить `TOPIC_LABELS_EN`, языкозависимый `topic_label(topic, language)` и маркер `WEEKLY_DIGEST_HEADER_EN`.

## Сервисный слой

- [x] T8. Встроить перевод в `ingest_and_prepare`; при `translation_required=true` и пустом результате поднимать `translation failed: <причина>`.
      Проверка: `test_required_translation_blocks_the_draft`, `test_optional_translation_keeps_the_draft_and_records_the_reason`.
- [x] T9. Наследовать английскую версию родителя при сбое перевода в `_regenerate_from_sources` (`fallback_body_en`, `translation_fallback`).
- [x] T10. Переносить `body_en` в `published_posts` и восстанавливать перевод легаси-черновика перед публикацией (`_ensure_draft_translation`).
      Проверка: `test_publication_copies_both_editions`.
- [x] T11. Добавить `regenerate_draft_translation` и `regenerate_weekly_digest_translation` по образцу соответствующих методов для обложки, включая синхронизацию существующей публикации.
      Проверка: весь `tests/test_translation_regeneration.py`.
- [x] T12. Добавить `regenerate_translation` в `ALLOWED_ACTIONS` и `allowed_publication_actions` везде, где доступен `regenerate_image`.
- [x] T13. Добавить настройку `translation_required` (по умолчанию `true`) и описать её в `.env.example` и `.env.production.example`.

## API

- [x] T14. Дополнить `body_en` все `SELECT`, питающие сериализаторы поста, черновика и дайджеста.
- [x] T15. Отдавать `body_en`, `title_ru`, `title_en` в публичных и модераторских payload; научить `build_title` распознавать оба маркера дайджеста.
- [x] T16. Добавить маршруты `POST /api/moderation/{draft_id}/regenerate-translation` и `POST /api/moderation/digests/{week_key}/regenerate-translation`.
- [x] T17. Отдавать сырой ключ `moderation_state` рядом с готовой подписью `moderation`, сохранив обратную совместимость.
- [x] T18. Добавить локальный маршрут `/en/`, отдающий тот же документ, для паритета с продовым артефактом.

## Интерфейс

- [x] T19. Ввести словарь `I18N` с паритетом ключей, функции `t()`, `dateLocale()`, `applyStaticTranslations()` и разметку `data-i18n*`.
      Проверка: `tests/test_bilingual_ui.py::test_both_dictionaries_carry_the_same_keys`, `::test_every_markup_key_exists_in_the_dictionary`.
- [x] T20. Добавить переключатель `RU | EN` в шапку, определение языка (`?lang=` → `localStorage` → `/en/` → `ru`) и перерисовку из памяти без повторного запроса.
- [x] T21. Перевести плюрализацию на `Intl.PluralRules`, форматирование дат — на локаль текущего языка.
      Проверка: `tests/test_source_links_ui.py::test_format_more_sources_label_russian_pluralization` и `::..._english_pluralization`.
- [x] T22. Выбирать языковую версию в карточках и консоли (`localizedBody`, `localizedTitle`), помечать записи, доступные только на одном языке.
- [x] T23. Добавить кнопки **Regenerate EN** для черновика и дайджеста и предупреждение об отсутствующем/унаследованном переводе.

## Сборка и деплой

- [x] T24. Перевести `runtime-config.js` на абсолютный путь: относительный из `/en/index.html` разрешался бы в несуществующий файл.
- [x] T25. Выводить `en/index.html` и `en/site.webmanifest` в `build_frontend.py` по таблице замен; отсутствие любого якоря — ошибка сборки.
- [x] T26. Добавить взаимные `hreflang` в оба документа и обе локали в `sitemap.xml`.
- [x] T27. Расширить SFTP-шаг `deploy.yml` (`-mkdir en` и загрузка файлов) и `deploy/smoke-test.sh` проверками `/en/` и `hreflang`.
      Проверка: `tests/test_deployment_artifacts.py`.

## Документация

- [x] T28. Раздел «Bilingual RU/EN» в `README.md`, обновлённые списки endpoint и core flow.
- [x] T29. Разделы проверки двуязычия в `docs/runbook-local.md` и `docs/runbook-local.ru.md`.
- [x] T30. Ручной сценарий «bilingual RU/EN publication and interface» в `docs/manual-scenarios-checklist.md`, включая доказательство реального вызова перевода у внешнего провайдера.

## Верификация

- [x] T31. `python -m pytest -q` — вся сюита зелёная.
- [ ] T32. Ручная приёмка сценария двуязычия с реальными провайдерами (`CONTENT_PROVIDER=deepseek|gigachat`, `IMAGE_PROVIDER=yandexart`): офлайн-заглушка не доказывает реальный перевод. *Перенесено в «Приёмка Stage 1» (сценарий `docs/manual-scenarios-checklist.md:326`), ревью 2026-09-18.*
- [x] T33. Корректность `hreflang`: три ссылки `alternate` (`ru`, `en`, `x-default`) в `<head>` обоих изданий проверены статически (`app/static/index.html:12-14`, тест `tests/test_deployment_artifacts.py`). Ожидание фактической индексации `/en/` поисковиком из задачи исключено (ревью 2026-09-18, R-03): у него нет ни срока, ни исполнителя в проекте, и оно не может держать change открытым.
