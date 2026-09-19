# Архитектура сервиса v1 — Этап 1 (локальная реализация и тестирование)

## Статус документа

Если явно не сказано иное, ниже описан **implemented MVP** из `app/` и тестов. Идеи, которых в коде пока нет, помечены как **целевая архитектура** и не являются утверждением о текущей реализации.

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
- Внешние провайдеры: RSS, GNews API, LLM-провайдер (DeepSeek или GigaChat), Alice AI ART (OpenAI-совместимый Images API Yandex AI Studio).

## 3. Интеграции и фактические параметры конфигурации

`Settings` читает `.env`; имена переменных — верхний регистр от имен полей `app/config.py`.

### 3.1 Web UI + Auth API

Назначение:
- публичный доступ к разделу `Публичная лента`;
- доступ к `Кабинет модератора` и `Состояние pipeline` только после авторизации;
- доступ к виджету `Сводка дня` только модератору;
- прием решений модерации через HTTP API.

Параметры implemented MVP:
- `MODERATOR_LOGIN=moderator`, `MODERATOR_PASSWORD=stage1-demo`;
- `SESSION_COOKIE_NAME=ai_news_session`, `SESSION_TTL_MINUTES=480`;
- `MODERATOR_TOKEN=change-me-token` для `X-Moderator-Token`;
- `MODERATION_REQUIRED=true` (поле конфигурации; API-flow всегда использует gate);
- `MODERATION_SLA_MINUTES=30`;
- `MODERATION_REMINDERS_MINUTES=[60,30]`;
- `ON_MODERATION_TIMEOUT=skip`.

Сессии персистентны: подписанная HMAC cookie ссылается на отзываемую строку `moderator_sessions` (`SESSION_SECRET`, `app/auth_sessions.py`); cookie `HttpOnly`, `SameSite` и `Secure` задаются настройками (`session_cookie_secure`, обязательна в production). Пароль хранится хешем PBKDF2-SHA256 (`MODERATOR_PASSWORD_HASH` или посев из `MODERATOR_PASSWORD` при первом старте, затем БД авторитетна).

### 3.2 Источники новостей: RSS + GNews API

Назначение:
- сбор кандидатов новостей на тему дня;
- формирование набора карточек для общего поста.

Параметры:
- `RSS_URLS=[]` — список RSS-лент.
- `GNEWS_API_KEY` — ключ GNews API.
- `GNEWS_LANGUAGE=en`, `GNEWS_QUERY=artificial intelligence`, `GNEWS_MAX_ITEMS=20`.
- `ITEMS_PER_POST=10`, `RU_RATIO=0.7`, `EN_RATIO=0.3`.
- Защита от дублей при записи основана на уникальной паре `(canonical_url, dedup_signature)`; отдельного `DEDUP_ENABLED` нет. Текущая in-memory выборка перед генерацией схлопывается по `canonical_url` и нормализованному заголовку. Candidate list по истории БД не фильтруется, поэтому это не полноценный historical dedup.
- Список `source_links` ежедневного поста и воскресного дайджеста уникален: повторный canonical URL или тот же заголовок не выводится.
- При нехватке языковой квоты выбираются лучшие оставшиеся элементы, причина сохраняется в `post_drafts.metadata_json`.

### 3.3 LLM-провайдер (`DeepSeek` или `GigaChat`)

Назначение:
- генерация единого связного обзора выбранных статей на русском языке;
- отдельная генерация image prompt по готовому тексту обзора со специализированным system prompt.

Параметры:
- `CONTENT_PROVIDER=auto|local|deepseek|gigachat` (default `auto`);
- `DEEPSEEK_API_KEY`, `DEEPSEEK_BASE_URL`, `DEEPSEEK_MODEL=deepseek-chat`;
- `GIGACHAT_API_KEY`, `GIGACHAT_BASE_URL`, `GIGACHAT_OAUTH_URL`, `GIGACHAT_SCOPE`, `GIGACHAT_MODEL=GigaChat-2-Max`;
- `DEFAULT_STYLE=brief`, `HUMOR_TOPIC_STYLE=light`.

Отдельных `LLM_PROVIDER`, `LLM_API_KEY`, `LLM_MODEL` и `POST_LANGUAGE` нет. Первый LLM-запрос формирует русский `body_ru`; требуемый второй запрос должен получать этот текст и возвращать только prompt для Alice AI ART.

### 3.4 Генерация изображения: Alice AI ART (OpenAI-совместимый Images API Yandex AI Studio)

Назначение:
- генерация тематического изображения по image prompt, который должен быть подготовлен text LLM на основании готового `body_ru`.

Параметры:
- `IMAGE_PROVIDER=auto|local|yandexart` (default `auto`);
- `YANDEX_ART_API_KEY`, `YANDEX_ART_FOLDER_ID`, URL/model/size/timeout/style-параметры из `Settings`;
- `POST_WITHOUT_IMAGE_ALLOWED=false`, `IMAGE_REQUIRED=true`.

При недоступности обязательного image provider неполный черновик не сохраняется. Вызов синхронный: изображение приходит в том же ответе, разбор поддерживает и `data[].b64_json`, и `data[].url`, а media type сохраняемого data URI читается по сигнатуре байтов. Транзиентная ошибка повторяется один раз внутри вызова, вся цепочка (image prompt + генерация) — до двух раз.

Implementation status: перед Alice AI ART `ContentGenerator.generate_image()` выполняет отдельный вызов выбранного DeepSeek/GigaChat по полному `body_ru` и передаёт его результат image provider. Offline image provider сохраняет отображаемый inline SVG; `_build_image_prompt()` используется только на этом пути.

### 3.5 Локальная БД SQLite

Назначение:
- хранение событий и сущностей для аудита и анти-дублей;
- хранение weekly-данных для воскресного дайджеста.

Параметры:
- `SQLITE_PATH=data/service.sqlite3`.
- Backup-флаг в MVP отсутствует.
- Обязательные сущности: `sources` (schema placeholder, без INSERT в Stage 1), `news_raw`, `news_normalized`, `post_drafts`, `moderation_events`, `published_posts`, `weekly_summaries`.

### 3.6 Планировщик и расписание

Implemented MVP:
- runtime scheduler включается только при `SCHEDULER_ENABLED=true`, интервал `SCHEDULER_INTERVAL_SECONDS=30`;
- tick рабочего дня до окна подготовки (`PUBLISH_TIME=09:00` минус `DRAFT_LEAD_TIME_HOURS=3`, т.е. до 06:00) возвращает `waiting_draft_window`;
- `DRAFT_LEAD_TIME_HOURS=3` открывает окно подготовки черновика; внутри окна tick возвращает `daily_draft_prepared` и не публикует пост;
- Пн-Пт создается/проверяется daily draft; Сб — `skip_day`; Вс строится digest в `publish_time` или позже (раньше — `waiting_publish_time`) со стартовым состоянием `awaiting_moderation/unpublished`;
- при `SCHEDULER_AUTO_PUBLISH_APPROVED=true` tick после publish time публикует уже approved draft;
- SLA считается как `created_at + MODERATION_SLA_MINUTES`; для черновика, подготовленного до `publish_time`, дедлайн поднимается до момента публикации;
- темы сопоставлены индексом дня недели: Пн `llm_and_agents`, Вт `ai_in_business`, Ср `ai_in_development`, Чт `robotics_and_hardware`, Пт `ai_regulation_and_security`; shuffle и история ротации отсутствуют;
- `quality_score` вычисляется из длины title (`0.4 + до 0.4`) и freshness bonus (до `0.2`, линейно убывает по возрасту);
- локальный тематический ranking: число совпавших keywords, затем этот `quality_score`; после этого языковая квота снова сортирует по `quality_score`. Формулы `0.45/0.35/0.20` нет.

### 3.7 Полный реестр env/defaults implemented MVP

Имена ниже регистронезависимо маппятся Pydantic Settings из `.env`; в документации используется обычная upper-case запись:

- Pipeline: `PUBLISH_TIME=09:00`, `TIMEZONE=Europe/Moscow`, `ITEMS_PER_POST=10`, `MODERATION_REQUIRED=true`, `MODERATION_SLA_MINUTES=30`, `MODERATION_REMINDERS_MINUTES=[60,30]`, `ON_MODERATION_TIMEOUT=skip`, `DRAFT_LEAD_TIME_HOURS=3`, `MAX_REGENERATE_ATTEMPTS=0`.
- Content policy: `POST_BODY_MIN_CHARS=900`, `POST_BODY_MAX_CHARS=1400`, `RU_RATIO=0.7`, `EN_RATIO=0.3`, `DEFAULT_STYLE=brief`, `HUMOR_TOPIC_STYLE=light`, `POST_WITHOUT_IMAGE_ALLOWED=false`, `IMAGE_REQUIRED=true`, `TOPIC_SELECTION_MIN_ITEMS=3`.
- Topics: `DAILY_TOPICS=["llm_and_agents","ai_in_business","ai_in_development","robotics_and_hardware","ai_regulation_and_security"]`; `TOPIC_KEYWORDS` default определен в `app/config.py`.
- Sources: `RSS_URLS=[]`, `GNEWS_API_KEY=""`, `GNEWS_LANGUAGE=en`, `GNEWS_QUERY="artificial intelligence"`, `GNEWS_MAX_ITEMS=20`, `SOURCE_PROVIDER=auto`.
- Text providers: `CONTENT_PROVIDER=auto`, `DEEPSEEK_API_KEY=""`, `DEEPSEEK_BASE_URL=https://api.deepseek.com/v1/chat/completions`, `DEEPSEEK_MODEL=deepseek-chat`, `GIGACHAT_API_KEY=""`, `GIGACHAT_BASE_URL=https://gigachat.devices.sberbank.ru/api/v1/chat/completions`, `GIGACHAT_OAUTH_URL=https://ngw.devices.sberbank.ru:9443/api/v2/oauth`, `GIGACHAT_SCOPE=GIGACHAT_API_PERS`, `GIGACHAT_MODEL=GigaChat-2-Max`.
- Image provider: `IMAGE_PROVIDER=auto`, `YANDEX_ART_API_KEY=""`, `YANDEX_ART_FOLDER_ID=""`, `YANDEX_ART_IMAGES_URL=https://ai.api.cloud.yandex.net/v1/images/generations`, `YANDEX_ART_MODEL=aliceai-image-art-3.0`, `YANDEX_ART_IMAGE_SIZE=1024x1024`, `YANDEX_ART_REQUEST_TIMEOUT_SECONDS=120`, `YANDEX_ART_STYLE="digital illustration"`.
- Runtime/auth/storage: `SCHEDULER_ENABLED=false`, `SCHEDULER_INTERVAL_SECONDS=30`, `SCHEDULER_AUTO_PUBLISH_APPROVED=true`, `MODERATOR_LOGIN=moderator`, `MODERATOR_PASSWORD=stage1-demo`, `SESSION_COOKIE_NAME=ai_news_session`, `SESSION_TTL_MINUTES=480`, `MODERATOR_TOKEN=change-me-token`, `SQLITE_PATH=data/service.sqlite3`.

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
        IMG[Alice AI ART]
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

Диаграмма показывает реализованную внешнюю цепочку. Local content fallback создаёт детерминированный аналитический RU-текст; offline image provider использует локальный prompt и не подменяет внешний контракт.

```mermaid
sequenceDiagram
    autonumber
    participant SCH as Scheduler
    participant APP as ai-news-web-service
    participant RSS as RSS/GNews
    participant LLM as LLM Provider
    participant IMG as Alice AI ART
    participant DB as SQLite
    participant MOD as Moderator
    participant UI as Web UI
    participant PUB as Public Feed

    SCH->>APP: Tick every interval; act at/after publish_time
    APP->>RSS: Fetch news by daily topic
    RSS-->>APP: Raw candidate news
    APP->>DB: Save raw + normalized (unique insert)
    APP->>LLM: Compose coherent RU source review
    LLM-->>APP: body_ru
    APP->>LLM: body_ru + image-prompt system instruction
    LLM-->>APP: Alice AI ART image prompt
    APP->>IMG: Generate image from returned prompt
    IMG-->>APP: Image asset
    APP->>DB: Save post_draft(status=awaiting_moderation)
    APP-->>UI: Draft appears in moderation queue
    MOD->>UI: Approve / Reject / Regenerate / Reopen / Publish / Unpublish
    UI->>APP: Moderation decision API

    alt Approved before SLA deadline
        APP->>DB: Save published_posts + moderation_events
        APP-->>PUB: Publish post in public feed
    else Rejected by moderator
        APP->>DB: Save action=reject; state=rejected
    else No response before SLA
        APP->>DB: Save status=expired_sla; manual actions remain available
    end
```

## 6. Пояснение шагов Sequence Diagram

1. Планировщик делает tick с заданным интервалом; черновик дня готовится с упреждением `draft_lead_time_hours` (по умолчанию 3 ч, не раньше 00:00 того же дня), публикация — только в/после `publish_time`.
2. Сервис запрашивает новости у RSS и GNews, канонизирует URL и считает сигнатуры; уникальность БД блокирует повторную запись, текущая выборка схлопывается по URL/заголовку, но historical duplicates из candidate list по истории БД не удаляются.
3. Сервис сохраняет сырые и нормализованные данные в SQLite для трассировки и аудита.
4. Text LLM формирует аналитический материал 900–1400 символов; уникальные `{title,url}` сохраняются отдельно для нумерованного блока заголовков-гиперссылок (в UI сразу видны 3, остальные в `details`). Local fallback соблюдает тот же контракт.
5. Требуемый второй text-LLM вызов получает `body_ru` и специализированный system prompt, возвращая image prompt.
6. Alice AI ART генерирует тематическое изображение по image prompt одним синхронным вызовом.
7. Черновик переводится в `awaiting_moderation` и становится доступным в web-кабинете модератора.
8. Tick печатает напоминания в stdout, только когда целое число оставшихся минут точно равно одному из значений `MODERATION_REMINDERS_MINUTES`; отдельного канала доставки и защиты от повторов нет.
9. Если модератор подтверждает в SLA, следующий scheduler tick может опубликовать пост; `/ops/publish-approved` также публикует его немедленно.
10. Если модератор отклоняет, сервис фиксирует `rejected` с возможностью reopen/regenerate.
11. Если дедлайн нарушен, сервис фиксирует `expired_sla` без автопубликации, сохраняя ручной lifecycle.

## 7. Граница MVP и целевая архитектура

Целевыми, но не реализованными остаются: надежная доставка/dedup напоминаний (напоминания только в лог), недельный shuffle тем, составной ranking relevance/quality/freshness, персистентные pipeline runs/correlation IDs. Реализовано со времени первой редакции: подготовка черновика с упреждением, персистентные сессии и хеширование паролей, страницы `/news/{slug}` (для RSS Дзена; кнопка «Поделиться» по-прежнему открывает карточку через `?week=` и якорь), второй LLM-вызов для промпта обложки (арт-директор), миграции схемы, поверхности публикации и леджер расходов (см. дельты соответствующих changes).

## 8. Критерии готовности implemented MVP

- Базовые provider integrations доступны из локального контура и проходят smoke-проверку, включая второй LLM-вызов арт-директора, из которого строится промпт обложки.
- Авторизация модератора работает и ограничивает доступ к закрытым разделам.
- Виджет `Сводка дня` недоступен для гостя и доступен только модератору.
- Ежедневный flow проходит через модерационный gate без автопубликации при SLA timeout.
- Недельный дайджест проходит тот же ручной lifecycle и набор действий, что daily-пост: Approve, Publish, Reject, Unpublish, Hide from site, Restore, Reopen, Regenerate и Regenerate cover.
- Публичная лента публикует `body_ru` с изображением и отдельным нижним блоком ссылок. Local fallback даёт аналитический материал по демо-корпусу; offline image provider отдаёт видимый inline SVG. Для Alice AI ART image prompt готовится отдельным text-LLM вызовом. Мета-строка публикации описана в `service-spec-v1.md` §4 и здесь не дублируется. Модератору доступны логи промптов генерации. Карточки недели упорядочены по актуальности календарной даты: public Sunday digest (`week_key`) стоит выше daily-постов (`post_date`) той же недели.
- SQLite хранит сущности pipeline и действия модерации, но не отдельный журнал каждого технического шага.
