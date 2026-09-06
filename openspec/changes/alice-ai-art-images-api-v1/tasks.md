# Tasks: alice-ai-art-images-api-v1

## Конфигурация

- [x] T1. Добавить `yandex_art_api_mode` (`images|legacy_async`, по умолчанию `images`), `yandex_art_images_url`, `yandex_art_image_size`, `yandex_art_request_timeout_seconds`; сменить `yandex_art_model` на `aliceai-image-art-3.0`.
- [x] T2. Вынести старую модель в `yandex_art_legacy_model`, чтобы откат был одной строкой `.env`, а не двумя согласованными правками.
- [x] T3. Обновить `.env.example` и `.env.production.example` с пометкой о дате отключения и о том, что `legacy_async` работает только до неё.

## Транспорт

- [x] T4. Превратить `_generate_image_via_yandexart` в диспетчер по `yandex_art_api_mode`, сохранив имя как шов для сервиса и тестов.
      Проверка: `tests/test_edge_cases.py::test_legacy_async_mode_uses_llm_operations_host`.
- [x] T5. Добавить `build_images_payload` и `build_images_headers` на уровне модуля и `_generate_image_via_images_api` — один синхронный `POST`, без опроса операции.
      Проверка: `::test_images_api_posts_once_to_the_openai_compatible_endpoint`, `::test_images_api_omits_size_when_it_is_not_configured`.
- [x] T6. Переименовать старое тело в `_generate_image_via_legacy_async` и перевести его на `yandex_art_legacy_model`.
- [x] T7. Определять media type data URI по сигнатуре декодированных байтов вместо хардкода `image/png`.
      Причина: у Images API нет поля `mimeType`, а Alice AI ART возвращает JPEG — подтверждено на живом ключе (`output_format: jpeg`, байты `ffd8ffe0`).
      Проверка: `::test_images_api_labels_the_data_uri_from_the_actual_bytes`.
- [x] T8. Повторять запрос один раз на транзиентной ошибке (408/425/429/5xx, транспорт) и не повторять отказ по существу.
      Проверка: `::test_images_api_retries_once_on_a_transient_error`, `::test_images_api_does_not_retry_a_rejected_request`.
- [x] T9. Привести `resolve_image_provider` к `image_provider_available`: `auto` требует и каталог, а не только ключ.
      Проверка: `tests/test_provider_selection.py::test_auto_image_provider_needs_the_folder_id_not_just_the_key`.

## Смоук-тест и подпись

- [x] T10. Переписать блок генерации изображения в `scripts/check_sources.py` на общие с рантаймом `build_images_payload`/`build_images_headers`; печатать эндпоинт, модель и размер полученного изображения, а при `404`/`400` — тело ошибки.
- [x] T11. Сменить `PROVIDER_LABELS["yandexart"]` на `Alice AI ART` и обновить строки UI и тесты подписи.
      Проверка: `tests/test_provider_selection.py::test_generated_by_label_matches_the_public_subtitle_format`.

## Проверка контракта

- [x] T12. Подтвердить контракт на живом ключе до 07.09.2026: `POST https://ai.api.cloud.yandex.net/v1/images/generations` → `HTTP 200`, `data[0].b64_json`, `output_format: jpeg`. Тело `{model, prompt, n, response_format, size}` принято без изменений, авторизация `Api-Key` работает.
- [x] T13. Прогнать полную сюиту: 837 тестов зелёные.

## Документация

- [x] T14. Переписать фактические утверждения о контракте: `README.md`, оба runbook'а, `docs/deployment/04-content-providers.ru.md` (раздел 5 + порядок миграции на сервере), `docs/manual-scenarios-checklist.md`, `openspec/specs/service-spec-v1.md`, `openspec/specs/stage_1/service-architecture/04-external-scenarios-and-api-contracts.md` (раздел 4 — контракт `IMG`), `service-architecture-stage1.md`, `01-app-ai-news-web-service.md`, `openspec/config.yaml`.
- [x] T15. Переименовать провайдера в живой документации `YandexART` -> `Alice AI ART` (16 файлов), сохранив машинный идентификатор `yandexart` в payload'ах, `.env` и примерах API. Frozen-записи в `openspec/changes/` и упоминание прежней модели в описании самой миграции не трогать.
- [x] T16. Обновить ссылки на документацию провайдера с отключаемой `foundation-models/concepts/yandexart/` на `https://aistudio.yandex.ru/docs/ru/ai-studio/concepts/generation/` (проверено, страница существует и подтверждает доступ к Alice AI ART через OpenAI-совместимый Images API).

## Осталось сделать вне этого change

- [x] T17a. Обновить `YANDEX_ART_MODEL` в локальном `.env` — старое значение переопределяло новое умолчание.
- [x] T17b. То же в `/opt/signal-desk/.env` на проде, затем прогнать там `python scripts/check_sources.py`.
      Подтверждено владельцем 06.09.2026: на проде `YANDEX_ART_MODEL=aliceai-image-art-3.0`.
- [x] T18. После подтверждения на проде удалить ветку `legacy_async` целиком: `_generate_image_via_legacy_async`, `_poll_yandex_operation`, настройки `yandex_art_base_url` / `yandex_art_operations_url` / `yandex_art_legacy_model` / `yandex_art_poll_*`, легаси-ветку смоук-теста, `test_legacy_async_mode_uses_llm_operations_host` и присвоение `last_image_error` внутри `_get_json`.
      Выполнено. Три уточнения к исходному перечню, найденные при удалении:
      1. `_fit_yandex_prompt` лежал **между** двумя удаляемыми функциями и жив — вызывается на пути `images`. Удаление диапазоном строк снесло бы его и сломало генерацию всех обложек; удаляли пофункционально.
      2. `_get_json` умирал целиком, а не только строкой `last_image_error`: его единственным вызывающим был `_poll_yandex_operation`. Вместе с ним убран `get_json` из импорта `app/content_generation.py`.
      3. Легаси-ветки в `deploy/smoke-test.sh` не существовало — она была в `scripts/check_sources.py`. Упоминания `YANDEX_*` в смоук-тесте относятся к `YANDEX_LOGIN_ENABLED` и не связаны с генерацией изображений.
      Дополнительно удалён сам селектор `yandex_art_api_mode`: режим остался один. Старая строка в развёрнутом `.env` игнорируется благодаря `extra="ignore"`.
