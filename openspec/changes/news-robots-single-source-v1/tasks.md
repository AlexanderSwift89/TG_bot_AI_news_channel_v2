# Tasks: news-robots-single-source-v1

Пункт 7 очереди `docs/platform/00-registry.md`, волна 0 серии OR (ветка `owner-remarks`, релиз R1).

- [x] T1. Тесты вперёд: `tests/test_deployment_artifacts.py` — `@crawlable path /feeds/*`,
      `@private not path /feeds/* /news/* /digest/*`, `Allow: /digest/` сразу после `Allow: /news/`
      (`Allow: /api/images/` остаётся последним перед `Disallow: /`), смоук считает `X-Robots-Tag` на
      `/news/probe`. Проверка: тесты красные до правки.
- [x] T2. `deploy/Caddyfile`: сузить `@crawlable` до `/feeds/*`, вывести `/news/*` и `/digest/*` из
      `@private`, `Allow: /digest/` в `robots.txt`. `deploy/smoke-test.sh`: ни одного
      `X-Robots-Tag` на `/news/probe` и `/digest/probe` (на `404` приложение заголовка не ставит;
      поправка по ревью R1 — было «не больше одного»), проверка `all` на `/feeds/dzen.xml` остаётся.
      Проверка: `pytest tests/test_deployment_artifacts.py -q`, полный `pytest -q`.
- [x] T3. Документы: `docs/deployment/05-acceptance-ui.ru.md` шаг 11, `docs/deployment/07-surfaces.ru.md`
      (вариант A), `openspec/specs/service-spec-v1.md` §5 — ссылка на change; пункт 7 очереди вычеркнуть.
- [ ] T4. Деплой (GitHub Actions `deploy.yml` переносит `deploy/Caddyfile` на ВМ): после выкладки
      `curl -sI https://api.ainewsdesk.ru/news/probe` — ни одного `X-Robots-Tag`,
      `curl -sI https://api.ainewsdesk.ru/feeds/dzen.xml` — `x-robots-tag: all`, `robots.txt` содержит
      `Allow: /digest/`. Смоук-тест деплоя делает то же.
