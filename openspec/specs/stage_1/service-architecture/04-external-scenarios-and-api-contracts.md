# Сценарии взаимодействия и внешние API-контракты

Документ фиксирует взаимодействие компонента `APP` со внешними системами:

- `RSS` и `GNEWS`;
- `LLM` (DeepSeek или GigaChat);
- `IMG` (OpenAI Images DALL-E 3);
- `WEB` (публичная лента + модераторский кабинет + auth API).

## 1. Сквозной E2E-сценарий (daily flow)

```mermaid
sequenceDiagram
    autonumber
    participant APP as ai-news-web-service
    participant RSS as RSS feeds
    participant GNEWS as GNews API
    participant LLM as LLM provider
    participant IMG as OpenAI Images
    participant WEB as Web UI/API
    participant MOD as Moderator
    participant PUB as Public user

    APP->>RSS: Fetch feed entries
    APP->>GNEWS: Search topic news
    RSS-->>APP: Candidate items
    GNEWS-->>APP: Candidate items
    APP->>LLM: Summarize + compose draft
    LLM-->>APP: Draft text
    APP->>IMG: Generate post image
    IMG-->>APP: Image URL / binary
    APP-->>WEB: Put draft into moderation queue
    MOD->>WEB: Approve/Reject action
    WEB->>APP: Moderation decision API

    alt Approved before deadline
        APP-->>WEB: Publish post in public feed
        PUB->>WEB: Read published post + source links
    else Rejected or timeout
        APP-->>APP: Mark skipped
    end
```

## 2. Контракты для `RSS` и `GNEWS`

## 2.1 Назначение

- `RSS`: регулярное получение новостей из заранее заданных лент.
- `GNEWS`: дополнение выборки и расширение покрытия по теме дня.

## 2.2 Контракт RSS (read-only)

Протокол:

- `HTTP GET` к URL ленты.
- Тип контента: `application/rss+xml`, `application/atom+xml` или `text/xml`.

Входной контракт:

```json
{
  "url": "https://example.com/feed.xml",
  "timeout_sec": 10,
  "max_items": 50
}
```

Выходной контракт (нормализованный в APP):

```json
[
  {
    "external_id": "rss:item-guid",
    "source_type": "rss",
    "source_name": "Example Feed",
    "url": "https://example.com/post-1",
    "title": "Post title",
    "published_at": "2026-07-28T13:10:00Z",
    "lang": "en",
    "snippet": "..."
  }
]
```

Ошибки и обработка:

- `timeout`/`5xx`: retry с backoff, затем частичная деградация.
- невалидный XML: источник помечается как ошибочный в логах, pipeline продолжается.

## 2.3 Контракт GNews API (read-only)

Типовой вызов:

`GET /api/v4/search`

Параметры:

- `q` — тема/ключевые слова;
- `lang` — `en` или `ru`;
- `max` — лимит элементов;
- `from`/`to` — окно времени;
- `apikey` — ключ доступа.

Пример запроса:

```http
GET https://gnews.io/api/v4/search?q=ai+safety&lang=en&max=10&from=2026-07-27T00:00:00Z&to=2026-07-28T23:59:59Z&apikey=***
```

Ошибки и обработка:

- `401/403`: недействительный API-ключ GNews; APP фиксирует инцидент и продолжает pipeline в режиме `RSS-only`.
- `429`: retry с backoff, при исчерпании попыток APP работает на RSS-данных.
- `5xx`: retry, затем деградация с логированием причины.

## 3. Контракты для `LLM` (DeepSeek/GigaChat)

## 3.1 Назначение

- генерация суммаризаций;
- сборка итогового общего текста поста.

## 3.2 Унифицированный вход APP -> LLM

```json
{
  "topic": {
    "id": "ai_safety",
    "title": "Безопасность ИИ"
  },
  "style_guide": {
    "language": "ru",
    "tone": "informative_friendly",
    "length_target": "900-1400"
  },
  "selected_news": [
    {
      "item_no": 1,
      "headline_original": "Example",
      "headline_ru": "Пример",
      "summary_input": "...",
      "url": "https://example.com/news-1"
    }
  ]
}
```

## 3.3 Унифицированный выход LLM -> APP

```json
{
  "draft_text": "Итоговый текст общего поста...",
  "bullets": [
    "Пункт 1",
    "Пункт 2"
  ],
  "source_links": [
    "https://example.com/news-1"
  ]
}
```

Ошибки и обработка:

- `timeout`/`5xx`: retry ограниченного числа попыток;
- невалидный формат ответа: reject результата, повторный вызов;
- исчерпание попыток: завершение контура предсказуемым статусом с логированием.

## 4. Контракты для `IMG` (OpenAI Images DALL-E 3)

## 4.1 Назначение

- генерация обложки к посту.

## 4.2 Запрос APP -> IMG

```json
{
  "model": "dall-e-3",
  "prompt": "Editorial illustration about AI safety...",
  "size": "1024x1024",
  "quality": "standard"
}
```

Пример ответа:

```json
{
  "created": 1785200000,
  "data": [
    {
      "url": "https://cdn.openai.example/generated-image.png"
    }
  ]
}
```

Внутренний контракт APP:

- APP сохраняет `image_url` (или локальный временный файл);
- дефолтная политика v1: `post_without_image_allowed=false`, `image_required=true`;
- публикация разрешена только с изображением;
- при неуспехе после retry APP не публикует пост, переводит его в `skipped` и фиксирует причину в логах и БД.

## 5. Контракты для `WEB` (UI + Auth + Moderation API)

## 5.1 Назначение

- предоставление публичной web-ленты для всех;
- ограничение модераторских разделов по логину и паролю;
- прием решений модерации;
- публикация approved-поста в публичный раздел сайта.

## 5.2 Ролевой доступ

- `Guest`: доступ только к публичной ленте.
- `Moderator`: доступ к публичной ленте, кабинету модератора, разделу pipeline и виджету `Сводка дня`.

## 5.3 APP -> WEB: загрузка черновика в очередь модерации

```json
{
  "draft_id": 1042,
  "message_text": "Черновик общего поста...",
  "source_links": [
    "https://example.com/news-1"
  ],
  "deadline_at": "2026-07-29T08:00:00+03:00"
}
```

## 5.4 WEB -> APP: решение MOD

```json
{
  "request_id": "req-4d3f-1042",
  "draft_id": 1042,
  "decision": "approved",
  "comment_text": null,
  "decision_at": "2026-07-29T07:52:00+03:00",
  "moderator_user_id": "mod-01"
}
```

Действия APP:

- валидирует авторизацию модератора;
- извлекает `draft_id` и `decision`;
- проверяет дедлайн и текущее состояние черновика;
- пишет событие в `moderation_events`;
- переводит `post_drafts.status` в `approved` или `rejected`;
- при повторном submit для закрытого `draft_id` не меняет финальный статус (идемпотентность).

Контракт `regenerate`:

- endpoint: `POST /api/moderation/{draft_id}/regenerate`;
- допускается только для `awaiting_moderation` и до `moderation_deadline_at`;
- APP переводит исходный `draft_id` в `superseded` и создает новый `draft_id`;
- новый черновик наследует исходный `moderation_deadline_at` (SLA не продлевается);
- лимит перегенераций: `max_regenerate_attempts=2` (конфигурируемо);
- при превышении лимита возвращается отказ с кодом `409`.

Пример запроса:

```json
{
  "request_id": "req-regen-4d3f-1042",
  "draft_id": 1042,
  "comment_text": "Сделать более нейтральный тон и сократить вводный абзац",
  "decision_at": "2026-07-29T07:20:00+03:00",
  "moderator_user_id": "mod-01"
}
```

Пример ответа:

```json
{
  "old_draft_id": 1042,
  "new_draft_id": 1043,
  "status": "awaiting_moderation",
  "regenerate_attempt": 1,
  "moderation_deadline_at": "2026-07-29T08:00:00+03:00"
}
```

## 5.5 APP -> WEB: публикация в публичную ленту

```json
{
  "public_post_id": "post-20260729-1042",
  "public_url": "/news/post-20260729-1042",
  "title": "Общий пост дня",
  "text": "Финальный текст поста...",
  "image_url": "https://cdn.openai.example/generated-image.png",
  "source_links": [
    "https://example.com/news-1"
  ]
}
```

## 5.6 Weekly digest: публичные контракты

Публикация weekly-материала (APP -> WEB):

```json
{
  "week_key": "2026-W31",
  "title": "AI Digest: неделя 2026-W31",
  "summary_text": "Итоги недели по 5 темам...",
  "topic_coverage": {
    "topics_total": 5,
    "topics_covered": 5
  },
  "public_url": "/news/digest/2026-W31"
}
```

Публичные методы (WEB -> Guest):

- `GET /api/public/digest/latest` — последний опубликованный weekly digest;
- `GET /api/public/digest/{week_key}` — weekly digest по ключу недели.

Пример ответа:

```json
{
  "week_key": "2026-W31",
  "published_at": "2026-08-02T08:30:03+03:00",
  "title": "AI Digest: неделя 2026-W31",
  "summary_text": "Итоги недели...",
  "public_url": "/news/digest/2026-W31"
}
```

## 6. Сводные требования по надежности контрактов

- Все внешние вызовы должны иметь таймаут и retry-политику.
- Все ошибки внешних API должны сохраняться с кодом, причиной и `correlation_id`.
- Данные для публикации считаются валидными только после успешной записи в БД черновика.
- Публикация в WEB выполняется только при состоянии `approved`.
- Любой запрос в модераторский API без авторизации должен отклоняться и логироваться.
- Дубли request/moderation submit должны обрабатываться идемпотентно без повторной смены статуса.
