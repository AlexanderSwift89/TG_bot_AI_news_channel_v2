# Компонент APP (`ai-news-web-service`, Python 3.11)

## Статус

Основной текст описывает implemented MVP. Примеры в разделе «Целевая архитектура» не являются доступными Python/HTTP-контрактами.

## 1. Назначение

Компонент `APP` является центральным оркестратором сервиса.
Он управляет полным контентным циклом:

- запуск по расписанию;
- сбор и отбор новостей;
- генерация общего текста и изображения;
- передача черновика в web-кабинет модерации;
- публикация в публичную web-ленту после `approved`;
- запись черновиков, успешных модерационных действий, публикаций и дайджестов в SQLite.

## 2. Границы ответственности

`APP` отвечает за:

- бизнес-правила расписания (Пн-Пт посты, Сб пропуск, Вс дайджест);
- фиксированное сопоставление пяти тем рабочим дням по индексу `daily_topics`;
- SLA модерации: `moderation_deadline_at = UTC created_at + moderation_sla_minutes`;
- реализацию `ON_MODERATION_TIMEOUT=skip`;
- вызовы внешних API и обработку ошибок/таймаутов;
- консистентность состояния поста в БД;
- авторизационную защиту модераторских API.

`APP` не отвечает за:

- фактическое решение модератора (человеческое решение принимает `MOD`);
- доступность внешних провайдеров (обрабатывает сбои, но не управляет их SLA);
- хранение вне SQLite (на Этапе 1 только локальная БД).

## 3. Логика работы (ежедневный pipeline)

### 3.1 Инициация

1. Runtime scheduler делает tick каждые `SCHEDULER_INTERVAL_SECONDS` (default 30), если `SCHEDULER_ENABLED=true`.
2. До `PUBLISH_TIME` (default `09:00`, `Europe/Moscow`) tick ничего не создает. `DRAFT_LEAD_TIME_HOURS=3` сейчас не используется.
3. Для Пн-Пт тема выбирается по индексу weekday в `DAILY_TOPICS`; недельного shuffle нет.

### 3.2 Сбор и отбор новостей

1. `APP` запрашивает кандидатов из RSS и GNews.
2. Нормализует данные в модель `NormalizedNewsItem`.
3. Вычисляет `canonical_url` и exact `dedup_signature`; SQLite игнорирует повторную вставку только по уникальной паре `(canonical_url, dedup_signature)`. Важно: текущий in-memory candidate list при этом не фильтруется по истории БД, поэтому полноценный historical dedup перед генерацией еще не реализован.
4. `quality_score` складывается из длины title (`0.4 + до 0.4`) и freshness bonus (до `0.2`, линейно убывает по возрасту). Тематический отбор: LLM возвращает индексы либо local fallback сортирует по числу keyword-match, затем `quality_score`.
5. Языковой отбор сортирует по `quality_score`, берет квоту RU/EN и при дефиците дополняет лучшими оставшимися элементами. Отдельных freshness/diversity scoring и формулы `0.45/0.35/0.20` нет.
6. Проверяет квоту `RU/EN = 70/30`; при отклонении сохраняет причину в `post_drafts.metadata_json`.

### 3.3 Генерация контента

1. Передаёт в text LLM тему дня и выбранные статьи.
2. Получает `body_ru`: самостоятельный аналитический материал на русском (факт/вопрос в начале, без мета-описаний процесса), а не список ссылок.
3. Сохраняет URL использованных статей отдельно в `source_links`; публичный UI выводит их после `body_ru` в нижнем блоке `Статьи-источники`.
4. Сохраняет все использованные content/image prompts в `metadata_json.prompt_logs_json` для аудита модератором.
5. Передаёт готовый `body_ru` в DeepSeek или GigaChat отдельным запросом со специализированным system prompt для подготовки image prompt.
6. Передаёт полученный image prompt в `YandexART`.
7. Если изображение не получено, черновик всё равно сохраняется. При последующей попытке публикации и `IMAGE_REQUIRED=true` он переводится `approved -> skipped` с `skip_reason="image missing"`.

Implementation status:
- local fallback `_generate_post_local()` возвращает детерминированный аналитический RU-текст без URL, без независимых bullet-карточек и без мета-фраз вроде `Тема дня:`;
- для YandexART шаг 5 реализован отдельным вызовом выбранного DeepSeek/GigaChat по полному `body_ru`; результат передаётся image provider;
- локальный шаблон prompt используется только offline image provider;
- prompt logs доступны в кабинете модератора, pipeline UI и `GET /api/moderation/{draft_id}/prompts`.

### 3.4 Модерация и публикация

1. Сохраняет черновик в `post_drafts` со статусом `awaiting_moderation`.
2. Делает черновик доступным в разделе `Кабинет модератора` (только после авторизации).
3. Scheduler печатает напоминание в stdout при точном совпадении целого `remaining_minutes` с `MODERATION_REMINDERS_MINUTES`; персистентной доставки и дедупликации напоминаний нет.
4. При `approved` до дедлайна:
   - scheduler tick в/после `publish_time` публикует при `SCHEDULER_AUTO_PUBLISH_APPROVED=true`;
   - `/ops/publish-approved` может опубликовать approved draft немедленно;
   - сохраняет строку `published_posts`; `public_url` вычисляется API как `/news/{integer id}`, но такой HTML-route не зарегистрирован.
5. При `rejected`:
   - фиксирует событие отказа;
   - помечает пост как `skipped`.
6. При timeout SLA:
   - фиксирует `expired_sla`;
   - не публикует пост; итоговый state — `skipped` (`ON_MODERATION_TIMEOUT=skip`).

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
2. APP закрывает текущий `draft_id` в статус `superseded`; операция состоит из нескольких commit и не является атомарной транзакцией.
3. APP создает новый черновик с новым `draft_id`, `parent_draft_id=<старый draft_id>`, `regenerate_attempt = previous + 1`.
4. `moderation_deadline_at` у нового черновика наследуется от исходного (без продления SLA окна).
5. APP пишет строку `moderation_events` с `action='regenerate'`, `actor`, `request_id` и optional `comment_text`.
6. Решения `approve/reject` принимаются только для актуального `draft_id` со статусом `awaiting_moderation`.
7. Лимит перегенераций: `max_regenerate_attempts=2` (конфигурируемо); при превышении запрос отклоняется (`409` в canonical API), отдельная audit-запись не создаётся. Тот же `409` возвращается при попытке модерации после истечения SLA (`moderation SLA expired`).

Поток публикации:

1. При `approved` публикацию выполняет scheduler tick либо ops endpoint.
2. В БД фиксируются integer `id`, UUID `draft_id`, `post_date`, контент и UTC-naive `created_at`; `public_url` не хранится.
3. Публикация допускается только при наличии валидного `image_url` (или эквивалентного image-asset).

Поток weekly digest:

1. В воскресенье в/после `publish_time` APP агрегирует пять дат Пн-Пт.
2. `week_key` в текущем scheduler равен ISO-дате воскресенья, а не ISO week (`2026-W31`).
3. Формирует тело с префиксом `Недельный AI digest:` и сохраняет/заменяет строку `weekly_summaries`; отдельного факта публикации и stored `public_url` нет.
4. Отдает weekly-материал через публичный API (`/api/public/digest/latest`, `/api/public/digest/{week_key}`).

## 4. Внутренние подкомпоненты APP (логические модули)

- `scheduler` — планирование daily/weekly задач.
- `topic mapping` — фиксированное сопоставление weekday -> позиция в `DAILY_TOPICS`.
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

Ниже показан реализованный целевой flow для YandexART. Offline image provider использует локальный детерминированный prompt и не считается проверкой внешней LLM/YandexART-цепочки.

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

    SCH->>APP: Tick at interval
    APP->>APP: Check local publish_time and weekday

    par Collect RSS
        APP->>RSS: Fetch feeds by topic keywords
        RSS-->>APP: Candidate items
    and Collect GNews
        APP->>GNEWS: Search by topic, language and max items
        GNEWS-->>APP: Candidate items
    end

    APP->>APP: Normalize + DB insert uniqueness + thematic/quota selection
    APP->>DB: Persist raw, normalized and draft metadata
    APP->>LLM: Generate coherent RU review
    LLM-->>APP: body_ru
    APP->>LLM: body_ru + dedicated image-prompt system instruction
    LLM-->>APP: image_prompt
    APP->>IMG: Generate cover from image_prompt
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

## 6. Целевая архитектура: возможные внутренние контракты (НЕ Stage 1 shapes)

Функции `plan_daily_topic`, `collect_candidates`, `build_post_draft`, `start_moderation` и `finalize_post` ниже в MVP отсутствуют. Примеры задают направление будущей декомпозиции и **не** являются implemented API / текущими идентификаторами Stage 1.

Сверка с фактическим Stage 1 (чтобы не путать при беглом чтении):
- `week_key` сейчас — ISO-дата воскресенья (`2026-08-02`), не ISO week (`2026-W31`);
- статус черновика в API/БД — поле `state`, не `status` / `final_status`;
- `public_url` вычисляется как `/news/{integer id}` и не хранится; slug вида `/news/post-...` не используется;
- в текущем коде используются методы `AINewsService`, а не функции ниже.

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
- scheduler публикует approved-черновик в/после `publish_time`; ops endpoint может опубликовать раньше;
- при `regenerate` создается новый `draft_id`, а старый переводится в `superseded`;
- `draft_created` используется как внутреннее transient-состояние APP; в БД v1 первый персистентный статус — `awaiting_moderation`;
- повторная публикация для одного `draft_id` запрещена.

## 8. Нефункциональные требования к APP

- Идемпотентность запуска задач: повторный запуск не должен давать двойную публикацию.
- Идемпотентность moderation submit: дубли submit не должны повторно менять состояние `post_drafts`.
- Текущий endpoint pipeline строит приближенный статус из последнего `post_drafts`; персистентного `run_id`/`correlation_id` нет. Любое значение `/api/pipeline/status/{run_id}` возвращает тот же latest draft и лишь отражает переданную строку в ответе.
- Деградация при ошибках провайдеров: фиксировать причину и завершать пайплайн предсказуемым статусом.
- Конфигурируемость: расписание, квоты, стиль, SLA и источники управляются конфигом.
