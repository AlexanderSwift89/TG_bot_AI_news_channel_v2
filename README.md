# AI News Desk

Web-сервис [ainewsdesk.ru](https://ainewsdesk.ru): сбор AI-новостей → ежедневный пост RU/EN
с обложкой → **обязательная ручная модерация** → публикация на сайт → адаптация и доставка
во внешние каналы (Telegram, MAX, Дзен) → леджер расходов на модели.

> Текущий этап — «Платформа»: у каждого материала есть владелец (учётная запись модератора).
> В проде подключён **только MAX**; Telegram и Дзен реализованы и покрыты тестами, но не
> подключены — см. [CLAUDE.md](CLAUDE.md).

## Название

| Имя | Что это |
|---|---|
| **AI News Desk** | продукт, публичный сайт `ainewsdesk.ru` |
| `ai-news-web-service` | пакет Python и Docker-образ |
| `TG_bot_AI_news_channel_v2` | репозиторий (историческое имя; бота нет — Telegram лишь поверхность публикации) |
| `signal-desk` (`/opt/signal-desk`) | инфраструктура на ВМ (compose-проект) |

Имена не переименовывать — [CLAUDE.md](CLAUDE.md).

## Идея, уникальность, аудитория

**Идея.** Сервис сам собирает новости по теме дня (RSS + GNews), готовит ежедневный пост на
русском и английском с обложкой и **ничего не публикует без человека**: модератор одобряет,
правит или перегенерирует материал — и только после этого он уходит на сайт и в каналы.
Каждый платный вызов модели записывается в леджер, поэтому себестоимость поста известна.

**Уникальность.**

- Обязательная ручная модерация — и для внешних каналов тоже: поиск ничего не публикует сам.
- Платформа без «инстанса на клиента»: владелец материала — учётная запись, каждый модератор
  ведёт собственную линию в свои каналы (решение 6 — пересмотр решения 1 — в
  [product-decisions.md](openspec/specs/product-decisions.md)).
- Известная себестоимость поста: леджер расходов и вкладка «Расходы».
- План тем задаёт модератор — недельной случайной ротации нет.
- Доступный стек (DeepSeek, GigaChat, Alice AI ART) без собственного краулера и обучения моделей.

**Аудитория.** Редакция (администратор + модераторы), читатели витрины и каналов, а также
бизнес-клиенты предпродажи — пилоты из IT-интеграторов, EdTech, финтеха и B2B SaaS на
50–500 человек ([presale-playbook.ru.md](docs/sales/presale-playbook.ru.md)).

## Возможности

- **Ежедневный пост и воскресный дайджест** RU/EN из одной заготовки, с обложкой; обратимый
  жизненный цикл: approve / publish / unpublish / hide / restore / reopen.
- **Мультиагентная редактура**: редактор оценивает текст по критериям, автор переписывает,
  фактчекер проверяет опору на источники; решение о готовности принимает Python, а не модель.
- **Контракт структуры поста**: скелет цитируется в промптах дословно, проверяется замерами
  и чинится механически — «стена текста» невозможна.
- **Обложки с историей**: галерея всех обложек материала, смена без нового платного вызова,
  арт-директор-промпт или ручной промпт модератора.
- **Каналы Telegram / MAX / Дзен**: своя версия текста на канал, адаптация моделью, своё
  расписание и отзыв сообщений; в проде — MAX.
- **Кабинет модератора**: очереди по дням, «Расходы», тематики, квота RU/EN, пресеты, каталог моделей.
- **Доступ и аудит**: роли admin / moderator / guest, второй фактор, Yandex ID, приглашения,
  журнал событий, парольная политика; администратор — один адрес `ADMIN_EMAIL` с обязательным
  вторым фактором.
- **Витрина канала** `/c/`: публичная страница канала модератора, листание по неделям,
  «Поделиться».
- **Предпродажа**: страница «Для бизнеса» `/business/`, политика `/privacy/`, приём заявок.

Ограничения: одна реплика API (SQLite и внутрипроцессный планировщик не масштабируются
горизонтально), sitemap содержит два корня локалей, напоминания о модерации — только в лог
процесса.

## Дальнейшие шаги

**Продукт.**

- **Пилот модератора ≥ 5 рабочих дней** — акт перехода из 15 пунктов ([01-acceptance.md](docs/platform/01-acceptance.md)).
- **Себестоимость поста с прода** — шлюз G2 бизнес-плана, цифра за неделю ещё не снята ([product-decisions.md](openspec/specs/product-decisions.md)).
- **Предпродажа**: заявка с «Для бизнеса» → бесплатный пилот на две недели (выход — ≥ 8 одобренных
  постов и подключённый канал) → тарифы «по запросу» ([presale-playbook.ru.md](docs/sales/presale-playbook.ru.md)).
- **Каналы «по запросу»**: Telegram и Дзен готовы и ждут клиента.
- **«Ниша и источники владельца»** — до первого клиента не-ИИ ниши: источники без релиза (пока — только через `.env`).
- **Discovery v2** — план улучшения поиска новостей ([00-team-prompt.md](docs/discovery/00-team-prompt.md)).
- **Стадии**: 1.2 стабилизация → 2 второй арендатор → 3 зрелость → 4 платформа ([§7](openspec/specs/service-spec-v1.md)).
- Технический долг — [реестр stage1.1](docs/review/findings/stage1.1/00-registry.md#очередь-на-ближайшую-сессию-владелец-реестра-этот-раздел-р-6);
  продуктовый бэклог — [00-registry.md](docs/platform/00-registry.md#бэклог).

## Запуск локально

```bash
cp .env.example .env
pip install -U pip
pip install .[dev]
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

- Web UI: `http://127.0.0.1:8000/`; OpenAPI: `/docs` (в проде выключены).
- Локальный профиль оставляет демо-доступ модератора включённым.
- Полный сценарий и диагностика — [docs/runbook-local.ru.md](docs/runbook-local.ru.md).

## Библиотеки и ресурсы

**Стек:** Python ≥ 3.11, FastAPI, uvicorn, pydantic v2, SQLite; `cryptography` (AES-GCM для
кредов каналов), `tzdata`. Dev: pytest, ruff, httpx2, pytest-cov (порог покрытия 89 %).

**Внешние ресурсы** (ключи — в `.env` на ВМ, не в репозитории):

| Ресурс | Зачем |
|---|---|
| DeepSeek API | текстовые модели: пост, редактура, перевод |
| GigaChat (Сбер) | альтернативный текстовый провайдер |
| Alice AI ART (Yandex Cloud) | обложки постов и дайджестов |
| GNews + RSS-ленты | источники новостей |
| SMTP (Yandex Cloud Postbox) | коды входа, приглашения, заявки |
| Yandex ID OAuth | дополнительный способ входа |
| Telegram Bot API | поверхность (в проде не подключена) |
| MAX Bot API | поверхность (единственная в проде) |
| Дзен (RSS, pull) | поверхность (в проде не подключена) |

## Технические особенности

**Сбор данных.** Тема дня из плана модератора → RSS + GNews по ключевым словам темы →
нормализация (канонические URL, дедупликация) → оценка качества и свежести → квота RU/EN
(по умолчанию 70/30) → отбор 10 источников → генерация. Сырые новости пишутся в базу
до вызовов моделей.

**Промптинг.** Отдельные системные промпты на каждый шаг: пост, дайджест, перевод, адаптация
каналов, редактор, фактчек, ревизия, арт-директор. Контракт структуры обеспечивают три точки:
шаблон цитируется дословно → замеры `analyze_structure()` → механический ремонт
`normalize_structure()`. Мультиагентный цикл editor → author → fact-check (по умолчанию
2 раунда, потолок 3, порог оценки 4/5): редактор отвечает JSON, готовность решает Python,
для каналов — вето `messenger_blockers`. Заголовки источников переводятся одним батчем. Обложка:
текст-модель пишет промпт как арт-директор → Alice AI ART.

**Модели.** По умолчанию `deepseek-v4-flash` (текст) и `aliceai-image-art-3.0` (обложка);
альтернативы — `deepseek-v4-pro`, `deepseek-v4-flash-vision-exp`, семейство GigaChat-2,
локальные заглушки. `deepseek-chat` не работает с 2026-07-24. Провайдер выбирается в кабинете,
каталог моделей обновляется живым запросом `/models`.

**Хранилище.** Один SQLite-файл `data/service.sqlite3` (25 таблиц), одно соединение на все
потоки сервера под `db.lock`; миграции по `PRAGMA user_version` (v1–v4); метаданные материала —
кодек `metadata_json`. Леджер `generation_usage`: токены и целые микроединицы денег, тарифы —
append-only с пересчётом прошлого. Креды каналов шифруются AES-GCM под `SURFACE_SECRET_KEY`.
Сеть никогда не выполняется под `db.lock`: вызовы моделей идут под `generation_lock`
(порядок «генератор → база»).

**Фоновые задачи.** Три потока `PeriodicJob`: `surface_dispatch` (доставка в каналы),
`price_check` (сверка тарифов), `editorial_tick` (календарь: SLA модерации, напоминания,
публикации, черновик дня, дайджест); метки — в `/readyz`.

## Деплой

**Где.** Yandex Cloud: непрерываемая ВМ Ubuntu 22.04 (2 vCPU / 2 ГБ), отдельный диск под
SQLite, статический IP; на ВМ Caddy → одна реплика FastAPI, код в `/opt/signal-desk`. REG.RU:
статика сайта и DNS (`ainewsdesk.ru`, `api.ainewsdesk.ru`). GitHub Actions: CI (lint, тесты,
покрытие, сборка фронтенда) → иммутабельный образ в GHCR → deploy (SSH на ВМ, SFTP, смоук-тест).

**Почему.** Yandex Cloud — российский провайдер: оплата в рублях, консоль на русском, в одной
учётке ВМ, диск под данные, почта для кодов входа и ключ Alice AI ART. REG.RU — домен и статика
у одного регистратора: DNS, HTTPS и выкладка в одном кабинете. GitHub — привычный команде
CI/CD: деплой по push в `main`, откат к прошлому коммиту без своей инфраструктуры. Caddy сам
выпускает и продлевает сертификаты. Одна реплика — осознанная простота: надёжная копия важнее
масштаба, а прерываемый режим ВМ выключен, чтобы пост не пропустил время публикации.

**Взаимодействие с пользователем.** Читатель: витрина RU/EN, витрина канала `/c/`, посты
в MAX («Читать полностью» ведёт на карточку поста). Редакция: кабинет — вход с 2FA, открытая
регистрация → роль guest → заявка на права модератора. Бизнес-посетитель: `/business/` с формой
заявки (приём включает администратор).

**Операции.** Бэкап SQLite перед каждым деплоем и ночным таймером (`VACUUM INTO`);
восстановление `restore-backend.sh` — учение уровня A проведено 2026-09-22; миграции схемы —
только со снимком счётчиков «до/после»; откат — образом и статикой предыдущего коммита.
Команда оператора на ВМ: `cd /opt/signal-desk && docker compose --env-file .release.env -f compose.production.yml exec api python -m app.manage_moderator hash-password`
(лестница восстановления доступа — [06-access-manual-setup.ru.md](docs/deployment/06-access-manual-setup.ru.md) §8).
Здоровье сервиса — `/healthz` (не трогает базу) и `/readyz` с метками фоновых задач.
Подробности — [docs/deployment/deployment-guide.ru.md](docs/deployment/deployment-guide.ru.md).

## Куда дальше

**Видение.** «Контент-фабрика» под ключ для B2B (мониторинг СМИ, агрегаторы, SaaS для SMM и
редакций): клиент называет нишу — сервис ведёт ежедневную ленту в его каналах с обязательным
контролем человека и известной себестоимостью поста; оффер обещает только то, что работает в
проде ([00-team-prompt.md](docs/discovery/00-team-prompt.md), [presale-playbook.ru.md](docs/sales/presale-playbook.ru.md)).

**Рост.** Витрина администратора → линии модераторов и витрины `/c/` → второй арендатор на том
же коде → платформа ([§7](openspec/specs/service-spec-v1.md)).

**Документация.**

- [CLAUDE.md](CLAUDE.md) — контекст для агентов; [CHANGELOG.md](CHANGELOG.md) — история изменений;
  [product-decisions.md](openspec/specs/product-decisions.md) — решения владельца; [README.en.md](README.en.md) —
  английская версия.
- [docs/platform/00-registry.md](docs/platform/00-registry.md) — план этапа «Платформа»;
  [docs/deployment/README.md](docs/deployment/README.md) — эксплуатация; [docs/runbook-local.ru.md](docs/runbook-local.ru.md) — локальный запуск.
- [реестр находок](docs/review/findings/stage1.1/00-registry.md) — технический долг; [архив старого
  README](docs/readme-archive-en.md) — перенесён без перевода.
## Local URLs

- Web UI: `http://127.0.0.1:8000/`
- Pre-sale pages: `http://127.0.0.1:8000/business/`, `/en/business/`, `/privacy/` (the Russian
  source; the English edition and the structured data exist in the built artifact only)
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
- [`docs/quality_lab.md`](docs/quality_lab.md) — article quality lab: the
  report over a database copy and the measurement stand.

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
192×192, linked as `rel="icon"`) for `https://ainewsdesk.ru/`. Google Search
does not accept SVG favicons in results; a PNG whose side is a multiple of 48
(here 192) is the asset crawlers can show instead of the generic globe. The
tab fallback is `/favicon.ico` (32×32). The deployment smoke test verifies the
SEO files and the search favicon URLs.
Caddy returns a restrictive `robots.txt` (`Disallow: /`, with `Allow` for the
Dzen feed, the publication pages `/news/` and `/digest/`, and `/api/images/` so
Telegram/MAX can download a cover) and `X-Robots-Tag: noindex, nofollow` on
`https://api.ainewsdesk.ru`, except the Dzen feed (`X-Robots-Tag: all`) and the
publication pages, which set their single header themselves
(`news-robots-single-source-v1`). Covers stay `noindex`:
messengers may fetch them; the API host is not an image-search origin.

The artifact ships two locales: the Russian document at the site root and the
English one at `/en/`, cross-linked with `hreflang` and both listed in
`sitemap.xml`. The English document is derived from the same `index.html` at
build time -- its head metadata replaced and its body translated from the
`i18n.js` dictionary -- so the markup never exists as two copies that can drift
apart, and a crawler of `/en/` reads English rather than the Russian defaults.

Stage 1 exposes the archive as a single client-rendered HTML page per locale. The
sitemap therefore contains only the two locale roots. Share links keep the reader
on that page via `?week=` and a `#post-{id}` / `#digest` hash; they are not
separate indexable documents. Indexable per-publication pages require
stable frontend routes with server-rendered or pre-rendered HTML and are not
implemented in this stage.

## Main API endpoints

Canonical Stage 1 API:
- `POST /api/auth/login`, `POST /api/auth/logout` - moderator cookie session backed by a
  revocable row. Login answers `202 {"status":"2fa_required", ...}` and no cookie when the
  account has the second factor switched on; `POST /api/auth/login/verify` then completes it.
- `GET /api/auth/session` - current guest/moderator session state. Both shapes carry
  `password_reset` (whether «Забыли пароль?» is switched on); an authenticated answer also carries
  `role`, `auth_method` and the account card.
- `POST /api/auth/invite/accept` - redeem an invitation by choosing a first password. An account
  that already has a password is refused (`401`), and resending its invitation answers `409`.
- `POST /api/auth/register`, `POST /api/auth/register/verify` - open registration. The account is
  created in a pending state and becomes an active `guest` once the emailed code confirms the
  address; it carries no rights. Registering again with the same login, address and password
  restarts an unfinished registration with a fresh code.
- `POST /api/auth/password/forgot`, `POST /api/auth/password/reset` - password recovery by an
  emailed link, behind `PASSWORD_RESET_ENABLED` (off by default, both routes then answer `404`).
  `forgot` answers the same `202` for any login or address; `reset` sets the password, ends every
  session and issues none. Contract: `openspec/changes/moderator-password-recovery-v1`.
- `GET /api/surfaces` - configured publication surfaces plus the field descriptions the
  credential form is rendered from. `POST|PATCH|DELETE /api/surfaces[/{id}]` and
  `POST /api/surfaces/{id}/check` manage them and are `admin_auth`; the shared token is
  refused. Secrets are never returned -- only a four-character hint.
- `GET /api/moderation/{entity_key}/surfaces` - per-surface state, schedule and version
  of one material, plus `adaptation`: the automatic adaptation job of that material
  (`status` pending/running/done/failed, `done`/`total`, the surface being adapted and
  per-surface errors), or `null` when none was queued since the process started. Each
  surface also carries `adapt_error` when its automatic adaptation failed.
  `PUT .../surfaces/{id}/content` stores a version (an empty body
  restores inheritance), `POST .../surfaces/{id}/adapt` writes one with the model, and
  `POST .../surfaces/publish` publishes or schedules on one, several or every surface.
  These six writes (`content`, `adapt`, `review`, `publish`, `unschedule`, `retract`) take a
  signed-in moderator session; the shared `X-Moderator-Token` reads the state but cannot
  change what a channel shows.
  Every new daily draft, regeneration and digest build queues an automatic adaptation
  for every enabled surface that keeps a version of its own (`SURFACE_AUTO_ADAPT=true`
  by default); it runs on a worker thread after the generation returns, and the
  console draws its progress from `adaptation`.
- `GET /feeds/dzen.xml`, `GET /feeds/dzen/{token}.xml`, `GET /news/{slug}` - the Dzen
  feed and the publication pages its items link to. Unauthenticated by necessity: Dzen
  crawls them anonymously.
- `POST /api/security/access-request` - a guest asks an administrator for moderator rights.
- `POST /api/admin/accounts/{id}/access-request/decline` - decline such a request; the role is
  unchanged and the person may ask again.
- `GET /api/auth/yandex/start`, `GET /api/auth/yandex/callback` - Yandex ID sign-in and linking.
  `start` returns `{"authorize_url": ...}` rather than redirecting, because the console calls it
  with `fetch`. Only an account already linked by a moderator may sign in.
- `GET|POST /api/security/*` - the signed-in account's own security surface: account card,
  active sessions and their revocation, sign-in journal, email verification, the second-factor
  switch, credential change, and unlinking Yandex ID. The shared `X-Moderator-Token` is refused
  here with `403`.
- `GET|POST /api/admin/*` - administrator-only access management: account list, invitations,
  role changes, disabling an account, ending someone's sessions, and the service-wide journal.
- `POST /api/public/leads` - an application from the landing page (`presale-landing-leads-v1`):
  `first_name` and `email` required, `last_name` and `phone` optional, `interest` named by the
  button that opened the form (`pilot` or `other`), consent required; honeypot, per-address
  throttle and a service-wide hourly ceiling, a repeat from the same contact merged into its row;
  always `202 {"status":"accepted"}`, and every accepted application is mailed to
  `LEADS_NOTIFY_EMAIL` (`ainewsdesk4u@gmail.com` by default) with the applicant as `Reply-To`;
  `404` while the page is off or `LEADS_ENABLED=false`. `GET|PATCH|DELETE
  /api/admin/leads[/{lead_id}]` - the administrator's desk for applications (list, status with a
  closing reason and a note, deletion), open regardless of the switch.
- `GET /api/public/landing` - whether the «Для бизнеса» page is on and the intake open
  (`{"enabled", "leads_enabled"}`, `no-store`), read by every page of the site on load.
  `GET|PUT /api/admin/landing` - the administrator's switch of the page, off by default; while it
  is off the page sends visitors to the showcase and `POST /api/public/leads` answers `404`.
  `GET /api/admin/security/sessions` is the session history of every account -- filtered by
  `status` (`all|active|revoked|expired`), `account_id` and a `date_from`/`date_to` period, paged
  with `limit`/`offset` -- and `POST /api/admin/security/sessions/{id}/revoke` ends one of them.
- `GET /healthz` - liveness, and deliberately does not touch SQLite: a probe that waited on the database would turn a busy moment into a container restart mid-publication. This is the endpoint the Docker/compose restart policy and Caddy's active check are wired to.
- `GET /readyz` - readiness; runs `SELECT 1`. Must **not** be wired to a restart policy: it is allowed to wait. The deploy script polls it after `/healthz`, because `/healthz` alone cannot tell a working release from one whose database is unreachable; the smoke test treats a timeout here as "busy publishing", not as a failure.
  The body also reports the three background jobs (`surface_dispatch`, `price_check`, `editorial_tick`): `last_started_at`, `last_finished_at`, `last_duration_s`, `last_error`, `runs`. The status stays `ok` whatever they say; the marks are for an external probe -- a job whose `last_finished_at` is older than its `last_started_at` by more than 30 minutes is hung, one whose `last_finished_at` is older than three intervals plus 30 minutes is dead. Neither restarts anything: an operator reads `docker compose logs api` and, if the process is truly stuck, recreates the container by hand.
- `GET|HEAD /api/images/{image_id}` - cover bytes, public and unauthenticated because the cover is already part of every published post. Cached `immutable` with an `ETag`: the id addresses fixed content, so a regenerated cover gets a new id rather than changing an old one. HEAD is registered explicitly (`@app.get` on this stack answers 405): Telegram `sendPhoto` by URL may probe HEAD before GET, and a 405 is reported in the cabinet as `failed to get HTTP URL content` even when GET of the same id is 200.
- `GET /api/public/posts/latest`, `GET /api/public/posts/{post_id}` - latest post or post by numeric ID. Every public payload carries both language editions (`body_ru`/`body_en`, `title_ru`/`title_en`).
- `GET /api/public/weeks/current`, `GET /api/public/weeks/{week_key}` - weekly archive page; `week_key` is the Sunday ISO date.
- `GET /api/public/digest/latest`, `GET /api/public/digest/{week_key}` - latest digest or digest by key.
- `GET /api/moderation/pending`, `GET /api/moderation/publications` - moderator work/publication history with backend-provided `allowed_actions`. Both accept an optional `?date=YYYY-MM-DD` that narrows the answer to one calendar day and adds `date`/`timezone` to the payload; without it `pending` keeps its original contract of the newest 200 rows across every day. `422` for an unparsable date.
- `GET /api/moderation/dates` - the editorial desk's date index: one entry per calendar day that carries material, newest first, with `total` and a per-state breakdown (`awaiting_moderation`, `approved`, `published`, `rejected`, `other`). The payload also carries `timezone` and `today`, both in the service `TIMEZONE`, so the console never decides from the browser clock which day is today.
- `GET /api/moderation/jobs/active`, `GET /api/moderation/jobs/{kind}/{entity_key}` - where a long job is (a generation, a regeneration, a cover, a translation, editorial rounds, a manual surface adaptation): `status`, `stage`, `stage_index`/`stage_total`, `round`/`rounds`, an estimated `percent` (finished stages in full, the current one capped at 95 % of its share, expectations from the median of recent runs), `eta_seconds`, `error`, and `result` (`draft_id`, `week_key`) once it is over. In memory, kept ten minutes after the end; never a prompt or a text. The console polls it next to the request and recovers the result when the request itself is cut.
- `POST /api/moderation/generate` - create today's daily draft on demand instead of waiting for `PUBLISH_TIME`. Repeating the call is allowed: it writes a new version next to the previous one, returns its id in `previous_draft_id` and moves it to `superseded`. Body `{"allow_skipped_day": true}` also creates the draft on a day the calendar skips (Saturday). Returns `409` when the date carries no daily post and the flag was not sent, and `400` with the provider reason when generation fails.
- `POST /api/moderation/{draft_id}/approve`, `/reject`, `/regenerate`, `/regenerate-image`, `/select-image`, `/regenerate-translation`, `/review`, `/edit`, `/reopen`, `/publish`, `/unpublish`, `/hide`, `/restore` - reversible manual lifecycle. `regenerate-translation` rebuilds only `body_en` from the unchanged Russian text.
- `POST /api/moderation/{draft_id}/edit` - moderator corrections in one save (see "Moderator corrections" below). Body accepts `body_ru`, `body_en`, `text_guidance`, `image_guidance`, `image_prompt`, `run_review`, `rounds` and `regenerate_image`. Answers `200` with `ok`, `body_changed`, the stored instructions, and `review_error` / `translation_error` / `image_error` when the text was saved but a generation step after it failed; `409` when the current status does not allow editing, `404` for an unknown draft, `422` for an oversized field.
- `GET /api/moderation/{draft_id}/images`, `GET /api/moderation/digests/{week_key}/images` - every cover ever generated for that material, newest first, each with the prompt it came from, `prompt_source` (`llm` / `moderator` / `local` / `inherited`), the provider, an absolute `image_url` and `is_current`. The console draws both as a gallery under the correction form.
- `POST /api/moderation/{draft_id}/select-image`, `POST /api/moderation/digests/{week_key}/select-image` - put one of those covers back in force. Body `{"image_id": <id from that material's history>}`. Calls no provider, changes no text and leaves the replaced cover in the history, so the switch is reversible in the same click. `404` for an id the material has no claim on, `409` when the status does not allow it, `422` for a non-positive id.
- `POST /api/moderation/{draft_id}/review` - extra editorial cycles over the stored text (see "Extra editorial cycles" below). Body `{"rounds": 1-5}`, defaulting to `1`; `422` outside that range, `409` when the review is switched off or the current provider has no editor. The response carries `rounds` actually spent, `verdict`, `ready`, `fact_check_ran`, `revisions_applied`, `body_changed` and the new `body_ru`.
- `POST /api/moderation/{draft_id}/schedule`, `/unschedule` - moderator-chosen publication time for an approved post (see "Manual publication time" below). The body of `/schedule` is `{"publish_at": "2026-09-02T18:45", "request_id": "optional", "comment_text": "optional"}`, where `publish_at` is a local moment in the service `TIMEZONE`. Returns `409` when the post is not `approved`, `422` for an unparsable moment, one in the past, or one beyond 90 days. `/unschedule` returns `409` when nothing is scheduled.
- `GET /api/moderation/digests`, `POST /api/moderation/digests/{week_key}/approve|publish|reject|unpublish|hide|restore|reopen|regenerate|regenerate-image|regenerate-translation|review|edit|select-image` - Sunday digest workspace with the same reversible lifecycle as a daily post, `review`, `edit` and `select-image` included.
- `GET /api/moderation/quota`, `POST /api/moderation/quota`, `POST /api/moderation/quota/reset` - read, change and drop the RU/EN language quota (see "Language quota" below). `POST` takes `{"ru_percent": 1-99}`; the English share is its complement and is never sent. Returns `422` outside that band. The payload also carries `en_percent`, `env_ru_percent`, `is_custom`, `updated_at`, `updated_by` and the resulting `target_ru_items`/`target_en_items` for the configured `ITEMS_PER_POST`.
- `GET /api/moderation/schedule`, `POST /api/moderation/schedule`, `POST /api/moderation/schedule/reset` - read, change and drop the service-wide publication time (see "Publication time" below). `POST` takes `{"publish_time": "HH:MM"}` (`00:00`–`23:59`) in the service `TIMEZONE` and returns `422` for anything that is not a valid time; `reset` deletes the stored value and returns to `PUBLISH_TIME` from `.env`. The payload also carries `env_publish_time`, `is_custom`, `updated_at`, `updated_by` and the derived `draft_window_opens_at`.
- `GET /api/moderation/providers`, `POST /api/moderation/providers` - read and change the networks used for generation. The body accepts `content_provider` (`auto|deepseek|gigachat|local`) and/or `image_provider` (`auto|yandexart|local`); at least one is required. Returns `422` for an unknown value, `409` for a provider whose API key is not configured.
- `GET /api/moderation/topics`, `POST /api/moderation/topics`, `POST /api/moderation/topics/reset` - read, replace and drop the moderator's topic plan (see "Topic configuration" below). `POST` replaces the plan as one document: `topics` (each with `slug`, `label_ru`, `label_en`, `keywords`) and `schedule` mapping weekday `0`-`4` to a slug present in `topics`. Returns `422` with a moderator-readable `detail` for a duplicate or reserved slug, an empty name, a weekday outside Monday-Friday, a missing weekday, or a weekday naming a topic the catalogue does not hold. `reset` deletes the stored plan and returns the desk to its default: the `.env` topics for the administrator, an empty plan for a moderator. Every answer carries `default_source` (`configuration` or `empty`), `template` (the `.env` plan) and `plan_error` (why a stored plan could not be read, or `null`).
- `GET /api/moderation/usage/overview`, `GET /api/moderation/usage/summary?granularity=day|week|month|year&anchor=YYYY-MM-DD[&bucket=…]` or `?from=YYYY-MM-DDTHH:MM&to=YYYY-MM-DDTHH:MM&bucket=hour|day|month|year` (`[&actor=…]` on both), `GET /api/moderation/usage/rates` - the spend ledger (see "Generation spend" below): the four current periods for the tiles; one range — a calendar period (the current one ends now and starts no earlier than the first ledger row) or the moments named by `from`/`to` — with its totals, the same buckets the chart draws (`by_period`, by hour, day, month or year; the default per period is hour / day / day / month), by kind, by provider and model, for an administrator by initiator, and `unpriced_reasons` (per provider and model: which units have no price, whether the price starts after the calls, which billing window lacks one, how many calls and when); and the price list in force plus `models` — the ids the rate form offers per provider. The response's `period` names the resolved range (`from_at`/`to_at`, `bucket`). Named-account routes: a moderator is always filtered to their own calls (the `actor` parameter is honoured for administrators only) and the shared `X-Moderator-Token` is refused with `403`. Sums are fixed-point strings per currency (`{"USD": "3.180000", "RUB": "1240.000000"}`) and are never added across currencies. `anchor` or `from`/`to` outside `2024-01-01..tomorrow`, an unknown `granularity` or `bucket`, both ways of naming the range at once, or more than 1 000 buckets return `422`.
- `GET /api/moderation/usage/series?bucket=hour|day|month|year&from=YYYY-MM-DDTHH:MM&to=YYYY-MM-DDTHH:MM[&actor=…]` - spend over time alone, the same contiguous buckets `summary` carries in `by_period`, for a caller that wants only the chart (defaults: the last 30 days by day). At most 1 000 buckets; `from`/`to` outside `2024-01-01..tomorrow`, a backwards range or an unknown bucket returns `422`. Same gate and actor rules as `summary`.
- `POST /api/moderation/usage/rates` - administrator only; appends a hand-entered rate (`{"provider", "model", "unit", "window", "currency", "price", "effective_from", "note"}`), reprices the ledger from its date and journals `usage_rate_added`; a duplicate key or a nonsense field returns `422`. `POST /api/moderation/usage/rates/sync` - administrator only; runs the providers' price check now and journals `usage_rates_checked`. `GET /api/moderation/usage/rates` also carries `checks`: the freshness state per provider.
- `POST /api/moderation/usage/reprice` - administrator only; takes `{"from": "YYYY-MM-DD", "to": "YYYY-MM-DD"}` (at most a year, forward) and recomputes `cost_micros` from the stored tokens with the rates now in force, journalling `usage_repriced`. The way to apply a rate added after the fact.
- `GET /api/moderation/{draft_id}/events` - moderation history.
- `GET /api/moderation/{draft_id}/prompts` - content/image prompt audit log for a draft.
- `GET /api/pipeline/status/latest`, `GET /api/pipeline/status/{run_id}` - stage status. Stage 1 limitation: `run_id` is echoed, but status is reconstructed from the newest draft; runs are not persisted or looked up by ID.

Compatibility/operations endpoints: `GET /feed`, `GET /moderation/drafts`, `GET /moderation/events/{draft_id}`, `POST /moderation/decision`, `POST /ops/ingest`, `POST /ops/publish-approved`, and `POST /ops/scheduler/tick`. The ops calls, the reads and the legacy routes accept `MODERATOR_TOKEN` via `X-Moderator-Token` (example/default `change-me-token`). The editorial decisions that change what the site shows -- `approve`, `publish`, `unpublish`, `hide` and `edit` of a draft and of a digest -- and the desk's settings (`providers`, `generation/profile*`, `topics*`) take a signed-in moderator session and refuse the token with `403`, like the six surface writes above; the token's break-glass path is `POST /ops/publish-approved`, which publishes only what a person has already approved.

Every service refusal answers `{"detail": <English text>, "code": <stable code>}` (`app/api/errors.py`): the console translates `error.<code>` from its dictionary and branches on the code, never on the text.

## Access and audit

Roles are `admin`, `moderator` and `guest`. `admin` is a superset of `moderator` and additionally
hands out access. `guest` is the role of a *registered* account that holds no permissions at all:
the person is signed in but sees exactly what an anonymous visitor sees, until an administrator
grants them rights.

- **The `admin` role belongs to one address** — `ADMIN_EMAIL` — and follows it rather than any
  decision in the console. It cannot be handed out by invitation or by a role change, the
  administrator cannot be demoted or disabled, no other account may claim that address, and the
  administrator cannot move it to another mailbox.
- **The administrator always signs in with a code sent to that address.** The second factor is
  mandatory for that role and cannot be switched off, so a leaked password alone opens nothing.
- **Editing `ADMIN_EMAIL` on the server is the only way to move that address.** The console
  refuses it. The service reconciles the address on every start: when it differs, the account is
  re-pointed, the new address is marked verified, and **every administrator session is revoked**,
  so the next sign-in must collect its code from the new mailbox. A malformed value leaves the
  working address alone and records a failure in the journal.
- **Anyone can register** (login, address, their own password), confirm the address with an
  emailed code, and land as a `guest`. From the **Доступ** tab they request moderator rights;
  the administrator grants or declines. A granted role takes effect in the session already open,
  with no second sign-in.
- **The user list offers only the roles the service will accept** — `moderator` and `guest`.
  There is no "make administrator" button, because there is no request that could succeed: the
  role follows `ADMIN_EMAIL` and the service refuses both granting and removing it.

- **Accounts live in SQLite.** `MODERATOR_LOGIN` and `MODERATOR_PASSWORD_HASH` seed the first one
  and are then ignored. Generate a hash with
  `python -m app.manage_moderator hash-password` (in production, on the VM:
  `cd /opt/signal-desk && docker compose --env-file .release.env -f compose.production.yml exec api python -m app.manage_moderator hash-password`;
  the bare `docker compose exec api …` works only with the local `docker-compose.yml`).
- **Sessions are revocable.** The cookie keeps its HMAC envelope but now references a row, so
  signing out, changing a password or disabling an account closes access immediately instead of
  waiting out the TTL. Cookies issued by the previous format are not accepted, so everyone signs
  in once more after deploying this.
- **A session row is the history.** It survives its own revocation and expiry, so the **Доступ**
  tab shows an administrator every account's sessions — live, ended and expired — filtered by
  account and by a period they type in their own timezone, and lets them end any single one
  rather than closing every door of an account at once. A moderator and a guest see their own
  live sessions and nothing else: the self-service listing is filtered by account, and ending a
  session that is not theirs answers "not available". Rows carry the same personal data as the
  journal and are pruned after `SESSION_HISTORY_RETENTION_DAYS` (180 by default) — a separate
  window from the journal's, so set them apart only on purpose.
- **Every sign-in, failure, lockout and access refusal is journalled** in `security_events` with
  the account, address, device and reason. A moderator sees their own history; an administrator
  sees the whole service. Addresses and user agents are personal data, so the journal is pruned
  after `SECURITY_AUDIT_RETENTION_DAYS` (180 by default).
- **The lockout counter reads that journal**, so it survives a restart, and it keeps separate
  buckets per address and per attempted login. Behind Caddy set `TRUSTED_PROXY_IPS`, otherwise
  every caller shares one bucket and a single attacker can lock out the whole team.
- **Credentials are changed from the console** under a code emailed to a verified address. The
  change ends every other session and notifies the previous address.
- **One password rule, stated where it applies.** Every new-password field (registration,
  invitation, the **Доступ** tab, recovery) shows the rule, a strength meter and a generator with
  a choice of complexity; the server refuses a password that breaks the rule with a coded `422`
  (`password_*`), read under the field in the interface language. The rule and its reasons:
  `openspec/changes/moderator-password-policy-v1`.
- **A forgotten password is recovered by the person**, except the administrator: «Забыли пароль?»
  mails a link to the account's confirmed address, once `PASSWORD_RESET_ENABLED=true`. The
  administrator recovers only through `python -m app.manage_moderator reset-password` on the
  server — a link to the mailbox that also receives their second factor would leave them one
  factor.
- **A second factor at sign-in is optional**, per account, off by default: a broken mail provider
  must not be able to close the console.
- **Yandex ID is an additional way in**, never the only one. Only an account a moderator has
  already linked may sign in; an unknown Yandex account never provisions anything.
- **Invitations, not provisioned passwords.** An administrator invites by email; the invited
  person chooses their own password from a code, so nobody else ever knows it. The link alone is
  not enough — the code arrives in the same message.
- **Registration grants nothing.** A registered account is a `guest` until an administrator acts
  on its request, and every editorial route requires the `moderator` permission rather than just
  a session.
- Locked out? The recovery ladder — «Забыли пароль?», then `reset-password` in the `api`
  container (the production command form above), then `X-Moderator-Token` on the operations
  endpoints, then the `.env` re-seed with a `hash-password` hash — is in
  [docs/deployment/06-access-manual-setup.ru.md](docs/deployment/06-access-manual-setup.ru.md) §8.

Everything that has to be set by hand — the administrator's password hash, the Postbox
credentials and DNS records, the Yandex ID application, and the one GitHub variable that decides
whether the deployed console shows the Yandex button — is collected in
[docs/deployment/06-access-manual-setup.ru.md](docs/deployment/06-access-manual-setup.ru.md).

## Core flow

1. Ingestion and normalization of source news.
2. LLM-first thematic selection for the day topic (with keyword fallback).
3. Deduplication and quota-aware selection.
4. RU article generation as one coherent summary/review of the selected source articles, not a link list, laid out according to the structure contract (see "Post structure" below). Before the author writes, a knowledge sheet is generated from the sources (Generated Knowledge Prompting: facts with their source number, context, terms, implications, a thesis, the reader's questions), checked by Python against the sources and handed to the author beside them; the AI edition's author writes in a tech blogger's voice (`openspec/changes/post-knowledge-sheet-v1`, `EDITORIAL_KNOWLEDGE_ENABLED`).
5. Multi-agent editorial review of the generated body (see "Editorial review" below): an
   editor agent scores it against explicit quality criteria, the fact-checker checks every
   version against the sources, and the author agent revises with both agents' output,
   for at most `EDITORIAL_REVIEW_MAX_ROUNDS` exchanges.
6. `body_ru` is cleaned of model Markdown artifacts, its block layout is restored by `normalize_structure()`, and it is brought into the length range it was written to -- the owner's, a one-off one from "Generate now", else `POST_BODY_MIN_CHARS`–`POST_BODY_MAX_CHARS` (900–1400 by default; `openspec/changes/post-body-length-range-v1`); the UI safely renders editorial paragraphs and subheadings. Sources are stored as `{title, url, language}` plus `title_en` for a translated headline, and rendered as a numbered list of title hyperlinks.
7. English edition of the approved `body_ru` through one extra call to the
   selected text provider; it is mandatory unless `TRANSLATION_REQUIRED=false`.
   The headlines of non-English sources are translated in one batched call and
   stored as `title_en`; a failure there degrades to the original headline.
8. Required target image flow: send the completed `body_ru` to DeepSeek or GigaChat with a dedicated image-prompt system instruction, then pass the returned prompt to Alice AI ART.
9. Mandatory image generation before a complete draft is saved.
10. Reversible moderator lifecycle with unlimited regenerate; historical regeneration uses only the stored corpus for the publication's service-timezone calendar date.
11. Publication and audit persistence in SQLite. `unpublish` and `hide` retain the row; public APIs expose only `visibility=public`.
12. A partial unique index enforces one public daily post per `post_date`; publishing/restoring a replacement automatically unpublishes the previous public version.
13. Covers can be replaced on their own: `regenerate_image` reruns only the image flow over the unchanged `body_ru`, for both a daily draft and the Sunday digest. Every cover generated along the way is bound to the material it was made for in `post_image_links`, together with the prompt behind it, so the gallery survives the regeneration that replaces it -- and `select_image` puts any of them back on the post without calling a provider.
14. A moderator can correct the draft directly instead of asking the machine again: rewrite the text, leave a recommendation for the author or for the art director, or write the image prompt themselves (see "Moderator corrections").
14. Every draft and digest records the networks that actually produced it (`metadata_json.content_provider`, `metadata_json.image_provider`). The console names them (`DeepSeek/Alice AI ART`); readers are told only that a model prepared the material: every public copy ends with the AI disclosure line (`ai-content-disclosure-v1`, `app/ai_disclosure.py`).

## Post structure

The prompt used to ask for a "structured" post in prose: *short headline, lead
paragraph, 2-4 blocks, then a "what this means" conclusion*. A strong model
complied; a weaker one (GigaChat in particular) read the adjective and answered
with a single wall of text -- no headline line, subheadings swallowed by their
own paragraphs, and the closing heading buried mid-sentence. The console splits
blocks on blank lines only, so a missing blank line is invisible to the reader.

The layout is now a contract with three enforcement points, all of them in
`app/editorial_review.py`:

- **One skeleton, quoted verbatim.** `render_structure_template()` writes the
  layout out as a shape the model can copy -- a first line
  `<topic label>: <headline>` (digest: `Недельный дайджест: <name>`), lead paragraph,
  `MIN_SEMANTIC_BLOCKS`-`MAX_SEMANTIC_BLOCKS` blocks each opening with its own
  subheading line, then the block that starts with `CONCLUSION_HEADING`
  (`Что это значит для индустрии:`) -- plus the rules that name the separators
  literally. The author prompt, the revision prompt and the editor prompt all
  splice in the same lines, and `POST_SYSTEM_PROMPT` / `DIGEST_SYSTEM_PROMPT`
  state the same layout as a numbered contract. The digest variant differs only
  in what a block is about.
- **The editor is handed measurements, not impressions.** `analyze_structure()`
  reports the headline line, the subheading lines, where the conclusion block
  sits and the longest paragraph; `structure_checks()` renders that into the
  editor prompt next to the character count, in the same "these are correct, do
  not dispute them" section. A missing headline line, a subheading count outside
  the range, an absent conclusion block and a paragraph over
  `PARAGRAPH_MAX_CHARS` each arrive as a stated fact, and the editor's system
  prompt makes them `structure` blockers regardless of how good the content is.
- **What the model still gets wrong is repaired mechanically.**
  `normalize_structure()` runs inside `clean_editorial_text()`, so it covers
  every path into storage. It keeps a capitalized `Рубрика: Заголовок` first
  line intact (otherwise the required prefix would be split off as a subheading)
  and still splits a subheading off the paragraph glued to it in later blocks,
  turns list items into blocks of their own (they used to have their markers
  deleted in place, which left them as invisible single-newline lines), and
  lifts the closing heading out of the sentence that swallowed it. It only moves
  text between blocks: nothing is rewritten, dropped or invented, a body that
  already follows the skeleton passes through untouched, and a second pass
  changes nothing.

### The rubric is named once

The first line is `<topic label>: <headline>`, and the two halves must not be
the same thing. A weaker model under a rubric whose name reads like a headline
-- `ИИ в городской среде`, the kind of rubric a moderator adds in **Тематики** --
answers with `Технологии: ИИ в городской среде`: it invents a rubric for the
left side and puts the real rubric where the headline belongs. Prefixing that
line produced `ИИ в городской среде: Технологии: ИИ в городской среде`, and
because the card title is the first line of the body, the reader saw the loop.

The same three enforcement points apply:

- The author, revision and editor prompts state that the rubric appears in the
  headline exactly once and that a repeat of it is a `structure` blocker.
- `ensure_prefixed_headline()` drops every colon-separated part of the first
  line that says nothing but the rubric, and strips a prefix that was applied
  twice (`Рубрика: Рубрика: …`) however many times it repeats.
- What such a line leaves behind is usually a second rubric-like word, not a
  headline, so a title of fewer than three words is replaced -- by the opening
  sentence of the same body, taken verbatim, and only then by the caller's
  fallback name. Nothing is invented, and a body that already carries a real
  headline (including one with a colon of its own) passes through untouched.
  A generic fallback name never repeats the rubric either: it is
  `Что меняется в теме сегодня`, not `Что меняется в теме «<rubric>»`.
- When nothing at all survives but the rubric -- the English edition passes
  `topic_label_en` as both the prefix and the fallback name -- the line is the
  rubric alone, without a hanging colon.

Two consequences worth knowing:

- A subheading with no colon and no line break of its own is not recoverable by
  code -- it is indistinguishable from a sentence. That case is what the editor
  loop is for, and it is why the structure measurements go into its prompt.
- `app/static/index.html` mirrors `normalize_structure()` as
  `normalizeDisplayStructure()`, so bodies stored before this contract landed
  render as blocks too, without rewriting the database. The English edition is
  covered by the translation prompt instead, which requires the layout to
  survive block for block and names the closing heading
  (`What this means for the industry:`).

## Editorial review

A generated body used to reach the moderator unread: the only things between the
model and the review queue were a Markdown cleanup and a length enforcer that
pads a short piece with a canned filler paragraph. The editorial review puts an
editor agent in that gap.

- **Criteria.** `app/editorial_review.py` holds the rubric -- `grounding`,
  `topic_relevance`, `structure`, `specificity`, `no_meta`, `format`,
  `language` -- as one source of truth rendered into both the editor's prompt
  and the author's revision instructions. The editor scores each 1-5 and states
  issues at `blocker` / `major` / `minor`.
- **Layout is judged like content.** `structure` is measured before it is
  judged: the editor prompt carries the skeleton it must check against and the
  numbers `analyze_structure()` read off the body (see "Post structure" above),
  so a wall of text is a blocker even when every fact in it is sound.
- **Readiness is decided in Python, not by the model's word.** A body is ready
  only when the editor answered `approve`, left no blocking issue, and reported
  no score below `EDITORIAL_REVIEW_MIN_SCORE`.
- **Round budget.** At most `EDITORIAL_REVIEW_MAX_ROUNDS` (default 2, ceiling 3)
  author/editor exchanges. `0` disables the loop and restores the single-shot
  behaviour exactly. That budget governs unattended generation; a moderator can
  spend more by hand (see "Extra editorial cycles").
- **Order matters.** The review runs *before* `enforce_body_length()`, so the
  editor sees the real length and a short body is expanded with content the
  author writes rather than with `_LENGTH_FILLER`.
- **Length is Python's.** The program measures the length and states an overrun
  or a shortfall once; the editor does not judge it, the version nearest the
  range is published when none is ready, and an overrun left after the loop is
  cut by structure, never the headline or the conclusion
  (`openspec/changes/post-length-fit-v1`).
- **Fact check of every version.** With `EDITORIAL_FACT_CHECK_ENABLED` on, the
  fact-checker reads every version the editor reads, in every round; a version is
  ready only when the editor approves it and its own fact-check came back readable
  without a claim the sources do not carry. Each agent's output is the next one's
  input: issues carry ids, the fact-checker gets the editor's sourcing doubts as
  hints, the author gets both agents' issues plus the claims the sources confirm,
  the next editor reports which issues were fixed
  (`openspec/changes/editorial-chain-handoff-v1`, `app/editorial_chain.py`). A
  doubt the model raises from its own knowledge is advisory and shown to the
  moderator without blocking. There is no external verification in this service,
  so a plausible error faithfully copied from a source will not be caught.
- **Reviewer model.** `EDITORIAL_REVIEW_PROVIDER=same` reviews with the model
  that wrote the post; naming a different provider gives a stronger review but
  needs that provider's credentials, and falls back to the author without them.
  Revisions always stay with the author's model.
- **The loop never fails a generation.** A refused provider, an unreadable
  verdict or an empty revision end the loop and keep the text that entered it;
  the reason lands in `metadata_json.editorial_review_error`.
- **Only reviewed versions ship.** When the loop breaks right after a revision,
  that unreviewed revision is dropped, so the published body always matches the
  verdict and the fact-check the moderator sees; the steps after the loop (rubric
  prefix, length) are recorded beside them.
- **Audit.** The protocol is stored in `metadata_json.editorial_review_json`
  (plus flat `editorial_review_verdict` / `_rounds` / `_ready` / `_error` keys)
  and rendered as a quality panel in the Editorial desk. Every exchange -- the
  prompt *and the agent's answer*, tagged with its round -- appears under
  "Generation prompts" as `editorial_review`, `editorial_fact_check` and
  `editorial_revision` entries, and the panel's "Цепочка проверки" lists the
  rounds: whose version, the editor's verdict, the fact-checker's counts. `PromptLogEntry` gained `response` and `round`
  for this; drafts generated before the change have neither and render as they
  did.
- **Scope.** Daily posts and the Sunday digest. The English edition is not
  reviewed: it is derived from an already reviewed Russian body and never
  re-reads the sources.

## Extra editorial cycles

The round budget above is what unattended generation spends. A moderator reading a
finished post may judge it worth more work, so **Editorial desk -> Дополнительные
циклы** sends the stored text back through the same author/editor/fact-check loop and
lets them say how many cycles to spend.

- **The count is a ceiling, not a quota.** The loop stops as soon as the editor
  approves and the fact-check of that version is clean, so asking for three cycles
  on a text that passes on the second costs two. The response and the console both report what was actually spent.
- **Between 1 and 5 per request** (`MAX_MANUAL_REVIEW_ROUNDS`). The looser ceiling is
  deliberate: `EDITORIAL_REVIEW_MAX_ROUNDS` bounds a run nobody is watching, while this
  one is asked for by a person who is. Repeating the request is how you go further; the
  running total is kept in `metadata_json.editorial_review_manual_cycles`.
- **The evidence does not change.** The post is re-read against the sources it was
  written from -- this is another pass over the same material, not a new selection. The
  cover is left alone for the same reason: the review revises text.
- **The fact-checker reads every version here too**, on the same rule as during
  generation, and against the same evidence: a draft keeps the source lines it was
  written and checked against (`metadata_json.source_digest_json`). A draft generated
  before they were kept has its headlines only; there a claim the headlines do not
  carry is shown as unverifiable instead of being cut, and only a contradiction blocks.
- **Russian is the source of truth.** When the text changes, the English edition is
  rebuilt after it. If that rebuild fails, the reviewed Russian text still stands and
  the response says the English edition is behind, rather than discarding the work.
- **It needs a real editor.** With a local provider, or with
  `EDITORIAL_REVIEW_ENABLED=false`, the request is refused with `409` instead of
  returning the text untouched, which would read as a review that passed.
- **Availability.** Wherever `regenerate` is offered, including a published or hidden
  post; a published post's stored publication is updated in step. Every run is written
  to the decision history as `review`, and its prompts join the draft's prompt log.
- **Weekly digests too.** The digest workspace carries the same control, checking the
  digest against the week's published posts it was built from.

## Moderator corrections

Everything above asks the machine to try again. **Editorial desk -> Правки черновика**
is the other half: a moderator who already knows what is wrong says so, and the service
does that instead of rolling the dice. Four kinds of correction travel in one
`POST /api/moderation/{draft_id}/edit`, because they are one editorial decision -- a
moderator who rewrites a paragraph *and* asks for a new cover means the cover to be
generated from the rewritten text.

- **The text itself** (`body_ru`, `body_en`). Stored verbatim: no length enforcement,
  no structure repair, no rewrite. `enforce_body_length()` pads a short body with a
  canned paragraph, which is right for a model's output and wrong for a human's. The
  ceiling is `MAX_MANUAL_BODY_CHARS` (20 000), a paste accident rather than an editorial
  limit. A published post's stored copy is updated in step.
- **A recommendation for the text** (`text_guidance`). Free text, kept on the draft. With
  `run_review: true` the author acts on it *first*, before any editor reads the result:
  an editor-first loop can answer "approve" on round one, and the recommendation would
  then never reach the author at all. After that opening pass it travels in every editor
  and revision prompt, so a recommendation the text does not follow comes back as an
  editorial issue rather than as silence.
- **A recommendation for the cover** (`image_guidance`). Handed to the art-director model
  along with the article, so the prompt stays machine-written but obeys the instruction.
- **The image prompt itself** (`image_prompt`). Goes to the image provider verbatim,
  without the art-director call -- the point of writing one is to stop the model from
  rewriting it. It still passes through the provider's length limit, because a prompt
  over that limit is rejected rather than honoured.

Two meanings of "empty" live in this payload, and the difference is deliberate. A body
is never legitimately empty, so a blank `body_ru`/`body_en` means "not editing this
field" -- what a form with a prefilled textarea sends when nobody touched it. A
recommendation *can* be empty, and blank is the only way to withdraw one; `null` leaves
the stored instruction alone.

- **The instructions outlive the request.** All three are stored in `metadata_json`
  (`moderator_text_guidance`, `moderator_image_guidance`, `moderator_image_prompt`) and
  keep applying to every later review or cover regeneration -- including the ones
  triggered from the ordinary `review` and `regenerate-image` buttons -- until cleared.
  They are exposed to the console as `text_guidance`, `image_guidance` and
  `image_prompt_override`. They belong to one draft: `regenerate` builds a new draft
  from the sources and does not carry them over.
- **The text is committed before anything is generated from it.** If the review or the
  cover then fails, the answer is still `200`, with `ok: false` and the reason in
  `review_error` / `image_error`. Losing an editor's paragraph because a provider was
  down would be the worse failure.
- **Russian stays the source of truth.** A hand-edited `body_ru` without an explicit
  `body_en` rebuilds the translation; a failure there leaves the English edition behind
  and says so, rather than undoing the edit.
- **The stale verdict goes.** A hand-edited body drops the stored
  `editorial_review_*` keys: they described a text that no longer exists.
- **Recorded.** Every save is written to `moderation_events` as `edit`, and
  `metadata_json` keeps `manual_edit_at`, `manual_edit_by` and `manual_edit_count`.
  Repeating a `request_id` returns the stored state instead of applying the edit twice.
- **Availability.** The `edit` action is offered wherever `review` is, published and
  hidden posts included. The **Weekly digest** tab carries the same card: instructions
  live in `weekly_summaries.metadata_json`, and a published digest updates in the public
  API immediately.

### Covers are bound to their post

`post_images` is keyed by content hash and deliberately says nothing about ownership --
that is what lets a draft and its publication reference the same bytes once. Ownership
lives in `post_image_links`: one row per material per cover, carrying `owner_kind`
(`draft`, keyed by `draft_id` and shared with the publication of that draft, or
`digest`, keyed by `week_key`), the prompt the cover was generated from,
`prompt_source`, and the provider.

Because it is a table and not a column, it keeps *every* cover a material has had, not
only the one `image_url` currently points at. The console renders that as a gallery
under the correction form: a moderator who dislikes a cover reads the prompt that
produced it and edits that, instead of pressing regenerate again. Two materials that
generate byte-identical covers still get one binding each -- deduplication is a storage
decision, not an editorial one. Covers that predate the table are backfilled by
migration `2` from the three `image_url` columns; their prompt is `NULL`, because it was
never stored and inventing one would lie about what produced the bytes.

### Switching between the covers a post already has

Keeping the history is what makes it reversible. Every cover in the gallery except the
one in force carries **Сделать обложкой**. Clicking the card previews that cover on the
same draft immediately; **Сохранить правки** becomes active and is what persists the
choice (`POST /select-image`). The button is inactive when the form and the selected
cover match the last saved snapshot.

- **Nothing is generated.** The bytes have been in `post_images` since the day they were
  made; the switch is a pointer move, and it costs no provider call. That is the whole
  point -- getting a rejected cover back used to mean regenerating and hoping, paying for
  a call whose only purpose was to undo the previous one.
- **Nothing is lost.** The cover being replaced stays in the history, so the switch is
  reversible in the same click it was made.
- **A post may only wear a cover from its own history.** `POST /select-image` looks the
  id up in `post_image_links` scoped to that post, and the lookup *is* the authorisation:
  without it an id in a request body would pin any image in the database to any post. An
  id the post has no claim on answers `404` -- the same answer as an id that exists
  nowhere, because a distinguishable one would confirm it belongs to somebody else's
  material.
- **The provenance follows the cover.** `image_prompt`, `image_prompt_source` and
  `image_provider` are rewritten from the chosen cover's binding, because they describe
  the cover in force -- and `image_provider` feeds the public `generated_by` byline, so
  leaving it behind would credit the wrong network under the post. A backfilled row knows
  none of the three, and then the stored values stay rather than being blanked.
- **A choice supersedes an automatic decision.** `image_generation_error`,
  `image_fallback` and `image_inherited_from` are cleared: a post whose cover a human
  picked has no outstanding image problem, and calling the result a fallback would deny
  that the choice happened -- even when the cover they picked is the inherited one.
  `image_selected_at` and `image_selected_by` record who chose it.
- **The publication follows too**, so a published post does not go on showing the cover
  its moderator just rejected. The switch is written to the decision history as
  `select_image`, and `is_current` in the history payload is decided server-side: the
  rows store a relative reference while the console is handed an absolute one, and a
  comparison across that boundary would quietly stop matching if `PUBLIC_API_BASE_URL`
  ever changed.
- **Availability** matches `regenerate_image` exactly: wherever a moderator may replace a
  cover, they may also choose which of the existing ones to replace it with. The weekly
  digest offers the same gallery and `select_image` under its correction form.

A cover a material did not commission is bound too, with `prompt_source: "inherited"`.
That is the `regenerate` fallback: when the image provider fails and the new draft keeps
its parent's cover, that cover is what readers will see under the new post, so leaving
it unbound would be the one state where "every cover is bound to its post" is false --
a gallery reporting nothing while a cover sits above it. The prompt travels with the
bytes, because it describes them; the parent's own binding still records that it was the
one that commissioned them.

## Bilingual RU/EN

The service publishes one story in two language editions. Russian is the source
of truth; English is derived from the approved Russian body and is attached to
the same `draft_id` / `week_key`, so both editions share one cover, one source
list and one moderation decision. There is no second editorial queue.

Three layers make up the feature:

- **Interface.** `app/static/i18n.js` carries the `I18N` dictionary and `app/static/index.html` a
  `RU | EN` switch in the top bar. The choice is stored in `localStorage`, can be
  forced with `?lang=ru|en`, and is inferred from the `/en/` path otherwise.
  Switching redraws from data already in memory — no request is repeated.
- **Content.** `body_en` sits next to `body_ru` in `post_drafts`,
  `published_posts` and `weekly_summaries`. The column is nullable, so records
  written before this feature keep working; the public card falls back to the
  Russian text and marks it as Russian-only.
- **Distribution.** `scripts/build_frontend.py` derives a second document at
  `<site>/en/index.html` from the same `index.html`, with its own
  `title`/`description`/`og:*`/Schema.org metadata, `lang="en"`, a
  `canonical` of `/en/`, and every `data-i18n*` label already in English (the
  same substitution `applyStaticTranslations` makes at run time, done once in
  the build). Both documents cross-link with `hreflang`, and
  `sitemap.xml` lists both locales.

Behavior:

- The English edition is produced by one extra call to the selected text
  provider (DeepSeek or GigaChat) over the finished `body_ru`, with a dedicated
  localisation system prompt. It never re-reads the sources, so the two
  languages cannot disagree on facts.
- `TRANSLATION_REQUIRED=true` (default) makes the English edition as mandatory
  as the cover: a draft without it is neither stored nor published. Set it to
  `false` to keep publishing when the translation provider is failing; the draft
  is then stored with `metadata_json.translation_error`.
- A selected external provider never falls back to the offline stub — shipping a
  placeholder as a translation would be worse than reporting the failure. The
  call is retried twice inside the same run before it gives up.
- `POST /api/moderation/{draft_id}/regenerate-translation` and
  `POST /api/moderation/digests/{week_key}/regenerate-translation` rebuild only
  `body_en` from the unchanged Russian text. They keep the draft state, cover and
  sources, update an existing publication so the draft and the public post never
  diverge, and are the recovery path for legacy records. In the console they are
  the **Regenerate EN** button.
- `metadata_json.translation_provider` records the network that actually
  produced the translation. A regeneration whose translation fails inherits the
  parent's English edition and records `translation_fallback`.
- With `CONTENT_PROVIDER=local` the translation is a deterministic offline
  stand-in that says plainly it was produced offline. It exists so the local and
  test profiles keep working when the English edition is mandatory; it is not a
  translation and must not reach production.
- The public post/digest APIs return `body_ru`, `body_en`, `title_ru` and
  `title_en` in every payload. A daily post takes its title from the first line
  of its body (`<topic label>: <headline>`); a digest takes its title from that
  same first line (`Недельный дайджест: <name>` / `Weekly digest: <name>`), and
  carries the week it covers separately as
  `window_start`/`window_end`. Every entry of `source_links` carries
  `title`, `url`, `language` and — for a translated source — `title_en`. The
  browser picks the edition; there is no `lang` parameter on the API.

Source headlines follow the same rule as the body:

- Every source link stores `language` — the language of the article behind the
  URL, recorded at generation time from the corpus item. Links written before
  this existed fall back to a script check on the headline.
- Headlines of non-English sources are translated in one batched call to the
  same text provider, and the result is stored as `title_en` next to the
  original `title`. English sources are neither sent for translation nor marked.
- The English page shows `title_en` and appends a **Russian original** badge, so
  a reader knows the article behind the link is still in Russian before
  clicking. The badge reports the language of the *article*, not of the
  headline, so it stays correct even when no translation was produced.
- A failed headline translation degrades instead of blocking: the link keeps its
  original headline and still carries the badge. Source titles are secondary to
  the article, and `TRANSLATION_REQUIRED` deliberately does not cover them.
- **Regenerate EN** rebuilds the source headlines together with `body_en`, for a
  daily post and for the digest. A digest assembled from already translated
  posts reuses their headlines and costs no extra provider call.
- Deduplication of sources always keys on the original `title`: two Russian
  headlines can share one English rendering, and keying on `title_en` would
  silently drop a source.

Do not confuse this with `RU_RATIO`/`EN_RATIO`: that quota governs the language
of the **source articles** picked for a post, not the language it is published
in. It is unchanged.

## Generation providers

The moderator selects the networks in **Editorial desk -> Нейросети генерации** (top of the review-queue sidebar, right above **Generate today's draft**), without a redeploy or an `.env` change:

- Text (LLM): `Auto`, `DeepSeek`, `GigaChat`, `Local`.
- Image: `Auto`, `Alice AI ART`, `Local`.

Behavior:
- `Auto` clears the override, so `CONTENT_PROVIDER` / `IMAGE_PROVIDER` from `.env` decide again (and `auto` there still falls back to the first provider with a configured key).
- A provider whose API key is missing is shown as `— ключ не настроен`, cannot be selected, and is rejected by the API with `409`. Alice AI ART additionally requires `YANDEX_ART_FOLDER_ID` — it is half of the `art://<folder>/<model>` URI, so `auto` treats a key without a folder id as no image provider at all.
- The selection is stored in the `runtime_settings` table and survives a restart; the API keys themselves stay in `.env` and are never sent to the browser.
- The choice applies to the next generation of text and cover: **Generate today's draft**, `regenerate`, `regenerate_image`, the digest rebuild, and every scheduler tick.
- `content_provider`/`image_provider` in metadata record the provider that *actually* produced the content. If DeepSeek is selected but its call fails, generation falls back to the local writer and the post is credited `Local`, not `DeepSeek`.
- GigaChat OAuth (`GIGACHAT_OAUTH_URL`) and chat (`GIGACHAT_BASE_URL`) retry a TLS handshake without verifying the chain when Python's CA store lacks Минцифры НУЦ — the same opt-in as `scripts/check_sources.py`. DeepSeek and Yandex AI Studio stay fail-closed. A swallowed OAuth exception used to look like `gigachat returned no translation`; the transport error is now `last_error`. With `TRANSLATION_REQUIRED=true` that still blocks the draft: the author may fall back to local, the English edition does not.
- A digest whose cover was kept (not regenerated) keeps the provider that originally produced that cover.

### Fine tuning: model subtype, request parameters and presets

**Editorial desk -> Нейросети генерации -> Тонкие настройки** opens a dialog that goes past the
network to the model it runs and the parameters it runs with. A preset can tune the authoring
call and the cover independently; editorial review, topic selection and translations keep the
standard sampling so a warm authoring profile cannot break JSON the rest of the pipeline has
to parse.

- **Model subtype** is a seeded dropdown plus a free-text field, always showing a concrete
  id (the configured model or a catalogue entry) rather than a blank “as configured” option.
  The seed lists what this release knows about (`deepseek-v4-flash`/`-pro`/`-flash-vision-exp`,
  the `GigaChat-2-*` family, `aliceai-image-art-3.0`); a saved value is validated by *shape*,
  never against that list, so a model the provider ships later needs no release.
  **Обновить список моделей** asks each provider's `GET /models` what it actually serves
  right now, and stores nothing.
- **Parameters**, per network: `temperature`, `top_p`, `max_tokens`, DeepSeek's `thinking` /
  `reasoning_effort`, GigaChat's `repetition_penalty`, and for the cover the size, the style and the
  prompt length. `presence_penalty` and `frequency_penalty` are deliberately absent -- DeepSeek
  documents both as no longer supported, so they would move in the console and change nothing.
  For DeepSeek `top_p` is floored at 0.95 for the same reason: V4 lifts a lower value to 0.95
  without saying so, and ignores the field with thinking off.
- **Bounds live in one table.** The API returns the parameter specs and the console builds its
  `min`/`max`/`step` from them, so the range it enforces and the range the server enforces cannot
  drift apart. An out-of-range value is refused with a moderator-readable Russian `detail`.
  Visible fields in the dialog are filled with editor defaults (`temperature` 0.2, `top_p` 1.0,
  `max_tokens` 16384, DeepSeek `thinking` enabled / `reasoning_effort` high, cover knobs from
  `.env`). Saving a custom preset writes those values. The computed standard preset still omits
  optional fields on the wire until it is copied.
- **Switching a preset** from the desk card is a two-step action: pick it in **Пресет настроек**,
  then press **Применить пресет** and confirm -- the choice in the list alone changes nothing. The
  line under the list always names the preset in force with the network and model it pins
  (`Активный пресет: «Тёплый черновик». Текст: DeepSeek · deepseek-v4-pro. Обложка: стандартные
  настройки.`), and **Текст поста (LLM)** labels every network with the model id the active preset
  will send (`DeepSeek · deepseek-v4-flash`; `Auto` names the network the configuration resolves
  to). The API carries that id as `model` on each `content_options` / `image_options` entry of
  `GET /api/moderation/providers`. **Сделать активным** in the dialog asks the same confirmation.
- **Presets:** up to 25, named by the moderator, stored in `runtime_settings` and shared by every
  moderator. `Стандартный` is *computed* from `.env` rather than stored, which is why it cannot be
  edited or deleted and why **Вернуть стандартные** always has something to return to. Tune the
  standard preset, give it a name and **Сохранить как новый** to create your first one.
- **Independent engines.** Each preset has `apply_text` / `apply_image` (both true unless the
  moderator locks a side). The desk toggles **Оставить стандартные настройки LLM** and **Оставить
  стандартные настройки Alice AI ART** leave that engine on the standard model and sampling even
  when the preset stores other values. Activation writes only the unlocked provider key and
  checks credentials only for that engine, so a cover-only preset can be switched on without an
  LLM key. The card **Нейросети генерации** still chooses the network.
- **Structured sampling stays standard.** Editorial review, fact-check, topic selection and
  translations (post, digest, source titles) always send temperature 0.2 and, on DeepSeek,
  `thinking: disabled` so V4 cannot think by default on JSON-shaped calls. The authoring
  call (`post_summary`, digest, revisions, image prompt) keeps the custom preset. DeepSeek
  V4 keeps thinking on unless the preset sets `disabled`. The dialog defaults the control to
  `enabled` rather than leaving it blank. Authoring then waits the cover budget (120s by
  default); a 40s cut-off returns `TimeoutError` and skips editorial review. Reasoning tokens
  count against the same `max_tokens` as the visible answer: a low cap with thinking on
  returns HTTP 200, empty `content` and skips editorial review. The service lifts an
  authoring cap below 16384 when thinking is on (including V4's default); a newly saved
  preset stores 16384 so the field is never empty. `reasoning_effort` is a top-level request
  field, not nested inside `thinking`. Prefer `deepseek-v4-flash` or `-pro` for post text;
  `-flash-vision-exp` is a vision model.
- **Nothing changes until something is saved.** With no stored preset the request body is
  byte-for-byte the one the service sent before this feature existed -- the two messages, the 0.2
  temperature that used to be hardcoded, and the model id. Pinned by
  `tests/test_generation_profile.py::test_the_standard_preset_sends_the_body_this_service_always_sent`.
- Draft metadata records `content_model`, `image_model`, `generation_preset` and
  `generation_preset_id`, frozen at generation time the way `topic_label` is.

> **DeepSeek model ids changed.** `deepseek-chat` and `deepseek-reasoner` were compatibility
> aliases and stopped resolving on 2026-07-24. The default is now `deepseek-v4-flash`. A deployed
> `.env` is **not** updated by a release -- change `DEEPSEEK_MODEL` there by hand, or every DeepSeek
> call fails and the post is silently written by the offline template instead.

Image API migration (this section is temporary and should be deleted once every deployed `.env` has been checked):
- The service calls model `aliceai-image-art-3.0` over the synchronous Images API. The asynchronous `imageGenerationAsync` + `Operation` contract has been removed from the code, together with `YANDEX_ART_API_MODE` and the `YANDEX_ART_BASE_URL` / `OPERATIONS_URL` / `LEGACY_MODEL` / `POLL_*` settings; a stale line left in a deployed `.env` is ignored. Yandex AI Studio retires the old model and endpoint on 2026-09-07.
- An `.env` written before the migration pins `YANDEX_ART_MODEL=yandex-art/latest` and will keep calling the retired model. Update it, or drop the line to take the new default.
- `python scripts/check_sources.py` sends the exact request the service sends (it shares `build_images_payload`/`build_images_headers` with the runtime) and prints the endpoint, the model and the size of the returned image, so the contract can be proven against a live key without generating a draft.

The credit line is exposed as `generated_by` by the public post/digest APIs, the moderation queue, and the digest workspace, and is rendered in the console only. What readers see instead is the AI disclosure (`ai-content-disclosure-v1`): the public APIs carry its kind as `ai_disclosure` (`text_and_cover`, `text`, `cover` or `null`), the site and the channel showcase word it as the card's last line, and the MAX/Telegram message, the Dzen item and the `/news`, `/digest` pages end with «Текст и обложка подготовлены с помощью ИИ и могут содержать неточности» or its text-only or cover-only form. The providers' terms ask for it (DeepSeek 8.1, Sber's AI policy 5.1 for GigaChat, Yandex AI Studio 3.11.4); the change's design records them.

Stage 1 content behavior:
- `_generate_post_local()` produces a deterministic connected RU review without embedding source URLs; external providers produce the model-generated review.
- `SOURCE_PROVIDER=local` or `auto` with empty `RSS_URLS` and empty `GNEWS_API_KEY` uses the demo corpus. If `RSS_URLS` (or a GNews key) is set, the collector fetches current articles even under `local`/`auto`; `source_links` are unique article permalinks, not feed URLs. Duplicate canonical URLs and matching titles are dropped. `.env.example` ships the offline defaults.
- For Alice AI ART, `ContentGenerator` performs a separate DeepSeek/GigaChat call over the complete `body_ru`, compacts the final positive prompt to the provider's 500-character limit, and passes it to the image provider. The call is a single synchronous `POST` to the OpenAI-compatible Images API (`YANDEX_ART_IMAGES_URL`, default `https://ai.api.cloud.yandex.net/v1/images/generations`) carrying `model`, `prompt`, `n`, `response_format` and `size`; the image comes back in the same response as `data[0].b64_json` and is stored as a data URI whose media type is read off the decoded bytes (Alice AI ART returns JPEG). A rate limit or gateway error is retried once inside the call. If a legacy draft has no image, approve/publish retries generation, persists the cover, and reports the provider error when recovery fails.
- The fully local image provider keeps a deterministic inline SVG cover so the offline development/test path remains visible in the UI.
- Cover bytes live in `post_images`, keyed by their own sha256, and rows carry a relative `/api/images/<id>`. Responses make it absolute with `PUBLIC_API_BASE_URL`, because the console is served from the static host while the API answers on another origin. `GET|HEAD /api/images/{image_id}` is public and cached immutably -- the id addresses fixed content, so a regenerated cover is a different id. Which post those bytes were generated for, and from what prompt, is recorded separately in `post_image_links` (see "Covers are bound to their post"). Production Caddy Allows `/api/images/` in the API `robots.txt` so Telegram/MAX can fetch a cover, and keeps `X-Robots-Tag: noindex` on that path so the API host is not an image-search origin.

`regenerate_image` is the narrow counterpart of `regenerate`: it keeps `draft_id`, `body_ru`, and `source_links` and only reruns the image flow (DeepSeek/GigaChat image prompt, then Alice AI ART) over the unchanged text. A moderator's stored `moderator_image_guidance` steers that image prompt, and a stored `moderator_image_prompt` replaces the art-director call outright. It is available for every state that allows `regenerate`, does not change the draft state, and appends its prompts to `metadata_json.prompt_logs_json`. A provider failure keeps the previous cover, records `image_generation_error`, and is not written to `moderation_events`. When the draft already has a publication, its stored cover is updated too, so the public post and the draft never diverge.

`regenerate` creates a new content variant without an attempt limit. It reads `news_normalized` (or `news_raw` as fallback) for the original calendar date and never mixes in current live feeds. It requests a fresh cover; if the image provider temporarily fails and the parent already has a valid cover, the child safely inherits that cover and records `image_fallback`, `image_inherited_from`, and the provider error in metadata. Without either a generated or inherited cover, regeneration fails with the actual provider reason. An empty historical corpus is also a moderator-visible error. The parent becomes `superseded` only after the child is successfully created.

## Language quota

Every daily post is built to a RU/EN split. A moderator owns it from **Release control ->
Языковая квота**: the Russian share in percent, **Сохранить квоту** and **Вернуть из
конфигурации**. `RU_RATIO`/`EN_RATIO` in `.env` only seed it.

- **How the split is produced.** `select_items_with_ratio()` in `app/dedup.py` takes the
  best `round(ITEMS_PER_POST * ru_ratio)` Russian items by quality score and fills the rest
  with English ones. With enough material on both sides the split is exact: 70% of a
  ten-item post is 7 RU and 3 EN. LLM topic selection (DeepSeek or GigaChat) only ranks
  the day's material: a short or one-language model answer is topped up from remaining
  on-topic items before the quota runs, so the split follows the feed, not the model's
  taste. The rest of the post pipeline is the same for both networks — topic selection,
  pool expansion, quota, body, editorial review, translation, source titles, image
  prompt. Only the HTTP endpoint, model id and access token differ.

- **A short language is filled from the other one, and said so.** When one language cannot
  supply its share the post is still completed from what is available, and the reason --
  requested versus available per language -- lands in
  `metadata_json.quota_fallback_reason` and in the daily brief.
- **Only the Russian share is stored.** The English one is its complement, so the pair can
  never be saved in a state where it does not sum to 100.
- **Between 1% and 99%.** The band mirrors `RU_RATIO`/`EN_RATIO`, which are strictly
  between 0 and 1: a post here is bilingual by definition, and neither language can be
  switched off entirely.
- **A saved quota governs every following generation** until it is changed again, and
  survives a restart. It lives in `runtime_settings` under the `language_quota` key with
  who saved it and when; **Вернуть из конфигурации** deletes the row and returns to `.env`.
- **The quota is recorded on the material it produced.** `metadata_json.quota_ru_percent`
  is a snapshot, like `topic_label`: changing the setting later does not relabel finished
  posts, so a stored fallback reason is always read against the split that caused it.
- **The daily brief reports the real quota.** It used to print a hard-coded
  `RU 70% / EN 30%` regardless of configuration, which was already wrong for any service
  running another ratio.

## Publication time

One time of day governs every scheduled publication. A moderator owns it from
**Release control -> Время публикации**: a 24-hour picker (hours `00`–`23`, minutes
`00`–`59`, so any time from `00:00` to `23:59`), **Сохранить время** and
**Вернуть из конфигурации**. `PUBLISH_TIME` in `.env` only seeds it.

- **One setting, every post.** This is the service-wide time, not a per-post decision;
  for a single post there is the manual moment below.
- **A saved time governs every following day** until it is changed again, and survives a
  restart. It lives in `runtime_settings` under the `publish_time` key together with who
  saved it and when; **Вернуть из конфигурации** deletes the row and returns to `.env`.
- **Validated by the same rule as `.env`.** `normalize_publish_time()` in
  `app/calendar_logic.py` is the single definition of a valid `HH:MM` from `00:00`
  to `23:59`, called both by the `Settings` validator at startup and by the console.
  A stored value that is somehow unreadable falls back to `.env` rather than stopping
  the scheduler. The console picker lists hours `00`–`23` and minutes `00`–`59`, so
  it does not follow the OS 12-hour clock.
- **The draft window moves with it.** Preparation opens at the publication time minus
  `DRAFT_LEAD_TIME_HOURS` (clamped to `00:00` of the same day), so the console reports the
  new `draft_window_opens_at` next to the time it is derived from.
- **What it does not touch.** A post that already carries a manually scheduled moment
  keeps it, and material already published stays where it is. The change applies to the
  scheduler from the next tick and to the moderation deadline of drafts created after it.

## Manual publication time

The publication time above is one time for the whole service, and **Publish** goes out
immediately. Between the two, a moderator can give a single approved post its own moment.

The control sits in **Editorial desk -> Время публикации**, below the generation buttons:
a date-and-time field, **Запланировать** / **Отменить план**, and a status line. It is
enabled only for a post in `approved`, because only a material already cleared for
publication can be handed to the scheduler.

- The typed value is read in the service `TIMEZONE`, and the field label names that
  timezone (`Дата и время (Europe/Moscow)`). The browser's own timezone never enters the
  round trip: the API returns a ready local string in `scheduled_publish_at_local`
  alongside the naive-UTC `scheduled_publish_at` and the `timezone` itself.
- A scheduled moment **overrides the service-wide publication time for that post**. Until it arrives a tick
  returns `waiting_manual_publish_time` and publishes nothing, even with
  `SCHEDULER_AUTO_PUBLISH_APPROVED=true`.
- The moment is honoured before the calendar rules and regardless of them, so it also
  publishes on a Saturday the scheduler skips; such a tick returns `scheduled_published`.
- The calendar date the post is filed under does not move: `post_date` still comes from
  the draft's `scheduled_post_date`. A Friday post released on Monday stays a Friday post
  in the weekly archive.
- The moment must be in the future and at most 90 days ahead (`MAX_MANUAL_SCHEDULE_DAYS`).
- Publication consumes the moment. So does leaving `approved`: `reject`, `reopen`,
  `regenerate`, and being superseded all clear it, so a tick can never publish a version
  the moderator has taken back.
- **Отменить план** clears the moment and leaves the post `approved`, back on the
  calendar rule. It stays available at any visibility, including a hidden publication.
- If a provider fails during a scheduled publication, the moment is kept and the next
  tick retries; other scheduled publications in the same tick still run.
- `schedule` and `unschedule` are written to `moderation_events` with the moderator's
  comment, like every other decision, and the planned moment is shown in the review queue
  and in the `publish` stage of **Release control**.

Execution needs a tick: either `SCHEDULER_ENABLED=true` or an external
`POST /ops/scheduler/tick`. With the scheduler off the plan is stored and runs on the
next tick, whenever it comes.

## Publication surfaces: Telegram, Dzen and MAX

The website is not the only place a post can go. A service with
`SURFACES_ENABLED=true` can also publish to a Telegram channel, a Dzen channel
and a MAX channel -- either together at one moment, or each on its own schedule
with its own version of the text. In production (`ainewsdesk.ru`) only MAX is
connected as of 2026-09-18; Telegram and Dzen are implemented and covered by
tests but not connected, by the owner's decision. Manual setup is documented in
[docs/deployment/07-surfaces.ru.md](docs/deployment/07-surfaces.ru.md)
(Telegram, Dzen and MAX) and
[docs/deployment/08-max-surface-manual.ru.md](docs/deployment/08-max-surface-manual.ru.md)
(MAX only).

**The website is not one of these surfaces.** Its publication is
`published_posts.visibility`, written by the path that has always written it, and it
means something different from an outbound delivery. Publishing to Telegram does not
publish to the site, and the reverse is equally true. The console lists the site
alongside the surfaces so a moderator sees one picture, but the Decision and Visibility
buttons remain the site's own.

- **A surface belongs to whoever attached it.** `POST /api/surfaces` and its
  siblings sit behind the named-moderator gate: a moderator manages their own
  channels, the administrator reaches theirs through `?owner=`, and the shared
  `X-Moderator-Token` manages none -- it lives in deploy scripts and curl
  commands, which is the wrong place for the key to a public channel. The owner
  is fixed at creation: the credential, the history and the scheduled
  publications belong with the channel.
- **Only an owner's material reaches their channels.** The check stands in two
  places -- where a publication is armed and again inside the dispatcher, under
  `db.lock` -- because a message in somebody else's channel is not undone by a
  deploy. The second one refuses without a retry, since a retry would send it.
  Delivery itself stays one queue for everybody: `dispatch_due` scans by moment,
  not by owner.
- **A moderator's post points at its own page.** The site is the
  administrator's showcase, so the link in their Telegram or MAX message is
  `/news/{slug}` on the API origin ("Читать полностью"), and `/digest/{key}` for
  a digest. The page exists while a channel is carrying the material and asks to
  be indexed only when Dzen is the channel that needs it.
- **A surface that cannot store anything says so first.** Credentials are sealed
  with `SURFACE_SECRET_KEY`, and the rule that demands one runs only for
  `APP_ENV=production` -- so a development or staging install starts happily and
  would fail at the first save. `GET /api/surfaces` reports `storage_ready` and
  `storage_problem`, the console disables the form and shows the reason, and
  `app/main.py` logs it at startup. `python -m app.surface_secrets` prints a key
  to paste into `.env`.
- **Credentials are sealed at rest.** `app/surface_secrets.py` encrypts them with
  AES-GCM under `SURFACE_SECRET_KEY`, which lives in the environment and never in the
  database -- the SQLite file is backed up fourteen times over and copied off the
  machine by hand. The API returns only the last four characters. An empty secret field
  in the form means "keep the stored one", because the form can never show it back.
- **Each surface carries its own version -- except that MAX carries Telegram's.**
  `surface_content` holds a per-surface title, body and cover; `NULL` means inherit
  the canonical material, so a version tracks later edits until someone deliberately
  overrides it. **Адаптировать** rewrites the canonical text for the surface with the
  content model. Telegram and MAX then run a messenger author/editor loop
  (`MESSENGER_EDITORIAL_REVIEW_MAX_ROUNDS`, default 3); extra cycles (1–5) are
  available in the version dialog. The result stays editable by hand. `MAX_SPEC.shares_version_with
  = "telegram"`: while an enabled Telegram surface exists, `SurfaceService._resolve_body`
  hands MAX the Telegram version verbatim and the console shows "текст общий с Telegram"
  on the MAX card. The card keeps its **Адаптировать** / **Править версию** buttons --
  the console routes them to the holder of the version, and the tooltip names both
  ends -- while a direct write to the MAX version through the API is refused with a
  400 that says where to edit instead.
- **Every card names its surface.** A kind chip (`TELEGRAM`, `MAX`, `ДЗЕН`) precedes the
  channel name, and every button, status line, confirmation and the editor title carry
  "Telegram · <channel>" -- two channels an administrator named alike are told apart
  by the chip. The Sunday digest has the same panel on its own tab
  (`entity_kind=digest`).
- **Each surface carries its own moment.** `surface_publications` holds one row per
  (surface, material) with its own state and `scheduled_at`. **Опубликовать везде** and
  **Запланировать везде** are the same route with a wider `surface_ids`: one intent and
  one moment, but delivery stays per surface, so a Telegram failure cannot stop a Dzen
  or MAX publication of the same post.
- **Publishing is not the end of editing.** `SURFACE_ACTIONS` keeps `adapt`, `edit` and
  `publish` in every settled state -- idle, scheduled, published, failed, retracted --
  so a mistake noticed after the post went out is fixed on the same card. On a
  published row **Опубликовать заново** is a *republication*: `dispatch_one` takes the
  previous message (and any leftover replies in `followup_ids_json`) down before sending
  the current version, so the channel never shows two versions of one post. Past the
  surface's retract window the old message cannot be removed by the bot; the new one
  still goes out and the publication carries a warning asking for the old one to be
  removed by hand. A retraction forgets the message ids, so the next publication of
  that row has nothing to take down. **Запланировать везде** on a published row arms
  the same replacement for later; cancelling that plan (`unschedule`) returns the row
  to `published`, not `idle` -- the message is still in the channel, and the card
  keeps offering **Снять публикацию** for it.

### The messenger post (Telegram and MAX)

`app/surfaces/messenger.py` composes one shape for both messengers, so the two
channels cannot drift apart -- and holds the small helpers both adapters would
otherwise each keep a copy of: `plain_text` (markup stripped, entities unescaped,
before either measure is taken), `request_timeout` (the per-call timeout the
service hands over in `config`) and `api_error` (a transport failure classified as
transient or final on the same rule as the image provider):

1. **The post**, under its cover: a bold headline, three to five short theses each
   led by an emoji and separated by a blank line, a link "Читать на ainewsdesk.ru"
   (host from `FRONTEND_BASE_URL`, then `PUBLIC_SITE_BASE_URL`) and the credit line.
   The `href` is the same address the archive **Share** button copies:
   `https://ainewsdesk.ru/?week={week_key}#post-{id}` (Sunday digest — `#digest`).
   It is not the Dzen slug `/news/{date}-{draft_id prefix}`: that path is a
   server-rendered page for the feed, not a route on the static site. Headline plus
   theses must fit `MESSENGER_BODY_LIMIT = 700` visible characters -- an editorial
   budget well under either platform cap. The site link and the credit are the
   service's own lines and are not counted.
2. **Sources stay on the site.** The reading link opens the weekly-archive card,
   which already lists them. The channel gets one message; there is no reply titled
   `Источники:`.

**Адаптировать** is an author/editor loop for Telegram and MAX (`MESSENGER_EDITORIAL_REVIEW_MAX_ROUNDS`,
default 3). The author is shown the same layout skeleton the editor holds the text to,
so the first draft usually has the shape and the rounds go to substance. Length and
layout are decided by the service, not by the model: `messenger_blockers` (over 700,
a thesis without an emoji, fewer than three or more than five theses, Markdown, a URL)
make a candidate not ready whatever the editor said, and travel to the author in the
revision prompt. If the rounds run out over budget, `trim_messenger_to_limit` drops
whole theses from the end rather than cutting inside one. Dzen stays a single rewrite.
Extra cycles (1–5 per request) run from the version dialog against the saved override;
an edit typed into the field is saved first.

A body over 700 is **refused rather than truncated** -- a post cut mid-sentence in a
public channel is worse than no post. Retraction deletes leftover replies from older
posts (`followup_ids_json`) and then the post.

### Telegram

Two details of the Bot API limit are handled explicitly: it counts the text *after*
entity parsing, so `<b>` and `<a href>` cost nothing, and it counts UTF-16 code units,
so an astral emoji costs two. The post goes out as a photo caption (`sendPhoto`) or a
message. Retraction is `deleteMessage` inside the 48-hour window the Bot API allows;
older posts may still have reply ids, and those are deleted first. The adapter checks
the window itself (`ensure_retract_window`, as MAX and Dzen already did) so the console
says «срок отзыва истёк» instead of relaying `MESSAGE_DELETE_FORBIDDEN`.

### MAX

MAX Bot API is the Telegram-shaped destination: a bot token in the `Authorization`
header, a numeric channel id, `POST /messages` with optional image attachment.
The platform cap is 4000
characters of the whole message, counted in characters rather than UTF-16 code
units; the editorial budget is the shared 700 all the same, because a MAX post is
the Telegram post.

The cover is attached as `payload.url` (the documented alternative to `/uploads`),
so it must be reachable over HTTPS -- the same `PUBLIC_API_BASE_URL` rule Telegram
already needs. `chat_id` is an integer only; `@name` is not accepted, and listing
chats via `GET /chats` was withdrawn in June 2026. How to obtain the id is in
[docs/deployment/08-max-surface-manual.ru.md](docs/deployment/08-max-surface-manual.ru.md).
Retraction is `DELETE /messages` inside a 24-hour window.

`platform-api2.max.ru` presents a Минцифры certificate chain that CPython's
default CA store usually lacks. Calls from this adapter retry once without
verification -- the same opt-in GigaChat already uses -- and nowhere else.
There is no MAX proxy setting; `MAX_API_BASE_URL` exists for a host of your own
and production requires it to be https because the bot token terminates there.

### Dzen

**Dzen has no public publishing API for ordinary authors.** The one documented and
permitted way to automate it is the RSS feed a channel may import from a verified site,
which makes Dzen the only *pull* surface here and changes what a publication time means:

- The service makes the material eligible at the chosen minute; Dzen collects it on its
  own polling interval, every 2-5 minutes. "Simultaneously" is accurate to minutes, not
  to the second, and the console says so on the row rather than leaving it to be
  discovered.
- There is no receipt. Dzen assigns the publication its address when it takes it and
  never reports it back, so `external_url` stays empty rather than invented.
- `GET /feeds/dzen.xml` (or `/feeds/dzen/{token}.xml`) is the document Dzen reads.
  `GET /news/{slug}` serves the per-publication page each item points at -- Dzen requires
  one article per resolvable URL on the verified domain, and the console's hash-routed
  SPA cannot provide that. Both are exempted from the API domain's blanket `noindex` in
  `deploy/Caddyfile`; served with `noindex` the import fails silently.
- **Which domain those URLs use** is `Settings.public_base_url`: `PUBLIC_SITE_BASE_URL`
  when set, otherwise `PUBLIC_API_BASE_URL`. Both are supported -- the second is the
  setup where the API domain is the one verified with Dzen, which is why the two paths
  above are crawlable. The effective origin is logged at startup, because it decides
  which domain has to be verified and a mismatch makes Dzen drop every item silently.
- Edits and retractions reach Dzen only inside its seven-day window. Past it, **Снять
  публикацию** refuses with a reason instead of reporting a success that will not happen.

### Reaching Telegram from a network that blocks it

Telegram is unreachable from some networks this service runs on -- every Bot API
call fails with `URLError: [Errno 101] Network is unreachable` while everything
else answers. Two settings route around it, and both apply **only** to Telegram:
`TELEGRAM_PROXY_URL` sends Bot API calls through an HTTP proxy (a `http://`
proxy is not a downgrade -- urllib issues a `CONNECT` and TLS runs end to end
with Telegram), and `TELEGRAM_API_BASE_URL` points at a host of your own that
forwards to the Bot API, which production requires to be https because the bot
token terminates there.

Scoping matters more than either setting. `app/http_client.py` is shared by every
outbound call in the service, so an `HTTPS_PROXY` environment variable would also
route the content models, the image provider, Yandex OAuth and the ingestion --
credentials included -- through a third party, to reach services that were never
blocked. `docs/deployment/07-surfaces.ru.md` §2а covers all of it, including the
VPN-with-policy-routing option that needs no configuration change at all.

### Delivery, retries, and the one case that stops

Dispatch runs from `SchedulerRuntime._loop`, deliberately **outside**
`run_scheduler_tick()`: a tick holds the generator lock, and a surface round trip has
no business waiting for a digest to be written. The cycle is claim (under `db.lock`),
deliver (outside it), record (under it again) -- the same split every model call in
the service uses (`@generating` holds the generator lock, `db.lock` is taken only for
reads and writes; lock order generator -> database), pinned by
`tests/test_lock_contention.py` and `tests/test_surface_lock_contention.py`.

- Nothing goes to a surface unless the material is `approved` (or already
  `published` on the site): `schedule`, `publish_now`, the route (409) and the
  dispatcher itself, at send time, all check it, and a material sent back to
  moderation loses its scheduled surface publications.
- Before the message has left -- a refused connection, a DNS failure, a 429 or
  503 -- the delivery is retried up to `SURFACE_MAX_ATTEMPTS` with an
  exponential delay. A timeout or a 500/502/504 *after* `POST /messages` is
  not: it cannot tell "never sent" from "sent, reply lost", and the row ends
  `failed` with a note to look at the channel. A permanent failure (a bad
  token, a missing channel) is not retried either.
- One delivery per click: a `schedule` over a row the dispatcher has already
  claimed is refused (409), and a retried request carrying the same
  `request_id` gets the first answer back instead of a second message.
- **An interrupted dispatch is never retried automatically.** Telegram and MAX
  have no idempotency key, so a row left `claimed` past `SURFACE_CLAIM_LEASE_SECONDS`
  means the process died somewhere around the send, and nothing here can tell
  "never sent" from "sent, reply lost". Retrying resolves that by guessing, and
  half the guesses put a second copy of a post in a public channel. It stops and
  asks a human to look.
- `POST /ops/surfaces/dispatch` drives the same pass from outside, alongside
  `/ops/scheduler/tick`.

## Generation spend

Every paid HTTP request to a model provider — DeepSeek and GigaChat for text, Alice AI
ART for covers — leaves one row in `generation_usage`, written the moment the response
arrives rather than when a draft is saved: a build that fails validation after the model
has answered is still a bill, and the prompt log, drained into `metadata_json` at save
time, would lose it. The **Spend / Расходы** tab reads that ledger.

- **Four tiles** — today, this week, this month, this year — in the service timezone.
  Weeks run Monday–Sunday and are keyed by the Sunday, the same week the digest is built
  for. A period navigator under the tiles pages the blocks below into the past.
- **How the period's spend is spread over time.** The range is broken down by the
  chosen aggregation — a day by the hour, a week or a month by the day, a year by the
  month unless the reader picks another — each row with its sums and call count; the
  rows add up to the range's total. A calendar period that began before the first ledger
  row starts at that row's day and the current one ends now — a fresh install's year
  starts at the month tracking began, and the future is not a row of zeros.
- **Sums stay in the provider's currency** and sit side by side (`1 240 ₽ · $3,18`).
  There is deliberately no total by exchange rate: a rate without a source is an invented
  number. Money is integer micro-units in the database and fixed-point strings in the
  API; no float ever touches a sum.
- **Who sees what.** An administrator sees everything, including a *By initiator* block
  that names the scheduler, each moderator by login and the operations token. A moderator
  sees only the calls they started by hand — regenerate, extra review, adapt, **Generate
  today's draft** — never the scheduler's daily run. The routes sit behind the named-account gate, so
  the ownerless operations token cannot read a budget.
- **Tokens as reported, cost as a snapshot.** The row keeps `input`, `input_cached`,
  `output` and `reasoning` tokens exactly as the provider returned them (plus the raw
  `usage` object), and `cost_micros` priced by the rates in force at that moment. The
  retry without `max_tokens` is a second row with the same `call_id`, and its first, empty
  answer carries the reasoning tokens that exhausted the budget — usually the dearer of
  the two. The art-director prompt counts towards covers, because that is what it is for.
- **Rates are checked daily, and the tab says whether to trust them.** `usage_rates` is
  an append-only list seeded from `app/usage_pricing.py`; a change of price is a new row
  with a later `effective_from`, never an edit, and `POST /api/moderation/usage/reprice`
  recomputes the past from stored tokens. None of the providers offers a price API, so
  the scheduler does the next best thing once a day (`USAGE_RATES_SYNC_HOURS`): DeepSeek's
  server-rendered price table is fetched and parsed (`USAGE_PRICE_SOURCE_DEEPSEEK`); for
  GigaChat and Alice AI ART an owner may point the service at a JSON feed of their own
  (`USAGE_PRICE_FEED_<PROVIDER>`, `{"rates": [{"model", "unit", "window", "currency",
  "price", "effective_from"}]}`). A fetched price that differs from the row in force is
  appended from the moment of the check; an unchanged page confirms and adds nothing.
  Every attempt is a row in `usage_rate_checks`, and the tab shows one of four states per
  provider: *current* (confirmed within `USAGE_RATES_STALE_HOURS`), *stale*, *check
  failed* with the reason, or *manual* — no source, so the price is whatever an
  administrator last entered. A changed page is a failure, never a silently wrong price.
- **Prices by hand.** An administrator can run the check on demand
  (`POST /api/moderation/usage/rates/sync`) and, when a source is missing or failing,
  enter a price in the tab (`POST /api/moderation/usage/rates`: provider, model, unit,
  window, currency, price, effective date). The model is picked from a list — the
  configured model first, then every id the ledger has billed and the price list names,
  the provider-wide `*`, and a free-text option for an id none of them know. The row is
  appended, the ledger is repriced from its date, and the entry is journalled as
  `usage_rate_added`. DeepSeek bills by UTC
  window — peak on weekdays 01:00–04:00 and 06:00–10:00, half price otherwise — so the
  window is part of the rate key; the scheduler's ~03:00 UTC run is peak. Alice AI ART is
  priced per generated image. The built-in GigaChat-2-Max figures come from a third-party
  quote (Sber's tariff pages were unreachable when the feature was built); the tab shows
  the provider as *manual* until an administrator enters the verified price.
- **One period for the whole tab.** The chart and every block under it — the rows per
  bucket, by kind, by provider and model, by initiator — are computed from one range: the
  one in the chart's *from* / *to* fields at the chosen aggregation. A tile or an arrow
  puts a calendar period into those fields (a day by the hour, a week or a month by the
  day, a year by the month; the current period ends now); a quick range or *Show* sends
  what the fields say. The rows per bucket are listed newest first, 5 / 10 / 15 / 20 / 25
  per page.
- **The chart.** A line or a histogram of the range's buckets, one currency at a time —
  dollars and roubles never share an axis. Buckets are the desk's wall-clock hours and
  days; empty buckets are drawn as zeros, calls without a priced sum as a hairline. At
  most 1 000 buckets per chart: eight months by the hour are refused, not stalled.
- **Honest gaps rather than zeros.** A `200` without `usage` is `no_usage` with a `NULL`
  cost and a *no usage data* badge; a successful call with no price in force at its moment
  is *no rate* — hovering the badge explains why per model (no price for these units, a
  price that only starts later, no price for that billing window, usage without token
  counts, mixed currencies) with the calls' count and time and the date a new rate row
  must start from, and an administrator's click fills the rate form with it; a request
  that errored or timed out is counted as *failed* — the provider may have charged for
  it, nothing confirms it. Only `ok` and `empty` (a 200 with tokens but no
  text) rows carry money. The `local` provider writes nothing.
- The owner of each call (`owner_kind`/`owner_id`: draft, digest, surface) is stored but
  not shown; per-post cost was left out of the first version on purpose, and adding it
  later needs no migration.

## Topic configuration

The topic plan is a catalogue of rubrics plus the weekday assignment that selects from
it. Every owner has their own, edited from the **Topics** tab of the console. `.env` is the
administrator's seed and a moderator's template (owner decision 14,
`openspec/changes/moderator-empty-topic-plan-v1`).

- The plan is one persistent revision, not a per-week document. A saved plan governs every
  following week until it is edited again — there is no weekly re-approval.
- A change applies to the **next generation run**. Material already generated keeps the
  topic, the labels and the keywords (`topic_keywords_json`) frozen into its `metadata_json`,
  so renaming a topic never rewrites what has already been published. Regenerating, reviewing
  or re-covering an existing draft runs under that draft's rubric; the rule that picks the live
  definition or the snapshot is in `openspec/changes/topic-rename-new-entity-v1/design.md`.
- Until the administrator saves anything, their plan is derived from `DAILY_TOPICS` (JSON
  list, at least 5 items) and `TOPIC_KEYWORDS` (JSON object `{topic: [keywords...]}`), with
  the display names from `TOPIC_LABELS_RU` / `TOPIC_LABELS_EN`. A service that has never been
  edited behaves exactly as it did before the plan existed.
- **A moderator starts with an empty plan.** **Use template topics** fills the form with the
  `.env` topics; nothing is stored until **Save plan**. An empty plan prepares no daily draft:
  **Generate today's draft** answers `409 topic_plan_empty` before any source, budget check or
  paid call, the scheduler reports `no_topics` for that desk without taking the pass's
  generation, and **Release on schedule** cannot be switched on (`409 topic_plan_empty`;
  switching it off always works).
- Moderators who had no plan of their own when this rule arrived were given the `.env` topics
  as their own plan once, on the first start of that release (`updated_by` is
  `system:configuration`, mark `runtime_settings.topic_plan_moderators_seeded`); the
  deployment check is in `docs/deployment/deployment-guide.ru.md` §11.2.
- Stored per owner under the `topic_plan` key of `account_settings`, which also records who
  saved the revision and when. **Restore from configuration** is offered only where the
  default is `.env` (the administrator); it deletes the row. A stored plan that cannot be read
  falls back to `.env` for every owner and is reported (`plan_error`), not read as empty.
- A rubric carries a slug, a Russian and an English name, and its keywords. The slug is
  what published material is filed under, and the console derives it from the Russian name
  (transliterated, made unique within 40 characters, never `weekly_digest`) and shows it as
  read-only text; nobody types it. A rubric is the pair of slug and Russian name: **a new
  Russian name is a new rubric** with a new slug, the old one leaves the plan, and its
  material stays filed under the old slug — no aliases, no archive rewrite (owner decision
  13, `openspec/specs/product-decisions.md`). Typing the saved name back before saving
  restores the saved slug; editing only the English name or the keywords keeps it. The
  server still validates the plan: lowercase Latin letters, digits and underscore, 2 to 40
  characters, unique, `weekly_digest` reserved.
- The GNews query for the day is built from that topic's keywords; RSS+GNews candidates are
  then filtered by thematic relevance, and the topic's *name* — not its slug — is what the
  selection model is asked to judge against.
- **Keywords decide what a post may cite.** A source has to mention the topic to be used;
  when a day holds fewer on-topic items than `TOPIC_SELECTION_MIN_ITEMS`, the pool is topped
  up *to that floor only*, and only from other AI material — never from the raw feed. An
  article outside the subject (a general-science feed item, say) is never attached to a
  post, and the reason a day came out short is shown next to the source counts in the
  moderator's daily brief. Widening the vocabulary is how a moderator widens a thin day.
- The schedule covers Monday through Friday. Saturday is skipped by the scheduler, and a
  manual Saturday post reuses Friday's topic, because the weekday lookup is clamped to the
  scheduled range. Sunday builds a digest and takes no topic from the plan.
- One rubric may serve several weekdays, so the catalogue can hold fewer than five entries.
  The five-topic minimum applies only to the `DAILY_TOPICS` seed.
- `GET /api/moderation/topics` returns the plan; `POST /api/moderation/topics` replaces it
  wholesale (a partial update could leave a weekday pointing at a topic the same request
  deleted); `POST /api/moderation/topics/reset` drops it. All three require a moderator.

## Scheduler and Stage 1 limitations

- `SCHEDULER_ENABLED=false` by default. When enabled, the app starts the custom in-process `SchedulerRuntime`: one daemon thread calls `run_scheduler_tick()` every `SCHEDULER_INTERVAL_SECONDS`. This is not APScheduler or a durable/distributed job queue.
- The daily draft is prepared ahead of publication: a tick creates/uses it from `PUBLISH_TIME` minus `DRAFT_LEAD_TIME_HOURS` (clamped to `00:00` of the same day) and returns `daily_draft_prepared` until `PUBLISH_TIME`. Before that window a tick returns `waiting_draft_window` with `draft_window_opens_at`. Publication itself still happens only at/after `PUBLISH_TIME`. To prepare the draft even earlier, the moderator uses **Generate today's draft** in the review queue (`POST /api/moderation/generate`); the scheduler then reuses that draft rather than creating a second one.
- **Generate today's draft** is repeatable. An existing draft never blocks it: each run collects sources again, stores a new draft version with `parent_draft_id` and an incremented `regenerate_attempts`, and marks the replaced version `superseded` — only after the new one is written, so a failed run leaves the current draft untouched. The replacement inherits the previous cover when the image provider fails, and the superseded version stays in the queue with `reopen` available.
- A draft prepared before `PUBLISH_TIME` keeps `moderation_deadline_at` at the publish moment instead of `created_at + MODERATION_SLA_MINUTES`, so lead-time preparation cannot expire the draft hours before it is due. A draft created at/after `PUBLISH_TIME` keeps the full SLA window.
- Generation is all-or-nothing: because the cover is mandatory, an image-provider failure discards the draft entirely, including the generated `body_ru`. The tick then returns `daily_generation_failed`, and `GET /api/pipeline/status/latest` reports the provider reason as `last_error` plus a failed `scheduler` stage. The reason is held in memory only and is lost on restart.
- With `SCHEDULER_AUTO_PUBLISH_APPROVED=true`, an approved draft is published by a tick at/after `PUBLISH_TIME` — unless the moderator gave that draft its own publication moment, which wins (see "Manual publication time").
- A tick publishes due manual moments before it looks at the calendar at all, so a scheduled post also goes out on a Saturday (`scheduled_published`) or on the Sunday reserved for the digest.
- `POST /ops/publish-approved` publishes immediately and does not enforce `PUBLISH_TIME`; it is a manual local/operations override, not the normal scheduled path.
- Moderation reminders go to the process log only. An SMTP transport does exist and is mandatory in production, but it carries verification codes and invitations — wiring reminders to it is planned/future.
- Web sessions are signed, expiring, `HttpOnly` cookies that reference a revocable row in `moderator_sessions`, so a sign-out or an administrator closes access at once instead of waiting out the TTL. Production uses a PBKDF2-SHA256 moderator password hash, secure cookies, exact-origin CORS, origin checks for browser mutations, and login throttling.
- `SOURCE_PROVIDER=auto` uses the demo corpus only when both `RSS_URLS` and `GNEWS_API_KEY` are empty. Non-empty feeds or a GNews key switch to live items under `auto` and `local`. `real` always uses the network.
- Saturday generates nothing on its own, but an approved manual Saturday draft is published by a tick at/after `PUBLISH_TIME` exactly like a weekday post (`daily_published`; before the hour the tick reports `waiting_publish_time`). A moderator-chosen moment still wins over `PUBLISH_TIME` (`waiting_manual_publish_time`, then `scheduled_published`). Without an approved draft the day stays `skip_day`.
- At/after `PUBLISH_TIME` the tick publishes the day's *approved* version, whichever position it holds: a moderator may reopen and approve an older version while a newer one is still awaiting moderation, and that approved version is the one that goes out. Before the hour the tick keeps reporting the newest version as `daily_draft_prepared`.
- Sunday stores the digest under `week_key=<Sunday ISO date>`, over the Monday-Saturday window of that week, initially as `awaiting_moderation/unpublished`. With DeepSeek/GigaChat configured, `body_ru` is a model-written review of the week's published posts; the offline local provider keeps the deterministic assembly of those post bodies. Both open with `Недельный дайджест: <name derived from the week's posts>`; that whole first line is the digest title. The digest reaches public APIs only after separate Approve and Publish actions.
- The public weekly page orders cards by recency: closer calendar dates appear higher. A daily post uses `post_date`; the digest uses `week_key` (Sunday), so a public digest sits above that week's Monday-Saturday posts.
- The digest has its own cover in `weekly_summaries.image_url`, generated from the digest text under the `weekly_digest` topic. It is created on the first build and replaced only by an explicit regeneration. When the image provider fails during a build and the digest has no cover yet, the build is **not** discarded: the digest borrows the cover of the newest public post of its week (`metadata_json.image_fallback = inherited_post_cover`, `image_inherited_from = <draft_id>`, the provider reason in `image_generation_error`), the borrowed cover is bound to the digest in `post_image_links`, and the console says so next to **Regenerate cover**. Only a week whose posts have no cover at all still fails with `digest_generation_failed`.
- Hiding, unpublishing, restoring, or replacing a daily post rebuilds an existing digest from the current public Monday-Saturday posts, keeps its cover, and returns it to `awaiting_moderation/unpublished` for re-approval. A digest explicitly hidden by the moderator keeps its exact snapshot until Restore or Regenerate. If no public post remains, the retained digest stays unpublished.

## Notes

- Runtime UI: `app/static/index.html` is the markup; the stylesheet `styles.css`, the interface dictionary `i18n.js` and the application script `app.js` sit next to it, linked by absolute path and stamped `?v=<hash>` by the build. It is the public **AI News Desk** weekly archive plus a moderator workspace. Guests see the feed without a login form; the moderator opens **Вход для редакции** in the footer (or `/#desk`). A visitor without an account also has **Регистрация** in the top bar (or `/#register`, where the «Для бизнеса» page links), which opens the same dialog on its registration step; while the «Для бизнеса» page is on, the top bar also carries **Оставить заявку**, a link to that page's application form (`/business/#lead`), and the page's own top bar carries the same two buttons (`presale-header-and-max-examples-v1`). Previous/next controls jump only to weeks containing public posts or a public digest and are disabled at archive boundaries; empty weeks are not navigable. A single empty state remains only when the entire archive has no public content. Within a week the Sunday digest appears above the daily posts, because its `week_key` is later than Monday-Saturday `post_date` values. A digest card is titled with the headline of the week, exactly as a daily post is titled with its own headline; the kind of publication and the week it covers live in the subtitle under it, as `Воскресный дайджест · за неделю 24 августа — 30 августа 2026 · 23:44 · 30 августа 2026` (English: `Sunday digest · for the week of ...`). Neither card repeats its title in the body text. Publication headlines on the public cards, on **Editorial desk**, and on **Weekly digest** span the card; they do not stack into a narrow left-hand column after a moderator rewrite. Each public daily-post and Sunday-digest card has an icon-only **Share** control on the right of the meta line (it does not add a row below the byline). On a touch device it opens the system share sheet; otherwise it copies a client URL of the form `/?week=<Sunday ISO date>#post-{id}` or `#digest` (the English document uses `/en/` instead of `/`). That URL reopens the same week and scrolls to the card. It is not the API field `public_url` (`/news/{id}`), which is still a logical value without an HTML route. The review queue carries a **Generate today's draft** control for on-demand generation; it is disabled while another moderation action is running and reports provider failures as a toast. On a skipped day it asks for confirmation first and then repeats the call with `allow_skipped_day`.
- The **Editorial desk** decision block ends with **Время публикации**: the date-and-time field and the **Запланировать** / **Отменить план** pair that give an approved post its own publication moment instead of `PUBLISH_TIME`. The field is enabled only while `schedule` is among the backend-provided `allowed_actions`, a typed-but-unsent value survives a background refresh of the queue, and the planned moment is repeated in the queue item meta as `план: <moment>`.
- The **Editorial desk** review queue is grouped and paged by the calendar day a material is filed under, one day per load. Above the queue sit `‹` / `›` steps, a date field and a **Сегодня** button, and below them the list of days that carry material with a count each. The desk opens on the service's today even when that day is still empty; the empty group then says so and invites another date. The step buttons walk that list, not the calendar, so they skip straight over weekends and gaps. A day typed into the date field is honoured even when it holds nothing. A day in the list opens on the press rather than on the release, and the list scrolls by whole rows: a row left clipped at an edge used to scroll itself into view under the pointer, which swallowed the click and made the list look dead while the date field still worked. Picking the day that is already open reloads it instead of doing nothing. Switching day reloads the counters together with the queue, so the count on a day chip always matches the number of posts listed under it -- refreshing only the queue left the chip quoting whatever the index held when it was last fetched, and a change made by another moderator, the scheduler or an API client showed up in one place but not the other. A day whose material could not be loaded says so instead of being drawn as an empty day under a chip that still counts material.
- The moderator sidebar scrolls independently of the page: it is bounded to the viewport height and carries its own scrollbar, so the review queue at its bottom stays reachable on a short screen. Without that bound a sticky column taller than the viewport stops moving once it sticks, and everything below the fold becomes unreachable however far the page is scrolled. Reaching either end of the sidebar does not start scrolling the page, and the date list keeps its own capped scroll inside it. Below 1100px the layout drops to one column and the sidebar flows with the page again.
- The day a material is grouped under is `published_posts.post_date`, then the draft's `scheduled_post_date`, then its local creation day. A manual publication moment does not move it: a Friday post released on Monday stays under Friday, in the desk exactly as in the weekly archive.
- The moderator console has six sections: **Editorial desk** (draft review, the generation-provider selector, the publication-time control, and the review queue), **Weekly digest** (week list, preview titled with the headline of the week over a subtitle carrying the covered window and the state, the correction form and cover gallery, and the full Approve/Publish/Reject/Unpublish/Hide/Restore/Reopen/Regenerate/Regenerate cover lifecycle), **Release control** (pipeline status), **Spend / Расходы** (what the model providers were paid for the day, week, month and year, by kind, by model and — for an administrator — by initiator; see "Generation spend"), and **Topics** (the topic catalogue and the Monday-Friday schedule; see "Topic configuration"),
  and **Доступ / Access** (active sessions, the account card, the sign-in journal, email
  verification, the second-factor switch, credential change, Yandex ID linking, and — for an
  administrator — a Мои/Все switch over the live sessions of the whole service, the user list,
  and the session history).
- The Access tab is a column of cards beside one tall sticky sidebar: active sessions, then --
  for an administrator -- the user list and the session history, each the same width and each
  behaving the same way. The user list used to span both columns, which put it below a sidebar
  tall enough to push it off the fold and made it wider than the card above it. Below 1100px the
  layout drops to one column and the account card returns to its place directly under the
  reader's own sessions, ahead of the two administrative panels.
- The provider selector sits at the top of the Editorial desk sidebar, directly above **Generate today's draft**, because it decides what the next generation run uses.
- The draft meta line and the digest meta line show the networks behind the publication as `DeepSeek/Alice AI ART`; drafts created before this feature have no recorded providers and simply omit the credit. Public post and digest cards name no network: they end with the AI disclosure line after the sources, in the reader's language (`ai-content-disclosure-v1`).
- The `RU | EN` switch in the top bar changes both the interface labels and the
  language edition of every publication, for guests and moderators alike. The
  local server also serves `/en/`, mirroring the deployed static artifact.
- Local moderator credentials come from `MODERATOR_LOGIN`/`MODERATOR_PASSWORD` in `.env`, and
  only for the **first** start: they seed one account (role `admin`) into SQLite, after which the
  database is authoritative and editing `.env` no longer changes the password. Use the **Доступ**
  tab to change credentials, or `python -m app.manage_moderator reset-password --login <login>`
  if you are locked out.
- There is no demo sign-in button. It used to ship working credentials as literals in the bundle
  published to the static host, hidden only by a client-side flag.
