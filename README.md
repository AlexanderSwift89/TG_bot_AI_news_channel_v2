# AI News Web Service (Stage 1 MVP)

Local-first implementation of OpenSpec change `ai-news-web-service-v1`.

The repository now provides a **single integrated service**:
- Backend API (FastAPI)
- Embedded Web UI served by the same FastAPI app
- Shared SQLite storage (`data/service.sqlite3`)

## Run locally

```bash
cp .env.example .env
pip install -U pip
pip install .[dev]
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

## Local URLs

- Web UI: `http://127.0.0.1:8000/`
- Public feed API: `GET http://127.0.0.1:8000/feed`
- OpenAPI docs: `http://127.0.0.1:8000/docs`

## Main API endpoints

- `GET /feed` - public published feed.
- `GET /moderation/drafts` - moderation queue/list (requires `X-Moderator-Token`).
- `GET /moderation/events/{draft_id}` - moderation history for draft (requires token).
- `POST /moderation/decision` - `approve|reject|regenerate` decision (requires token).
- `POST /ops/ingest` - manual ingest trigger (requires token).
- `POST /ops/publish-approved` - publish a specific approved draft (requires token).
- `POST /ops/scheduler/tick` - run one scheduler tick (requires token).

## Core flow

1. Ingestion and normalization of source news.
2. Deduplication and quota-aware selection.
3. Draft generation with mandatory image.
4. Moderation gate with SLA and idempotent decisions.
5. Publication and audit persistence in SQLite.

## Notes

- `openspec/specs/stage_1/service-architecture/web-mockup-stage1/index.html` remains a design artifact.
- Runtime UI is served from `app/static/index.html` and uses live API data.
