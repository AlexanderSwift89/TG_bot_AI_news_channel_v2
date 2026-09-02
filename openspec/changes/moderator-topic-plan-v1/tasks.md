# Tasks: moderator-topic-plan-v1

## Домен плана

- [x] T1. Ввести `app/topic_plan.py`: `TopicDefinition`, `TopicPlan`, `default_plan()`,
      `parse_plan()`, `serialize_plan()`, `validate_plan_payload()`, `weekday_options()`.
      Причина: правила плана не зависят ни от БД, ни от HTTP, и одно место валидации
      избавляет от второй формулировки тех же правил на клиенте и в сервисе.
      Проверка: `tests/test_topic_plan.py::test_an_invalid_plan_is_rejected_with_a_readable_reason`,
      `::test_keywords_are_trimmed_and_deduplicated`.
- [x] T2. `TopicPlan.topic_for_weekday()` клампит субботу на пятницу тем же `min(weekday, 4)`,
      каким позиционное отображение клампило её на `DAILY_TOPICS[-1]`.
      Причина: суббота — производное поведение, а не настройка дня, который планировщик пропускает.
      Проверка: `::test_saturday_still_reuses_the_last_weekday_topic`.
- [x] T3. `TopicPlan.label()` отвечает каскадом план → встроенная таблица → слаг.
      Причина: регенерация старого черновика берёт тему из его `metadata`, и рубрика,
      удалённая после публикации, не должна ронять прогон.
      Проверка: `::test_a_topic_missing_from_the_plan_still_renders`.
- [x] T4. `parse_plan()` возвращает план из конфигурации на неразбираемом значении, а не
      исключение. Причина: испорченная строка не должна ронять старт сервиса.
      Проверка: `::test_a_corrupt_stored_plan_falls_back_instead_of_failing_startup`.

## Хранение

- [x] T5. Ключ `TOPIC_PLAN_SETTING_KEY = "topic_plan"` в существующей `runtime_settings`.
      Причина: таблица уже обслуживает выбор провайдеров и уже несёт `updated_at` / `updated_by`,
      поэтому журнал изменений плана не требует ни новой таблицы, ни миграции.
      Проверка: `::test_the_plan_records_who_saved_it_and_when`.
- [x] T6. `_apply_stored_topic_plan()` вызывается в `AINewsService.__init__` следом за
      `_apply_stored_provider_settings()` и после каждого сохранения.
      Причина: восстановление после рестарта — тот же сценарий, ради которого существует
      загрузка провайдеров. Проверка: `::test_a_saved_plan_survives_a_restart`.
- [x] T7. `topic_plan()`, `update_topic_plan()`, `reset_topic_plan()` — зеркало
      `provider_settings()` / `update_provider_settings()`, изменяющие методы под `@synchronized`.
      Проверка: `::test_resetting_returns_to_the_configured_topics`,
      `::test_an_invalid_plan_never_replaces_the_working_one`.

## Применение плана

- [x] T8. `resolve_topic_for_date()` берёт тему из плана вместо позиции в `DAILY_TOPICS`.
      Проверка: `::test_weekday_topics_are_unchanged_without_a_saved_plan`,
      `::test_a_saved_plan_drives_topic_selection`.
- [x] T9. `ContentGenerator.set_topic_catalogue()`, `topic_label()`, `topic_keywords()`;
      внутренние обращения к `topic_label(topic)` и `settings.topic_keywords` переведены на них.
      Причина: через эту точку уже проходят промпт поста, редакционное ревью, промпт обложки
      и путь «нет источников» — править их по отдельности не требуется.
      Проверка: `::test_an_empty_english_name_falls_back_to_the_russian_one`.
- [x] T10. `_build_gnews_query_for_topic()` берёт ключевые слова из каталога, фолбэк на
      `GNEWS_QUERY` сохранён. Проверка: `::test_the_gnews_query_is_built_from_the_moderator_keywords`,
      `::test_a_topic_without_keywords_falls_back_to_the_configured_query`.
- [x] T11. `_select_indices_via_llm()` отправляет название рубрики и её ключевые слова вместо
      слага. Причина: для рубрики, которую называет модератор, идентификатор ничего не сообщает
      модели, выносящей суждение о релевантности.
- [x] T12. Метки в `metadata_json` черновика пишутся через каталог.
      Причина: это и есть механизм «со следующей генерации» — прошлое остаётся неизменяемым.
      Проверка: `::test_a_generated_draft_carries_the_moderator_labels`,
      `::test_renaming_a_topic_does_not_rewrite_existing_material`.

## API

- [x] T13. `TopicDefinitionRequest`, `TopicPlanRequest`; `GET`/`POST /api/moderation/topics` и
      `POST /api/moderation/topics/reset` под `Depends(moderator_auth)`.
      План заменяется целиком, а не патчится по полям: расписание и справочник обязаны быть
      согласованы, и частичное обновление позволило бы удалить рубрику запросом, который
      одновременно оставляет день указывающим на неё.
      Проверка: `::test_the_topics_endpoints_require_a_moderator`,
      `::test_saving_a_plan_over_http_returns_the_stored_revision`,
      `::test_an_invalid_plan_is_refused_with_422`.
- [x] T14. Ответ несёт `weekdays` / `weekdays_en`, чтобы кабинет не хардкодил названия дней.
      Проверка: `::test_the_response_carries_the_weekday_rows_the_console_renders`.

## Кабинет

- [x] T15. Вкладка `tab-topics` / `section#topics` с классом `restricted`.
      Причина: редактор — N карточек по четыре поля плюс пять `<select>`, в колонку
      редакционного стола рядом с панелью провайдеров он не помещается; `restricted` уже
      обслуживается `activateTab()`.
      Проверка: `::test_the_topics_tab_is_restricted_to_the_moderator`.
- [x] T16. Рабочая копия плана мутируется на месте обработчиками полей; перерисовываются
      только `<select>` расписания. Причина: перерисовка строки на каждом нажатии клавиши
      увела бы фокус из поля, в котором печатают.
- [x] T17. Идентификатор — редактируемое поле с подсказкой об ограничениях, пока рубрика не
      сохранена, и read-only после. Транслитерация названия остаётся значением по умолчанию
      и отключается, как только модератор напечатал идентификатор сам (`row.slug_touched`).
      Кабинет повторяет `SLUG_PATTERN`/`RESERVED_SLUGS` и блокирует сохранение плана с
      ошибочным идентификатором; нормализация регистра — по уходу из поля, чтобы не уводить
      каретку. Причина: идентификатор выбирает модератор, но после сохранения под ним
      числится материал.
- [x] T18. Удаление рубрики, занятой днём недели, блокируется с сообщением, называющим дни.
      Причина: молчаливое переназначение дня было бы редакционным решением за модератора.
- [x] T19. Ключи `data-i18n` добавлены в оба блока `I18N`; план перезагружается на всех трёх
      переходах авторизации, как настройки провайдеров.
      Проверка: `::test_every_topic_label_is_translated`,
      `::test_the_console_talks_to_the_topics_endpoints`.

## Документация

- [x] T20. Раздел README «Topic configuration» переписан: `.env` — посевное значение, действует
      сохранённый план. Прежняя формулировка «positional and fixed» больше не верна.
