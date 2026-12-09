# Local Runbook and Diagnostics

This runbook describes full local setup, launch, verification, and diagnostics for `ai-news-web-service` Stage 1 MVP.

Service defaults:
- Web UI: `http://127.0.0.1:8000/`
- API host: `http://127.0.0.1:8000`
- Moderator token: `change-me-token` (`X-Moderator-Token`; change outside local development)
- Scheduler: disabled (`SCHEDULER_ENABLED=false`)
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
MODERATOR_LOGIN=moderator
MODERATOR_PASSWORD=stage1-demo
SESSION_COOKIE_NAME=ai_news_session
MODERATOR_TOKEN=change-me-token
SCHEDULER_ENABLED=false
SOURCE_PROVIDER=local
DAILY_TOPICS=["llm_and_agents","ai_in_business","ai_in_development","robotics_and_hardware","ai_regulation_and_security"]
TOPIC_KEYWORDS={"llm_and_agents":["llm","agent","copilot","gpt","claude","prompt","агент","агенты","агентов","ии-агент*","ai-агент*","агентн*","промпт*","нейросет*","языков* модел*"],"ai_in_business":["startup","funding","enterprise","productivity","рынок","рынк*","бизнес","бизнеса","бизнесу","бизнесе","стартап*","внедрен*","корпоративн*"],"ai_in_development":["open source","open-source","framework","model release","api","benchmark","sdk","фреймворк*","релиз*","открытый код","открытым кодом","открытого кода","разработчик*"],"robotics_and_hardware":["robot*","drone","chip","npu","gpu","edge ai","робот*","дрон","дроны","дронов","чип","чипы","чипов","железо","нейроморф*"],"ai_regulation_and_security":["safety","regulation","compliance","ethics","privacy","risk","регулирован*","этика","этики","этике","безопасност*","конфиденциальн*","риск*"]}
RSS_URLS=[]
GNEWS_API_KEY=
SQLITE_PATH=data/service.sqlite3
```

Notes:
- `MODERATOR_LOGIN` and `MODERATOR_PASSWORD` are used by `POST /api/auth/login`.
- `MODERATOR_TOKEN` is the single token used by every canonical moderation endpoint and every legacy/ops script call through `X-Moderator-Token`. Commands below use the `.env.example` value `change-me-token`.
- Cookie sessions are signed and expire after `SESSION_TTL_MINUTES`; they require a stable `SESSION_SECRET` across restarts and worker processes.
- `RSS_URLS` must be valid JSON-like list syntax.
- `DAILY_TOPICS` and `TOPIC_KEYWORDS` must be valid JSON (`topic_keywords` must contain every topic from `daily_topics`).
- `SOURCE_PROVIDER=local` or `auto` with empty `RSS_URLS` and empty `GNEWS_API_KEY` uses the built-in demo corpus. If `RSS_URLS` or a GNews key is set, the collector fetches **current articles** from those feeds even under `local`/`auto`: title, description, and the article permalink, not the feed URL itself.
- Daily thematic selection is LLM-first; if provider selection fails, keyword fallback is used and logged in draft metadata.
- `SOURCE_PROVIDER=auto` uses the demo corpus only when both `RSS_URLS` and `GNEWS_API_KEY` are empty. If feeds or a GNews key are configured, live items are used; `real` always uses the network.
- `PUBLISH_TIME` must be `HH:MM` in 24-hour form (`00:00`–`23:59`).
- `RU_RATIO + EN_RATIO` must equal `1.0`.
- Keep `IMAGE_REQUIRED=true` and `POST_WITHOUT_IMAGE_ALLOWED=false` unless intentionally testing edge cases.

### 3.1 Real external profile (sources + provider connectivity)

Use this profile when you need a realistic local verification with external sources and real provider API calls.

```dotenv
MODERATOR_LOGIN=moderator
MODERATOR_PASSWORD=stage1-demo
SESSION_COOKIE_NAME=ai_news_session
MODERATOR_TOKEN=change-me-token
RSS_URLS=["https://techcrunch.com/category/artificial-intelligence/feed/","https://venturebeat.com/category/ai/feed/","https://www.technologyreview.com/topic/artificial-intelligence/feed/","https://rss.arxiv.org/rss/cs.ai","https://openai.com/news/rss.xml","https://habr.com/ru/rss/hubs/artificial_intelligence/articles/?fl=ru","https://habr.com/ru/rss/flows/ai_and_ml/articles/?fl=ru","https://habr.com/ru/rss/hubs/machine_learning/articles/?fl=ru","https://nplus1.ru/rss"]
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

Canonical live RSS sample list (same as commented example in `.env.example`). Smaller smoke sets are fine for ad-hoc checks, but keep this list as the shared real-profile reference.
Important:
- Source behavior follows the exact `SOURCE_PROVIDER=auto` rule above; content/image `auto` behavior depends on their credentials.
- `CONTENT_PROVIDER=auto` prefers DeepSeek, then GigaChat, then local fallback.
- `IMAGE_PROVIDER=auto` selects Alice AI ART when both `YANDEX_ART_API_KEY` and `YANDEX_ART_FOLDER_ID` exist; external generation failures are not replaced by a local placeholder.
- The published `body_ru` stays within the length range it was written to: the owner's (Release control → «Объём статьи»), a one-off range of «Сгенерировать сейчас», else `POST_BODY_MIN_CHARS`–`POST_BODY_MAX_CHARS`, 900–1400 by default (`openspec/changes/post-body-length-range-v1`). Sources are rendered as a numbered list whose article titles link to their permalinks; the first three are visible immediately, the rest stay collapsed under «Ещё N источников».
- Model Markdown artifacts are removed before persistence; the web UI safely renders paragraphs and short subheadings without exposing `**`, `__`, `#`, or backticks.
- Required Alice AI ART flow is `body_ru -> dedicated DeepSeek/GigaChat image-prompt call -> compact final positive prompt to 500 characters -> Alice AI ART`. The implementation performs that second call over the complete article; provider smoke tests should capture both text calls and the prompt supplied to Alice AI ART. The local prompt is only for the offline image provider.
- Real publication in local mode means: draft approved and published, then visible through `GET /feed` and on the local web site.

### 3.2 Real provider smoke checks (outside app stubs)

Run these checks from the same machine where the local app/web are running.

DeepSeek (chat completion):

```bash
curl -sS https://api.deepseek.com/v1/chat/completions \
  -H "Authorization: Bearer $DEEPSEEK_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"deepseek-v4-flash","messages":[{"role":"user","content":"Return exactly: OK-DEEPSEEK"}],"temperature":0}'
```

GigaChat (chat completion):

`curl` verifies the chain and may fail where the service does not: GigaChat OAuth
and chat retry without verification when Python lacks Минцифры НУЦ. Prefer
`python -m scripts.check_sources` for a check that matches the app.

```bash
curl -sS https://api.giga.chat/v1/chat/completions \
  -H "Authorization: Bearer <GIGACHAT_ACCESS_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"model":"GigaChat-2-Max","messages":[{"role":"user","content":"Return exactly: OK-GIGACHAT"}],"temperature":0}'
```

Alice AI ART (synchronous image generation):
- set `YANDEX_ART_FOLDER_ID`; it is half of the `art://<folder>/<model>` URI, and without it `IMAGE_PROVIDER=auto` falls back to `local`;
- keep `YANDEX_ART_MODEL=aliceai-image-art-3.0`. Yandex switched the old model and the asynchronous `imageGenerationAsync` + `Operation` API off on 2026-09-07; an `.env` written before the migration still pins `yandex-art/latest` and must be updated -- the variable silently overrides the code default, so the mistake shows up only as failing covers;
- prove the contract without generating a draft: `python scripts/check_sources.py` sends the exact request the service sends and prints the endpoint, the model and the size of the returned image. A `404` there means `YANDEX_ART_IMAGES_URL` is wrong; a `400` names the offending field;
- then run one request via app flow (section 7) and verify the generated `image_url` in DB/feed. Cover bytes go to `post_images`; the row carries `/api/images/<id>` and the API answer makes it absolute. Alice AI ART returns JPEG, which is what the stored `media_type` reads. A legacy draft without `image_url` is repaired automatically on the next approve/publish attempt; a failed repair is stored in `metadata_json.image_generation_error` and shown in the moderator UI.
- there is no mode to select any more: the asynchronous contract is gone and `YANDEX_ART_API_MODE` is no longer read.

### 3.3 Scheduler setup for full local run

Enable scheduler in `.env`:

```dotenv
SCHEDULER_ENABLED=true
SCHEDULER_INTERVAL_SECONDS=30
SCHEDULER_AUTO_PUBLISH_APPROVED=true
```

Behavior:
- The app uses its own in-process `SchedulerRuntime`: one daemon thread calls `run_scheduler_tick()` at the configured interval. It is not APScheduler and has no durable/distributed job storage.
- The draft window opens at `PUBLISH_TIME` minus `DRAFT_LEAD_TIME_HOURS` (clamped to `00:00` of the same day). Before it, a tick returns `waiting_draft_window` and reports `draft_window_opens_at`. Inside it, the tick creates/uses the daily draft and returns `daily_draft_prepared` plus the draft `state`; publication still waits for `PUBLISH_TIME`. To prepare the draft even earlier, use **Generate today's draft** in the moderator review queue or `POST /api/moderation/generate`; the scheduler then reuses that draft instead of creating a second one.
- **Generate today's draft** is repeatable and never conflicts with an existing draft: each run fetches sources again and stores a new version (`parent_draft_id` = replaced draft, `regenerate_attempts` + 1). The previous version becomes `superseded` only after the new one is written and stays available through `reopen`; a failed run therefore leaves the current draft in place. If the image provider fails, the new version inherits the previous cover (`metadata_json.image_fallback = inherited_parent_cover`).
- A draft prepared before `PUBLISH_TIME` gets `moderation_deadline_at` = publish moment, not `created_at + MODERATION_SLA_MINUTES`, so early preparation does not expire the draft before it is due. Drafts created at/after `PUBLISH_TIME` keep the full SLA window.
- Mon-Fri: scheduler prepares/uses the daily draft from the draft window and, at/after publish time with `SCHEDULER_AUTO_PUBLISH_APPROVED=true`, publishes once its state is `approved`.
- A moderator-chosen publication moment overrides `PUBLISH_TIME` for its own draft. Set it in **Editorial desk -> Время публикации** or with `POST /api/moderation/{draft_id}/schedule` (`{"publish_at":"2026-09-02T18:45"}`, local time in `TIMEZONE`). Until it arrives a tick returns `waiting_manual_publish_time` and publishes nothing; at/after it the tick publishes and reports `scheduled_published`. Due moments are honoured before the calendar rules, so a scheduled post also goes out on a Saturday. **Отменить план** (`/unschedule`) returns the draft to the calendar rule; publishing, `reject`, `reopen`, and `regenerate` clear the moment on their own.
- Sat: no generation. An approved manual Saturday draft is published by a tick at/after `PUBLISH_TIME` like any weekday post (`daily_published`; `waiting_publish_time` before the hour). A moderator-chosen moment wins over `PUBLISH_TIME` here too. Without an approved draft the day stays `skip_day`.
- At/after `PUBLISH_TIME` the tick publishes the day's **approved** version even when it is not the newest one (a reopened and approved older version next to a newer draft still awaiting moderation). The newer version is left as it is.
- Sun: builds a digest over the Monday-Saturday window of that week as `awaiting_moderation/unpublished`. It stores `week_key` as the Sunday ISO date. With DeepSeek/GigaChat configured, `body_ru` is a model-written review of the week's published posts; the offline local provider keeps the deterministic assembly of the post bodies. Both open with a single line `Недельный дайджест: <title derived from the week's posts>`; that line is the card title, and the covered week goes in the subtitle (`window_start`/`window_end` in the public API). The digest also gets its own cover in `weekly_summaries.image_url`; when the image provider fails on the first build, the digest keeps its text and borrows the cover of the newest public post of the week (`metadata_json.image_fallback = inherited_post_cover`, the reason in `image_generation_error`; the console shows a notice next to **Regenerate cover**). Only a week whose posts have no cover at all returns `digest_generation_failed` with the provider reason. It becomes public only after **Approve** and **Publish**; then its Sunday `week_key` places it above the week's daily posts.
- When generation fails (most often a provider error while the mandatory cover is produced), no draft row is written. The tick returns `daily_generation_failed` with the provider reason, and the same reason is reported as `last_error` and a failed `scheduler` stage by `GET /api/pipeline/status/latest`. The reason is kept in memory only and is lost on restart.
- Moderation reminders are emitted only to process stdout.
- The weekday-to-topic mapping comes from the owner's topic plan (see 7.8). Until the administrator saves a plan it is derived from `.env`: Monday-Friday use `DAILY_TOPICS[0]` through `[4]`; a moderator with no saved plan has no topics, and no daily draft is prepared. A manual Saturday post reuses Friday's topic, because the weekday index is clamped to the number of scheduled days.
- **Generate today's draft** on a Saturday first returns `409 daily post is not scheduled`. The UI then asks for confirmation and repeats the call with `{"allow_skipped_day": true}`, which creates a manual off-schedule draft marked `metadata_json.manual_day_post="true"`. Sunday stays reserved for the digest and rejects the flag.

### 3.4 Expected local demo result in the web UI

The default local profile (`SOURCE_PROVIDER=local` or `auto` with empty RSS/GNews, `CONTENT_PROVIDER=auto` without text-LLM keys, `IMAGE_PROVIDER=auto` without Alice AI ART keys) is supposed to look like a daily review, not like a source-collector dump.

After `POST /ops/ingest` → approve → `POST /ops/publish-approved` (or a scheduler tick after approve), the public feed should show:
- a Russian headline of the form `<day's topic>: <fact or question>` (first line of `body_ru`), without the meta phrase `Тема дня:` and without `RSS item from ...`; the rubric is named exactly once in that line -- `ИИ в городской среде: Технологии: ИИ в городской среде` is a headline defect;
- an analytical `body_ru` built from current article titles and RSS/GNews descriptions, laid out as blocks separated by blank lines -- a headline line, a lead paragraph, 2-4 blocks each opening with its own subheading line ending in a colon, and a `Что это значит для индустрии:` block followed by the verdict -- not a wall of text and not a numbered list of feed URLs;
- a publication meta line like `2026-09-06 · 08:30 · RU` -- date, publication time and the locale currently shown, with no network names; with the offline providers (both `local`) the card has no AI disclosure line, while a model's text or cover ends the card with one after its sources (`ai-content-disclosure-v1`);
- a numbered `Статьи-источники` block with unique article-title hyperlinks to current permalinks, not visible raw URLs and not repeated sources; the first three links are visible immediately, the rest stay collapsed under «Ещё N источников» until expanded;
- a visible cover image (an inline SVG for the offline image provider), served from `/api/images/<id>`.

After moderator login, **Daily brief** is filled from the latest draft metadata via `GET /api/pipeline/status/latest`:
- **Topic** — topic label, for example `LLM и агенты`, not `n/a` and not the first line of `body_ru`;
- **Sources** — `RSS: N · GNews: M · Selected: K`;
- **Language quota** — the shares the material was built to plus `met` or `fallback`,
  and for a fallback the requested and available counts per language;
  next to it, `selected` / `pool` / `feed` RU/EN counts, so a broken split is distinguishable from an empty RU pool;
- **Moderation** — the actual draft state (`Awaiting decision`, `Published`, and so on).

Moderator also sees generation prompt logs:
- in the moderation cabinet for the selected draft;
- in the pipeline panel for the latest draft;
- via `GET /api/moderation/{draft_id}/prompts` and `prompt_logs` fields in pending/pipeline responses.

Published rows are retained with `visibility=public|unpublished|hidden`. Publishing or restoring a post automatically unpublishes another public post for the same date. Public APIs and direct post URLs expose only `public`.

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
- Web UI becomes available at `http://127.0.0.1:8000/` (brand **AI News Desk**).
  Guests see the public feed with no login fields. The desk opens from the footer
  link **Вход для редакции** or `/#desk`
  with the login and password from `.env` (`moderator` / `stage1-demo` by default;
  they seed the first account, and the password is changed in the console afterwards).
  The password field has a show/hide control on the right.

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

Canonical API list:
- public: `GET /api/public/weeks/current`, `GET /api/public/weeks/{week_key}`, `GET /api/public/posts/latest`, `GET /api/public/posts/{post_id}`, `GET /api/public/digest/latest`, `GET /api/public/digest/{week_key}`;
- auth: `GET /api/auth/session`, `POST /api/auth/login`, `POST /api/auth/logout`;
- moderation: `POST /api/moderation/generate`, `GET /api/moderation/dates`, `GET /api/moderation/pending[?date=YYYY-MM-DD]`, `GET /api/moderation/publications[?date=YYYY-MM-DD]`, `GET /api/moderation/{draft_id}/events`, `GET /api/moderation/{draft_id}/prompts`, `POST /api/moderation/{draft_id}/approve`, `/reject`, `/regenerate`, `/regenerate-image`, `/reopen`, `/publish`, `/unpublish`, `/hide`, `/restore`;
- digest moderation: `GET /api/moderation/digests`, `POST /api/moderation/digests/{week_key}/approve`, `/publish`, `/reject`, `/unpublish`, `/hide`, `/restore`, `/reopen`, `/regenerate`, `/regenerate-image`;
- pipeline: `GET /api/pipeline/status/latest`, `GET /api/pipeline/status/{run_id}`.

Current pipeline limitation: the `{run_id}` route echoes the supplied ID but reconstructs stages from the newest draft. Stage 1 does not persist pipeline runs or resolve status by run ID.

Compatibility/ops routes are `GET /feed`, `GET /moderation/drafts`, `GET /moderation/events/{draft_id}`, `POST /moderation/decision`, `POST /ops/ingest`, `POST /ops/publish-approved`, and `POST /ops/scheduler/tick`.

### 6.0 Web UI availability

```bash
curl -i http://127.0.0.1:8000/
```

Expected: `200 OK` and HTML for **AI News Desk**, including `authDialog` and no login fields in the header. Favicon URLs: `/icon-192.png` (192×192 PNG for search results), `/favicon.ico` (32×32).

### 6.1 Basic availability

```bash
curl -i http://127.0.0.1:8000/api/public/posts/latest
```

Expected: `200 OK` and JSON with `item`.

### 6.2 Auth and moderation behavior

Login first:

```bash
curl -i -X POST http://127.0.0.1:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -c cookies.txt \
  -d '{"login":"moderator","password":"stage1-demo"}'
```

Expected: `200 OK` and session cookie.

Without auth (expected rejection):

```bash
curl -i -X POST http://127.0.0.1:8000/api/moderation/non-existent/approve \
  -H "Content-Type: application/json" \
  -d '{"request_id":"req-1"}'
```

Expected: `401 Unauthorized`.

With session cookie:

```bash
curl -i -X POST http://127.0.0.1:8000/api/moderation/non-existent/approve \
  -H "Content-Type: application/json" \
  -b cookies.txt \
  -d '{"request_id":"req-2"}'
```

Expected: `400` with `draft not found` (this means auth/session is correct).

### 6.3 Ops endpoints (manual trigger for real run)

Create today's scheduled daily draft on demand, without waiting for `PUBLISH_TIME`:

```bash
curl -sS -X POST http://127.0.0.1:8000/api/moderation/generate \
  -H "X-Moderator-Token: change-me-token"
```

Expected: `200` with `draft_id`, `state=awaiting_moderation`, and `post_date` set to the current
service-timezone date. Calling it again for the same date is allowed and returns `200`: the response
carries `previous_draft_id`, the new draft becomes the current version of the day, and the previous
one moves to `superseded` and stays reopenable. `409` means the date is a Saturday/Sunday, which
carries no scheduled daily post. `400` reports the provider failure that stopped generation; in that
case the previously generated draft stays current.

Saturday only: create the manual off-schedule post the moderator decided the week needs.

```bash
curl -sS -X POST http://127.0.0.1:8000/api/moderation/generate \
  -H "X-Moderator-Token: change-me-token" \
  -H "Content-Type: application/json" \
  -d '{"allow_skipped_day": true}'
```

Expected: `200` with `manual_day_post=true`. Once the draft is approved, a tick at/after `PUBLISH_TIME`
publishes it (`daily_published`); before that it reports `waiting_publish_time`, and without an approved
draft `skip_day`. `POST /api/moderation/{draft_id}/publish` still publishes it at once. On Sunday the flag
changes nothing: the day stays reserved for the digest and the call still returns `409`.

Replace only the cover of a draft, keeping the moderated text:

```bash
curl -sS -X POST "http://127.0.0.1:8000/api/moderation/$DRAFT_ID/regenerate-image" \
  -H "X-Moderator-Token: change-me-token" \
  -H "Content-Type: application/json" \
  -d '{"request_id":"manual-cover-1"}'
```

Expected: `200` with the new `image_url` and an unchanged `state`. A provider failure returns `400`
with the reason and leaves the previous cover in place.

Rebuild the Sunday digest, or only its cover:

```bash
curl -sS "http://127.0.0.1:8000/api/moderation/digests" -H "X-Moderator-Token: change-me-token"
curl -sS -X POST "http://127.0.0.1:8000/api/moderation/digests/2026-08-09/regenerate" \
  -H "X-Moderator-Token: change-me-token" \
  -H "Content-Type: application/json" -d '{"request_id":"manual-digest-1"}'
curl -sS -X POST "http://127.0.0.1:8000/api/moderation/digests/2026-08-09/regenerate-image" \
  -H "X-Moderator-Token: change-me-token" \
  -H "Content-Type: application/json" -d '{"request_id":"manual-digest-cover-1"}'
```

Expected: `200` with the rebuilt digest in `item` and
`state=awaiting_moderation`, `visibility=unpublished`. Use the same endpoint
prefix with `/approve` and then `/publish` to expose it. The remaining actions
(`/reject`, `/unpublish`, `/hide`, `/restore`, `/reopen`) follow the daily-post
state/visibility rules. `422` means `week_key` is not a Sunday, `409` that the
action is unavailable or the week has no public posts, and `404` that no digest
exists for that week yet.

Create an unscheduled draft from real sources through the compatibility endpoint:

```bash
curl -sS -X POST http://127.0.0.1:8000/ops/ingest \
  -H "X-Moderator-Token: change-me-token"
```

Run one scheduler tick manually:

```bash
curl -sS -X POST http://127.0.0.1:8000/ops/scheduler/tick \
  -H "X-Moderator-Token: change-me-token"
```

---

## 7) End-to-end local scenario with real sources and real publication (ingest -> moderate -> publish -> feed)

This section exercises the explicit operations path. `POST /ops/ingest` creates an unscheduled draft (`scheduled_post_date` is empty), so scheduler lookup will not publish that draft; pair it with the immediate `/ops/publish-approved` override below. Use the scheduler-only scenario in `docs/manual-scenarios-checklist.md` to verify scheduled publication.

### 7.1 Create draft from sources

```bash
curl -sS -X POST http://127.0.0.1:8000/ops/ingest \
  -H "X-Moderator-Token: change-me-token"
```

Expected:
- Response contains `draft_id`.
- State is `awaiting_moderation`.

Save the printed `draft_id` for next steps.

### 7.2 Approve draft via API

```bash
curl -sS -X POST http://127.0.0.1:8000/api/moderation/<DRAFT_ID>/approve \
  -H "Content-Type: application/json" \
  -b cookies.txt \
  -d '{"request_id":"req-approve-1"}'
```

Expected state in response: `approved`.

### 7.3 Publish approved draft

**Manual local override:** `/ops/publish-approved` publishes an approved draft immediately and does not enforce `PUBLISH_TIME`. Use it only for explicit local/operations checks; normal scheduling publishes through a tick at/after publish time.

```bash
curl -sS -X POST http://127.0.0.1:8000/ops/publish-approved \
  -H "Content-Type: application/json" \
  -H "X-Moderator-Token: change-me-token" \
  -d '{"draft_id":"<DRAFT_ID>"}'
```

Expected: response state is `published`.

### 7.4 Verify in public feed

```bash
curl -sS http://127.0.0.1:8000/api/public/posts/latest
```

Expected: `item` is present with `body_ru` and `image_url`.

### 7.5 Verify publication in local web site

Open `http://127.0.0.1:8000/` and make sure the same post is visible there (not only in API response).

Minimum check:
1. Refresh the web page after section 7.4.
2. Confirm the published post text is present.
3. Confirm source links and image are rendered.
4. On the daily-post card (and the Sunday digest card, if present) click the **Share** icon on the right of the meta line (there is no visible label). On desktop the URL is copied and a toast confirms it. Paste the URL in a new tab: the same week and the same card open (`?week=` plus `#post-{id}` / `#digest`), not a `/news/...` path.
5. If UI and `/feed` diverge, capture both outputs and treat as publication regression.
6. For this real-provider path, confirm the article is not the local meta template with `Тема дня:` and that the stored cover has an `image/jpeg` media type in `post_images`, not the offline provider's `image/svg+xml`.

### 7.6 Moderation checks through integrated UI

1. In UI, open **Вход для редакции** (or `/#desk`) and sign in with the login and
   password from `.env`.
2. Open **Editorial desk** and load `awaiting_moderation` drafts.
3. Select a draft and execute `Approve`/`Reject`/`Regenerate`.
4. Confirm state and moderation events update in UI and API responses.

`regenerate` creates a new text/source variant without an attempt limit and requests a fresh cover. It uses only the stored news corpus for the original service-timezone calendar date and fails explicitly when that corpus is empty. On a temporary image-provider failure, the child inherits the parent's existing cover and records the fallback reason in metadata; if no cover can be inherited, the UI receives the actual provider error. The parent becomes `superseded` only after successful child creation. `regenerate_image` is the narrow variant: it keeps `draft_id`, `body_ru`, and `source_links` and reruns only the image flow, so a cover can be replaced without re-moderating the text; a failure keeps the previous cover. Manual publish-now, unpublish, hide, restore, and reopen are independent of scheduler, `publish_time`, and SLA.

### 7.7 Generation provider selection in the console

1. Sign in and open **Editorial desk**; the `Нейросети генерации` card is at the
   top of the right sidebar, above **Generate today's draft**.
2. Pick the text LLM (`Auto|DeepSeek|GigaChat|Local`) and the cover provider
   (`Auto|Alice AI ART|Local`), then press `Сохранить выбор`.
3. A provider without a configured API key is marked `— ключ не настроен` and
   cannot be selected; a direct API call with it returns `409`. `yandexart`
   additionally requires `YANDEX_ART_FOLDER_ID`.
4. Check it through the API:

```bash
curl -sS "$BASE_URL/api/moderation/providers" -H "X-Moderator-Token: $MODERATOR_TOKEN"
curl -sS -X POST "$BASE_URL/api/moderation/providers"   -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json"   -d '{"content_provider":"deepseek","image_provider":"yandexart"}'
```

5. Generate and publish a draft: the public post and digest cards end with
   «Текст и обложка подготовлены с помощью ИИ и могут содержать неточности»
   after their sources, and the console's draft card names the networks
   (`DeepSeek/Alice AI ART`).

The selection is stored in the `runtime_settings` table and survives a restart.
It takes precedence over `CONTENT_PROVIDER`/`IMAGE_PROVIDER` from `.env`, and
`Auto` clears the override. It applies to the next generation (manual draft
generation, `regenerate`, `regenerate_image`, digest rebuild, scheduler tick)
and never relabels existing publications. Metadata records the provider that
actually produced the content: if the selected LLM is unavailable and the local
fallback ran, the credit is `Local`.

---

### 7.8 Weekly topic plan

1. Sign in and open the **Тематики** tab: the topic catalogue on the left, the
   Monday-Friday schedule on the right.
2. Rename a topic, edit its keywords, or press `Добавить тему`. The identifier is
   not a field but a line of text next to «Удалить»: the console derives it from the
   Russian name. A new Russian name for a saved topic is a new topic with a new
   identifier («Новое название — новая тема…»), the weekdays follow it, and the old
   topic's material stays filed under the old identifier (decision 13, change
   `topic-rename-new-entity-v1`). Typing the saved name back before saving restores
   the saved identifier; editing only the English name or the keywords keeps it.
3. Keywords decide which sources a post may cite: material that never mentions the
   topic is not used. When a day holds fewer such items than
   `TOPIC_SELECTION_MIN_ITEMS`, the pool is topped up to that floor only, and only
   from other AI material. The reason a day came out short is shown in the daily
   brief next to the source counts.
4. Assign topics to weekdays and press `Сохранить план`.
5. Check it through the API:

```bash
curl -sS "$BASE_URL/api/moderation/topics" -H "X-Moderator-Token: $MODERATOR_TOKEN"
curl -sS -X POST "$BASE_URL/api/moderation/topics"   -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json"   -d '{"topics":[{"slug":"ai_ethics","label_ru":"Этика ИИ","label_en":"AI ethics","keywords":["ethics","bias"]}],"schedule":{"0":"ai_ethics","1":"ai_ethics","2":"ai_ethics","3":"ai_ethics","4":"ai_ethics"}}'
```

6. Generate a draft for an assigned weekday: the material card shows the new
   topic, and the prompt log (`topic_selection`) carries its name and keywords.
   Check that every source of the finished post belongs to that topic.

The plan is stored per owner — `account_settings`, key `topic_plan` — and survives
a restart. A saved revision governs every following week until the moderator edits
it — topics never need weekly re-approval. A change applies to the next generation
run: material already created keeps the topic, labels and keywords frozen into its
`metadata_json`, so renaming a topic never rewrites the archive. Regenerating,
reviewing or re-covering an existing draft runs under that draft's rubric (rule:
`topic-rename-new-entity-v1/design.md`).

Until the administrator saves anything, their plan is derived from
`DAILY_TOPICS` and `TOPIC_KEYWORDS`, and the service behaves exactly as before.
Only they get `Вернуть из конфигурации` (`POST /api/moderation/topics/reset`),
which deletes the stored plan and returns to those values. Saturday repeats
Friday's topic; Sunday belongs to the weekly digest.

A moderator starts with an empty plan (decision 14, change
`moderator-empty-topic-plan-v1`). To check it locally, sign in as a moderator
registered after the first start:

1. The **Тематики** tab shows the hint «План пуст…» and `Взять темы из
   шаблона`; there is no `Вернуть из конфигурации`.
2. `Собрать черновик дня` answers «В плане нет ни одной темы…»
   (`409 topic_plan_empty`): no source is asked and no spend row appears.
   `Автовыпуск по расписанию` cannot be switched on, with the same message.
3. `Взять темы из шаблона` fills the form with the `.env` topics; after
   `Сохранить план` the daily draft is prepared and automation switches on.

A moderator registered before the first start of the version with this rule is
given the `.env` topics as their own plan once (hint «План сохранил
system:configuration, …», mark `runtime_settings.topic_plan_moderators_seeded`).

---

### 7.9 Extra editorial cycles

1. Open **Editorial desk** and select a material.
2. In the `Дополнительные циклы` card set how many cycles to spend (1-5) and press
   `Прогнать ещё раз`. The number is a ceiling: the loop stops early once the editor
   approves.
3. Read the outcome in the line under the button: cycles spent, the editor verdict, and
   whether the text was revised or left as it was.
4. Check it through the API:

```bash
curl -sS -X POST "$BASE_URL/api/moderation/$DRAFT_ID/review"   -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json"   -d '{"rounds":3}'
```

5. Open the draft's prompt log: every round carries `editorial_review` and
   `editorial_fact_check` with its number, plus `editorial_revision` when the author
   rewrote the text; the review panel lists the same rounds under «Цепочка проверки».

The cycles run over the stored text and check it against the sources it was written
from: the source list and the cover stay as they are. A changed Russian text pulls the
English edition after it; if that translation fails the review still stands and the
response carries `translation_error`.

The run needs a provider with an editor. On `local`, or with
`EDITORIAL_REVIEW_ENABLED=false`, the request is refused with `409` -- silently
returning the original text would read as a review that passed. Every run is written to
the decision history as `review`, and the running total of manual cycles is kept in
`metadata_json.editorial_review_manual_cycles`.

The **Weekly digest** tab carries the same card; a digest is checked against the week's
posts it was built from.

---

### 7.9a Moderator corrections to a draft

Everything in 7.9 asks the machine to try again. This card is the other half: the
moderator already knows what is wrong and says so.

1. Open **Editorial desk**, select a draft, and scroll to the `Правки черновика` card.
   The fields are prefilled from the draft: the Russian body, the English body, each
   followed by its footnote field, a recommendation for the text, a recommendation for the
   cover, and the image prompt.
   The prompt field shows *your* override, not the model's prompt -- see the gallery
   below for what the model actually sent.
2. Edit any of them. `Сохранить правки` is inactive until a field, a checkbox or the
   selected cover differs from the last saved snapshot; after a successful save with
   nothing left to send it goes inactive again. It sends only the fields you changed; a
   body you did not touch is left alone, while a recommendation you cleared is withdrawn.
   `Вернуть сохранённое` puts the fields (and the cover) back the way the server holds them.
   After the save the headline above the cover spans the card, as on **Public feed**,
   and does not collapse into a narrow left-hand column.
3. Tick `Прогнать по workflow: писатель -> редактор -> фактчекер` to send the saved text
   through the loop; the cycle count comes from the `Дополнительные циклы` card above.
   Tick `Пересобрать обложку` to rebuild the cover from the guidance and prompt you just
   saved. Both run *after* the text is stored.
4. Check the same thing through the API:

```bash
curl -sS -X POST "$BASE_URL/api/moderation/$DRAFT_ID/edit"   -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json"   -d '{"body_ru":"Технологии: свой заголовок\n\nСвой текст.","text_guidance":"убрать оценочные формулировки","run_review":true,"rounds":1}'
```

The answer is `200` even when a generation step after the save fails: `ok` is then
`false` and the reason is in `review_error`, `translation_error` or `image_error`. The
text you typed is already stored -- losing it because a provider was down would be the
worse outcome. Retry the generation alone with `review` or `regenerate-image`.

A hand-typed body is stored verbatim: no padding to `POST_BODY_MIN_CHARS`, no structure
repair. The stored `editorial_review_*` verdict is dropped, because it described a text
that no longer exists, and the English edition is rebuilt unless you supplied one.

Recommendations and the prompt outlive the request. They sit in `metadata_json` as
`moderator_text_guidance`, `moderator_image_guidance` and `moderator_image_prompt`, and
steer every later `review` and `regenerate-image` on that draft -- including the ones
launched from the ordinary buttons -- until you clear them with an empty field. Send
`regenerate` and you get a new draft, without them.

Verify what was stored:

```bash
python -c "import sqlite3,json;c=sqlite3.connect('data/service.sqlite3');c.row_factory=sqlite3.Row;r=c.execute('SELECT metadata_json FROM post_drafts ORDER BY created_at DESC LIMIT 1').fetchone();m=json.loads(r['metadata_json']);print({k:v for k,v in m.items() if k.startswith('moderator_') or k.startswith('manual_edit')})"
```

Every save appears in the decision history as `edit`. The action is offered wherever
`review` is, published posts included. The **Weekly digest** tab carries the same card:
the five fields and the cover gallery sit between generation and extra cycles, and
saves go to `POST /api/moderation/digests/{week_key}/edit` with instructions stored in
`weekly_summaries.metadata_json`.

### 7.9b Covers generated for a post

Under the correction form the console shows every cover this post has been given,
newest first, each with the prompt it came from and whether that prompt was written by
the model (`llm`), by a moderator (`moderator`) or by the offline template (`local`).
A fourth value, `inherited`, marks a cover the post did not commission: when a
`regenerate` cannot get a fresh cover it keeps the parent's, and that cover is bound to
the new draft too, because it is what readers will see under it. Its prompt belongs to
the parent's text, not to this one.
`Взять промпт` copies one into the editing field, which is the point of the gallery: a
cover you dislike is a prompt you can read and fix, rather than a regenerate to press
again.

Every cover except the one in force also carries **Сделать обложкой**. Click the card
(or the button): the preview above the form and the gallery badge change immediately,
without reloading and without switching to another draft. **Сохранить правки** becomes
active. The server is not called yet.

Press **Сохранить правки** to persist the choice. That is when the console calls:

```bash
curl -sS -X POST "$BASE_URL/api/moderation/$DRAFT_ID/select-image"   -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json"   -d '{"image_id":42}'
```

No provider is called -- the bytes have been stored since the day they were generated, so
this is a pointer move. The cover being replaced stays in the list, so the switch is
reversible in the same click. Verify that after Save the badge `Сейчас на посте` sits on
the card you picked, that **Сохранить правки** is inactive until the next edit, and that
a published post shows the new cover on the public page without re-approval. Approve /
Publish / Regenerate on the same draft persist a pending cover first, so the decision
applies to the picture on screen.

**Сохранить правки** is inactive when the form, the selected cover and the extra-action
checkboxes match the last saved snapshot. Changing text, taking a prompt, picking another
cover, or ticking a checkbox turns it back on. **Вернуть сохранённое** restores both the
fields and the saved cover.

Only a cover from *this* post's history can be chosen: the id is looked up in
`post_image_links` scoped to the post, and that lookup is the authorisation. An id
belonging to another post answers `404`, exactly as an id that exists nowhere does.

The chosen cover's prompt, prompt source and provider are copied onto the post, because
they describe the cover in force and the provider feeds `generated_by` and the AI disclosure.
Any `image_generation_error`, `image_fallback` and `image_inherited_from` are cleared,
and `image_selected_at` / `image_selected_by` are written -- a cover a human picked is not
a fallback. The switch appears in the decision history as `select_image`.

```bash
curl -sS "$BASE_URL/api/moderation/$DRAFT_ID/images"   -H "X-Moderator-Token: $MODERATOR_TOKEN" | python -m json.tool
```

The weekly digest keeps the same history and the same gallery on its card
(`GET /api/moderation/digests/{week_key}/images`, `POST .../select-image`). A click
previews locally; persist waits for **Сохранить правки**. An id belonging to a daily
post or another week answers `404`.

The bindings live in `post_image_links`, separately from the cover bytes in
`post_images` -- the bytes are shared by a draft and its publication and are stored
once, while the binding is per material and survives the regeneration that replaces the
cover. A database created before this table gets its bindings backfilled from the
existing `image_url` columns by migration `2`; those rows carry no prompt, because none
was ever stored.

```bash
python -c "import sqlite3;c=sqlite3.connect('data/service.sqlite3');print(c.execute('SELECT owner_kind, COUNT(*) FROM post_image_links GROUP BY owner_kind').fetchall());print('user_version', c.execute('PRAGMA user_version').fetchone()[0])"
```

---

### 7.9c Moderator corrections on the weekly digest

The **Weekly digest** tab repeats 7.9a and 7.9b on the selected week, with separate
fields (`digestEditBodyRu` … `digestCoverHistory`) so the desk and the digest do not
share one form.

1. Open a week that already has a digest and at least two covers. Rewrite a sentence in
   the Russian body and click an older cover. The preview `#digestCover` and the gallery
   badge move immediately; the week in the list does not change; `POST .../select-image`
   is not sent yet; **Сохранить правки** becomes active.
2. Press **Сохранить правки**. Verify the new text in `#digestBody` (the card title is
   still the first line), the `Сейчас на посте` badge on the chosen cover, and that
   **Сохранить правки** is inactive until the next edit. Tick `Прогнать по workflow` and
   save again to run author → editor → fact-checker against the week's public posts.
3. Switching week in the list drops an unsaved cover choice without a confirm dialog.

```bash
curl -sS -X POST "$BASE_URL/api/moderation/digests/$WEEK_KEY/edit"   -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json"   -d '{"request_id":"manual-digest-edit-1","body_ru":"Недельный дайджест: свой заголовок\n\nСвой обзор."}'
```

---

### 7.10 Service-wide publication time

1. Sign in and open **Release control**: the `Время публикации` card is at the top of the
   right sidebar.
2. Set when posts go out with the hour (`00`–`23`) and minute (`00`–`59`) pickers —
   any time from `00:00` to `23:59` — and press `Сохранить время`. The value applies
   to every scheduled publication.
3. The hint under the field names the effective time, the timezone and when the draft
   preparation window opens; after a save it also names who set it and when.
4. Check it through the API:

```bash
curl -sS "$BASE_URL/api/moderation/schedule" -H "X-Moderator-Token: $MODERATOR_TOKEN"
curl -sS -X POST "$BASE_URL/api/moderation/schedule"   -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json"   -d '{"publish_time":"18:00"}'
```

5. `Вернуть из конфигурации` (`POST /api/moderation/schedule/reset`) deletes the stored
   value and returns to `PUBLISH_TIME` from `.env`.

The value is stored in `runtime_settings` under the `publish_time` key and survives a
restart. One rule validates it for both paths -- `normalize_publish_time()` in
`app/calendar_logic.py` -- so `25:00` and `9:00` are refused with `422` from the console
exactly as they are from the configuration, and the working value is left untouched.
The console picker is two selects, hours `00`–`23` and minutes `00`–`59`, covering the
full day from `00:00` to `23:59` without following the OS 12-hour clock.

The draft preparation window moves with the publication time: it opens at `publish_time`
minus `DRAFT_LEAD_TIME_HOURS`, never before `00:00` of the same day. The change reaches
the scheduler on its next tick and the moderation deadline of drafts created after it. A
post that already carries its own publication moment (**Editorial desk -> Время
публикации**) ignores this setting.

---

### 7.11 Language quota

1. Sign in and open **Release control**: the `Языковая квота` card is in the right
   sidebar under the publication time.
2. Set the share of Russian sources in percent (1-99) and press `Сохранить квоту`. The
   English share is its complement and is not entered separately.
3. The hint names both shares and how many items of each language that is for the
   current `ITEMS_PER_POST`; after a save it also names who set it and when.
4. Check it through the API:

```bash
curl -sS "$BASE_URL/api/moderation/quota" -H "X-Moderator-Token: $MODERATOR_TOKEN"
curl -sS -X POST "$BASE_URL/api/moderation/quota"   -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json"   -d '{"ru_percent":40}'
```

5. Build the day's draft and open the daily brief: the `Языковая квота` line shows the
   quota the material was built to, plus `(met)` or `(fallback)` with the reason, and
   the `selected` / `pool` / `feed` RU/EN counts. English-locale headlines are not
   evidence of an EN-only pool — check `source_links[].language`.

The quota is stored in `runtime_settings` under the `language_quota` key and survives a
restart. `Вернуть из конфигурации` (`POST /api/moderation/quota/reset`) deletes the
stored value and returns to `RU_RATIO`/`EN_RATIO` from `.env`.

The 1-99 band mirrors the `.env` bounds, where both ratios are strictly between 0 and 1:
a post here is bilingual by definition and neither language can be switched off.

Selection takes the first `round(ITEMS_PER_POST * share)` Russian items in the order of
relevance -- the model's ranking, then the topic keywords (`source-relevance-order-v1`) --
and fills the rest with English ones. When one language runs short the post is still
completed to `ITEMS_PER_POST` from the other, and the reason -- requested versus
available per language -- lands in `metadata_json.quota_fallback_reason` and in the daily
brief. The quota in force is snapshotted into `metadata_json.quota_ru_percent`, so a later
change never relabels finished material.

DeepSeek/GigaChat topic selection only ranks the day's feed. A short or one-language
model answer is topped up from remaining on-topic items before the quota runs, so
`(fallback)` means the feed was short of a language, not that the model skipped it.
On a mixed feed the daily brief should show `Selected: 10` and `RU …% / EN …% (met)`
for both DeepSeek and GigaChat: they share one post pipeline and differ only in URL,
model id and access token.


### 7.12 Generation spend

1. Sign in and open the **Spend** tab (between **Release control** and **Topics**).
   Four tiles at the top -- today, this week, this month, this year -- then a
   period navigator and the blocks: `By day` (for a week or a month) or `By month`
   (for a year) -- how the period's spend is spread over time, the rows adding up to
   the period's total; `By kind` (text / covers); `By provider and model`; and, for an
   administrator only, `By initiator` (the scheduler, each moderator by login, the
   operations token). Days and months before tracking began or after today are not
   shown; a single day has no breakdown. The aside lists the rates in force and a
   `How it is counted` note.
2. Sums are always in the provider's currency and sit side by side: DeepSeek in
   dollars, GigaChat and Alice AI ART in roubles. There is deliberately no total
   by exchange rate: a rate without a source is an invented number.
3. Every paid HTTP request to a model is a row in `generation_usage`, written when
   the response arrives (not when the draft is saved: a failed build is still a
   bill). The retry without `max_tokens` adds a second row with the same
   `call_id`; the `local` provider writes nothing. Cost comes from `usage_rates`
   (append-only, seeded from `app/usage_pricing.py` on start) and is stored in
   integer micro-units of the currency. DeepSeek bills by UTC window (peak on
   weekdays 01:00-04:00 and 06:00-10:00, half price otherwise); the window is part
   of the rate key.
4. A moderator sees only the calls they started by hand (regenerate, extra review,
   adapt, **Generate today's draft**); the scheduler's daily generation is not theirs.
   `GET /api/moderation/usage/overview|summary|rates` require a named session --
   the static `X-Moderator-Token` gets `403`, by design. A manual `POST /ops/ingest`
   or `POST /ops/publish-approved` is billed to whoever called it (the operations token
   shows as `moderator_api_user`); `POST /ops/scheduler/tick` is the scheduler's.
   `POST /api/moderation/usage/reprice` (`{"from":"YYYY-MM-DD","to":"YYYY-MM-DD"}`,
   at most a year) is admin-only, recomputes cost from stored tokens after a rate
   is added, and journals `usage_repriced` in the security log.
5. Honesty badges: `no usage data` -- the provider answered 200 without `usage`
   (cost `NULL`, not zero); `no rate` -- a model id missing from the price list
   (add a `Rate` to `BUILTIN_RATES` and run `reprice`); `failed: N` -- requests
   that errored or timed out (the provider may have charged; nothing confirms it).
6. Price freshness. No provider offers a price API, so once a day
   (`USAGE_RATES_SYNC_HOURS`) the scheduler does the next best thing: DeepSeek's
   price page is fetched and parsed (`USAGE_PRICE_SOURCE_DEEPSEEK`); for GigaChat
   and Alice AI ART a JSON feed is read if the owner configured one
   (`USAGE_PRICE_FEED_GIGACHAT`, `USAGE_PRICE_FEED_YANDEXART`; the format is in
   `app/usage_rate_sync.py`). Every attempt is a row in `usage_rate_checks`; the
   aside shows one state per provider: `current` (confirmed within
   `USAGE_RATES_STALE_HOURS`), `stale`, `check failed` with the reason, or `manual`
   (no source). A changed price is appended from the moment of the check; a changed
   page layout is a failed check, never a silently wrong price.
7. Prices by hand. An administrator can run the check with `Check prices now` and,
   when a source is missing or failing, enter a price in `Enter a price by hand`
   (provider, model, unit, window, currency, price, effective date). The row is
   appended, the ledger is repriced from that date, and the action is journalled as
   `usage_rate_added`. If a later row exists for the same model the form warns: use
   today's date to replace the current price. The built-in GigaChat prices come from
   a third-party quote, so the provider shows as `manual` until an administrator
   enters the verified price.
8. The chart. `Spend chart` under the tiles: a line or a histogram over any range
   (`From` / `To` in the desk's local time, quick buttons 24 hours / 7 days /
   30 days / 12 months) bucketed by hour, day, month or year; the currency toggles,
   dollars and roubles never share an axis. Hover shows a point; empty buckets are
   zeros. Data comes from `GET /api/moderation/usage/series`; more than 1 000 points
   (an hourly year) is refused with `422`.

Diagnostics:

```bash
python -c "import sqlite3; c=sqlite3.connect('data/service.sqlite3'); c.row_factory=sqlite3.Row; \
[print(dict(r)) for r in c.execute('select actor, trigger, kind, provider, model, status, input_tokens, input_cached_tokens, output_tokens, units, currency, cost_micros from generation_usage order by id desc limit 20').fetchall()]"
```

---

## 7a) Bilingual RU/EN checks

Russian is the source of truth; the English edition is a translation of the
finished `body_ru` produced by the same provider and stored in the `body_en`
column of the same tables (`post_drafts`, `published_posts`, `weekly_summaries`).

1. Generate a draft and confirm the English edition was stored:

```bash
sqlite3 data/service.sqlite3 "SELECT length(body_ru), length(body_en), json_extract(metadata_json,'\$.translation_provider') FROM post_drafts ORDER BY created_at DESC LIMIT 1;"
```

2. A public response carries both editions at once; the API has no `lang`
   parameter:

```bash
curl -s http://127.0.0.1:8000/api/public/posts/latest | python -m json.tool | grep -E '"(body|title)_(ru|en)"'
```

3. In the browser, the `RU | EN` switch in the top bar changes both the interface
   labels and the text of every publication without repeating a request. The
   choice is stored in `localStorage`, can be forced with `?lang=en`, and is
   inferred from the `/en/` path. The local server serves `/en/` exactly as the
   deployed static artifact does:

```bash
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8000/en/
```

4. Rebuild only the translation (text, cover and state stay untouched):

```bash
curl -s -X POST http://127.0.0.1:8000/api/moderation/<draft_id>/regenerate-translation \
  -H "X-Moderator-Token: change-me-token" -H "Content-Type: application/json" \
  -d '{"request_id":"manual-tr-1"}' | python -m json.tool
```

5. Records written before this feature have `body_en = NULL`. The public card
   falls back to the Russian text with a "Russian only" badge and the page keeps
   working. Recovery is the same `regenerate-translation` call.

6. Source headlines. Every link stores `language` — the language of the linked
   article — and, for a non-English source, `title_en`:

```bash
curl -s http://127.0.0.1:8000/api/public/posts/latest \
  | python -c "import json,sys; [print(l['language'], '|', l.get('title_en','-')[:40], '|', l['title'][:40]) for l in json.load(sys.stdin)['item']['source_links']]"
```

   On the English page a Russian source shows its translated headline with a
   **Russian original** badge; an English source is neither translated nor
   badged. The badge reports the language of the *article*, not of the headline,
   so it stays correct when no translation was produced — the original Russian
   headline is then shown with the same badge.

   Headline translation never blocks a release: `TRANSLATION_REQUIRED` does not
   cover it. With `CONTENT_PROVIDER=local` headlines are not translated at all
   and the English page shows the originals with the badge, which is the
   expected offline behaviour.

Notes:

- `TRANSLATION_REQUIRED=true` (default) makes the English edition as mandatory as
  the cover: without it a draft is neither stored nor published. If the
  translation provider is down and the daily release is blocked, set
  `TRANSLATION_REQUIRED=false`; the draft is then stored with
  `metadata_json.translation_error`.
- With `CONTENT_PROVIDER=local` the translation is a deterministic offline
  stand-in that states plainly that it was produced offline. It exists so the
  local profile and the test suite keep working while the English edition is
  mandatory, and must not reach production.
- Do not confuse this with `RU_RATIO`/`EN_RATIO`: that quota governs the language
  of the **source articles**, not the language of the publication.

## 7b) Editorial review checks (the multi-agent loop)

After generation an editor agent reads the body, scores it against seven
criteria, and the author issues a revision. The loop is capped by
`EDITORIAL_REVIEW_MAX_ROUNDS` (default 2, ceiling 3).

1. Review protocol of the latest draft:

```bash
curl -s -H "X-Moderator-Token: change-me-token" http://127.0.0.1:8000/api/moderation/pending \
  | python -c "import json,sys; r=json.load(sys.stdin)['items'][0]['editorial_review']; print(json.dumps(r, ensure_ascii=False, indent=2))"
```

   `ready` is decided by the service, not by the word the model chose: it is true
   only when the editor answered `approve`, left no `blocker`/`major` issue, and
   reported no score below `EDITORIAL_REVIEW_MIN_SCORE`.

2. The whole agent dialogue, with round numbers and answers:

```bash
curl -s -H "X-Moderator-Token: change-me-token" http://127.0.0.1:8000/api/moderation/<draft_id>/prompts \
  | python -c "import json,sys; [print(i['kind'], '| round', i['round'] or '-', '|', len(i['response']), 'chars of answer') for i in json.load(sys.stdin)['items']]"
```

   The same cards appear in the console under **Editorial desk → Generation
   prompts** as `editorial_review`, `editorial_fact_check` and
   `editorial_revision`. The **Editorial review** panel above them carries the
   verdict and the scores.

Notes:

- The loop never fails a generation. An unreachable provider, an unreadable
  verdict and an empty revision all end it and keep the text that entered it; the
  reason lands in `metadata_json.editorial_review_error` and the panel shows
  «Сбой проверки» with it (`structured-answers-v1`).
- An empty **decision history** on a new draft is not a failed review: the auto
  cycle writes its protocol to `metadata_json` and the prompt log, not to
  `moderation_events`. If the text network returned no body, the offline
  template writes the post, review does not start, and the reason is in the
  panel and in `content_generation_error`. The usual DeepSeek V4 case is
  thinking left on (the form defaults to `enabled`; an old sparse preset still
  treats omit as on) plus the historic 40s cut-off, which returns `TimeoutError`,
  the offline template and no review. A preset with `thinking=enabled` and a tight
  `max_tokens` returns HTTP 200, empty `content`, `finish_reason=length`, because
  the budget was spent on reasoning. The `post_summary` card then shows
  `empty completion (finish_reason=length, reasoning_tokens=…)` without the
  chain-of-thought text. To turn reasoning off, set `disabled` in fine-tuning.
- `EDITORIAL_REVIEW_MAX_ROUNDS=0` disables the loop entirely. It is the kill
  switch when generation gets too slow: each round costs 2-3 extra model calls
  (editor, fact-checker, revision) and generation is synchronous.
- `EDITORIAL_FACT_CHECK_ENABLED` turns on the fact-checker, which reads every
  version the editor reads (`openspec/changes/editorial-chain-handoff-v1`).
  It verifies claims **against the supplied sources**: there is no external
  verification in this service, so a plausible error copied faithfully from a
  source will not be caught. Doubts the model raises from its own knowledge
  become advisory notes and never block publication.
- With `CONTENT_PROVIDER=local` no review runs and not a single prompt is logged:
  there is no offline critic, and a stub pretending to be one would mislead. A
  local draft carries no `editorial_review_*` metadata at all.
- Telegram/MAX adaptation has a **separate** loop, capped by
  `MESSENGER_EDITORIAL_REVIEW_MAX_ROUNDS` (default 3, ceiling 3). Extra cycles
  (1–5 per request) run from the version dialog against the saved override.
  Dzen stays a single rewrite and does not use this budget.

## 8) Local test suite (recommended before commits)

Run all tests:

```bash
pytest -q
```

Run focused tests:

```bash
pytest -q tests/test_calendar_logic.py tests/test_dedup.py tests/test_state_machine.py
pytest -q tests/test_integration_pipeline.py tests/test_scheduler_tick.py
pytest -q tests/test_moderation_api_auth.py tests/test_moderation_idempotency.py
pytest -q tests/test_edge_cases.py tests/test_local_demo_content.py
pytest -q tests/test_publication_archive.py tests/test_deployment_artifacts.py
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
print('published_posts', c.execute('select count(*) from published_posts').fetchone()[0]); \
print('generation_usage', c.execute('select count(*) from generation_usage').fetchone()[0]); c.close()"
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
- `PUBLISH_TIME` must be `HH:MM` in 24h format (`00:00`–`23:59`).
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

### No draft is created and `post_drafts` stays empty

Two independent causes produce the same symptom.

1. The draft window has not opened yet. It opens at `PUBLISH_TIME` minus `DRAFT_LEAD_TIME_HOURS`,
   so with `PUBLISH_TIME=18:00` and `DRAFT_LEAD_TIME_HOURS=3` a tick does nothing but return
   `waiting_draft_window` until 15:00 local time, and an empty queue before that is expected.
   `GET /api/pipeline/status/latest` spells the opening time out in the `scheduler` stage. Lower
   `PUBLISH_TIME`, raise `DRAFT_LEAD_TIME_HOURS` (max 24, which opens the window at `00:00`), or use
   **Generate today's draft** in the review queue / `POST /api/moderation/generate` to prepare it now.
2. Generation ran and failed. Because `IMAGE_REQUIRED=true` makes the cover mandatory, a failing
   image provider discards the whole draft, including the already generated `body_ru`. Check
   `GET /api/pipeline/status/latest`: `last_error` and the `scheduler` stage carry the provider
   reason. The same happens when the mandatory translation is missing
   (`TRANSLATION_REQUIRED=true`): a selected external LLM never falls back to the offline stub.

### GigaChat: `translation failed: gigachat returned no translation`

OAuth at `GIGACHAT_OAUTH_URL` returned no access token. The exception (often TLS without the
MinTsifry CA) used to be swallowed: the author fell back to local, GigaChat translation does
not, and the toast blamed an empty translation.

The service retries GigaChat OAuth and chat without verifying the chain, as
`scripts/check_sources.py` already does. If a token is still missing, `last_error` carries the
transport reason (`HTTP 401`, `URLError`, `gigachat oauth returned no access_token`) instead of
the generic translation phrase.

### Image generation fails with `URLError: _ssl.c:1063: The handshake operation timed out`

Cause:
- The TCP connection to `llm.api.cloud.yandex.net` succeeds but the TLS handshake never completes.
  This is network-side filtering on the SNI hostname, not a service or credentials problem.

Confirm:

```bash
python -c "import socket,ssl;h='llm.api.cloud.yandex.net';s=socket.create_connection((h,443),timeout=15);print('tcp ok');ssl.create_default_context().wrap_socket(s,server_hostname=h);print('tls ok')"
```

A `tcp ok` line followed by a handshake timeout confirms SNI-based filtering. Verify it from a
different network or VPN; the same command from an unfiltered network prints `tls ok`.

Workarounds while the network is filtered:
- Run the service from a network that can reach Yandex Cloud (for example the Yandex Cloud VM used
  for production).
- For local UI and flow work, set `IMAGE_PROVIDER=local` to use the deterministic offline SVG cover.
  Do not use this for production content.

### Feed shows `RSS item from ...` or a broken cover

Cause:
- An older published row was generated from plumbing stubs (`RSS item from {feed}` + `https://images.local/...`). New code does not rewrite already published posts.

Fix:
1. Confirm `.env` uses `SOURCE_PROVIDER=local` or empty RSS/GNews with `auto`.
2. Restart the app so it loads the current code.
3. `POST /ops/ingest`, approve, then `POST /ops/publish-approved`.
4. Refresh `http://127.0.0.1:8000/` and confirm the latest post is an analytical piece with a visible SVG cover and a meta line of the shape `<date> · <time> · <locale>`.

### Browser shows plain JSON instead of layout

Cause:
- `/feed` is an API endpoint and intentionally returns JSON.

Fix:
- Open the integrated Web UI at `http://127.0.0.1:8000/` for rendered layout.

### Moderation call returns `401`

Cause:
- Missing/expired session cookie or wrong token for compatibility mode.

Fix:
- For browser/UI flow use `POST /api/auth/login` before moderation requests.
- For script flow ensure token in request equals `MODERATOR_TOKEN` in `.env`.
- Restart service after `.env` changes.

### Moderation call returns `draft not found`

Cause:
- Invalid `draft_id` or draft was never created in current DB.

Fix:
- Re-run draft creation and use fresh `draft_id`.

### Duplicate moderation request behavior

`request_id` in `moderation_events` is unique by design.
- Re-sending same `request_id` is idempotent and should not duplicate event rows.

### The Spend tab shows "no rate" or "no usage data"

`no rate` -- `usage_rates` has no row for that provider/model pair (usually after a change
of `DEEPSEEK_MODEL` or of the preset): add a `Rate` to `BUILTIN_RATES`
(`app/usage_pricing.py`), restart the service (seeding is idempotent) and call
`POST /api/moderation/usage/reprice` for the period. `no usage data` -- the provider answered
`200` without a `usage` object; the row keeps a `NULL` cost and repricing cannot value it.
Both are left out of the total and reported in the warning above the blocks.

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
6. Real-provider checks done for DeepSeek, GigaChat, and Alice AI ART (section 3.2); for the image provider, save the `scripts/check_sources.py` output showing the endpoint, the model and the returned image.

## Access, audit and recovery

Moderator accounts live in SQLite. `MODERATOR_LOGIN` and `MODERATOR_PASSWORD_HASH` in `.env`
**seed** the first one (role `admin`) at first start; after that the database is authoritative
and editing `.env` no longer changes the password.

Generate a password hash with:

```bash
python -m app.manage_moderator hash-password
```

In the container of the local `docker-compose.yml`: `docker compose exec api python -m
app.manage_moderator hash-password`. On the production VM the command names the production
compose file: `docs/deployment/deployment-guide.ru.md`, «Доступ, аудит и восстановление».
The password is read from the terminal or stdin, never from command-line arguments -- those are
visible in `ps` and land in shell history.

The **Доступ / Access** tab carries active sessions, the sign-in journal, email verification, the
second-factor switch, credential change, Yandex ID linking, and -- for an administrator -- a
Мои/Все switch over the live sessions of the whole service, the user list with invitations, and
the session history filtered by account, status and period. A moderator and a guest reach only
their own sessions: the self-service listing is filtered by account, and ending a session that is
not theirs answers "not available".

Generation spend (the **Spend** tab, `GET /api/moderation/usage/*`) sits behind the named-account
gate: an administrator sees every call and the by-initiator block, a moderator only the calls
they started by hand; `X-Moderator-Token` gets `403`. Repricing
(`POST /api/moderation/usage/reprice`) is admin-only and journalled as `usage_repriced`.

**A forgotten password, locally.** Set `PASSWORD_RESET_ENABLED=true` in `.env` and restart:
the sign-in dialog shows «Забыли пароль?» (`GET /api/auth/session` reports
`"password_reset": true`). Ask for a link by login or address of a non-administrator account with
a confirmed address; with the local mail sender the message, and the
`{FRONTEND_BASE_URL}/#reset=<id>.<secret>` link in it, is printed in the service's terminal
(never in production). Open the link in the browser: the dialog opens on «Новый пароль»; after
saving, every session of the account is ended and you sign in with the new password.

**If nobody can sign in** (the full ladder: `docs/deployment/06-access-manual-setup.ru.md` §8):
`python -m app.manage_moderator reset-password --login <login>` sets a new password on an existing
account -- the administrator's only way back -- and ends its sessions (in the local container:
`docker compose exec api python -m app.manage_moderator reset-password --login <login>`);
`X-Moderator-Token` still reaches the operations endpoints; `MODERATOR_BOOTSTRAP_RESET=true`
re-seeds the account from `.env` at startup (refused in production) with the hash that
`python -m app.manage_moderator hash-password` prints.

Cookies issued by the previous format are not accepted, so everyone signs in once more after
deploying this. Behind a reverse proxy `TRUSTED_PROXY_IPS` is required.
