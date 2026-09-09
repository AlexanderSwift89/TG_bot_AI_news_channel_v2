# Tasks: generation-tuning-presets-v1

## Отключённые идентификаторы DeepSeek

- [x] T1. Заменить `deepseek-chat` на `deepseek-v4-flash` в `app/config.py:106`, `.env`,
      `.env.example`, `.env.production.example`, `docs/deployment/04-content-providers.ru.md`,
      обоих `docs/runbook-local*.md` и `openspec/specs/service-spec-v1.md:478`.
      Причина: алиасы `deepseek-chat` и `deepseek-reasoner` отключены 24.07.2026. В `.env`
      установки стоят `CONTENT_PROVIDER=deepseek` и рабочий ключ, то есть каждый вызов DeepSeek
      возвращал ошибку, а текст молча писал офлайновый шаблон.
      Проверка: `tests/test_generation_profile.py::test_the_seeded_catalogue_carries_the_v4_ids_and_not_the_retired_aliases`.

- [x] T2. Не трогать `openspec/specs/stage_1/**`.
      Причина: это запись о том, что было сдано на первом этапе, а не действующая конфигурация;
      правка переписала бы историю.
      Проверка: ревью диффа.

## Модель предметной области

- [x] T3. Создать `app/generation_profile.py` по образцу `app/topic_plan.py`: `ParameterSpec`,
      `GenerationPreset`, `GenerationProfile`, `default_preset`, `parse_profile`,
      `serialize_profile`, `validate_profile_payload`.
      Причина: слой не должен знать ни про БД, ни про HTTP — ровно как план тематик.
      Проверка: `tests/test_generation_profile.py::test_a_corrupt_stored_profile_falls_back_instead_of_failing_startup`.

- [x] T4. Задать таблицу `TEXT_PARAMETER_SPECS` / `IMAGE_PARAMETER_SPECS` с границами, дефолтами
      и именем поля API. Дефолт есть только у `temperature` и равен 0.2.
      Причина: одна таблица правит и валидацией на сервере, и границами полей в консоли, и именем
      поля в теле запроса — три места, которые иначе расходятся.
      Проверка: `::test_a_parameter_the_moderator_never_touched_is_not_sent_at_all`,
      `::test_the_response_carries_the_bounds_the_console_renders_from`.

- [x] T5. Не включать `presence_penalty` и `frequency_penalty`.
      Причина: DeepSeek документирует их как более не поддерживаемые — параметр принимается и
      игнорируется, то есть ручка двигалась бы, ничего не меняя.
      Проверка: `::test_a_retired_penalty_is_refused_rather_than_quietly_ignored`.

- [x] T6. Дать `ParameterSpec` поле `api_parent` для вложенных полей.
      Причина: у DeepSeek `thinking.type` и `thinking.reasoning_effort` лежат внутри объекта;
      отправленные на верхнем уровне, они были бы проигнорированы.
      Проверка: `::test_a_preset_sends_each_network_only_its_own_parameters`.

- [x] T7. Ограничить число пресетов 25, длину названия 40 символами, проверять уникальность
      названия и идентификатора без учёта регистра, зарезервировать `default` и «Стандартный».
      Причина: требование заказчика на 25 пресетов; резерв — потому что `active_preset_id ==
      "default"` и есть состояние сброса.
      Проверка: `::test_the_twenty_sixth_preset_is_refused`,
      `::test_a_duplicate_name_and_a_duplicate_id_are_both_refused`,
      `::test_the_standard_preset_cannot_be_shadowed_by_a_saved_one`.

- [x] T7a. Валидировать числовой параметр по нижней границе того провайдера, который пресет
      реально называет (`content_provider`/`image_provider`), а не по объединению границ всех
      провайдеров сразу; то же — в консоли (`tuningEffectiveMinimum`) для атрибута `min`,
      текста подсказки и живой проверки.
      Причина: найдено при повторном ревью. `temperature: 0` у GigaChat не был отклонён ни
      сервером, ни консолью — валидация использовала самую мягкую границу среди всех сетей
      (0.0 у DeepSeek), хотя пресет уже указывает конкретную сеть. Значение сохранялось,
      активировалось и уходило в реальный запрос к GigaChat непроверенным; итог зависел от
      того, отклонит ли сама GigaChat, а не от валидации сервиса.
      Проверка: `tests/test_generation_profile.py::test_the_floor_actually_checked_is_the_one_the_chosen_network_enforces`,
      `tests/test_generation_profile_ui.py::test_the_shown_and_enforced_floor_matches_the_network_actually_selected`.

## Сборка тела запроса

- [x] T8. Вынести `build_chat_payload()` на уровень модуля рядом с `build_images_payload()`.
      Причина: `scripts/check_sources.py` собирал тело DeepSeek своей рукой и потому докладывал об
      исправном провайдере, неся отключённый идентификатор модели.
      Проверка: `::test_the_standard_preset_sends_the_body_this_service_always_sent`,
      `::test_the_smoke_test_and_the_service_build_the_same_text_body`.

- [x] T9. Добавить `build_images_payload()` необязательный третий аргумент `profile`.
      Причина: двухаргументный вызов из смоук-теста должен продолжать собирать сегодняшнее тело;
      второй сборщик был бы тем самым дрейфом, ради которого помощник вынесен на уровень модуля.
      Проверка: `::test_build_images_payload_still_takes_two_positional_arguments`.

- [x] T10. Не менять сигнатуру `_complete_text()`; профиль внедрять через
      `set_generation_profile()` рядом с `set_topic_catalogue()`.
      Причина: её вызывают позиционно в `tests/test_gigachat_oauth.py` и подменяют заглушками
      в нескольких тестовых модулях.
      Проверка: `python -m pytest tests/test_gigachat_oauth.py tests/test_llm_topic_selection.py -q`.

- [x] T11. Читать стиль обложки и предел длины промпта из пресета с откатом к `.env`.
      Причина: для модератора это параметры генерации изображения, хотя полями HTTP-запроса они
      не являются; разделение названо в `design.md`.
      Проверка: `tests/test_generation_profile.py` целиком.

## Хранение и сервис

- [x] T12. Ключ `generation_profile`, методы `_apply_stored_generation_profile`,
      `generation_profile`, `update_generation_profile`, `activate_generation_preset`,
      `reset_generation_profile`; мутаторы под `@synchronized`.
      Причина: образец блока плана тематик, `app/service.py:563-622`.
      Проверка: `::test_a_saved_profile_survives_a_restart`,
      `::test_resetting_removes_the_row_and_returns_to_the_standard_preset`.

- [x] T13. Активация пресета пишет провайдерские ключи через `_apply_preset_providers()`.
      Причина: пресет несёт сеть, но читаться она должна по-прежнему из одного места; стандартный
      пресет не задаёт сеть, поэтому сброс тюнинга не отменяет отдельно сделанный выбор сети.
      Проверка: `::test_activating_a_preset_moves_the_network_selection_with_it`.

- [x] T14. Проверять ключи при активации, а не при сохранении.
      Причина: пресет можно готовить заранее; переключиться на неработоспособный — нельзя.
      Проверка: `::test_activating_a_preset_without_credentials_is_refused`,
      `::test_a_preset_may_be_written_before_its_key_exists`.

- [x] T15. Писать в метаданные черновика `content_model`, `image_model`, `generation_preset`,
      `generation_preset_id`.
      Причина: после этой правки «какая модель это написала» перестало выводиться из `.env`.
      Проверка: `::test_a_draft_records_the_model_and_the_preset_that_produced_it`.

## Потерянная причина отказа

- [x] T16. Добавить `last_content_error` и `_last_completion_error`, заполнять на всех путях
      `_complete_text()`, где текста нет, и записывать в `metadata.content_generation_error`.
      Причина: `last_content_provider` был корректен (заранее `"local"`), но причина нигде не
      сохранялась — именно эта тишина скрывала отключённый идентификатор модели неделями.
      Проверка: `::test_a_network_that_answers_nothing_leaves_its_reason_behind`.

- [x] T17. Сбрасывать `content_generation_error` при пересборке дайджеста, дошедшей до сети.
      Причина: иначе прошлая неудача осталась бы рядом с телом, которое модель действительно
      написала.
      Проверка: `python -m pytest tests/test_weekly_digest.py -q`.

## API

- [x] T18. Пять маршрутов под `moderator_auth`: `GET/POST /api/moderation/generation/profile`,
      `POST .../profile/activate`, `POST .../profile/reset`,
      `POST /api/moderation/generation/models/refresh`.
      Причина: тот же гейт, что и у выбора провайдера, — это редакционная работа, не админская.
      Проверка: `::test_the_endpoints_require_a_moderator`,
      `tests/test_auth_matrix.py::test_the_gate_inventory_matches_the_recorded_shape`.

- [x] T19. Обновить счётчик `moderator_auth` в `tests/test_auth_matrix.py` с 58 до 63 и объяснить
      прибавку в комментарии.
      Причина: тест намеренно считает, а не перечисляет: новый маршрут попадает в корзину, а
      ревьюер подтверждает, что корзина та.
      Проверка: `tests/test_auth_matrix.py::test_the_gate_inventory_matches_the_recorded_shape`.

- [x] T20. Отдавать `parameter_specs`, `model_options` и `limits` в ответе `GET`.
      Причина: консоль не должна знать ни одной границы; иначе их две.
      Проверка: `::test_the_response_carries_the_bounds_the_console_renders_from`.

- [x] T21. `ValueError` из `validate_profile_payload()` отдавать как 422 с текстом дословно;
      нехватку ключей при активации — как 409 через `moderation_error_status()`.
      Причина: сообщения написаны по-русски специально для показа модератору.
      Проверка: `::test_an_invalid_profile_is_refused_with_422_and_the_russian_reason`,
      `::test_activating_an_unknown_preset_is_refused_with_422`.

- [x] T22. `serialize_provider_settings()` дополнить полями `active_preset`,
      `active_content_model`, `active_image_model` — только добавление.
      Причина: контракт запроса `POST /api/moderation/providers` не должен меняться.
      Проверка: `::test_the_provider_endpoint_still_answers_with_a_profile_saved`,
      `tests/test_provider_selection.py` целиком.

- [x] T23. `app/generation_models.py`: `GET /models` у DeepSeek и GigaChat, ничего не сохраняя,
      с картой ошибок по провайдерам и ответом 200 при частичной неудаче.
      Причина: одна недоступная сеть — не повод скрывать модели другой.
      Проверка: `::test_the_endpoints_require_a_moderator`.

- [x] T24. Адреса каталогов как отдельные настройки `DEEPSEEK_MODELS_URL` / `GIGACHAT_MODELS_URL`.
      Причина: у провайдеров разные префиксы (`/v1` против `/api/v1`), строковая операция над URL
      чата неверна для одного из них.
      Проверка: ревью `app/config.py`.

## Кабинет

- [x] T25. Кнопка «Тонкие настройки» и выбор пресета в карточке «Нейросети генерации», выше
      `#generateDraftBtn`.
      Причина: выбор модели решает, что использует следующий запуск, — там же, где выбор сети.
      Проверка: `tests/test_generation_profile_ui.py::test_the_desk_carries_the_fine_tuning_entry_point`,
      `tests/test_provider_selection.py::test_provider_controls_sit_in_the_editorial_desk_above_generate`.

- [x] T26. Диалог `#tuningDialog` на тех же классах, что диалог входа: `.auth-box`,
      `.auth-dialog-head`, `.auth-dialog-title`, `.auth-field`, `.auth-actions`.
      Причина: `c07b8f7` уже выкатывал диалог на несуществующем классе `auth-form`.
      Проверка: `tests/test_generation_profile_ui.py::test_the_dialog_is_built_like_the_sign_in_dialog`,
      `tests/test_surface_ui.py::test_every_styled_class_the_document_uses_actually_exists`.

- [x] T27. Поля параметров строить из `parameter_specs`, беря `min`/`max`/`step` оттуда; ни одной
      числовой границы в разметке.
      Причина: иначе у поля два потолка, и они разойдутся при первом изменении диапазона.
      Проверка: `::test_the_bounds_come_from_the_specs_and_never_from_the_markup`.

- [x] T28. Держать поля пресета доступными и при выбранном «Стандартном», а название оставлять
      пустым с подсказкой.
      Причина: найдено при живой проверке в браузере — при заблокированных полях и названии
      создать **первый** пресет было невозможно: «Сохранить как новый» требовало имени, а поле
      имени было отключено.
      Проверка: `tests/test_generation_profile_ui.py::test_the_standard_preset_cannot_be_edited_or_deleted_from_the_console`
      плюс ручной сценарий из `proposal.md`.

- [x] T29. Идентификатор пресета выводить из названия через существующий `slugifyTopic`.
      Причина: названия кириллические, а идентификатор обязан быть `^[a-z0-9_]{2,40}$`; спрашивать
      его отдельно — лишний вопрос к модератору.
      Проверка: ручной сценарий: «Ночной выпуск» → `nochnoi_vypusk`.

- [x] T30. Ключи `tuning.*` в обоих словарях `I18N`.
      Причина: паритет ключей закреплён тестом и падает на первом же пропуске.
      Проверка: `::test_every_tuning_label_is_translated`,
      `tests/test_bilingual_ui.py` целиком.

- [x] T31. Перечитывать профиль на всех переходах аутентификации рядом с `loadProviderSettings()`.
      Причина: иначе рядом с уже перезагруженным выбором сети осталось бы устаревшее имя пресета.
      Проверка: `::test_the_profile_is_reloaded_on_every_authentication_transition`.

## Документация

- [x] T32. Раздел про тонкие настройки в `docs/deployment/04-content-providers.ru.md` и `README.md`.
      Причина: подтип модели и пресеты — то, что оператор ищет в документации провайдеров.
      Проверка: ревью.

- [x] T33. Отметить в руководстве по развёртыванию, что `DEEPSEEK_MODEL` в развёрнутом `.env`
      нужно обновить вручную.
      Причина: `.env` не выкатывается вместе с кодом, а старое значение больше не резолвится.
      Проверка: ревью.
