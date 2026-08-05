# Локальный Runbook и диагностика

Этот runbook описывает полный локальный цикл для `ai-news-web-service` Stage 1 MVP: подготовка окружения, запуск, проверка, диагностика и типовые сбои.

Значения по умолчанию:
- Web UI: `http://127.0.0.1:8000/`
- API: `http://127.0.0.1:8000`
- Основные эндпоинты: `GET /feed`, `POST /moderation/decision`, `POST /ops/publish-approved`
- Локальная БД: `data/service.sqlite3` (SQLite)

---

## 1) Предварительные требования

Обязательно:
- Python `3.11+`
- `pip`
- `git`

Опционально (для контейнерного сценария):
- Docker Desktop (или Docker Engine)
- Docker Compose plugin (`docker compose`)

Быстрая проверка:

```bash
python --version
pip --version
docker --version
docker compose version
```

---

## 2) Подготовка проекта

Из корня репозитория:

```bash
cp .env.example .env
pip install -U pip
pip install .[dev]
```

Если команда `cp` недоступна в вашей оболочке (вариации терминалов Windows), создайте `.env` вручную на основе `.env.example`.

---

## 3) Настройка `.env` (минимум для локальной работы)

Сервис автоматически читает переменные из `.env` (через `pydantic-settings`).

Минимально рекомендуемые значения:

```dotenv
MODERATOR_TOKEN=local-dev-token-123
RSS_URLS=["https://example.com/rss","https://example.org/rss"]
GNEWS_API_KEY=
SQLITE_PATH=data/service.sqlite3
```

Пояснения:
- `MODERATOR_TOKEN` обязателен для `POST /moderation/decision`.
- `RSS_URLS` должен быть в корректном формате списка.
- Если `GNEWS_API_KEY` пустой, ingestion из GNews вернёт 0 элементов (это ожидаемо в локальном stub-режиме).
- `PUBLISH_TIME` должен быть в формате `HH:MM`.
- `RU_RATIO + EN_RATIO` должно быть равно `1.0`.
- `IMAGE_REQUIRED=true` и `POST_WITHOUT_IMAGE_ALLOWED=false` лучше не менять, если не тестируете крайние случаи.

### 3.1 Профиль реальной внешней проверки (источники + доступность провайдеров)

Используйте этот профиль, если нужен максимально реалистичный локальный прогон с внешними источниками и реальными API-вызовами провайдеров.

```dotenv
MODERATOR_TOKEN=local-dev-token-123
RSS_URLS=["https://lenta.ru/rss/news","https://habr.com/ru/rss/news/?fl=ru","https://rss.nytimes.com/services/xml/rss/nyt/Technology.xml"]
GNEWS_API_KEY=<REAL_GNEWS_API_KEY>
DEEPSEEK_API_KEY=<REAL_DEEPSEEK_API_KEY>
GIGACHAT_API_KEY=<REAL_GIGACHAT_API_KEY_OR_GATEWAY_TOKEN>
YANDEX_ART_API_KEY=<REAL_YANDEX_ART_API_KEY_OR_GATEWAY_TOKEN>
YANDEX_ART_FOLDER_ID=<REAL_YANDEX_FOLDER_ID>
SOURCE_PROVIDER=real
CONTENT_PROVIDER=auto
IMAGE_PROVIDER=auto
SCHEDULER_ENABLED=true
```

Важно:
- Реальные провайдеры включаются, когда `SOURCE_PROVIDER`, `CONTENT_PROVIDER` и `IMAGE_PROVIDER` выставлены в `auto`/реальные значения и заданы необходимые API-ключи.
- `CONTENT_PROVIDER=auto` сначала использует DeepSeek, затем GigaChat, затем локальный fallback.
- `IMAGE_PROVIDER=auto` сначала использует YandexART, затем локальный fallback.
- Реальная публикация в локальном контуре означает: драфт прошёл approve и publish, после чего виден в `GET /feed` и на локальном веб-сайте.

### 3.2 Smoke-check реальных провайдеров (вне app-stub)

Выполняйте проверки на той же машине, где запущены локальные app/web.

DeepSeek (chat completion):

```bash
curl -sS https://api.deepseek.com/v1/chat/completions \
  -H "Authorization: Bearer $DEEPSEEK_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"deepseek-chat","messages":[{"role":"user","content":"Return exactly: OK-DEEPSEEK"}],"temperature":0}' 
```

GigaChat (chat completion):

```bash
curl -sS https://gigachat.devices.sberbank.ru/api/v1/chat/completions \
  -H "Authorization: Bearer <GIGACHAT_ACCESS_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"model":"GigaChat-2-Max","messages":[{"role":"user","content":"Return exactly: OK-GIGACHAT"}],"temperature":0}'
```

YandexART (асинхронная генерация изображения):
- задайте `YANDEX_ART_FOLDER_ID`;
- выполните один запрос через app-flow (секция 7), затем проверьте `image_url` в БД/ленте;
- если у вашего аккаунта используется polling операции, сохраните `operation_id` из ответа/логов провайдера.

### 3.3 Настройка планировщика для полноценного локального прогона

Включите планировщик в `.env`:

```dotenv
SCHEDULER_ENABLED=true
SCHEDULER_INTERVAL_SECONDS=30
SCHEDULER_AUTO_PUBLISH_APPROVED=true
```

Поведение:
- Пн-Пт: планировщик готовит daily-драфт на текущую дату и публикует его после `approved`.
- Сб: день пропускается.
- Вс: собирается weekly digest по последним опубликованным дням Пн-Пт.

---

## 4) Сценарий запуска A: локальный Python-процесс (рекомендуется для разработки)

Запуск API с autoreload:

```bash
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Ожидаемый результат старта:
- Uvicorn запускается без ошибок валидации `Settings`.
- Файл `data/service.sqlite3` создаётся автоматически, если отсутствует.
- Схема таблиц создаётся при старте.
- Web UI доступен по адресу `http://127.0.0.1:8000/`.

Остановка: `Ctrl+C`.

---

## 5) Сценарий запуска B: Docker Compose

Сборка и запуск:

```bash
docker compose up --build -d
docker compose logs -f ai-news-web-service
```

Остановка:

```bash
docker compose down
```

Проверка персистентности БД:
1. Запустите контейнер и один раз обратитесь к API.
2. Остановите контейнер: `docker compose down`.
3. Убедитесь, что файл `data/service.sqlite3` существует на хосте.
4. Поднимите контейнер снова: `docker compose up -d`.
5. Убедитесь, что состояние БД сохранилось.

---

## 6) Smoke-проверки API

### 6.0 Доступность Web UI

```bash
curl -i http://127.0.0.1:8000/
```

Ожидаемо: `200 OK` и HTML-ответ.

### 6.1 Базовая доступность

```bash
curl -i http://127.0.0.1:8000/feed
```

Ожидаемо: `200 OK` и JSON с массивом `items`.

### 6.2 Проверка авторизации moderation endpoint

Без токена:

```bash
curl -i -X POST http://127.0.0.1:8000/moderation/decision \
  -H "Content-Type: application/json" \
  -d '{"draft_id":"x","request_id":"x","action":"approve"}'
```

Ожидаемо: `401 Unauthorized`.

С токеном (проверка формата; может быть `draft not found`, если `draft_id` не существует):

```bash
curl -i -X POST http://127.0.0.1:8000/moderation/decision \
  -H "Content-Type: application/json" \
  -H "X-Moderator-Token: local-dev-token-123" \
  -d '{"draft_id":"non-existent","request_id":"req-1","action":"approve"}'
```

Ожидаемо: `400` с `draft not found` (это означает, что авторизация работает корректно).

### 6.3 Ops-endpoint'ы (ручной триггер для реального прогона)

Создание драфта из реальных источников через API:

```bash
curl -sS -X POST http://127.0.0.1:8000/ops/ingest \
  -H "X-Moderator-Token: local-dev-token-123"
```

Ручной запуск одного scheduler tick:

```bash
curl -sS -X POST http://127.0.0.1:8000/ops/scheduler/tick \
  -H "X-Moderator-Token: local-dev-token-123"
```

---

## 7) Сквозной локальный сценарий с реальными источниками и реальной публикацией (ingest -> moderate -> publish -> feed)

Используйте API/manual tick, чтобы проходить тот же путь, что и серверный runtime.

### 7.1 Создание драфта из источников

```bash
curl -sS -X POST http://127.0.0.1:8000/ops/ingest \
  -H "X-Moderator-Token: local-dev-token-123"
```

Ожидаемо:
- В ответе присутствует `draft_id`.
- Состояние: `awaiting_moderation`.

Сохраните `draft_id` для следующих шагов.

### 7.2 Approve драфта через API

```bash
curl -sS -X POST http://127.0.0.1:8000/moderation/decision \
  -H "Content-Type: application/json" \
  -H "X-Moderator-Token: local-dev-token-123" \
  -d '{"draft_id":"<DRAFT_ID>","request_id":"req-approve-1","action":"approve"}'
```

Ожидаемое состояние в ответе: `approved`.

### 7.3 Публикация approved драфта

```bash
curl -sS -X POST http://127.0.0.1:8000/ops/publish-approved \
  -H "Content-Type: application/json" \
  -H "X-Moderator-Token: local-dev-token-123" \
  -d '{"draft_id":"<DRAFT_ID>"}'
```

Ожидаемо: в ответе состояние `published`.

### 7.4 Проверка в публичной ленте

```bash
curl -sS http://127.0.0.1:8000/feed
```

Ожидаемо: в `items` появился новый элемент с `body_ru` и `image_url`.

### 7.5 Проверка публикации на локальном веб-сайте

Откройте `http://127.0.0.1:8000/` и убедитесь, что тот же пост виден не только через API.

Минимальная проверка:
1. Обновите страницу после шага 7.4.
2. Убедитесь, что текст опубликованного поста отображается.
3. Убедитесь, что ссылки на источники и изображение отрисованы.
4. Если UI и `/feed` расходятся, сохраните оба вывода и считайте это регрессией публикации.
5. Проверьте, что сгенерированный текст не шаблонный, а `image_url` не равен `https://images.local/ai-news-mvp.png`.

### 7.6 Проверки модерации через встроенный UI

1. Вставьте `X-Moderator-Token` в UI и сохраните токен.
2. Откройте вкладку **Модерация** и загрузите `awaiting_moderation` драфты.
3. Выберите драфт и выполните `Approve`/`Reject`/`Regenerate`.
4. Убедитесь, что состояние и история модерации обновляются и в UI, и через API.

---

## 8) Локальный прогон тестов (рекомендуется перед коммитами)

Все тесты:

```bash
pytest -q
```

Целевые тесты:

```bash
pytest -q tests/test_integration_pipeline.py
pytest -q tests/test_moderation_api_auth.py
pytest -q tests/test_moderation_idempotency.py
```

---

## 9) Диагностика базы данных

### 9.1 Быстрые количества строк по таблицам (cross-platform)

```bash
python -c "import sqlite3; c=sqlite3.connect('data/service.sqlite3'); \
print('news_raw', c.execute('select count(*) from news_raw').fetchone()[0]); \
print('news_normalized', c.execute('select count(*) from news_normalized').fetchone()[0]); \
print('post_drafts', c.execute('select count(*) from post_drafts').fetchone()[0]); \
print('moderation_events', c.execute('select count(*) from moderation_events').fetchone()[0]); \
print('published_posts', c.execute('select count(*) from published_posts').fetchone()[0]); c.close()"
```

### 9.2 Проверка последних состояний драфтов

```bash
python -c "import sqlite3; c=sqlite3.connect('data/service.sqlite3'); \
rows=c.execute('select draft_id,state,skip_reason,moderation_deadline_at from post_drafts order by created_at desc limit 10').fetchall(); \
print(*rows, sep='\n'); c.close()"
```

На что смотреть:
- Драфты, застрявшие в `awaiting_moderation` после SLA.
- `skipped` с корректным `skip_reason`.
- Рост `regenerate_attempts` при повторной генерации.

---

## 10) Troubleshooting (типовые проблемы)

### Сервис падает на старте из-за валидации конфига

Симптом:
- Приложение завершается с `ValueError` из `Settings`.

Проверки:
- `PUBLISH_TIME` в формате `HH:MM` (24h).
- `TIMEZONE` — валидная IANA timezone (например, `Europe/Moscow`).
- `RU_RATIO + EN_RATIO == 1.0`.
- Длина `MODERATOR_TOKEN` не менее 8 символов.
- `POST_WITHOUT_IMAGE_ALLOWED` не может быть `true`, когда `IMAGE_REQUIRED=true`.

### Лента (`/feed`) пустая

Частые причины:
- Драфт не создан.
- Драфт не прошёл approve/publish.

Проверьте:
1. Выполните ingest-шаг из секции 7.1.
2. Убедитесь, что драфт появился в `post_drafts`.
3. Выполните approve и publish (секции 7.2-7.3).
4. Если нужен режим с реальными внешними провайдерами, повторно проверьте smoke-check из секции 3.2.

### В браузере виден "просто текст", а не макет

Причина:
- `/feed` — это API-эндпоинт и он намеренно отдаёт JSON.

Решение:
- Для визуального интерфейса открывайте встроенный Web UI: `http://127.0.0.1:8000/`.

### `401` на moderation endpoint

Причина:
- Неверный или отсутствующий `X-Moderator-Token`.

Решение:
- Значение в заголовке должно точно совпадать с `MODERATOR_TOKEN` в `.env`.
- После изменений `.env` перезапустите сервис.

### `draft not found` на moderation endpoint

Причина:
- Некорректный `draft_id` или драфт не создан в текущей БД.

Решение:
- Создайте новый драфт и используйте актуальный `draft_id`.

### Поведение при дублировании moderation-запроса

`request_id` в `moderation_events` уникален.
- Повторная отправка того же `request_id` должна быть идемпотентной и не создавать дубликаты событий.

### Docker запустился, но API недоступен

Проверки:
- `docker compose ps`
- `docker compose logs ai-news-web-service`
- Порт `8000` не занят другим процессом.

---

## 11) Сброс локального состояния

Если нужна "чистая" БД:

```bash
rm -f data/service.sqlite3
```

После этого перезапустите процесс/контейнер — схема создастся заново.

Очистка контейнерного окружения (включая orphan-ресурсы):

```bash
docker compose down --remove-orphans
```

---

## 12) Финальный локальный чеклист перед push

Перед отправкой изменений:
1. Сервис стартует без ошибок конфигурации.
2. `GET /` и `GET /feed` отвечают `200`.
3. Сквозной сценарий из секции 7 проходит успешно.
4. Персистентность БД проверена для используемого режима запуска.
5. `pytest -q` проходит локально.
6. Пройдены проверки реальных провайдеров DeepSeek, GigaChat и YandexART (секция 3.2), сохранены request/operation ID.
