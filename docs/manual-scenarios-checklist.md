# Manual Scenarios Checklist

Status: pending manual execution.

Do not mark an item complete without saving the listed evidence. Commands assume the service is running on `127.0.0.1:8000`, `.env` contains `MODERATOR_TOKEN=change-me-token`, and a bash-compatible shell is opened at repository root.

## Common setup

```bash
export BASE_URL=http://127.0.0.1:8000
export MODERATOR_TOKEN=change-me-token
curl -i "$BASE_URL/api/public/posts/latest"
pytest -q tests/test_calendar_logic.py tests/test_dedup.py tests/test_state_machine.py tests/test_integration_pipeline.py tests/test_scheduler_tick.py tests/test_moderation_api_auth.py tests/test_moderation_idempotency.py tests/test_edge_cases.py tests/test_local_demo_content.py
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
  4. Expect the second tick action `daily_published`. If the first action is `waiting_publish_time`, the precondition was not met; do not mark complete.

- [ ] `rejected`
  1. Create and reject a fresh draft:
     ```bash
     INGEST_JSON=$(curl -sS -X POST "$BASE_URL/ops/ingest" -H "X-Moderator-Token: $MODERATOR_TOKEN")
     DRAFT_ID=$(python -c "import json,sys; print(json.load(sys.stdin)['draft_id'])" <<<"$INGEST_JSON")
     curl -sS -X POST "$BASE_URL/api/moderation/$DRAFT_ID/reject" -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json" -d '{"request_id":"manual-rejected-1","comment_text":"manual scenario"}'
     curl -sS "$BASE_URL/moderation/drafts?state=skipped" -H "X-Moderator-Token: $MODERATOR_TOKEN"
     curl -sS "$BASE_URL/api/moderation/$DRAFT_ID/events" -H "X-Moderator-Token: $MODERATOR_TOKEN"
     ```
  2. Verify final state `skipped` and a `reject` event.

- [ ] `expired_sla`
  1. Create a fresh draft, set its deadline in the past, and run a tick:
     ```bash
     INGEST_JSON=$(curl -sS -X POST "$BASE_URL/ops/ingest" -H "X-Moderator-Token: $MODERATOR_TOKEN")
     DRAFT_ID=$(python -c "import json,sys; print(json.load(sys.stdin)['draft_id'])" <<<"$INGEST_JSON")
     python -c "import sqlite3,sys; c=sqlite3.connect('data/service.sqlite3'); c.execute(\"update post_drafts set moderation_deadline_at='2000-01-01T00:00:00' where draft_id=?\",(sys.argv[1],)); c.commit(); c.close()" "$DRAFT_ID"
     curl -sS -X POST "$BASE_URL/ops/scheduler/tick" -H "X-Moderator-Token: $MODERATOR_TOKEN"
     python -c "import sqlite3,sys; c=sqlite3.connect('data/service.sqlite3'); print(c.execute('select state,skip_reason from post_drafts where draft_id=?',(sys.argv[1],)).fetchone()); c.close()" "$DRAFT_ID"
     ```
  2. Verify `skipped` with `moderation SLA expired` (the internal transition is `expired_sla -> skipped`).

- [ ] `image_fail`
  1. Create a draft, force its image to `NULL`, approve it, then use the explicit local publish override:
     ```bash
     INGEST_JSON=$(curl -sS -X POST "$BASE_URL/ops/ingest" -H "X-Moderator-Token: $MODERATOR_TOKEN")
     DRAFT_ID=$(python -c "import json,sys; print(json.load(sys.stdin)['draft_id'])" <<<"$INGEST_JSON")
     python -c "import sqlite3,sys; c=sqlite3.connect('data/service.sqlite3'); c.execute('update post_drafts set image_url=NULL where draft_id=?',(sys.argv[1],)); c.commit(); c.close()" "$DRAFT_ID"
     curl -sS -X POST "$BASE_URL/api/moderation/$DRAFT_ID/approve" -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json" -d '{"request_id":"manual-image-fail-1"}'
     curl -sS -X POST "$BASE_URL/ops/publish-approved" -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json" -d "{\"draft_id\":\"$DRAFT_ID\"}"
     python -c "import sqlite3,sys; c=sqlite3.connect('data/service.sqlite3'); print(c.execute('select state,skip_reason from post_drafts where draft_id=?',(sys.argv[1],)).fetchone()); c.close()" "$DRAFT_ID"
     ```
  2. Verify `skipped` with `image missing`. `/ops/publish-approved` is an immediate manual local override and does not enforce `PUBLISH_TIME`.

- [ ] `regenerate` Stage 1 limitation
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
  2. Verify the child is `awaiting_moderation` and copies content, image, links, and deadline. This is not true provider regeneration.

- [ ] public post/digest and pipeline routes
  ```bash
  curl -i "$BASE_URL/api/public/posts/latest"
  curl -i "$BASE_URL/api/public/posts/1"
  curl -i "$BASE_URL/api/public/digest/latest"
  curl -i "$BASE_URL/api/public/digest/2026-08-16"
  curl -i "$BASE_URL/api/pipeline/status/latest" -H "X-Moderator-Token: $MODERATOR_TOKEN"
  curl -i "$BASE_URL/api/pipeline/status/manual-run-id" -H "X-Moderator-Token: $MODERATOR_TOKEN"
  ```
  A `404` for an absent numeric post ID or digest key is valid. Verify the pipeline response echoes `manual-run-id`; remember that Stage 1 still reports the newest draft rather than a persisted run with that ID.

- [ ] article review, source footer, and LLM image-prompt chain
  1. Publish a post produced from at least two source articles.
  2. Verify `body_ru` is a coherent review of source facts and trends, not a list of URLs or disconnected cards.
  3. Verify every used URL is present in `source_links` and rendered after the article under `Статьи-источники`.
  4. Capture provider requests or test doubles proving two separate text-LLM calls: source articles → `body_ru`, then `body_ru` + dedicated image system prompt → `image_prompt`.
  5. Verify the exact result of the second call is supplied to YandexART.

  The offline local image provider does not prove steps 4–5. Run this scenario with `CONTENT_PROVIDER=deepseek|gigachat` and `IMAGE_PROVIDER=yandexart`, and capture/test-double both text calls plus the exact prompt supplied to YandexART.

Evidence to capture per scenario:

- API request/response payloads.
- UI state/screens from `http://127.0.0.1:8000/` for the same scenario (with moderator login via `/api/auth/login`).
- Final `post_drafts.state`.
- Related `moderation_events` rows.
- Timestamp/timezone and relevant `.env` values (`PUBLISH_TIME`, `TIMEZONE`, `SCHEDULER_ENABLED`) for scheduler scenarios.
