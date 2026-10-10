# Сценарии взаимодействия и внешние API-контракты

## Статус

Разделы 2–4 показывают интеграционное направление и форматы провайдеров; они не обещают единую retry/audit policy. Раздел 5 является каноническим implemented HTTP-контрактом `app/moderation_api.py`.

Документ фиксирует взаимодействие компонента `APP` со внешними системами:

- `RSS` и `GNEWS`;
- `LLM` (DeepSeek или GigaChat);
- `IMG` (Alice AI ART);
- `WEB` (публичная лента + модераторский кабинет + auth API).

## 1. Сквозной E2E-сценарий (daily flow)

Диаграмма фиксирует реализованный контракт внешней DeepSeek/GigaChat + Alice AI ART-цепочки. Offline provider path остаётся локальным и не считается проверкой внешней интеграции.

```mermaid
sequenceDiagram
    autonumber
    participant APP as ai-news-web-service
    participant RSS as RSS feeds
    participant GNEWS as GNews API
    participant LLM as LLM provider
    participant IMG as Alice AI ART
    participant WEB as Web UI/API
    participant MOD as Moderator
    participant PUB as Public user

    APP->>RSS: Fetch feed entries
    APP->>GNEWS: Search topic news
    RSS-->>APP: Candidate items
    GNEWS-->>APP: Candidate items
    APP->>LLM: Compose coherent source review
    LLM-->>APP: body_ru
    APP->>LLM: body_ru + dedicated image-prompt system instruction
    LLM-->>APP: Alice AI ART image prompt
    APP->>IMG: Generate post image from prompt
    IMG-->>APP: Image URL / binary
    APP-->>WEB: Put draft into moderation queue
    MOD->>WEB: Approve/Reject action
    WEB->>APP: Moderation decision API

    alt Approved before deadline
        APP-->>WEB: Publish post in public feed
        PUB->>WEB: Read published post + source links
    else Rejected or timeout
        APP-->>APP: Mark skipped
    end
```

## 2. Контракты для `RSS` и `GNEWS`

### 2.1 Назначение

- `RSS`: регулярное получение новостей из заранее заданных лент.
- `GNEWS`: дополнение выборки и расширение покрытия по теме дня.

### 2.2 Контракт RSS (read-only)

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

Выходной контракт (нормализованный в APP):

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

Ошибки и обработка в MVP:

- выполняется один HTTP-запрос с timeout;
- исключение или невалидный feed дают пустой результат этого источника, pipeline продолжается;
- retry/backoff и персистентный журнал ошибок не реализованы.

### 2.3 Контракт GNews API (read-only)

Типовой вызов:

`GET /api/v4/search`

Параметры:

- `q` — тема/ключевые слова;
- `lang` — `en` или `ru`;
- `max` — лимит элементов;
- `apikey` — ключ доступа.

Пример запроса:

```http
GET https://gnews.io/api/v4/search?q=ai+safety&lang=en&max=10&apikey=***
```

Ошибки и обработка в MVP:

- выполняется один запрос без `from`/`to` и без retry/backoff;
- любой HTTP/transport/parse error даёт пустой GNews-результат, после чего pipeline продолжает работу с остальными кандидатами;
- отдельная запись инцидента в SQLite не создаётся.

## 3. Контракты для `LLM` (DeepSeek/GigaChat)

### 3.1 Назначение

- сборка единого связного обзора выбранных статей в `body_ru`;
- отдельная подготовка image prompt по готовому `body_ru`.

### 3.2 Целевой унифицированный вход APP -> LLM

```json
{
  "topic": {
    "id": "ai_safety",
    "title": "Безопасность ИИ"
  },
  "style_guide": {
    "language": "ru",
    "tone": "informative_friendly",
    "length_target": "900-1400"
  },
  "selected_news": [
    {
      "item_no": 1,
      "headline_original": "Example",
      "headline_ru": "Пример",
      "summary_input": "...",
      "url": "https://example.com/news-1"
    }
  ]
}
```

### 3.3 Целевой унифицированный выход LLM -> APP

```json
{
  "body_ru": "Самостоятельный аналитический материал по выбранным статьям...",
  "source_links": [
    {"title": "Заголовок статьи", "url": "https://example.com/news-1"}
  ]
}
```

`body_ru` проходит проверку длины 900–1400 символов. `source_links` не входят в основной текст, не содержат повторов (canonical URL и нормализованный заголовок) и отображаются после `body_ru` нумерованным списком заголовков-гиперссылок: сразу видны первые три, остальные — в свёрнутом `details`. Ответ API содержит полный список. Фактическая реализация использует provider-specific parsing; local fallback также соблюдает длину и не включает URL в основной материал.

Пайплайн APP одинаков для DeepSeek и GigaChat: `topic_selection` → `expand_topic_pool` → языковая квота → `post_summary` → редактура → перевод → заголовки источников → `image_prompt`. Различаются только URL, имя модели и способ получения access token; состав шагов и тексты промптов общие (`LLM_TEXT_PROVIDERS` в `app/content_generation.py`).

### 3.4 Обязательный контракт подготовки image prompt

После получения финального `body_ru` APP должен выполнить отдельный запрос к выбранному text LLM:

```json
{
  "system": "Ты арт-директор AI-издания. На основании полного текста статьи подготовь один самостоятельный визуальный prompt для Alice AI ART. Не добавляй пояснений.",
  "user": {
    "body_ru": "Полный текст готового обзора...",
    "constraints": ["без надписей", "без логотипов", "editorial illustration"]
  }
}
```

Ответ LLM должен содержать только готовый image prompt. APP передаёт его в Alice AI ART без замены локальным тематическим шаблоном.

Статус: контракт реализован для Alice AI ART. APP выполняет отдельный вызов выбранного DeepSeek/GigaChat по полному `body_ru` и передаёт точный результат в Alice AI ART. При недоступности text LLM Alice AI ART не вызывается; offline image provider сохраняет отображаемый inline SVG.

Модератор может вмешаться в эту цепочку двумя способами (см. 5.4f):
- `moderator_image_guidance` — рекомендация в свободной форме; она передаётся арт-директору вместе с текстом статьи, и промпт остаётся машинным, но выполняет требование;
- `moderator_image_prompt` — готовый промпт; тогда вызов арт-директора не выполняется вовсе, а промпт уходит провайдеру дословно и сокращается только до его лимита. Смысл написанного вручную промпта в том, чтобы модель его не переписывала.

## 4. Контракты для `IMG` (Alice AI ART)

### 4.1 Назначение

- генерация обложки к посту.

### 4.2 Запрос APP -> IMG

Один синхронный `POST` на OpenAI-совместимый Images API
(`YANDEX_ART_IMAGES_URL`, по умолчанию
`https://ai.api.cloud.yandex.net/v1/images/generations`) с заголовками
`Authorization: Api-Key <ключ>` и `x-folder-id: <каталог>`. Операция не
создаётся и не опрашивается.

Поле `prompt` должно быть результатом отдельного LLM-контракта из §3.4.

```json
{
  "model": "art://<folder_id>/aliceai-image-art-3.0",
  "prompt": "Editorial illustration about AI safety...",
  "n": 1,
  "response_format": "b64_json",
  "size": "1024x1024"
}
```

Пример ответа:

```json
{
  "created": 1785200000,
  "output_format": "jpeg",
  "data": [
    {
      "b64_json": "/9j/4AAQSkZJRgABAQ..."
    }
  ]
}
```

Пробы состояния и отдача обложек:

- `GET /healthz` — liveness. **Не обращается к SQLite намеренно**: публикация удерживает `db.lock` на время работы image-провайдера, и проба, ждущая то же соединение, превращала бы медленную обложку в перезапуск контейнера посреди публикации. Объявлена `async`, чтобы её не мог вытеснить исчерпанный пул синхронных обработчиков. Это единственный эндпоинт, к которому привязаны политика перезапуска Docker/compose и активная проверка Caddy.
- `GET /readyz` — readiness: выполняет `SELECT 1`. **Не должен привязываться к политике перезапуска** — ему разрешено ждать на общем соединении. Скрипт деплоя опрашивает его после `/healthz`, потому что `/healthz` сам по себе не отличает рабочий релиз от релиза с недоступной базой; смоук-тест трактует его таймаут как «занято публикацией», а не как отказ.
- `GET|HEAD /api/images/{image_id}` — байты обложки. Публичный и без авторизации: обложка и так часть каждой публикации. `Cache-Control: public, max-age=31536000, immutable` и `ETag` по sha256 — идентификатор адресует неизменяемое содержимое, поэтому перегенерированная обложка получает другой идентификатор, а не меняет старый. `404`, если строки нет. `HEAD` зарегистрирован явно: `@app.get` на этом стеке отвечает на HEAD `405`, а Telegram `sendPhoto` по URL может сначала сделать HEAD — тогда кабинет показывает `failed to get HTTP URL content` при живом GET.

Внутренний контракт APP:

- APP сохраняет байты обложки в `post_images` (ключ — sha256 содержимого) и кладёт в `image_url` относительную ссылку `/api/images/<id>`; media type определяется по сигнатуре декодированных байтов, а не по полю ответа — Alice AI ART отдаёт JPEG. Нераспознанные байты отклоняются, а не помечаются наугад;
- одновременно APP пишет в `post_image_links` связь обложки с материалом, для которого она сгенерирована: `owner_kind` (`draft` c `draft_id`, общий с публикацией этого черновика, либо `digest` c `week_key`), промпт, `prompt_source` (`llm` / `moderator` / `local` / `inherited`) и провайдер. Связь отдельная таблица, а не колонка `post_images`, ровно потому, что байты общие у черновика и публикации и хранятся один раз, а история обложек — своя у каждого материала и переживает замену текущей;
- унаследованная обложка (regenerate, у которого image provider не дал свежую) тоже получает связь, с `prompt_source='inherited'`: она и есть обложка нового поста, а без связи его галерея была бы пуста при видимой обложке;
- разбор ответа принимает и `data[].url`: тогда сохраняется сама ссылка;
- транзиентная ошибка (408/425/429/5xx, транспорт) повторяется один раз внутри вызова; 400 и 401 не повторяются;
- прежний асинхронный контракт (`modelUri`/`generationOptions`/`messages` + опрос `Operation`) отключён провайдером 07.09.2026 и удалён из кода; отката нет;
- дефолтная политика v1: `POST_WITHOUT_IMAGE_ALLOWED=false`, `IMAGE_REQUIRED=true`;
- публикация разрешена только с изображением;
- если обязательный `image_url` отсутствует, неполный draft не сохраняется; неуспешная regenerate не меняет состояние исходного draft.

## 5. Контракты для `WEB` (UI + Auth + Moderation API)

### 5.1 Назначение

- предоставление публичной web-ленты для всех;
- ограничение модераторских разделов по логину и паролю;
- прием решений модерации;
- публикация approved-поста в публичный раздел сайта.

### 5.2 Ролевой доступ

- `Guest` (без учётной записи): доступ только к публичной ленте.
- `Guest` (зарегистрированная учётная запись): то же самое плюс своя вкладка `Доступ` — свои
  сессии, свой журнал, своя почта, свой пароль и заявка на права. Ни одного редакционного
  разрешения у него нет.
- `Moderator`: доступ к публичной ленте, кабинету модератора, разделу pipeline, виджету
  `Сводка дня` и вкладке `Доступ` в объёме своей учётной записи.
- `Admin`: всё перечисленное плюс управление учётными записями и журнал безопасности всего
  сервиса.

### 5.3 Авторизация

- `POST /api/auth/login`, body `{"login":..., "password":...}`:
  - без второго фактора -> `200 {"ok":true,"role":...,"account":{...}}` и подписанная
    HttpOnly cookie, ссылающаяся на строку в `moderator_sessions`;
  - со вторым фактором -> `202 {"status":"2fa_required","challenge_id":...,
    "destination_masked":"e***@example.ru","expires_at":...,"resend_after_seconds":...}`
    **без cookie**.
- `POST /api/auth/login/verify`, body `{"challenge_id":...,"code":...}` -> `200` и cookie.
- Неверные credentials -> `401 {"detail":"invalid credentials"}`; тот же ответ при неизвестном
  логине, отключённой учётной записи и учётной записи без пароля.
- Превышение лимита попыток -> `429 {"detail":"too many login attempts; try again later"}`
  с заголовком `Retry-After`.
- `POST /api/auth/logout` -> `200 {"ok":true}`; строка сессии помечается отозванной, поэтому
  cookie перестаёт действовать даже если браузер её сохранил.
- `GET /api/auth/session` -> гость `{"authenticated":false,"role":"guest","password_reset":...}`
  либо `{"authenticated":true,"role":...,"auth_method":...,"password_reset":...,"account":{...}}`;
  `password_reset` — включено ли восстановление пароля (`PASSWORD_RESET_ENABLED`).
- `POST /api/auth/invite/accept`, body `{"challenge_id":...,"code":...,"password":...}` ->
  `200` и cookie; публичный, потому что у приглашённого ещё нет сессии. Учётная запись, у которой
  пароль уже есть, -> `401`: приглашение задаёт только первый пароль.
- `POST /api/auth/register`, body `{"login":...,"email":...,"password":...}` -> `202`
  `{"status":"verification_required","challenge_id":...,"destination_masked":...}`. Учётная
  запись создаётся в состоянии `pending` с ролью `guest` и войти до подтверждения не может.
  Повтор с логином, адресом и паролем незавершённой регистрации — тот же `202` с новым кодом,
  прежний гасится. `409` — логин занят (в том числе незавершённой регистрацией с другим адресом или
  паролем; тело то же), `422` — недопустимый логин, адрес, пароль не по правилу или попытка занять
  `ADMIN_EMAIL`, `429` — превышен потолок регистраций с этого адреса или кодов подтверждения адреса
  у записи.
- Правило нового пароля (регистрация, приглашение, смена учётных данных, восстановление) —
  `422` с кодом `password_too_short`, `password_too_long`, `password_whitespace`, `password_common`
  или `password_contains_identity` (`moderator-password-policy-v1`); кабинет читает отказ по коду.
- `POST /api/auth/password/forgot`, body `{"identifier": <логин или адрес>}` -> всегда `202
  {"status":"accepted","expires_in_minutes":N}`; письмо со ссылкой `{FRONTEND_BASE_URL}/#reset=<id>.<секрет>`
  получает только годная учётная запись — кто годен, и почему ответ одинаков —
  `moderator-password-recovery-v1`. `429` с `Retry-After` — потолок запросов с адреса.
- `POST /api/auth/password/reset`, body `{"challenge_id":...,"token":...,"new_password":...}` ->
  `200 {"ok":true,"login":...}` **без cookie**: все сеансы записи завершены, коды погашены, привязка
  Yandex ID снята. Неверная или использованная ссылка -> `401`, истёкшая -> `410`, попытки
  исчерпаны -> `429`, пароль не по правилу -> `422 password_*`.
- Оба маршрута восстановления при `PASSWORD_RESET_ENABLED=false` отвечают `404` до разбора тела.
- `POST /api/auth/register/verify`, body `{"challenge_id":...,"code":...}` -> `200` и cookie;
  учётная запись становится `active`, адрес — подтверждённым, роль остаётся `guest`.
- Закрытые методы принимают cookie либо `X-Moderator-Token`. Без них ->
  `401 {"detail":"unauthorized"}`. Разделы `/api/security/*` и `/api/admin/*` токен не
  принимают -> `403`.

### 5.3.1 Вход через Yandex ID

- `GET /api/auth/yandex/start?mode=login|link&redirect_to=...` -> `200 {"authorize_url": ...}`.
  Не редирект: кабинет вызывает эндпойнт через `fetch`, который проглотил бы `302` в
  opaque-ответ, и навигацию выполняет сам. `mode=link` требует сессию; недопустимый
  `redirect_to` -> `422`; выключенный провайдер -> `503`.
- `GET /api/auth/yandex/callback?code&state` -> `303` на `{redirect_to}#auth=<исход>`, где исход
  один из `ok`, `linked`, `denied`, `yandex_not_linked`, `yandex_taken`, `error`. Исход едет во
  фрагменте: он не уходит на сервер и не попадает в журнал доступа обратного прокси.
  Неизвестный или переигранный `state` -> `400`.

### 5.3.2 Своя учётная запись (`/api/security/*`)

Требуют сессию с учётной записью; `X-Moderator-Token` -> `403`.

- `GET /account` -> учётная запись, признак администратора и список привязок.
- `GET /sessions` -> действующие сессии; `POST /sessions/{id}/revoke`;
  `POST /sessions/revoke-others`.
- `GET /events?limit&offset&event_type&outcome&scope` -> журнал. `scope=all` доступен только
  администратору, иначе `403`; неизвестный `event_type` -> `422`.
- `POST /email/start` -> `202`; `POST /email/verify` -> `200`.
- `POST /2fa` `{enabled}` -> `200`; включение без подтверждённого адреса -> `409`.
- `POST /credentials/start` `{current_password,new_login?,new_password?}` -> `202`;
  неверный текущий пароль -> `401`, неподтверждённый адрес -> `409`, занятый логин -> `409`,
  новый пароль не по правилу -> `422 password_*` (§5.3).
- `POST /credentials/verify` `{challenge_id,code}` -> `200`; отзывает прочие сессии.
- `POST /yandex/unlink` `{current_password}` -> `200`.
- `POST /access-request` `{note?}` -> `200`. Заявка на права модератора; прав не даёт.
  `409` — заявка уже подана или у учётной записи они уже есть.
- Смена адреса администратором отклоняется с `409`: этот адрес задан `ADMIN_EMAIL` и меняется
  только правкой `.env` на сервере с рестартом.

Общие коды для кодов подтверждения: `401` — неверный, `410` — истёк, `429` — попытки или
частота исчерпаны, `503` — письмо не отправлено.

### 5.3.3 Управление доступом (`/api/admin/*`)

Требуют роль `admin` и сессию с учётной записью.

- `GET /accounts` -> список учётных записей и допустимые роли; строка несёт
  `self_registered_unverified` — учётная запись из открытой регистрации, чей адрес не подтверждён.
- `POST /accounts` `{login,email,role,display_name?}` -> `201` с приглашением; занятый логин ->
  `409`, неизвестная роль или неверный адрес -> `422`.
- `POST /accounts/{id}/invite` -> повторная отправка приглашения; учётной записи, у которой пароль
  уже есть, -> `409` без письма (восстановление пароля — отдельный путь, §5.3).
- `POST /accounts/{id}/role` `{role}` -> `200`; неизвестная роль -> `422`; выдача `moderator`
  учётной записи с `self_registered_unverified` -> `409` с `code = email_unverified`, ничего не
  меняется (`admin-rights-owner-overview-v1`).
- `POST /accounts/{id}/status` `{active}` -> `200`; отключение отзывает сессии; включение учётной
  записи с `self_registered_unverified` переводит её в `pending`, а не в `active`, и отзывает её
  сессии: дальше её ведёт только код подтверждения адреса (действующий или из повторной
  регистрации с тем же логином, адресом и паролем); в журнале — `account_enabled` с причиной
  `email_unverified` (`admin-rights-owner-overview-v1`).
- `POST /accounts/{id}/revoke-sessions` -> `200 {"ok":true,"revoked":N}`.
- `POST /accounts/{id}/access-request/decline` -> `200`. Роль не меняется, заявку можно подать
  заново. `409` — нерассмотренной заявки нет.
- Назначаемые роли — только `moderator` и `guest`. Попытка выдать `admin` -> `422`: эта роль
  следует за `ADMIN_EMAIL`. Понижение или отключение администратора -> `409`.
- `GET /security/sessions` -> действующие сессии всего сервиса.
- Действие над несуществующей учётной записью -> `404`.

### 5.4 Очередь и решения модерации

`GET /api/moderation/pending` -> `200 {"date":..., "timezone":..., "items":[...]}`. Элемент содержит `draft_id`, `state`, `allowed_actions[]`, `title`, nullable `topic`/`topic_label`, `body_ru`, `body_length`, `image_url`, `content_provider`, `image_provider`, `generated_by`, `source_links[{title,url}]`, timestamps, counters, `prompt_logs[]`, nullable `scheduled_publish_at`/`scheduled_publish_at_local`, `timezone` и nullable `publication_id`/`publication_visibility`/`publication_post_date`.

Необязательный параметр `?date=YYYY-MM-DD` сужает ответ до одного календарного дня и возвращается в поле `date`. Без параметра поведение прежнее: 200 самых новых строк по всем дням, `date: null`. Неразбираемая дата -> `422 {"detail":"date must be in YYYY-MM-DD format"}`.

`GET /api/moderation/publications` возвращает полный архив строк `published_posts` вместе с draft-данными и действиями, доступными для текущей visibility. Принимает тот же `?date=`.

`GET /api/moderation/dates` -> `200 {"timezone":..., "today":..., "items":[{"date","total","awaiting_moderation","approved","published","rejected","other"}]}`. Индекс дат редакционного стола: по одной записи на календарный день, в котором есть материалы, от новых к старым, не более 730 записей. `today` вычисляется в поясе сервиса, а не в поясе браузера.

День, за которым числится материал: `COALESCE(published_posts.post_date, post_drafts.scheduled_post_date, локальная дата post_drafts.created_at)`. Назначенный момент публикации (`scheduled_publish_at`) на группировку не влияет — это то же правило, что и в недельном архиве.

`POST /api/moderation/generate` создаёт новую версию черновика текущего
локального дня; `allow_skipped_day=true` разрешает ручную субботнюю публикацию,
но не воскресенье.

`POST /api/moderation/{draft_id}/approve|reject|regenerate|regenerate-image|regenerate-translation|reopen|publish|unpublish|hide|restore` принимает:

```json
{"request_id":"req-1","comment_text":"optional"}
```

`request_id` optional; сервер сгенерирует уникальный `web-{action}-{time_ns}`.
Канонический ответ:

```json
{
  "draft_id": "550e8400-e29b-41d4-a716-446655440000",
  "request_id": "req-1",
  "action": "regenerate",
  "state": "awaiting_moderation",
  "effective_draft_id": "7c9e6679-7425-40de-944b-e07fc1f90ae7"
}
```

При `reject` ответ имеет `state:"rejected"`. При `regenerate` без лимита создаётся новый полный вариант из сохранённого корпуса исходной даты; live-источники не вызываются, пустой корпус даёт `400`. Старый draft становится `superseded` только после успешного создания дочернего. Отдельные `/publish` и `/unpublish` выполняют немедленную ручную публикацию и soft-снятие. `/hide` и `/restore` управляют обратимой видимостью.

Ошибки: `409` для повторного действия текущего статуса и действия, недоступного в текущем статусе; прочие `ValueError` -> `400`; Pydantic validation -> `422`. Повтор того же `request_id` возвращает состояние draft первой операции независимо от нового action.

`GET /api/moderation/{draft_id}/events` -> `{"items":[{"request_id","action","actor","comment_text","created_at"}]}`.

`GET /api/moderation/{draft_id}/prompts` -> `{"draft_id":"...","items":[{"kind","provider","system_prompt","user_prompt","created_at"}]}`. Требует auth; неизвестный draft -> `404`. Промпты читаются из `metadata_json.prompt_logs_json`. `regenerate-image` сохраняет draft/state/text/sources и меняет только обложку; при наличии публикации её `image_url` синхронизируется.

`GET /api/moderation/digests` возвращает `state`, `visibility` и
`allowed_actions`. Маршруты
`POST /api/moderation/digests/{week_key}/approve|publish|reject|unpublish|hide|restore|reopen|regenerate|regenerate-image|regenerate-translation|review`
обслуживают полный lifecycle недельного дайджеста по тем же правилам, что
daily-пост. Новый или пересобранный дайджест имеет
`awaiting_moderation/unpublished`; public API начинает отдавать его только
после `approve -> publish`.

### 5.4e Языковая квота

`GET /api/moderation/quota` (auth) -> `200`:

```json
{
  "ru_percent": 70,
  "en_percent": 30,
  "ru_ratio": 0.7,
  "en_ratio": 0.3,
  "env_ru_percent": 70,
  "env_en_percent": 30,
  "is_custom": false,
  "updated_at": null,
  "updated_by": null,
  "items_per_post": 10,
  "target_ru_items": 7,
  "target_en_items": 3,
  "min_ru_percent": 1,
  "max_ru_percent": 99
}
```

`POST /api/moderation/quota` (auth) принимает `{"ru_percent": 1..99}`; ответ совпадает
с `GET` плюс `message`. `POST /api/moderation/quota/reset` (auth) удаляет сохранённое
значение и отвечает тем же телом с `is_custom=false`.

Правила:
- передаётся только русская доля; английская — дополнение до 100 и отдельно не хранится,
  иначе пару можно было бы сохранить рассогласованной;
- значение вне `1..99` -> `422`, действующая квота при этом не меняется; границы
  повторяют `ru_ratio`/`en_ratio` в `Settings`, строго лежащие между 0 и 1;
- `target_ru_items`/`target_en_items` считаются той же арифметикой, что применяет
  `select_items_with_ratio()`, поэтому кабинет обещает ровно тот split, который получится;
- значение хранится в `runtime_settings` (`key`, `value`, `updated_at`, `updated_by`) и
  восстанавливается при старте; нечитаемая строка откатывает сервис к `.env`;
- при нехватке материала одного языка пост добирается другим, а причина попадает в
  `metadata_json.quota_fallback_reason` и в строку `Языковая квота` сводки дня;
- действовавшая квота пишется слепком в `metadata_json.quota_ru_percent`, поэтому
  позднее изменение настройки не переписывает ярлык уже готового материала.

### 5.4d Общее время публикации

`GET /api/moderation/schedule` (auth) -> `200`:

```json
{
  "publish_time": "18:00",
  "env_publish_time": "09:00",
  "is_custom": true,
  "updated_at": "2026-09-02T20:24:11.994387",
  "updated_by": "moderator_web_user",
  "timezone": "Europe/Moscow",
  "draft_window_opens_at": "15:00",
  "draft_lead_time_hours": 3
}
```

`POST /api/moderation/schedule` (auth) принимает `{"publish_time":"HH:MM"}`; ответ
совпадает с `GET` плюс `message`. `POST /api/moderation/schedule/reset` (auth) удаляет
сохранённое значение и отвечает тем же телом с `is_custom=false`.

Правила:
- время задаётся в поясе сервиса `TIMEZONE` и действует для **всех** плановых публикаций;
- в кабинете это пикер суток `00:00`–`23:59` (часы `00`–`23`, минуты `00`–`59`), а не
  12-часовые часы браузера; API принимает ту же строку `HH:MM`;
- правило корректности одно с `.env` (`normalize_publish_time()`); недопустимое значение
  -> `422 {"detail":"publish time ..."}`, действующее время при этом не меняется;
- значение хранится в `runtime_settings` (`key`, `value`, `updated_at`, `updated_by`) и
  восстанавливается при старте процесса; нечитаемая строка откатывает сервис к `.env`,
  а не останавливает планировщик;
- `draft_window_opens_at` — производное `publish_time - draft_lead_time_hours` с
  ограничением снизу на `00:00` того же дня;
- изменение действует на планировщик со следующего tick и на дедлайн модерации
  черновиков, созданных после него; уже назначенный `scheduled_publish_at` не сдвигается.

### 5.4b Ручное время публикации

`POST /api/moderation/{draft_id}/schedule` (auth) принимает:

```json
{"publish_at":"2026-09-02T18:45","request_id":"req-1","comment_text":"optional"}
```

`publish_at` — локальный момент в часовом поясе сервиса `TIMEZONE`, формат
`YYYY-MM-DDTHH:MM`; значение с явным offset также принимается, и тогда offset
побеждает. Ответ:

```json
{
  "draft_id": "550e8400-e29b-41d4-a716-446655440000",
  "request_id": "req-1",
  "action": "schedule",
  "state": "approved",
  "scheduled_publish_at": "2026-09-02T15:45:00",
  "scheduled_publish_at_local": "2026-09-02T18:45",
  "post_date": "2026-09-02",
  "timezone": "Europe/Moscow",
  "effective_draft_id": "550e8400-e29b-41d4-a716-446655440000",
  "message": "publication scheduled for 2026-09-02T18:45 (Europe/Moscow)"
}
```

`POST /api/moderation/{draft_id}/unschedule` принимает
`{"request_id":"optional","comment_text":"optional"}` и возвращает тот же набор
полей с пустым `scheduled_publish_at`.

Ошибки: `409` при статусе, отличном от `approved` (`action 'schedule' is
unavailable for status '<state>'`), и при `unschedule` без назначенного момента
(`publication has no scheduled publish time`); `422` при неразбираемом значении,
моменте в прошлом и моменте дальше 90 суток; `401` без авторизации.

Назначенный момент исполняется `run_scheduler_tick()` до применения календарных
правил и отменяет автопубликацию по `publish_time` для своего черновика
(`action = waiting_manual_publish_time` до наступления момента,
`scheduled_published` — в пропускаемый календарём день). Публикация расходует
момент; `reject`, `reopen`, `regenerate` и переход в `superseded` его снимают.
`post_date` при этом не меняется и берётся из `scheduled_post_date` черновика.

### 5.4c Дополнительные циклы редактуры

`POST /api/moderation/{draft_id}/review` (auth) принимает
`{"rounds": 1..5, "request_id": "...", "comment_text": "..."}`; `rounds` по умолчанию `1`.

```json
{
  "draft_id": "...",
  "action": "review",
  "state": "awaiting_moderation",
  "rounds": 2,
  "verdict": "approve",
  "ready": true,
  "fact_check_ran": false,
  "revisions_applied": 1,
  "body_changed": true,
  "translation_error": "",
  "body_ru": "...",
  "message": "editorial review ran 2 round(s); the Russian text was revised"
}
```

Правила:
- `rounds` — верхняя граница, а не квота: цикл останавливается, как только редактор
  одобрил текст, и `rounds` в ответе показывает фактически потраченное число;
- значение вне `1..5` -> `422`; ни одного обращения к провайдеру при этом не происходит;
- `editorial_review_enabled=false` или провайдер без редактора (`local`) -> `409`;
- материал сверяется с сохранёнными источниками; список источников и обложка не меняются;
- при изменении русского текста английская версия пересобирается следом; сбой перевода
  не откатывает редактуру, а возвращается в `translation_error`;
- повтор того же `request_id` не тратит новых циклов и возвращает сохранённое состояние;
- запуск пишется в `moderation_events` как `review`, промпты — в `metadata_json.prompt_logs_json`,
  суммарное число ручных циклов — в `metadata_json.editorial_review_manual_cycles`;
- действие доступно в тех же состояниях, что `regenerate`, включая опубликованный и скрытый
  материал; опубликованная запись обновляется вместе с черновиком.

`POST /api/moderation/digests/{week_key}/review` (auth) — тот же контракт для недельного
дайджеста: он сверяется с опубликованными постами недели, из которых собран, ответ
содержит `item` карточки дайджеста, а событие пишется как `review_digest`.

### 5.4f Правки модератора в черновике

`POST /api/moderation/{draft_id}/edit` (auth) принимает:

```json
{
  "request_id": "web-edit-1",
  "comment_text": null,
  "body_ru": "Технологии: свой заголовок\n\nСвой текст.",
  "body_en": null,
  "text_guidance": "убрать оценочные формулировки",
  "image_guidance": "холодная палитра, без людей",
  "image_prompt": null,
  "run_review": true,
  "rounds": 1,
  "regenerate_image": false
}
```

Ответ `200`:

```json
{
  "draft_id": "...",
  "action": "edit",
  "state": "awaiting_moderation",
  "ok": true,
  "body_changed": true,
  "body_ru": "...",
  "body_en": "...",
  "image_url": "https://api.example/api/images/42",
  "text_guidance": "убрать оценочные формулировки",
  "image_guidance": "холодная палитра, без людей",
  "image_prompt": "",
  "review": {"rounds": 1, "verdict": "approve", "ready": true},
  "review_error": "",
  "translation_error": "",
  "image_error": "",
  "message": "the text was updated; editorial review ran 1 round(s), verdict approve"
}
```

Правила:
- четыре вида правки едут одним запросом, потому что это одно редакционное решение:
  модератор, переписавший абзац *и* попросивший новую обложку, имеет в виду обложку по
  переписанному тексту. Разнесённые по вызовам, порядок был бы его заботой, а ошибка в
  нём — молчаливой;
- пустое поле текста (`body_ru`, `body_en`) значит «поле не редактируется»: пустого поста
  не бывает, и именно это отправляет форма с предзаполненной textarea, которую не трогали;
- пустая строка в `text_guidance` / `image_guidance` / `image_prompt`, наоборот, отзывает
  сохранённую рекомендацию; `null` оставляет её без изменений. Без этого различия
  рекомендацию нельзя было бы снять;
- текст модератора сохраняется дословно: без `enforce_body_length()`, без ремонта
  структуры, без переписывания. Верхняя граница — `MAX_MANUAL_BODY_CHARS` (20 000);
  поле сверх лимита -> `422`;
- `run_review` запускает цикл «автор -> редактор -> фактчекер» **после** сохранения, и при
  наличии рекомендации цикл начинается с автора: редактор мог бы одобрить текст на первом
  раунде, и рекомендация не дошла бы до автора вовсе;
- `regenerate_image` пересобирает обложку после сохранения, используя только что
  сохранённые `image_guidance` / `image_prompt`;
- сбой редактуры, перевода или обложки не откатывает сохранённый текст: ответ остаётся
  `200` с `ok=false` и причиной в `review_error` / `translation_error` / `image_error`;
- ручная правка `body_ru` удаляет сохранённый вердикт `editorial_review_*` (он описывал
  другой текст) и тянет за собой пересборку английской редакции, если `body_en` не передан;
- инструкции живут в `metadata_json` (`moderator_text_guidance`, `moderator_image_guidance`,
  `moderator_image_prompt`) и действуют при каждой следующей редактуре и пересборке
  обложки этого черновика, включая запущенные обычными `review` и `regenerate-image`;
  `regenerate` создаёт новый черновик и их не переносит;
- сохранение пишется в `moderation_events` как `edit`, а `metadata_json` получает
  `manual_edit_at`, `manual_edit_by`, `manual_edit_count`; повтор того же `request_id`
  возвращает сохранённое состояние и не применяет правку дважды;
- недоступное состояние -> `409`, неизвестный черновик -> `404`;
- действие доступно там же, где `review`, включая опубликованный и скрытый материал;
  опубликованная запись обновляется вместе с черновиком. Недельный дайджест несёт тот же
  контракт через `POST /api/moderation/digests/{week_key}/edit` (см. 5.4f-digest).

### 5.4f-digest Правки модератора в недельном дайджесте

`POST /api/moderation/digests/{week_key}/edit` (auth) принимает ту же модель
`DraftEditRequest`, что и ежедневный пост. Ответ — зеркало daily (`ok`, `body_changed`,
guidance-поля, `image_url`) плюс `week_key` и `item` карточки дайджеста.

Правила те же, что в 5.4f, с отличиями носителя:

- инструкции и `manual_edit_*` живут в `weekly_summaries.metadata_json`; публичная
  карточка читает ту же строку, отдельного `UPDATE published_posts` нет;
- ручной текст не прогоняется через `ensure_prefixed_headline` / `enforce_body_length`;
- `run_review` сверяет дайджест с телами публичных постов окна понедельник-суббота;
- полный `regenerate` пересобирает ту же строку и сохраняет стоячие инструкции, но
  текстовая рекомендация в авторский вызов не уходит;
- событие пишется как `edit` с `draft_id=digest:{week_key}`; неизвестная неделя -> `404`.

### 5.4g История обложек материала

`GET /api/moderation/{draft_id}/images` и `GET /api/moderation/digests/{week_key}/images`
(auth) -> `200`:

```json
{
  "owner_kind": "draft",
  "owner_id": "...",
  "items": [
    {
      "image_id": 42,
      "image_url": "https://api.example/api/images/42",
      "image_prompt": "...",
      "prompt_source": "moderator",
      "provider": "yandexart",
      "media_type": "image/jpeg",
      "byte_size": 184320,
      "created_at": "2026-09-09T08:00:00",
      "is_current": true
    }
  ]
}
```

Правила:
- порядок — от свежей обложки к старой; текущая обложка материала это та, на которую
  указывает его `image_url`, а список — всё, что для него когда-либо генерировалось
  или было унаследовано (`prompt_source='inherited'`);
- галерею в консоли имеют ежедневный пост и недельный дайджест;
- байты не передаются: консоль показывает обложки через `/api/images/<id>`, который
  кешируется навсегда. Это та же причина, по которой обложки вынесли из контентных таблиц;
- две записи с побайтово одинаковой обложкой получают по своей связи: дедупликация байтов
  это решение хранения, а не редакционное;
- `is_current` вычисляется на сервере: строки хранят относительную ссылку, консоль
  получает абсолютную, и сравнение через эту границу перестало бы совпадать при смене
  `PUBLIC_API_BASE_URL`, после чего ни одна карточка не считалась бы текущей;
- неизвестный материал -> `404`.

### 5.4h Переключение между обложками поста

`POST /api/moderation/{draft_id}/select-image` (auth) принимает
`{"image_id": 42, "request_id": "optional", "comment_text": "optional"}` и отвечает `200`:

```json
{
  "draft_id": "...",
  "action": "select_image",
  "state": "awaiting_moderation",
  "image_id": 42,
  "image_url": "https://api.example/api/images/42",
  "effective_draft_id": "...",
  "message": "cover switched to an existing one; nothing was generated"
}
```

Правила:
- прямой вызов маршрута сразу переставляет ссылку; в консоли Editorial desk клик по
  галерее только меняет превью, а persist — `Сохранить правки` либо Approve / Publish /
  Regenerate на том же черновике;
- ни один провайдер не вызывается: байты лежат в `post_images` с момента генерации, и
  смена обложки — перестановка ссылки. Это и есть смысл действия: вернуть отвергнутую
  обложку раньше можно было только повторной генерацией, то есть платным вызовом, вся
  цель которого — отменить предыдущий;
- заменяемая обложка остаётся в истории, поэтому переключение обратимо тем же действием;
- `image_id` проверяется по `post_image_links` в пределах этого поста, и эта проверка —
  граница авторизации, а не удобство: без неё идентификатор в теле запроса позволял бы
  назначить посту любое изображение из базы. Чужой или несуществующий идентификатор ->
  `404` (одинаково: различимый ответ подтверждал бы принадлежность обложки чужому
  материалу); `image_id < 1` -> `422`; недоступный статус -> `409`; неизвестный черновик -> `404`;
- `image_prompt`, `image_prompt_source` и `image_provider` переписываются из связи
  выбранной обложки — они описывают действующую обложку, а провайдер ещё и питает
  `generated_by` и раскрытие ИИ (`ai_disclosure`). У legacy-связи их нет, и тогда сохранённые значения
  остаются;
- `image_generation_error`, `image_fallback` и `image_inherited_from` удаляются, а
  `image_selected_at` / `image_selected_by` записываются: осознанный выбор старше
  автоматического решения;
- опубликованная запись обновляется вместе с черновиком;
- повтор того же `request_id` не переключает обложку второй раз;
- действие пишется в `moderation_events` как `select_image` и доступно ровно там же, где
  `regenerate_image`. Недельный дайджест несёт тот же маршрут:
  `POST /api/moderation/digests/{week_key}/select-image`; связь проверяется по
  `owner_kind=digest` этой недели, чужой `image_id` -> `404`, событие пишется с
  `draft_id=digest:{week_key}`. В консоли вкладки Weekly digest клик по галерее только
  меняет превью, persist — `Сохранить правки` либо Approve / Publish / Regenerate на
  той же неделе.

### 5.4a Выбор нейросетей генерации

`GET /api/moderation/providers` (auth) -> `200`:

```json
{
  "content_provider": "auto",
  "image_provider": "yandexart",
  "effective_content_provider": "deepseek",
  "effective_image_provider": "yandexart",
  "env_content_provider": "auto",
  "env_image_provider": "auto",
  "content_options": [{"value":"deepseek","label":"DeepSeek","available":true}],
  "image_options": [{"value":"yandexart","label":"Alice AI ART","available":true}],
  "generated_by": "DeepSeek/Alice AI ART"
}
```

`POST /api/moderation/providers` (auth) принимает `{"content_provider":"...","image_provider":"..."}`;
хотя бы одно поле обязательно, иначе `422`. Ответ совпадает с `GET` плюс `message`.

Правила:
- допустимые значения: `content_provider` — `auto|deepseek|gigachat|local`,
  `image_provider` — `auto|yandexart|local`; другое значение -> `422`;
- `available=false` означает отсутствие API-ключа в `Settings`
  (`yandexart` дополнительно требует `yandex_art_folder_id`); попытка выбрать
  такой provider -> `409 {"detail":"... has no API key configured"}`;
- `auto` снимает override: снова действует `CONTENT_PROVIDER`/`IMAGE_PROVIDER` из `.env`;
- выбор хранится в таблице `runtime_settings` (`key`, `value`, `updated_at`,
  `updated_by`) и восстанавливается при старте процесса;
- выбор действует на следующую генерацию текста и обложки: ручная генерация
  черновика, `regenerate`, `regenerate_image`, пересборка дайджеста и scheduler tick;
- API-ключи в браузер не передаются, отдаются только флаги доступности.

`metadata_json` черновика и дайджеста хранит `content_provider` и `image_provider`
как **фактически сработавшие** провайдеры. Если выбранный LLM недоступен и
генерация ушла в local fallback, записывается `local`. Сохранённая (не
перегенерированная) обложка дайджеста сохраняет провайдера, который её создал.

### 5.4b План тематик

`GET /api/moderation/topics` (auth) -> `200`:

```json
{
  "version": 1,
  "topics": [
    {"slug":"llm_and_agents","label_ru":"LLM и агенты",
     "label_en":"LLM and agents","keywords":["llm","agent"]}
  ],
  "schedule": {"0":"llm_and_agents","1":"...","2":"...","3":"...","4":"..."},
  "is_custom": false,
  "updated_at": null,
  "updated_by": null,
  "weekdays": [{"weekday":0,"label":"Понедельник"}],
  "weekdays_en": [{"weekday":0,"label":"Monday"}],
  "default_source": "configuration",
  "template": {"version":1,"topics":[...],"schedule":{...}},
  "plan_error": null
}
```

`POST /api/moderation/topics` (auth) принимает `{"topics":[...],"schedule":{...}}`.
Ответ совпадает с `GET` плюс `message`. `POST /api/moderation/topics/reset` (auth) удаляет
сохранённый план и отвечает тем же телом с `is_custom=false`: у администратора — план из `.env`,
у модератора — пустой план (`topics: []`, `schedule: {}`).

Поля происхождения (`moderator-empty-topic-plan-v1`): `default_source` — что действует без
сохранённой записи (`configuration` у администратора, `empty` у модератора); `template` — план из
`.env` в той же форме, кабинет модератора берёт его в форму кнопкой «Взять темы из шаблона» без
запроса; `plan_error` — почему сохранённая запись не прочитана (тогда действует план из `.env`),
иначе `null`.

Правила:
- план заменяется целиком, а не патчится по полям: расписание и справочник обязаны быть
  согласованы, и частичное обновление позволило бы удалить рубрику запросом, который
  одновременно оставляет день указывающим на неё;
- `slug` соответствует `^[a-z0-9_]{2,40}$`, уникален в справочнике и не равен
  `weekly_digest`; под ним материал числится в архиве. Кабинет выводит его из `label_ru` и
  не даёт ввести руками, поэтому `422` по этой причине модератор в норме не видит. Новое
  `label_ru` — новая рубрика с новым `slug`; сервер форму запроса не меняет и остаётся
  валидатором, а действия над архивным черновиком опознают его рубрику по паре
  «`slug` + `label_ru`» (`topic-rename-new-entity-v1`);
- `label_ru` обязателен; пустой `label_en` падает на `label_ru`; ключевые слова тримятся,
  дедуплицируются без учёта регистра, не более 30 на рубрику; рубрик от 1 до 20;
- `schedule` покрывает ровно дни `0`..`4` (Пн-Пт), и каждое значение указывает на рубрику
  справочника; день `5`/`6` в расписании -> `422`;
- любое нарушение -> `422 {"detail":"<причина для модератора>"}`, и действующий план
  при этом не заменяется;
- одна рубрика может стоять на нескольких днях, поэтому справочник допускается меньше пяти
  рубрик; минимум в пять тем относится только к посевному `DAILY_TOPICS`;
- план хранится у владельца — `account_settings` (`account_id`, `key`, `value`, `updated_at`,
  `updated_by`), ключ `topic_plan` — и восстанавливается при старте процесса; пока строки нет,
  у администратора действует план из `.env`, у модератора план пуст (решение 14);
- пустой план не готовит день: «Собрать черновик дня» (`POST /api/moderation/generate`) отвечает
  `409 {"code":"topic_plan_empty"}` раньше обращения к источникам и проверки бюджета, тик
  записывает владельцу действие `no_topics`, включение автовыпуска
  (`POST /api/moderation/schedule/automation`, `enabled: true`) — тот же `409`; сохранить пустой
  план нельзя (`422`, рубрик от 1);
- модераторам, у которых своего плана не было, при первом старте релиза с этим правилом один раз
  записан план из `.env` (`updated_by = system:configuration`, отметка
  `runtime_settings.topic_plan_moderators_seeded`);
- сохранённая редакция действует для всех последующих недель до следующего изменения:
  еженедельного подтверждения не требуется;
- план действует на следующую генерацию; уже созданный материал сохраняет тему, названия и
  ключевые слова (`topic_keywords_json`) из своего `metadata_json`.

Суббота повторяет тему пятницы (кламп индекса дня по числу дней расписания), воскресенье
занято дайджестом и темы из плана не берёт.

### 5.5 Публичные посты

- `GET /api/public/posts/latest` -> `{"item":null}` либо `{"item":Post}`.
- `GET /api/public/posts/{post_id}` -> `{"item":Post}`; неизвестный, unpublished или hidden integer id -> `404 {"detail":"post not found"}`.
- `Post`: `id`, UUID `draft_id`, `title`, `body_ru`, `image_url`, уникальные `source_links[]`, `post_date`, `published_at`, `public_url`, `visibility:"public"`, nullable `content_provider`/`image_provider`, `generated_by` и `ai_disclosure`.
- `generated_by` — подпись нейросетей в формате `DeepSeek/Alice AI ART` (текст/изображение). Значения читаются из `post_drafts.metadata_json` исходного черновика через LEFT JOIN по `draft_id`; для публикаций, созданных до появления фичи, поля пусты. Читателю подпись не показывается (`ai-content-disclosure-v1`): имена моделей — для кабинета и API.
- `ai_disclosure` — вид раскрытия ИИ: `text_and_cover`, `text`, `cover` или `null`, когда модель ничего не сделала. Правило — `app/ai_disclosure.py` (по тем же `content_provider`/`image_provider` и наличию `image_url`); страница формулирует строку на языке читателя и ставит её последней строкой карточки.
- Все public endpoints и legacy `/feed` фильтруют только `visibility=public`.

`public_url` вычисляется как `/news/{id}`, но FastAPI не регистрирует такой route: это логический будущий URL, а не routable страница MVP. Публичный UI сейчас доступен только на `/` и `/en/`. Кнопка «Поделиться» копирует клиентский адрес `/?week={week_key}#post-{id}` (для дайджеста — `#digest`) на документе текущей локали; `public_url` в буфер не подставляется.

### 5.6 Weekly digest

- `GET /api/public/digest/latest` -> `{"item":null}` либо `{"item":Digest}`.
- `GET /api/public/digest/{week_key}` -> `{"item":Digest}`; неизвестный ключ -> `404`.
- `Digest`: `week_key`, `body_ru`, `image_url`, уникальные `source_links[]`
  (без повторов статей из нескольких дней недели), `published_at`, `title`,
  `public_url`, nullable `content_provider`/`image_provider`, `generated_by` и `ai_disclosure`
  (смысл — как у `Post`). Значения читаются из `weekly_summaries.metadata_json`.

Ответ всегда обернут в `item`. Scheduler передает в `week_key` ISO-дату воскресенья (например, `2026-08-02`), а не `2026-W31`. `public_url=/news/digest/{week_key}` также логический и не имеет HTML-route.
Поле API `published_at` здесь является alias для `weekly_summaries.created_at`;
publish фиксируется в `moderation_events` с subject `digest:<week_key>`.

### 5.7 Недельный архив

- `GET /api/public/weeks/current` возвращает текущую непустую неделю; если она пуста — ближайшую предыдущую непустую, затем ближайшую следующую. Только при полностью пустом архиве возвращается empty state без навигации.
- `GET /api/public/weeks/{week_key}` принимает ISO-дату воскресенья; другой формат или день недели возвращает `422`, неделя без public-публикаций — `404`.
- Ответ содержит `week_key`, `window_start`, `window_end`, `posts[]`, nullable `digest`, `previous_week_key`, `next_week_key`, `is_empty`, `is_current`. Последнее поле позволяет UI показать ненавязчивую подпись «Текущая неделя» без сравнения дат на клиенте.
- `previous_week_key`/`next_week_key` указывают на ближайшие недели с public daily-постом или digest и пропускают пустые календарные недели. На границе соответствующее поле равно `null`, а UI отключает кнопку.
- Empty response (`200`, `is_empty:true`) допустим только для `/current`, когда во всём архиве нет public-контента.
- `posts[]` содержит public daily-посты Пн–Пт и возможный ручной субботний
  пост, отсортированные по `post_date` от более новых к более старым.
  Existing digest пересобирается при publish/unpublish/hide/restore
  daily-поста и также фильтруется по visibility.
- Публичный UI собирает ленту недели по правилу актуальности: ключ
  daily-поста — `post_date`, ключ дайджеста — `week_key` (воскресенье).
  Более поздняя календарная дата отображается выше, поэтому public digest
  стоит над всеми daily-постами той же недели.
- Каждая публичная карточка daily-поста и воскресного дайджеста несёт
  иконку «Поделиться» справа в строке мета, без текстовой подписи и без
  отдельной строки. Ссылка сохраняет локаль документа, добавляет `?week={week_key}`
  и якорь `#post-{id}` или `#digest`, загружает эту неделю и прокручивает к
  карточке. Это не HTML-route `/news/...`.

### 5.8 Pipeline и operations

`GET /api/pipeline/status/latest` и `GET /api/pipeline/status/{run_id}` требуют auth и возвращают `run_id`, optional latest `draft_id`/`scheduled_post_date`, optional `summary`, `prompt_logs[]` и `stages[]`. `summary` строится из metadata последнего драфта: `topic` (человекочитаемая подпись), `sources` (`RSS: N · GNews: M · Selected: K`), `quota` и `moderation` по фактическому `state`. `prompt_logs` — аудит промптов того же драфта. Персистентных runs нет: `{run_id}` не используется для выборки, оба routes всегда строят оценочный статус по самому новому `post_drafts`.
Строка stage `dedup: strict URL + signature check complete` является упрощенным UI-report: уникальность применяется при DB insert, текущая выборка схлопывается по URL/заголовку перед генерацией поста, а `source_links` поста и дайджеста сохраняются без повторов. Historical rows по-прежнему не исключаются из candidate list.
Строки `LLM: done / draft generated` и `image: cover generated` также показывают только наличие draft/image. Они не подтверждают выполнение T5 (аналитический материал во всех provider paths) или T6a (отдельный LLM-вызов для image prompt).

Auth-required operations: `POST /ops/ingest`, `POST /ops/publish-approved`, `POST /ops/scheduler/tick`. Legacy endpoints `/feed`, `/moderation/drafts`, `/moderation/events/{draft_id}`, `/moderation/decision` сохранены для совместимости и имеют несколько отличающиеся response shapes/status handling.

## 6. Реализованные гарантии и planned-надежность

Stage 1 гарантирует:
- внешние HTTP-вызовы имеют timeout и деградируют к пустому результату/следующему provider/local fallback;
- данные для публикации используются только после записи черновика в БД;
- публикация выполняется только для состояния `approved`;
- запрос без авторизации отклоняется с `401`;
- повторный `request_id` не выполняет повторную смену статуса.

Planned/future:
- унифицированные retry/backoff и circuit-breaker policies;
- персистентные записи всех provider/auth errors с кодом, причиной и `correlation_id`;
- гарантированная внешняя доставка alert/notification.
