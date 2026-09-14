# Change Proposal: messenger-reader-link-v1

## Почему

Ссылка «Читать на ainewsdesk.ru» в постах Telegram и MAX собиралась из
`public_post_url` / `public_digest_url` — тех же адресов, что нужны Дзену:
`/news/{date}-{draft_id[:8]}` и `/digest/{week_key}`. На статическом сайте
`ainewsdesk.ru` этих путей нет: рабочий UI — `/?week={week_key}#post-{id}`
(дайджест — `#digest`). Буквенно-цифровой префикс `draft_id` в slug выглядел
как поломка ссылки и открывал 404 вместо карточки с источниками.

## Что меняется

- Для Telegram и MAX `SurfacePayload.public_url` — адрес архивной карточки на
  origin `FRONTEND_BASE_URL` (иначе `PUBLIC_SITE_BASE_URL` / API).
- Host в тексте «Читать на {host}» берётся с того же origin, даже если Дзен
  подтверждён на `api.ainewsdesk.ru`.
- Дзен по-прежнему адресует серверные страницы `/news/{slug}`: одному материалу
  нужен стабильный resolvable URL.

Модерационный gate, расписание и RU/EN-квота не затрагиваются.

## Возможности

- `service-v1`: ссылка мессенджера совпадает с кнопкой «Поделиться».

## Вне scope

- Менять slug Дзена или `GET /news/{slug}`.
- Английская локаль `/en/` в канале (посты мессенджера на русском).
