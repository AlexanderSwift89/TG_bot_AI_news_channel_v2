# Deployment Preparation

This document describes the prepared production topology. It does not deploy or
provision external resources.

## Target topology

- `https://signal-desk.example`: static files from `app/static/` on REG.RU.
- `https://api.signal-desk.example`: the FastAPI container on Yandex Cloud.
- A persistent Yandex Cloud disk mounted at `/app/data` for SQLite.
- HTTPS on both hosts. Keep the frontend and API under the same parent domain.

Using sibling domains keeps the moderator session same-site. Hosting the API only
on an unrelated `*.yandexcloud.net` domain requires `SameSite=None` and can fail
when a browser blocks third-party cookies.

## Backend configuration

Copy `.env.production.example` to the secret/runtime configuration and replace
every `REPLACE_WITH_...` value. Do not commit the resulting file.

Generate a moderator password hash:

```bash
python -c 'import hashlib,secrets; p=input("Password: ").encode(); s=secrets.token_urlsafe(18); i=390000; print("pbkdf2_sha256$%d$%s$%s" % (i,s,hashlib.pbkdf2_hmac("sha256",p,s.encode(),i).hex()))'
```

Production startup fails closed unless:

- demo login is disabled;
- a PBKDF2-SHA256 moderator password hash is configured;
- the operations token and session secret differ from development defaults;
- the session secret is at least 32 characters;
- secure cookies are enabled.

Set `CORS_ALLOW_ORIGINS` to the exact HTTPS frontend origin. Wildcards are not
compatible with credentialed requests.

## Frontend configuration

Upload these files to the REG.RU document root:

- `app/static/index.html`
- `app/static/runtime-config.js`

Before upload, set the deployed `runtime-config.js`:

```javascript
window.SIGNAL_DESK_CONFIG = Object.freeze({
  apiBaseUrl: "https://api.signal-desk.example",
  demoLoginEnabled: false,
});
```

The same `index.html` remains usable locally. When FastAPI serves it,
`/runtime-config.js` is generated from backend settings and `apiBaseUrl` defaults
to the current origin.

## Yandex Cloud runtime constraints

The current service is suitable for one VM/container process with one persistent
SQLite volume. Do not scale it to multiple replicas: SQLite and the in-process
scheduler do not provide distributed coordination.

For the first deployment:

1. Run one container replica.
2. Mount a persistent disk at `/app/data`.
3. Expose the container through HTTPS on the API subdomain.
4. Restrict direct port `8000` access.
5. Back up `service.sqlite3` while writes are paused or by using SQLite's backup API.
6. Check `GET /healthz` and an unauthenticated `GET /api/auth/session`.

Moving to multiple replicas requires a shared database and a single durable
scheduler/worker before horizontal scaling.

## Local parity

Local offline profile:

```bash
cp .env.example .env
pip install .[dev]
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Local external-integration profile remains supported. Keep the same command and
configure live RSS/GNews, DeepSeek or GigaChat, and YandexART credentials in
`.env`; use `SOURCE_PROVIDER=real`, `CONTENT_PROVIDER=auto`, and
`IMAGE_PROVIDER=auto`.

## Pre-deployment verification

```bash
pytest -q
docker build -t signal-desk:local .
docker run --rm --env-file .env -p 8000:8000 -v signal-desk-data:/app/data signal-desk:local
```

Then verify:

- guest UI has no Daily brief, Editorial desk, or Release control;
- demo access is absent when `DEMO_LOGIN_ENABLED=false`;
- moderator sign-in, session restore, sign-out, and invalid-password handling;
- authenticated moderation and publication;
- CORS from the exact frontend origin;
- database persistence after a container restart;
- external provider calls from the local external-integration profile.
