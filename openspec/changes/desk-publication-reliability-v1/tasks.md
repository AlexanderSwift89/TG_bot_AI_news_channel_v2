# Tasks: desk-publication-reliability-v1

## Планировщик

- [x] T1. `_approved_daily_draft()` и подмена `draft_id` в `run_scheduler_tick()` в `publish_time` или позже
      (`app/service.py`).
      Проверка: `tests/test_desk_publication_reliability.py::test_the_approved_version_is_published_even_when_a_newer_draft_exists`,
      `::test_the_lead_time_window_still_reports_the_newest_version`,
      `::test_an_approved_older_version_with_its_own_moment_is_not_published_early`.
- [x] T2. `_manual_day_publication()`: суббота с `approved`-черновиком публикуется в `publish_time`;
      `scheduled_published` → `already_published` → `waiting_manual_publish_time` → `waiting_publish_time` →
      `daily_published`; без `approved` — `skip_day`.
      Проверка: `tests/test_manual_saturday_post.py::test_scheduler_publishes_the_approved_saturday_post_at_the_common_time`,
      `::test_a_saturday_post_with_its_own_moment_waits_for_that_moment`,
      `::test_a_scheduler_that_never_auto_publishes_still_skips_saturday`,
      `tests/test_scheduled_publication.py::test_a_manual_moment_publishes_on_a_day_the_calendar_skips`.

## Дайджест

- [x] T3. `build_weekly_digest()`: при отказе провайдера обложки — `_latest_post_cover()`,
      `_link_inherited_cover()`, `image_fallback=inherited_post_cover`, `image_inherited_from`;
      `_apply_digest_cover()` и успешная сборка снимают пометки; API дайджеста отдаёт оба поля;
      кабинет показывает `digest.coverInherited`.
      Проверка: `::test_a_digest_whose_cover_failed_borrows_the_cover_of_a_post_of_the_week`,
      `::test_the_console_names_the_borrowed_digest_cover`,
      `::test_a_regenerated_digest_cover_replaces_the_borrowed_one`,
      `::test_a_digest_with_no_cover_anywhere_still_fails_when_a_cover_is_required`,
      `tests/test_weekly_digest_regeneration.py::test_digest_refresh_survives_a_legacy_row_without_a_cover`.

## Автоматическая адаптация

- [x] T4. `AdaptationJob`, очередь и рабочий поток в `SurfaceService`: `request_auto_adaptation()`,
      `adaptation_status()`, `adaptation_error()`, `wait_for_adaptations()`, `adapt_inline`;
      `_adapt_call` сериализует вызовы модели; `describe()` отдаёт `adapt_error`, `adapted_at`
      (`app/surface_service.py`). Настройка `surface_auto_adapt` (`app/config.py`).
- [x] T5. Точки постановки в очередь: `_create_daily_draft()`, ветка `regenerate` в
      `moderate_with_result()`, `build_weekly_digest()` (`app/service.py`).
      `GET /api/moderation/{entity_key}/surfaces` отдаёт `adaptation` (`app/moderation_api.py`).
      Проверка: `::test_a_new_daily_draft_is_adapted_for_every_surface_with_its_own_version`,
      `::test_a_regeneration_adapts_the_new_version`, `::test_a_digest_build_adapts_the_digest`,
      `::test_one_failing_surface_does_not_cost_the_others_their_version`,
      `::test_nothing_is_queued_without_a_surface_of_its_own`, `::test_the_switch_turns_automatic_adaptation_off`,
      `::test_a_service_without_surfaces_queues_nothing`,
      `::test_the_worker_thread_finishes_the_job_off_the_calling_thread`,
      `::test_the_surfaces_endpoint_reports_the_adaptation`.

## Кабинет

- [x] T6. `createSurfaceProgress()`, блоки `surfaceProgress` / `digestSurfaceProgress` / `surfaceEditProgress`,
      `renderAdaptation()` с опросом, бегущий бар для ручного «Адаптировать», строка `adapt_error` на карточке
      (`app/static/index.html`).
      Проверка: `tests/test_desk_publication_reliability_ui.py` (раздел progress bar), ручной прогон в кабинете.
- [x] T7. Кнопка `applyPresetBtn` с `confirm`, строка `presetActive`, `renderPresetChoice()`,
      `activateTuningDraft()` с тем же подтверждением; `activateTuningPreset()` гарантирует `tuningDraft`
      до `renderTuningDialog()` и перечитывает `/providers`.
      `serialize_provider_settings()` добавляет `model` на опции; `providerOptionLabel()`.
      Проверка: `tests/test_desk_publication_reliability_ui.py` (раздел preset switching), ручной прогон:
      подтверждение, `DeepSeek · deepseek-v4-pro` в поле, выбор пережил перезагрузку.
- [x] T8. `defaultDraftForDay()` вместо `pendingDrafts[0]`.
      Проверка: `::test_a_day_opens_on_the_public_post_then_the_approved_one`, ручной прогон.

## Документация

- [x] T9. `openspec/specs/service-spec-v1.md` (3, 4.1, 4.9); `README.md`; `docs/runbook-local.md`,
      `docs/runbook-local.ru.md`; `docs/manual-scenarios-checklist.md`;
      `docs/deployment/04-content-providers.ru.md`, `05-acceptance-ui.ru.md`, `07-surfaces.ru.md`,
      `08-max-surface-manual.ru.md`; `.env.example`, `.env.production.example`.
