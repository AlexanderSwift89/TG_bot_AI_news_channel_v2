# Компонент APP (`ai-news-web-service`, Python 3.11)

## 1. Назначение

Компонент `APP` является центральным оркестратором сервиса.
Он управляет полным контентным циклом:

- запуск по расписанию;
- сбор и отбор новостей;
- генерация общего текста и изображения;
- передача черновика в web-кабинет модерации;
- публикация в публичную web-ленту после `approved`;
- запись всех ключевых событий в SQLite для аудита, аналитики и анти-дублей.

## 2. Границы ответственности

`APP` отвечает за:

- бизнес-правила расписания (Пн-Пт посты, Сб пропуск, Вс дайджест);
- ротацию тем недели (5 активных тем, неповтор порядка относительно прошлой недели);
- соблюдение SLA модерации (дедлайн `publish_time - 30 минут`);
- реализацию правил `on_moderation_timeout=skip_post`;
- вызовы внешних API и обработку ошибок/таймаутов;
- консистентность состояния поста в БД;
- авторизационную защиту модераторских API.

`APP` не отвечает за:

- фактическое решение модератора (человеческое решение принимает `MOD`);
- доступность внешних провайдеров (обрабатывает сбои, но не управляет их SLA);
- хранение вне SQLite (на Этапе 1 только локальная БД).

## 3. Логика работы (ежедневный pipeline)

### 3.1 Инициация

1. Планировщик запускает подготовку черновика за `2-3` часа до `publish_time`.
2. Для даты выбирается тема дня по недельной ротации.

### 3.2 Сбор и отбор новостей

1. `APP` запрашивает кандидатов из RSS и GNews.
2. Нормализует данные в модель `NormalizedNewsItem`.
3. Выполняет дедупликацию по истории:
   - strict-match по `canonical_url`;
   - exact-match по `dedup_signature`.
4. Ранжирует кандидатов:
   - `final_score = 0.45*relevance + 0.35*quality + 0.20*freshness`.
5. Формирует итоговый набор (`items_per_post`) с diversity-ограничениями.
6. Проверяет квоту `RU/EN = 70/30`; при отклонении фиксирует причину в логах и БД.

### 3.3 Генерация контента

1. Передает в LLM структурированный контекст: тема дня, выбранные новости, style guide.
2. Получает `draft_text` на русском языке.
3. Формирует `image_prompt` и вызывает `YandexART`.
4. Собирает **общий пост** как суммаризацию выбранных статей.
5. Обязательно сохраняет список ссылок на статьи-источники (`source_links`).
6. Если изображение не получено после retry, публикация запрещается: черновик переводится в `skipped` с фиксацией причины.

### 3.4 Модерация и публикация

1. Сохраняет черновик в `post_drafts` со статусом `awaiting_moderation`.
2. Делает черновик доступным в разделе `Кабинет модератора` (только после авторизации).
3. Отправляет напоминания о дедлайне (`-60`, `-30` минут).
4. При `approved` до дедлайна:
   - планирует публикацию строго в `publish_time` (немедленная публикация запрещена);
   - публикует в публичную web-ленту;
   - сохраняет `public_post_id` и/или `public_url`.
5. При `rejected`:
   - фиксирует событие отказа;
   - помечает пост как `skipped`.
6. При timeout SLA:
   - фиксирует `expired_sla`;
   - не публикует пост (`skip_post`).

#### 3.4.1 Минимальный контракт взаимодействия через Web API

Ролевой доступ:

- публичный доступ только к разделу `Публичная лента`;
- разделы `Кабинет модератора` и `Состояние pipeline` только для авторизованного модератора;
- виджет `Сводка дня` только для модератора.

Поток модерации:

1. `APP -> UI`: черновик доступен в `GET /api/moderation/pending`.
2. `UI -> APP`: `POST /api/moderation/{draft_id}/approve`, `POST /api/moderation/{draft_id}/reject` или `POST /api/moderation/{draft_id}/regenerate`.
3. `APP` принимает решение только если:
   - сессия модератора валидна;
   - `draft_id` в статусе `awaiting_moderation`;
   - решение получено до `moderation_deadline_at`.
4. Повторные submit для уже закрытого `draft_id` не меняют финальный статус (идемпотентность).

Lifecyle `Request regenerate` (норматив Stage 1):

1. Допускается только для `awaiting_moderation` и только до `moderation_deadline_at`.
2. APP атомарно закрывает текущий `draft_id` в статус `superseded`.
3. APP создает новый черновик с новым `draft_id`, `parent_draft_id=<старый draft_id>`, `regenerate_attempt = previous + 1`.
4. `moderation_deadline_at` у нового черновика наследуется от исходного (без продления SLA окна).
5. APP пишет событие `moderation_events.event_type='regenerate_requested'` с `request_id`.
6. Решения `approve/reject` принимаются только для актуального `draft_id` со статусом `awaiting_moderation`.
7. Лимит перегенераций: `max_regenerate_attempts=2` (конфигурируемо); при превышении запрос отклоняется и логируется.

Поток публикации:

1. При `approved` `APP` публикует пост в публичный web-feed.
2. В БД фиксируются `public_post_id`/`public_url`, `published_at`.
3. Публикация допускается только при наличии валидного `image_url` (или эквивалентного image-asset).

Поток weekly digest:

1. В воскресенье по `publish_time` APP агрегирует опубликованные daily-посты за `week_key`.
2. Формирует weekly summary и публикует в публичной web-ленте как отдельный материал.
3. Сохраняет запись в `weekly_summaries` и привязывает `public_url` weekly-материала.
4. Отдает weekly-материал через публичный API (`/api/public/digest/latest`, `/api/public/digest/{week_key}`).

## 4. Внутренние подкомпоненты APP (логические модули)

- `scheduler` — планирование daily/weekly задач.
- `topic-rotation` — недельное распределение тем.
- `ingestion` — загрузка новостей из RSS/GNews.
- `normalizer` — унификация структуры и очистка полей.
- `deduplicator` — проверка дублей по URL/сигнатурам.
- `content-builder` — подготовка LLM prompt и постобработка общего поста.
- `image-builder` — генерация изображения и контроль результата.
- `moderation-gateway` — очередь модерации, прием решения, SLA-контроль.
- `publisher` — публикация в web-ленту и запись метаданных.
- `auth` — сессии модератора и проверка доступа к закрытым API.
- `repository` — CRUD и запросы к SQLite.
- `observability` — логи, техуведомления, диагностика.

## 5. Внешние взаимодействия

```mermaid
sequenceDiagram
    autonumber
    participant SCH as Scheduler
    participant APP as APP
    participant DB as SQLite DB
    participant RSS as RSS Sources
    participant GNEWS as GNews API
    participant LLM as LLM API
    participant IMG as Image API (YandexART)
    participant UI as Web UI
    participant MOD as Moderator
    participant PUB as Public user

    SCH->>APP: Trigger daily pipeline(run_date, publish_time)
    APP->>DB: Load config, topic rotation, prior history
    DB-->>APP: topic_plan + constraints

    par Collect RSS
        APP->>RSS: Fetch feeds by topic keywords
        RSS-->>APP: Candidate items
    and Collect GNews
        APP->>GNEWS: Search by topic and time window
        GNEWS-->>APP: Candidate items
    end

    APP->>APP: Normalize + deduplicate + rank
    APP->>DB: Persist normalized news and selection audit
    APP->>LLM: Generate RU summary post
    LLM-->>APP: draft_text
    APP->>IMG: Generate cover image
    IMG-->>APP: image_url/image_blob
    APP->>DB: Save draft(status=awaiting_moderation, deadline_at)
    APP-->>UI: Show draft in moderation queue
    MOD->>UI: Approve or Reject
    UI->>APP: moderation decision API call

    alt Approved before SLA deadline
        APP->>DB: Save published metadata
        APP-->>PUB: Show post in public feed
    else Rejected by moderator
        APP->>DB: Update status=skipped(reason=rejected)
    else SLA timeout
        APP->>DB: Update status=skipped(reason=expired_sla)
    end
```

## 6. Контракты внутреннего API APP

### 6.1 `plan_daily_topic(run_date) -> TopicPlan`

```json
{
  "run_date": "2026-07-29",
  "timezone": "Europe/Moscow"
}
```

```json
{
  "topic_id": "ai_safety",
  "topic_title": "Безопасность ИИ",
  "style": "popular",
  "is_humor_style": false,
  "week_key": "2026-W31"
}
```

### 6.2 `collect_candidates(topic, window) -> CandidateNews[]`

```json
{
  "topic_id": "ai_safety",
  "from_ts": "2026-07-28T00:00:00+03:00",
  "to_ts": "2026-07-29T00:00:00+03:00",
  "target_items": 5
}
```

### 6.3 `build_post_draft(topic, selected_news) -> DraftPost`

```json
{
  "draft_text": "Готовый общий пост...",
  "image_prompt": "Иллюстрация по теме ...",
  "source_links": [
    "https://example.com/news-1"
  ]
}
```

### 6.4 `start_moderation(draft_id) -> ModerationTicket`

```json
{
  "ticket_id": "mod-20260729-1042",
  "status": "awaiting_moderation",
  "moderator_user_id": "mod-01",
  "sent_at": "2026-07-29T06:10:00+03:00"
}
```

### 6.5 `finalize_post(ticket_id, decision) -> FinalizationResult`

```json
{
  "final_status": "published",
  "public_post_id": "post-20260729-1042",
  "public_url": "/news/post-20260729-1042",
  "published_at": "2026-07-29T08:30:02+03:00"
}
```

## 7. Машина состояний поста (обязательная)

```mermaid
stateDiagram-v2
    [*] --> draft_created
    draft_created --> awaiting_moderation: start_moderation

    awaiting_moderation --> approved: moderator_approved
    awaiting_moderation --> rejected: moderator_rejected
    awaiting_moderation --> expired_sla: deadline_passed
    awaiting_moderation --> superseded: regenerate_requested
    superseded --> awaiting_moderation: new_draft_created

    approved --> published: publish_success
    approved --> skipped: publish_failed_unrecoverable

    rejected --> skipped: finalize_rejected
    expired_sla --> skipped: finalize_timeout

    published --> [*]
    skipped --> [*]
```

Правила:

- переход к `published` допустим только из `approved`;
- при `expired_sla` итог всегда `skipped`;
- публикация approved-черновика выполняется только в `publish_time`;
- при `regenerate` создается новый `draft_id`, а старый переводится в `superseded`;
- `draft_created` используется как внутреннее transient-состояние APP; в БД v1 первый персистентный статус — `awaiting_moderation`;
- повторная публикация для одного `draft_id` запрещена.

## 8. Нефункциональные требования к APP

- Идемпотентность запуска задач: повторный запуск не должен давать двойную публикацию.
- Идемпотентность moderation submit: дубли submit не должны повторно менять состояние `post_drafts`.
- Наблюдаемость: логирование каждого этапа с `correlation_id` пайплайна дня.
- Деградация при ошибках провайдеров: фиксировать причину и завершать пайплайн предсказуемым статусом.
- Конфигурируемость: расписание, квоты, стиль, SLA и источники управляются конфигом.
