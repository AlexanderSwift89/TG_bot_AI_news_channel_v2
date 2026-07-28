# Компонент DB (`SQLite local file`)

## 1. Назначение

`DB` хранит операционное состояние и историю сервиса на Этапе 1:

- источники и сырые новости;
- нормализованные и отфильтрованные новости;
- черновики постов и события модерации;
- опубликованные посты;
- данные для воскресного weekly digest.

Цель хранилища:

- анти-дубли (между днями и неделями);
- трассировка и аудит решений модерации;
- восстановление и аналитика публикационного цикла.

## 2. Перечень сущностей

Минимальный нормативный набор таблиц:

- `sources` — реестр источников (RSS/GNews).
- `news_raw` — сырой ingestion-слой.
- `news_normalized` — унифицированные новости после очистки/валидации.
- `post_drafts` — черновики постов и метаданные генерации.
- `moderation_events` — события модерации и SLA.
- `published_posts` — публикации в Telegram-канал.
- `weekly_summaries` — воскресные дайджесты.

## 3. ER-диаграмма

```mermaid
erDiagram
    SOURCES ||--o{ NEWS_RAW : provides
    NEWS_RAW ||--o| NEWS_NORMALIZED : normalized_to
    POST_DRAFTS ||--o{ MODERATION_EVENTS : has
    POST_DRAFTS ||--o| PUBLISHED_POSTS : becomes
    WEEKLY_SUMMARIES ||--o{ PUBLISHED_POSTS : aggregates

    SOURCES {
        INTEGER id PK
        TEXT source_type
        TEXT source_name
        TEXT base_url
        TEXT lang
        INTEGER is_active
        DATETIME created_at
        DATETIME updated_at
    }

    NEWS_RAW {
        INTEGER id PK
        INTEGER source_id FK
        TEXT external_id
        TEXT url
        TEXT title
        TEXT payload_json
        DATETIME published_at
        DATETIME fetched_at
    }

    NEWS_NORMALIZED {
        INTEGER id PK
        INTEGER raw_id FK
        TEXT canonical_url
        TEXT title_norm
        TEXT summary_norm
        TEXT lang
        TEXT topic_id
        TEXT dedup_signature
        DATETIME inserted_at
    }

    POST_DRAFTS {
        INTEGER id PK
        TEXT post_date
        TEXT topic_id
        TEXT topic_title
        TEXT status
        TEXT draft_text
        TEXT image_prompt
        TEXT image_url
        TEXT source_links_json
        DATETIME created_at
        DATETIME moderation_deadline_at
    }

    MODERATION_EVENTS {
        INTEGER id PK
        INTEGER draft_id FK
        TEXT event_type
        TEXT decision
        TEXT actor
        TEXT telegram_chat_id
        TEXT telegram_update_id
        TEXT callback_query_id
        TEXT telegram_message_id
        TEXT comment_text
        DATETIME created_at
    }

    PUBLISHED_POSTS {
        INTEGER id PK
        INTEGER draft_id FK
        TEXT channel_id
        TEXT telegram_message_id
        DATETIME published_at
        TEXT publish_status
    }

    WEEKLY_SUMMARIES {
        INTEGER id PK
        TEXT week_start_date
        TEXT week_end_date
        TEXT topic_coverage_json
        TEXT summary_text
        TEXT telegram_message_id
        DATETIME published_at
    }
```

## 4. Рекомендуемые DDL-контракты

```sql
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS sources (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_type TEXT NOT NULL CHECK(source_type IN ('rss','gnews')),
  source_name TEXT NOT NULL,
  base_url TEXT,
  lang TEXT CHECK(lang IN ('ru','en','other')),
  is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0,1)),
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS news_raw (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_id INTEGER NOT NULL REFERENCES sources(id),
  external_id TEXT,
  url TEXT NOT NULL,
  title TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  published_at TEXT,
  fetched_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS news_normalized (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  raw_id INTEGER NOT NULL UNIQUE REFERENCES news_raw(id),
  canonical_url TEXT NOT NULL,
  title_norm TEXT NOT NULL,
  summary_norm TEXT,
  lang TEXT CHECK(lang IN ('ru','en','other')),
  topic_id TEXT NOT NULL,
  dedup_signature TEXT NOT NULL UNIQUE,
  inserted_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS post_drafts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  post_date TEXT NOT NULL,
  topic_id TEXT NOT NULL,
  topic_title TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN (
    'awaiting_moderation',
    'approved',
    'rejected',
    'expired_sla',
    'published',
    'skipped'
  )),
  draft_text TEXT NOT NULL,
  image_prompt TEXT,
  image_url TEXT,
  source_links_json TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  moderation_deadline_at TEXT
);

-- Примечание: `draft_created` в v1 является transient-состоянием BOT
-- и не должен сохраняться в SQLite.

CREATE TABLE IF NOT EXISTS moderation_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  draft_id INTEGER NOT NULL REFERENCES post_drafts(id),
  event_type TEXT NOT NULL CHECK(event_type IN (
    'sent_to_moderator',
    'reminder_sent',
    'approved',
    'rejected',
    'expired_sla',
    'callback_ignored_unauthorized'
  )),
  decision TEXT CHECK(decision IN ('approved','rejected','expired_sla')),
  actor TEXT NOT NULL DEFAULT 'moderator',
  telegram_chat_id TEXT,
  telegram_update_id TEXT,
  callback_query_id TEXT,
  telegram_message_id TEXT,
  comment_text TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS published_posts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  draft_id INTEGER NOT NULL UNIQUE REFERENCES post_drafts(id),
  channel_id TEXT NOT NULL,
  telegram_message_id TEXT NOT NULL,
  published_at TEXT NOT NULL DEFAULT (datetime('now')),
  publish_status TEXT NOT NULL CHECK(publish_status IN ('published'))
);

CREATE TABLE IF NOT EXISTS weekly_summaries (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  week_start_date TEXT NOT NULL UNIQUE,
  week_end_date TEXT NOT NULL,
  topic_coverage_json TEXT NOT NULL,
  summary_text TEXT NOT NULL,
  telegram_message_id TEXT,
  published_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_news_raw_url ON news_raw(url);
CREATE UNIQUE INDEX IF NOT EXISTS ux_news_normalized_canonical_url
ON news_normalized(canonical_url);
CREATE INDEX IF NOT EXISTS idx_news_normalized_topic ON news_normalized(topic_id);
CREATE INDEX IF NOT EXISTS idx_post_drafts_date ON post_drafts(post_date);
CREATE INDEX IF NOT EXISTS idx_post_drafts_status ON post_drafts(status);
CREATE INDEX IF NOT EXISTS idx_moderation_events_draft ON moderation_events(draft_id);
CREATE UNIQUE INDEX IF NOT EXISTS ux_moderation_events_callback_query_id
ON moderation_events(callback_query_id)
WHERE callback_query_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_published_posts_date ON published_posts(published_at);
```

## 5. Список запросов и назначение

### Q1. Получение активных источников по типу

Назначение: загрузить список источников перед ingestion.

```sql
SELECT id, source_name, base_url, lang
FROM sources
WHERE is_active = 1 AND source_type = :source_type;
```

### Q2. Запись сырой новости

Назначение: зафиксировать необработанный ответ провайдера.

```sql
INSERT INTO news_raw (
  source_id, external_id, url, title, payload_json, published_at
) VALUES (
  :source_id, :external_id, :url, :title, :payload_json, :published_at
);
```

### Q3. Проверка дубля по canonical URL

Назначение: не допускать повторной публикации одинакового контента по URL.

```sql
SELECT id
FROM news_normalized
WHERE canonical_url = :canonical_url
LIMIT 1;
```

### Q4. Проверка дубля по сигнатуре

Назначение: не допускать повторной публикации одинакового контента при вариациях URL.

```sql
SELECT id
FROM news_normalized
WHERE dedup_signature = :dedup_signature
LIMIT 1;
```

### Q5. Запись нормализованной новости

Назначение: сохранить очищенную и валидационную версию новости.

```sql
INSERT INTO news_normalized (
  raw_id, canonical_url, title_norm, summary_norm, lang, topic_id, dedup_signature
) VALUES (
  :raw_id, :canonical_url, :title_norm, :summary_norm, :lang, :topic_id, :dedup_signature
);
```

### Q6. Выбор новостей под пост с RU/EN-квотой

Назначение: получить кандидатов на ежедневный пост.

```sql
SELECT
  id, canonical_url, title_norm, summary_norm, lang, topic_id, inserted_at
FROM news_normalized
WHERE topic_id = :topic_id
  AND date(inserted_at) = :post_date
ORDER BY inserted_at DESC;
```

Примечание: квота `70/30` применяется на уровне бизнес-логики `BOT`.
Анти-дубликация v1 выполняется по двум детерминированным ключам:
`canonical_url` и `dedup_signature`.

### Q7. Создание черновика поста

Назначение: создать запись перед отправкой на модерацию.

```sql
INSERT INTO post_drafts (
  post_date, topic_id, topic_title, status, draft_text, image_prompt, image_url, source_links_json, moderation_deadline_at
) VALUES (
  :post_date, :topic_id, :topic_title, 'awaiting_moderation', :draft_text, :image_prompt, :image_url, :source_links_json, :moderation_deadline_at
);
```

### Q8. Получение черновика, ожидающего модерацию

Назначение: прочитать состояние и дедлайн перед решением.

```sql
SELECT *
FROM post_drafts
WHERE id = :draft_id
  AND status = 'awaiting_moderation'
LIMIT 1;
```

### Q9. Запись события модерации

Назначение: сохранить действия модератора/системы.

```sql
INSERT INTO moderation_events (
  draft_id, event_type, decision, actor, telegram_chat_id, telegram_update_id, callback_query_id, telegram_message_id, comment_text
) VALUES (
  :draft_id, :event_type, :decision, :actor, :telegram_chat_id, :telegram_update_id, :callback_query_id, :telegram_message_id, :comment_text
);
```

### Q10. Обновление статуса черновика по решению модератора

Назначение: зафиксировать переход состояния.

```sql
UPDATE post_drafts
SET status = :new_status
WHERE id = :draft_id
  AND status = 'awaiting_moderation';
```

### Q11. Фиксация публикации в канале

Назначение: сохранить метаданные успешной публикации.

```sql
INSERT INTO published_posts (
  draft_id, channel_id, telegram_message_id, publish_status
) VALUES (
  :draft_id, :channel_id, :telegram_message_id, 'published'
);
```

### Q12. Закрытие статуса черновика после публикации

Назначение: синхронизировать state-machine.

```sql
UPDATE post_drafts
SET status = 'published'
WHERE id = :draft_id
  AND status = 'approved';
```

### Q13. Выборка постов недели для дайджеста

Назначение: собрать published-контент Пн-Пт для воскресного поста.

```sql
SELECT
  d.post_date,
  d.topic_title,
  d.draft_text,
  p.telegram_message_id,
  p.published_at
FROM published_posts p
JOIN post_drafts d ON d.id = p.draft_id
WHERE d.post_date BETWEEN :week_start_date AND :week_end_date
ORDER BY d.post_date ASC;
```

### Q14. Запись weekly summary

Назначение: сохранить воскресный дайджест.

```sql
INSERT INTO weekly_summaries (
  week_start_date, week_end_date, topic_coverage_json, summary_text, telegram_message_id, published_at
) VALUES (
  :week_start_date, :week_end_date, :topic_coverage_json, :summary_text, :telegram_message_id, :published_at
);
```

### Q15. Идемпотентная проверка: пост за дату уже публиковался

Назначение: защита от двойной публикации при повторном запуске.

```sql
SELECT p.id
FROM published_posts p
JOIN post_drafts d ON d.id = p.draft_id
WHERE d.post_date = :post_date
LIMIT 1;
```

## 6. Транзакционные и консистентностные требования

- Переход `approved -> published` выполняется транзакционно:
  1) insert `published_posts`; 2) update `post_drafts.status='published'`.
- Событие модерации и изменение статуса черновика выполняются в одной транзакции.
- Для `draft_id` допускается не более одной записи в `published_posts`.
- Повторный TG callback с тем же `callback_query_id` должен быть идемпотентно проигнорирован.
- Любая ошибка после публикации в TG должна приводить к retry записи в БД, чтобы не терять аудит.
