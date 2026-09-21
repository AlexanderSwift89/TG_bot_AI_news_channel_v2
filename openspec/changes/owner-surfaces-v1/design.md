# Design: owner-surfaces-v1

Решения — `docs/platform/adr/ADR-001-owner-is-account.md`. Правило проекта: любая правка
`app/surface_service.py` и `app/surfaces/*` — только после теста-ожидания (сообщение в канал не
откатывается). Пакет ожиданий T-S1…T-S7 (`tests/test_owner_surfaces.py`, `xfail(strict=True)`)
пишется до кода и снимает `xfail` по мере реализации.

## Инвариант I-3 в двух местах

`surface.owner_account_id == material.owner_account_id` проверяется при постановке
(`ValueError("surface not found")` → 404 на маршруте — существование чужой поверхности не
раскрывается) и в `_prepare_dispatch` под `db.lock` (`SurfaceError`, не retryable, издатель не
вызывается). Второе место защищает от строки, попавшей в базу иным путём.

## Область видимости

`list_accounts(owner)`, `adaptation_targets(owner)`, `describe_all` по владельцу материала;
`_version_holder` — среди поверхностей владельца (Telegram администратора не «держит версию» MAX
модератора). `AdaptationJob.owner_account_id` — чтобы воркер адаптации вошёл в контекст владельца
(`owner-editorial-settings-v1`) и записал расход на него.

## Техническая страница

`publication_by_slug(slug)`: 1) прежний поиск публичного поста сайта; 2) `post_drafts d WHERE
owner_account_id != :admin AND draft_id LIKE :prefix AND state IN ('approved','published') AND
EXISTS(SELECT 1 FROM surface_publications sp WHERE sp.entity_kind='post' AND sp.entity_key=d.draft_id
AND sp.state IN ('claimed','published'))`. Страница рендерится из строки черновика
(`post_date = scheduled_post_date`, обложка из `image_url`, подпись «ИИ: …» из метаданных),
`<link rel="canonical">` = `public_post_url`. `X-Robots-Tag`: `all` при живой публикации в Дзен,
иначе `noindex`. `GET /digest/{key}`: администратор — `visibility='public'`; иной владелец — по
живой публикации на поверхность.

## Подпись ссылки

`SurfacePayload.link_label: str = ""` (волна 1, тесты рендера вперёд: пустая подпись → прежний
текст). В `build_payload` для `MESSENGER_KINDS` и владельца не-администратора: `public_url =
public_post_url(...)`, `link_label = "Читать полностью"`; для администратора — `reader_*` и
прежняя подпись «Читать на {site_host}».
