# Tasks: max-surface-v1

## Клиент

- [x] T1. Добавить `delete_json` (и при необходимости `delete_bytes`) в `app/http_client.py` без изменения поведения GET/POST.
      Проверка: `tests/test_max_api.py` — retract вызывает DELETE; `tests/test_http_client_tls.py` без регрессий.

## Адаптер

- [x] T2. Объявить `MAX_SPEC` в `SURFACE_KINDS`: `kind=max`, `delivery=push`, `body_limit=4000`, `adapt_budget=3600`, секрет `bot_token`, конфиг `chat_id`, `retract_window_hours=24`.
      Проверка: `tests/test_surface_api.py::test_the_credential_form_is_described_by_the_api`.
- [x] T3. Реализовать `MaxPublisher` в `app/surfaces/max.py`: `check` / `render` / `publish` / `retract`.
      Токен только в `Authorization`, `chat_id` только целое, обложка через `payload.url`, `format=html`, `allow_insecure_retry=True`.
      Проверка: `tests/test_max_render.py`, `tests/test_max_api.py`.
- [x] T4. Зарегистрировать вид в `build_publisher`.
- [x] T5. Подмешать `max_api_base_url` в `_publisher()` из settings, не из формы.
      Проверка: `tests/test_max_egress.py`.

## Конфигурация и адаптация

- [x] T6. Добавить `max_api_base_url` в `Settings`; в production при `surfaces_enabled` требовать `https://`.
      Проверка: `tests/test_max_egress.py`, `tests/test_surface_config.py`.
- [x] T7. Добавить `MAX_ADAPT_SYSTEM_PROMPT` и ключ `"max"` в `adapt_for_surface`.
      Проверка: unit на `surface_kind="max"`; неизвестный kind по-прежнему ошибка.
- [x] T8. Дописать `MAX_API_BASE_URL` в `.env.example` и `.env.production.example`.

## Тесты

- [x] T9. `tests/test_max_render.py` — заголовок, экранирование, источники, лимит 4000, отказ over_budget, обложка в RenderedPost.
- [x] T10. `tests/test_max_api.py` — Authorization, токен не в URL, chat_id в query, mid/url в квитанции, нечисловой id без сети, 429 transient, 401 permanent, retract и окно 24 ч.
- [x] T11. `tests/test_max_egress.py` — хост из settings; production отвергает `http://`; insecure retry у адаптера.
- [x] T12. Обновить `set(by_kind)` в `tests/test_surface_api.py`. Инвентарь гейтов не менять.

## Документация

- [x] T13. README: MAX как третья поверхность, лимит 4000, числовой chat_id, TLS Минцифры.
- [x] T14. `docs/deployment/07-surfaces.ru.md`: онбординг бота MAX, права в канале, как узнать chat_id, `MAX_API_BASE_URL`.
- [x] T15. Одна строка приёмки в `docs/deployment/05-acceptance-ui.ru.md`.
- [x] T16. Отдельный документ ручной настройки MAX: `docs/deployment/08-max-surface-manual.ru.md`;
      ссылки из 07, README, индекса деплоя. Сохранение `@имени` отклоняется на `save_account`.
