# Tasks: manual-publish-schedule-v1

## Хранение и время

- [x] T1. Добавить в `post_drafts` колонку `scheduled_publish_at TEXT` в `CREATE TABLE` и в список `_ensure_column()`.
      Причина: существующие базы мигрируются на старте тем же механизмом, что и прочие поздние поля.
- [x] T2. Добавить индекс `idx_post_drafts_scheduled_publish` по `(state, scheduled_publish_at)`.
      Причина: выборка «одобренные с наступившим моментом» выполняется на каждом тике.
- [x] T3. Добавить поле `scheduled_publish_at: datetime | None` в `Draft` и его запись в `_save_draft()`.
- [x] T4. Реализовать `parse_local_datetime()` и `format_local_datetime()` в `app/time_utils.py` — единственную точку преобразования между локальным вводом модератора и naive UTC схемы.
      Проверка: `tests/test_scheduled_publication.py::test_local_moment_round_trips_through_the_service_timezone`, `::test_local_moment_honours_an_explicit_offset`, `::test_unparsable_moment_is_rejected`.

## Машина состояний

- [x] T5. Добавить `schedule` в `ALLOWED_ACTIONS["approved"]`.
      Проверка: `::test_schedule_is_offered_only_for_an_approved_publication`.
- [x] T6. Добавить параметр `scheduled=` в `allowed_publication_actions()` и `AINewsService.actions_for_publication()`; при взведённом моменте добавлять `unschedule` после применения правил видимости.
      Причина: у записи с `visibility="hidden"` набор действий перезаписывается целиком, и без этого взведённый таймер остался бы без кнопки отмены.
      Проверка: `::test_cancelling_a_schedule_stays_reachable_in_every_visibility`.

## Сервисный слой

- [x] T7. Реализовать `schedule_publication()`: проверка доступности действия, разбор локального момента, проверки «в будущем» и «в пределах `MAX_MANUAL_SCHEDULE_DAYS`», запись поля и события `schedule`.
      Проверка: `::test_moderator_sets_a_publication_moment_on_an_approved_draft`, `::test_scheduling_is_refused_before_approval`, `::test_a_past_moment_is_refused`, `::test_a_moment_beyond_the_horizon_is_refused`.
- [x] T8. Реализовать `cancel_scheduled_publication()`: снятие момента, событие `unschedule`, `409` при отсутствии плана.
      Проверка: `::test_cancelling_the_schedule_returns_the_draft_to_the_calendar_rule`, `::test_cancelling_without_a_schedule_is_a_conflict`.
- [x] T9. Реализовать `due_scheduled_publications()` и `publish_due_scheduled()`: публикация всех наступивших моментов, изоляция сбоя одной публикации от остальных, сохранение момента при сбое провайдера.
- [x] T10. Реализовать `_publication_post_date()` и использовать его в ручной публикации.
      Причина: пост дня остаётся постом своего дня; ручной момент меняет время выхода, а не календарную принадлежность.
- [x] T11. Снимать момент в `_set_state()` при любом статусе, отличном от `approved`, и в `publish_if_approved()` вместе с переходом в `published`.
      Проверка: `::test_reopening_the_draft_disarms_the_scheduled_publication`, `::test_a_tick_publishes_the_draft_once_the_chosen_moment_arrives`.
- [x] T12. Добавить необязательный параметр `now` в `schedule_publication()` для симулированной шкалы времени, по образцу `run_scheduler_tick(now=)`.
- [x] T13. Расширить `_record_publication_event()` необязательным `comment_text`.
      Причина: `schedule` и `unschedule` — решения модератора и должны нести его комментарий, как approve и reject.
      Проверка: `::test_the_schedule_is_recorded_in_the_moderation_history`.

## Планировщик

- [x] T14. Вызывать `publish_due_scheduled()` в начале `run_scheduler_tick()`, до `day_decision()`.
      Причина: назначенный момент действует независимо от календаря, включая субботу и воскресенье.
      Проверка: `::test_a_manual_moment_publishes_on_a_day_the_calendar_skips`.
- [x] T15. Отключить автопубликацию по `publish_time` для черновика с непросроченным назначенным моментом; возвращать `waiting_manual_publish_time`.
      Причина: без этого назначенный на вечер пост вышел бы в 09:00, и ручное время не значило бы ничего.
      Проверка: `::test_the_chosen_moment_wins_over_publish_time_auto_publication`.
- [x] T16. Возвращать `action = scheduled_published` в пропускаемый календарём день, когда ручная публикация состоялась.

## API

- [x] T17. Добавить модель `SchedulePublicationRequest` и маршруты `POST /api/moderation/{draft_id}/schedule` и `/unschedule`.
      Проверка: `::test_api_schedules_and_cancels_a_publication`, `::test_api_refuses_to_schedule_a_draft_that_is_not_approved`, `::test_api_reports_a_missing_schedule_as_a_conflict`, `::test_schedule_endpoints_require_moderator_authorization`.
- [x] T18. Отдавать `scheduled_publish_at`, `scheduled_publish_at_local` и `timezone` в `serialize_draft()`; добавить колонку в запросы `/api/moderation/pending` и `/api/moderation/publications`.
- [x] T19. Отобразить `publish time must ...` в `422`, а `publication has no scheduled publish time` — в `409` в `moderation_error_status()`.
      Проверка: `::test_api_rejects_an_unparsable_or_past_moment`.
- [x] T20. Показывать назначенный момент в стадии `publish` ответа `/api/pipeline/status/latest`.
      Проверка: `::test_release_control_shows_the_chosen_publication_time`.

## Интерфейс

- [x] T21. Добавить в блок решений контрол «Время публикации»: `datetime-local`, кнопки «Запланировать»/«Отменить план», строка состояния; стили `.schedule-group`, `.schedule-controls`, `.schedule-field`, `.schedule-status` с мобильной раскладкой.
      Проверка: `::test_console_exposes_a_publication_time_control`.
- [x] T22. Реализовать `renderSchedule()`, `submitSchedule()`, `submitUnschedule()` и подстановку часового пояса в подпись поля.
      Проверка: `::test_console_posts_the_local_moment_to_the_schedule_endpoints`, `::test_console_labels_the_moment_with_the_service_timezone`.
- [x] T23. Подключить кнопки к `allowed_actions` в `updateActionButtons()` и блокировать поле ввода вместе с кнопкой «Запланировать».
- [x] T24. Ввести флаг `scheduleInputDirty`, защищающий набранное значение от фоновой перерисовки очереди, и сбрасывать его при смене выбранного черновика.
- [x] T25. Показывать назначенный момент в мете элемента очереди проверки.
- [x] T26. Добавить ключи `action.schedule`, `action.unschedule` и группу `schedule.*` в обе языковые редакции словаря.
      Проверка: `tests/test_bilingual_ui.py::test_both_dictionaries_carry_the_same_keys`, `::test_every_markup_key_exists_in_the_dictionary`.
- [x] T27. Разместить хелперы расписания ниже `updateActionButtons()`.
      Причина: `tests/test_source_links_ui.py` исполняет вырезанный из страницы фрагмент кода как аргумент командной строки, и лишние 1,8 КБ в этом срезе упирались в лимит длины команды Windows.

## Документация

- [x] T28. Добавить в `README.md` раздел «Manual publication time», описать endpoint в «Main API endpoints», а приоритет над `PUBLISH_TIME` — в «Scheduler and Stage 1 limitations» и «Notes».
- [x] T29. Обновить `openspec/specs/stage_1/service-architecture/04-external-scenarios-and-api-contracts.md` (раздел 5.4) и `03-mod-moderator-user.md`.
- [x] T30. Добавить сценарий ручного времени публикации в `docs/manual-scenarios-checklist.md`.
- [x] T31. Оформить change `manual-publish-schedule-v1` (proposal, design, spec delta, tasks).

## Верификация

- [x] T32. Полный прогон `pytest`: существующие 310 тестов проходят без изменений, добавлено 28 тестов ручного времени публикации.
- [x] T33. Живая проверка кабинета на изолированном локальном экземпляре: назначение и отмена плана, метка в очереди, история решений, обе языковые редакции, отказ по моменту в прошлом.
