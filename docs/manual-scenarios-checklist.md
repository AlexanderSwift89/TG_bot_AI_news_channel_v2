# Manual Scenarios Checklist

Status: pending manual execution.

Do not mark an item complete without saving the listed evidence. Commands assume the service is running on `127.0.0.1:8000`, `.env` contains `MODERATOR_TOKEN=change-me-token`, and a bash-compatible shell is opened at repository root.

## Common setup

```bash
export BASE_URL=http://127.0.0.1:8000
export MODERATOR_TOKEN=change-me-token
curl -i "$BASE_URL/api/public/posts/latest"
pytest -q tests/test_calendar_logic.py tests/test_dedup.py tests/test_state_machine.py tests/test_integration_pipeline.py tests/test_scheduler_tick.py tests/test_manual_draft_generation.py tests/test_moderation_api_auth.py tests/test_moderation_idempotency.py tests/test_edge_cases.py tests/test_local_demo_content.py tests/test_publication_archive.py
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
  1. Run ingest/regenerate with a test double that returns `None` from YandexART.
  2. Verify the operation fails with `image generation failed: draft requires cover image`.
  3. Verify no incomplete child draft is saved and the parent keeps its previous state.
  4. For a legacy approved row with `image_url=NULL`, restore the provider and call publish. Verify YandexART is polled through `https://llm.api.cloud.yandex.net/operations/{id}`, `image_url` is persisted, and publication succeeds. On provider failure verify `metadata_json.image_generation_error` is visible in UI.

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
  2. Verify the child is `awaiting_moderation`, has a new 900–1400 character body and a non-empty image, while the parent becomes `superseded`.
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
  2. Verify `body_ru` is a coherent 900–1400 character review of source facts and trends.
  3. Verify every source is `{title, url}` and rendered as a numbered article-title hyperlink under `Статьи-источники`.
  4. Verify neither API payload nor rendered text contains model Markdown markers such as `**text**`, `__text__`, headings prefixed with `#`, or backticks; paragraphs and short subheadings remain readable.
  5. Capture provider requests or test doubles proving two separate text-LLM calls: source articles → `body_ru`, then `body_ru` + dedicated image system prompt → `image_prompt`.
  6. Verify the exact result of the second call is supplied to YandexART.

  The offline local image provider does not prove steps 4–5. Run this scenario with `CONTENT_PROVIDER=deepseek|gigachat` and `IMAGE_PROVIDER=yandexart`, and capture/test-double both text calls plus the exact prompt supplied to YandexART.

Evidence to capture per scenario:

- API request/response payloads.
- UI state/screens from `http://127.0.0.1:8000/` for the same scenario (with moderator login via `/api/auth/login`).
- Final `post_drafts.state`.
- Related `moderation_events` rows.
- Timestamp/timezone and relevant `.env` values (`PUBLISH_TIME`, `TIMEZONE`, `SCHEDULER_ENABLED`) for scheduler scenarios.
