# Yandex Cloud VM Deploy Template

## 1) Prepare VM

- OS: Ubuntu 22.04
- Install Docker and Docker Compose plugin
- Open inbound `8000/tcp` only for trusted networks

## 2) Runtime env

Copy `.env.example` to `.env` and set:

- `MODERATOR_TOKEN`
- `YANDEX_ART_API_KEY`
- `GNEWS_API_KEY`
- optional `DEEPSEEK_API_KEY` / `GIGACHAT_API_KEY`

## 3) Pull and run image

```bash
docker login ghcr.io -u <github-user>
docker pull ghcr.io/<org-or-user>/<repo>/ai-news-web-service:<tag>
```

Create `docker-compose.yml` with image tag and persistent volume for `/app/data`.

```bash
docker compose up -d
docker compose logs -f
```

## 4) SSH deploy flow (template)

1. Build and push image from CI.
2. SSH to VM.
3. Update `.env` and image tag.
4. `docker compose pull && docker compose up -d`.
5. Verify:
   - `/feed` is reachable.
   - DB file persists after restart (`./data/service.sqlite3`).
