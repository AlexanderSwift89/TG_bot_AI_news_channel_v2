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
2. Окно подготовки черновика открывается в `PUBLISH_TIME` минус `DRAFT_LEAD_TIME_HOURS` (default `09:00 - 3ч = 06:00`, `Europe/Moscow`, но не раньше `00:00` того же дня). До окна tick возвращает `waiting_draft_window`, внутри окна создает черновик и возвращает `daily_draft_prepared`, а публикует его только в `PUBLISH_TIME` или позже. Ручная инициация доступна модератору через `POST /api/moderation/generate`: она создает daily-драфт на текущую дату сервисного часового пояса в любое время, а последующий tick переиспользует его. Повторный вызов не блокируется наличием черновика: сервис дописывает новую версию (`parent_draft_id`, `regenerate_attempts + 1`), возвращает `previous_draft_id` и переводит заменённую версию в `superseded` только после успешного сохранения новой.
3. Для Пн-Пт тема выбирается по индексу weekday в `DAILY_TOPICS`; недельного shuffle нет.

### 3.2 Сбор и отбор новостей

1. `APP` запрашивает кандидатов из RSS и GNews.
2. Нормализует данные в модель `NormalizedNewsItem`.
3. Вычисляет `canonical_url` и exact `dedup_signature`; текущая in-memory выборка схлопывается по `canonical_url` (и по нормализованному заголовку на этапе отбора карточек). SQLite игнорирует повторную вставку только по уникальной паре `(canonical_url, dedup_signature)`. Полноценный historical dedup candidate list по истории БД перед генерацией еще не реализован.
4. `quality_score` складывается из длины title (`0.4 + до 0.4`) и freshness bonus (до `0.2`, линейно убывает по возрасту). Тематический отбор: LLM возвращает индексы либо local fallback сортирует по числу keyword-match, затем `quality_score`.
5. Языковой отбор сортирует по `quality_score`, берет квоту RU/EN и при дефиците дополняет лучшими оставшимися элементами. Отдельных freshness/diversity scoring и формулы `0.45/0.35/0.20` нет. Язык карточки — кириллица в title+summary или хост русской ленты (`habr.com`, `*.ru`), не одна только латиница заголовка.
6. Проверяет квоту `RU/EN = 70/30`; при отклонении сохраняет причину в `post_drafts.metadata_json` вместе со счётчиками `feed`/`pool`/`selected` RU/EN.

### 3.3 Генерация контента

1. Передаёт в text LLM тему дня и выбранные статьи.
2. Получает `body_ru`: самостоятельный аналитический материал на русском длиной 900–1400 символов.
3. Сохраняет уникальные `{title, url}` использованных статей в `source_links` (без повторов canonical URL и нормализованного заголовка); UI выводит нумерованный список заголовков-гиперссылок, сразу показывая не более трёх пунктов, а остальные скрывая в выпадающем списке.
4. Сохраняет все использованные content/image prompts в `metadata_json.prompt_logs_json` для аудита модератором.
4a. Сохраняет фактически сработавшие провайдеры в `metadata_json.content_provider` и `metadata_json.image_provider`. Провайдер берётся из выбора модератора (`runtime_settings`), затем из `.env`. Если выбранный LLM не ответил и генерация ушла в local fallback, записывается `local`: подпись отражает то, что реально сформировало пост, а не заказанное.
5. Передаёт готовый `body_ru` в DeepSeek или GigaChat отдельным запросом со специализированным system prompt для подготовки image prompt.
6. Передаёт полученный image prompt в `Alice AI ART` одним синхронным вызовом Images API.
7. Если обязательное изображение не получено, неполный черновик не сохраняется.
8. Причина несохранения запоминается: tick возвращает `daily_generation_failed` с текстом ошибки, `GET /api/pipeline/status/latest` отдает её в `last_error` и в упавшей стадии `scheduler`. Хранение — только in-memory, до рестарта процесса.

Implementation status:
- пайплайн формирования поста одинаков для DeepSeek и GigaChat (`LLM_TEXT_PROVIDERS`): отбор темы, добор пула, квота, текст, редактура, перевод, заголовки источников, image prompt; различаются только URL, модель и токен;
- OAuth и chat GigaChat при ошибке сертификата НУЦ Минцифры повторяются без проверки цепочки (`allow_insecure_retry=True`, как `scripts/check_sources.py`); DeepSeek и Yandex AI Studio остаются fail-closed. Сбой обмена токена пишется в `_last_request_error` / `last_error`, а не маскируется под «gigachat returned no translation»;
- local fallback `_generate_post_local()` возвращает детерминированный аналитический RU-текст без URL, без независимых bullet-карточек и без мета-фраз вроде `Тема дня:`; первая строка — `<название рубрики>: <название поста>`;
- для Alice AI ART шаг 5 реализован отдельным вызовом выбранного DeepSeek/GigaChat по полному `body_ru`; результат передаётся image provider;
- локальный шаблон prompt используется только offline image provider;
- prompt logs доступны в кабинете модератора, pipeline UI и `GET /api/moderation/{draft_id}/prompts`;
- выбор провайдеров доступен модератору в `Editorial desk -> Нейросети генерации` (вверху правой колонки, над `Generate today's draft`) и через `GET|POST /api/moderation/providers`; подпись `generated_by` (`DeepSeek/Alice AI ART`) отдаётся public API поста и дайджеста и выводится только в кабинете; читатель видит раскрытие ИИ последней строкой публикации (`ai_disclosure`, `ai-content-disclosure-v1`);
- языковую квоту RU/EN задаёт модератор во вкладке `Контроль выпуска` и через
  `GET|POST /api/moderation/quota` (+ `POST /api/moderation/quota/reset`): доля русских
  источников в процентах, от 1 до 99; английская доля — дополнение. Квота действует
  до следующего изменения, переживает рестарт и записывается слепком в метаданные
  сгенерированного материала; `RU_RATIO`/`EN_RATIO` из `.env` остаются посевными;
- общее время публикации задаёт модератор во вкладке `Контроль выпуска` и через
  `GET|POST /api/moderation/schedule` (+ `POST /api/moderation/schedule/reset`):
  пикер суток `00:00`–`23:59` (часы `00`–`23`, минуты `00`–`59`); значение действует
  для всех плановых публикаций до следующего изменения, переживает рестарт и сдвигает
  вместе с собой окно подготовки черновика; `PUBLISH_TIME` из `.env` остаётся посевным
  значением;
- модератор может отправить готовый материал на дополнительные циклы редактуры
  (`Editorial desk -> Дополнительные циклы`, `POST /api/moderation/{draft_id}/review`,
  тот же аналог у дайджеста), сам задавая их число от 1 до 5; источники и обложка при
  этом не меняются, английская версия пересобирается за русской;
- модератор может править материал напрямую (`Editorial desk -> Правки черновика`,
  `POST /api/moderation/{draft_id}/edit`, и тот же контур на `Weekly digest` через
  `POST /api/moderation/digests/{week_key}/edit`): переписать русский и английский текст,
  оставить рекомендации по тексту для цикла «писатель -> редактор -> фактчекер», оставить
  рекомендации по обложке для арт-директора или написать промпт изображения самому.
  Рекомендации и промпт хранятся в `metadata_json` материала и действуют при каждой
  следующей генерации, пока их не очистят; текст сохраняется дословно и до запуска
  генераций, поэтому их сбой не откатывает написанное;
- каждая сгенерированная обложка связывается с материалом, для которого она сделана
  (`post_image_links`), вместе с промптом и его источником; история доступна через
  `GET /api/moderation/{draft_id}/images` и `GET /api/moderation/digests/{week_key}/images`
  и переживает замену текущей обложки;
- модератор может переключаться между уже сгенерированными обложками материала: клик в
  галерее (`Editorial desk -> Обложки этого поста` или `Weekly digest -> Обложки этой недели`)
  сразу показывает превью, а `Сохранить правки` вызывает
  `POST /api/moderation/{draft_id}/select-image` либо
  `POST /api/moderation/digests/{week_key}/select-image`. Провайдер
  при этом не вызывается, а заменяемая обложка остаётся в истории, поэтому переключение
  обратимо; кнопка сохранения неактивна, пока нет несохранённых правок;
- план тематик задаёт модератор во вкладке `Тематики` и через `GET|POST /api/moderation/topics` (+ `POST /api/moderation/topics/reset`): справочник рубрик (идентификатор, название RU/EN, ключевые слова) и назначение рубрики на каждый день Пн-Пт. Сохранённая редакция действует для всех последующих недель до следующего изменения и применяется к следующей генерации; `DAILY_TOPICS`/`TOPIC_KEYWORDS` остаются посевным значением.

### 3.4 Модерация и публикация

1. Сохраняет черновик в `post_drafts` со статусом `awaiting_moderation`.
2. Делает черновик доступным в разделе `Кабинет модератора` (только после авторизации).
3. Scheduler печатает напоминание в stdout при точном совпадении целого `remaining_minutes` с `MODERATION_REMINDERS_MINUTES`; персистентной доставки и дедупликации напоминаний нет.
4. При `approved` до дедлайна:
   - scheduler tick в/после `publish_time` публикует при `SCHEDULER_AUTO_PUBLISH_APPROVED=true`;
   - `/ops/publish-approved` может опубликовать approved draft немедленно;
   - сохраняет строку `published_posts`; `public_url` вычисляется API как `/news/{integer id}`, но такой HTML-route не зарегистрирован. Кнопка «Поделиться» в публичной ленте копирует клиентский URL `/?week={week_key}#post-{id}`, а не это поле.
5. При `rejected` фиксирует событие отказа и оставляет возможность reopen/regenerate.
6. При timeout SLA фиксирует `expired_sla`, не публикует автоматически и оставляет ручной lifecycle доступным.

#### 3.4.1 Минимальный контракт взаимодействия через Web API

Ролевой доступ:

- публичный доступ только к разделу `Публичная лента`;
- разделы `Кабинет модератора` и `Состояние pipeline` только для авторизованного модератора;
- виджет `Сводка дня` только для модератора.

Поток модерации:

1. `APP -> UI`: черновик доступен в `GET /api/moderation/pending`.
2. `UI -> APP`: approve/reject/regenerate/regenerate-image/reopen/publish/unpublish/hide/restore по `allowed_actions`; та же матрица используется во вкладке недельного дайджеста. Для daily-поста в статусе `approved` дополнительно доступны `schedule`/`unschedule` — назначение и снятие ручного момента публикации.
3. `APP` проверяет авторизацию и допустимость действия для текущего состояния; SLA не блокирует ручные действия.
4. Повтор действия текущего статуса возвращает conflict с явным сообщением, а соответствующая UI-кнопка отключена.

Lifecycle `Request regenerate`:

1. Доступен без лимита в рабочих состояниях, перечисленных backend в `allowed_actions`.
2. APP заново вызывает генераторы текста и изображения и создаёт полный дочерний draft.
3. Исходный `draft_id` становится `superseded` только после успеха; сбой провайдера не блокирует исходный draft.
4. Новый draft получает свежий moderation deadline, `parent_draft_id` и увеличенный audit-счётчик.
5. Legacy `suspended` нормализуется в `superseded` и может быть восстановлен через reopen.

Поток публикации:

1. При `approved` публикацию выполняет scheduler tick либо ops endpoint. Если модератор назначил черновику ручной момент (`post_drafts.scheduled_publish_at`), tick публикует его в этот момент, а не в `publish_time`: до его наступления tick возвращает `waiting_manual_publish_time`, а сам момент исполняется до применения календарных правил и потому действует и в пропускаемую субботу (`scheduled_published`).
2. В БД фиксируются integer `id`, UUID `draft_id`, `post_date`, контент и UTC-naive `created_at`; `public_url` не хранится.
3. Публикация допускается только при наличии валидного `image_url` (или эквивалентного image-asset).

Поток weekly digest:

1. В воскресенье в/после `publish_time` APP агрегирует окно Пн-Сб; суббота
   попадает в дайджест только при наличии ручной публичной публикации.
2. `week_key` в текущем scheduler равен ISO-дате воскресенья, а не ISO week (`2026-W31`).
3. Формирует тело с первой строкой `Недельный дайджест: <название из текстов
   постов недели>` (EN: `Weekly digest: <name>`), создаёт собственную
   обложку и сохраняет строку `weekly_summaries` как
   `state=awaiting_moderation`, `visibility=unpublished`.
4. Модератор управляет дайджестом теми же действиями, что daily-постом:
   Approve, Publish, Reject, Unpublish, Hide from site, Restore, Reopen,
   Regenerate и Regenerate cover. Доступность приходит из `allowed_actions`.
5. Только после `approve -> publish` weekly-материал появляется в публичном API и на недельной странице. Ключ актуальности дайджеста — `week_key` (воскресенье), поэтому UI ставит его выше daily-постов Пн-Сб той же недели.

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
- `migrations` (`app/migrations.py`) — упорядоченные шаги, которые нельзя выразить схемой: бэкфиллы и переписывания. Применённая версия хранится в `PRAGMA user_version`; версия 0 — базовая линия, то есть всё, что существовало до механизма, включая прод. `init_schema` остаётся определением текущих таблиц.
- `routers` (`app/api/`) — маршруты, вынесенные из `build_app()`. Первой вынесена группа, не зависящая ни от домена, ни от авторизации: документ, брендовые ассеты, `runtime-config.js` и обе пробы. Зависимости берутся из `app.state` через `app/api/deps.py`.
- `preflight` (`app/preflight.py`) — отвечает на единственный вопрос: примет ли этот образ развёрнутую конфигурацию. `app/main.py` строит `Settings` на импорте, поэтому неприемлемая настройка — не ошибка старта, а процесс, умирающий до открытия сокета; снаружи это неотличимо от медленной загрузки. `deploy-backend.sh` запускает модуль разовым контейнером до замены работающего релиза. Не трогает ни БД, ни сеть.
- `observability` — логи, техуведомления, диагностика.

Модуля `app/scheduler.py` больше нет: он содержал две обёртки над `calendar_logic`, на которые не ссылался никто, включая тесты, и вводил в заблуждение именем — планирование живёт в `service.run_scheduler_tick()` и `runtime_scheduler.SchedulerRuntime`.

## 5. Внешние взаимодействия

Ниже показан реализованный целевой flow для Alice AI ART. Offline image provider использует локальный детерминированный prompt и не считается проверкой внешней LLM/Alice AI ART-цепочки.

```mermaid
sequenceDiagram
    autonumber
    participant SCH as Scheduler
    participant APP as APP
    participant DB as SQLite DB
    participant RSS as RSS Sources
    participant GNEWS as GNews API
    participant LLM as LLM API
    participant IMG as Image API (Alice AI ART)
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
- `public_url` вычисляется как `/news/{integer id}` и не хранится; slug вида `/news/post-...` не используется; кнопка «Поделиться» копирует `/?week={week_key}#post-{id}` на SPA, а не `public_url`;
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

## 9. Подсистема доступа: модули

| Модуль | Ответственность |
|---|---|
| `app/auth_passwords.py` | Единственный KDF: PBKDF2-SHA256 для паролей и кодов, генерация кодов, выравнивание времени ответа при отсутствии учётной записи. Валидатор `Settings` импортирует правило формата отсюда, а не повторяет его. |
| `app/auth_accounts.py` | Учётные записи и роли, `has_permission()`, нормализация логина и адреса, правило нового пароля (`validate_new_password`, словарь `app/password_blocklist.txt` — данные пакета), посев первой записи из `.env`. |
| `app/auth_sessions.py` | HMAC-конверт cookie, выпуск и разбор сессии, ограничение частоты обновления `last_seen_at`. |
| `app/auth_challenges.py` | Коды подтверждения для входа, адреса, смены учётных данных и приглашения и ссылка восстановления пароля: выдача, проверка секрета (`authenticate_challenge`) отдельно от расхода (`spend_challenge`), сроки, лимиты, вытеснение. |
| `app/password_reset.py` | Восстановление пароля по ссылке (`moderator-password-recovery-v1`): годность учётной записи, выпуск ссылки после ответа, смена пароля с отзывом сеансов, погашением кодов и снятием внешних привязок — общая с командой оператора. |
| `app/security_audit.py` | Единственный писатель журнала безопасности, чтение с фильтрами, счётчики блокировки подбора, определение адреса клиента за прокси, срок хранения. |
| `app/email_sender.py` | Отправка почты на `smtplib` из stdlib; `auto` выбирает SMTP при заданной конфигурации, иначе локальный отправитель, который держит тесты офлайн. |
| `app/yandex_oauth.py` | Yandex ID: PKCE, сборка адреса авторизации, обмен кода, чтение профиля. Обмен кода и чтение профиля всегда со строгой проверкой TLS (`allow_insecure_retry=False`). |
| `app/manage_moderator.py` | Операторский CLI (`python -m app.manage_moderator`, в образе): хеш пароля и аварийное восстановление доступа; `scripts/manage_moderator.py` — прокладка для локального запуска. |

SQL подсистемы находится в `app/db.py` наравне с остальным; `app/service.py` получил только две
точки подключения — посев в конструкторе и очистку по сроку хранения на тике планировщика.
