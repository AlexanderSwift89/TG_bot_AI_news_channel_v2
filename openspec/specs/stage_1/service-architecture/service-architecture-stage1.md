# Архитектура сервиса v1 — Этап 1 (локальная реализация и тестирование)

## 1. Назначение и границы этапа

Документ фиксирует архитектуру Этапа 1 в локальном контуре:
`сбор новостей -> генерация общего поста -> модерация -> публикация на web-сайте -> запись в SQLite`.

Вне текущего документа:
- production-развертывание в Yandex Cloud (Этап 2);
- CI/CD-конвейер и автодеплой (Этап 3).

## 2. Компоненты Этапа 1

- `ai-news-web-service` (Python 3.11): оркестрация расписания, контент-пайплайн, модерация, web-публикация.
- `web-ui` (frontend): публичная лента + закрытые модераторские разделы.
- `SQLite` (локальный файл БД): история новостей, черновиков, модерации, публикаций, weekly summary.
- `Модератор` (человек): ручное решение `approved/rejected` в web-кабинете.
- Внешние провайдеры: RSS, GNews API, LLM-провайдер (DeepSeek или GigaChat), YandexART (Yandex Foundation Models API).

## 3. Интеграции и обязательные параметры конфигурации

Ниже перечислены интеграции, которые должны быть реализованы и проверены в локальном контуре Этапа 1.

### 3.1 Web UI + Auth API

Назначение:
- публичный доступ к разделу `Публичная лента`;
- доступ к `Кабинет модератора` и `Состояние pipeline` только после авторизации;
- доступ к виджету `Сводка дня` только модератору;
- прием решений модерации через HTTP API.

Параметры:
- `WEB_BASE_URL` — базовый URL сайта.
- `AUTH_MODE` — режим авторизации для Stage 1 (`session_password`).
- `MODERATOR_LOGIN` — логин модератора.
- `MODERATOR_PASSWORD_HASH` — хэш пароля модератора.
- `SESSION_SECRET` — секрет подписи сессии.
- `moderation_required=true` — обязательный ручной gate.
- `moderation_sla_minutes=30` — дедлайн подтверждения до публикации.
- `moderation_reminders_minutes=[60,30]` — напоминания модератору.
- `on_moderation_timeout=skip_post` — поведение при пропуске SLA.

### 3.2 Источники новостей: RSS + GNews API

Назначение:
- сбор кандидатов новостей на тему дня;
- формирование набора карточек для общего поста.

Параметры:
- `news_sources.rss[]` — список RSS-лент.
- `GNEWS_API_KEY` — ключ GNews API.
- `items_per_post=5` — целевое число новостей в посте.
- `ru_ratio=0.7`, `en_ratio=0.3` — целевая языковая квота.
- `dedup_enabled=true` — анти-дубли по истории БД.
- `quality_fallback_log_only=true` — при нехватке качества допускается отклонение квоты с логированием причины.

### 3.3 LLM-провайдер (`DeepSeek` или `GigaChat`)

Назначение:
- суммаризация выбранных новостей;
- генерация общего финального текста поста на русском языке.

Параметры:
- `LLM_PROVIDER` — `deepseek` | `gigachat`.
- `LLM_API_KEY` — ключ выбранного провайдера.
- `LLM_MODEL` — модель провайдера.
- `default_style=popular` — базовый стиль подачи.
- `humor_topic_style=humor` — стиль для юмористической темы.
- `post_language=ru` — язык итогового поста.

### 3.4 Генерация изображения: YandexART (Yandex Foundation Models API)

Назначение:
- генерация тематического изображения к сформированному общему посту.

Параметры:
- `YANDEX_ART_API_KEY` — API-ключ YandexART.
- `image_provider=yandexart` — провайдер изображения.
- `post_without_image_allowed=false` — публикация без изображения запрещена.
- `image_required=true` — публикация разрешена только с изображением.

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
- запуск подготовки черновика за `2-3` часа до публикации;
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
    subgraph LOCAL [Local Dev Machine]
        APP[ai-news-web-service<br/>Python 3.11]
        UI[Web UI]
        DB[SQLite local file]
        MOD[Moderator user]
        PUB[Public visitor]
    end

    subgraph EXT [External Services]
        RSS[RSS feeds]
        GNEWS[GNews API]
        LLM[LLM provider DeepSeek or GigaChat]
        IMG[YandexART]
    end

    APP --> DB
    APP --> RSS
    APP --> GNEWS
    APP --> LLM
    APP --> IMG
    UI --> APP
    MOD --> UI
    PUB --> UI
```

## 5. Диаграмма последовательности (Sequence Diagram) — ежедневный post-flow Этапа 1

```mermaid
sequenceDiagram
    autonumber
    participant SCH as Scheduler
    participant APP as ai-news-web-service
    participant RSS as RSS/GNews
    participant LLM as LLM Provider
    participant IMG as YandexART
    participant DB as SQLite
    participant MOD as Moderator
    participant UI as Web UI
    participant PUB as Public Feed

    SCH->>APP: Trigger draft generation (T-2..3h)
    APP->>RSS: Fetch news by daily topic
    RSS-->>APP: Raw candidate news
    APP->>DB: Save raw + normalized + dedup check
    APP->>LLM: Summarize selected items + compose RU post
    LLM-->>APP: Draft post text
    APP->>IMG: Generate thematic image
    IMG-->>APP: Image asset
    APP->>DB: Save post_draft(status=awaiting_moderation)
    APP-->>UI: Draft appears in moderation queue
    MOD->>UI: Approve or Reject
    UI->>APP: Moderation decision API

    alt Approved before SLA deadline
        APP->>DB: Save published_posts + moderation_events
        APP-->>PUB: Publish post in public feed
    else Rejected by moderator
        APP->>DB: Save moderation_events(status=rejected)
    else No response before SLA
        APP->>DB: Save status=expired_sla + skipped
    end
```

## 6. Пояснение шагов Sequence Diagram

1. Планировщик инициирует подготовку черновика за `2-3` часа до `publish_time`.
2. Сервис запрашивает новости у RSS и GNews, затем фильтрует дубли по истории.
3. Сервис сохраняет сырые и нормализованные данные в SQLite для трассировки и аудита.
4. LLM формирует суммаризации и общий финальный текст поста на русском языке.
5. YandexART генерирует тематическое изображение к готовому тексту.
6. Черновик переводится в `awaiting_moderation` и становится доступным в web-кабинете модератора.
7. Сервис отправляет напоминания о дедлайне модерации за `60` и `30` минут.
8. Если модератор подтверждает в SLA, сервис публикует пост в публичной web-ленте и фиксирует `published`.
9. Если модератор отклоняет, сервис фиксирует `rejected` и публикация не выполняется.
10. Если дедлайн нарушен, сервис фиксирует `expired_sla` и `skipped` без автопубликации.

## 7. Критерии готовности архитектуры Этапа 1

- Все перечисленные интеграции доступны из локального контура и проходят smoke-проверку.
- Авторизация модератора работает и ограничивает доступ к закрытым разделам.
- Виджет `Сводка дня` недоступен для гостя и доступен только модератору.
- Ежедневный flow проходит через модерационный gate без автопубликации при SLA timeout.
- Публичная лента публикует только общий пост с изображением и ссылками на статьи-источники.
- Все ключевые события пайплайна фиксируются в SQLite.
