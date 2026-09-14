# Design: messenger-reader-link-v1

## Принцип

Дзен и мессенджер читают материал по-разному. Дзену нужна отдельная HTML-страница
на подтверждённом домене (`GET /news/{slug}`). Читатель Telegram/MAX приходит на
SPA `ainewsdesk.ru`, у которой нет такого маршрута. Один `public_url` на все
поверхности это смешивал.

## Решение

`build_payload` смотрит на `kind`. Для `telegram` и `max` вызывает
`reader_post_url` / `reader_digest_url` (`app/surface_service.py`): origin —
`FRONTEND_BASE_URL` либо `public_base_url`; путь — `/?week={sunday}#post-{id}`
или `#digest`. `week_key` считается из `published_posts.post_date` (иначе
`scheduled_post_date`); `id` — integer `published_posts.id`. Пока сайтной
публикации нет, якорь не ставится: остаётся неделя, без префикса `draft_id`.

Для Дзена `public_post_url` / `publication_slug` не меняются.

## Безопасность

- Origin только из настроек, не из пользовательского ввода.
- `week_key` — ISO-дата из `week_key_for_date`; якорь — `post-{int(id)}` или
  литерал `digest`. UUID черновика в URL мессенджера не попадает.
- `href` по-прежнему проходит через `html.escape`.

## Альтернативы

Подставлять homepage `https://ainewsdesk.ru/` без якоря — читатель не попадает
на материал. Проксировать `/news/` с REG.RU на API — хрупко и не убирает
непонятный суффикс в ссылке канала.
