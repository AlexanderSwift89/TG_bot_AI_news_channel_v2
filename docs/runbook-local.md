# Local Runbook and Diagnostics

This runbook describes full local setup, launch, verification, and diagnostics for `ai-news-web-service` Stage 1 MVP.

Service defaults:
- Web UI: `http://127.0.0.1:8000/`
- API host: `http://127.0.0.1:8000`
- Main endpoints: `GET /feed`, `POST /moderation/decision`, `POST /ops/publish-approved`
- Local DB: `data/service.sqlite3` (SQLite)

---

## 1) Prerequisites

Required:
- Python `3.11+`
- `pip`
- `git`

Optional (for container scenario):
- Docker Desktop (or Docker Engine)
- Docker Compose plugin (`docker compose`)

Quick checks:

```bash
python --version
pip --version
docker --version
docker compose version
```

---

## 2) Project bootstrap

From repository root:

```bash
cp .env.example .env
pip install -U pip
pip install .[dev]
```

If `cp` is unavailable in your shell (Windows terminal variations), create `.env` manually from `.env.example`.

---

## 3) Configure `.env` (minimum for local work)

The service loads env vars from `.env` automatically (`pydantic-settings`).

Minimum recommended values:

```dotenv
MODERATOR_TOKEN=local-dev-token-123
RSS_URLS=["https://example.com/rss","https://example.org/rss"]
GNEWS_API_KEY=
SQLITE_PATH=data/service.sqlite3
```

Notes:
- `MODERATOR_TOKEN` is required for `POST /moderation/decision`.
- `RSS_URLS` must be valid JSON-like list syntax.
- If `GNEWS_API_KEY` is empty, GNews ingestion returns no items (expected in local stub mode).
- `PUBLISH_TIME` must be `HH:MM`.
- `RU_RATIO + EN_RATIO` must equal `1.0`.
- Keep `IMAGE_REQUIRED=true` and `POST_WITHOUT_IMAGE_ALLOWED=false` unless intentionally testing edge cases.

### 3.1 Real external profile (sources + provider connectivity)

Use this profile when you need a realistic local verification with external sources and real provider API calls.

```dotenv
MODERATOR_TOKEN=local-dev-token-123
RSS_URLS=["https://lenta.ru/rss/news","https://habr.com/ru/rss/news/?fl=ru","https://rss.nytimes.com/services/xml/rss/nyt/Technology.xml"]
GNEWS_API_KEY=<REAL_GNEWS_API_KEY>
DEEPSEEK_API_KEY=<REAL_DEEPSEEK_API_KEY>
GIGACHAT_API_KEY=<REAL_GIGACHAT_API_KEY_OR_GATEWAY_TOKEN>
YANDEX_ART_API_KEY=<REAL_YANDEX_ART_API_KEY_OR_GATEWAY_TOKEN>
YANDEX_ART_FOLDER_ID=<REAL_YANDEX_FOLDER_ID>
SOURCE_PROVIDER=real
CONTENT_PROVIDER=auto
IMAGE_PROVIDER=auto
SCHEDULER_ENABLED=true
```

Important:
- Real providers are enabled when `SOURCE_PROVIDER`, `CONTENT_PROVIDER`, and `IMAGE_PROVIDER` are `auto`/real provider values and required API credentials are present.
- `CONTENT_PROVIDER=auto` prefers DeepSeek, then GigaChat, then local fallback.
- `IMAGE_PROVIDER=auto` prefers YandexART, then local fallback.
- Real publication in local mode means: draft approved and published, then visible through `GET /feed` and on the local web site.

### 3.2 Real provider smoke checks (outside app stubs)

Run these checks from the same machine where the local app/web are running.

DeepSeek (chat completion):

```bash
curl -sS https://api.deepseek.com/v1/chat/completions \
  -H "Authorization: Bearer $DEEPSEEK_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"deepseek-chat","messages":[{"role":"user","content":"Return exactly: OK-DEEPSEEK"}],"temperature":0}' 
```

GigaChat (chat completion):

```bash
curl -sS https://gigachat.devices.sberbank.ru/api/v1/chat/completions \
  -H "Authorization: Bearer <GIGACHAT_ACCESS_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"model":"GigaChat-2-Max","messages":[{"role":"user","content":"Return exactly: OK-GIGACHAT"}],"temperature":0}'
```

YandexART (async image generation):
- set `YANDEX_ART_FOLDER_ID`;
- run one request via app flow (section 7), then verify generated `image_url` in DB/feed.
- If your account uses operation polling, save operation ID from provider response/logs.

### 3.3 Scheduler setup for full local run

Enable scheduler in `.env`:

```dotenv
SCHEDULER_ENABLED=true
SCHEDULER_INTERVAL_SECONDS=30
SCHEDULER_AUTO_PUBLISH_APPROVED=true
```

Behavior:
- Mon-Fri: scheduler prepares daily draft for current date, then publishes once moderation state becomes `approved`.
- Sat: skip day.
- Sun: builds weekly digest from the latest Mon-Fri published days.

---

## 4) Launch path A: local Python process (recommended for dev)

Run API with autoreload:

```bash
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Expected startup outcome:
- Uvicorn starts without `Settings` validation errors.
- `data/service.sqlite3` is created automatically if missing.
- Schema tables are auto-created at startup.
- Web UI becomes available at `http://127.0.0.1:8000/`.

Stop process with `Ctrl+C`.

---

## 5) Launch path B: Docker Compose

Build and start:

```bash
docker compose up --build -d
docker compose logs -f ai-news-web-service
```

Stop:

```bash
docker compose down
```

DB persistence check:
1. Start container and hit API once.
2. Stop container: `docker compose down`.
3. Verify file exists on host: `data/service.sqlite3`.
4. Start again: `docker compose up -d`.
5. Confirm previous DB state still present.

---

## 6) API smoke checks

### 6.0 Web UI availability

```bash
curl -i http://127.0.0.1:8000/
```

Expected: `200 OK` and HTML response.

### 6.1 Basic availability

```bash
curl -i http://127.0.0.1:8000/feed
```

Expected: `200 OK` and JSON with `items` array.

### 6.2 Moderation endpoint auth behavior

Without token:

```bash
curl -i -X POST http://127.0.0.1:8000/moderation/decision \
  -H "Content-Type: application/json" \
  -d '{"draft_id":"x","request_id":"x","action":"approve"}'
```

Expected: `401 Unauthorized`.

With token (format check only; may still fail with `draft not found` if ID does not exist):

```bash
curl -i -X POST http://127.0.0.1:8000/moderation/decision \
  -H "Content-Type: application/json" \
  -H "X-Moderator-Token: local-dev-token-123" \
  -d '{"draft_id":"non-existent","request_id":"req-1","action":"approve"}'
```

Expected: `400` with `draft not found` (this means auth is correct).

### 6.3 Ops endpoints (manual trigger for real run)

Create draft from real sources through API:

```bash
curl -sS -X POST http://127.0.0.1:8000/ops/ingest \
  -H "X-Moderator-Token: local-dev-token-123"
```

Run one scheduler tick manually:

```bash
curl -sS -X POST http://127.0.0.1:8000/ops/scheduler/tick \
  -H "X-Moderator-Token: local-dev-token-123"
```

---

## 7) End-to-end local scenario with real sources and real publication (ingest -> moderate -> publish -> feed)

Use API/manual tick so the same path is used as in server runtime.

### 7.1 Create draft from sources

```bash
curl -sS -X POST http://127.0.0.1:8000/ops/ingest \
  -H "X-Moderator-Token: local-dev-token-123"
```

Expected:
- Response contains `draft_id`.
- State is `awaiting_moderation`.

Save the printed `draft_id` for next steps.

### 7.2 Approve draft via API

```bash
curl -sS -X POST http://127.0.0.1:8000/moderation/decision \
  -H "Content-Type: application/json" \
  -H "X-Moderator-Token: local-dev-token-123" \
  -d '{"draft_id":"<DRAFT_ID>","request_id":"req-approve-1","action":"approve"}'
```

Expected state in response: `approved`.

### 7.3 Publish approved draft

```bash
curl -sS -X POST http://127.0.0.1:8000/ops/publish-approved \
  -H "Content-Type: application/json" \
  -H "X-Moderator-Token: local-dev-token-123" \
  -d '{"draft_id":"<DRAFT_ID>"}'
```

Expected: response state is `published`.

### 7.4 Verify in public feed

```bash
curl -sS http://127.0.0.1:8000/feed
```

Expected: new item exists in `items` with `body_ru` and `image_url`.

### 7.5 Verify publication in local web site

Open `http://127.0.0.1:8000/` and make sure the same post is visible there (not only in API response).

Minimum check:
1. Refresh the web page after section 7.4.
2. Confirm the published post text is present.
3. Confirm source links and image are rendered.
4. If UI and `/feed` diverge, capture both outputs and treat as publication regression.
5. Verify generated text is not template-like and image URL is not `https://images.local/ai-news-mvp.png`.

### 7.6 Moderation checks through integrated UI

1. In UI, paste `X-Moderator-Token` and click save.
2. Open **Moderation** tab and load `awaiting_moderation` drafts.
3. Select a draft and execute `Approve`/`Reject`/`Regenerate`.
4. Confirm state and moderation events update in UI and API responses.

---

## 8) Local test suite (recommended before commits)

Run all tests:

```bash
pytest -q
```

Run focused tests:

```bash
pytest -q tests/test_integration_pipeline.py
pytest -q tests/test_moderation_api_auth.py
pytest -q tests/test_moderation_idempotency.py
```

---

## 9) Database diagnostics

### 9.1 Quick table counts via Python (cross-platform)

```bash
python -c "import sqlite3; c=sqlite3.connect('data/service.sqlite3'); \
print('news_raw', c.execute('select count(*) from news_raw').fetchone()[0]); \
print('news_normalized', c.execute('select count(*) from news_normalized').fetchone()[0]); \
print('post_drafts', c.execute('select count(*) from post_drafts').fetchone()[0]); \
print('moderation_events', c.execute('select count(*) from moderation_events').fetchone()[0]); \
print('published_posts', c.execute('select count(*) from published_posts').fetchone()[0]); c.close()"
```

### 9.2 Inspect latest draft states

```bash
python -c "import sqlite3; c=sqlite3.connect('data/service.sqlite3'); \
rows=c.execute('select draft_id,state,skip_reason,moderation_deadline_at from post_drafts order by created_at desc limit 10').fetchall(); \
print(*rows, sep='\n'); c.close()"
```

What to check:
- Stuck in `awaiting_moderation` beyond SLA.
- `skipped` with meaningful `skip_reason`.
- Increasing `regenerate_attempts` when using regenerate flow.

---

## 10) Troubleshooting guide

### Startup fails with config validation

Symptoms:
- App exits immediately with `ValueError` from settings.

Checks:
- `PUBLISH_TIME` must be `HH:MM` in 24h format.
- `TIMEZONE` must be valid IANA zone (example: `Europe/Moscow`).
- `RU_RATIO + EN_RATIO == 1.0`.
- `MODERATOR_TOKEN` length is at least 8 chars.
- `POST_WITHOUT_IMAGE_ALLOWED` cannot be `true` when `IMAGE_REQUIRED=true`.

### Feed stays empty

Likely causes:
- No draft was created.
- Draft not approved/published.

Verify:
1. Run ingest step from section 7.1.
2. Confirm draft appears in `post_drafts`.
3. Approve and publish explicitly (sections 7.2-7.3).
4. Re-check provider smoke checks from section 3.2 if your scenario requires real external providers.

### Browser shows plain JSON instead of layout

Cause:
- `/feed` is an API endpoint and intentionally returns JSON.

Fix:
- Open the integrated Web UI at `http://127.0.0.1:8000/` for rendered layout.

### Moderation call returns `401`

Cause:
- Wrong or missing `X-Moderator-Token`.

Fix:
- Ensure token in request equals `MODERATOR_TOKEN` in `.env`.
- Restart service after `.env` changes.

### Moderation call returns `draft not found`

Cause:
- Invalid `draft_id` or draft was never created in current DB.

Fix:
- Re-run draft creation and use fresh `draft_id`.

### Duplicate moderation request behavior

`request_id` in `moderation_events` is unique by design.
- Re-sending same `request_id` is idempotent and should not duplicate event rows.

### Docker starts but API is unreachable

Checks:
- `docker compose ps`
- `docker compose logs ai-news-web-service`
- Port binding `8000:8000` is not occupied by another process.

---

## 11) Reset local state

Use when you need a clean DB:

```bash
rm -f data/service.sqlite3
```

Then restart app/container to recreate schema.

For container cleanup including orphaned resources:

```bash
docker compose down --remove-orphans
```

---

## 12) Ready-to-ship local checklist

Before pushing changes:
1. Service starts without config errors.
2. `GET /` and `GET /feed` respond `200`.
3. End-to-end scenario from section 7 succeeds.
4. DB persistence verified for your run mode.
5. `pytest -q` passes locally.
6. Real-provider checks done for DeepSeek, GigaChat, and YandexART (section 3.2), with saved request/operation IDs.
