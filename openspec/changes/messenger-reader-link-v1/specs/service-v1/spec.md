# service-v1 Specification Delta: messenger-reader-link-v1

## Статус и границы

Требования проверяются `tests/test_surface_publications.py`,
`tests/test_surface_config.py`, `tests/test_messenger_render.py`.
Совместимость с Дзеном — `tests/test_dzen_feed.py`.

Change не отменяет `publication-surfaces-v1`, `messenger-post-format-v1` и
`messenger-adaptation-editorial-v1`, кроме адреса `public_url` у Telegram/MAX.

## ADDED Requirements

### Requirement: Ссылка мессенджера на архивную карточку
Система SHALL формировать `SurfacePayload.public_url` для Telegram и MAX как
адрес публичного недельного архива: `/?week={week_key}#post-{id}` для daily-поста
и `/?week={week_key}#digest` для дайджеста. Origin SHALL быть `FRONTEND_BASE_URL`,
при его отсутствии — `PUBLIC_SITE_BASE_URL` / `PUBLIC_API_BASE_URL`. Текст
«Читать на {host}» SHALL использовать host этого origin. Slug
`/news/{date}-{draft_id[:8]}` и путь `/digest/{week_key}` в ссылку мессенджера
SHALL NOT подставляться.

#### Scenario: Daily-пост в Telegram и MAX
- **WHEN** материал опубликован на сайте и `build_payload` вызывается для
  поверхности `telegram` или `max` с `entity_kind=post`
- **THEN** `public_url` равен `{origin}/?week={sunday}#post-{published_posts.id}`
- **AND** `public_url` не содержит `/news/` и не содержит префикс `draft_id`

#### Scenario: Дайджест в мессенджере
- **WHEN** `build_payload` вызывается для `telegram` или `max` с
  `entity_kind=digest`
- **THEN** `public_url` равен `{origin}/?week={week_key}#digest`

#### Scenario: Origin сайта при Дзене на API
- **WHEN** `FRONTEND_BASE_URL` задан, а `PUBLIC_SITE_BASE_URL` пуст
- **THEN** ссылка мессенджера использует origin фронтенда
- **AND** `public_post_url` Дзена остаётся на origin API `/news/{slug}`

## MODIFIED Requirements

### Requirement: Дайджест в мессенджерах (из messenger-post-format-v1 /
messenger-adaptation-editorial-v1)
`public_url` дайджеста для Telegram и MAX указывает на
`/?week={week_key}#digest`, а не на `/digest/{week_key}`.
