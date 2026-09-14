# Tasks: surface-week-consolidation-v1

- [x] T1. `TelegramPublisher.retract` → `ensure_retract_window(…, hours=TELEGRAM_SPEC.retract_window_hours)`.
      Проверка: `tests/test_telegram_render.py::test_retract_past_48_hours_is_refused_before_the_api_is_called`,
      `::test_retract_inside_48_hours_still_goes_to_the_api`.
- [x] T2. `messenger.plain_text` / `request_timeout` / `api_error`; `telegram.py`, `max.py` переведены на них.
      Проверка: `tests/test_messenger_render.py` (раздел «the helpers both adapters share»),
      `tests/test_max_egress.py`, `tests/test_telegram_render.py`, `tests/test_max_render.py`.
- [x] T3. `SURFACE_ACTIONS[published]` += `schedule`; `unschedule` → `published` при `external_id`.
      Проверка: `tests/test_surface_publications.py::test_cancelling_a_scheduled_republication_returns_the_row_to_published`,
      `::test_cancelling_a_schedule_that_never_went_out_returns_to_idle`.
- [x] T4. `SurfaceService.retract` через `_previous_receipt`; `_resolve_body` без дубля; `check_account` → `CredentialCheck`.
      Проверка: `tests/test_surface_publications.py`, `tests/test_surface_api.py`, `tests/test_surface_error_reporting.py`.
- [x] T5. `edit_weekly_digest` — один `@synchronized`. Проверка: `tests/test_digest_editing.py`.
- [x] T6. Документация: `README.md` (§ Publication surfaces, § Telegram, § messenger post),
      `docs/deployment/07-surfaces.ru.md` (§7 «Запланировать везде», «Снять план»; §8 «срок отзыва истёк»).
