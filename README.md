# AI News Desk (Stage 1 MVP)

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
- Current week API: `GET http://127.0.0.1:8000/api/public/weeks/current`
- OpenAPI docs: `http://127.0.0.1:8000/docs` (disabled in production)

The local profile keeps demo moderator access enabled. Production settings,
separate REG.RU static hosting, Yandex Cloud container requirements, password
hash generation, and local/external-integration parity are documented in
[`docs/deployment/`](docs/deployment/README.md).

## Delivery and operations

- [`docs/runbook-local.ru.md`](docs/runbook-local.ru.md) — complete local run,
  external-provider checks, functional flow, and troubleshooting.
- [`docs/manual-scenarios-checklist.md`](docs/manual-scenarios-checklist.md) —
  manual QA scenarios whose evidence cannot be replaced by unit tests.
- [`docs/deployment/`](docs/deployment/README.md) — deployment directory:
  per-service UI walkthroughs for Yandex Cloud, REG.RU, content providers,
  GitHub, and production acceptance in the moderator console.
- [`docs/deployment/deployment-guide.ru.md`](docs/deployment/deployment-guide.ru.md) —
  Yandex Cloud VM, persistent SQLite disk, REG.RU SFTP, GitHub Environment,
  first deploy, backups, rollback, and incident diagnostics.

Production delivery uses a single API replica:

1. Pull requests run pytest, build the static frontend, and smoke-test the
   Docker image.
2. A successful `main` build publishes an immutable GHCR image tagged with the
   commit SHA.
3. GitHub Actions deploys the backend to Yandex Cloud over SSH and uploads the
   generated frontend to REG.RU over SFTP.

SQLite and the in-process scheduler do not support horizontal scaling. Do not
increase the API replica count until the service uses a shared database and a
durable single scheduler/worker.

### Search indexing

The REG.RU artifact includes `robots.txt`, `sitemap.xml`, canonical/Open Graph
metadata, Schema.org `WebSite` markup, and a PNG favicon (`/icon-192.png`,
256×256, linked as `rel="icon"`) for `https://ainewsdesk.ru/`. Google Search
does not accept SVG favicons in results; the 256×256 PNG and a 256×256 ICO
layer are the assets crawlers can show instead of the generic globe. The
deployment smoke test verifies the SEO files and the search favicon URLs.
Caddy returns a restrictive `robots.txt` and `X-Robots-Tag: noindex, nofollow`
for `https://api.ainewsdesk.ru`, so only the public frontend is indexable.

Stage 1 exposes the archive as a single client-rendered HTML page. The sitemap
therefore contains only the site root. Indexable per-publication pages require
stable frontend routes with server-rendered or pre-rendered HTML and are not
implemented in this stage.

## Main API endpoints

Canonical Stage 1 API:
- `POST /api/auth/login`, `POST /api/auth/logout` - moderator cookie session.
- `GET /api/auth/session` - current guest/moderator session state.
- `GET /api/public/posts/latest`, `GET /api/public/posts/{post_id}` - latest post or post by numeric ID.
- `GET /api/public/weeks/current`, `GET /api/public/weeks/{week_key}` - weekly archive page; `week_key` is the Sunday ISO date.
- `GET /api/public/digest/latest`, `GET /api/public/digest/{week_key}` - latest digest or digest by key.
- `GET /api/moderation/pending`, `GET /api/moderation/publications` - complete moderator work/publication history with backend-provided `allowed_actions`.
- `POST /api/moderation/generate` - create today's daily draft on demand instead of waiting for `PUBLISH_TIME`. Repeating the call is allowed: it writes a new version next to the previous one, returns its id in `previous_draft_id` and moves it to `superseded`. Body `{"allow_skipped_day": true}` also creates the draft on a day the calendar skips (Saturday). Returns `409` when the date carries no daily post and the flag was not sent, and `400` with the provider reason when generation fails.
- `POST /api/moderation/{draft_id}/approve`, `/reject`, `/regenerate`, `/regenerate-image`, `/reopen`, `/publish`, `/unpublish`, `/hide`, `/restore` - reversible manual lifecycle.
- `GET /api/moderation/digests`, `POST /api/moderation/digests/{week_key}/approve|publish|reject|unpublish|hide|restore|reopen|regenerate|regenerate-image` - Sunday digest workspace with the same reversible lifecycle as a daily post.
- `GET /api/moderation/providers`, `POST /api/moderation/providers` - read and change the networks used for generation. The body accepts `content_provider` (`auto|deepseek|gigachat|local`) and/or `image_provider` (`auto|yandexart|local`); at least one is required. Returns `422` for an unknown value, `409` for a provider whose API key is not configured.
- `GET /api/moderation/{draft_id}/events` - moderation history.
- `GET /api/moderation/{draft_id}/prompts` - content/image prompt audit log for a draft.
- `GET /api/pipeline/status/latest`, `GET /api/pipeline/status/{run_id}` - stage status. Stage 1 limitation: `run_id` is echoed, but status is reconstructed from the newest draft; runs are not persisted or looked up by ID.

Compatibility/operations endpoints: `GET /feed`, `GET /moderation/drafts`, `GET /moderation/events/{draft_id}`, `POST /moderation/decision`, `POST /ops/ingest`, `POST /ops/publish-approved`, and `POST /ops/scheduler/tick`. All moderation and ops calls accept the same `MODERATOR_TOKEN` via `X-Moderator-Token`; the example/default value is `change-me-token`.

## Core flow

1. Ingestion and normalization of source news.
2. LLM-first thematic selection for the day topic (with keyword fallback).
3. Deduplication and quota-aware selection.
4. RU article generation as one coherent summary/review of the selected source articles, not a link list.
5. `body_ru` is cleaned of model Markdown artifacts and enforced to 900–1400 characters; the UI safely renders editorial paragraphs and subheadings. Sources are stored as `{title, url}` and rendered as a numbered list of title hyperlinks.
6. Required target image flow: send the completed `body_ru` to DeepSeek or GigaChat with a dedicated image-prompt system instruction, then pass the returned prompt to YandexART.
7. Mandatory image generation before a complete draft is saved.
8. Reversible moderator lifecycle with unlimited regenerate; historical regeneration uses only the stored corpus for the publication's service-timezone calendar date.
9. Publication and audit persistence in SQLite. `unpublish` and `hide` retain the row; public APIs expose only `visibility=public`.
10. A partial unique index enforces one public daily post per `post_date`; publishing/restoring a replacement automatically unpublishes the previous public version.
11. Covers can be replaced on their own: `regenerate_image` reruns only the image flow over the unchanged `body_ru`, for both a daily draft and the Sunday digest.
12. Every draft and digest records the networks that actually produced it (`metadata_json.content_provider`, `metadata_json.image_provider`); the public subtitle credits them as `ИИ: DeepSeek/YandexART`.

## Generation providers

The moderator selects the networks in **Editorial desk -> Нейросети генерации** (top of the review-queue sidebar, right above **Generate today's draft**), without a redeploy or an `.env` change:

- Text (LLM): `Auto`, `DeepSeek`, `GigaChat`, `Local`.
- Image: `Auto`, `YandexART`, `Local`.

Behavior:
- `Auto` clears the override, so `CONTENT_PROVIDER` / `IMAGE_PROVIDER` from `.env` decide again (and `auto` there still falls back to the first provider with a configured key).
- A provider whose API key is missing is shown as `— ключ не настроен`, cannot be selected, and is rejected by the API with `409`. YandexART additionally requires `YANDEX_ART_FOLDER_ID`.
- The selection is stored in the `runtime_settings` table and survives a restart; the API keys themselves stay in `.env` and are never sent to the browser.
- The choice applies to the next generation of text and cover: **Generate today's draft**, `regenerate`, `regenerate_image`, the digest rebuild, and every scheduler tick.
- `content_provider`/`image_provider` in metadata record the provider that *actually* produced the content. If DeepSeek is selected but its call fails, generation falls back to the local writer and the post is credited `Local`, not `DeepSeek`.
- A digest whose cover was kept (not regenerated) keeps the provider that originally produced that cover.

The credit line is exposed as `generated_by` by the public post/digest APIs, the moderation queue, and the digest workspace, and is rendered in the subtitle of both the daily post and the weekly digest.

Stage 1 content behavior:
- `_generate_post_local()` produces a deterministic connected RU review without embedding source URLs; external providers produce the model-generated review.
- `SOURCE_PROVIDER=local` or `auto` with empty `RSS_URLS` and empty `GNEWS_API_KEY` uses the demo corpus. If `RSS_URLS` (or a GNews key) is set, the collector fetches current articles even under `local`/`auto`; `source_links` are unique article permalinks, not feed URLs. Duplicate canonical URLs and matching titles are dropped. `.env.example` ships the offline defaults.
- For YandexART, `ContentGenerator` performs a separate DeepSeek/GigaChat call over the complete `body_ru`, compacts the final positive prompt to the provider's 500-character limit, and passes it to the image provider. Async operations are polled at `https://llm.api.cloud.yandex.net/operations/{id}`. If a legacy draft has no image, approve/publish retries generation, persists the cover, and reports the provider error when recovery fails.
- The fully local image provider keeps a deterministic inline SVG cover (`data:image/svg+xml;base64,...`) so the offline development/test path remains visible in the UI.

`regenerate_image` is the narrow counterpart of `regenerate`: it keeps `draft_id`, `body_ru`, and `source_links` and only reruns the image flow (DeepSeek/GigaChat image prompt, then YandexART) over the unchanged text. It is available for every state that allows `regenerate`, does not change the draft state, and appends its prompts to `metadata_json.prompt_logs_json`. A provider failure keeps the previous cover, records `image_generation_error`, and is not written to `moderation_events`. When the draft already has a publication, its stored cover is updated too, so the public post and the draft never diverge.

`regenerate` creates a new content variant without an attempt limit. It reads `news_normalized` (or `news_raw` as fallback) for the original calendar date and never mixes in current live feeds. It requests a fresh cover; if the image provider temporarily fails and the parent already has a valid cover, the child safely inherits that cover and records `image_fallback`, `image_inherited_from`, and the provider error in metadata. Without either a generated or inherited cover, regeneration fails with the actual provider reason. An empty historical corpus is also a moderator-visible error. The parent becomes `superseded` only after the child is successfully created.

## Topic configuration

- Daily topics are configured in `.env` via `DAILY_TOPICS` (JSON list, at least 5 items for weekdays).
- Topic vocabulary is configured via `TOPIC_KEYWORDS` (JSON object `{topic: [keywords...]}`).
- GNews query for the day is built from topic keywords; RSS+GNews candidates are then filtered by thematic relevance.
- The mapping is positional and fixed: Monday through Friday use `DAILY_TOPICS[0]` through `[4]`. Saturday is skipped by the scheduler; Sunday builds a digest.
- A manual Saturday post reuses the last configured topic (`DAILY_TOPICS[-1]`), because the positional mapping is clamped to the number of topics.

## Scheduler and Stage 1 limitations

- `SCHEDULER_ENABLED=false` by default. When enabled, the app starts the custom in-process `SchedulerRuntime`: one daemon thread calls `run_scheduler_tick()` every `SCHEDULER_INTERVAL_SECONDS`. This is not APScheduler or a durable/distributed job queue.
- The daily draft is prepared ahead of publication: a tick creates/uses it from `PUBLISH_TIME` minus `DRAFT_LEAD_TIME_HOURS` (clamped to `00:00` of the same day) and returns `daily_draft_prepared` until `PUBLISH_TIME`. Before that window a tick returns `waiting_draft_window` with `draft_window_opens_at`. Publication itself still happens only at/after `PUBLISH_TIME`. To prepare the draft even earlier, the moderator uses **Generate today's draft** in the review queue (`POST /api/moderation/generate`); the scheduler then reuses that draft rather than creating a second one.
- **Generate today's draft** is repeatable. An existing draft never blocks it: each run collects sources again, stores a new draft version with `parent_draft_id` and an incremented `regenerate_attempts`, and marks the replaced version `superseded` — only after the new one is written, so a failed run leaves the current draft untouched. The replacement inherits the previous cover when the image provider fails, and the superseded version stays in the queue with `reopen` available.
- A draft prepared before `PUBLISH_TIME` keeps `moderation_deadline_at` at the publish moment instead of `created_at + MODERATION_SLA_MINUTES`, so lead-time preparation cannot expire the draft hours before it is due. A draft created at/after `PUBLISH_TIME` keeps the full SLA window.
- Generation is all-or-nothing: because the cover is mandatory, an image-provider failure discards the draft entirely, including the generated `body_ru`. The tick then returns `daily_generation_failed`, and `GET /api/pipeline/status/latest` reports the provider reason as `last_error` plus a failed `scheduler` stage. The reason is held in memory only and is lost on restart.
- With `SCHEDULER_AUTO_PUBLISH_APPROVED=true`, an approved draft is published by a tick at/after `PUBLISH_TIME`.
- `POST /ops/publish-approved` publishes immediately and does not enforce `PUBLISH_TIME`; it is a manual local/operations override, not the normal scheduled path.
- Moderation reminders are printed only to process stdout; no Telegram/email notification transport is implemented.
- Web sessions are signed, expiring, `HttpOnly` cookies and do not require server-side session storage. Production uses a PBKDF2-SHA256 moderator password hash, secure cookies, exact-origin CORS, origin checks for browser mutations, and login throttling.
- `SOURCE_PROVIDER=auto` uses the demo corpus only when both `RSS_URLS` and `GNEWS_API_KEY` are empty. Non-empty feeds or a GNews key switch to live items under `auto` and `local`. `real` always uses the network.
- Saturday remains `skip_day` for the scheduler even when a manual Saturday draft is already `approved`: such a post is published by the moderator through publish-now, never by a tick.
- Sunday stores the digest under `week_key=<Sunday ISO date>`, over the Monday-Saturday window of that week, initially as `awaiting_moderation/unpublished`. With DeepSeek/GigaChat configured, `body_ru` is a model-written review of the week's published posts; the offline local provider keeps the deterministic assembly of those post bodies. Both start with `Недельный AI digest:`. The digest reaches public APIs only after separate Approve and Publish actions.
- The public weekly page orders cards by recency: closer calendar dates appear higher. A daily post uses `post_date`; the digest uses `week_key` (Sunday), so a public digest sits above that week's Monday-Saturday posts.
- The digest has its own cover in `weekly_summaries.image_url`, generated from the digest text under the `weekly_digest` topic. It is created on the first build and replaced only by an explicit regeneration.
- Hiding, unpublishing, restoring, or replacing a daily post rebuilds an existing digest from the current public Monday-Saturday posts, keeps its cover, and returns it to `awaiting_moderation/unpublished` for re-approval. A digest explicitly hidden by the moderator keeps its exact snapshot until Restore or Regenerate. If no public post remains, the retained digest stays unpublished.

## Notes

- Runtime UI in `app/static/index.html` is the public **AI News Desk** weekly archive plus a moderator workspace. Guests see the feed without a login form; the moderator opens **Вход для редакции** in the footer (or `/#desk`). Previous/next controls jump only to weeks containing public posts or a public digest and are disabled at archive boundaries; empty weeks are not navigable. A single empty state remains only when the entire archive has no public content. Within a week the Sunday digest appears above the daily posts, because its `week_key` is later than Monday-Saturday `post_date` values. The review queue carries a **Generate today's draft** control for on-demand generation; it is disabled while another moderation action is running and reports provider failures as a toast. On a skipped day it asks for confirmation first and then repeats the call with `allow_skipped_day`.
- The moderator console has three sections: **Editorial desk** (draft review, the generation-provider selector, and the review queue), **Weekly digest** (week list, preview, and the full Approve/Publish/Reject/Unpublish/Hide/Restore/Reopen/Regenerate/Regenerate cover lifecycle), and **Release control** (pipeline status).
- The provider selector sits at the top of the Editorial desk sidebar, directly above **Generate today's draft**, because it decides what the next generation run uses.
- Public post and digest cards, the draft meta line, and the digest meta line show the networks behind the publication as `DeepSeek/YandexART`; drafts created before this feature have no recorded providers and simply omit the credit.
- Demo moderator credentials for local UX checks: `moderator / stage1-demo` (can be changed in `.env`). Locally the login dialog also shows **Демо-вход**.
