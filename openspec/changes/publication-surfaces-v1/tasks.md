# Tasks: publication-surfaces-v1

## Хранение

- [x] T1. Добавить таблицы `surface_accounts`, `surface_publications`, `surface_content` в `init_schema()`.
      Причина: нумерованная миграция не нужна — `CREATE TABLE IF NOT EXISTS` идемпотентен, backfill отсутствует, «уже сделано» видно из схемы.
      Проверка: `tests/test_surface_publications.py`.
- [x] T2. Добавить индексы `idx_surface_publications_due` по `(state, scheduled_at)`, `idx_surface_publications_entity` и `idx_surface_content_entity` по `(entity_kind, entity_key)`.
      Причина: первый читается на каждом проходе цикла планировщика, остальные два — при каждом выборе черновика на столе.
- [x] T3. Реализовать `app/surface_secrets.py`: `seal()`, `unseal()`, `generate_key()`, `secret_hint()` на AES-GCM с AAD `kind:surface_id`.
      Проверка: `tests/test_surface_secrets.py` — в том числе то, что токен не читается в сохранённых байтах и что шифротекст нельзя переставить между строками.

## Порт адаптеров

- [x] T4. Объявить `SurfacePublisher`, `SurfacePayload`, `RenderedPost`, `PublicationReceipt`, `CredentialCheck` и декларативные `SURFACE_KINDS` в `app/surfaces/base.py`.
      Причина: форма учётных данных, валидация и лимиты адаптера читают одни и те же данные и не могут разойтись.
- [x] T5. Реализовать `TelegramPublisher`: `getMe`+`getChat` в `check`, `sendPhoto`/`sendMessage` в `publish`, `deleteMessage` в `retract`.
      Проверка: `tests/test_telegram_render.py`.
- [x] T6. Реализовать измерение подписи по видимому тексту в кодовых единицах UTF-16 (`visible_length`).
      Причина: Telegram считает текст после разбора сущностей, разметка в лимит не входит, а эмодзи вне BMP стоит два.
      Проверка: `::test_markup_does_not_count_against_the_caption_limit`, `::test_an_astral_emoji_counts_as_two_because_the_limit_is_utf16`.
- [x] T7. Реализовать `DzenPublisher` и сборку ленты: `build_item()`, `build_feed()`, `body_to_html()` через существующие `split_blocks()`/`is_subheading()` из `app/editorial_review.py`.
      Причина: разбор структуры уже есть и используется редакционным ревью; вторая реализация разошлась бы с первой.
      Проверка: `tests/test_dzen_feed.py`.
- [x] T8. Добавить `LocalPublisher` — фейк без сети, аналог `content_provider="local"`.
- [x] T9. Поднять `is_transient_error()` и `TRANSIENT_ERROR_MARKERS` из `app/content_generation.py` в `app/http_client.py`.
      Причина: генератор изображений и поверхности задают один вопрос об одних и тех же строках `short_error`; два списка HTTP-кодов разошлись бы.

## Сервисный слой

- [x] T10. Реализовать `SurfaceService` отдельным модулем, а не методами `AINewsService`.
      Причина: `app/service.py` — крупнейший модуль сервиса, а публикация на поверхность разделяет с генерацией черновика только рукоятку базы.
- [x] T11. Реализовать цикл «захват под замком → сеть вне замка → запись под замком» (`_claim`, `dispatch_one`, `_record_success`, `_record_failure`).
      Проверка: `tests/test_surface_dispatch.py::test_a_claim_can_only_be_won_once`, `::test_a_second_pass_does_not_deliver_it_again`.
- [x] T12. Реализовать `_release_expired_claims()`: прерванный захват уходит в `failed` с `next_attempt_at = NULL`.
      Причина: у Telegram нет ключа идемпотентности, автоповтор в половине случаев кладёт дубль в публичный канал.
      Проверка: `::test_an_interrupted_dispatch_stops_and_asks_for_a_human`.
- [x] T13. Реализовать повтор временных ошибок с экспоненциальной паузой и потолком `SURFACE_MAX_ATTEMPTS`; постоянные ошибки не повторять.
      Проверка: `::test_a_transient_failure_is_retried_after_a_delay`, `::test_a_permanent_failure_is_not_retried`, `::test_retries_stop_at_the_configured_ceiling`.
- [x] T14. Реализовать разрешение наследования в `build_payload()` — до вызова адаптера.
      Причина: адаптер не должен знать, что версии для поверхностей существуют.
      Проверка: `tests/test_surface_publications.py::test_an_override_replaces_the_body_and_clearing_it_restores_inheritance`.
- [x] T15. Реализовать `schedule_many()` — веер с общим моментом и раздельной доставкой.
      Проверка: `::test_the_fan_out_arms_every_surface_at_one_moment`, `tests/test_surface_dispatch.py::test_one_failing_surface_does_not_stop_another`.
- [x] T16. Реализовать `adapt()` через новый `ContentGenerator.adapt_for_surface()` с промптами под Telegram и Дзен; вызов модели — вне замка.
- [x] T17. Вызвать `dispatch_due()` из `SchedulerRuntime._loop`, **не** из `run_scheduler_tick()`.
      Причина: тик `@synchronized`; вызов изнутри держал бы `db.lock` на время каждого обращения к Telegram.
      Проверка: `tests/test_surface_lock_contention.py` — поведенчески и утверждением по исходному коду.

## Конфигурация

- [x] T18. Добавить `SURFACES_ENABLED`, `SURFACE_SECRET_KEY`, `SURFACE_CLAIM_LEASE_SECONDS`, `SURFACE_MAX_ATTEMPTS`, `SURFACE_RETRY_BASE_SECONDS`, `SURFACE_REQUEST_TIMEOUT_SECONDS`, `DZEN_FEED_MAX_ITEMS`, `PUBLIC_SITE_BASE_URL`.
- [x] T19. Дополнить `validate_production_hardening()`: при `surfaces_enabled` требовать валидный 32-байтный ключ и `https` в `public_api_base_url`.
      Причина: без ключа учётные данные негде запечатать, без https Telegram не скачает обложку. Отказ на старте дешевле отказа в момент сохранения формы.
      Проверка: `tests/test_surface_config.py`.
- [x] T20. Дополнить `production_warnings()` пустым `public_site_base_url` — это деградация, а не опасность, поэтому предупреждение, а не отказ.
- [x] T21. Добавить `cryptography>=44.0.0,<49` в `pyproject.toml` с верхней границей, как требуют остальные зависимости.

## API

- [x] T22. Маршруты учётных данных за `admin_auth`: `GET|POST|PATCH|DELETE /api/surfaces`, `POST /api/surfaces/{id}/check`.
      Проверка: `tests/test_surface_api.py::test_the_shared_token_can_publish_but_cannot_hold_the_credentials`.
- [x] T23. Маршруты публикации за `moderator_auth`: состояние, версия, адаптация, публикация/планирование, снятие плана и публикации, `POST /ops/surfaces/dispatch`.
- [x] T24. Никогда не возвращать секрет наружу — только `secret_hint`; отсутствующий `secrets` в запросе означает «оставить сохранённый».
      Проверка: `::test_the_token_never_comes_back_out_of_the_api`, `::test_editing_a_surface_without_sending_secrets_keeps_the_stored_token`.
- [x] T25. Вынести ленту и страницы публикаций в `app/api/feeds.py` по образцу `app/api/web.py`; аутентифицированные маршруты оставить внутри `build_app()`.
      Причина: вынос гейтов `moderator_auth`/`admin_auth` из замыкания — отдельный рефакторинг авторизации со своим риском.
- [x] T26. Реализовать `ETag` и `304` для ленты — Дзен читает её целиком каждые 2–5 минут.
- [x] T27. Обновить снимок инвентаря гейтов в `tests/test_auth_matrix.py` с объяснением каждой дельты.

## Кабинет

- [x] T28. Блок «Внешние поверхности» на редакционном столе по образцу `schedule-group`.
- [x] T29. Диалоги правки версии (со счётчиком знаков) и учётных данных (форма строится по описанию из API).
- [x] T29a. Собрать оба диалога на тех же классах, что и диалог входа: `.auth-box` — сетка и отступы, `.auth-dialog-title` — заголовок, `.auth-field` — пара «подпись + поле», включая поля, которые форма строит на лету.
      Причина: первая версия использовала `class="auth-form"`, которого нет в таблице стилей, и заголовок `.title` из карточек. Диалог получал нулевые отступы и никакой сетки: заголовок вылезал за 420 px, а подписи и поля наезжали друг на друга.
      Проверка: `tests/test_surface_ui.py::test_the_surface_dialogs_are_built_like_the_sign_in_dialog`, `::test_generated_credential_fields_are_wrapped_in_auth_field`.
- [x] T29b. Добавить проверку, что каждый класс, использованный в разметке и в скрипте, имеет правило в таблице стилей.
      Причина: у фронтенда нет ни сборки, ни линтера, и выдуманный класс не вызывает ошибки — он просто ничего не делает. Это обобщение дефекта из T29a.
      Проверка: `::test_every_styled_class_the_document_uses_actually_exists`.
- [x] T30. Карточка учётных данных в «Контроле выпуска» под существующим классом `.admin-only`.
      Причина: гейт по роли в кабинете уже есть; второй механизм был бы лишним.
- [x] T31. Подтверждение перед публикацией и снятием: обе видит аудитория, а удалить сообщение в Telegram можно только 48 часов.
- [x] T32. Ключи `surfaces.*` в обоих словарях; статические подписи без плейсхолдеров.
      Проверка: `tests/test_surface_ui.py`.

## Диагностируемость отказов

- [x] T37. Добавить `PATCH` и `DELETE` в `allow_methods` CORS.
      Причина: маршруты учётных данных — первые в сервисе, использующие эти методы. Метода нет в списке — preflight отклоняется, запрос не уходит вовсе, и кабинет показывает `Failed to fetch` без статуса, тела и строки в журнале.
      Проверка: `tests/test_surface_error_reporting.py::test_every_method_the_surface_routes_use_survives_preflight`.
- [x] T38. Ловить `SurfaceSecretError` в маршрутах поверхностей (`SURFACE_ERRORS`) и в местах мягкой деградации `feed_url()` / `dzen_account()`.
      Причина: он наследует `RuntimeError`, а не `SurfaceError` (модуль `surface_secrets` ниже уровнем и не импортирует пакет поверхностей). Из-за этого пустой `SURFACE_SECRET_KEY` уходил необработанным 500, а непрочитанный ключ ронял список поверхностей и ленту.
      Проверка: `::test_saving_without_a_key_answers_with_the_reason`, `::test_a_broken_key_does_not_take_the_surface_list_down`, `::test_the_dzen_feed_survives_an_unreadable_key`.
- [x] T39. Перехватывать необработанные исключения middleware, зарегистрированным до CORS.
      Причина: `ServerErrorMiddleware` стоит снаружи CORS, поэтому его 500 уходит без `Access-Control-Allow-Origin`. Кабинет живёт на другом домене — браузер отказывается показывать такой ответ, и любая необработанная ошибка в любом маршруте выглядит как `Failed to fetch`.
      Проверка: `::test_an_unhandled_error_still_reaches_the_browser_readable`.
- [x] T40. Сообщать о непригодном хранилище до ввода токена: `storage_ready` / `storage_problem` в `GET /api/surfaces`, блокировка формы в кабинете, предупреждение в журнале при старте.
      Причина: правило hardening про ключ действует только при `APP_ENV=production`; вне его администратор узнавал о проблеме после того, как уже ввёл токен бота.
      Проверка: `::test_the_console_is_told_before_a_token_is_typed`, `::test_a_configured_service_reports_storage_as_ready`.

- [x] T41. Закрыть форму учётных данных, пока хранилище не подтверждено рабочим: состояние стартует как `unloaded`, неудачная загрузка перерисовывает блокировку, и `openSurfaceAccountDialog()` отказывает сам, независимо от состояния кнопки.
      Причина: администратор дошёл до формы на установке без `SURFACE_SECRET_KEY` и ввёл в неё токен бота. Кнопка блокировалась только после первой удачной загрузки, а `catch` в `loadSurfaceAccounts()` глушил ошибку и оставлял разрешающее состояние.
      Проверка: `tests/test_surface_ui.py::test_the_credential_form_stays_shut_until_storage_is_known_to_work`.
- [x] T42. Показывать причину на языке кабинета и с указанием, что делать, — и в блоке, и в диалоге сохранения.
      Причина: сервер называет переменную, но не лекарство, и делает это по-английски внутри русского интерфейса.
      Проверка: `::test_the_blocked_message_is_localized_and_says_what_to_do`.
- [x] T43. Добавить `python -m app.surface_secrets`, печатающий готовый ключ.
      Причина: документированный `python -c "from app.surface_secrets import ..."` импортирует тот экземпляр пакета `app`, который первым окажется на пути; устаревшая копия в site-packages не содержит `surface_secrets` вовсе.
      Проверка: `tests/test_surface_secrets.py::test_the_module_prints_a_usable_key_when_run_as_a_command`.

- [x] T44. Свести запасной вариант публичного адреса в одно определение — `Settings.public_base_url` — и переписать предупреждение так, чтобы оно срабатывало только при полном отсутствии публичного адреса.
      Причина: правило требовало непустой `public_site_base_url` и утверждало, что иначе «лента Дзена не может быть построена». Обе половины неверны: адрес откатывается на домен API, а `validate_production_hardening` уже требует по нему `https`, когда поверхности включены. Поскольку `app/preflight.py` отклоняет деплой на любом предупреждении, эта ошибка заблокировала выкладку рабочей конфигурации (Вариант A из `07-surfaces.ru.md`) и отправила оператора искать несуществующую проблему.
      Проверка: `tests/test_surface_config.py::test_an_empty_reader_domain_does_not_block_a_deployment`, `::test_publications_stay_addressable_without_a_reader_domain`, `::test_production_refuses_only_when_no_origin_exists_at_all`.
- [x] T45. Писать в журнал при старте, на каком домене будут адресоваться публикации.
      Причина: пустой `PUBLIC_SITE_BASE_URL` молча означает «домен API», и именно этот выбор определяет, права на какой домен нужно подтверждать в Дзене. Несовпадение Дзен не сообщает — он просто выбрасывает материалы.

- [x] T46. Добавить `TELEGRAM_PROXY_URL` и `TELEGRAM_API_BASE_URL`, действующие только на вызовы Bot API; провести необязательный `proxy` через `app/http_client.py`.
      Причина: Telegram недоступен с сетей, где работает сервис (`Errno 101`). Глобальный `HTTPS_PROXY` решил бы это ценой увода всего остального исходящего трафика — включая ключи DeepSeek, GigaChat, Alice AI ART и Yandex ID — через чужой узел ради сервисов, которые не заблокированы.
      Проверка: `tests/test_telegram_egress.py`, в том числе `::test_the_proxy_is_not_applied_to_anything_but_telegram`.
- [x] T47. Требовать `https` в `telegram_api_base_url` в production и НЕ требовать его в `telegram_proxy_url`.
      Причина: у первого TLS завершается на указанном хосте, и токен бота приходит к нему открытым; у второго urllib открывает `CONNECT`, и TLS идёт сквозным образом до Telegram.
      Проверка: `::test_production_refuses_a_plaintext_api_host`, `::test_a_plaintext_proxy_is_accepted_in_production`.

## Развёртывание и документация

- [x] T33. Открыть `/feeds/*` и `/news/*` в `deploy/Caddyfile`; остальной домен API остаётся `noindex`.
      Причина: лента под `noindex` читается, но материалы из неё Дзен выбрасывает молча.
- [x] T34. Добавить проверки исключения в `deploy/smoke-test.sh`.
- [x] T35. Написать `docs/deployment/07-surfaces.ru.md` — ручная настройка от бота до подключения ленты; внести в индекс `docs/deployment/README.md`.
- [x] T36. Описать поверхности в `README.md` и в `.env.example` / `.env.production.example`.
- [x] T36a. Описать разбор `Failed to fetch` в `docs/deployment/07-surfaces.ru.md` и оговорить, что требование ключа проверяется только в production.

## Открытые вопросы

- [x] O1. Синтаксис `deploy/Caddyfile` проверен деплоем: Caddyfile развёрнут в production и обслуживает MAX (обложки по HTTPS, `52fbe5d`). Закрыто ревью 2026-09-18.
- [ ] O2. *(перенесено: «Подключение Дзена — решение владельца, Stage 1.2 или позже»; не задача change — ревью 2026-09-18, 02-1.1-04)* Подтверждение прав на домен в Дзене и набор 10 подписчиков — внешние предусловия, выполняются владельцем канала.
- [x] O3. Поверхности для недельного дайджеста: модель данных здесь; кабинет и адаптация сделаны в `messenger-post-format-v1` (T8, `createSurfacePanel` для поста и дайджеста) и `desk-publication-reliability-v1` (T5, постановка адаптации дайджеста в очередь). Здесь была non-goal; закрыто ревью 2026-09-18 (02-1.1-03, 04-1.1-06).
