# Tasks: generation-preset-independence-v1

## 1. Модель пресета

- [x] 1.1 Добавить `apply_text` и `apply_image` в `GenerationPreset`, сериализацию и разбор; отсутствующий ключ = `true`.
- [x] 1.2 `effective_text_preset()` / `effective_image_preset()`: при ложном флаге или стандартном пресете возвращать `default_preset()`.
- [x] 1.3 `_apply_preset_providers()` пишет и проверяет ключ только у применяемого движка; активация без ключа применяемого движка — 409.

## 2. Сборка запросов и проверка

- [x] 2.1 `build_chat_payload` / `_complete_text`: structured kinds используют стандартный sampling, авторские — эффективный текстовый пресет.
- [x] 2.2 `build_images_payload` и стиль/лимит промпта читают эффективный image-пресет.
- [x] 2.3 Авторский kind с `thinking=enabled` использует таймаут обложки; editorial остаётся на 40 с.
- [x] 2.4 Отдать `content_generation_error` в JSON черновика и дайджеста.

## 3. Кабинет

- [x] 3.1 Тумблеры «оставить стандартные» в секциях Текст / Изображение; disabled-поля; предупреждение при обоих false и при local+apply_text.
- [x] 3.2 Подсказка на карточке провайдеров, какую сторону пресет меняет.
- [x] 3.3 Пустой блок проверки объясняет local и отказ сети; история решений через i18n.

## 4. Тесты и документация

- [x] 4.1 Тесты флагов, частичной активации, structured sampling, видимого пропуска проверки, UI и i18n.
- [x] 4.2 README, `docs/deployment/04-content-providers.ru.md`, сценарий приёмки в `05-acceptance-ui.ru.md`.
- [x] 4.3 `python -m pytest tests/test_generation_profile.py tests/test_generation_profile_ui.py tests/test_editorial_review.py tests/test_editorial_review_ui.py tests/test_bilingual_ui.py -q` проходит. Отдельного деплоя Yandex Cloud и нового CI-workflow нет: GitHub Actions уже гоняет pytest.
