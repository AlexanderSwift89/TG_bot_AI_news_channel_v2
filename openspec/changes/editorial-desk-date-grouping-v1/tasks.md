# Tasks: editorial-desk-date-grouping-v1

## Время и хранение

- [x] T1. Реализовать `local_date_from_utc(value, timezone)` в `app/time_utils.py` рядом с
      `parse_local_datetime()` и `format_local_datetime()`.
      Причина: файл объявлен единственной точкой преобразования локального времени и UTC.
      Проверка: `tests/test_desk_date_grouping.py::test_a_late_evening_draft_belongs_to_the_local_day_not_the_utc_one`,
      `::test_local_date_falls_through_on_values_a_coalesce_must_skip`.
- [x] T2. Реализовать `Database.register_local_date(timezone)` и вызвать её в
      `AINewsService.__init__` сразу после `init_schema()`.
      Причина: правило группы формулируется на SQL, значит преобразование должно быть доступно из SQL.
      Проверка: `::test_the_service_registers_local_date_on_its_connection`.
- [x] T3. Добавить индекс `idx_post_drafts_scheduled_post_date` по `(scheduled_post_date, created_at)`.
      Причина: до change сортировка ленты `ORDER BY created_at DESC` не была поддержана индексом.

## Правило группы

- [x] T4. Ввести константу `DESK_DATE_SQL` в `app/service.py`:
      `COALESCE(p.post_date, d.scheduled_post_date, local_date(d.created_at))`.
      Причина: одна формулировка обслуживает и индекс дат, и выборку дня — расходиться нечему.
      Проверка: `::test_the_group_expression_names_the_aliases_the_desk_queries_use`.
- [x] T5. Ввести `DESK_STATES`, чтобы список статусов ленты не дублировался между запросами.
      `suspended` сохранён: он не входит в `DraftState`, но легаси-строка с ним должна остаться видимой.

## API

- [x] T6. Реализовать `GET /api/moderation/dates`: агрегат по `DESK_DATE_SQL`, `total` и разбивка по
      статусам, порядок от новых к старым, `LIMIT 730`, поля `timezone` и `today`.
      Причина: сайдбару нужен весь список дней независимо от открытого дня, и обновлять его после
      каждого решения нельзя ценой загрузки тел постов.
      Проверка: `::test_the_date_index_lists_every_day_that_carries_material`,
      `::test_the_date_index_counts_the_states_of_a_day`,
      `::test_the_date_index_reports_the_service_today_not_the_browsers`,
      `::test_the_date_index_requires_a_moderator`.
- [x] T7. Добавить необязательный `?date=YYYY-MM-DD` в `GET /api/moderation/pending`; с параметром —
      только этот день и без `LIMIT`, без параметра — прежние 200 строк по всем дням.
      Причина: совместимость с curl-рецептами runbook'ов, записанным контрактом и существующими тестами.
      Проверка: `::test_a_dated_request_returns_only_that_day`,
      `::test_a_request_without_a_date_keeps_the_original_whole_list_contract`,
      `::test_a_day_without_material_answers_with_an_empty_group`.
- [x] T8. Добавить тот же `?date=` в `GET /api/moderation/publications`.
      Проверка: `::test_the_publication_archive_takes_the_same_date_filter`.
- [x] T9. Отклонять неразбираемую дату кодом `422` с detail `date must be in YYYY-MM-DD format`.
      Проверка: `::test_an_unparsable_date_is_rejected`.
- [x] T10. Добавить `date` и `timezone` в ответы обоих списков; `serialize_draft()` не менять.
       Причина: элемент ленты остаётся прежним, меняется только оболочка ответа.

## Кабинет

- [x] T11. Добавить навигатор дат над очередью: `‹` / `›`, `input type="date"`, кнопка «Сегодня» и
       список дней с материалами и счётчиками.
       Проверка: `::test_the_console_ships_a_date_navigator_above_the_queue`.
- [x] T12. Переключить `loadPendingDrafts()` на загрузку одного дня через `?date=`.
       Проверка: `::test_the_queue_loads_exactly_one_day`.
- [x] T13. Реализовать `loadDeskDates()`, `renderDeskDateNav()`, `selectDeskDate()` и
       `deskNeighbourDate()`; шаги идут по индексу дат, а не по календарю.
       Причина: календарный шаг заставлял бы кликать через выходные, в которые поста нет по
       правилам `day_decision()`.
- [x] T14. Добавить заголовок группы дня в `renderQueue()` и отдельное пустое состояние дня
       (`desk.dayEmpty`), сохранив `desk.queueEmpty` для случая «нет материалов ни за один день».
       Проверка: `::test_the_queue_carries_a_day_header_and_a_per_day_empty_state`.
- [x] T15. Реализовать `formatDeskDay()`: чтение `YYYY-MM-DD` как полудня UTC и форматирование с
       `timeZone: "UTC"`.
       Причина: любой пояс читателя иначе сдвинул бы подпись на сутки.
       Проверка: `::test_the_day_label_is_read_at_noon_utc_so_no_reader_shifts_it_a_day`.
- [x] T16. Обновлять индекс дат вместе с лентой после решения, генерации, публикации, входа,
       выхода и старта; после генерации переводить стол на сегодняшний день.
       `schedule` и `unschedule` намеренно не обновляют индекс: они меняют только
       `scheduled_publish_at`, которое в правило группы не входит.
       Проверка: `::test_the_date_index_is_refreshed_alongside_the_queue`.
- [x] T17. Ставить подпись поля даты из скрипта, а не атрибутом `data-i18n-aria`.
       Причина: `applyStaticTranslations()` вызывает `t()` без переменных, и `{timezone}` дошёл бы
       до читателя дословно.
       Проверка: `::test_the_timezone_label_is_set_from_script_not_from_a_static_attribute`.
- [x] T18. Добавить ключи `desk.date*` и `desk.day*` в оба словаря `I18N`; вызвать
       `renderDeskDateNav()` из `rerenderForLanguage()`.
       Проверка: `::test_both_editions_ship_the_date_navigation_dictionary`,
       `tests/test_bilingual_ui.py::test_both_dictionaries_carry_the_same_keys`.
- [x] T19. Оформить навигатор собственными классами, не трогая `.queue-item`.
       Причина: этот класс переиспользует вкладка «Недельный дайджест».
       Проверка: `::test_the_weekly_digest_list_styling_is_left_alone`.

## Документация

- [x] T20. `README.md`: `/api/moderation/dates` и `?date=` в списке эндпоинтов, правило группы и
       навигация по датам в разделе Notes.
- [x] T21. `docs/runbook-local.md` и `docs/runbook-local.ru.md`: перечень moderation-маршрутов.
- [x] T22. `docs/manual-scenarios-checklist.md`: сценарий ручной проверки группировки и пагинации.
- [x] T23. `openspec/specs/stage_1/service-architecture/04-external-scenarios-and-api-contracts.md`:
       контракт `?date=`, нового `/api/moderation/dates` и правила группы.
- [x] T24. `openspec/specs/service-spec-v1.md` §4.5: требования к дню материала, индексу дат,
       параметру `?date=` и поведению вкладки внесены в нормативный baseline.
       Причина: baseline — источник истины; изменения change'ей сводятся в него.
- [x] T25. `openspec/specs/glossary-identifiers-and-keys.md`: день материала редакционного стола
       описан рядом с разграничением `scheduled_post_date` и `scheduled_publish_at`.
- [x] T26. `openspec/specs/stage_1/service-architecture/web-mockup-stage1/WEB-SITE-DETAILED-DESCRIPTION.md`:
       навигатор дат в составе кабинета и оба маршрута в перечне модераторских методов.
- [x] T27. `openspec/specs/stage_1/service-architecture/03-mod-moderator-user.md`: правило загрузки
       очереди по одному дню в сценарии работы модератора.
- [x] T28. `docs/deployment/05-acceptance-ui.ru.md`: пункт приёмки по группировке и навигации,
       упоминание навигатора в шаге подготовки черновика.
       Заодно исправлено прежнее утверждение «черновик исчез из очереди» после публикации:
       `published` входит в состав ленты, поэтому материал остаётся в группе своего дня.
