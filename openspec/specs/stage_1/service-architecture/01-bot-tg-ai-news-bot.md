# Компонент BOT (`tg-ai-news-bot`, Python 3.11)

## 1. Назначение

Компонент `BOT` является центральным оркестратором сервиса.
Он управляет полным контентным циклом:

- запуск по расписанию;
- сбор и отбор новостей;
- генерация текста и изображения;
- передача черновика на модерацию;
- публикация в Telegram-канал после `approved`;
- запись всех ключевых событий в SQLite для аудита, аналитики и анти-дублей.

## 2. Границы ответственности

`BOT` отвечает за:

- бизнес-правила расписания (Пн-Пт посты, Сб пропуск, Вс дайджест);
- ротацию тем недели (5 активных тем, неповтор порядка относительно прошлой недели);
- соблюдение SLA модерации (дедлайн `publish_time - 30 минут`);
- реализацию правил `on_moderation_timeout=skip_post`;
- вызовы внешних API и обработку ошибок/таймаутов;
- консистентность состояния поста в БД.

`BOT` не отвечает за:

- фактическое решение модератора (человеческое решение принимает `MOD`);
- доступность внешних провайдеров (обрабатывает сбои, но не управляет их SLA);
- хранение вне SQLite (на Этапе 1 только локальная БД).

## 3. Логика работы (ежедневный pipeline)

### 3.1 Инициация

1. Планировщик запускает подготовку черновика за `2-3` часа до `publish_time`.
2. Для даты выбирается тема дня по недельной ротации.

### 3.2 Сбор и отбор новостей

1. `BOT` запрашивает кандидатов из RSS и GNews.
2. Приводит данные к единой нормализованной модели `NormalizedNewsItem`:
   - `external_id` (`string`) - стабильный идентификатор источника (если отсутствует, вычисляется hash от `source_name + canonical_url + published_at`).
   - `source_type` (`rss|gnews`) - тип канала получения.
   - `source_name` (`string`) - человекочитаемое имя источника.
   - `source_domain` (`string`) - домен источника для правил доверия/blacklist.
   - `canonical_url` (`string`) - очищенный URL (без UTM/трекеров, с нормализованным протоколом/хостом).
   - `title_original` (`string`) - заголовок как в источнике.
   - `title_normalized` (`string`) - заголовок после очистки от шумовых префиксов/суффиксов.
   - `snippet` (`string`) - краткий фрагмент из источника (до ~500 символов).
   - `content_hint` (`string|null`) - дополнительный текст из API-провайдера (если есть).
   - `lang_detected` (`ru|en|other`) - язык, определенный детектором.
   - `published_at` (`datetime`) - время публикации в UTC.
   - `collected_at` (`datetime`) - время, когда элемент получен ботом.
   - `topic_id` (`string`) - тема дня, в контексте которой найдена новость.
   - `relevance_score` (`float 0..1`) - релевантность теме.
   - `quality_score` (`float 0..1`) - эвристика качества (полнота, отсутствие кликбейта, авторитет домена).
   - `freshness_score` (`float 0..1`) - оценка свежести относительно `publish_time`.
   - `dedup_signature` (`string`) - сигнатура для дедупликации (hash от нормализованных `title + domain + key_entities`).
   - `is_duplicate` (`bool`) - флаг дубля относительно текущего окна и истории.
   - `duplicate_of` (`string|null`) - ссылка на `external_id` исходной записи, если это дубль.
   - `moderation_flags` (`string[]`) - технические флаги риска (`paywall`, `broken_link`, `low_confidence_lang`, `suspected_ad`).
3. Выполняет дедупликацию по истории (`news_normalized`, `published_posts`) в детерминированном режиме v1:
   - strict-match по `canonical_url`;
   - exact-match по `dedup_signature`.
   Примечание: fuzzy-дедупликация переносится в backlog `v1.1+`.
4. Ранжирует кандидатов по итоговому score:
   - `final_score = 0.45*relevance + 0.35*quality + 0.20*freshness`;
   - штрафы за `moderation_flags` и домены с пониженным доверием.
5. Формирует итоговый набор карточек под целевой размер поста (`items_per_post`) с ограничениями:
   - не более 1 новости на домен подряд;
   - обязательно минимум 1 новость из RU и 1 из EN при наличии кандидатов;
   - при дефиците кандидатов допускается уменьшение числа карточек с фиксацией причины.
6. Проверяет целевую квоту `RU/EN = 70/30`; при отклонении фиксирует причину в логах и БД.

### 3.3 Генерация контента

1. Отправляет в LLM структурированный контекст:
   - тема дня;
   - список выбранных новостей;
   - требования к стилю и языку.
2. Получает черновик текста поста на русском языке.
3. Формирует prompt для изображения и вызывает `DALL-E 3`.

#### 3.3.1 Как формируется список выбранных новостей для генерации

Перед вызовом LLM `BOT` готовит массив `selected_news_for_llm[]` (обычно 3-5 элементов):

1. Берет top-N после ранжирования из `3.2`.
2. Применяет diversity-правила:
   - разные источники/домены;
   - отсутствие двух почти идентичных инфоповодов;
   - покрытие ключевых подтем внутри `topic_id`.
3. Для каждой новости строит объект:
   - `item_no` - порядковый номер;
   - `headline_ru` - заголовок (при необходимости машинный перевод EN->RU для контекста);
   - `headline_original` - оригинальный заголовок;
   - `summary_input` - 1-3 факта без оценочных суждений;
   - `source_name`, `source_domain`, `published_at`, `url`;
   - `confidence` - confidence score данных (влияет на осторожность формулировок).
4. Удаляет лишний шум для prompt (UTM, длинные хвосты, спецсимволы, дубли фактов).
5. Проверяет лимит токенов и сжимает поля при необходимости в приоритете:
   - сначала сокращается `summary_input`,
   - затем уменьшается количество элементов (последним удаляется наименее релевантный).

#### 3.3.2 Формализация требований к стилю и языку

Требования передаются в LLM в виде явного контракта `StyleGuide`:

- `language = ru`: итоговый текст всегда на русском.
- `tone = informative_friendly`: нейтрально-дружелюбный, без канцелярита.
- `clarity`: короткие абзацы, простой синтаксис, минимум сложных конструкций.
- `factuality`: только факты из входного контекста, без выдуманных деталей.
- `uncertainty_policy`: при низком `confidence` использовать маркеры неопределенности ("по данным источника", "сообщается, что").
- `no_hype`: запрет кликбейтных/агрессивных формулировок и манипулятивных оценок.
- `length_target`: целевой размер поста (настраиваемый, например 900-1400 символов).
- `structure_required`:
  - короткий заголовок поста;
  - 3-5 пунктов с новостями;
  - финальная строка с выводом/контекстом дня;
  - блок `Источники:` со ссылками в конце.
- `emoji_policy`: не более 1-2 уместных emoji на весь пост (или 0, если стиль недели строгий).
- `forbidden`:
  - политическая/юридическая категоричность без подтверждения;
  - токсичная или дискриминационная лексика;
  - призывы, не относящиеся к тематике канала.

#### 3.3.3 Детализация формирования prompt для изображения

`BOT` формирует `image_prompt` как композицию из контролируемых блоков:

1. `SubjectBlock` - главная сцена по теме дня (`topic_id`) + 1-2 ключевые сущности из top-новостей.
2. `StyleBlock` - художественный стиль недели:
   - `flat editorial illustration` / `semi-realistic digital art` / `minimalistic infographic style`;
   - без узнаваемых логотипов и брендов.
3. `MoodAndColorBlock` - настроение и палитра (например, "calm, optimistic, blue-violet palette").
4. `CompositionBlock` - требования к композиции:
   - центральный объект + фоновые контекстные элементы;
   - безопасные поля под текст оверлея (если используется в канале).
5. `SafetyBlock` - ограничения:
   - no violence, no hate symbols, no political propaganda;
   - no photorealistic portraits of real persons;
   - no copyrighted characters/trademarks.
6. `OutputBlock` - технические параметры:
   - `aspect_ratio` (например, `1:1`);
   - высокая читаемость в мобильной ленте;
   - отсутствие мелкого текста внутри изображения.

Шаблон (концептуально):

```text
[SUBJECT]
Topic: {topic_title}
Key signals: {key_entities_from_selected_news}

[STYLE]
Visual style: {weekly_visual_style}
Mood/colors: {mood_palette}

[COMPOSITION]
{composition_rules}

[SAFETY]
{safety_rules}

[OUTPUT]
{output_constraints}
```

### 3.4 Модерация и публикация

1. Сохраняет черновик в `post_drafts` со статусом `awaiting_moderation`.
2. Отправляет модератору сообщение с контентом и действиями `Approve/Reject`.
3. Отправляет напоминания о дедлайне (`-60`, `-30` минут).
4. При `approved` до дедлайна:
   - планирует публикацию строго в `publish_time` (немедленная публикация запрещена);
   - сохраняет факт публикации и `message_id`.
5. При `rejected`:
   - фиксирует событие отказа;
   - помечает пост как `skipped`.
6. При timeout SLA:
   - фиксирует `expired_sla`;
   - не публикует пост (`skip_post`).

#### 3.4.1 Минимальный контракт взаимодействия через Telegram Bot API

`BOT` использует три TG-идентификатора:

- `TELEGRAM_MODERATOR_USER_ID` - `user_id` модератора для проверки `callback_query.from.id`;
- `TELEGRAM_MODERATOR_CHAT_ID` - `chat_id` личного чата модератора для отправки карточки на review;
- `TELEGRAM_CHANNEL_ID` - целевой канал публикации approved-поста.

Поток модерации:

1. `BOT -> TG`: отправка карточки черновика в `TELEGRAM_MODERATOR_CHAT_ID` через `sendMessage` (или `sendPhoto` при наличии превью) c `InlineKeyboardMarkup`.
2. Кнопки модерации передают payload формата `draft:{draft_id}:{decision}`.
3. `TG -> BOT`: входящий `callback_query` содержит решение `approve/reject`.
4. `BOT` принимает решение только если:
   - `callback_query.from.id == TELEGRAM_MODERATOR_USER_ID`;
   - `draft_id` находится в статусе `awaiting_moderation`;
   - решение получено до `moderation_deadline_at`.
5. Повторные callback для уже закрытого `draft_id` не меняют финальный статус и только журналируются.

Поток публикации:

1. При статусе `approved` `BOT -> TG` публикует пост в `TELEGRAM_CHANNEL_ID` (`sendPhoto` или `sendMessage` по политике изображения).
2. Из ответа TG фиксируются `telegram_message_id`, `channel_id`, `published_at`.

Примечание: полный внешний контракт методов Telegram и форматов payload фиксируется в `04-external-scenarios-and-api-contracts.md`.

## 4. Внутренние подкомпоненты BOT (логические модули)

- `scheduler` — планирование daily/weekly задач.
- `topic-rotation` — недельное распределение тем.
- `ingestion` — загрузка новостей из RSS/GNews.
- `normalizer` — унификация структуры и очистка полей.
- `deduplicator` — проверка дублей по URL/сигнатурам.
- `content-builder` — подготовка LLM prompt и постобработка текста.
- `image-builder` — генерация изображения и контроль результата.
- `moderation-gateway` — отправка черновика, прием решения, SLA-контроль.
- `publisher` — публикация поста и запись метаданных.
- `repository` — CRUD и запросы к SQLite.
- `observability` — логи, техуведомления, диагностика.

## 5. Внешние взаимодействия

```mermaid
sequenceDiagram
    autonumber
    participant SCH as Scheduler
    participant BOT as BOT
    participant DB as SQLite DB
    participant RSS as RSS Sources
    participant GNEWS as GNews API
    participant LLM as LLM API
    participant IMG as Image API (DALL-E 3)
    participant TG as Telegram Bot API
    participant MOD as Moderator

    SCH->>BOT: Trigger daily pipeline(run_date, publish_time)
    BOT->>DB: Load config, topic rotation, prior history
    DB-->>BOT: topic_plan + constraints

    par Collect RSS
        BOT->>RSS: Fetch feeds by topic keywords
        RSS-->>BOT: Candidate items
    and Collect GNews
        BOT->>GNEWS: Search by topic and time window
        GNEWS-->>BOT: Candidate items
    end

    BOT->>BOT: Normalize + deduplicate + rank
    BOT->>DB: Persist normalized news and selection audit

    BOT->>LLM: Generate RU post draft from selected_news + style_guide
    LLM-->>BOT: draft_text
    BOT->>IMG: Generate cover image from image_prompt
    IMG-->>BOT: image_url/image_blob

    BOT->>DB: Save draft(status=awaiting_moderation, deadline_at)
    BOT->>TG: Send moderation card (Approve/Reject)
    TG-->>MOD: Deliver draft for review
    MOD->>TG: Decision click (Approve/Reject)
    TG-->>BOT: Callback with decision

    alt Approved before SLA deadline
        BOT->>TG: Publish post to channel
        TG-->>BOT: message_id
        BOT->>DB: Update status=published, save message_id
    else Rejected by moderator
        BOT->>DB: Update status=skipped(reason=rejected)
    else SLA timeout
        BOT->>DB: Update status=skipped(reason=expired_sla)
    end
```

Шаги процесса:

1. Планировщик инициирует daily run и передает контекст даты публикации.
2. `BOT` получает из `DB` конфигурацию и ротацию темы.
3. `BOT` параллельно собирает кандидатов из `RSS` и `GNews`.
4. Выполняет нормализацию, дедупликацию, ранжирование и сохраняет аудит отбора.
5. Вызывает `LLM` для текста и `IMG` для иллюстрации.
6. Отправляет черновик модератору через `TG` и ожидает решение до SLA-дедлайна.
7. По ветке `approved/rejected/expired_sla` завершает цикл обновлением статуса в `DB` и публикацией при необходимости.

## 6. Контракты внутреннего API BOT

Ниже зафиксированы внутренние сервисные контракты (уровень приложения), которые должны быть стабильны между модулями.

### 6.0 Внутренние компоненты и связи (граф)

```mermaid
flowchart LR
    SCH[scheduler] --> TOP[topic-rotation]
    SCH --> ING[ingestion]
    TOP --> ING
    ING --> NOR[normalizer]
    NOR --> DED[deduplicator]
    DED --> SEL[selection/ranking]
    SEL --> CBU[content-builder]
    SEL --> IBU[image-builder]
    CBU --> MODG[moderation-gateway]
    IBU --> MODG
    MODG --> PUB[publisher]

    REPO[(repository / SQLite)] <--> TOP
    REPO <--> ING
    REPO <--> NOR
    REPO <--> DED
    REPO <--> SEL
    REPO <--> CBU
    REPO <--> IBU
    REPO <--> MODG
    REPO <--> PUB

    OBS[observability] -. events/logs .-> SCH
    OBS -. events/logs .-> ING
    OBS -. events/logs .-> CBU
    OBS -. events/logs .-> MODG
    OBS -. events/logs .-> PUB
```

### 6.1 `plan_daily_topic(run_date) -> TopicPlan`

Вход:

```json
{
  "run_date": "2026-07-29",
  "timezone": "Europe/Moscow"
}
```

Выход:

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

Вход:

```json
{
  "topic_id": "ai_safety",
  "from_ts": "2026-07-28T00:00:00+03:00",
  "to_ts": "2026-07-29T00:00:00+03:00",
  "target_items": 5
}
```

Выход:

```json
[
  {
    "source_type": "rss",
    "source_name": "MIT Technology Review",
    "url": "https://example.com/news-1",
    "title": "Example title",
    "lang": "en",
    "published_at": "2026-07-28T18:00:00+03:00",
    "snippet": "..."
  }
]
```

### 6.3 `build_post_draft(topic, selected_news) -> DraftPost`

Вход:

```json
{
  "topic_id": "ai_safety",
  "style": "popular",
  "language": "ru",
  "items": [
    {
      "url": "https://example.com/news-1",
      "title": "Example title",
      "summary_input": "..."
    }
  ]
}
```

Выход:

```json
{
  "draft_text": "Готовый текст поста...",
  "image_prompt": "Иллюстрация по теме ...",
  "source_links": [
    "https://example.com/news-1"
  ]
}
```

### 6.4 `start_moderation(draft_id) -> ModerationTicket`

Вход:

```json
{
  "draft_id": 1042,
  "deadline_at": "2026-07-29T08:00:00+03:00"
}
```

Выход:

```json
{
  "ticket_id": "mod-20260729-1042",
  "status": "awaiting_moderation",
  "moderator_chat_id": "123456789",
  "sent_at": "2026-07-29T06:10:00+03:00"
}
```

### 6.5 `finalize_post(ticket_id, decision) -> FinalizationResult`

Вход:

```json
{
  "ticket_id": "mod-20260729-1042",
  "decision": "approved",
  "decision_at": "2026-07-29T07:52:00+03:00"
}
```

Выход:

```json
{
  "final_status": "published",
  "telegram_message_id": 7842,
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
- `draft_created` используется как внутреннее transient-состояние BOT; в БД v1 первый персистентный статус — `awaiting_moderation`;
- повторная публикация для одного `draft_id` запрещена.

## 8. Нефункциональные требования к BOT

- Идемпотентность запуска задач: повторный запуск не должен давать двойную публикацию.
- Идемпотентность TG-callback: дубли update/callback не должны повторно менять состояние `post_drafts`.
- Наблюдаемость: логирование каждого этапа с `correlation_id` пайплайна дня.
- Деградация при ошибках провайдеров: фиксировать причину и завершать пайплайн предсказуемым статусом.
- Конфигурируемость: расписание, квоты, стиль, SLA и источники управляются конфигом.
