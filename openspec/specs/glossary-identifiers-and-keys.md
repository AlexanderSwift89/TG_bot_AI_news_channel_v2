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

### `week_key`

- Что это: ключ записи недельного дайджеста в формате ISO-даты воскресенья `YYYY-MM-DD`.
- Где используется:
  - `weekly_summaries.week_key`;
  - `GET /api/public/digest/{week_key}`;
  - ключ актуальности дайджеста на публичной недельной странице (карточка с более поздней датой стоит выше).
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

## Быстрые правила для команды

- Для контроля доступа используем подписанную expiring HttpOnly cookie без
  server-side session storage или `X-Moderator-Token`; в событии сохраняем
  `actor`.
- Для идемпотентности решений модерации используем `request_id`.
- Для жизненного цикла поста используем UUID-строку `draft_id` как основной ключ.
- Для API опубликованного поста используем integer `published_posts.id`; `public_url` пока является логическим значением.
- Для weekly digest используем `week_key` как ISO-дату воскресенья.
- Для аудита генерации используем `prompt_logs_json` в metadata черновика.

## Анти-паттерны (запрещено)

- Выполнять решение модерации без проверки роли и авторизации пользователя.
- Игнорировать `request_id` в модераторских POST-запросах.
- Считать логические `public_url` рабочими HTML-route.
- Интерпретировать `week_key` как номер ISO-недели.

## Связанные спецификации

- `openspec/specs/service-spec-v1.md`
- `openspec/specs/stage_1/service-architecture/service-architecture-stage1.md`
- `openspec/specs/stage_1/service-architecture/01-app-ai-news-web-service.md`
- `openspec/specs/stage_1/service-architecture/02-db-sqlite-local-file.md`
- `openspec/specs/stage_1/service-architecture/03-mod-moderator-user.md`
- `openspec/specs/stage_1/service-architecture/04-external-scenarios-and-api-contracts.md`
