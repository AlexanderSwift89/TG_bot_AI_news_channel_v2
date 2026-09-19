# Tasks: surface-moderation-gate-v1

- [x] T1. `_ensure_publishable` в `schedule`, `publish_now`, `_prepare_dispatch`; 409 на маршруте.
      Проверка: `tests/test_surface_gate.py` (раздел A).
- [x] T2. `disarm_if_unpublishable` из `_set_state` черновика и после записей дайджеста.
      Проверка: `::test_sending_the_material_back_to_moderation_disarms_its_scheduled_publication`.
- [x] T3. Отказ `schedule()` на `claimed`; память `request_id` в маршруте публикации.
      Проверка: `::test_scheduling_over_a_claimed_row_is_refused`, `::test_the_same_request_id_publishes_once`.
- [x] T4. `api_error(phase=...)`; `phase="send"` в `publish()` Telegram и MAX.
      Проверка: `tests/test_surface_gate.py` (раздел C).
- [x] T5. Кабинет: панель не рисует «Опубликовать» без `approved|published`, флаг `busy`,
      `request_id` в запросах публикации. Проверка: `tests/test_surface_ui.py`.
- [x] T6. Документация: README «Delivery, retries…», `08-max-surface-manual.ru.md` §10.
