# Design: owner-digest-v1

Решения — `docs/platform/adr/ADR-001-owner-is-account.md` (пункт 3 о `digest_id`).

## Входы по владельцу

`DigestDesk._digest_inputs_locked(owner, week_key, dates)`: для администратора — прежний запрос по
`published_posts … visibility='public'`; для остальных — `post_drafts WHERE owner_account_id = ?
AND scheduled_post_date IN (…) AND state = 'approved'`, одна строка на день — новейшая по
`created_at` (у одного дня может быть цепочка версий, одобрена ровно одна, но защитно берётся
новейшая). Тот же выбор — в `_apply_digest_review` для фактчека дайджеста.

## Ключ материала

`_store_digest_locked` пишет `owner_account_id` и `digest_id`, upsert —
`ON CONFLICT(owner_account_id, week_key)`. `IMAGE_OWNER_DIGEST`, `moderation_events.draft_id`
(`digest:<digest_id>`), `request_auto_adaptation(ENTITY_DIGEST, digest_id)` — везде `digest_id`.
Маршруты `/api/moderation/digests/{week_key}/*` принимают `week_key` (для человека) и находят
строку по паре `(scope.viewing, week_key)`; ответ несёт `digest_id`, который кабинет использует
как `entity_key` панели поверхностей.

## Что не пересобирается

`refresh_for_date(post_date)` вызывается из действий сайта (`publish/unpublish/hide/restore`) и
остаётся действием администратора над его дайджестом. Для модератора одобрение или возврат поста
дайджест не трогает — иначе каждое одобрение стоило бы платного вызова; воскресный тик и ручная
перегенерация покрывают потребность.

## Витрина

Публичные маршруты `/api/public/digest/*` и недельная страница читают только дайджест
администратора (`owner_account_id = admin AND visibility='public'`); самолечение I-2
(`owner-scoped-desk-v1`) снимает публичность с чужого дайджеста, если такой появился.
