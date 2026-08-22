# Yandex Cloud VM Deploy Template

## 1) Prepare VM

- OS: Ubuntu 22.04
- Install Docker and Docker Compose plugin
- Open inbound `8000/tcp` only for trusted networks

## 2) Runtime env

Copy `.env.example` to `.env` and set:

- Environment/network: `APP_ENV=production`, exact `CORS_ALLOW_ORIGINS`, `PUBLIC_API_BASE_URL`, and `DEMO_LOGIN_ENABLED=false`.
- Auth/session: `MODERATOR_LOGIN`, `MODERATOR_PASSWORD_HASH`, `SESSION_SECRET`, `SESSION_COOKIE_NAME`, `SESSION_TTL_MINUTES`, secure cookie settings, and `MODERATOR_TOKEN`.
- Storage/runtime: `SQLITE_PATH=/app/data/service.sqlite3`, `SCHEDULER_ENABLED`, `SCHEDULER_INTERVAL_SECONDS`, `SCHEDULER_AUTO_PUBLISH_APPROVED`.
- Sources/providers: `RSS_URLS`, `GNEWS_API_KEY`, `YANDEX_ART_API_KEY`, `YANDEX_ART_FOLDER_ID`.
- Optional text providers: `DEEPSEEK_API_KEY`, `GIGACHAT_API_KEY`.

Start from `.env.production.example`, generate the PBKDF2-SHA256 password hash as documented in `docs/deployment-preparation.md`, and use non-default secrets. Keep the complete set of business configuration variables; the list above highlights deployment-critical values.

## 3) Pull and run image

The current `.github/workflows/ci.yml` builds and pushes images from `main` to GHCR. It does not push to Yandex Container Registry.

```bash
docker login ghcr.io -u <github-user>
docker pull ghcr.io/<org-or-user>/<repo>/ai-news-web-service:<git-sha>
```

Use the repository's existing `docker-compose.yml`. For the VM, replace the service's local `build` source with the pulled GHCR `image` tag (or maintain an environment-specific override), while preserving `.env`, port `8000:8000`, and the persistent `./data:/app/data` mount.

```bash
docker compose up -d
docker compose logs -f
```

## 4) SSH deploy flow (template)

This is a manual/planned deployment flow; SSH deploy is not implemented in the current GitHub Actions workflow.

1. Let CI build and push the image to GHCR.
2. SSH to VM.
3. Update `.env` and image tag.
4. `docker compose pull && docker compose up -d`.
5. Run the canonical checks below.

## 5) Canonical verification

Verify the dedicated health endpoint and the public API:

```bash
curl -fsS http://127.0.0.1:8000/healthz
curl -fsS http://127.0.0.1:8000/api/public/posts/latest
```

Verify session authentication:

```bash
curl -fsS -X POST http://127.0.0.1:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -c cookies.txt \
  -d '{"login":"<moderator-login>","password":"<moderator-password>"}'

curl -fsS http://127.0.0.1:8000/api/moderation/pending \
  -b cookies.txt
```

Also verify that an unauthenticated `GET /api/moderation/pending` returns `401`, and that the DB file survives `docker compose restart` in the mounted data directory.

For complete local/API checks, use `docs/runbook-local.md` or `docs/runbook-local.ru.md`; record pending manual evidence in `docs/manual-scenarios-checklist.md`.
