# AI News Desk

Web service [ainewsdesk.ru](https://ainewsdesk.ru): AI news collection → a daily RU/EN post
with a cover → **mandatory human moderation** → publication to the site → adaptation and
delivery to external channels (Telegram, MAX, Dzen) → a spend ledger for model calls.

> Current stage is "Platform": every material has an owner (a moderator account).
> In production **only MAX** is connected; Telegram and Dzen are implemented and covered by
> tests, but not connected — see [CLAUDE.md](CLAUDE.md). The Russian version is canonical:
> [README.md](README.md).

## Name

| Name | What it is |
|---|---|
| **AI News Desk** | the product, the public site `ainewsdesk.ru` |
| `ai-news-web-service` | the Python package and the Docker image |
| `TG_bot_AI_news_channel_v2` | the repository (a historical name; there is no bot — Telegram is only a publication surface) |
| `signal-desk` (`/opt/signal-desk`) | the on-VM infrastructure (compose project) |

Do not rename — [CLAUDE.md](CLAUDE.md).

## Idea, uniqueness, audience

**Idea.** The service collects news on the topic of the day itself (RSS + GNews), prepares a
daily post in Russian and English with a cover, and **publishes nothing without a person**: a
moderator approves, edits or regenerates the material — only then it goes to the site and the
channels. Every paid model call is written to the ledger, so the cost of a post is known.

**Uniqueness.**

- Mandatory human moderation covers external channels too: the pipeline never publishes on its own.
- A platform without "one instance per client": the owner of a material is an account, each
  moderator runs their own line into their own channels (decision 6 — a revision of decision 1 —
  in [product-decisions.md](openspec/specs/product-decisions.md)).
- The cost of a post is known: the spend ledger and the "Spend" tab.
- The topic plan is set by the moderator — no weekly random rotation.
- An affordable stack (DeepSeek, GigaChat, Alice AI ART) without a crawler of our own or model training.

**Audience.** The editorial team (an administrator + moderators), site and channel readers, and
presale business customers — pilots from IT integrators, EdTech, fintech and B2B SaaS of 50–500
people ([presale-playbook.ru.md](docs/sales/presale-playbook.ru.md)).

## Features

- **A daily post and a Sunday digest** in RU/EN from one draft, with a cover; a reversible
  lifecycle: approve / publish / unpublish / hide / restore / reopen.
- **Multi-agent editorial review**: an editor scores the text against criteria, the author
  rewrites, a fact-checker verifies grounding in sources; readiness is decided by Python, not by
  the model.
- **A post structure contract**: the skeleton is quoted verbatim in prompts, checked by
  measurements and repaired mechanically — a "wall of text" is impossible.
- **Covers with history**: a gallery of every cover of a material, switching without a new paid
  call, an art-director prompt or the moderator's own prompt.
- **Telegram / MAX / Dzen channels**: their own version of the text per channel, model
  adaptation, their own schedule and message retraction; in production — MAX.
- **The moderator console**: day-grouped queues, "Spend", topics, the RU/EN quota, presets and
  the model catalogue.
- **Access and audit**: admin / moderator / guest roles, a second factor, Yandex ID,
  invitations, an event journal, a password policy; the administrator is one `ADMIN_EMAIL` with
  a mandatory second factor.
- **A channel showcase** `/c/`: a public page of a moderator's channel, weeks and "Share".
- **Presale**: the "For business" page `/business/`, the `/privacy/` policy, lead intake.

Limitations: one API replica (SQLite and the in-process scheduler do not scale horizontally),
the sitemap holds two locale roots, moderation reminders go to the process log only.

## Next steps

**Product.**

- **A moderator pilot of ≥ 5 working days** — the fifteen-point transition act
  ([01-acceptance.md](docs/platform/01-acceptance.md)).
- **Per-post cost from production** — the G2 business-plan gate, the weekly figure is not yet
  captured ([product-decisions.md](openspec/specs/product-decisions.md)).
- **Presale**: a lead from "For business" → a free two-week pilot (exit — ≥ 8 approved posts and
  a connected channel) → "on request" pricing ([presale-playbook.ru.md](docs/sales/presale-playbook.ru.md)).
- **"On request" channels**: Telegram and Dzen are ready and waiting for a client.
- **"The client's niche and sources"** — mandatory before the first non-AI client: sources must
  be configurable without a release (for now — only via `.env`).
- **Discovery v2** — the plan for better news search ([00-team-prompt.md](docs/discovery/00-team-prompt.md)).
- **Stages**: 1.2 stabilization → 2 a second tenant → 3 maturity → 4 platform
  ([§7](openspec/specs/service-spec-v1.md)).
- Technical debt — the [stage1.1 registry](docs/review/findings/stage1.1/00-registry.md#очередь-на-ближайшую-сессию-владелец-реестра-этот-раздел-р-6);
  the product backlog — [00-registry.md](docs/platform/00-registry.md#бэклог).

## Run locally

```bash
cp .env.example .env
pip install -U pip
pip install .[dev]
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

- Web UI: `http://127.0.0.1:8000/`; OpenAPI: `/docs` (disabled in production).
- The local profile keeps demo moderator access enabled.
- The full walkthrough and diagnostics — [docs/runbook-local.ru.md](docs/runbook-local.ru.md)
  (Russian).

## Libraries and resources

**Stack:** Python ≥ 3.11, FastAPI, uvicorn, pydantic v2, SQLite; `cryptography` (AES-GCM for
channel credentials), `tzdata`. Dev: pytest, ruff, httpx2, pytest-cov (coverage floor 89 %).
The rationale for each dependency — [pyproject.toml](pyproject.toml).

**External resources** (keys live in `.env` on the VM, never in the repository):

| Resource | Purpose |
|---|---|
| DeepSeek API | text models: post, review, translation |
| GigaChat (Sber) | an alternative text provider |
| Alice AI ART (Yandex Cloud) | post and digest covers |
| GNews + RSS feeds | news sources |
| SMTP (Yandex Cloud Postbox) | sign-in codes, invitations, leads |
| Yandex ID OAuth | an additional way to sign in |
| Telegram Bot API | a surface (not connected in production) |
| MAX Bot API | a surface (the only one in production) |
| Dzen (RSS, pull) | a surface (not connected in production) |

## Technical notes

**Data collection.** The topic of the day from the moderator's plan → RSS + GNews on the topic's
keywords → normalization (canonical URLs, deduplication) → quality and freshness scoring → the
RU/EN quota (70/30 by default) → picking 10 sources → generation. Raw news is written to the
database before any model calls.

**Prompting.** A dedicated system prompt per step: post, digest, translation, channel
adaptation, editor, fact-check, revision, art director. The structure contract has three
enforcement points: the skeleton is quoted verbatim → `analyze_structure()` measurements →
mechanical repair by `normalize_structure()`. A multi-agent editor → author → fact-check loop
(2 rounds by default, ceiling 3, score threshold 4/5): the editor answers JSON, readiness is
decided by Python, for channels there is the `messenger_blockers` veto. Source headlines are
translated in one batch. Covers: a text model writes the prompt as an art director → Alice AI ART.

**Models.** Defaults are `deepseek-v4-flash` (text) and `aliceai-image-art-3.0` (covers);
alternatives are `deepseek-v4-pro`, `deepseek-v4-flash-vision-exp`, the GigaChat-2 family and
local stubs. `deepseek-chat` has not worked since 2026-07-24. The provider is chosen in the
console; the model catalogue refreshes with a live `/models` request.

**Storage.** One SQLite file `data/service.sqlite3` (25 tables), one connection for all server
threads under `db.lock`; migrations by `PRAGMA user_version` (v1–v4); material metadata uses the
`metadata_json` codec. The `generation_usage` ledger: tokens and integer micro-units of money,
append-only rates with repricing of the past. Channel credentials are sealed with AES-GCM under
`SURFACE_SECRET_KEY`. The network never runs under `db.lock`: model calls run under
`generation_lock` (lock order "generator → database").

**Background jobs.** Three `PeriodicJob` threads: `surface_dispatch` (channel delivery),
`price_check` (rate sync), `editorial_tick` (the calendar: moderation SLA, reminders,
publications, the daily draft, the digest); marks are exposed in `/readyz`.

## Deployment

**Where.** Yandex Cloud: a non-preemptible Ubuntu 22.04 VM (2 vCPU / 2 GB), a separate disk for
SQLite, a static IP; on the VM Caddy → one FastAPI replica, code in `/opt/signal-desk`. REG.RU:
site static files and DNS (`ainewsdesk.ru`, `api.ainewsdesk.ru`). GitHub Actions: CI (lint,
tests, coverage, frontend build) → an immutable image in GHCR → deploy (SSH to the VM, SFTP,
smoke test).

**Why.** Yandex Cloud is a Russian provider: ruble billing, a Russian console, and in one account
the VM, the data disk, mail for sign-in codes and the Alice AI ART key. REG.RU — the domain and
the static hosting with one registrar: DNS, HTTPS and uploads in one dashboard. GitHub — the
team's familiar CI/CD: deploy on push to `main`, rollback to the previous commit without
infrastructure of our own. Caddy issues and renews certificates itself. One replica is a
deliberate simplicity: a reliable copy matters more than scale at this stage, and the VM's
preemptible mode is off so a post never misses its publication time.

**User interaction.** Reader: the RU/EN showcase, the channel showcase `/c/`, posts in MAX
("Read more" opens the post card). Editorial team: the console — sign-in with 2FA, open
registration → the guest role → a moderator-rights request. Business visitor: `/business/` with
a lead form (intake is switched on by the administrator).

**Operations.** An SQLite backup before every deploy and a nightly timer (`VACUUM INTO`);
recovery with `restore-backend.sh` — a level-A drill was held on 2026-09-22; schema migrations
only with a "before/after" snapshot of counters; rollback — with the image and static files of
the previous commit. The operator command on the VM:
`cd /opt/signal-desk && docker compose --env-file .release.env -f compose.production.yml exec api python -m app.manage_moderator hash-password`
(the access-recovery ladder — [06-access-manual-setup.ru.md](docs/deployment/06-access-manual-setup.ru.md) §8,
Russian). Service health — `/healthz` (does not touch the database) and `/readyz` with
background-job marks. Details — [docs/deployment/deployment-guide.ru.md](docs/deployment/deployment-guide.ru.md)
(Russian).

## Where next

**Vision.** A turnkey "content factory" for B2B (media monitoring, aggregators, SaaS for SMM
and editorial teams): the client names a niche — the service runs a daily feed in their
channels with mandatory human control and a known per-post cost; the offer promises only what
works in production ([00-team-prompt.md](docs/discovery/00-team-prompt.md),
[presale-playbook.ru.md](docs/sales/presale-playbook.ru.md)).

**Growth.** The administrator's showcase → moderators' lines and `/c/` showcases → a second
tenant on the same code → a platform ([§7](openspec/specs/service-spec-v1.md)).

**Documentation** (mostly Russian):

- [CLAUDE.md](CLAUDE.md) — agent context; [CHANGELOG.md](CHANGELOG.md) — change history;
  [product-decisions.md](openspec/specs/product-decisions.md) — owner decisions;
  [README.md](README.md) — the Russian version.
- [docs/platform/00-registry.md](docs/platform/00-registry.md) — the "Platform" stage plan;
  [docs/deployment/README.md](docs/deployment/README.md) — operations; [docs/runbook-local.ru.md](docs/runbook-local.ru.md) — local run.
- [the findings registry](docs/review/findings/stage1.1/00-registry.md) — technical debt;
  [the archived previous README](docs/readme-archive-en.md) — moved without translation.
