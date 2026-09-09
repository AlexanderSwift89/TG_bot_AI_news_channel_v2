# Компонент DB (`SQLite local file`)

## Статус

Раздел 3 — фактическая схема implemented MVP из `app/db.py`. Последующие расширенные ER/DDL/SQL разделы оставлены только как **целевая архитектура**: они не описывают текущий файл SQLite.

## 1. Назначение

Компонент `DB` хранит ключевые артефакты контура Stage 1:

- источники и сырые/нормализованные новости;
- черновики общего поста;
- события модерации из web-кабинета;
- факты публикации в публичной web-ленте;
- weekly summaries.

Цели:

- аудит и трассировка;
- дедупликация;
- идемпотентность операций модерации/публикации;
- базовая аналитика качества.

## 2. Перечень сущностей

- `sources`
- `news_raw`
- `news_normalized`
- `post_drafts`
- `moderation_events`
- `published_posts`
- `weekly_summaries`
- `post_images`
- `post_image_links`
- `runtime_settings`
- `moderator_accounts`
- `moderator_sessions`
- `moderator_identities`
- `security_events`
- `auth_challenges`
- `oauth_states`

## 3. Implemented MVP: фактический DDL и время

- `draft_id` и `parent_draft_id` — UUID-строки (`TEXT`), а не integer FK.
- `moderation_events` хранит `action` (`approve|reject|regenerate|regenerate_image|select_image|edit|reopen|publish|unpublish|hide|restore|schedule|unschedule` и digest-аналоги) и `actor`; действия дайджеста используют `draft_id=digest:<week_key>`.
- Все timestamps записываются в legacy-совместимом формате naive ISO UTC.
  Offset-aware даты источников перед сохранением переводятся в UTC; naive
  входные даты трактуются как UTC. SQLite defaults для времени нет.
- Foreign keys и CHECK constraints не создаются. Создаются индекс `(post_date, visibility)`, частичный unique index по `post_date WHERE visibility='public'`, индекс `idx_post_drafts_scheduled_publish` по `post_drafts(state, scheduled_publish_at)` — выборка одобренных черновиков с наступившим ручным моментом публикации выполняется на каждом scheduler tick, — и `idx_post_image_links_owner` по `post_image_links(owner_kind, owner_id, id)`: консоль запрашивает историю обложек при открытии каждого черновика, и это выборка ровно по владельцу.
- Уникальности: `sources.source_name`, пара `news_normalized(canonical_url,dedup_signature)`, `moderation_events.request_id`, `published_posts.draft_id`, один public-пост на `published_posts.post_date`, `weekly_summaries.week_key`, `post_images.sha256`, тройка `post_image_links(image_id, owner_kind, owner_id)`. Список `source_links_json` уникален на уровне приложения (canonical URL и нормализованный заголовок), отдельного DB-constraint нет.
- `post_drafts.scheduled_publish_at` — момент публикации, назначенный модератором вручную, в том же naive ISO UTC. `NULL` означает публикацию по календарному правилу `publish_time`. Поле снимается публикацией и любым выходом черновика из статуса `approved`.
- `init_schema()` также миграционно добавляет `post_drafts.scheduled_post_date`, `post_drafts.scheduled_publish_at`, `post_drafts.parent_draft_id`, `moderation_events.comment_text`, `published_posts.visibility`, `weekly_summaries.visibility` и `weekly_summaries.state`, если их нет. Legacy public-дайджест получает `state=published`; startup reconcile сохраняет строки, переводит более старые public-дубликаты daily-даты в `unpublished` и схлопывает повторы в `source_links_json`.
- `post_images` хранит байты обложек по sha256 содержимого и ничего не знает о том, чьи
  они: одни и те же байты по построению разделяют черновик и его публикация. Владелец
  живёт в `post_image_links` — по строке на пару «материал + обложка», с промптом,
  `prompt_source` (`llm|moderator|local|inherited`) и провайдером. Отдельная таблица, а не колонка,
  потому что связей у одних байтов может быть несколько и потому что история обложек
  материала обязана пережить замену текущей. `owner_kind='draft'` адресует `draft_id`
  (общий с публикацией), `owner_kind='digest'` — `week_key`. Эта же таблица делает
  переключение между обложками возможным: `image_url` материала указывает на
  действующую, а строки связи — на все, которые у него когда-либо были, поэтому
  `select_image` возвращает любую из них перестановкой ссылки, без вызова провайдера.
- `runtime_settings` хранит настройки, которые модератор меняет из кабинета без
  правки `.env` и передеплоя: ключи `content_provider` и `image_provider`.
  Значение — выбранный provider (`auto|deepseek|gigachat|local` и
  `auto|yandexart|local`); `auto` означает возврат к конфигурации `.env`.
  API-ключи провайдеров в этой таблице не хранятся.
- Таблица `sources` создаётся как schema placeholder, но текущий ingestion не вставляет в неё строки; имя источника хранится непосредственно в `news_raw.source_name` и `news_normalized.source_name`.

```sql
CREATE TABLE IF NOT EXISTS sources (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_name TEXT NOT NULL UNIQUE,
  source_type TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS news_raw (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_name TEXT NOT NULL,
  title TEXT NOT NULL,
  url TEXT NOT NULL,
  language TEXT NOT NULL,
  published_at TEXT NOT NULL,
  fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS news_normalized (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_name TEXT NOT NULL,
  title TEXT NOT NULL,
  canonical_url TEXT NOT NULL,
  dedup_signature TEXT NOT NULL,
  language TEXT NOT NULL,
  quality_score REAL NOT NULL,
  published_at TEXT NOT NULL,
  UNIQUE(canonical_url, dedup_signature)
);
CREATE TABLE IF NOT EXISTS post_drafts (
  draft_id TEXT PRIMARY KEY,
  state TEXT NOT NULL,
  body_ru TEXT NOT NULL,
  image_url TEXT,
  source_links_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  moderation_deadline_at TEXT NOT NULL,
  regenerate_attempts INTEGER NOT NULL DEFAULT 0,
  skip_reason TEXT,
  metadata_json TEXT NOT NULL DEFAULT '{}',
  scheduled_post_date TEXT,
  scheduled_publish_at TEXT,
  parent_draft_id TEXT
);
CREATE TABLE IF NOT EXISTS moderation_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  draft_id TEXT NOT NULL,
  request_id TEXT NOT NULL,
  action TEXT NOT NULL,
  actor TEXT NOT NULL,
  comment_text TEXT,
  created_at TEXT NOT NULL,
  UNIQUE(request_id)
);
CREATE TABLE IF NOT EXISTS published_posts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  draft_id TEXT NOT NULL UNIQUE,
  post_date TEXT NOT NULL,
  body_ru TEXT NOT NULL,
  image_url TEXT NOT NULL,
  source_links_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  visibility TEXT NOT NULL DEFAULT 'public'
);
CREATE TABLE IF NOT EXISTS weekly_summaries (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  week_key TEXT NOT NULL UNIQUE,
  state TEXT NOT NULL DEFAULT 'published',
  body_ru TEXT NOT NULL,
  image_url TEXT,
  source_links_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  visibility TEXT NOT NULL DEFAULT 'public',
  metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS runtime_settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  updated_by TEXT
);
CREATE INDEX IF NOT EXISTS idx_published_posts_date_visibility
ON published_posts(post_date, visibility);
CREATE UNIQUE INDEX IF NOT EXISTS uq_published_posts_public_date
ON published_posts(post_date)
WHERE visibility = 'public';

CREATE TABLE IF NOT EXISTS moderator_accounts (
  account_id TEXT PRIMARY KEY,
  login TEXT NOT NULL UNIQUE COLLATE NOCASE,
  -- 'admin' | 'moderator' | 'guest'
  role TEXT NOT NULL DEFAULT 'moderator',
  password_hash TEXT,
  email TEXT,
  email_verified_at TEXT,
  display_name TEXT,
  -- 'active' | 'disabled' | 'invited' | 'pending'
  status TEXT NOT NULL DEFAULT 'active',
  login_2fa_enabled INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  created_by TEXT,
  updated_at TEXT NOT NULL,
  password_changed_at TEXT,
  last_login_at TEXT,
  access_requested_at TEXT,
  access_request_note TEXT
);

CREATE TABLE IF NOT EXISTS moderator_sessions (
  session_id TEXT PRIMARY KEY,
  account_id TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  revoked_at TEXT,
  revoked_by TEXT,
  revoke_reason TEXT,
  auth_method TEXT NOT NULL,
  ip TEXT,
  user_agent TEXT
);

CREATE TABLE IF NOT EXISTS moderator_identities (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  account_id TEXT NOT NULL,
  provider TEXT NOT NULL,
  subject TEXT NOT NULL,
  login_hint TEXT,
  email_hint TEXT,
  linked_at TEXT NOT NULL,
  linked_by TEXT,
  last_login_at TEXT,
  UNIQUE(provider, subject)
);

CREATE TABLE IF NOT EXISTS security_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL,
  event_type TEXT NOT NULL,
  outcome TEXT NOT NULL,
  account_id TEXT,
  target_account_id TEXT,
  login_attempted TEXT,
  auth_method TEXT,
  session_id TEXT,
  ip TEXT,
  user_agent TEXT,
  reason TEXT,
  payload_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS auth_challenges (
  challenge_id TEXT PRIMARY KEY,
  purpose TEXT NOT NULL,
  account_id TEXT NOT NULL,
  destination TEXT NOT NULL,
  code_hash TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  last_sent_at TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0,
  max_attempts INTEGER NOT NULL DEFAULT 5,
  resend_count INTEGER NOT NULL DEFAULT 0,
  consumed_at TEXT,
  consumed_reason TEXT,
  ip TEXT,
  payload_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS oauth_states (
  state TEXT PRIMARY KEY,
  provider TEXT NOT NULL DEFAULT 'yandex',
  mode TEXT NOT NULL,
  code_verifier TEXT NOT NULL,
  account_id TEXT,
  redirect_to TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  ip TEXT
);

CREATE INDEX IF NOT EXISTS idx_moderator_sessions_account
ON moderator_sessions(account_id, revoked_at, expires_at);
CREATE INDEX IF NOT EXISTS idx_moderator_sessions_expiry ON moderator_sessions(expires_at);
CREATE INDEX IF NOT EXISTS idx_moderator_sessions_created ON moderator_sessions(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_moderator_identities_account
ON moderator_identities(account_id, provider);
CREATE INDEX IF NOT EXISTS idx_security_events_created ON security_events(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_security_events_account
ON security_events(account_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_security_events_type
ON security_events(event_type, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_auth_challenges_lookup
ON auth_challenges(account_id, purpose, consumed_at, expires_at);
CREATE INDEX IF NOT EXISTS idx_auth_challenges_expiry ON auth_challenges(expires_at);
CREATE INDEX IF NOT EXISTS idx_oauth_states_expiry ON oauth_states(expires_at);
```

### Правила подсистемы доступа

- **Уникальности.** `moderator_accounts.login` (регистронезависимо; логин пишется в нижнем
  регистре), `security_events.event_id`, пара `moderator_identities(provider, subject)` —
  последняя и есть правило «один внешний аккаунт нельзя привязать к двум модераторам».
- **`moderator_sessions` не содержит секрета.** Cookie несёт HMAC-подписанную ссылку на строку;
  подделка требует `SESSION_SECRET`, которого в базе нет. Утечка файла БД сама по себе не даёт
  войти.
- **`security_events.payload_json` никогда не содержит** паролей, кодов подтверждения, токенов,
  хешей и полных адресов почты. Правило соблюдают вызывающие стороны; в писателе журнала есть
  дополнительный фильтр по именам ключей как страховка.
- **`auth_challenges.payload_json` хранит ожидающее изменение хешем.** Для смены учётных данных
  там `new_password_hash`, поэтому строка создаётся до подтверждения кода, а пригодного секрета
  база не держит.
- **`oauth_states.code_verifier` — живой секрет** на время рукопожатия. Строка удаляется при
  обмене, а не помечается: одноразовость — то, что защищает от переигранного callback.
- **Отзыв и погашение выполняются одним `UPDATE`** с условием `... IS NULL` и проверкой
  `rowcount`, а не парой SELECT-затем-UPDATE: две одновременные попытки не должны обе
  отчитаться об успехе.
- **`moderator_sessions` и есть история сессий.** Строка переживает и отзыв, и истечение:
  `revoked_at`, `revoked_by` и `revoke_reason` остаются заполненными, и удаляет её только очистка
  по сроку хранения. Отдельной таблицы истории нет и не нужно — писать в неё было бы нечего.
  Отсюда `idx_moderator_sessions_created`: история читается от новых к старым и фильтруется по
  периоду, а существующие индексы обслуживают только проверку живой сессии. Сортировка добавляет
  `session_id` вторым ключом — автоинкрементного `id`, как у `security_events`, здесь нет, и без
  тай-брейка постраничный обход повторял бы и терял строки.
- **Статус сессии выводится, а не хранится.** `active` / `revoked` / `expired` целиком следуют
  из `revoked_at` и `expires_at`; писателя на момент истечения не существует, поэтому хранимая
  копия неизбежно расходилась бы с истиной.
- **Срок хранения.** `security_events` старше `SECURITY_AUDIT_RETENTION_DAYS` (по умолчанию
  180 дней), просроченные `auth_challenges` и `oauth_states` удаляются на тике планировщика не
  чаще раза в час. У мёртвых сессий своё окно — `SESSION_HISTORY_RETENTION_DAYS` (тоже 180 дней
  по умолчанию), потому что они отвечают на другой вопрос: кто был в системе, откуда и чем
  сессия закончилась. Адрес и user-agent — персональные данные в обеих таблицах, поэтому
  разводить эти сроки следует осознанно.
- **Счётчики корректны при одной реплике:** один процесс, один `db.lock`.
- **Роли учётной записи.** `admin` — надмножество `moderator`; `guest` — зарегистрированная
  учётная запись без единого разрешения. Роль `admin` не назначается через управление доступом:
  она следует за адресом из `ADMIN_EMAIL`, и сервис сверяет его при каждом старте. Расхождение
  переписывает `email`, помечает его подтверждённым, отзывает сессии администратора и гасит его
  невостребованные коды.
- **Состояния учётной записи.** `active` — работает; `disabled` — отключена (строка сохраняется,
  удаления нет); `invited` — приглашена, пароль ещё не задан; `pending` — зарегистрировалась
  сама, адрес ещё не подтверждён. Войти можно только из `active`.
- **`access_requested_at` / `access_request_note`** — заявка на права модератора. Колонки, а не
  отдельная таблица: заявка всегда одна на человека, без истории состояний, и рассматривается в
  том же списке, где меняется роль. Выдача прав очищает обе.

## 4. Целевая архитектура: расширенная ER-диаграмма

```mermaid
erDiagram
    SOURCES ||--o{ NEWS_RAW : provides
    NEWS_RAW ||--|| NEWS_NORMALIZED : normalized_as
    POST_DRAFTS ||--o{ MODERATION_EVENTS : has
    POST_DRAFTS ||--o| PUBLISHED_POSTS : published_as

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
        TEXT moderator_user_id
        TEXT request_id
        TEXT source_channel
        TEXT comment_text
        DATETIME created_at
    }

    PUBLISHED_POSTS {
        INTEGER id PK
        INTEGER draft_id FK
        TEXT publish_target
        TEXT public_post_id
        TEXT public_url
        DATETIME published_at
        TEXT publish_status
    }

    WEEKLY_SUMMARIES {
        INTEGER id PK
        TEXT week_start_date
        TEXT week_end_date
        TEXT topic_coverage_json
        TEXT summary_text
        TEXT public_url
        DATETIME published_at
    }
```

## 5. Целевая архитектура: расширенные DDL-контракты

Предлагаемая, но не реализованная политика времени:

- Все timestamp-поля в БД фиксируются в `Europe/Moscow` (`UTC+03:00`).
- Для дефолтов SQLite используется явный ISO-формат с оффсетом `+03:00`.
- Не использовать голый `datetime('now')` для бизнес-событий, завязанных на SLA/расписание.

```sql
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS sources (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_type TEXT NOT NULL CHECK(source_type IN ('rss','gnews')),
  source_name TEXT NOT NULL,
  base_url TEXT,
  lang TEXT CHECK(lang IN ('ru','en','other')),
  is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0,1)),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+03:00','now','+3 hours')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+03:00','now','+3 hours'))
);

CREATE TABLE IF NOT EXISTS news_raw (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_id INTEGER NOT NULL REFERENCES sources(id),
  external_id TEXT,
  url TEXT NOT NULL,
  title TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  published_at TEXT,
  fetched_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+03:00','now','+3 hours'))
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
  inserted_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+03:00','now','+3 hours'))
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
    'superseded',
    'published',
    'skipped'
  )),
  parent_draft_id INTEGER REFERENCES post_drafts(id),
  regenerate_attempt INTEGER NOT NULL DEFAULT 0 CHECK(regenerate_attempt >= 0),
  replaced_by_draft_id INTEGER REFERENCES post_drafts(id),
  superseded_at TEXT,
  draft_text TEXT NOT NULL,
  image_prompt TEXT,
  image_url TEXT,
  source_links_json TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+03:00','now','+3 hours')),
  moderation_deadline_at TEXT
);

CREATE TABLE IF NOT EXISTS moderation_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  draft_id INTEGER NOT NULL REFERENCES post_drafts(id),
  event_type TEXT NOT NULL CHECK(event_type IN (
    'sent_to_moderator',
    'reminder_sent',
    'approved',
    'rejected',
    'expired_sla',
    'request_denied_unauthorized',
    'regenerate_requested'
  )),
  decision TEXT CHECK(decision IN ('approved','rejected','expired_sla')),
  actor TEXT NOT NULL DEFAULT 'moderator',
  moderator_user_id TEXT,
  request_id TEXT,
  source_channel TEXT NOT NULL DEFAULT 'web_ui',
  comment_text TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+03:00','now','+3 hours'))
);

CREATE TABLE IF NOT EXISTS published_posts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  draft_id INTEGER NOT NULL UNIQUE REFERENCES post_drafts(id),
  publish_target TEXT NOT NULL DEFAULT 'web' CHECK(publish_target IN ('web')),
  public_post_id TEXT NOT NULL UNIQUE,
  public_url TEXT NOT NULL UNIQUE,
  published_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+03:00','now','+3 hours')),
  publish_status TEXT NOT NULL CHECK(publish_status IN ('published'))
);

CREATE TABLE IF NOT EXISTS weekly_summaries (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  week_start_date TEXT NOT NULL UNIQUE,
  week_end_date TEXT NOT NULL,
  topic_coverage_json TEXT NOT NULL,
  summary_text TEXT NOT NULL,
  public_url TEXT,
  published_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_news_raw_url ON news_raw(url);
CREATE UNIQUE INDEX IF NOT EXISTS ux_news_normalized_canonical_url
ON news_normalized(canonical_url);
CREATE INDEX IF NOT EXISTS idx_news_normalized_topic ON news_normalized(topic_id);
CREATE INDEX IF NOT EXISTS idx_post_drafts_date ON post_drafts(post_date);
CREATE INDEX IF NOT EXISTS idx_post_drafts_status ON post_drafts(status);
CREATE INDEX IF NOT EXISTS idx_post_drafts_parent ON post_drafts(parent_draft_id);
CREATE INDEX IF NOT EXISTS idx_post_drafts_regen_attempt ON post_drafts(regenerate_attempt);
CREATE INDEX IF NOT EXISTS idx_moderation_events_draft ON moderation_events(draft_id);
CREATE UNIQUE INDEX IF NOT EXISTS ux_moderation_events_request_id
ON moderation_events(request_id)
WHERE request_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_published_posts_date ON published_posts(published_at);
```

## 6. Целевая архитектура: список запросов и назначение

### Q1. Получение активных источников по типу

```sql
SELECT id, source_name, base_url, lang
FROM sources
WHERE is_active = 1 AND source_type = :source_type;
```

### Q2. Запись сырой новости

```sql
INSERT INTO news_raw (
  source_id, external_id, url, title, payload_json, published_at
) VALUES (
  :source_id, :external_id, :url, :title, :payload_json, :published_at
);
```

### Q3. Проверка дубля по canonical URL

```sql
SELECT id
FROM news_normalized
WHERE canonical_url = :canonical_url
LIMIT 1;
```

### Q4. Проверка дубля по сигнатуре

```sql
SELECT id
FROM news_normalized
WHERE dedup_signature = :dedup_signature
LIMIT 1;
```

### Q5. Запись нормализованной новости

```sql
INSERT INTO news_normalized (
  raw_id, canonical_url, title_norm, summary_norm, lang, topic_id, dedup_signature
) VALUES (
  :raw_id, :canonical_url, :title_norm, :summary_norm, :lang, :topic_id, :dedup_signature
);
```

### Q6. Выбор новостей под общий пост с RU/EN-квотой

```sql
SELECT id, canonical_url, title_norm, summary_norm, lang, topic_id, inserted_at
FROM news_normalized
WHERE topic_id = :topic_id
ORDER BY inserted_at DESC
LIMIT :limit_candidates;
```

### Q7. Создание черновика поста

```sql
INSERT INTO post_drafts (
  post_date, topic_id, topic_title, status, parent_draft_id, regenerate_attempt, draft_text, image_prompt, image_url, source_links_json, moderation_deadline_at
) VALUES (
  :post_date, :topic_id, :topic_title, 'awaiting_moderation', :parent_draft_id, :regenerate_attempt, :draft_text, :image_prompt, :image_url, :source_links_json, :moderation_deadline_at
);
```

### Q8. Получение черновика, ожидающего модерацию

```sql
SELECT *
FROM post_drafts
WHERE id = :draft_id
  AND status = 'awaiting_moderation'
LIMIT 1;
```

### Q9. Запись события модерации

```sql
INSERT INTO moderation_events (
  draft_id, event_type, decision, actor, moderator_user_id, request_id, source_channel, comment_text
) VALUES (
  :draft_id, :event_type, :decision, :actor, :moderator_user_id, :request_id, :source_channel, :comment_text
);
```

### Q10. Обновление статуса черновика по решению модератора

```sql
UPDATE post_drafts
SET status = :new_status
WHERE id = :draft_id
  AND status = 'awaiting_moderation';
```

### Q11. Фиксация публикации в web-ленте

```sql
INSERT INTO published_posts (
  draft_id, publish_target, public_post_id, public_url, publish_status
) VALUES (
  :draft_id, 'web', :public_post_id, :public_url, 'published'
);
```

### Q12. Закрытие статуса черновика после публикации

```sql
UPDATE post_drafts
SET status = 'published'
WHERE id = :draft_id
  AND status = 'approved';
```

### Q13. Выборка постов недели для дайджеста

```sql
SELECT
  d.post_date,
  d.topic_title,
  d.draft_text,
  p.public_url,
  p.published_at
FROM published_posts p
JOIN post_drafts d ON d.id = p.draft_id
WHERE d.post_date BETWEEN :week_start_date AND :week_end_date
ORDER BY d.post_date ASC;
```

### Q14. Запись weekly summary

```sql
INSERT INTO weekly_summaries (
  week_start_date, week_end_date, topic_coverage_json, summary_text, public_url, published_at
) VALUES (
  :week_start_date, :week_end_date, :topic_coverage_json, :summary_text, :public_url, :published_at
);
```

### Q15. Идемпотентная проверка: пост за дату уже публиковался

```sql
SELECT p.id
FROM published_posts p
JOIN post_drafts d ON d.id = p.draft_id
WHERE d.post_date = :post_date
LIMIT 1;
```

### Q16. Перегенерация черновика (замена на новую версию) в одной транзакции

```sql
-- 1) Закрыть текущий черновик как superseded (только если он еще ожидает модерацию)
UPDATE post_drafts
SET status = 'superseded',
    superseded_at = :superseded_at
WHERE id = :old_draft_id
  AND status = 'awaiting_moderation';

-- 2) Создать новый черновик с новым draft_id и +1 к regenerate_attempt
INSERT INTO post_drafts (
  post_date, topic_id, topic_title, status, parent_draft_id, regenerate_attempt,
  draft_text, image_prompt, image_url, source_links_json, moderation_deadline_at
) VALUES (
  :post_date, :topic_id, :topic_title, 'awaiting_moderation', :old_draft_id, :new_regenerate_attempt,
  :draft_text, :image_prompt, :image_url, :source_links_json, :moderation_deadline_at
);

-- 2.1) Проставить ссылку на фактический новый draft_id
UPDATE post_drafts
SET replaced_by_draft_id = :new_draft_id
WHERE id = :old_draft_id
  AND status = 'superseded';

-- 3) Зафиксировать событие запроса перегенерации
INSERT INTO moderation_events (
  draft_id, event_type, actor, moderator_user_id, request_id, source_channel, comment_text
) VALUES (
  :old_draft_id, 'regenerate_requested', :actor, :moderator_user_id, :request_id, :source_channel, :comment_text
);
```

Примечание: `:new_draft_id` берется из результата вставки шага 2 (`last_insert_rowid()` или эквивалент ORM).

## 7. Целевая архитектура: транзакционные требования

Ниже перечислены желаемые гарантии. MVP выполняет операции несколькими `UPDATE/INSERT` с отдельными commit и не обеспечивает атомарность regenerate/state+event. Идемпотентность moderation основана только на `UNIQUE(request_id)` и предварительном lookup; одинаковый `request_id` возвращает состояние draft, связанного с первой операцией.

- Изменение статуса черновика и запись `moderation_events` выполняются в одной транзакции.
- Переход к `published` допустим только после успешной вставки в `published_posts`.
- Повторный moderation submit с тем же `request_id` игнорируется идемпотентно.
- Публикация по одному `draft_id` может быть только одна (уникальность в `published_posts`).
- Любая ошибка после внешнего publish должна приводить к retry записи в БД, чтобы не терять аудит.
- Операция `Request regenerate` должна атомарно: закрывать старый `draft_id` как `superseded`, создавать новый `draft_id` и писать `regenerate_requested`.

### Q17. Поиск учётной записи по логину

Регистронезависимо, по `moderator_accounts.login`. Питает вход; при промахе всё равно
выполняется фиктивная проверка пароля, чтобы время ответа не перечисляло существующие логины.

### Q18. Загрузка действующей сессии

`moderator_sessions` join `moderator_accounts` по `session_id` с условиями «не отозвана», «не
истекла», «учётная запись активна» — одним запросом, потому что статус учётной записи является
частью того, что делает сессию действительной. Горячий путь всех защищённых маршрутов.

### Q19. Отзыв сессий учётной записи

`UPDATE ... SET revoked_at WHERE account_id = ? AND revoked_at IS NULL`, опционально исключая
текущую. Применяется при смене учётных данных, отключении учётной записи и решении
администратора.

### Q20. Запись события безопасности

Единственный писатель `security_events`; `payload_json` проходит фильтр по именам ключей.

### Q21. Постраничное чтение журнала

Фильтры по учётной записи, типу и результату, порядок `created_at DESC, id DESC`, плюс общее
число строк для отображения «показано N из M».

### Q22. Счётчик блокировки подбора

`COUNT(*)` по `security_events` с типом `login_failed` в окне — отдельно по адресу и отдельно по
попытанному логину. Второй таблицы нет: журнал уже содержит нужные факты, и один источник истины
означает, что показанная история и фактическая блокировка не разойдутся.

### Q23. Погашение кода подтверждения

`UPDATE ... SET consumed_at WHERE challenge_id = ? AND consumed_at IS NULL`. Счётчик попыток
инкрементируется и коммитится **до** сравнения кода, чтобы обрыв соединения не возвращал свежий
бюджет.

### Q24. Вытеснение предыдущих кодов

Погашение всех непогашенных строк той же пары (учётная запись, назначение) при выдаче нового
кода: несколько действующих кодов умножают поверхность подбора.

### Q25. Поиск и погашение состояния OAuth

Чтение строки `oauth_states` по `state` с последующим удалением в том же вызове. Возвращает
строку только если удаление затронуло ровно одну — это и делает `state` одноразовым.
