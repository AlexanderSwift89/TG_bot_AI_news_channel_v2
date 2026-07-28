# Архитектура сервиса v1 — Этап 1 (локальная реализация и тестирование)

## 1. Назначение и границы этапа

Документ фиксирует архитектуру только для **Этапа 1**: локальный контур на ПК разработчика с полным циклом
`сбор новостей -> генерация черновика -> модерация -> публикация -> запись в SQLite`.

Вне текущего документа:
- production-развертывание в Yandex Cloud (Этап 2);
- CI/CD-конвейер и автодеплой (Этап 3).

## 2. Компоненты Этапа 1

- `tg-ai-news-bot` (Python 3.11): оркестрация расписания, контент-пайплайн, модерация, публикация.
- `SQLite` (локальный файл БД): история новостей, черновиков, модерации, публикаций, weekly summary.
- `Модератор` (человек): ручное решение `approved/rejected` по черновику в личном чате.
- Внешние провайдеры: RSS, GNews API, LLM-провайдер (DeepSeek или GigaChat), OpenAI Images (DALL-E 3), Telegram Bot API.

## 3. Интеграции и обязательные параметры конфигурации

Ниже перечислены интеграции, которые должны быть реализованы и проверены именно в локальном контуре Этапа 1.

### 3.1 Telegram Bot API (`python-telegram-bot`)

Назначение:
- отправка черновика модератору;
- получение решения модерации;
- публикация approved-поста в канал;
- отправка напоминаний и технических уведомлений.

Параметры:
- `TELEGRAM_BOT_TOKEN` — токен бота.
- `TELEGRAM_CHANNEL_ID` — целевой канал публикации.
- `TELEGRAM_MODERATOR_CHAT_ID` — личный чат модератора.
- `moderation_required=true` — обязательный ручной gate.
- `moderation_sla_minutes=30` — дедлайн подтверждения до публикации.
- `moderation_reminders_minutes=[60,30]` — напоминания модератору.
- `on_moderation_timeout=skip_post` — поведение при пропуске SLA.

### 3.2 Источники новостей: RSS + GNews API

Назначение:
- сбор кандидатов новостей на тему дня;
- формирование набора карточек для итогового поста.

Параметры:
- `news_sources.rss[]` — список RSS-лент.
- `GNEWS_API_KEY` — ключ GNews API.
- `items_per_post=5` — целевое число новостей в посте.
- `ru_ratio=0.7`, `en_ratio=0.3` — целевая языковая квота.
- `dedup_enabled=true` — анти-дубли по истории БД.
- `quality_fallback_log_only=true` — при нехватке качества допускается отклонение квоты с логированием причины.

### 3.3 LLM-провайдер (`DeepSeek` или `GigaChat`)

Назначение:
- суммаризация каждой новости;
- генерация финального текста поста в русском языке с учетом темы дня.

Параметры:
- `LLM_PROVIDER` — `deepseek` | `gigachat`.
- `LLM_API_KEY` — ключ выбранного провайдера.
- `LLM_MODEL` — модель провайдера.
- `default_style=popular` — базовый стиль подачи.
- `humor_topic_style=humor` — стиль для юмористической темы.
- `post_language=ru` — язык итогового поста.

### 3.4 Генерация изображения: OpenAI Images (DALL-E 3)

Назначение:
- генерация тематического изображения к сформированному посту.

Параметры:
- `OPENAI_API_KEY` — API-ключ OpenAI.
- `image_provider=dalle3` — провайдер изображения.
- `image_required=true` — изображение обязательно для publish-пайплайна (если политика проекта не переопределена).

### 3.5 Локальная БД SQLite

Назначение:
- хранение событий и сущностей для аудита и анти-дублей;
- хранение weekly-данных для воскресного дайджеста.

Параметры:
- `DB_PATH` — путь к локальному sqlite-файлу.
- `DB_BACKUP_LOCAL_ENABLED` — флаг локального backup (опционально для Этапа 1).
- Обязательные сущности: `sources`, `news_raw`, `news_normalized`, `post_drafts`, `moderation_events`, `published_posts`, `weekly_summaries`.

### 3.6 Планировщик и расписание

Назначение:
- запуск подготовки черновика за 2-3 часа до публикации;
- запуск окна модерации и контроль SLA;
- запуск публикации по времени;
- запуск воскресного weekly digest.

Параметры:
- `timezone=Europe/Moscow`.
- `publish_time="08:30"`.
- `draft_lead_time_hours=2..3`.
- `workdays=[1,2,3,4,5]` (Пн-Пт).
- `skip_days=[6]` (Сб).
- `digest_day=7` (Вс).
- `topic_rotation_mode=weekly_shuffle_5`.

## 4. Диаграмма развертывания (Deployment) — Этап 1

```mermaid
flowchart LR
    subgraph LOCAL["Локальный ПК разработчика"]
        BOT["tg-ai-news-bot (Python 3.11)"]
        DB["SQLite (local file)"]
        MOD["Модератор (Telegram user)"]
    end

    subgraph EXT["Внешние сервисы"]
        RSS["RSS feeds"]
        GNEWS["GNews API"]
        LLM["LLM Provider (DeepSeek/GigaChat)"]
        IMG["OpenAI Images (DALL-E 3)"]
        TG["Telegram Bot API / Channel"]
    end

    BOT --> DB
    BOT --> RSS
    BOT --> GNEWS
    BOT --> LLM
    BOT --> IMG
    BOT --> TG
    TG --> MOD
    MOD --> TG
```

## 5. Диаграмма последовательности (Sequence Diagram) — ежедневный post-flow Этапа 1

```mermaid
sequenceDiagram
    autonumber
    participant SCH as Scheduler
    participant BOT as tg-ai-news-bot
    participant RSS as RSS/GNews
    participant LLM as LLM Provider
    participant IMG as DALL-E 3
    participant DB as SQLite
    participant MOD as Moderator
    participant TG as Telegram Channel API

    SCH->>BOT: Trigger draft generation (T-2..3h)
    BOT->>RSS: Fetch news by daily topic
    RSS-->>BOT: Raw candidate news
    BOT->>DB: Save raw + normalized + dedup check
    BOT->>LLM: Summarize items + compose RU post
    LLM-->>BOT: Draft post text
    BOT->>IMG: Generate thematic image
    IMG-->>BOT: Image asset
    BOT->>DB: Save post_draft(status=awaiting_moderation)
    BOT->>MOD: Send draft for moderation
    BOT->>MOD: Reminder -60 min / -30 min
    MOD-->>BOT: Approve or Reject

    alt Approved before SLA deadline
        BOT->>TG: Publish post to channel
        TG-->>BOT: message_id
        BOT->>DB: Save published_posts + moderation_events
    else Rejected by moderator
        BOT->>DB: Save moderation_events(status=rejected)
    else No response before SLA
        BOT->>DB: Save status=expired_sla + skipped
    end
```

## 6. Пояснение шагов Sequence Diagram

1. Планировщик инициирует подготовку черновика за `2-3` часа до `publish_time`.
2. Бот запрашивает новости у RSS и GNews по теме дня, затем фильтрует дубли по истории.
3. Бот сохраняет сырые и нормализованные данные в SQLite для трассировки и аудита.
4. LLM формирует суммаризации и финальный текст поста на русском языке.
5. OpenAI Images генерирует тематическое изображение к готовому тексту.
6. Черновик переводится в `awaiting_moderation` и отправляется модератору в Telegram.
7. Бот отправляет напоминания о дедлайне модерации за `60` и `30` минут.
8. Если модератор подтверждает в SLA, бот публикует пост в канал и фиксирует `published`.
9. Если модератор отклоняет, бот фиксирует `rejected` и публикация не выполняется.
10. Если дедлайн нарушен, бот фиксирует `expired_sla` и `skipped` без автопубликации.

## 7. Критерии готовности архитектуры Этапа 1

- Все перечисленные интеграции доступны из локального контура и проходят smoke-проверку.
- Все обязательные конфигурационные параметры заданы и валидируются при старте.
- Ежедневный flow проходит через модерационный gate без автопубликации при SLA timeout.
- Все ключевые события пайплайна фиксируются в SQLite.
