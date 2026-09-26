# Yandex Cloud VM Deploy Reference

The canonical step-by-step guide is
[`docs/deployment/deployment-guide.ru.md`](../docs/deployment/deployment-guide.ru.md).
Console-by-console instructions for Yandex Cloud, REG.RU, GitHub, and the content
providers live in [`docs/deployment/`](../docs/deployment/README.md).

VM runtime layout:

```text
/opt/signal-desk/
├── .env
├── .deploy.env
├── .release.env
├── compose.production.yml
├── data/                 # persistent Yandex Cloud disk mount
├── caddy_data/
├── caddy_config/
└── deploy/
    ├── Caddyfile
    ├── deploy-backend.sh
    ├── rollback-backend.sh
    └── smoke-test.sh
```

Normal deployment is performed by `.github/workflows/deploy.yml` after a
successful `main` CI run. Manual backend deployment:

```bash
cd /opt/signal-desk
APP_DIR=/opt/signal-desk sh deploy/deploy-backend.sh \
  ghcr.io/<owner>/<repository>/ai-news-web-service:<commit-sha>
```

Manual rollback:

```bash
cd /opt/signal-desk
APP_DIR=/opt/signal-desk sh deploy/rollback-backend.sh
```

Do not expose port 8000 publicly. Caddy is the only public entry point on ports
80/443. Keep one API replica and mount the persistent data disk at
`/opt/signal-desk/data`. The production Caddyfile also serves a restrictive
API `robots.txt` (`Disallow: /`, with `Allow` for `/feeds/`, `/news/`, `/digest/`
and `/api/images/` so messengers can fetch a cover) and adds
`X-Robots-Tag: noindex, nofollow` on the API host; indexing is enabled for the
REG.RU frontend and, on the API host, only for the Dzen feed and the publication
pages, which set their own header (`news-robots-single-source-v1`).
