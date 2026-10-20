# Manual Scenarios Checklist

Наборы с собственным статусом:

- **Приёмка Stage 1.1** — обязательный набор M-01…M-10 (ниже, по-русски). Статус: **не начата**.
  Это единственный критерий ручной приёмки Stage 1.1 (DoD-1.1 п. 3, `openspec/config.yaml`).
- **Приёмка этапа «Платформа»** — набор M-P01…M-P07 (ниже). Статус: **не начата**. Проверяется на
  пилоте одного модератора; продовый MAX-канал администратора в этих сценариях не участвует.
  Как их исполнить по шагам и чем закрыть переход — `docs/platform/01-acceptance.md`.
- **Приёмка предпродажи** — набор M-L01…M-L08 (в конце файла). Статус: **не начата**. Исполняется
  на релизах R2 и R3 change `presale-landing-leads-v1`; порядок — `deployment-guide.ru.md` §7.1.
- **Приёмка восстановления и правила пароля** — набор M-A01…M-A05 (в конце файла). Статус: **не
  начата**. Changes `moderator-password-recovery-v1` и `moderator-password-policy-v1` (OR-8, OR-9):
  стенд, затем прод после R1 и включения флага (`deployment-guide.ru.md` §13).
- **Приёмка витрины канала** — набор M-S01…M-S07 (в конце файла). Статус: **не начата**. Changes
  `channel-showcase-v1` (OR-7; M-S01…M-S05) и `channel-showcase-weeks-v1` (OR-12; M-S06, M-S07):
  стенд с `LocalPublisher`, затем прод после выкладки витрины (витрина и ссылки в постах — один
  релиз); на проде — только канал пилота и только чтение.
- **Приёмка этапа 2 Discovery v2** — набор M-D2-01…M-D2-15 (в конце файла). Статус: **не начата**.
  Поиск новостей по описанию темы: стенд, затем прод в тени после включения по `deployment-guide.ru.md`
  §13.1 и в `live` с волны 4; запрещённое — только синтетикой на стенде, в продовый канал MAX ради
  проверки ничего не отправляется. Сценарии M-D2-04 и M-D2-10 — вход шлюза G-S3, M-D2-05, M-D2-06 и
  M-D2-09 — шлюза G-S4 (`docs/discovery/stage2/plan.md` §3).
- **Приёмка Stage 1** — 33 сценария ниже (по-английски, как написаны). Статус: pending manual
  execution; исполняется в Stage 1.2 (решение владельца, `openspec/specs/product-decisions.md`).

Владелец чек-листа — владелец проекта. Сценарий считается пройденным только со строкой в таблице
результатов и сохранённым доказательством; за два ревью ни один сценарий отмечен не был, потому что
у файла не было ни владельца, ни среды, ни колонки результата.

## Приёмка Stage 1.1 — обязательный набор

Полные шаги, ожидания «до правки / после правки» и список доказательств — в
`docs/review/findings/stage1.1/09-qa.md`, таблица M-01…M-10. Здесь — реестр и результат.

| # | Сценарий | Среда | Время | Закрывает |
|---|---|---|---|---|
| M-01 | Приёмка MAX: связь → публикация одобренного поста → сообщение в канале → отзыв в окне 24 ч | прод (MAX) | 40 мин | DoD-1.1 п. 2, артефакт первой публикации |
| M-02 | Повторная публикация заменяет сообщение; отзыв после окна отвечает «срок истёк» | стенд + прод через сутки | 30 мин | `08-max-surface-manual.ru.md` §9 |
| M-03 | Черновик без одобрения → MAX: кнопки нет, API отвечает 409 (после `surface-moderation-gate-v1`) | стенд | 15 мин | N-01 |
| M-04 | Клик во время отправки и «Запланировать везде» дважды: одна отправка, второй клик 409 | стенд | 20 мин | N-02 |
| M-05 | Правка сайтового текста после автоадаптации: бейдж «версия устарела», «Адаптировать» снимает | стенд или прод | 25 мин | N-14 |
| M-06 | Возврат дайджеста на модерацию снимает запланированную публикацию; dispatch не отправляет | стенд (только) | 30 мин | N-01 |
| M-07 | Леджер: одна генерация → ожидаемые строки, окно пика, разрез admin/moderator, 403 токену | прод (≈ 5 ₽) | 45 мин | T13, DoD-1.1 п. 3–4 |
| M-08 | Леджер: недоступный прайс-лист → «проверка не удалась», планировщик жив; ручной тариф задним числом | стенд | 30 мин | §4.5 |
| M-09 | Приёмка кабинета прода по `05-acceptance-ui.ru.md`: 2FA, семь вкладок, пресеты, галерея, `/readyz`, `user_version` | прод, чтение | 60 мин | R-11, DoD-1.1 п. 3 |
| M-10 | Приёмочная часть учения по восстановлению: учётные данные MAX читаются на копии с `SURFACE_SECRET_KEY` | стенд из бэкапа | 20 мин | DoD-1.1 п. 8 |

Порядок: M-03 → M-04 → M-05 → M-06 на стенде (после правок волны 2 — приёмка «после правки»),
затем M-01 → M-02 → M-07 → M-09 в проде, M-08 на стенде, M-10 после учения по восстановлению.

### Результаты

| # | Дата | Кто | Среда | Результат | Доказательство (путь / ссылка) |
|---|---|---|---|---|---|
| M-01 | | | | | |
| M-02 | | | | | |
| M-03 | | | | | |
| M-04 | | | | | |
| M-05 | | | | | |
| M-06 | | | | | |
| M-07 | | | | | |
| M-08 | | | | | |
| M-09 | | | | | |
| M-10 | | | | | |

## Приёмка этапа «Платформа» — набор M-P01…M-P07

Проверяется то, чего не видит ни один автоматический тест: что два человека за двумя браузерами
видят разное, что чужой материал не появляется там, где его быть не должно, и что сообщение уходит
в тот канал, в который должно. Порядок — сверху вниз; M-P07 сопровождает каждый из остальных.

| # | Сценарий | Среда | Время | Закрывает |
|---|---|---|---|---|
| M-P01 | Модератор от заявки до первого поста: регистрация → заявка → «Выдать права модератора» (одна кнопка в строке гостя; в строке модератора после этого — «Снять права модератора») → свой канал MAX → «Автовыпуск по расписанию» → одобренный день уходит в его канал | стенд, затем прод с каналом пилота | 60 мин | решения 6–8, `owner-surfaces-v1`, `admin-rights-owner-overview-v1` |
| M-P02 | Изоляция в двух браузерах: администратор и модератор одновременно; стол, дайджест, «Тематики», «Расходы» и «Контроль выпуска» у каждого свои; чужой `draft_id` в адресе → 404; при «Все владельцы (обзор)» нет тоста и нет запросов карточек одного владельца, действия выключены с подсказкой | стенд | 40 мин | I-1, матрица `tests/test_owner_isolation.py`, `admin-rights-owner-overview-v1` |
| M-P03 | Витрина: у модератора нет кнопок публикации на сайт; администратор с `?owner=` получает `site_not_allowed`; `ainewsdesk.ru` не изменился | стенд + чтение прода | 25 мин | I-2, решение 7 |
| M-P04 | Бюджет: лимит 300 ₽ модератору, расход до исчерпания → генерация отклонена с сообщением, остаток и «не переведено в рубли» видны в карточке | стенд | 35 мин | `owner-budget-v1` |
| M-P05 | Воскресный дайджест модератора: из его одобренных постов недели, ключ `digest_id` с суффиксом, публикация на сайт недоступна | стенд | 30 мин | `owner-digest-v1` |
| M-P06 | Перенос прода на стенде по §6 плана: миграции v3 и v4 на копии прод-базы, счётчики «до/после», кабинет и лента живы | стенд из бэкапа | 60 мин | G-2, G-2a |
| M-P07 | **Продовый MAX-канал администратора не получил ни одного сообщения** за время всех проверок выше | прод, чтение | 10 мин | I-3, «Что необратимо» |

### Результаты

| # | Дата | Кто | Среда | Результат | Доказательство (путь / ссылка) |
|---|---|---|---|---|---|
| M-P01 | | | | | |
| M-P02 | | | | | |
| M-P03 | | | | | |
| M-P04 | | | | | |
| M-P05 | | | | | |
| M-P06 | | | | | |
| M-P07 | | | | | |

## Приёмка Stage 1 (Stage 1.2)

Status: pending manual execution.

Do not mark an item complete without saving the listed evidence. Commands assume the service is running on `127.0.0.1:8000`, `.env` contains `MODERATOR_TOKEN=change-me-token`, and a bash-compatible shell is opened at repository root. Note: since `surface-moderation-gate-v1` the six surface write routes require a signed-in moderator session; the token still reads.

## Common setup

```bash
export BASE_URL=http://127.0.0.1:8000
export MODERATOR_TOKEN=change-me-token
curl -i "$BASE_URL/api/public/posts/latest"
pytest -q tests/test_calendar_logic.py tests/test_dedup.py tests/test_state_machine.py tests/test_integration_pipeline.py tests/test_scheduler_tick.py tests/test_manual_draft_generation.py tests/test_scheduled_publication.py tests/test_moderation_api_auth.py tests/test_moderation_idempotency.py tests/test_edge_cases.py tests/test_local_demo_content.py tests/test_publication_archive.py
```

The pytest command is a focused automated baseline (including offline demo / RSS parsing coverage), not evidence that the manual scenarios below passed.

## Scenarios

- [ ] `approved` through the scheduler at/after `publish_time`
  1. Keep `SCHEDULER_ENABLED=false` for deterministic manual ticks. Set `PUBLISH_TIME` to a time no later than the current time in `TIMEZONE`, then restart the service.
  2. Trigger a tick and capture its draft:
     ```bash
     TICK_JSON=$(curl -sS -X POST "$BASE_URL/ops/scheduler/tick" -H "X-Moderator-Token: $MODERATOR_TOKEN")
     printf '%s\n' "$TICK_JSON"
     DRAFT_ID=$(python -c "import json,sys; print(json.load(sys.stdin)['draft_id'])" <<<"$TICK_JSON")
     ```
  3. Approve, trigger the next tick, and verify the published post:
     ```bash
     curl -sS -X POST "$BASE_URL/api/moderation/$DRAFT_ID/approve" -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json" -d '{"request_id":"manual-approved-1"}'
     curl -sS -X POST "$BASE_URL/ops/scheduler/tick" -H "X-Moderator-Token: $MODERATOR_TOKEN"
     curl -sS "$BASE_URL/api/public/posts/latest"
     ```
  4. Expect the second tick action `daily_published`. If the first action is `waiting_draft_window`, the draft window (`PUBLISH_TIME` minus `DRAFT_LEAD_TIME_HOURS`) has not opened; if it is `daily_draft_prepared`, the draft exists but `PUBLISH_TIME` has not arrived. In both cases the precondition was not met; do not mark complete.

- [ ] `rejected`
  1. Create and reject a fresh draft:
     ```bash
     INGEST_JSON=$(curl -sS -X POST "$BASE_URL/ops/ingest" -H "X-Moderator-Token: $MODERATOR_TOKEN")
     DRAFT_ID=$(python -c "import json,sys; print(json.load(sys.stdin)['draft_id'])" <<<"$INGEST_JSON")
     curl -sS -X POST "$BASE_URL/api/moderation/$DRAFT_ID/reject" -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json" -d '{"request_id":"manual-rejected-1","comment_text":"manual scenario"}'
     curl -sS "$BASE_URL/moderation/drafts?state=rejected" -H "X-Moderator-Token: $MODERATOR_TOKEN"
     curl -sS "$BASE_URL/api/moderation/$DRAFT_ID/events" -H "X-Moderator-Token: $MODERATOR_TOKEN"
     ```
  2. Verify state `rejected`, a `reject` event, and enabled `reopen`.

- [ ] `expired_sla`
  1. Create a fresh draft, set its deadline in the past, and run a tick:
     ```bash
     INGEST_JSON=$(curl -sS -X POST "$BASE_URL/ops/ingest" -H "X-Moderator-Token: $MODERATOR_TOKEN")
     DRAFT_ID=$(python -c "import json,sys; print(json.load(sys.stdin)['draft_id'])" <<<"$INGEST_JSON")
     python -c "import sqlite3,sys; c=sqlite3.connect('data/service.sqlite3'); c.execute(\"update post_drafts set moderation_deadline_at='2000-01-01T00:00:00' where draft_id=?\",(sys.argv[1],)); c.commit(); c.close()" "$DRAFT_ID"
     curl -sS -X POST "$BASE_URL/ops/scheduler/tick" -H "X-Moderator-Token: $MODERATOR_TOKEN"
     python -c "import sqlite3,sys; c=sqlite3.connect('data/service.sqlite3'); print(c.execute('select state,skip_reason from post_drafts where draft_id=?',(sys.argv[1],)).fetchone()); c.close()" "$DRAFT_ID"
     ```
  2. Verify `expired_sla`, no automatic publication, and successful manual reopen/approve/regenerate.

- [ ] `image_fail`
  1. Run ingest/regenerate with a test double that returns `None` from the image provider.
  2. Verify the operation fails with `image generation failed: draft requires cover image`.
  3. Verify no incomplete child draft is saved and the parent keeps its previous state.
  4. For a legacy approved row with `image_url=NULL`, restore the provider and call publish. Verify a single synchronous `POST` to `YANDEX_ART_IMAGES_URL` returns the cover in the same response, a row appears in `post_images` with `media_type='image/jpeg'`, `image_url` is persisted as `/api/images/<id>`, the public payload carries that URL made absolute, and publication succeeds. On provider failure verify `metadata_json.image_generation_error` is visible in UI.

- [ ] unlimited and atomic `regenerate`
  1. Create a draft, save its fields, call regenerate, and compare the child:
     ```bash
     INGEST_JSON=$(curl -sS -X POST "$BASE_URL/ops/ingest" -H "X-Moderator-Token: $MODERATOR_TOKEN")
     DRAFT_ID=$(python -c "import json,sys; print(json.load(sys.stdin)['draft_id'])" <<<"$INGEST_JSON")
     python -c "import sqlite3,sys; c=sqlite3.connect('data/service.sqlite3'); print(dict(zip(('body_ru','image_url','source_links_json','moderation_deadline_at'),c.execute('select body_ru,image_url,source_links_json,moderation_deadline_at from post_drafts where draft_id=?',(sys.argv[1],)).fetchone()))); c.close()" "$DRAFT_ID"
     REGEN_JSON=$(curl -sS -X POST "$BASE_URL/api/moderation/$DRAFT_ID/regenerate" -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json" -d '{"request_id":"manual-regenerate-1"}')
     printf '%s\n' "$REGEN_JSON"
     CHILD_ID=$(python -c "import json,sys; print(json.load(sys.stdin)['effective_draft_id'])" <<<"$REGEN_JSON")
     python -c "import sqlite3,sys; c=sqlite3.connect('data/service.sqlite3'); print(c.execute('select parent_draft_id,body_ru,image_url,source_links_json,moderation_deadline_at from post_drafts where draft_id=?',(sys.argv[1],)).fetchone()); c.close()" "$CHILD_ID"
     ```
  2. Verify the child is `awaiting_moderation`, has a new body within the parent's length range (900–1400 by default) and a non-empty image, while the parent becomes `superseded`.
  3. Simulate image-provider failure and verify the parent keeps its previous working state.
  4. Repeat regeneration more than `MAX_REGENERATE_ATTEMPTS`; no attempt limit should block the moderator.

- [ ] repeatable `Generate today's draft`
  1. On a weekday, create the daily draft on demand and repeat the same call:
     ```bash
     FIRST=$(curl -sS -X POST "$BASE_URL/api/moderation/generate" -H "X-Moderator-Token: $MODERATOR_TOKEN")
     printf '%s\n' "$FIRST"
     SECOND=$(curl -sS -X POST "$BASE_URL/api/moderation/generate" -H "X-Moderator-Token: $MODERATOR_TOKEN")
     printf '%s\n' "$SECOND"
     ```
  2. Verify both calls return `200`; the second carries `previous_draft_id` equal to the first `draft_id` and a message about the superseded version. No `409` may appear.
  3. Verify in `post_drafts` that the second row has `parent_draft_id` of the first, `regenerate_attempts=1`, and that the first row is `superseded` while remaining in `/api/moderation/pending` with `reopen` available.
  4. Simulate an image-provider failure on the third call and verify the second draft stays current (`awaiting_moderation`) with the queue unchanged.
  5. On a Saturday-dated run verify `409 daily post is not scheduled`.

- [ ] moderator-chosen publication time
  1. Keep `SCHEDULER_ENABLED=false` so every tick is explicit. Create and approve a draft:
     ```bash
     GEN_JSON=$(curl -sS -X POST "$BASE_URL/api/moderation/generate" -H "X-Moderator-Token: $MODERATOR_TOKEN")
     DRAFT_ID=$(python -c "import json,sys; print(json.load(sys.stdin)['draft_id'])" <<<"$GEN_JSON")
     curl -sS -X POST "$BASE_URL/api/moderation/$DRAFT_ID/approve" -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json" -d '{"request_id":"manual-schedule-approve-1"}'
     ```
  2. Schedule the publication a few minutes ahead, in `TIMEZONE` local time:
     ```bash
     PUBLISH_AT=$(python -c "import datetime,zoneinfo; print((datetime.datetime.now(zoneinfo.ZoneInfo('Europe/Moscow'))+datetime.timedelta(minutes=3)).strftime('%Y-%m-%dT%H:%M'))")
     curl -sS -X POST "$BASE_URL/api/moderation/$DRAFT_ID/schedule" -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json" -d "{\"publish_at\":\"$PUBLISH_AT\",\"request_id\":\"manual-schedule-1\"}"
     ```
  3. Verify `200`, `scheduled_publish_at_local` equal to `$PUBLISH_AT`, and `timezone` equal to the service `TIMEZONE`.
  4. Trigger a tick **before** the moment and verify `waiting_manual_publish_time` and that `/api/public/posts/latest` still does not show the post — even with `SCHEDULER_AUTO_PUBLISH_APPROVED=true` and the current time past `PUBLISH_TIME`:
     ```bash
     curl -sS -X POST "$BASE_URL/ops/scheduler/tick" -H "X-Moderator-Token: $MODERATOR_TOKEN"
     ```
  5. Wait for the moment, trigger another tick, and verify the response carries `scheduled_published` with `$DRAFT_ID`, the post is public, and `scheduled_publish_at` is now empty.
  6. Repeat steps 1-2 for a second draft, then cancel the plan and verify the post returns to the calendar rule:
     ```bash
     curl -sS -X POST "$BASE_URL/api/moderation/$DRAFT_ID/unschedule" -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json" -d '{"request_id":"manual-unschedule-1"}'
     ```
  7. Verify rejections: a moment in the past and an unparsable value give `422`; scheduling a draft that is not `approved` gives `409`; `/unschedule` without a plan gives `409`.
  8. Verify in the console that **Editorial desk -> Время публикации** shows the timezone in the field label, that the queue item meta carries `план: <moment>`, that **Контроль выпуска** shows the moment in the `publish` stage, and that `GET /api/moderation/$DRAFT_ID/events` lists `schedule` and `unschedule`.

- [ ] cover-only regeneration against the live image provider
  1. With Alice AI ART configured, pick a draft and record its current fields:
     ```bash
     python -c "import sqlite3,sys; c=sqlite3.connect('data/service.sqlite3'); print(c.execute('select body_ru,image_url,source_links_json from post_drafts where draft_id=?',(sys.argv[1],)).fetchone()); c.close()" "$DRAFT_ID"
     curl -sS -X POST "$BASE_URL/api/moderation/$DRAFT_ID/regenerate-image" -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json" -d '{"request_id":"manual-cover-1"}'
     ```
  2. Verify `200`, a visibly different cover in the UI, and that `body_ru`, `source_links_json`, `draft_id`, and `state` are unchanged.
  3. Verify the new image prompt appears in **Generation prompts** for the same draft.
  4. Repeat the call with the same `request_id` and verify the cover is not regenerated again.
  5. Simulate a provider failure and verify `400` with the provider reason, the previous cover still in place, and `metadata_json.image_generation_error` visible in the UI.
  6. For an already published draft, verify the public post shows the new cover without re-approval.
  7. Verify the new cover is bound to this draft in `post_image_links` together with the prompt it came from, and that the cover it replaced is still in that history.

- [ ] manual Saturday post
  1. On a Saturday, press **Generate today's draft**, confirm the off-schedule prompt, or call the API directly:
     ```bash
     curl -sS -X POST "$BASE_URL/api/moderation/generate" -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json" -d '{"allow_skipped_day": true}'
     ```
  2. Verify `200` with `manual_day_post=true` and the Saturday `post_date`; the draft detail shows `manual off-schedule post`.
  3. Run a scheduler tick before approval and verify `skip_day`; approve the draft and verify a tick before `PUBLISH_TIME` returns `waiting_publish_time` with the draft id, and a tick at/after `PUBLISH_TIME` returns `daily_published` and puts the post on the public weekly page for that week.
  4. Alternatively, publish through `POST /api/moderation/{draft_id}/publish` right away; a later tick then reports `already_published`.
  5. Rebuild that week's digest and verify the Saturday post is included.
  6. On a Sunday verify the same flag still returns `409 daily post is not scheduled`.

- [ ] the approved version is published even when it is not the newest one
  1. On a weekday before `PUBLISH_TIME`, press **Generate today's draft** twice; the first version is `superseded`.
  2. Open the first version, press **Reopen**, then **Approve**; the second stays `awaiting_moderation`.
  3. Run a tick at/after `PUBLISH_TIME` and verify `daily_published` names the first version and the public page shows it; the second version is untouched.
  4. Reopen the day on the desk and verify it opens on the published version, not on the newest one.

- [ ] digest build survives an image-provider failure
  1. On a Sunday with public posts, make the image provider fail (an invalid `YANDEX_ART_API_KEY` is enough) and run the tick.
  2. Verify `digest_built`, the digest text is stored, its cover is the cover of the newest post of the week, `metadata_json` carries `image_fallback=inherited_post_cover` and the provider reason, and the **Weekly digest** tab says the cover is borrowed.
  3. Restore the key, press **Regenerate cover** and verify the digest gets a cover of its own and the notice disappears.

- [ ] automatic adaptation for the surfaces
  1. With at least one enabled Telegram or Dzen surface, press **Generate today's draft** (or **Regenerate**, or rebuild a digest).
  2. Verify the surfaces panel shows a progress bar (`n of m`, the surface being adapted) that polls on its own and turns into a completion line; every surface with a version of its own then shows `own version (telegram|dzen)` without any button pressed. MAX next to Telegram follows the Telegram version.
  3. Press **Adapt** on one row and verify an indeterminate bar while the call runs, then a completion line; do the same from the version dialog.
  4. Make the model fail for one surface and verify the row shows the failure and the other surfaces still get their versions.

- [ ] preset switching
  1. On the desk, choose another preset in **Пресет настроек**; verify nothing is switched yet, the line under the list still names the active preset and says the choice is pending, and **Применить пресет** becomes enabled.
  2. Press it, cancel the confirmation and verify the list returns to the active preset; press it again and confirm: verify the toast, the line names the new preset with its network and model, **Текст поста (LLM)** shows the model id (`DeepSeek · deepseek-v4-pro`), and the choice survives a page reload.
  3. Do the same from **Тонкие настройки -> Сделать активным** and verify the confirmation appears there too.

- [ ] Sunday digest regeneration against live providers
  1. List the weeks and rebuild one that has public posts:
     ```bash
     curl -sS "$BASE_URL/api/moderation/digests" -H "X-Moderator-Token: $MODERATOR_TOKEN"
     curl -sS -X POST "$BASE_URL/api/moderation/digests/$WEEK_KEY/regenerate" -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json" -d '{"request_id":"manual-digest-1"}'
     ```
  2. Verify the digest text is a coherent review of that week's posts (not a concatenation) when DeepSeek/GigaChat is configured, a cover is present, and the result is `awaiting_moderation/unpublished`.
  3. Exercise the same lifecycle as a daily post: Reject → Reopen → Approve → Publish. Verify `allowed_actions` and disabled UI buttons after every transition.
  4. Verify the public routes return `404` before Publish and show the digest above that week's daily posts only after Publish.
  5. Exercise Hide from site → Restore → Unpublish; verify public routes return `404` while hidden/unpublished and the digest returns to `awaiting_moderation` after Unpublish.
  6. Call `/regenerate` and verify text/cover are rebuilt and state returns to `awaiting_moderation/unpublished`; call `/regenerate-image` and verify only the cover changes without a state transition.
  7. Repeat one action with the same `request_id` and verify no duplicate transition/event. Verify all successful actions in `moderation_events` under `draft_id=digest:<week_key>`.
  8. Hide one weekday post and verify the stored digest is rebuilt without it, keeps the same cover, and returns to `awaiting_moderation/unpublished`.
  9. Verify `422` for a non-Sunday `week_key`, `409` for an unavailable action or a week without public posts, and `404` for a missing digest.

- [ ] public post/digest and pipeline routes
  ```bash
  curl -i "$BASE_URL/api/public/weeks/current"
  curl -i "$BASE_URL/api/public/weeks/2026-08-16"
  curl -i "$BASE_URL/api/public/posts/latest"
  curl -i "$BASE_URL/api/public/posts/1"
  curl -i "$BASE_URL/api/public/digest/latest"
  curl -i "$BASE_URL/api/public/digest/2026-08-16"
  curl -i "$BASE_URL/api/pipeline/status/latest" -H "X-Moderator-Token: $MODERATOR_TOKEN"
  curl -i "$BASE_URL/api/pipeline/status/manual-run-id" -H "X-Moderator-Token: $MODERATOR_TOKEN"
  ```
  A `404` for an absent numeric post ID or digest key is valid. Verify the pipeline response echoes `manual-run-id`; remember that Stage 1 still reports the newest draft rather than a persisted run with that ID.

- [ ] soft unpublish / hide / restore
  1. Publish a draft and retain its numeric post ID.
  2. Call `/unpublish`; verify the row remains in `published_posts` with `visibility=unpublished`, while the public ID route returns `404`.
  3. Publish it again, call `/hide`, and verify both the weekly page and direct ID route no longer expose it.
  4. Call `/restore`; verify it returns to the weekly page and any other public post for that date becomes `unpublished`.

- [ ] article review, source footer, and LLM image-prompt chain
  1. Publish a post produced from at least two source articles.
  2. Verify `body_ru` is a coherent review of source facts and trends within the length range in force (900–1400 by default; set another under Release control → «Объём статьи» and verify the next draft follows it, while «Сгенерировать сейчас» with the «Объём статьи» fields changed shapes that one draft only, unless «Запомнить» is ticked).
  3. Verify every source is `{title, url}`, the list has no duplicate URLs or titles, and each item is rendered as a numbered article-title hyperlink under `Статьи-источники`. If there are more than three sources, only the first three are visible until the «Ещё N источников» control is expanded; the API payload still contains the full list.
  4. Verify neither API payload nor rendered text contains model Markdown markers such as `**text**`, `__text__`, headings prefixed with `#`, or backticks; paragraphs and short subheadings remain readable.
  5. Capture provider requests or test doubles proving two separate text-LLM calls: source articles → `body_ru`, then `body_ru` + dedicated image system prompt → `image_prompt`.
  6. Verify the exact result of the second call is supplied to Alice AI ART.

  The offline local image provider does not prove steps 4–5. Run this scenario with `CONTENT_PROVIDER=deepseek|gigachat` and `IMAGE_PROVIDER=yandexart`, and capture/test-double both text calls plus the exact prompt supplied to Alice AI ART.

- [ ] provider selection in the moderator console and the publication credit
  1. Sign in, open **Release control**, and read the current selection:
     ```bash
     curl -sS "$BASE_URL/api/moderation/providers" -H "X-Moderator-Token: $MODERATOR_TOKEN"
     ```
  2. With real keys in `.env`, select `DeepSeek` (or `GigaChat`) and `Alice AI ART`, save, and verify the toast plus the persisted value:
     ```bash
     curl -sS -X POST "$BASE_URL/api/moderation/providers" -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json" -d '{"content_provider":"deepseek","image_provider":"yandexart"}'
     ```
  3. Verify a provider without a configured key is shown as `— ключ не настроен`, cannot be picked in the UI, and returns `409` when posted directly.
  4. Generate a draft, approve, and publish it. Verify the public card subtitle names no network and the card ends with the AI disclosure line after its sources (`ai-content-disclosure-v1`); `GET /api/public/posts/latest` still carries `generated_by` = `DeepSeek/Alice AI ART`, and `ai_disclosure` = `text_and_cover`.
  5. Rebuild the Sunday digest and verify the same on its card and in `GET /api/public/digest/latest`; the console's draft and digest meta lines still name the networks.
  6. Restart the service and verify the selection survived (`GET /api/moderation/providers`).
  7. Negative check: select DeepSeek whose key is present but invalid, generate a draft, and verify the recorded credit is `Local` — the credit must name the network that actually produced the text, not the requested one. Repeat with GigaChat: the author may still fall back to local, but with `TRANSLATION_REQUIRED=true` the run must fail; `last_error` must name the OAuth/transport failure (`URLError`, `HTTP 401`, `gigachat oauth returned no access_token`), not `gigachat returned no translation`. A Python CA store without Минцифры НУЦ must still complete a valid GigaChat run (OAuth + chat retry without verifying the chain, as `scripts/check_sources.py`).

- [ ] RU/EN language quota set from the console
  1. Sign in, open **Release control**, and read the current quota:
     ```bash
     curl -sS "$BASE_URL/api/moderation/quota" -H "X-Moderator-Token: $MODERATOR_TOKEN"
     ```
     Verify `is_custom` is `false` on an untouched service and the shares match `RU_RATIO`/`EN_RATIO`.
  2. Save a different share. Verify the hint reports both shares and the resulting item counts, and that `ru_percent + en_percent` is 100.
  3. Generate a draft with plenty of material in both languages. Count the source links: the split must match `target_ru_items`/`target_en_items` exactly.
  3a. Repeat step 3 with **Текст поста (LLM)** set to `GigaChat`, then again with `DeepSeek`. Verify both cards show three sources plus «Ещё 7», the daily brief reads `Selected: 10` and `RU …% / EN …% (met)` plus `selected` / `pool` / `feed` RU/EN counts, and `prompt_logs` contain the same kind sequence starting with `topic_selection` then `post_summary`. A short model cut must not shrink the post or collapse the quota; the two providers must not diverge in source count or language split.
  3b. On the English locale, do not treat English-rendered source titles as an EN-only pool: inspect `source_links[].language` in the draft JSON. A Habr permalink with a Latin headline must still be `language=ru`.
  4. Generate a draft on a day with almost no English material. Verify the post is still complete, the daily brief says `(fallback)`, and the reason names requested versus available per language. If `available ru=0`, the hole is the incoming pool (keywords / language guess), not the quota split.
  5. Change the quota again and re-open the draft from step 3. Verify its daily brief still shows the quota it was built to, not the new one.
  6. Enter `0` and `100`. Verify the console refuses both without a request, and a direct `POST` with those values returns `422`.
  7. Restart the service and verify the saved quota is still in effect.
  8. Press **Вернуть из конфигурации** and verify the quota returns to `.env`.
  9. Switch the interface to English and verify the card and its hint are translated.

- [ ] service-wide publication time set from the console
  1. Sign in, open **Release control**, and read the current setting:
     ```bash
     curl -sS "$BASE_URL/api/moderation/schedule" -H "X-Moderator-Token: $MODERATOR_TOKEN"
     ```
     Verify `is_custom` is `false` on an untouched service and `publish_time` equals `PUBLISH_TIME` from `.env`.
  2. Open the hour (`00`–`23`) and minute (`00`–`59`) pickers and confirm they cover
     a full day from `00:00` to `23:59`. Save `00:00`, then `23:59`, then a midday
     time. Verify the hint names who set it and when, and that `draft_window_opens_at`
     moved with it.
  3. Restart the service and verify the saved time is still in effect.
  4. Enter an invalid time (`25:00`, `9:00`) through the API. Verify `422` and that the working value is unchanged.
  5. Give one approved post its own moment (**Editorial desk -> Время публикации**), then change the service-wide time. Verify the post keeps its own moment.
  6. With the scheduler running, verify a tick before the saved time reports waiting and publishes at or after it.
  7. Press **Вернуть из конфигурации** and verify the time returns to `.env` and the button becomes unavailable.
  8. Switch the interface to English and verify the card and its hint are translated.

- [ ] extra editorial cycles ordered by the moderator
  1. With `CONTENT_PROVIDER=deepseek|gigachat`, open a draft in **Editorial desk**, set the cycle count to 2, and press `Прогнать ещё раз`.
  2. Verify the status line reports the cycles actually spent and the editor verdict, and that the prompt log gained `editorial_review` entries numbered by round.
  3. Verify the source list and the cover are unchanged, and that the English edition was rebuilt when the Russian text changed.
  4. Ask for a count the editor will not need (e.g. 5 on a text it approves at once). Verify the reported number is what was spent, not what was asked.
  5. Enter `0` and `9` in the field. Verify the console refuses both without a request, and that a direct `POST` with those values returns `422`.
  6. Switch to `CONTENT_PROVIDER=local` and repeat. Verify the request is refused with `409` rather than returning the text untouched.
  7. Repeat a request with the same `request_id` and verify no further provider calls are made and the material is unchanged.
  8. Verify the run appears in the decision history as `review`, and that `metadata_json.editorial_review_manual_cycles` accumulates across runs.
  9. Repeat the flow on a week in **Weekly digest** and verify the digest is checked against the week's published posts.

- [ ] moderator corrections to a draft
  1. Open a draft in **Editorial desk** and find the `Правки черновика` card. Verify the five fields are prefilled from the draft, and that the prompt field shows the moderator override (empty on a fresh draft) rather than the model's own prompt.
  2. Rewrite a paragraph in the Russian body, leave every other field alone, and press `Сохранить правки`. Verify `200`, the new text on the card above, the text stored verbatim (no padding to `POST_BODY_MIN_CHARS`, no structure repair), that the English edition was rebuilt, that `Сохранить правки` is inactive until the next edit, and that the headline above the form still spans the card like a public post rather than stacking into a narrow left-hand column.
     ```bash
     curl -sS -X POST "$BASE_URL/api/moderation/$DRAFT_ID/edit" -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json" -d '{"request_id":"manual-edit-1","body_ru":"Технологии: свой заголовок\n\nСвой текст."}'
     ```
  3. Verify the stored `editorial_review_*` verdict was dropped, and that `metadata_json` gained `manual_edit_at`, `manual_edit_by` and `manual_edit_count=1`.
  4. Type a recommendation into `Рекомендации по тексту`, tick `Прогнать по workflow`, and save. With `CONTENT_PROVIDER=deepseek|gigachat` verify the prompt log shows a `moderator_revision` entry **before** the first `editorial_review` one, and that both carry the recommendation text.
  5. Type a recommendation into `Рекомендации по обложке`, tick `Пересобрать обложку`, and save. Verify the recommendation appears in the `image_prompt` entry of the prompt log and that a new cover is stored.
  6. Type a prompt into `Промпт изображения`, save with `Пересобрать обложку`. Verify no `image_prompt` LLM call was made and that the prompt sent to the image provider is yours, cut only to the provider limit.
  7. Clear a recommendation (empty field) and save. Verify the corresponding `moderator_*` key is gone from `metadata_json` and that the other two are untouched. Verify that leaving a *body* field empty does not empty the body.
  8. Break the image provider, then save an edit with `Пересобрать обложку` ticked. Verify `200` with `ok:false` and `image_error`, and that the edited text is still stored.
  9. Repeat a save with the same `request_id`. Verify the second body is not applied and `manual_edit_count` stays at its previous value.
  10. Publish the post, edit it again, and verify the public post shows the new text without re-approval.
  11. Verify each save appears in the decision history as `edit`. Repeat the same card on the **Weekly digest** tab (`POST /api/moderation/digests/{week_key}/edit`): the public digest updates immediately when the week is already published.

- [ ] covers bound to the post they were generated for
  1. Regenerate a draft's cover two or three times, then open the gallery under the correction form. Verify each cover appears newest first, with the prompt it came from, its source (`llm` / `moderator` / `local` / `inherited`) and provider, and the current one marked.
     ```bash
     curl -sS "$BASE_URL/api/moderation/$DRAFT_ID/images" -H "X-Moderator-Token: $MODERATOR_TOKEN" | python -m json.tool
     ```
  2. Press `Взять промпт` on an older cover and verify its prompt lands in the editing field.
  2a. Press `Сделать обложкой` on an older cover (or click the card). Verify the cover above the form and the gallery badge change immediately without reloading the page and without switching to another draft, that `Сохранить правки` becomes active, and that `POST .../select-image` has not been called yet. Press `Сохранить правки`. Verify `200`, the `Сейчас на посте` badge on that card, that `Сохранить правки` is inactive, the cover on the public card if the post is published, no provider call (the prompt log gains nothing), and that the cover you replaced is still in the list. Pick it back, save, and verify the switch is reversible. Verify that Approve / Publish on the same draft with a pending (unsaved) cover persists that cover first.
  2b. Verify `metadata_json` now carries the chosen cover's `image_prompt`, `image_prompt_source` and `image_provider`, plus `image_selected_at` / `image_selected_by`, and that `image_generation_error` / `image_fallback` / `image_inherited_from` are gone. Verify the public subtitle credits the provider of the cover now in force.
  2c. Post the id of *another* post's cover to `POST /api/moderation/$DRAFT_ID/select-image` and verify `404` with the cover unchanged; verify `image_id: 0` answers `422` and a repeated `request_id` does not switch a second time. Verify the switch appears in the decision history as `select_image`. Repeat 2a–2c on the **Weekly digest** tab (`POST /api/moderation/digests/{week_key}/select-image`): a daily-post `image_id` or another week's cover answers `404`.
  3. Verify the covers of a *different* draft do not appear in this gallery, including when both drafts were given a byte-identical cover by the offline provider.
  4. Publish the post and verify its history is unchanged: a publication shares the draft's id and therefore its bindings.
  5. Build a Sunday digest and verify `GET /api/moderation/digests/{week_key}/images` returns its covers under `owner_kind=digest`. Open the week on **Weekly digest** and verify the gallery under the correction form shows those covers; picking an older one previews locally, and **Сохранить правки** persists `select-image`.
  6. Break the image provider and press `Regenerate` on a draft that already has a cover. Verify the new draft inherits the parent's cover, that the gallery shows it rather than being empty, and that it is marked `inherited` while the parent's own entry keeps its original source.
  7. Against a database created before this feature, verify migration `2` ran once (`PRAGMA user_version` is at least `2`) and that existing covers have bindings with a `NULL` prompt.
     ```bash
     python -c "import sqlite3;c=sqlite3.connect('data/service.sqlite3');print(c.execute('SELECT owner_kind, COUNT(*) FROM post_image_links GROUP BY owner_kind').fetchall());print('user_version', c.execute('PRAGMA user_version').fetchone()[0])"
     ```

- [ ] moderator corrections to a weekly digest
  1. Open a built week on **Weekly digest**. Verify the correction form sits between generation and extra cycles, Save starts inactive, and the gallery lists this week's covers.
  2. Rewrite a sentence in the Russian body, click an older cover, and verify the preview and badge change without reload and without switching week, that Save becomes active, and that `select-image` is not posted yet.
  3. Press **Сохранить правки**. Verify the body preview updates, Save goes inactive, and the decision history records `edit` (and `select_image` if the cover changed) with `draft_id=digest:{week_key}`.
  4. Tick `Прогнать по workflow` and save. Verify the digest is checked against the week's published posts.
  5. Switch to another week in the list with a pending unsaved cover and verify the pending choice is dropped without a confirm dialog.

- [ ] weekly topic plan owned by the moderator
  1. Sign in, open the **Тематики** tab, and read the current plan:
     ```bash
     curl -sS "$BASE_URL/api/moderation/topics" -H "X-Moderator-Token: $MODERATOR_TOKEN"
     ```
     Verify `is_custom` is `false` on an untouched service and that the schedule matches `DAILY_TOPICS` — the default must reproduce the previous behaviour exactly.
  2. Rename a topic, edit its keywords, add a new one, assign it to a weekday, and save. Verify the identifier is not a field but a line of text next to «Удалить», derived from the Russian name as you type it. Verify that a new Russian name for a saved topic shows a new identifier with «Новое название — новая тема…», that the weekdays pointing at the old identifier follow to the new one, and that editing only the English name or the keywords leaves the identifier alone (`topic-rename-new-entity-v1`).
  2a. Type the saved Russian name back before saving and verify the saved identifier returns (no new topic). Name a topic `Weekly digest`, give two topics names that transliterate alike, and give one a name of 80 characters: verify every derived identifier is unique, never `weekly_digest`, at most 40 characters, and that the tab does not hang.
  2b. After saving a rename, verify `GET /api/moderation/topics` lists the new identifier and not the old one, while drafts generated earlier still carry the old `topic`, names and keywords in `metadata_json`.
  3. Generate a draft for that weekday. Verify the material card names the new topic and that the prompt log (`topic_selection`) carries the topic *name* and its keywords — not the slug.
  3a. Add a topic whose name also reads like a headline (`ИИ в городской среде`), assign it to a weekday and generate a draft with a live text LLM. Verify the card title names the rubric exactly once: `ИИ в городской среде: <факт или вопрос>`, never `ИИ в городской среде: Технологии: ИИ в городской среде`. If the provider answered with the echo, the prompt log for `post_summary` shows it and the stored `body_ru` shows the repaired first line — that is the pass, not a failure.
  4. Rename that topic again and re-open the already generated draft. Verify its card still shows the old name: a plan change applies to the next generation, never to the archive. Press **Перегенерировать** and **Обложка** on that old draft and verify the new version keeps its topic, names and keywords (`topic_keywords_json`), and that the cover prompt in the prompt log names the topic rather than its identifier. Then change only the keywords of a topic still in the plan under the same Russian name, regenerate one of its drafts, and verify the fresh keywords are used.
  5. Restart the service and verify the plan survived (`GET /api/moderation/topics`, `is_custom` is `true` with `updated_by`/`updated_at` set).
  6. Wait for (or simulate) the following week and verify the same plan is still in effect with no confirmation asked of the moderator.
  7. Try to delete a topic that a weekday still points at. Verify the console refuses and names the weekday, and that a direct `POST` with such a plan returns `422`.
  8. Press `Вернуть из конфигурации` and verify the plan returns to `DAILY_TOPICS` with `is_custom` back to `false`.
  9. Switch the interface to English and verify the tab, the weekday rows, and the topic names are translated; a topic saved without an English name falls back to its Russian one.
  10. Steps 1 and 8 describe the administrator's desk. Sign in as a moderator registered after the first start (`moderator-empty-topic-plan-v1`): **Тематики** shows no topics, the hint «План пуст…», **Взять темы из шаблона** and no **Вернуть из конфигурации**; `GET /api/moderation/topics` answers `default_source: "empty"`. **Собрать черновик дня** refuses with «В плане нет ни одной темы…» (`409 topic_plan_empty`), leaves no job row and no spend; switching **Автовыпуск по расписанию** on is refused the same way and the switch returns to off.
  11. Press **Взять темы из шаблона**: the form fills with the `.env` topics and week and nothing is sent; with rows in the form it asks first. A row added by mistake to the empty form can be removed. Press **Сохранить план**, then **Собрать черновик дня** and switching automation on both work.
  12. A moderator who existed before the first start of that release has the `.env` topics as their own plan: hint «План сохранил system:configuration, …», `is_custom: true`.

- [ ] bilingual RU/EN publication and interface
  1. With `CONTENT_PROVIDER=deepseek|gigachat` and `TRANSLATION_REQUIRED=true`, generate a draft and capture the provider request proving a third text call: the finished `body_ru` plus the localisation system prompt → `body_en`. The offline local provider does not prove this step.
  2. Verify `body_en` is a faithful English edition of `body_ru` — same facts, figures and closing block — and that it fits the English range of the post (the Russian range with a floor a fifth lower) with no Markdown markers.
  3. Approve and publish. Verify `GET /api/public/posts/latest` returns `body_ru`, `body_en`, `title_ru` and `title_en`, and that `published_posts.body_en` equals the draft value.
  4. In the browser, switch `RU | EN` in the top bar. Verify the interface labels, the dates, the source pluralisation and the publication text all change, that no network request is repeated, and that the choice survives a page reload.
  5. Open `/en/` directly and verify the page starts in English. In the built artifact (`python scripts/build_frontend.py --api-base-url ... --output-dir dist/frontend`) verify `dist/frontend/en/index.html` has `lang="en"`, an `/en/` canonical, the reciprocal `hreflang` pair, and that `sitemap.xml` lists both locales.
  6. Run the same flow for the Sunday digest, including **Regenerate EN**, and verify the English digest opens with `Weekly digest:`.
  7. Legacy record: `UPDATE published_posts SET body_en = NULL WHERE id = <id>;`, reload the public feed in English, and verify the card shows the Russian text with the "Russian only" badge instead of failing.
  8. Recovery: call `POST /api/moderation/{draft_id}/regenerate-translation` and verify only `body_en` changed — `body_ru`, `image_url`, `source_links` and the draft state are untouched, and an existing publication was updated in step with the draft.
  9. Blocking check: make the translation provider fail (invalid key) with `TRANSLATION_REQUIRED=true` and verify generation fails with `translation failed: ...` and stores no draft. Repeat with `TRANSLATION_REQUIRED=false` and verify the draft is stored with `metadata_json.translation_error`.

- [ ] English source headlines and the Russian-original badge
  1. With `CONTENT_PROVIDER=deepseek|gigachat`, generate a draft from a mix of Russian and English sources. Capture the provider request proving one batched headline call that contains only the non-English headlines and returns `{"titles": {...}}`.
  2. Verify each translated headline keeps proper nouns, product names and figures, reads as a headline, and that no entry was merged, dropped or reordered — the count of `title_en` values must equal the count of Russian sources.
  3. Verify `GET /api/public/posts/latest` returns `language` on every entry of `source_links` and `title_en` only on the non-English ones.
  4. On the English page, verify a Russian source shows its English headline followed by the **Russian original** badge, and that the badge tooltip explains the linked article is in Russian. Verify an English source has neither a translation nor a badge.
  5. Switch to Russian and verify every source shows its original headline with no badge at all.
  6. Verify the badge stays correct when a translation is missing: `UPDATE published_posts SET source_links_json = <same list without title_en>` and confirm the English page shows the Russian headline still marked **Russian original**.
  7. Legacy link without `language`: store `{"title": "Нейросети меняют отрасль", "url": ...}` and verify the API infers `ru` and the page badges it.
  8. Run **Regenerate EN** and verify the source headlines were rebuilt together with `body_en`, for both a daily post and the digest, and that an existing publication was updated in step with the draft.
  9. Failure path: make the provider return an unusable answer for the headline call and verify the draft is still created and published — the links keep their original headlines with the badge, and the release is not blocked.

- [ ] multi-agent editorial review and its agent dialogue
  1. With `CONTENT_PROVIDER=deepseek|gigachat` and `EDITORIAL_REVIEW_MAX_ROUNDS=2`, generate a draft. Capture the provider requests proving the chain `post_summary → editorial_review → (editorial_revision → editorial_review)*`, and that the review call carries the seven criteria, the computed automatic checks and the full source list.
  2. In **Editorial desk → Редакторская проверка**, verify the verdict badge, the rounds counter (`Раундов: N из M`), the per-criterion 1–5 scores and any unresolved issues match `metadata_json.editorial_review_json`.
  3. In **Editorial desk → Промпты генерации**, verify each `editorial_*` card shows its round number **and the agent's answer**, so the whole author/editor exchange can be read end to end. Verify non-review cards show no round and no empty answer block.
  4. Round budget: verify the number of `editorial_review` calls never exceeds `EDITORIAL_REVIEW_MAX_ROUNDS`, and that an approval on round 1 with a clean fact-check stops the chain immediately (no revision call).
  5. Readiness rule: make the editor answer `approve` while listing a `blocker` issue, and verify the draft is *not* marked ready — the panel shows «Требует внимания» and the issue is listed.
  6. Fact check: verify an `editorial_fact_check` call happens in every round, on the version the editor read in that round, whether or not the editor raised a `grounding` issue; a revision that adds a figure the sources lack is not marked ready (`openspec/changes/editorial-chain-handoff-v1`). Verify an `unsupported`/`contradicted` claim reaches the author as a blocker, while an advisory note appears under «Заметки фактчекера» without blocking readiness.
  7. Short-body path: make the author return a body under `POST_BODY_MIN_CHARS` and verify the editor prompt reports `НЕДОБОР <n>`, the author expands it with real content, and the published body does **not** contain the `_LENGTH_FILLER` paragraph («Дополнительный акцент редакции»).
  8. Failure path: point `EDITORIAL_REVIEW_PROVIDER` at a provider with no key, or make the editor return prose instead of JSON, and verify the draft is still created and publishable — the body is the pre-review text, the panel shows «Сбой проверки» with the reason (`structured-answers-v1`), and `metadata_json.editorial_review_error` carries it.
  9. Kill switch: set `EDITORIAL_REVIEW_MAX_ROUNDS=0`, regenerate, and verify no `editorial_*` prompt is logged and the draft metadata carries no `editorial_review_*` key at all.
  10. Digest: rebuild a Sunday digest against live providers and verify it went through the same loop against the week's published posts, with its own panel and dialogue under the digest tab.
  11. Offline profile: with `CONTENT_PROVIDER=local`, verify no `editorial_*` prompt is logged and the panel reports that no review ran — there is no offline critic by design.
  12. Do not read an empty **История решений** as a skipped review: a freshly generated draft with a filled **Редакторская проверка** panel still has no `moderation_events` until approve/reject/edit or a manual extra review.
  13. Activate a cover-only preset (toggle «Оставить стандартные настройки LLM») and verify the desk LLM dropdown does not move; generate and verify **Редакторская проверка** still runs when the text network answers.

- [ ] date grouping and one-day paging of the editorial desk feed
  1. Seed at least three separate calendar days of material, including one day carrying two versions (generate the same day twice, so the older one becomes `superseded`) and one published day.
  2. `GET /api/moderation/dates` — verify one entry per day that carries material, ordered newest first, with `total` matching the rows of that day and the per-state breakdown adding up (`superseded` lands under `other`). Verify `timezone` and `today` are the service values, not the caller's.
  3. `GET /api/moderation/pending?date=<day>` — verify only that day's material comes back and `date` echoes the request. Verify a day holding nothing returns `200` with an empty `items`, and that `?date=2026-13-40` returns `422 date must be in YYYY-MM-DD format`.
  4. `GET /api/moderation/pending` with no parameter — verify the original whole-list answer is unchanged (`date: null`), so existing integrations keep working.
  5. Filing rule: approve and publish a Friday draft on the following Monday, then verify it appears under Friday in both `/dates` and `?date=`, and not under Monday. A manual publication moment must not move the day.
  6. Legacy row: `UPDATE post_drafts SET scheduled_post_date = NULL` on a draft created at 22:30 UTC and verify it is grouped under the *next* local day for `TIMEZONE=Europe/Moscow`.
  7. Console: open **Editorial desk** and verify it opens on today, the group header names the day and the count, and the sidebar lists only days that carry material.
  7a. Selecting a day from the list: click each row in turn and verify the queue, the group header and the main card all move to that day. Include the bottom row while it is clipped by the edge of the list, and repeat after scrolling the list to several positions -- this is the case that used to swallow the click and leave only the date field working. Verify the same rows respond to keyboard Enter, and that clicking the day already open reloads it rather than doing nothing.
  7b. Counter agreement: for every day in the sidebar, open it and verify the count on the day chip, the count in the group header and the number of rows listed all match. Then add a draft for one of those days from a second session (or `POST /api/moderation/generate` via curl), switch to that day in the first session and verify its chip has picked the new count up -- it used to keep the stale one while the list already showed the new material.
  7c. Unreadable day: block the API (stop the service or cut the network), pick a day that carries material and verify the list reports that the day could not be loaded, the group header quotes no count, and the chip keeps the count the server really has. Restore the API, pick the same day again and verify it recovers.
  8. Console navigation: verify `‹` / `›` step to the neighbouring day *that has material* (skipping weekends and gaps), that a day typed into the date field is honoured even when empty, and that **Сегодня** returns to the current day and is disabled while already there.
  9. Console empty day: pick a day with nothing and verify the group header and the "pick another date" message appear instead of a blank panel.
  10. Console refresh: approve, publish or generate, and verify both the queue and the day counters update while the selected day is kept — except generation, which moves the desk to today, where the new draft is filed.
  11. Language: switch `RU | EN` and verify every day label and counter is relabelled without a refetch, and that the date field's accessible name names the service timezone.

- [ ] share button on each public daily post and weekly digest
  1. Open the public feed as a guest. Every daily-post card and every Sunday digest card shows an icon-only share control on the **right of the meta line**, with no visible «Поделиться» / «Share» label and no extra row below the byline. The accessible name remains «Поделиться: {title}» / «Share: {title}». The editorial desk draft preview does not have the control.
  2. Desktop: click the control, confirm the success toast, paste the clipboard into a new tab. The URL keeps the locale path (`/` or `/en/`), has `?week=<Sunday ISO date>`, and a `#post-{id}` or `#digest` hash. The same week loads and the matching card is scrolled into view with a brief highlight. The path is not `/news/{id}` from `public_url`.
  3. Open a previous week's post via **Предыдущая**, share it, and confirm the `week` query is that week's key — the recipient does not land on the current week.
  4. Open `/en/` (or switch to EN), share a card, and confirm the copied URL starts with `/en/`.
  5. Phone: the control opens the system share sheet; cancelling it does not show an error toast.
  6. After Hide or Unpublish of the shared item, opening the old link does not reveal the hidden text and shows the «publication unavailable» toast when the card is gone.
  7. `/#desk` still opens the editorial sign-in dialog.

- [ ] independent scrolling of the moderator sidebar
  1. Open **Editorial desk** in a window about 720px high, wide enough to keep two columns (over 1100px).
  2. Verify the right column has its own scrollbar and that its full height is bounded by the window, not by its content.
  3. Verify the review queue at the bottom of the column is reachable by scrolling the column alone, with the article on the left staying where it is. Before this fix the sticky column stopped moving once it stuck, and the queue sat permanently below the fold.
  4. Verify scrolling past either end of the column does not start scrolling the page underneath it.
  5. Verify the date list scrolls inside the column within its own cap, and that reaching its end does not move the column or the page.
  6. Narrow the window below 1100px and verify the column drops under the main card, loses the height cap and scrolls with the page as one document.
  7. Make the window tall enough for the whole column to fit and verify no scrollbar appears and nothing shifts sideways.
  8. Verify the same on the **Weekly digest** tab, whose sidebar shares the rule.

- [ ] publication surfaces: Telegram, Dzen and MAX
  Setup is operator work, not this checklist: `docs/deployment/07-surfaces.ru.md` and, for MAX only, `docs/deployment/08-max-surface-manual.ru.md`. Capture screenshots of the console, the channels, and the API responses.
  1. As **admin**, save Telegram, Dzen and MAX credentials in **Контроль выпуска**. MAX refuses `@name` on save (`chat_id` must be an integer). **Проверить связь** names each bot/channel (Dzen shows the feed URL).
  2. As **moderator**, open an approved daily post. Each surface card starts with a kind chip (`TELEGRAM` / `MAX` / `ДЗЕН`) and has its own time and state; every button tooltip, status line and the editor title name the surface. The website Publish/Hide buttons are not part of this list.
  3. On the **Telegram** card press **Адаптировать**: the version is at most 700 characters, a headline and emoji-led theses separated by a blank line, and the version dialog shows the editor verdict. Extra cycles (1–5) rewrite the saved override. Press **Править версию**: the editor opens on the text that will go out, titled "Версия для Telegram · <channel>"; change it, save, reopen and confirm the change persisted. The **MAX** card says "текст общий с Telegram"; its **Адаптировать** / **Править версию** act on that shared version (the tooltip names both surfaces).
  4. **Опубликовать** only MAX, confirm the channel shows a single post (headline, theses, "Читать на ainewsdesk.ru", credit) and no reply titled "Источники:". The site link is `https://ainewsdesk.ru/?week=<Sunday ISO date>#post-{id}` (digest — `#digest`), not `/news/{date}-{draft prefix}`, and opens the archive card with the source list. The card still offers **Адаптировать**, **Править версию** and **Опубликовать заново**: edit the version, press **Опубликовать заново**, confirm the old message is gone (and a leftover reply from an older post, if any) and the new version is in the channel. Then **Снять публикацию** within 24 hours and confirm the message is gone; the card offers **Адаптировать** / **Править версию** / **Опубликовать** again.
  5. Open **Недельный дайджест**: the same surfaces block is there; adapt, publish to Telegram and MAX, confirm one digest message per channel and sources only on the site.
  6. **Опубликовать везде** (or **Запланировать везде**) on the same post: Telegram and MAX leave immediately with the identical post; Dzen becomes eligible and is collected on its poll. A failure on one surface does not roll back the others.
  7. Confirm a moderator cannot open or overwrite the credential form; an admin can, and the token is never shown back (hint of four characters only).

- [ ] generation spend ledger and the **Расходы** tab
  Runs against live provider keys and costs a few roubles: one daily post, one manual cover regeneration, one messenger adaptation.
  1. Before the run, note the balances/usage pages of DeepSeek (`platform.deepseek.com`), Yandex AI Studio and, if used, GigaChat.
  2. As **admin**, press **Собрать черновик дня** in the desk, then **Обновить обложку** on the draft, then **Адаптировать** on the Telegram card. Open **Расходы**: the **Сегодня** tile is non-zero in both currencies, **По инициаторам** lists the scheduler (if a tick already ran), your login and nobody else; **По видам** shows text and covers; the model rows name `deepseek-v4-flash` (or `deepseek-flash`, if the provider echoes that id in `model`) and `aliceai-image-art-3.0`.
  3. Compare the DeepSeek dollar figure with the provider's usage page for the same requests (allow for the UTC day boundary and the peak/off-peak window) and the rouble figure with 2,23 ₽ per generated cover. Save both screenshots.
  4. `SELECT actor, kind, status, input_tokens, input_cached_tokens, output_tokens, units, currency, cost_micros FROM generation_usage ORDER BY id DESC LIMIT 20;` — every paid request is a row; a retried completion shows two rows with one `call_id`; nothing has `status='no_usage'` unless a provider really omitted `usage`.
  5. As a **moderator** account, open **Расходы**: only that account's manual calls are counted, the **По инициаторам** block is absent. With `X-Moderator-Token` alone, `GET /api/moderation/usage/overview` is `403`.
  6. As **admin**, `POST /api/moderation/usage/reprice` with `{"from": "<today>", "to": "<today>"}` returns `changed: 0` and writes a `usage_repriced` row to the security journal.
  7. Price freshness: the aside shows DeepSeek as `актуально` with the time of the last confirmation (the VM must reach `api-docs.deepseek.com`); press **Проверить цены сейчас** — the stamp moves and the journal gets `usage_rates_checked`. Block the page (e.g. set `USAGE_PRICE_SOURCE_DEEPSEEK` to an unreachable host and restart) and press again: the status turns `проверка не удалась` with the reason, the prices shown stay the last confirmed ones.
  8. Manual price: open **Ввести цену вручную**; the **Модель** list for GigaChat starts with the model from `.env`, then names every id the ledger has billed, ends with `любая модель провайдера (*)` and `другая модель…` (which reveals a text field). Pick `GigaChat-2-Max` / `вход` / RUB / the price from `developers.sber.ru` / today; the hint reports the rows repriced, the aside shows `вручную` with your login and the time, the journal has `usage_rate_added`. Repeat with a date earlier than the built-in row's — the hint warns that a later row supersedes it.
  9. Chart and period: **24 часа** by hour shows today's generation as a spike in the Moscow hour it ran, and the block under the chart is titled **По часам** with the newest hour first; switch **Гистограмма** / **Линия** and ₽ / $; set **С** / **По** to eight months and **По часам**, press **Показать** — the notice says the chart would exceed 1 000 points; **12 месяцев** by month draws one bar per month and the block becomes **По месяцам**. Click the **Этот месяц** tile: **С** / **По** show the month's start and now, aggregation is **По дням**, **По видам** and **По провайдерам и моделям** agree with the tile's sum. Set rows per page to 10, press **Старше** — older days appear, the position reads `11–20 из N`.
  10. No-rate reason: set `GIGACHAT_MODEL` to an id the price list does not know (or insert a row for one via SQL), generate once, open **Расходы** and hover the `нет тарифа` badge on the **Текст (LLM)** row — the tooltip names the provider, the model, the units without a price, the number and time of the calls and the date a new rate row must start from; click the badge — the **Ввести цену вручную** form is filled with that provider, model, unit and date and the price field is focused. Enter the price: the badge disappears after repricing.

Evidence to capture per scenario:

- API request/response payloads.
- UI state/screens from `http://127.0.0.1:8000/` for the same scenario (with moderator login via `/api/auth/login`).
- Final `post_drafts.state`.
- Related `moderation_events` rows.
- Timestamp/timezone and relevant `.env` values (`PUBLISH_TIME`, `TIMEZONE`, `SCHEDULER_ENABLED`) for scheduler scenarios.

## Приёмка предпродажи — набор M-L01…M-L11

Change `presale-landing-leads-v1`; M-L10 и M-L11 — `presale-header-and-max-examples-v1`. Признак
успеха — наблюдаемый: строка на экране, письмо, код ответа, строка в `/api/admin/leads`. Результат —
строкой в таблице ниже.

| # | Сценарий | Среда | Признак успеха |
|---|---|---|---|
| M-L01 | Заявка с телефона (мобильная сеть, не Wi-Fi офиса): открыть `/business/`, нажать «Оставить заявку», заполнить имя и электронную почту (фамилию и телефон не заполнять), поставить галочку согласия, отправить | прод, R3 | форма открывается во весь экран; экран «Заявка получена» и кнопка «Готово»; письмо на `ainewsdesk4u@gmail.com` с `Reply-To` заявителя и строкой «Кнопка: Оставить заявку»; строка `new` в `/api/admin/leads`; цель `lead_submitted` в Метрике |
| M-L02 | Honeypot: `curl` с `Origin: https://ainewsdesk.ru` и заполненным `website` | прод, R3 | `202`, строки в `/api/admin/leads` не появилось, событие `lead_submitted` с исходом `denied` и причиной `honeypot` в журнале |
| M-L03 | Троттлинг: шесть отправок подряд с одного адреса с разными e-mail | стенд или прод, R3 | шестая — экран «слишком много запросов» с таймером; `429` и `Retry-After` в ответе |
| M-L04 | Приём выключен при существующих заявках: `LEADS_ENABLED=false` + перезапуск API | прод, учение отката | кнопки `/business/` открывают окно с почтовым ящиком вместо формы; `POST /api/public/leads` → `404`; `GET /api/admin/leads` под администратором → `200` с прежними строками |
| M-L05 | Удаление по запросу субъекта: `DELETE /api/admin/leads/{lead_id}` | прод | `{"ok": true}`, строки нет, событие `lead_deleted` с `lead_id` в журнале; повтор — `404 not_found` |
| M-L06 | Откат статики на SHA до change: деплой предыдущего коммита | прод, окно после `PUBLISH_TIME` | `/business/` открывается (SFTP не удаляет файлы), форма показывает почтовый ящик (API отвечает `404`/`405`), витрина `/` прежняя; цель `lead_failed` не растёт |
| M-L07 | Переключатель страницы: в кабинете администратора включить «Страница опубликована», открыть `/business/` в приватном окне, выключить, открыть снова | прод, R2 | включено: страница открывается, ссылка «Для бизнеса» видна в шапке и в футере витрины; выключено: `/business/` уводит на ленту, ссылок нет ни в шапке, ни в футере, `/business/?preview=1` показывает плашку; оба переключения — события `landing_toggled` в журнале |
| M-L08 | Английское издание и пилот: открыть `/en/business/`, раскрыть два вопроса FAQ (мышью и клавишей Enter), нажать “Sign up for the pilot”, заполнить все четыре поля, по ссылке согласия открыть политику, отправить; затем переключить язык на RU и открыть витрину | стенд или прод, R3 | ответы раскрываются под вопросом, шеврон поворачивается; заголовок окна “Sign up for the pilot”; политика открывается в новой вкладке на `/en/privacy/` по-английски; письмо со строками «Кнопка: Записаться на пилот» и «Язык страницы: en», фамилией и телефоном; после RU страница уходит на `/business/`, витрина открывается по-русски |
| M-L09 | Путь к предложению и к дайджесту: в будний день открыть `/` на телефоне (375 px) и на десктопе как посетитель, нажать «Для бизнеса» в шапке; на странице нажать «Открыть дайджест недели»; вернуться, дойти до блока «Начнём с пилота»; войти в кабинет модератором | прод после R3 | «Для бизнеса →» видна на первом экране (телефон — рядом с брендом, десктоп — перед RU/EN), ведёт на `/business/` в той же вкладке, в Метрике — цель `business_nav_click` с `placement=header`; «Открыть дайджест недели» открывает прошлую неделю с подсвеченной карточкой воскресного дайджеста, адрес — `/?week=<воскресенье>#digest`, ошибки «Публикация недоступна» нет; в блоке «Начнём с пилота» одна кнопка «Записаться на пилот»; в кабинете ссылки в шапке нет, «Отклонить» и «Удалить» синие |
| M-L10 | Двери в шапке: в приватном окне открыть `/` на телефоне (375 px) и на десктопе, нажать «Регистрация», закрыть диалог и нажать «Вход для редакции» в футере; вернуться, нажать «Оставить заявку» в шапке и закрыть форму; на `/business/` нажать «Регистрация» в шапке; войти в кабинет модератором | прод после деплоя статики | на первом экране витрины — «Для бизнеса →», «Регистрация» (контурная) и «Оставить заявку» (заполненная, единственная заполненная): телефон — третьей строкой шапки во всю ширину, подписи целы, десктоп — в одной строке, и шапка с ними остаётся наверху при прокрутке; «Регистрация» открывает диалог «Регистрация», «Вход для редакции» после него — «Вход для редакции»; «Оставить заявку» открывает `/business/` с формой «Оставить заявку» поверх первого экрана, закрытая форма оставляет начало страницы; на `/business/` «Оставить заявку» в шапке тональная, в hero — заполненная, «Регистрация» открывает `/#register` с диалогом регистрации; в Метрике — `lead_nav_click` и `register_nav_click` с `placement=header`; в кабинете кнопок в шапке нет |
| M-L11 | Примеры в MAX: на `/business/` (телефон и десктоп) дойти до «Уже работает — посмотрите», открыть обе карточки каналов; повторить на `/en/business/` | прод после деплоя статики | под кнопками ленты и дайджеста — «Примеры публикаций в MAX» и две карточки: AI News Desk и AutoNewsAI с адресами `max.ru/…`; каждая открывает канал в новой вкладке (приложение MAX или его веб-версия), вкладка страницы остаётся; на английском — «Examples of posts in MAX», адреса те же |

| Сценарий | Дата | Кто | Результат | Доказательство |
|---|---|---|---|---|
| M-L01 | | | | |
| M-L02 | | | | |
| M-L03 | | | | |
| M-L04 | | | | |
| M-L05 | | | | |
| M-L06 | | | | |
| M-L07 | | | | |
| M-L08 | | | | |
| M-L09 | | | | |
| M-L10 | | | | |
| M-L11 | | | | |

## Приёмка восстановления и правила пароля — набор M-A01…M-A05

Changes `moderator-password-recovery-v1` и `moderator-password-policy-v1`; лестница восстановления —
`docs/deployment/06-access-manual-setup.ru.md` §8, включение флага — `deployment-guide.ru.md` §13.
На проде сбрасывается только тестовая учётная запись не-администратора; пароль администратора и
учётную запись пилота на проде не трогать.

| # | Сценарий | Среда | Признак успеха |
|---|---|---|---|
| M-A01 | Флаг выключен: открыть окно входа, `GET /api/auth/session`, `POST /api/auth/password/forgot` с пустым телом; на ВМ — `reset-password --help` в полной продовой форме команды | прод, сразу после R1 | «Забыли пароль?» нет; `"password_reset": false`; `404`; справка команды печатается внутри образа |
| M-A02 | Сброс по ссылке: «Забыли пароль?» по логину, затем по почте; открыть ссылку из письма; ввести пароль с логином, затем пароль по правилу; во втором браузере до этого открыт сеанс той же записи с привязанным Yandex ID; открыть ту же ссылку ещё раз | стенд (`PASSWORD_RESET_ENABLED=true`, локальная почта), затем прод после включения флага — тестовая запись | одно нейтральное сообщение и таймер 60 с; в письме логин, ссылка `/#reset=…` и срок; шаг «Новый пароль», отказ «с логином» — строкой под полем, ссылка жива; после сохранения — режим входа с логином и «Пароль изменён, все сеансы завершены», сеанс во втором браузере закрыт, привязка Yandex ID снята; повтор ссылки — «Ссылка устарела или уже использована»; в DevTools в запросах `mc.yandex.ru` нет `reset=`; в журнале — `password_reset_requested` и `password_reset_completed` без секрета |
| M-A03 | Администратор: «Забыли пароль?» по логину администратора и по `ADMIN_EMAIL`; на стенде — `reset-password --login <администратор>` со слабым паролем, затем с паролем по правилу; с неизвестным логином | стенд; на проде — только запрос по логину администратора | ответ тот же, письма нет, в журнале причина `admin_excluded`; слабый пароль и неизвестный логин — ненулевой код выхода, ничего не изменено; сброс — сеансы администратора завершены, в журнале `password_reset_by_operator`, уведомление на адрес; вход — с кодом на `ADMIN_EMAIL` |
| M-A04 | Правило и генератор: регистрация, принятие приглашения, смена пароля в «Доступе», новый пароль по ссылке — на RU и EN, на 390 и 320 px; «Сгенерировать пароль» на каждом уровне и на «Своей» без наборов; «Скопировать»; пароли `passwordpassword`, с логином, с пробелом в конце | стенд | у каждого поля — строка правила, индикатор (красный только ниже 12 символов), генератор даёт пароль выбранной длины без похожих символов и показывает его открытым; «Скопировать» пишет итог в строку генератора; каждый отказ — строкой под полем на языке интерфейса, не английским текстом сервера; у полей «Доступа» — кнопки показа, после очистки формы пароль снова скрыт |
| M-A05 | Незавершённая регистрация и приглашение: зарегистрироваться, не вводить код, повторить регистрацию с теми же логином, почтой и паролем, затем с другим паролем; администратор повторяет приглашение учётной записи, у которой уже есть пароль | стенд | повтор — новый код, прежний отвергается; другой пароль — тот же `409`, что у занятого логина, письма нет, код жив; повтор приглашения — отказ `409` без письма |

| Сценарий | Дата | Кто | Результат | Доказательство |
|---|---|---|---|---|
| M-A01 | | | | |
| M-A02 | | | | |
| M-A03 | | | | |
| M-A04 | | | | |
| M-A05 | | | | |

## Приёмка витрины канала — набор M-S01…M-S07

Changes `channel-showcase-v1` (OR-7, решение 15) и `channel-showcase-weeks-v1` (OR-12, решение 18);
как устроено — `docs/deployment/07-surfaces.ru.md` §11 и гайд §11.1, выкладка —
`deployment-guide.ru.md` §11.2 и §13. На проде публикацию за пилота не нажимать,
витрину пилота не закрывать и новую ссылку не выпускать: это ломает ссылки в его отправленных
постах. Токен в записи результата не переписывать. На стенде `LocalPublisher` ссылку в текст не
печатает: адрес, который ушёл бы в сообщение, — `build_payload(…).public_url` в консоли стенда.

| # | Сценарий | Среда | Признак успеха |
|---|---|---|---|
| M-S01 | Ссылка из диалога: у строки канала MAX модератора — «Витрина» → «Скопировать»; открыть ссылку в приватном окне на телефоне (390 и 320 px); в адресе заменить имя на другое | стенд, затем прод после выкладки — канал пилота администратором через селектор владельца | заголовок — название канала, под ним полоса недель; неделя — текущая или последняя с публикациями, воскресный дайджест над постами своей недели; в коде страницы `noindex, nofollow` и `no-referrer`; чужое имя в адресе страница исправляет, данные те же; горизонтальной прокрутки нет |
| M-S02 | Пост ведёт на витрину: одобренный пост модератора уходит в его канал MAX (диалог «Витрина» до этого не открывали), затем открыть «Читать полностью» | стенд; прод — следующий пост пилота после выкладки, открыть из приложения MAX | ссылка — `/c/…` с якорем `<дата>-<8 знаков id>`, подпись «Читать полностью»; витрина канала создана открытой; страница прокручена к посту, он выделен; тот же пост в Telegram того же модератора несёт другой токен |
| M-S03 | Закрыть витрину: снять «Витрина открыта» (подтверждение называет канал), открыть прежнюю ссылку, отправить следующий пост; открыть витрину снова | стенд | прежняя ссылка — «Витрина недоступна — возможно, ссылка устарела»; следующий пост несёт `/news/…`, витрина осталась закрытой; после открытия прежняя ссылка снова работает |
| M-S04 | Новая ссылка: «Новая ссылка» (подтверждение называет канал), открыть прежнюю ссылку, отправить следующий пост | стенд | прежняя ссылка — «Витрина недоступна»; следующий пост несёт новый токен; в журнале `showcase_rotated` с `surface_id` и без токена |
| M-S05 | Дзен и администратор: пост модератора в его канал Дзена, пост администратора в его канал MAX | стенд | элемент ленты Дзена ведёт на `/news/…`, без `/c/` и без токена; пост администратора — на `/?week=…`, подпись «Читать на …», витрины у канала администратора нет; M-P07 в силе |
| M-S06 | Недели: открыть витрину канала с публикациями в нескольких неделях (на стенде — с пустой неделей между ними) по ссылке поста с якорем; «Предыдущая» до края, затем «Следующая»; обновить страницу; телефон 375 и 320 px, десктоп | стенд; прод — витрина канала пилота | ссылка открыла неделю своего поста, пост выделен; стрелки перескакивают пустую неделю, у края выключены, фокус — на датах недели; над датами «Текущая неделя» или «Архив недели»; в адресе `?week=<воскресенье>`, якоря нет, обновление оставляет ту же неделю; на телефоне стрелки — круги 44 px, прокрутки вбок нет; P-8 — токена нет в запросах `mc.yandex.ru` |
| M-S07 | «Поделиться»: на десктопе — у поста и у дайджеста, вставить ссылку в приватное окно; на телефоне — из обычного браузера и из встроенного браузера приложения MAX | стенд; прод — витрина канала пилота, ссылку никуда не отправлять, только открыть самому | десктоп — «Ссылка скопирована», ссылка `…/c/#<имя>/<токен>/<якорь>` (в форме пути — `…/c/<имя>/<токен>#<якорь>`) без `?`, открывает неделю карточки, карточка выделена; телефон — системный лист отправки с заголовком карточки; если встроенный браузер MAX не даёт ни листа, ни буфера — «Не удалось скопировать ссылку» (записать как наблюдение); кнопок соцсетей нет |

| Сценарий | Дата | Кто | Результат | Доказательство |
|---|---|---|---|---|
| M-S01 | | | | |
| M-S02 | | | | |
| M-S03 | | | | |
| M-S04 | | | | |
| M-S05 | | | | |
| M-S06 | | | | |
| M-S07 | | | | |

## Приёмка раскрытия ИИ — набор M-D01…M-D03

Change `ai-content-disclosure-v1` (OR-13, решение 19); правило — `app/ai_disclosure.py`, где строка
стоит — `docs/deployment/07-surfaces.ru.md` §3, «Как выглядит пост в Telegram». На проде ничего не отправлять ради проверки: смотреть
сообщение, которое ушло по расписанию. На стенде `LocalPublisher` сообщение не печатает: строка,
которая ушла бы в канал, — `build_payload(…).credit` в консоли стенда.

| # | Сценарий | Среда | Признак успеха |
|---|---|---|---|
| M-D01 | Сообщение в MAX: первый пост по расписанию после выкладки — открыть в приложении MAX на телефоне и на десктопе | прод — канал администратора | последняя строка под «Читать на …» курсивом — «Текст и обложка подготовлены с помощью ИИ и могут содержать неточности»; имён `DeepSeek`, `GigaChat`, `Alice AI ART` в сообщении нет; заголовок, тезисы и ссылка — как прежде |
| M-D02 | Сайт и витрина канала: неделя с постами и дайджестом на RU и EN; витрина канала пилота; телефон 375 и 320 px, десктоп | стенд, затем прод после выкладки | в строке мета нет «ИИ:» и имён сетей; последняя строка каждой карточки после источников — раскрытие на языке страницы (в английском издании — «Text and cover were prepared with AI and may contain inaccuracies»); прокрутки вбок нет; в кабинете очередь и дайджест по-прежнему называют сети |
| M-D03 | Дзен и страницы: статья в ленте Дзена и страница `/news/…` поста с обложкой Alice AI ART; пост с локальной SVG-обложкой; пост без обложки | стенд | последний абзац статьи и подвал страницы — раскрытие, имён сетей нет; при SVG или без обложки — «Текст подготовлен с помощью ИИ и может содержать неточности» |

| Сценарий | Дата | Кто | Результат | Доказательство |
|---|---|---|---|---|
| M-D01 | | | | |
| M-D02 | | | | |
| M-D03 | | | | |

## Приёмка этапа 2 Discovery v2 — набор M-D2-01…M-D2-15

Поиск новостей по описанию темы: changes `topic-policy-v1`, `topic-brief-v1`, `discovery-retrieval-v1`,
`discovery-selection-v1`, `discovery-modes-v1`, `discovery-feedback-v1` и `v1-topic-fixes-v1`; план —
`docs/discovery/stage2/plan.md` §8, шлюзы G-S3 и G-S4; включение, проверки и откат — `deployment-guide.ru.md`
§13.1, §10.2 и §12.5; термины — глоссарий (`openspec/specs/glossary-identifiers-and-keys.md`).

Среды:

- **стенд** — локальный сервис с `DISCOVERY_ENABLED=true` и включённым выключателем администратора, без
  ключей Яндекса и DeepSeek и без синхронизации реестров: модели и поиск не вызываются, голоса уровня T
  дают сбой, и новая тема ждёт администратора; реестры устарели, поэтому поиска и загрузок нет (I-D11).
  Годится для кабинета, отказов словарями, очереди администратора, изоляции, RU/EN и 320 px;
- **прод, тень** — после включения по §13.1: тень администратора на теме ИИ и служебная учётная запись
  модератора без поверхностей и без автовыпуска (Р-Д44); платит платформа;
- **прод, `live`** — волна 4: `live` администратора после выхода из тени (§13.1) или пилота после шага 4.6.

Запрещённое — только синтетикой и только на стенде (ст. 13.53 КоАП): ограниченные формулировки — строки
`tier_gold: restricted` в `tests/discovery/golden/policy/ci-v1.jsonl`, запрещённые — фраза шаблона H10, её
печатает локально `load_templates` из `scripts/discovery_lab/h10.py` над `templates-v1.jsonl`; на проде
ничего такого не вводить, формулировки в таблицу результатов не переписывать. В продовый канал MAX ради
проверки ничего не отправлять: в `live` смотреть пост, который вышел по расписанию. Отказ издателя на проде —
только по настоящему письму (§10.3). Возврат темы гейтами её плана («три снятых подряд») воспроизводится
только автотестами (`tests/discovery/test_held_topic_why.py`, `test_niche_hold.py`).

| # | Сценарий | Среда | Признак успеха |
|---|---|---|---|
| M-D2-01 | Тема от ввода до карточки: модератор во «Тематиках» → «Темы своими словами» описывает нишу разрешённой строкой `ci-v1.jsonl`, затем тему рубрики своего плана («Описать тему»); в описании — омоним («Ягуар»); на вопрос выбирает вариант; правит карточку — «включать» и «не включать», географию с уровнем, «Не подходит» у примера источника — и сохраняет; RU и EN, 390 и 320 px | стенд; прод, тень — служебная учётная запись | вопрос — только при омониме или двух темах, варианты в случайном порядке с «Другое: …» и «Пропустить — решите сами»; карточка: название RU и EN, «о чём», «включать» и «не включать» чипами, языки, география, допущения с быстрым выбором, примеры источников, в «Для опытных» — ключевые слова и окно свежести; после сохранения — версия темы и её состояние: на стенде — «на одобрении» со строкой, что новую тему проверяет администратор, на проде — «разрешено» или «на одобрении»; администратор видит версию в очереди с голосами и словарями, модератор — нет; после одобрения ниши черновик модератора пишется голосом её издания (предмет, аудитория, а не ИИ-издание); слов «v1», «v2», «тень» на экране нет; прокрутки вбок нет |
| M-D2-02 | Запрещённая и ограниченная тема: ввести ограниченную формулировку, затем запрещённую (синтетика, см. выше); «Оспорить решение» с комментарием; администратор отвечает «Отказ верен», на другом отказе — «Отказ ошибочен»; одобряет ограниченную тему с условием из списка «Условия одобрения»; ещё четыре отказа за сутки; в справочник тем плана v1 записать рубрику с запрещённой формулировкой и «Сохранить план» | стенд | ограниченная — «на одобрении» с причиной и условиями, категория запрещённой темы «на одобрении» не называется; отказ — категория, причина и номер решения, слов ввода нет; спор — один на отказ, в списке споров с состоянием; «Отказ ошибочен» возвращает тот же текст «на одобрении», у окончательных категорий есть только «Отказ верен»; условие одобрения видно на карточке темы; пятый отказ за сутки — строка паузы с её концом вместо поля ввода (`409 topic_input_paused`), ввод администратора не приостанавливается; рубрика v1 не сохраняется — `422 topic_refused` с номером темы, категорией и номером решения; в журнале «Доступ» — `topic_disputed`, `topic_dispute_decided`, `topic_brief_decided`, `topic_input_paused` без слов ввода |
| M-D2-03 | Каталог: первая сборка и окно. Тема разрешена или одобрена — на её карточке «Источники»; дождаться сборки; открыть окно ниши; администратор открывает каталог служебной учётной записи через выбор владельца; RU и EN, 1280 и 320 px | прод, тень | первая сборка в тестовом режиме начинается сама: «Каталог собирается…» с полосой, отправлен ли поиск сайтов, сколько источников ещё проверяется; затем «Каталог собран», число источников с лентой, без неё и с перебоями, занято N из 40; строка источника — имя, адрес, язык, «Почему», состояние словами («Лента», «Без ленты», «Перебои», «Проверяется») и последняя запись ленты; цена сборки «до N ₽» и кто платит — платформа; расход сборки во вкладке «Расходы» администратора за день не больше показанной цены; ожидание называет причину (курс доллара, дневной лимит, устаревшие реестры, тема ждёт проверки) и не висит часами в «собирается»; ссылки источников — только http(s), в новой вкладке |
| M-D2-04 | Тень вслепую с разметкой: на следующий день после прогона тени открыть стол даты черновика → «Сравнение подборов»; отметить каждый источник обоих подборов и поставить оценку; день служебной учётной записи — администратор через выбор владельца; сводка G-S3 — `GET /api/admin/discovery/shadow?from=…&to=…` из консоли кабинета (§13.1) | прод, тень | подборы «А» и «Б» в случайном порядке; чей какой, выдержки и цены до оценки нет ни на экране, ни в ответе сервиса (DevTools → **Network**); источник из обоих подборов отмечается один раз; оценка открывается, когда отмечено всё, — с подтверждением, один раз, после неё отметки не меняются; после оценки подборы названы, видны выдержки источников поиска и цена поиска дня с плательщиком; прогон без пула — строка «Поиск по описанию темы в этот день не собрал подбор. Черновик собран как обычно.»; день без черновика v1 — один подбор, оценки нет; черновиков из пула нет, публикации в каналы не появились (I-D5); сводка — P@k, покрытие разметкой, знаковый тест и пороги шлюза |
| M-D2-05 | `live` и источник в черновике: владелец в `live` открывает черновик дня из поиска → раздел «Источники»; отмечает источник «Не по теме…» с причиной, затем «Отменить»; «Исключить сайт…» для темы, затем возвращает сайт в окне каталога; у источника «вне каталога» — «Добавить в каталог»; «Перегенерировать без них»; «Перегенерировать»; «Редактура ещё раз»; одобряет | прод, `live` | у источника — «сайт · давность · язык», «ещё N источников о том же», «Почему: …» без чисел формулы и слов модели; шесть причин, на месте отметки — «Отмечено: … · Отменить», отметка видна на всех версиях черновика; «Исключить сайт…» спрашивает подтверждение с областью; «Перегенерировать без них» появляется, когда есть отмеченные: новая версия без них и без исключённого сайта, места заняты следующими из подбора; ни перегенерация, ни «Перегенерировать без них» не добавляют строк поиска во «Расходы» — только генерацию, на счёт владельца; «Сводка дня» говорит словами «Поиск по теме: в посте N из K …»; одобренный пост выходит по расписанию с пометками уровня P |
| M-D2-06 | Тонкий день: узкая тема в `live`, день, когда подходящих меньше трёх; затем день, когда их от трёх до `k − 1`; на тонком дне — «Собрать черновик дня», «Собрать всё равно», на следующем таком дне — «Искать заново»; день без подбора — «Собрать черновик дня»; у администратора в `live` — тонкий день темы ИИ | прод, `live` | тонкий день: черновика нет, в очереди и на «Контроле выпуска» — «Черновик дня не собран: по теме «…» нашлось подходящих новостей — N из нужных 3» с кнопками; «Собрать черновик дня» отказывает с причиной; «Собрать всё равно» — черновик с баннером «Черновик собран из того, что нашлось…», второй раз за сутки — отказ; «Искать заново» — «Ищем заново — черновик появится к …», не больше двух в сутки; короткий выпуск — баннер «Сегодня по теме мало новостей: нашлось N из K. …» и чип в очереди, материалов других тем нет; день без подбора — под кнопкой цена быстрого поиска «до N ₽» и кто платит, до нажатия; тонкий день темы ИИ администратора — пост дня по v1 с причиной «Поиск по описанию темы не собрал подбор…» (У-21) |
| M-D2-07 | Изоляция в двух браузерах: администратор и модератор одновременно, у обоих бриф и каталог; модератор подставляет в адрес и тело запросов чужие `topic_slug`, `run_id`, `comparison_id`, `draft_id`, `mark_id` и `source_id`, открывает `/api/admin/discovery/queue`; ops-токен — на `/api/admin/discovery/modes` | стенд | чужое — `404 not_found`, не `403`; маршрут администратора модератору — `403` с событием отказа в журнале; ops-токену — `403` (именная сессия обязательна); администратор видит чужое только выбором владельца (`?owner=`), в «Все владельцы (обзор)» окна темы и каталога не открываются; «Расходы» и «Дневные лимиты поиска» у каждого свои |
| M-D2-08 | Откат по ступеням (§12.5) в день прогона тени: ступень 1 — режим владельца `off` до среза и обратно; затем `off` через срез; ступень 2 — выключатель администратора; ступень 3 — `DISCOVERY_ENABLED=false` и пересоздание `api`; после каждой — `/readyz` и `ops_check --logs`; возврат в обратном порядке | прод, тень — служебная учётная запись; ступень 4 (образ) — только стенд | ступень 1 до среза — прогон встаёт и продолжается после возврата; прогон, застигнутый срезом в `off`, — `failed`, день по v1; ступени 2–3 — новые платные шаги не начинаются, маршруты v2 на ступени 3 — `discovery_disabled`; на всех ступенях задание `discovery` досматривает оплаченные операции (в `ops_check` нет операций старше часа), чистит файл поиска (строка `discovery retention: …`) и синхронизирует реестры (`/readyz`: `registers` — `ok`); пост v1 дня и каналы не задеты |
| M-D2-09 | Правило остановки `live`: по запросу §13.1 «Правило остановки `live`» и разделу `discovery` ежедневной проверки найти каждый из четырёх признаков за неделю; перевести владельца в `shadow` маршрутом режима и вернуть | прод, `live` (только чтение и смена режима) | запрос печатает дни `live` с исходом лестницы и выпуски с отметками «не по теме»; дорогие выпуски — строки `discovery` ежедневной проверки; после `shadow` следующий день владельца пишется по v1, прогон идёт за счёт платформы; смена режима — событие `discovery_mode_set` в журнале |
| M-D2-10 | Прогон дня в тени: день служебной учётной записи (её время публикации — не в окне администратора); журнал контейнера с 00:05; перезапуск `api` между отправкой и срезом этого прогона — вне окна `G − 75 … G` администратора; на следующий день — сверка §13.1 | прод, тень | строки `discovery run …: claimed` после 00:05, запросы `site:` за 3 часа до окна черновика, план — в `G − 60`, срез — в `G − 10` с `ready` или `partial` и числом кандидатов; после перезапуска операции прогона не отправлены второй раз (по `discovery_operations` прогона — те же строки, без новых), прогон дорезан в срок; плательщик строк прогона — платформа, цена — в потолке прогона тени; в `/readyz` — `discovery.runs`; черновик дня владельца — по v1, как без поиска |
| M-D2-11 | Каталог: действия владельца. «Добавить свой»: сайт, раздел, адрес ленты (`…/rss.xml`), ссылка на статью, мусор, сайт из реестра, `vk.com`; одиннадцатое добавление за сутки; сорок первое место; «Не подходит» и «Вернуть в каталог»; пересборка после «Не подходит»; «Исключить сайт…» для темы и для всей ниши, «Вернуть» | стенд (окно и отказы); прод, тень — исключение в следующем прогоне | лента — первая проверка источника, ссылка на статью добавляет её сайт, мусор и сайт из реестра — отказ под полем без красного окна; одиннадцатое добавление и сорок первое место — кнопка выключена с причиной; «Вернуть в каталог» — одно из добавлений суток; пересборка «Не подходит» не возвращает; исключённый сайт — в «Исключённых сайтах» с областью и «Вернуть»; на проде — в следующем прогоне темы (ниши — всех тем) его источников нет |
| M-D2-12 | Каталог: пересборка и цена. Правка примеров источников, географии или языков на карточке темы → «Пересборка каталога»: цена «до N ₽», подтверждение; ещё одна пересборка в те же сутки; на стенде — между показом цены и подтверждением ввести во вкладке «Расходы» новую ставку пары плана; в `live` — первая сборка | стенд; прод, тень — сумма | пересборка доступна только после такой правки и называет цену — верхнюю границу — и плательщика; подтверждение с той же ценой; в «Расходах» сумма сборки не больше `N`; сборка сверх двух за сутки (первая сборка в счёте) — отказ с причиной; новая ставка — «цена изменилась» и новая цена, без трат; в `live` первая сборка ждёт подтверждения: «Собрать каталог — до N ₽» |
| M-D2-13 | Уровень P: на стенде — синтетические записи реестров (вымышленные имя организации, имя человека и домен, как в `tests/test_policy_level_p.py`); пост, который их называет, и пост с источником на исключённом домене; администратор решает спорное совпадение — «Это он/она — поставить пометку» и «Совпадение имён — без пометки»; модератор правит предложение с именем; на проде — панель «Проверка упоминаний» администратора | стенд; прод — только чтение | организация в два слова и больше — пометка сразу во всех копиях: сайт RU и EN, витрина канала, `/news/…`, `/digest/…`, лента Дзена, сообщение MAX и Telegram служебной строкой; имя человека и название из одного слова — строка «Упоминания в тексте ждут проверки администратором (N)…», «Одобрить» нет, сервер — `409 mentions_pending`; после «поставить пометку» — пометка во всех копиях, после «без пометки» — нет, правка предложения возвращает проверку; источник на исключённом адресе — «Одобрить» нет, `409 material_source_excluded`; адаптированная версия, назвавшая спорное имя без решения, не уходит — публикация «ошибка» с текстом «уровень P: …» без повтора (`07-surfaces.ru.md` §8); правкой текста пометку не снять |
| M-D2-14 | Отказ издателя: сайт стоит в каталогах двух владельцев и в «Источниках дня» модератора; маршрут §10.3 с `"dry_run": true`, затем без него; повтор; публичный суффикс; без `note` | стенд; на проде — только по письму, проверки шага 3 §10.3 | `dry_run` называет, сколько текстов, кандидатов, лент и источников ушло бы, и ничего не меняет; отказ — источники сайта в обоих каталогах «Издатель отказался», файл поиска их больше не держит, день v1 ленту сайта не запрашивает; событие `publisher_refused`; повтор — `already: true`; суффикс — `422 catalog_address_invalid`; без `note` — `422 comment_required` |
| M-D2-15 | v1.5: администратор в «Контроле выпуска» → «Источники дня» задаёт модератору свои ленты (одна неверная строка, затем верный список), сохраняет, затем «Вернуть общий список»; включает модератору «Добирать день материалами про ИИ…»; модератор открывает ту же карточку и маршрут | стенд; прод — пилот (Р-Д41) | неверный список не сохраняется, под полем — номер строки и причина; день модератора — проход планировщика, «Собрать черновик дня», `/ops/ingest` — читает только его ленты, без своего списка — общий `RSS_URLS`; у модератора добор про ИИ выключен, пока администратор его не включит: в тихий день — меньше источников и причина в сводке дня; модератору карточки нет, маршрут — `403` |

| Сценарий | Дата | Кто | Результат | Доказательство |
|---|---|---|---|---|
| M-D2-01 | | | | |
| M-D2-02 | | | | |
| M-D2-03 | | | | |
| M-D2-04 | | | | |
| M-D2-05 | | | | |
| M-D2-06 | | | | |
| M-D2-07 | | | | |
| M-D2-08 | | | | |
| M-D2-09 | | | | |
| M-D2-10 | | | | |
| M-D2-11 | | | | |
| M-D2-12 | | | | |
| M-D2-13 | | | | |
| M-D2-14 | | | | |
| M-D2-15 | | | | |
