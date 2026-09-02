# Глоссарий идентификаторов и ключей (onboarding)

## Назначение

Документ фиксирует единые определения и правила использования ключевых идентификаторов сервиса.
Цель: убрать неоднозначность в требованиях, коде, логах и тестах после перехода интерфейса на web.

## Термины

### `actor`

- Что это: строковая метка инициатора успешного действия модерации.
- Где используется: поле `moderation_events.actor`.
- В Stage 1 принимает значения `moderator_web_user` для cookie-сессии и `moderator_api_user` для `X-Moderator-Token`.
- Отдельной сущности пользователя и поля `moderator_user_id` в текущей схеме нет.

Пример:

```text
moderator_web_user
```

### `request_id`

- Что это: идентификатор клиентского запроса к API модерации.
- Где используется: защита от повторной обработки одного и того же решения.
- Важное правило: повторный `request_id` не должен повторно менять статус черновика.

Пример:

```text
req-4d3f-1042
```

### `draft_id`

- Что это: первичный идентификатор черновика поста в таблице `post_drafts`.
- Где используется:
  - ключ состояния модерации и публикации;
  - связь с `moderation_events` и `published_posts`.
- Важное правило: один `draft_id` может быть опубликован не более одного раза.

Пример:

```text
550e8400-e29b-41d4-a716-446655440000
```

### `published_posts.id`

- Что это: целочисленный идентификатор опубликованного поста, создаваемый SQLite.
- Где используется: параметр `{post_id}` в `GET /api/public/posts/{post_id}` и при вычислении `public_url`.
- Отдельного поля `public_post_id` в implemented MVP нет.

Пример:

```text
42
```

### `public_url`

- Что это: вычисляемый логический URL из HTTP-ответа.
- Где используется: поле API для постов и weekly digest.
- Важное ограничение Stage 1: значения `/news/{id}` и `/news/digest/{week_key}` не сохраняются в БД и не имеют зарегистрированных HTML-route; рабочий публичный UI находится на `/`.

Пример:

```text
/news/42
```

Рабочая ссылка «Поделиться» на статическом фронте — не это поле, а клиентский URL
`/?week={week_key}#post-{id}` или `/en/?week={week_key}#digest`. Он открывает ту же
SPA-страницу, подгружает неделю и прокручивает к карточке.

### `week_key`

- Что это: ключ записи недельного дайджеста в формате ISO-даты воскресенья `YYYY-MM-DD`.
- Где используется:
  - `weekly_summaries.week_key`;
  - `GET /api/public/digest/{week_key}`;
  - ключ актуальности дайджеста на публичной недельной странице (карточка с более поздней датой стоит выше);
  - источник окна `window_start`/`window_end` (Пн-Сб этой недели), которое карточка дайджеста печатает в подзаголовке;
  - параметр `?week=` в клиентской ссылке «Поделиться».
- Важное правило: ключ вычисляется scheduler по локальной дате `Europe/Moscow`; недельная ротация тем по этому ключу в Stage 1 не реализована.

Пример:

```text
2026-08-02
```

### `prompt_logs_json`

- Что это: JSON-массив промптов, использованных при формировании черновика (отбор темы, текст, image prompt, генерация изображения).
- Где хранится: строковое поле внутри `post_drafts.metadata_json`.
- Где отдаётся: `prompt_logs` в `GET /api/moderation/pending`, `GET /api/pipeline/status/*`, а также `GET /api/moderation/{draft_id}/prompts`.
- Доступ: только авторизованный модератор.

Пример элемента:

```json
{"kind":"post_summary","provider":"local","system_prompt":"...","user_prompt":"...","created_at":"2026-08-20T05:30:00"}
```

### `content_provider` / `image_provider` (metadata)

- Что это: провайдеры, которые **фактически** сформировали текст и обложку конкретной публикации.
- Где хранится: строковые поля внутри `post_drafts.metadata_json` и `weekly_summaries.metadata_json`.
- Значения: `deepseek|gigachat|local` и `yandexart|local`. При уходе в local fallback записывается `local`, а не запрошенный провайдер.
- Где отдаётся: `content_provider`/`image_provider` и производное `generated_by` в public API поста и дайджеста, в очереди модерации и в разделе дайджестов.
- Не путать с одноимёнными ключами `runtime_settings`: там хранится *выбор* модератора (включая `auto`), здесь — *результат* генерации.

### `generated_by`

- Что это: подпись нейросетей публикации в формате `<текстовая LLM>/<image-провайдер>`, например `DeepSeek/YandexART`.
- Как вычисляется: из пары `content_provider`/`image_provider` метаданных; отсутствующая часть опускается, при полном отсутствии данных строка пустая.
- Где отдаётся: public API поста и дайджеста, очередь модерации, раздел дайджестов, `GET /api/moderation/providers`.
- Где отображается: подзаголовок публичной карточки ежедневного поста и недельного дайджеста (`ИИ: DeepSeek/YandexART`), мета-строки черновика и дайджеста в кабинете.

### `runtime_settings.content_provider` / `runtime_settings.image_provider`

- Что это: выбор провайдеров, сделанный модератором в кабинете.
- Значения: `auto|deepseek|gigachat|local` и `auto|yandexart|local`; `auto` снимает override и возвращает конфигурацию `.env`.
- Где хранится: таблица `runtime_settings` (`key`, `value`, `updated_at`, `updated_by`); переживает рестарт процесса.
- Где отдаётся/меняется: `GET|POST /api/moderation/providers`; доступ — только авторизованный модератор.
- API-ключи провайдеров здесь не хранятся: они остаются в окружении и в браузер не передаются.

### `runtime_settings.topic_plan`

- Что это: план тематик, заданный модератором в кабинете: справочник рубрик и назначение рубрики на каждый день Пн-Пт.
- Значения: JSON `{"version":1,"topics":[{"slug","label_ru","label_en","keywords"}],"schedule":{"0":"<slug>",...,"4":"<slug>"}}`; ключи `schedule` — индексы `date.weekday()`.
- Где хранится: таблица `runtime_settings` (`key`, `value`, `updated_at`, `updated_by`); переживает рестарт процесса.
- Где отдаётся/меняется: `GET|POST /api/moderation/topics` и `POST /api/moderation/topics/reset`; доступ — только авторизованный модератор.
- Отсутствие строки означает план из `.env` (`daily_topics`/`topic_keywords`), а не пустой план.
- Одна сохранённая редакция действует для всех последующих недель до следующего изменения: еженедельного переутверждения нет.
- Не путать с `metadata_json.topic`: там — *слепок* темы конкретного материала, здесь — *действующий план* будущих генераций.

### `topic` / `topic_label` / `topic_label_en`

- Что это: тема материала и её названия на момент генерации.
- Где хранится: строковые поля внутри `post_drafts.metadata_json`.
- `topic` — идентификатор рубрики (`slug`), под которым материал числится в архиве. Модератор задаёт его сам при создании рубрики (по умолчанию предлагается транслитерация русского названия); после сохранения рубрики он неизменяем.
- Названия записываются слепком, поэтому переименование рубрики в плане не переписывает уже созданный материал — этим и реализовано правило «изменение действует со следующей генерации».
- `weekly_digest` — зарезервированный идентификатор воскресного дайджеста; в план тематик он не входит и не может быть занят рубрикой модератора.

### `scheduled_publish_at` / `scheduled_publish_at_local`

- Что это: момент публикации, назначенный модератором вручную вместо общего `publish_time`.
- Где хранится: колонка `post_drafts.scheduled_publish_at` в naive UTC, как и все прочие timestamp-поля схемы. `NULL` означает публикацию по календарному правилу.
- Где отдаётся: `scheduled_publish_at` (UTC) и `scheduled_publish_at_local` (`YYYY-MM-DDTHH:MM` в поясе сервиса) вместе с полем `timezone` — в `GET /api/moderation/pending`, `GET /api/moderation/publications` и в ответах `POST /api/moderation/{draft_id}/schedule|unschedule`.
- Не путать со `scheduled_post_date`: то — календарный **день**, за который сделан пост и под которым он стоит в архиве; это — **момент выхода**. Ручное время не переносит публикацию на другую дату архива.
- По этому же календарному дню редакционный стол группирует и постранично загружает ленту: день материала — `COALESCE(published_posts.post_date, post_drafts.scheduled_post_date, локальная дата post_drafts.created_at)`. `scheduled_publish_at` в правило не входит, поэтому пятничный пост, выпущенный в понедельник, остаётся в группе пятницы.
- Где отдаётся: перечень дней с материалами — `GET /api/moderation/dates` (поля `date`, `total`, счётчики статусов, а также `timezone` и `today` в поясе сервиса); материалы одного дня — `GET /api/moderation/pending?date=YYYY-MM-DD` и `GET /api/moderation/publications?date=`.
- Не путать с `moderation_deadline_at`: тот относится к сроку решения модератора, а не к моменту публикации.
- Жизненный цикл: назначается только в статусе `approved`, расходуется публикацией и снимается при любом выходе из `approved`.

## Быстрые правила для команды

- Для контроля доступа используем подписанную expiring HttpOnly cookie без
  server-side session storage или `X-Moderator-Token`; в событии сохраняем
  `actor`.
- Для идемпотентности решений модерации используем `request_id`.
- Для жизненного цикла поста используем UUID-строку `draft_id` как основной ключ.
- Для API опубликованного поста используем integer `published_posts.id`; `public_url` пока является логическим значением.
- Для кнопки «Поделиться» используем клиентский URL `/?week={week_key}#post-{id}` (дайджест — `#digest`) на документе локали; не копируем `public_url`.
- Для weekly digest используем `week_key` как ISO-дату воскресенья.
- Для аудита генерации используем `prompt_logs_json` в metadata черновика.
- Для ручного времени публикации используем `scheduled_publish_at` в naive UTC, а модератору показываем и принимаем от него `scheduled_publish_at_local` в поясе сервиса.
- Для подписи публикации используем `generated_by`, собранный из metadata-полей `content_provider`/`image_provider`; выбор модератора храним отдельно в `runtime_settings`.

## Анти-паттерны (запрещено)

- Выполнять решение модерации без проверки роли и авторизации пользователя.
- Игнорировать `request_id` в модераторских POST-запросах.
- Считать логические `public_url` рабочими HTML-route.
- Копировать `public_url` в кнопку «Поделиться»: на статическом хостинге `/news/{id}` не открывает карточку.
- Интерпретировать `week_key` как номер ISO-недели.
- Трактовать `scheduled_publish_at_local` в часовом поясе браузера: значение относится к `TIMEZONE` сервиса.
- Смещать `post_date` публикации вслед за назначенным моментом.

## Связанные спецификации

- `openspec/specs/service-spec-v1.md`
- `openspec/specs/stage_1/service-architecture/service-architecture-stage1.md`
- `openspec/specs/stage_1/service-architecture/01-app-ai-news-web-service.md`
- `openspec/specs/stage_1/service-architecture/02-db-sqlite-local-file.md`
- `openspec/specs/stage_1/service-architecture/03-mod-moderator-user.md`
- `openspec/specs/stage_1/service-architecture/04-external-scenarios-and-api-contracts.md`
