# Сценарии взаимодействия и внешние API-контракты

Документ фиксирует взаимодействие компонента `BOT` со внешними системами:

- `RSS` и `GNEWS`;
- `LLM` (DeepSeek или GigaChat);
- `IMG` (OpenAI Images DALL-E 3);
- `TG` (Telegram Bot API и Channel).

## 1. Сквозной E2E-сценарий (daily flow)

```mermaid
sequenceDiagram
    autonumber
    participant BOT as tg-ai-news-bot
    participant RSS as RSS feeds
    participant GNEWS as GNews API
    participant LLM as LLM provider
    participant IMG as OpenAI Images
    participant TG as Telegram Bot API
    participant MOD as Moderator

    BOT->>RSS: Fetch feed entries
    BOT->>GNEWS: Search topic news
    RSS-->>BOT: Candidate items
    GNEWS-->>BOT: Candidate items
    BOT->>LLM: Summarize + compose draft
    LLM-->>BOT: Draft text
    BOT->>IMG: Generate post image
    IMG-->>BOT: Image URL / binary
    BOT->>TG: Send draft to moderator
    MOD-->>TG: Approve/Reject action
    TG-->>BOT: Callback update

    alt Approved before deadline
        BOT->>TG: Publish post to channel
        TG-->>BOT: message_id
    else Rejected or timeout
        BOT-->>BOT: Mark skipped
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

Выходной контракт (нормализованный в BOT):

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

Нормализованный ответ BOT:

```json
[
  {
    "external_id": "gnews:article-uuid",
    "source_type": "gnews",
    "source_name": "GNews",
    "url": "https://publisher.example/article",
    "title": "Article title",
    "published_at": "2026-07-28T12:22:00Z",
    "lang": "en",
    "snippet": "..."
  }
]
```

Ошибки и обработка:

- `401/403`: недействительный API-ключ GNews; BOT фиксирует инцидент и продолжает pipeline в режиме `RSS-only`.
- `429`: retry с backoff, при исчерпании попыток BOT работает на RSS-данных.
- `5xx`: retry, затем деградация с логированием причины.

## 3. Контракты для `LLM` (DeepSeek/GigaChat)

## 3.1 Назначение

- суммаризация отобранных новостей;
- генерация финального поста в русскоязычном editorial-стиле.

## 3.2 Унифицированный вход BOT -> LLM

```json
{
  "provider": "deepseek",
  "model": "provider-model-name",
  "language": "ru",
  "topic": {
    "id": "ai_safety",
    "title": "Безопасность ИИ",
    "style": "popular"
  },
  "constraints": {
    "target_items": 5,
    "min_links": 2,
    "max_links": 5
  },
  "news_items": [
    {
      "title": "Example title",
      "url": "https://example.com/article",
      "lang": "en",
      "summary_input": "..."
    }
  ]
}
```

## 3.3 Унифицированный выход LLM -> BOT

```json
{
  "post_title": "Заголовок поста",
  "post_text": "Основной текст поста на русском языке...",
  "link_block": [
    "https://example.com/article"
  ],
  "image_prompt": "Описание сцены для генерации иллюстрации",
  "quality_flags": {
    "tone_ok": true,
    "language_ok": true,
    "hallucination_risk": "low"
  }
}
```

Ошибки и обработка:

- пустой/невалидный ответ: до `N` повторов, затем `skipped` с причиной `llm_generation_failed`;
- превышение latency: retry с backoff;
- ответ не на русском: повторная генерация с ужесточением system prompt.

## 4. Контракты для `IMG` (OpenAI Images DALL-E 3)

## 4.1 Назначение

- формирование изображения к финальному тексту поста.

## 4.2 Запрос BOT -> IMG

Типовой endpoint:

`POST /v1/images/generations`

Пример запроса:

```json
{
  "model": "dall-e-3",
  "prompt": "Футуристичная, но реалистичная сцена про безопасность ИИ...",
  "size": "1024x1024",
  "quality": "standard"
}
```

Пример ответа:

```json
{
  "created": 1785210000,
  "data": [
    {
      "url": "https://cdn.openai.example/generated-image.png"
    }
  ]
}
```

Внутренний контракт BOT:

- BOT сохраняет `image_url` (или локальный временный файл);
- при неуспехе после retry — в зависимости от политики:
  - либо `post_without_image_allowed=true` и публикация без изображения;
  - либо `image_required=true` и пропуск публикации с логированием.

## 5. Контракты для `TG` (Telegram Bot API + Channel)

## 5.1 Назначение

- отправка черновика модератору;
- прием решения модератора через callback;
- публикация approved-поста в канал.

Используются две отдельные TG-цели:

- `TELEGRAM_MODERATOR_USER_ID` - `user_id` MOD для проверки `callback_query.from.id`;
- `TELEGRAM_MODERATOR_CHAT_ID` - личный чат MOD для отправки карточки на согласование;
- `TELEGRAM_CHANNEL_ID` - канал для публикации approved-поста.

## 5.2 BOT -> TG: отправка черновика MOD

Типовой вызов:

- `sendMessage` (текст + ссылки + дедлайн);
- опционально `sendPhoto` (превью изображения);
- `InlineKeyboardMarkup` с кнопками `Approve/Reject`.

Нормализованный контракт:

```json
{
  "moderator_chat_id": "123456789",
  "draft_id": 1042,
  "message_text": "Черновик поста...",
  "buttons": [
    {"id": "approve", "payload": "draft:1042:approve"},
    {"id": "reject", "payload": "draft:1042:reject"}
  ],
  "deadline_at": "2026-07-29T08:00:00+03:00"
}
```

## 5.3 TG -> BOT: callback решения MOD

Обрабатываемый payload:

```json
{
  "update_id": 99112233,
  "callback_query": {
    "id": "abc123",
    "from": {"id": 123456789},
    "data": "draft:1042:approve",
    "message": {"message_id": 555}
  }
}
```

Примечание по `Reject with comment` в v1:

- решение `approve/reject` передается только через callback payload `draft:{draft_id}:{decision}`;
- комментарий MOD передается отдельным текстовым сообщением в `TELEGRAM_MODERATOR_CHAT_ID` как `reply` на карточку черновика;
- BOT связывает комментарий с черновиком по `reply_to_message.message_id` + `draft_id` карточки и сохраняет в `moderation_events.comment_text`.

Пример сообщения-комментария (update):

```json
{
  "update_id": 99112234,
  "message": {
    "message_id": 556,
    "from": {"id": 123456789},
    "chat": {"id": 123456789},
    "reply_to_message": {"message_id": 555},
    "text": "Слишком рекламная тональность, переформулировать нейтрально."
  }
}
```

Действия BOT:

- валидирует, что `from.id == TELEGRAM_MODERATOR_USER_ID`;
- извлекает `draft_id` и `decision`;
- проверяет дедлайн и текущее состояние черновика;
- пишет событие в `moderation_events`;
- переводит `post_drafts.status` в `approved` или `rejected`.
- при повторном callback для уже закрытого `draft_id` не меняет финальный статус (идемпотентная обработка).

## 5.4 BOT -> TG: публикация в канал

Типовые вызовы:

- `sendPhoto` с подписью поста; или
- `sendMessage`, если изображение отсутствует по политике.

Контракт:

```json
{
  "channel_id": "@ai_news_channel",
  "text": "Финальный текст поста...",
  "image_url": "https://cdn.openai.example/generated-image.png",
  "disable_web_page_preview": false
}
```

Ответ:

```json
{
  "ok": true,
  "result": {
    "message_id": 7842,
    "date": 1785211800,
    "chat": {"id": -1001234567890}
  }
}
```

## 6. Сводные требования по надежности контрактов

- Все внешние вызовы должны иметь таймаут и retry-политику.
- Все ошибки внешних API должны сохраняться с кодом, причиной и `correlation_id`.
- Данные для публикации считаются валидными только после успешной записи в БД черновика.
- Публикация в TG выполняется только при состоянии `approved`.
- Любой callback от неавторизованного пользователя должен игнорироваться и логироваться.
- Дубли Telegram callback (`update_id`/`callback_query.id`) должны обрабатываться идемпотентно без повторной смены статуса.
