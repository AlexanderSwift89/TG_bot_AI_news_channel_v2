# service-v1 Specification Delta: alice-ai-art-images-api-v1

## Статус и границы

Требования ниже проверяются автотестами `tests/test_edge_cases.py` и `tests/test_provider_selection.py`, а контракт внешнего API — командой `python scripts/check_sources.py` на живом ключе. Change заменяет транспорт генерации изображения и не отменяет ни одного требования к промпт-конвейеру, обязательности обложки, наследованию обложки при `regenerate` и подписи `generated_by`.

## MODIFIED Requirements

### Requirement: Генерация обложки
Система SHALL генерировать обложку одним синхронным вызовом OpenAI-совместимого Images API Yandex AI Studio.

#### Scenario: Успешная генерация
- **WHEN** выбран image provider `yandexart` и получен image prompt от текстовой модели
- **THEN** сервис выполняет один `POST` на `yandex_art_images_url` с телом `{model, prompt, n, response_format, size}`, где `model` имеет вид `art://<folder_id>/<yandex_art_model>`
- **AND** изображение приходит в том же ответе как `data[0].b64_json`
- **AND** операция не создаётся и не опрашивается

#### Scenario: Размер не задан
- **WHEN** `yandex_art_image_size` пуст
- **THEN** поле `size` в теле запроса отсутствует и размер остаётся на усмотрение модели

#### Scenario: Media type сохраняемой обложки
- **WHEN** ответ содержит base64-изображение
- **THEN** media type data URI определяется по сигнатуре декодированных байтов, а не предполагается
- **AND** для Alice AI ART это даёт `data:image/jpeg;base64,...`

#### Scenario: Транзиентная ошибка
- **WHEN** запрос завершился кодом 408, 425, 429 или 5xx либо транспортной ошибкой
- **THEN** сервис повторяет его один раз
- **AND** отказ по существу (400, 401) не повторяется, а его текст попадает в `last_image_error`

#### Scenario: Ответ без изображения
- **WHEN** ответ получен, но изображение из него не извлекается
- **THEN** `last_image_error` заполняется, обложка не создаётся, и локальная заглушка не подставляется

### Requirement: Выбор image provider в режиме `auto`
Система SHALL выбирать внешний image provider в режиме `auto` только при наличии полных учётных данных.

#### Scenario: Ключ без каталога
- **WHEN** `image_provider="auto"`, `yandex_art_api_key` задан, а `yandex_art_folder_id` пуст
- **THEN** выбирается `local`
- **AND** причина в том, что каталог — половина URI `art://<folder>/<model>`, и без него внешний провайдер не может отработать ни разу

## ADDED Requirements

### Requirement: Аварийный откат на асинхронный контракт
Система SHALL сохранять доступ к прежнему асинхронному API до даты его отключения.

#### Scenario: Переключение режима
- **WHEN** `yandex_art_api_mode="legacy_async"`
- **THEN** сервис использует прежний контракт: `POST` на `yandex_art_base_url` с телом `{modelUri, generationOptions, messages}`, модель берётся из `yandex_art_legacy_model`, а операция опрашивается на `yandex_art_operations_url`
- **AND** переключение не требует других изменений конфигурации

#### Scenario: Срок жизни отката
- **WHEN** наступает 2026-09-07
- **THEN** режим `legacy_async` и все читаемые им настройки подлежат удалению, поскольку Yandex AI Studio отключает и модель `yandex-art`, и асинхронный API генерации изображений

### Requirement: Проверка контракта image provider без генерации черновика
Система SHALL предоставлять способ проверить фактический запрос к image provider на живом ключе.

#### Scenario: Смоук-тест
- **WHEN** выполняется `python scripts/check_sources.py`
- **THEN** запрос строится теми же функциями, что и рантайм-вызов, и печатаются эндпоинт, модель и размер полученного изображения
- **AND** при ошибке печатается тело ответа провайдера, а `404` указывает на неверный `yandex_art_images_url`
