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

## UI/UX: собственная прокрутка правой колонки

- [x] T29. Ограничить `aside.card` высотой окна (`calc(100dvh - 40px)` с `vh`-фолбэком) и дать ей
       `overflow-y: auto`.
       Причина: sticky-колонка выше окна перестаёт двигаться, как только прилипнет, поэтому её
       нижняя часть — а на редакционном столе это сама очередь проверки — недостижима при любой
       прокрутке страницы. Замерено до правки: колонка 1368px в окне 720px, очередь на отметке
       971px, то есть за пределами экрана на всём диапазоне прокрутки.
       Проверка: `tests/test_sidebar_independent_scroll.py::test_the_sidebar_is_bounded_by_the_viewport`,
       `::test_the_sidebar_carries_its_own_scrollbar`,
       `::test_the_viewport_unit_fallback_comes_before_the_dynamic_one`.
- [x] T30. Добавить `overscroll-behavior: contain` колонке и вложенному списку дат.
       Причина: две прокрутки должны быть независимы — достижение края одной не должно
       передавать жест другой.
       Проверка: `::test_the_sidebar_does_not_hand_its_scroll_back_to_the_page`,
       `::test_the_date_list_contains_its_own_overscroll`.
- [x] T31. Добавить `scrollbar-gutter: stable`.
       Причина: без резерва под полосу прокрутки колонка сдвигается вбок при переходе на день
       с меньшим числом материалов.
- [x] T32. Сделать потолок списка дат `min(210px, 28vh)`.
       Причина: на невысоком экране фиксированные 210px съедали бы заметную долю колонки, а сам
       потолок нужен, чтобы список из сотен дней не отодвигал очередь вниз.
       Проверка: `::test_the_date_list_stays_capped_so_the_queue_is_never_pushed_away`.
- [x] T33. Снимать ограничение в брейкпоинте `@media (max-width: 1100px)`: `position: static`,
       `max-height: none`, `overflow: visible`.
       Причина: в одноколоночной раскладке колонка стоит под основной карточкой и должна расти
       вместе со страницей, а не запирать содержимое в коробке высотой с окно.
       Проверка: `::test_the_single_column_layout_releases_the_sidebar`,
       `::test_the_release_lives_in_the_same_breakpoint_that_unsticks_the_column`.

## UI/UX: надёжный выбор дня в списке дат

- [x] T35. Фиксировать выбор дня по `pointerdown`, а не по `click`.
       Причина: строка, обрезанная краем списка, при нажатии получает фокус, браузер прокручивает
       её в видимую область, и она уходит из-под указателя до отпускания кнопки — `click` не
       возникает вовсе, и день молча не открывается. Замерено: при обрезке до 3-12px фокус сдвигал
       список на 22-31px, то есть заведомо больше видимой части строки.
       Проверка: `tests/test_desk_date_grouping.py::test_picking_a_day_commits_on_the_press_not_on_the_click`.
- [x] T36. Оставить обработчик `click` для активаций без нажатия указателя.
       Причина: Enter с клавиатуры, вспомогательные технологии и программный вызов приходят
       только как `click`.
       Проверка: `::test_picking_a_day_still_works_without_a_pointer_press`.
- [x] T37. Не обрабатывать одно нажатие дважды: мышь доставляет и `pointerdown`, и следующий за
       ним `click`.
       Проверка: `::test_one_press_does_not_load_the_day_twice`.
- [x] T38. Перевести список дат на делегирование на самом контейнере вместо обработчика на каждой
       строке; удалить неиспользуемый `deskDateEntry()`.
       Причина: строки пересоздаются при каждом рендере.
       Проверка: `::test_the_date_rows_are_wired_through_the_list_not_one_by_one`.
- [x] T39. Прокручивать список дат целыми строками (`scroll-snap-type: y mandatory`,
       `scroll-snap-align: start`).
       Причина: список не должен останавливаться так, чтобы строка оставалась обрезанной до
       нескольких пикселей — именно это состояние и делало нажатие ненадёжным.
       Проверка: `::test_the_date_list_scrolls_by_whole_rows`.
- [x] T40. Повторный выбор уже открытого дня перезагружает его вместо молчаливого выхода.
       Причина: беззвучный no-op неотличим от сломанного контрола и не оставляет выхода, если
       предыдущая загрузка этого же дня не удалась.
       Проверка: `::test_repicking_the_open_day_reloads_it_instead_of_doing_nothing`.

## Согласованность счётчиков дня

- [x] T42. Перезагружать индекс дат вместе с лентой в `selectDeskDate()`
       (`Promise.all([loadDeskDates(), loadPendingDrafts()])`).
       Причина: раньше при смене дня обновлялась только лента, и чип продолжал показывать
       счётчик того момента, когда индекс загружали в последний раз. Любое изменение извне —
       второй модератор, планировщик, API-клиент — попадало в список постов, но не в счётчик:
       воспроизведено как «1 мат.» на чипе против двух строк в ленте. `/api/moderation/dates`
       для того и сделан дешёвым, чтобы его можно было обновлять при каждом переключении.
       Проверка: `tests/test_desk_date_grouping.py::test_switching_day_refreshes_the_counters_with_the_queue`.
- [x] T43. Не рисовать день, который не удалось загрузить, как пустой: ввести `deskDayError`,
       показывать `desk.dayLoadFailed` и не выводить счётчик в заголовке группы.
       Причина: проглоченная ошибка давала ровно то же расхождение — чип считает материалы,
       которые сервер действительно хранит, а список утверждает, что день пуст.
       Проверка: `::test_a_day_that_could_not_be_read_is_not_drawn_as_an_empty_one`,
       `::test_the_day_header_quotes_no_count_when_the_day_failed_to_load`.
- [x] T44. Добавить ключ `desk.dayLoadFailed` в оба словаря `I18N`; сбрасывать `deskDayError`
       при выходе модератора и при успешной загрузке.
       Проверка: `::test_both_editions_carry_the_failed_day_message`.
- [x] T45. Запускать node-скрипты UI-тестов из файла, а не через `node -e`.
       Причина: скрипт несёт целые куски `index.html` вместе со словарями перевода, а длина
       командной строки ограничена (32 KiB в Windows). Двух новых строк словаря хватило, чтобы
       `tests/test_source_links_ui.py` упал с `WinError 206` — это свойство обвязки, а не кода,
       который она проверяет. Затронуты `tests/test_source_links_ui.py` и `tests/test_share_ui.py`.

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
- [x] T46. Описать согласованность счётчиков и поведение при неудачной загрузке дня:
       `README.md`, `openspec/specs/service-spec-v1.md` §4.5, спека-дельта change'а,
       пункт приёмки и сценарии 7b/7c ручной проверки.
- [x] T41. Описать выбор дня по нажатию, прокрутку списка целыми строками и перезагрузку
       уже открытого дня: `README.md`, `openspec/specs/service-spec-v1.md` §4.5, спека-дельта
       change'а, пункт приёмки и сценарий ручной проверки.
- [x] T34. Описать собственную прокрутку правой колонки: `README.md` (раздел Notes),
       `openspec/specs/service-spec-v1.md` §4.5, `WEB-SITE-DETAILED-DESCRIPTION.md`,
       пункт приёмки в `docs/deployment/05-acceptance-ui.ru.md` и сценарий ручной проверки
       в `docs/manual-scenarios-checklist.md`.
