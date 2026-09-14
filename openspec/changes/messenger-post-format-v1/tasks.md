# Tasks: messenger-post-format-v1

## Исправление сохранения

- [x] T1. Добавить `PUT` в `allow_methods` CORS (`app/moderation_api.py`).
      Проверка: `tests/test_surface_error_reporting.py::test_every_method_the_surface_routes_use_survives_preflight`.

## Формат поста

- [x] T2. `MESSENGER_BODY_LIMIT = 700`, `SurfaceKindSpec.shares_version_with`, `RenderedPost.followups`,
      `PublicationReceipt.followup_ids` / `warning`, `SurfacePayload.site_host` (`app/surfaces/base.py`);
      `adapt_budget = 700` у Telegram и MAX.
      Проверка: `tests/test_surface_api.py::test_the_credential_form_is_described_by_the_api`.
- [x] T3. `app/surfaces/messenger.py`: `render_messenger` (пост + ответы), `render_sources` (нарезка).
      Проверка: `tests/test_messenger_render.py`.
- [x] T4. Telegram и MAX: `render` через `render_messenger`; `publish` шлёт ответы (reply) и собирает
      `followup_ids`, сбой ответа — `warning`; `retract` удаляет ответы, затем пост.
      Проверка: `tests/test_telegram_render.py`, `tests/test_max_render.py`, `tests/test_max_api.py`.
- [x] T5. `surface_publications.followup_ids_json` (`app/db.py`), запись в `_record_success`
      (с `warning` в `last_error`), чтение в `retract` (`app/surface_service.py`).
      Проверка: `tests/test_surface_publications.py::test_a_partial_delivery_is_published_with_a_warning_and_its_reply_ids`,
      `::test_retract_hands_the_reply_ids_back_to_the_publisher`.

## Общая версия

- [x] T6. `_version_holder` / `_resolve_body` / `ensure_own_version`; `describe()` с `kind_title_ru/en`,
      `shared_from`, `effective_body`, `actions` без `adapt`/`edit` у последователя; `describe_all`
      держатель раньше последователя; `site_host()`.
      Проверка: `tests/test_surface_publications.py` (раздел «one version for both messengers»),
      `tests/test_surface_api.py::test_a_shared_version_is_edited_where_it_lives`.
- [x] T7. Один промпт `MESSENGER_ADAPT_SYSTEM_PROMPT` для `telegram` и `max` (`app/content_generation.py`).
      Проверка: `tests/test_max_render.py::test_max_and_telegram_share_one_adaptation_prompt`.

## Кабинет

- [x] T8. `createSurfacePanel` (пост и дайджест), чип `.surface-kind`, `surfaceLabel`, подписи кнопок,
      статусы `adaptingFor` / `workingFor` / `savedFor`, заголовок и lede редактора, предзаполнение
      `effective_body`, `.surface-counter.is-error`, блок поверхностей во вкладке дайджеста, i18n ru/en.
      Проверка: `tests/test_surface_ui.py`, ручной прогон в кабинете.

## Документация

- [x] T9. `docs/deployment/07-surfaces.ru.md` (§3, §3а, §7, §8, §9), `08-max-surface-manual.ru.md`
      (§0, §6, §7, §9, §10), `README.md`, `docs/deployment/05-acceptance-ui.ru.md`,
      `docs/manual-scenarios-checklist.md`.
