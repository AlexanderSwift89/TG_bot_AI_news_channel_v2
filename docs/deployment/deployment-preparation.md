# Deployment Preparation

The production path is implemented and documented in
[`deployment-guide.ru.md`](deployment-guide.ru.md). Click-by-click instructions
for each external service are in the same directory; start from
[`README.md`](README.md).

## Prepared topology

- Static frontend on REG.RU.
- One FastAPI replica on a Yandex Cloud VM.
- Caddy terminates HTTPS and proxies to the private API container.
- A persistent Yandex Cloud disk is mounted at
  `/opt/signal-desk/data` and exposed to the container as `/app/data`.
- GitHub Actions tests the project, publishes an immutable GHCR image tagged
  with the commit SHA, deploys the backend over SSH, and uploads the frontend
  over SFTP.
- The backend deployment creates a SQLite backup and automatically returns to
  the previous image if the new container fails its health check.

The single-replica rule is mandatory for the current SQLite and in-process
scheduler design. Horizontal scaling requires a shared database and a durable
single scheduler/worker first.

## Canonical commands

Local verification:

```bash
pytest -q
docker compose up --build -d
curl -fsS http://127.0.0.1:8000/healthz
```

Production frontend artifact:

```bash
python scripts/build_frontend.py \
  --api-base-url https://api.ainewsdesk.ru \
  --site-url https://ainewsdesk.ru
```

Public production smoke:

```bash
YANDEX_LOGIN_ENABLED=true sh deploy/smoke-test.sh \
  https://api.ainewsdesk.ru \
  https://ainewsdesk.ru
```

`YANDEX_LOGIN_ENABLED` must match `PRODUCTION_YANDEX_LOGIN_ENABLED`. Omit it
(or set `false`) when the Yandex ID button is not enabled. The smoke check
requires `apiBaseUrl` in `runtime-config.js`, no `demoLoginEnabled` field, and
a matching `yandexLoginEnabled` flag.

Use the Russian guide for Yandex Cloud disk mounting, VM configuration,
production environment variables, DNS, REG.RU SFTP, GitHub Environment secrets,
first deployment, backup, rollback, and troubleshooting.
