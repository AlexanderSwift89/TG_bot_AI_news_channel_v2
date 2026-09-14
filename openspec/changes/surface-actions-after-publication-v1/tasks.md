# Tasks: surface-actions-after-publication-v1

## Сервис

- [x] T1. `SURFACE_ACTIONS[published]` получает `publish`; `describe()` больше не вырезает `adapt`/`edit`
      у последователя (`app/surface_service.py`).
      Проверка: `tests/test_surface_publications.py::test_every_settled_state_keeps_adapt_edit_and_publish`,
      `tests/test_surface_api.py::test_a_shared_version_is_edited_where_it_lives`.
- [x] T2. Переопубликация в `dispatch_one`: `_previous_receipt` → `publisher.retract` → `_forget_message` →
      `publish`; отказ снятия — `PublicationReceipt.warning` → `last_error`.
      Проверка: `::test_republishing_takes_the_old_message_down_first`,
      `::test_a_republication_past_the_retract_window_still_goes_out_with_a_warning`.
- [x] T3. `retract` обнуляет `external_id` / `external_url` / `followup_ids_json`.
      Проверка: `::test_a_retracted_row_forgets_its_message_so_the_next_publication_is_clean`.

## Кабинет

- [x] T4. `versionHolder(entry)`: «Править версию» открывает редактор держателя, «Адаптировать» адаптирует
      держателя; подсказка `surfaces.actionForShared`; кнопка `surfaces.republish` и подтверждение
      `surfaces.confirmRepublish` на опубликованной карточке; `surfaces.sharedWith` и
      `surfaces.confirmPublishAll` уточнены (ru/en).
      Проверка: `tests/test_surface_ui.py::test_a_published_row_still_offers_adapt_edit_and_a_republish`,
      ручной прогон в кабинете.

## Документация

- [x] T5. `docs/deployment/07-surfaces.ru.md` (§3а, §7, §8), `08-max-surface-manual.ru.md` (§6, §10),
      `README.md`, `docs/deployment/05-acceptance-ui.ru.md`, `docs/manual-scenarios-checklist.md`;
      `messenger-post-format-v1` приведён в соответствие (proposal, design, spec, tasks).
