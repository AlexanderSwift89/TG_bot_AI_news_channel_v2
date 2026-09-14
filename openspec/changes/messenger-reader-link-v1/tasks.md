# Tasks: messenger-reader-link-v1

- [x] T1. `reader_origin` / `reader_post_url` / `reader_digest_url` и ветка
      `MESSENGER_KINDS` в `build_payload` (`app/surface_service.py`).
      Проверка: `tests/test_surface_publications.py`, `tests/test_surface_config.py`.
- [x] T2. Рендер и фикстуры мессенджера используют архивный URL.
      Проверка: `tests/test_messenger_render.py`.
- [x] T3. Дзен сохраняет `/news/{slug}`.
      Проверка: `tests/test_dzen_feed.py`, `tests/test_surface_publications.py`.
- [x] T4. Документация: README, `docs/deployment/07-surfaces.ru.md`,
      `08-max-surface-manual.ru.md`, `05-acceptance-ui.ru.md`,
      `docs/manual-scenarios-checklist.md`, glossary, `service-spec-v1.md`.
