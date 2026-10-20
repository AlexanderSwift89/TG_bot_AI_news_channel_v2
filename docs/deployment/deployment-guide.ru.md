# Публикация AI News Desk: Yandex Cloud, REG.RU и GitHub Actions

Публичный бренд сайта — **AI News Desk** (`ainewsdesk.ru`). Каталоги на ВМ и
имена Compose по-прежнему используют `signal-desk` (`/opt/signal-desk`) — это
инфраструктурный идентификатор, его не переименовывают вместе с UI.

Документ описывает подготовку, первый запуск, CI/CD, проверку и откат production-контура. Команды выполняются из корня репозитория, если не указано иное.

Пошаговые инструкции «куда нажимать» в каждом внешнем сервисе вынесены в
соседние файлы этого каталога:
[Yandex Cloud](01-yandex-cloud.ru.md) ·
[GitHub](02-github.ru.md) ·
[REG.RU](03-reg-ru.ru.md) ·
[провайдеры контента](04-content-providers.ru.md) ·
[настройка доступа](06-access-manual-setup.ru.md) ·
[приемка в UI](05-acceptance-ui.ru.md) ·
[внешние каналы](07-surfaces.ru.md) ·
[MAX](08-max-surface-manual.ru.md).
Навигация по каталогу — в [README.md](README.md).

## 1. Итоговая архитектура

```text
GitHub pull request
  └─ pytest + сборка frontend + сборка и smoke-test Docker

GitHub main
  └─ CI публикует ghcr.io/<owner>/<repo>/ai-news-web-service:<commit-sha>
       └─ deploy-production после успешного CI
            ├─ Yandex Cloud VM: Docker Compose
            │    ├─ Caddy :80/:443
            │    └─ FastAPI :8000, одна реплика
            │         └─ persistent disk: /opt/signal-desk/data/service.sqlite3
            └─ REG.RU: frontend + robots.txt + sitemap.xml по SFTP
```

Используйте соседние HTTPS-поддомены одного домена:

- frontend: `https://ainewsdesk.ru`;
- API: `https://api.ainewsdesk.ru`.

Это сохраняет cookie-сессию модератора в same-site режиме. API на несвязанном домене потребует `SameSite=None` и может быть заблокирован политикой third-party cookies браузера.

Ограничение Stage 1: запускайте ровно одну реплику `api`. SQLite и внутрипроцессный scheduler не имеют распределённой блокировки. Для нескольких реплик сначала нужны общая БД и отдельный scheduler/worker.

### 1.1 Ограничения этапа «Платформа»

Пять ограничений: все вытекают из одной реплики, одного генератора и одного календаря; все —
осознанные, а не дефекты.

**Одна генерация за проход планировщика.** Проход готовит дни всех владельцев по очереди, но
генерирует ровно один: день — это минуты вызовов моделей под `generation_lock`, а поток планировщика
должен вернуться. Остальные владельцы получают `daily_generation_deferred` и попадают в следующий
проход через 30 секунд. Потолок: при K владельцах с одинаковым временем публикации последний
черновик готов примерно через K × (время генерации + 30 с). При t ≈ 4 мин и 10 владельцах это ≈ 45
минут после открытия окна — окно открывается за `DRAFT_LEAD_TIME_HOURS` (по умолчанию 3 часа) до
публикации, так что запас есть. Если владельцев станет заметно больше, следующий шаг — очередь
заданий и воркер, а не увеличение числа генераций за проход.

**Перерасход в пределах одного прогона.** Месячный лимит проверяется на входе в генерацию, а не во
время неё: прогон, начавшийся под лимитом, не прерывается. Значит, владелец может выйти за лимит на
стоимость одного прогона — альтернатива (обрыв на середине) стоит столько же и оставляет
недописанный материал. Лимит задаётся в рублях
(`PUT /api/admin/accounts/{account_id}/budget`), снимается значением `null`, и по умолчанию его нет.

**Курс USD → RUB — один на сервис** (`PUT /api/admin/budget/fx`, ключ `budget_fx_usd_rub` в
`runtime_settings`). DeepSeek выставляет счёт в долларах, GigaChat и Yandex — в рублях; без курса
рублёвый лимит покрывал бы только часть расходов, поэтому конечный лимит при настроенном DeepSeek
без курса отклоняется кодом `budget_fx_required`. Курс вводится руками и не обновляется сам:
проверяйте его вместе с ценами (§13) — в карточке бюджета рядом с ним стоит дата последнего
изменения. Валюта, для которой курса нет, не считается нулём: она отдельной строкой в поле
`unconverted`, чтобы итог не выглядел полным.

Лимит вводится до копейки, курс — в разумных пределах; правила ввода и отказ `budget_invalid` —
change `openspec/changes/form-input-contracts-v1`. Оператору из них следуют две вещи. Лимит,
сохранённый раньше с долями копейки или выше нынешнего потолка, не мигрирует: кабинет показывает его
округлённым до копейки, меняется он только следующей правкой (проверочные запросы перед выкладкой —
раздел «Прежние значения» `design.md` того же change). Сохранённый курс, который не читается как
число, сервис считает отсутствующим: строка курса пропадает из карточки бюджета, долларовый расход
уходит в `unconverted` — введите курс заново.

**Часовой пояс один на сервис** (`TIMEZONE`, по умолчанию `Europe/Moscow`). Время публикации
владелец задаёт своё, но читается оно в поясе сервиса: владелец в другом поясе увидит своё «09:00»
московским. Пояс на владельца — отдельный шаг, он задевает календарь дня, ключ недели и срок
модерации, то есть всё, что сегодня считается от одной локальной даты.

**Заголовок поверхности уникален на весь сервис.** Ограничение `UNIQUE(kind, title)` в
`surface_accounts` миграциями этапа не перестраивалось: два владельца не могут назвать свои каналы
одинаково, второй получает `409 surface_title_taken`. Владелец в заголовке не участвует, поэтому
чужой занятый заголовок виден только по отказу — имени канала отказ не раскрывает. Перестройка
ограничения — отдельная миграция, когда это начнёт мешать.

## 2. Что уже подготовлено в репозитории

| Файл | Назначение |
|---|---|
| `Dockerfile` | production image, non-root user, `/healthz` |
| `docker-compose.yml` | локальный контейнерный запуск |
| `compose.production.yml` | API + Caddy для Yandex Cloud VM |
| `deploy/Caddyfile` | HTTPS reverse proxy и TLS через ACME |
| `deploy/deploy-backend.sh` | backup, предполётная проверка `.env`, deploy по immutable image SHA, health-check, auto-rollback |
| `app/preflight.py` | `python -m app.preflight` — принимает ли образ конфигурацию сервера; запускается до замены контейнера |
| `deploy/rollback-backend.sh` | ручной откат на предыдущий image |
| `deploy/smoke-test.sh` | публичные API/frontend smoke-проверки |
| `scripts/build_frontend.py` | создание frontend-артефакта для REG.RU |
| `.github/workflows/ci.yml` | тесты, Docker smoke, публикация image в GHCR |
| `.github/workflows/deploy.yml` | backend deploy по SSH и frontend deploy по SFTP |
| `.env.production.example` | полный шаблон production-настроек приложения |
| `deploy/deploy.env.example` | шаблон домена API и ACME email |

В репозитории нет реальных паролей и API-ключей. Они остаются в GitHub Environment и в `/opt/signal-desk/.env` на VM.

## 3. Предварительные требования

Нужны:

1. GitHub-репозиторий с веткой `main` и включёнными Actions/Packages.
2. Yandex Cloud folder, платёжный аккаунт, сеть, subnet, статический публичный IPv4.
3. REG.RU домен и хостинг с SFTP-доступом.
4. Два DNS-имени из одного родительского домена.
5. Локально: Python 3.11+, Docker и Docker Compose.
6. Production credentials внешних провайдеров: GNews/RSS, DeepSeek или GigaChat, Alice AI ART.

Перед инфраструктурными работами проверьте проект локально по разделу 4.

## 4. Полная локальная проверка до CI/CD

### 4.1 Offline-профиль без внешних API

PowerShell:

```powershell
Copy-Item .env.example .env
python -m pip install --upgrade pip
python -m pip install ".[dev]"
pytest -q
python scripts/build_frontend.py `
  --api-base-url https://api.example.test `
  --site-url https://site.example.test `
  --output-dir dist/frontend
docker compose up --build -d
```

Bash:

```bash
cp .env.example .env
python -m pip install --upgrade pip
python -m pip install '.[dev]'
pytest -q
python scripts/build_frontend.py \
  --api-base-url https://api.example.test \
  --site-url https://site.example.test \
  --output-dir dist/frontend
docker compose up --build -d
```

Проверьте:

```bash
curl -fsS http://127.0.0.1:8000/healthz
curl -fsS http://127.0.0.1:8000/api/auth/session
curl -fsS http://127.0.0.1:8000/api/public/posts/latest
```

Откройте `http://127.0.0.1:8000/` и выполните:

1. вход через подвал **Вход для редакции** логином и паролем учётной записи (в production — теми, что задал администратор; кнопки демо-входа больше нет; в поле пароля есть кнопка показа символов);
2. ingest;
3. approve;
4. publish;
5. проверку публичной ленты;
6. перезапуск контейнера и проверку сохранности `data/service.sqlite3`.

Подробный функциональный сценарий находится в `docs/runbook-local.ru.md`. Ручные граничные сценарии перечислены в `docs/manual-scenarios-checklist.md`.

Остановка:

```bash
docker compose down
```

### 4.2 Профиль реальных интеграций

В локальном `.env` задайте:

```dotenv
SOURCE_PROVIDER=real
CONTENT_PROVIDER=auto
IMAGE_PROVIDER=auto
RSS_URLS=["https://..."]
GNEWS_API_KEY=...
DEEPSEEK_API_KEY=...
GIGACHAT_API_KEY=...
YANDEX_ART_API_KEY=...
YANDEX_ART_FOLDER_ID=...
```

Запустите сервис и:

```bash
python scripts/check_sources.py
```

Не отправляйте `.env`, ответы с токенами или provider credentials в git и в публичные логи CI.

## 5. Подготовка Yandex Cloud

### 5.1 Создайте VM

Через Yandex Cloud Console создайте:

- Ubuntu 22.04 LTS;
- 1–2 vCPU, 2 GB RAM для Stage 1;
- boot disk от 15 GB;
- отдельный persistent network SSD/HDD от 10 GB для SQLite;
- статический публичный IPv4;
- при создании ВМ можно включить **Cloud Backup** (см. консольный гайд,
  раздел 6) либо позже настроить расписание снимков диска данных;
- service account при необходимости доступа к другим ресурсам Yandex Cloud;
- SSH public key пользователя, например `yc-user`.

Security Group:

| Порт | Источник | Назначение |
|---|---|---|
| 22/tcp | только IP команды/GitHub runner через разрешённый маршрут | SSH deploy |
| 80/tcp | `0.0.0.0/0`, `::/0` | ACME и redirect на HTTPS |
| 443/tcp | `0.0.0.0/0`, `::/0` | публичный API |
| 8000/tcp | не открывать | API доступен только Caddy внутри Compose |

Если ограничить 22 только фиксированными IP невозможно из-за GitHub-hosted runners, используйте bastion/VPN или self-hosted runner. Не оставляйте password SSH login и root login включёнными.

### 5.2 Подключите постоянный диск

На VM найдите новый диск:

```bash
ls -l /dev/disk/by-id/
lsblk -f
```

Следующая команда уничтожает содержимое выбранного устройства. Выполняйте её только для нового пустого data disk:

```bash
sudo mkfs.ext4 /dev/disk/by-id/<data-disk-id>
sudo mkdir -p /opt/signal-desk/data
sudo blkid /dev/disk/by-id/<data-disk-id>
```

Добавьте UUID в `/etc/fstab`:

```fstab
UUID=<uuid> /opt/signal-desk/data ext4 defaults,nofail 0 2
```

Затем:

```bash
sudo mount -a
findmnt /opt/signal-desk/data
```

Не включайте auto-delete для data disk. Cloud Backup (или ежедневные снимки
диска `signal-desk-data`) не заменяют SQLite backup, но дают второй уровень
восстановления. Настройка в консоли — в
[01-yandex-cloud.ru.md](01-yandex-cloud.ru.md), раздел 6.
Deployment script дополнительно вызывает `mountpoint` и прекращает запуск, если
диск не смонтирован. Это не позволяет незаметно создать пустую production-БД на
boot disk при ошибке `fstab` или временной недоступности data disk.

### 5.3 Установите Docker

Установите Docker Engine и Compose plugin из официального Docker apt-репозитория для Ubuntu. После установки:

```bash
sudo systemctl enable --now docker
sudo usermod -aG docker yc-user
sudo install -d -o yc-user -g yc-user -m 755 /opt/signal-desk
sudo chown -R 10001:10001 /opt/signal-desk/data
```

Переподключитесь по SSH, чтобы применилось членство в группе:

```bash
docker version
docker compose version
```

UID `10001` задан в `Dockerfile` для non-root пользователя приложения. Корень
`/opt/signal-desk` принадлежит deploy-user, но каталог persistent data должен
быть доступен на запись именно UID `10001`.

### 5.4 Создайте production `.env`

Локально скопируйте `.env.production.example`, заполните его и безопасно передайте на VM как `/opt/signal-desk/.env`. Не добавляйте файл в git.

Сгенерируйте парольный hash:

```bash
python -c 'import hashlib,secrets; p=input("Password: ").encode(); s=secrets.token_urlsafe(18); i=390000; print("pbkdf2_sha256$%d$%s$%s" % (i,s,hashlib.pbkdf2_hmac("sha256",p,s.encode(),i).hex()))'
```

Сгенерируйте секреты:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Минимальные обязательные production-значения:

```dotenv
APP_ENV=production
CORS_ALLOW_ORIGINS=["https://ainewsdesk.ru"]
PUBLIC_API_BASE_URL=https://api.ainewsdesk.ru

MODERATOR_LOGIN=moderator
MODERATOR_PASSWORD=unused-when-hash-is-configured
MODERATOR_PASSWORD_HASH=pbkdf2_sha256$390000$...
MODERATOR_TOKEN=<случайный operations token>
SESSION_SECRET=<случайная строка не короче 32 символов>
SESSION_COOKIE_SECURE=true
SESSION_COOKIE_SAMESITE=lax
SESSION_COOKIE_DOMAIN=

SQLITE_PATH=/app/data/service.sqlite3
SCHEDULER_ENABLED=true
SOURCE_PROVIDER=real
CONTENT_PROVIDER=auto
IMAGE_PROVIDER=auto
```

Заполните provider keys и весь business config из `.env.production.example`.
Если нужны внешние каналы (Telegram, Дзен, MAX): `SURFACES_ENABLED=true`,
`SURFACE_SECRET_KEY` из `python -m app.surface_secrets` (не копируйте
`SESSION_SECRET`), `PUBLIC_API_BASE_URL` уже https. Токены ботов и `chat_id` в
`.env` не кладут — их вводит администратор в кабинете.
Пошагово: [07-surfaces.ru.md](07-surfaces.ru.md), отдельно MAX:
[08-max-surface-manual.ru.md](08-max-surface-manual.ru.md).

Установите права:

```bash
chmod 600 /opt/signal-desk/.env
```

Приложение fail-closed: при demo login, default token/secret, отсутствии hash, не-HTTPS CORS или insecure cookie production startup завершится ошибкой.

### 5.5 Создайте `.deploy.env`

До первого workflow создайте файл на VM вручную:

```dotenv
API_DOMAIN=api.ainewsdesk.ru
ACME_EMAIL=<email администратора для ACME>
```

`IMAGE_REF` хранится отдельно в `.release.env` и обновляется deployment script. Установите:

```bash
chmod 600 /opt/signal-desk/.deploy.env
```

## 6. DNS и HTTPS

Создайте:

1. `A api.ainewsdesk.ru` → статический IPv4 Yandex Cloud VM.
2. Записи frontend-домена по инструкции REG.RU для выбранного хостинга.

До первого backend deploy проверьте:

```bash
nslookup api.ainewsdesk.ru
```

Caddy получает и обновляет TLS-сертификат автоматически. Для этого DNS должен уже указывать на VM, а порты 80/443 должны быть доступны.

### 6.1 Исходящий TLS: корень НУЦ Минцифры

`platform-api2.max.ru` (MAX), `api.giga.chat` и прежний `gigachat.devices.sberbank.ru` (Сбер) отдают цепочки, подписанные
НУЦ Минцифры; в образе `python:3.11-slim` этого корня нет. Пока его нет, адаптеры MAX и GigaChat
повторяют запрос без проверки сертификата (`TLS_INSECURE_RETRY=true`, лог старта предупреждает).

Чтобы закрыть это:

1. Скачайте корневой сертификат «Russian Trusted Root CA» с портала Госуслуг (PEM) и положите
   его в репозиторий как `app/certs/russian_trusted_root_ca.crt` (см. `app/certs/README.md`).
   `Dockerfile` при сборке добавит его в системное хранилище образа.
2. После деплоя пересобранного образа задайте в `/opt/signal-desk/.env` `TLS_INSECURE_RETRY=false`
   и пересоздайте контейнер. С этого момента MAX и GigaChat, как и весь остальной трафик,
   отказывают на чужой цепочке.
3. Проверка: `docker compose ... exec api python -c "import ssl,urllib.request; urllib.request.urlopen('https://platform-api2.max.ru', timeout=10)"`
   должна завершиться HTTP-ошибкой от сервера (401/404), а не `CERTIFICATE_VERIFY_FAILED`.

Для локального venv тот же файл указывается через `TLS_CA_BUNDLE=app/certs/russian_trusted_root_ca.crt`.

## 7. Подготовка REG.RU

В личном кабинете REG.RU найдите:

- SFTP host;
- port, обычно 22;
- user/password;
- document root сайта, например `/var/www/<пользователь>/data/www/ainewsdesk.ru`.

Используйте SFTP, а не незашифрованный FTP. Проверьте ручное подключение:

```bash
sftp -P 22 <user>@<host>
```

CI загружает:

- `dist/frontend/index.html`;
- `dist/frontend/runtime-config.js`;
- favicon-набор: `favicon.ico` (слой 32×32), `apple-touch-icon.png` (180×180),
  `icon-192.png` (PNG 192×192, `rel="icon"` для выдачи), `icon-512.png` (512×512),
  `site.webmanifest`;
- `dist/frontend/robots.txt`;
- `dist/frontend/sitemap.xml`.

`runtime-config.js` генерируется из `PRODUCTION_API_BASE_URL`, а canonical,
Open Graph, `robots.txt` и `sitemap.xml` — из `PRODUCTION_FRONTEND_URL`;
демо-вход удалён из кабинета целиком, поэтому флага `demoLoginEnabled` больше нет.
Публичный smoke (`deploy/smoke-test.sh`) проверяет именно это: `apiBaseUrl`
совпадает с `PRODUCTION_API_BASE_URL`, `demoLoginEnabled` отсутствует,
`yandexLoginEnabled` совпадает с `PRODUCTION_YANDEX_LOGIN_ENABLED`.

В REG.RU включите HTTPS. Для `index.html` и `runtime-config.js` используйте `Cache-Control: no-cache` или короткий TTL, если панель хостинга позволяет управлять заголовками.

Полный список выкладываемых файлов, включая `news/`, `digest/` и витрину канала `c/` с её
`c/.htaccess`, — таблица `03-reg-ru.ru.md` §6; проверки после деплоя — там же, §7.

### 7.1 Страницы предпродажи и приём заявок

С change `presale-landing-leads-v1` артефакт статики несёт, кроме витрины и кабинета, страницы
`/business/`, `/en/business/`, `/privacy/`, `/en/privacy/`, их `landing.css`/`landing.js`, превью
`og-business.png` и `llms.txt`. Всё это выкладывает тот же `deploy-production` тем же SFTP-списком,
перед `index.html` и `runtime-config.js`; SFTP каталоги `business/`, `privacy/`, `en/business/`,
`en/privacy/` создаёт сам (`-mkdir`). Сборка отказывает, если в `app/static/privacy/index.html` нет
контактного адреса оператора (`ainewsdesk4u@gmail.com`) или осталась прежняя заглушка имени: форма,
собирающая персональные данные, обязана сказать, кто их собирает и как с ним связаться.

Форму заявки открывают кнопки «Оставить заявку» и «Записаться на пилот»: имя и электронная почта
обязательны, фамилия и телефон — по желанию. Каждая принятая заявка уходит письмом на
`LEADS_NOTIFY_EMAIL` (по умолчанию `ainewsdesk4u@gmail.com`) с `Reply-To` заявителя через тот же
SMTP-транспорт, что коды входа (`SMTP_*`, в production обязателен); письмо, которое не ушло, не
теряет заявку — она в кабинете, а в журнале `email_send_failed`. Флага формы в сборке нет: страницы
при каждой загрузке спрашивают сервис (`GET /api/public/landing`), и приём открыт, когда страница
включена в кабинете, а `LEADS_ENABLED` на ВМ не выключен (по умолчанию `true`). `LEADS_ENABLED=false`
— жёсткое выключение оператора: `POST /api/public/leads` отвечает `404`, диалог показывает почтовый
ящик вместо формы. Предусловия включения страницы — `docs/sales/presale-playbook.ru.md` §8 и задачи
T16–T18 change.

**Переключатель страницы.** После выкладки страница `/business/` выключена: её включает
администратор в кабинете, вкладка «Доступ», карточка «Страница «Для бизнеса»», — без деплоя и
перезапуска. Посмотреть выключенную страницу можно по адресу `/business/?preview=1`. Приём заявок
открыт, когда страница включена и `LEADS_ENABLED` на ВМ не выключен; smoke-тест сверяет ответ
приёма с тем, что сервис сообщает о себе в `GET /api/public/landing`, — с тем же ответом, который
читают страницы. Выключение мягкое: HTML остаётся на хостинге, его видят
браузер без JavaScript и робот без JS, а `sitemap.xml` и `llms.txt` по-прежнему называют `/business/`.
Снять страницу совсем — деплой без её файлов или перенаправление `/business/` на главную в панели
ISPmanager; деплой такое перенаправление не затирает.

Накануне выкладки страниц в панели ISPmanager: убедиться, что сертификат покрывает
`www.ainewsdesk.ru`, и включить постоянный редирект `www` → `https://ainewsdesk.ru` (проверка —
`curl -I https://www.ainewsdesk.ru/business/` отвечает `301`): `CORS_ALLOW_ORIGINS` называет только
apex, и отправка формы с `www` упала бы на preflight. Для `runtime-config.js` и `index.html` —
`Cache-Control: no-cache`, если панель это позволяет (03-reg-ru §6).

## 8. Настройка GitHub Environment

Создайте `Settings → Environments → production`.

Рекомендуется:

- разрешить deployment только из `main`;
- добавить required reviewer;
- не разрешать self-review;
- хранить deployment secrets только в environment `production`.

### 8.1 Environment variables

| Variable | Пример |
|---|---|
| `PRODUCTION_API_BASE_URL` | `https://api.ainewsdesk.ru` |
| `PRODUCTION_FRONTEND_URL` | `https://ainewsdesk.ru` |
| `PRODUCTION_YANDEX_LOGIN_ENABLED` | `true` или не задана (`false`) |
| `PRODUCTION_SMOKE_EXPECT_CONTENT` | необязательно; см. [02-github.ru.md](02-github.ru.md) §3 |
| `REG_RU_REMOTE_PATH` | `/var/www/<пользователь>/data/www/ainewsdesk.ru` |
| `REG_RU_SFTP_PORT` | `22` |

### 8.2 Environment secrets

| Secret | Содержимое |
|---|---|
| `YC_HOST` | public IP или SSH hostname VM |
| `YC_USER` | `yc-user` или отдельный deploy user |
| `YC_SSH_PRIVATE_KEY` | private SSH key GitHub Actions → VM |
| `YC_SSH_KEY_PASSPHRASE` | необязательно; см. [02-github.ru.md](02-github.ru.md) §4 |
| `YC_SSH_KNOWN_HOSTS` | проверенная host-key строка VM |
| `REG_RU_HOST` | SFTP host |
| `REG_RU_USER` | SFTP user |
| `REG_RU_PASSWORD` | SFTP password |
| `REG_RU_SSH_KNOWN_HOSTS` | проверенная host-key строка REG.RU |

Получите host key:

```bash
ssh-keyscan -H <yc-host>
ssh-keyscan -H -p 22 <reg-ru-host>
```

Сверьте fingerprint через доверенный канал/панель провайдера до добавления в GitHub. `ssh-keyscan` сам по себе не подтверждает подлинность сервера.

Workflow использует временный `GITHUB_TOKEN` с `packages: read` для `docker login` на VM. Для private GHCR package откройте package settings и разрешите Actions этого репозитория читать package. Отдельный постоянный PAT не требуется.

## 9. Первый deployment

### 9.1 Подготовьте VM к первому workflow

До первого автоматического запуска на VM должны существовать:

```text
/opt/signal-desk/.env
/opt/signal-desk/.deploy.env
/opt/signal-desk/data/       # mount persistent disk
```

GitHub Actions сам копирует:

```text
compose.production.yml
deploy/Caddyfile
deploy/deploy-backend.sh
deploy/rollback-backend.sh
deploy/smoke-test.sh
```

### 9.2 Запустите pipeline

1. Создайте pull request.
2. Дождитесь успешных jobs `test` и `docker-image`.
3. Merge в `main`.
4. Workflow `ci`:
   - выполняет pytest;
   - собирает frontend;
   - собирает и запускает контейнер;
   - проверяет `/healthz`;
   - публикует GHCR image с тегом commit SHA.
5. После успешного CI автоматически запускается `deploy-production`.
6. Одобрите GitHub Environment deployment, если настроен required reviewer.
7. Workflow:
   - копирует deployment files на VM;
   - выполняет GHCR login;
   - делает SQLite backup текущей версии;
   - **проверяет конфигурацию сервера новым образом** (`python -m app.preflight`)
     до замены работающего контейнера; при отказе deployment прекращается, и
     предыдущий релиз продолжает работать;
   - запускает новый immutable image (только сервис `api`, без ожидания caddy);
   - проверяет локальный `/healthz`, затем `/readyz`;
   - при ошибке печатает последние 200 строк лога контейнера и автоматически
     возвращает предыдущий image;
   - генерирует frontend;
   - загружает frontend на REG.RU по SFTP;
   - проверяет публичные backend/frontend URL.

Ручной повторный запуск доступен через `deploy-production → Run workflow`. Для отката на уже собранный commit SHA заполните `image_sha`.

## 10. Проверка после deployment

Автоматический smoke:

```bash
sh deploy/smoke-test.sh \
  https://api.ainewsdesk.ru \
  https://ainewsdesk.ru
```

Если Yandex ID включён на проде, задайте ту же переменную, что и CI:

```bash
YANDEX_LOGIN_ENABLED=true sh deploy/smoke-test.sh \
  https://api.ainewsdesk.ru \
  https://ainewsdesk.ru
```

Smoke, среди прочего, читает `https://ainewsdesk.ru/runtime-config.js` и
проверяет `apiBaseUrl`, отсутствие `demoLoginEnabled` и значение
`yandexLoginEnabled`. Без `YANDEX_LOGIN_ENABLED=true` проверка ожидает
`"yandexLoginEnabled": false`.

Проверьте вручную:

1. `GET /healthz` → `{"status":"ok"}`.
2. `GET /api/auth/session` без cookie → guest.
3. Frontend загружается без mixed content/CORS ошибок.
4. Demo login отсутствует.
5. Moderator login устанавливает Secure HttpOnly cookie.
6. `GET /api/moderation/pending` без auth → 401.
6.1. `POST /api/auth/login` **без** `Origin` и `Sec-Fetch-Site` → 403
    (`origin is not allowed`): так выглядит межсайтовая отправка формы, и прод
    обязан отклонить её до того, как session-cookie что-то значит.
6.2. `POST /api/auth/login` с `Origin: https://ainewsdesk.ru` и неверным
    паролем → 401. Кабинет отдаётся со статического хоста, поэтому вход — это
    кросс-доменный запрос, проходящий только потому, что этот origin указан в
    `CORS_ALLOW_ORIGINS`. Ответ 403 здесь означает ровно одно: список origin на
    сервере потерял адрес кабинета, и вся редакция не сможет войти.
7. Ingest → approve → publish проходит с реальными providers.
8. Публикация видна на REG.RU frontend.
9. После `docker compose restart api` данные остаются.
10. На VM работает только одна реплика `api`.
11. `https://ainewsdesk.ru/robots.txt` и
    `https://ainewsdesk.ru/sitemap.xml` возвращают `200 OK`.
12. `https://ainewsdesk.ru/icon-192.png` и `https://ainewsdesk.ru/favicon.ico`
    возвращают `200 OK`; главная содержит `rel="icon"` на PNG 192×192.
13. `https://api.ainewsdesk.ru/robots.txt` запрещает обход API, кроме `/feeds/`,
    `/news/`, `/digest/` и `/api/images/` (скачивание обложки Telegram/MAX). Ответы
    API содержат `X-Robots-Tag: noindex, nofollow`, кроме ленты (`all`) и страниц
    публикаций `/news/`, `/digest/` — у них не больше одного `X-Robots-Tag`, и его
    решает сама страница (`07-surfaces.ru.md`, «Техническая страница»).
    `HEAD /api/images/<id>` — `200` или `404`, не `405`.

14. `GET /readyz` отвечает `{"status":"ok","jobs":{...},"registers":{...},"discovery":{...}}`: у
    каждого из четырёх фоновых заданий (`surface_dispatch`, `price_check`, `editorial_tick`,
    `discovery`) есть `last_finished_at` не старше пары интервалов планировщика и `last_error: null`;
    у `discovery` метки `last_started_at`, `last_finished_at` и `last_duration_s` — последний ход и его
    длительность, пороги — §10.0. `registers` — синхронизация реестров политики (`on`/`off`) и `ok`
    или `stale` у каждого обязательного реестра. В `discovery` — только числа и коды, из памяти
    процесса (I-D12):
    - `search.breakers` — состояние предохранителей Search API (`closed`, `open`, `half_open`),
      `search.open_s` — сколько секунд каждый не закрывается (с первого срабатывания, сквозь
      повторные), `search.hour` — запросы за час, `search.canary` — канарейка `period`;
    - `extraction` — потоки извлечения: всего, заняты, брошенные сейчас и с начала процесса;
    - `runs` — прогоны: `active` (идут) и `day` — сколько закончились `ready`, `partial` и `failed`
      за сутки; `counted_at` — когда задание `discovery` их сосчитало (раз в минуту, если база
      свободна; до первого счёта — `null`).

    Владельца, темы, брифа, запроса и адреса там нет. Поиск имени для загрузчика v2 ждёт не дольше
    двух секунд и не дольше остатка его дедлайна; `resolv.conf` контейнера не меняется, публикации MAX
    идут как раньше.
15. Если релиз меняет схему — сверка счётчиков (§11.2). Дальше — ежедневная проверка первую
    неделю (§10.2).
16. Витрина канала (`channel-showcase-v1`): `/api/public/showcases/<токен>` с выдуманным
    токеном — `404 {"detail":"showcase not found"}` с `X-Robots-Tag: noindex` (это же проверяет
    smoke-тест); страница `/c/` — `03-reg-ru.ru.md` §7, пп. 10–11. Витрину канала пилота
    администратор открывает из диалога «Витрина канала» через выбор владельца; в DevTools →
    **Network** в запросах `mc.yandex.ru` нет токена — ни в `page-url`, ни где-либо ещё, в том
    числе после исправления имени в адресе (откройте ссылку с неверным именем), после шага на
    другую неделю и после «Поделиться» (`channel-showcase-weeks-v1`, design D5) — проверка P-8.
    Нашёлся — счётчик снимается с `/c/` (design D8 change `channel-showcase-v1`).

### 10.0 Внешняя проба и что делать по её тревоге

`HEALTHCHECK` контейнера и `health_uri` Caddy — ярлык «процесс жив» для `depends_on`,
не автолечение: перезапуск посреди генерации — оплаченный вызов модели в мусор. Слепоту
«пост не вышел — узнал читатель» закрывает внешняя проба (любой uptime-сервис или
Yandex Monitoring), без правок кода:

- `GET https://api.ainewsdesk.ru/readyz` раз в 5 минут; тревога — нет ответа 15 минут
  подряд, либо `jobs.editorial_tick.last_finished_at` старше 45 минут;
- `GET /api/public/posts/latest` раз в час; тревога — `item.post_date` старше двух дней
  (ловит и мёртвый планировщик, и переставшего модерировать человека).

По тревоге: «зависло» (`last_started_at` есть, `last_finished_at` старше него более чем на
30 минут) — `docker compose logs --tail=200 api`, чаще всего это провайдер, который не
отвечает; «мертво» (`last_finished_at` старше `3 × SCHEDULER_INTERVAL_SECONDS + 30 мин`) —
`docker compose up -d --force-recreate api` руками. Это сознательный выбор для одной реплики.

**Задание `discovery` — пороги длинного хода.** Ход идёт с бюджетом 20 секунд, следующий
начинается через `SCHEDULER_INTERVAL_SECONDS` от начала предыдущего, а пока страницы прогона ждут
до среза — сразу. После бюджета новый платный шаг или чтение реестра не начинаются, но начатое
доходит до своего предела: вызов модели — 40 секунд на весь вызов (у плана — две попытки),
загрузка страницы — 10 секунд, чтение реестра — 30 секунд, плюс раз в час ретенция файла поиска.
Отсюда пороги для пробы `/readyz`:

| Метка `jobs.discovery` | Норма | Тревога | Что делать |
|---|---|---|---|
| `last_duration_s` | до 30 с, изредка до 100 с | больше 120 с в двух пробах подряд | `docker compose … logs --tail=300 api`, строки `discovery`: какой шаг занял ход (`the … step failed`, `policy register`, `discovery run`); срезы других владельцев ждут его — риск R15 |
| `last_started_at` новее `last_finished_at` | меньше 2 мин | больше 10 мин — «зависло» | лог `api`; чаще всего провайдер держит соединение. Перезапуск — как выше, вне окна `G − 75 … G` (§13): прогон после перезапуска берёт аренду через 5 минут и ничего не оплачивает дважды |
| `last_finished_at` | не старше 2 мин | старше 15 мин — «мертво» | `docker compose up -d --force-recreate api` вне окна `G − 75 … G` |
| `last_error` | `null` | `DiscoveryTurnError` или другой класс | лог `api`: строка `discovery: the <шаг> step failed` с трассировкой — один раз, пока сбой повторяется |

Задание работает и с выключенным поиском (реестры, ретенция, опрос оплаченного), поэтому пороги
действуют всегда. Что задание видит в поиске — `discovery` в `/readyz` (§10, п. 14) и раздел
`discovery` ежедневной проверки (§10.2).

Проверка VM:

```bash
cd /opt/signal-desk
docker compose --env-file .release.env -f compose.production.yml ps
docker compose --env-file .release.env -f compose.production.yml logs --tail=200 api
docker compose --env-file .release.env -f compose.production.yml logs --tail=100 caddy
cat .current-image
findmnt /opt/signal-desk/data
```

### 10.1 Регистрация в Яндекс Вебмастере

После первого успешного deployment добавьте `https://ainewsdesk.ru` в
[Яндекс Вебмастер](https://webmaster.yandex.ru/), подтвердите права, добавьте
`https://ainewsdesk.ru/sitemap.xml` и отправьте главную страницу на переобход.
В диагностике сайта проверьте фавиконку: в выдаче она появится после того, как
робот скачает `icon-192.png` / `favicon.ico` (обычно до двух недель; после
переобхода Яндекс обещает около трёх дней). Google Search не берёт SVG —
для сниппета нужен PNG ≥ 48×48, который главная отдаёт первым `rel="icon"`
как `/icon-192.png` (192×192).
Если доступен `www.ainewsdesk.ru`, настройте постоянный редирект на канонический
домен без `www`.

Автоматизация размещает технические файлы, но не может подтвердить права на сайт
в аккаунте Яндекса. Sitemap Stage 1 содержит только главную страницу, потому что
архив пока является клиентским SPA без отдельных серверных HTML-страниц публикаций.

### 10.2 Проверки в эксплуатации

Первую неделю после релиза — ежедневно, дальше — раз в неделю:

```bash
cd /opt/signal-desk
sudo python3 deploy/ops_check.py --logs
```

Скрипт — `deploy/ops_check.py`; на ВМ его кладёт workflow вместе с остальными файлами `deploy/`,
он из стандартной библиотеки, без venv и контейнера. `sudo` — потому что база и бэкапы принадлежат
пользователю контейнера (`10001`), а `docker compose logs` требует root. Каждая строка — одна
находка с меткой `OK`, `ATTENTION` или `INFO`, последняя — `summary`. Код выхода: `0` — внимания не
требует ничего, `1` — есть хотя бы одна `ATTENTION`, `2` — неверна сама команда (нет базы, пустой
файл, неизвестный `--timezone`).

Параметры по необходимости: `--since-hours 72` — окно журнала и логов после выходных (по умолчанию
24); `--api-url https://api.ainewsdesk.ru` — если адрес не удаётся собрать из `API_DOMAIN` в
`.deploy.env` (§5.5; файл читается как текст и никогда не исполняется); `--timezone` — если `.env`
задаёт сервису `TIMEZONE`, отличный от `Europe/Moscow`.

| Раздел | `ATTENTION` означает | Первое действие |
|---|---|---|
| `readyz` | API не отвечает, `status` не `ok`, у фонового задания `last_error`, или заданий нет вовсе (планировщик не запущен) | §10.0: «зависло» или «мертво»; `docker compose --env-file .release.env -f compose.production.yml logs --tail=200 api` |
| `publication` | Последний пост старше предыдущего буднего дня: публикации идут с понедельника по пятницу, в понедельник достаточно пятничного | Кабинет: черновик дня ждёт модерации, отклонён или не создан? Задание `editorial_tick` в `readyz`; §10.0 |
| `channels` | Публикация в канал в состоянии `failed`, или `claimed` дольше 30 минут | Строка называет канал, материал и ошибку; разбор — [07-surfaces.ru.md](07-surfaces.ru.md) §8 (для «отправка прервана» — сначала посмотреть канал глазами). `claimed` дольше 30 минут — диспетчер встал: задание `surface_dispatch` в `readyz`. Строка повторяется, пока публикацию не повторят |
| `security` | `email_send_failed` — письмо не ушло (код входа, приглашение, ссылка сброса); `login_failed` или `account_registered/denied` больше 50 за окно | Письма — настройки SMTP в `.env` (§13) и журнал вкладки «Доступ»; волна отказов — адреса в том же журнале и `TRUSTED_PROXY_IPS` («Доступ, аудит и восстановление») |
| `backups` | Ночного бэкапа нет, или он старше 26 часов | `systemctl list-timers signal-desk-backup.timer`, `journalctl -u signal-desk-backup.service`; §11 |
| `disk` | На диске базы свободно меньше 20 % или меньше 2 ГиБ, либо место не удалось измерить | Замер и прогноз заполнения — §11.3; там же — что освободить сразу |
| `integrity` | `PRAGMA quick_check` не `ok` | Ничего не писать в базу руками; порядок восстановления — §11 |
| `logs` | В логах `api` за окно есть `Traceback`, `ERROR` или ответы `500`, либо `docker compose logs` не отработал | Строка содержит команду, которая показывает сами строки лога; §14 |
| `discovery` | Операция отложенного поиска открыта дольше часа (выдачу провайдер хранит 12 часов); предохранитель Search API не закрывается дольше 30 минут; поток извлечения брошен на дедлайне и ещё работает; строка леджера прогона оплачена не плательщиком прогона или строка v2 без цены (I-D8); поиск и ранжирование прогона дороже 10 ₽ или выпуск дороже 25 ₽ (Р-Д1) — по прогонам и выпускам с датой поста в окне `--since-hours`; тема, которую вернули гейты её плана («три снятых подряд»), ждёт администратора дольше суток; в файле поиска есть текст старше 7 суток (Р-Д7) или файл не читается | Операции и предохранитель — лог `api`, строки `search:` и `discovery run`; брошенные потоки — `discovery extract`; плательщик — строки прогона во вкладке «Расходы» и §13.1, «Сверка на следующий день»; строка без цены — ставка пары во вкладке «Расходы»; дорогой выпуск — состав по SQL O2 (`docs/discovery/11-cost-and-ops.md`, приложение Б); тема — очередь «Тематики» администратора; текст или нечитаемый файл — §11.4 |

Строки `INFO` — контекст, действий не требуют: публикации в каналы по состояниям, двадцать самых
частых пар «событие/исход» журнала безопасности за окно, счётчики `password_reset_requested` и
`password_reset_completed`, число заявок, последний пост, самый свежий pre-deploy бэкап, размер базы
и её `-wal`, размер файла поиска и его `-wal` (вне бэкапов, §11.4), число копий в `data/backups` по
меткам и их объём, файлы, которых ретенция не удаляет (раздел `disk`); прогоны v2 из `/readyz` — идут
и закончились за сутки по состояниям, и цены, посчитанные только в рублях, если курс доллара не задан
(раздел `discovery`). Предохранитель, брошенные потоки и прогоны скрипт читает из `/readyz`, остальное
`discovery` — из базы и файла поиска, только чтением. Счётчики
сброса пишут только маршруты сброса, а с выключенным `PASSWORD_RESET_ENABLED` они отвечают `404` и
не пишут ничего (§13); сам флаг — в ответе `GET /api/auth/session`. Среди пар «событие/исход»
`password_reset_requested/success` — ссылка поставлена в отправку годной учётной записи,
`/denied` — запрос по логину администратора (`admin_excluded`) или записи, которой ссылка не
положена (не активна, почта не подтверждена), `/failure` — неизвестный логин или почта.

Чего скрипт не делает никогда: не пишет в базу (открывает её `mode=ro`), не исполняет
`.deploy.env`, не перезапускает контейнеры, не шлёт писем и ничего не публикует. Единственный
процесс, который он запускает, — `docker compose logs`, и только с `--logs`; если docker на машине
нет, строка `logs` — `INFO … skipped`.

### 10.3 Отказ издателя (страница `/bot`)

Страница робота `/bot` обещает владельцу сайта: напишите — исключим сайт и удалим сохранённые тексты
его страниц. Письма приходят на ainewsdesk4u@gmail.com. Отказ действует для всех кабинетов сразу:
сайт уходит из поиска по темам (каталоги, прогоны, файл поиска) и из прежнего сбора дня — его ленту
не запрашивают, а его статьи из других лент и из GNews не попадают в черновики. Кнопки в кабинете нет:
отказ вносит администратор вызовом маршрута.

1. **Проверить отправителя.** Отказ исключает сайт у всех модераторов, поэтому письмо «от имени»
   чужого сайта не исполняется. Достаточно одного:
   - адрес отправителя — на домене сайта или его родительском домене (`editor@example.ru` для
     `example.ru` и `news.example.ru`);
   - подтверждение с самого сайта: попросите выложить файл `https://<сайт>/ainewsdesk-<код>.txt` с
     кодом из вашего ответа и откройте его в браузере;
   - запрет для `AINewsDeskBot` в `robots.txt` сайта (раздел «Как запретить» страницы `/bot`).

   Письмо с бесплатного ящика без подтверждения — ответить, как подтвердить; отказ не вносить.
2. **Внести отказ.** Войти в кабинет администратором, открыть консоль разработчика браузера (F12 →
   Console) на странице кабинета и выполнить — адрес домена без `https://`, раздел — с путём:

   ```js
   await apiFetch("/api/admin/discovery/publisher-refusals", {
     method: "POST",
     body: JSON.stringify({ address: "example.ru", note: "письмо от 14.10, editor@example.ru" }),
   })
   ```

   Маршрут принимает только именную сессию администратора с `Origin` кабинета — ops-токен и `curl`
   с сервера не подходят. Ответ: `address` и `kind` (`domain` — сайт с поддоменами, `url_prefix` —
   раздел), `already` (`true` — отказ уже был), `dropped` — сколько текстов, кандидатов и лент
   удалено из файла поиска, `sources_refused` — сколько источников вышло из каталогов. С
   `"dry_run": true` в теле маршрут только считает, что ушло бы, и ничего не меняет — ни реестра, ни
   файла поиска, ни журнала. Без `note` — `422 comment_required`; публичный суффикс (`msk.ru`, `co.uk`) и
   платформа целиком (`blogspot.com`) — `422 catalog_address_invalid`: вносится сайт одного издателя,
   поддомен или раздел платформы.
3. **Проверить после.**
   - «Доступ» → «Журнал входов», «Все учётные записи»: событие «Отказ издателя: сайт исключён,
     тексты удалены» (`publisher_refused`) с вашей учётной записью.
   - Если лента сайта стоит в «Источниках дня» модератора или в `RSS_URLS` — её больше не
     запрашивают; уберите её из списка при следующей правке (карточка «Источники дня», §13).
   - В журнале контейнера следующего дня, если что-то из сайта пришло из других лент или GNews:
     `v1 day: N item(s) of the manual register's sites left out`.
4. **Ответить издателю** — что сайт исключён и тексты удалены. Уже опубликованные посты со ссылкой на
   его материалы остаются; срока ответа страница не обещает.

Снять отказ можно пока только правкой строки ручного реестра в базе (`policy_denylist`,
`register = 'manual'`, `status = 'removed'`) — с бэкапом до правки (§11); маршрута для этого нет.

## 11. Backup и восстановление SQLite

Бэкап делает `deploy/backup-backend.sh` внутри работающего контейнера: `VACUUM INTO` (компактная
копия без свободных страниц — после миграции обложек треть файла была freelist, и каждая из 14 копий
несла её), затем `quick_check` копии. Перед каждым backend deploy его вызывает `deploy-backend.sh`;
ночью — таймер systemd (ниже). Файлы:

```text
/opt/signal-desk/data/backups/service-YYYYmmddTHHMMSSZ-<pre-deploy|nightly>.sqlite3
```

Ретенция — по возрасту: копии моложе `BACKUP_RETENTION_DAYS` (30) хранятся, самые свежие
`BACKUP_KEEP_MIN` (3) хранятся всегда. Ночной таймер на ВМ (один раз, от root):

```bash
sudo tee /etc/systemd/system/signal-desk-backup.service >/dev/null <<'UNIT'
[Unit]
Description=AI News Desk nightly SQLite backup
[Service]
Type=oneshot
Environment=APP_DIR=/opt/signal-desk
ExecStart=/bin/sh /opt/signal-desk/deploy/backup-backend.sh nightly
UNIT
sudo tee /etc/systemd/system/signal-desk-backup.timer >/dev/null <<'UNIT'
[Unit]
Description=Run the AI News Desk backup nightly, outside PUBLISH_TIME
[Timer]
OnCalendar=*-*-* 21:30:00
Persistent=true
[Install]
WantedBy=timers.target
UNIT
sudo systemctl daemon-reload && sudo systemctl enable --now signal-desk-backup.timer
systemctl list-timers signal-desk-backup.timer
```

Время 21:30 по часам ВМ (UTC → 00:30 МСК) — вне `PUBLISH_TIME`, окна подготовки черновика и, при
публикации не раньше 04:40 МСК, окна прогонов поиска v2 `S…G` (Р-Д45: `VACUUM INTO` базы в 356+ МиБ на
доле 0,4 vCPU в 05:30 МСК пришёлся бы на отправку и срез прогонов). При более ранней публикации
(03:45–04:30 МСК) отправка `S` выпадает на 00:05–00:30 МСК, и бэкап идёт внутри `S…G`; начало прогонов в
00:05 и чтение лент ночью идут у всех владельцев. Это спор за процессор, а не за данные. Таймер, установленный раньше на 02:30, переставляется тем же блоком: два
`tee` перезаписывают юниты, затем `sudo systemctl daemon-reload && sudo systemctl restart
signal-desk-backup.timer` и `systemctl list-timers signal-desk-backup.timer` — следующий запуск в 21:30.
Бэкапы лежат на том же диске, что и база: этого достаточно против ошибки оператора, но не против
потери диска. Настройте также:

- ежедневный Yandex Cloud **Cloud Backup** на ВМ (предпочтительно, если уже
  включён при создании) **или** расписание снимков диска `signal-desk-data`
  (см. [01-yandex-cloud.ru.md](01-yandex-cloud.ru.md), раздел 6); достаточно
  одного облачного механизма, без двойной оплаты за тот же уровень;
- копирование backup во внешнее объектное хранилище;
- периодический тест восстановления.

Ручной backup:

```bash
cd /opt/signal-desk
docker compose --env-file .release.env -f compose.production.yml exec -T api python -c \
"import sqlite3; source=sqlite3.connect('/app/data/service.sqlite3'); target=sqlite3.connect('/app/data/backups/manual.sqlite3'); source.backup(target); target.close(); source.close()"
```

Восстановление — только скриптом, а не ручным `cp`: он проверяет целостность копии тем же
sqlite, что и сервис, останавливает `api`, удаляет остаточные `-wal`/`-shm` (иначе SQLite
накатит их поверх восстановленного файла), выставляет владельца `10001` (пользователь контейнера)
и после старта ждёт `/readyz`:

```bash
cd /opt/signal-desk
sh deploy/restore-backend.sh data/backups/<backup>.sqlite3          # только проверка
sh deploy/restore-backend.sh data/backups/<backup>.sqlite3 --yes    # восстановление
```

Скрипт лежит в репозитории (`deploy/restore-backend.sh`); на ВМ его кладёт workflow вместе
с остальными файлами `deploy/`. Учётные данные поверхностей в БД зашифрованы
`SURFACE_SECRET_KEY` из `/opt/signal-desk/.env` — восстановленная база без того же `.env`
показывает поверхности, которые никто не может прочитать. Держите копию `.env` вне ВМ.

После восстановления выполните smoke-check. Не восстанавливайте БД автоматически при обычном rollback кода: публикации, созданные после прошлого deployment, являются данными пользователя и не должны исчезать.

### 11.1 Учение по восстановлению

Протокол уровня A — на той же ВМ, в отдельном каталоге и compose-проекте, без Caddy и портов, с
выключенным планировщиком и `local`-провайдерами, без риска для прода — записан в
`docs/review/findings/stage1.1/11-sre.md`, Приложение A (≈ 40 минут). Результат каждого учения
записывается сюда.

**Учение уровня A — проведено, зафиксировано 2026-09-22 (владелец).** Из pre-deploy бэкапа и копии
`.env` на той же ВМ поднимается работающий сервис; прод не останавливался и не изменялся. Бэкап
признан проверенным для сценария «сервис поднимается из копии»: файл читается тем же sqlite, что и
прод, и учётные данные поверхностей расшифровываются ключом из `.env`.

**Допущение протокола.** Шаг 6 — сверка счётчиков с эталоном шага 0 — не снималась. Значит, учение
доказало, что сервис поднимается, но **не** что содержимое копии совпадает с продом на момент
бэкапа. Следствия, которые нельзя опускать:

- сверка счётчиков обязательна при любой миграции схемы: снимок «до» на живой базе (`mode=ro`) и
  «после» на миграции — порядок в разделе «Миграция v3» и в `docs/platform/plan-owner-model.md` §6;
- восстановление в инциденте после этого учения по-прежнему требует ручной сверки: сколько
  публикаций, дайджестов и строк леджера потеряно между бэкапом и аварией, из самого учения не
  следует;
- при следующем учении (уровень B, до подключения второго владельца) шаг 6 выполняется первым.

**Не зафиксировано** и подлежит записи при следующем учении: дата и время проведения, имя файла
бэкапа, его размер, RTO (время до `/readyz`), команды, которые пришлось придумывать на ходу.

**Учение уровня B «файла поиска нет»** (Discovery v2) — до `live` пилота, шаг 4.6
`docs/discovery/stage2/plan.md`. На проде, в будний день после поста в MAX и вне окна `G − 75 … G`
владельцев v2: файл поиска переместить блоком «Порча файла» §11.4 и запустить `api`. Ждём: `/readyz`
`ok`; файл создан пустым (`DISCOVERY_ENABLED=true`); в журнале контейнера строк `cannot be opened` нет;
прогоны, чей пул пропал, читаются как «пула нет» — день и перегенерация идут по запасному пути
владельца; оплаченные операции досматриваются. Записать сюда: дату и время, RTO до `/readyz`, что
сделал запасной путь у каждого владельца в v2. Перемещённую копию удалить не позже чем через 7 суток
(Р-Д7).

### 11.2 Миграция схемы: порядок и проверка

Схема меняется миграциями `app/migrations.py`: номер в `PRAGMA user_version`, шаг выполняется один
раз при старте контейнера, внутри `init_schema` под `db.lock`. Оператору не нужно запускать ничего
вручную — нужно **снять счётчики до и после** и убедиться, что не потеряно ничего. Это тот самый
шаг 6, который не был снят на учении (§11.1).

Счётчики «до» **берутся из pre-deploy бэкапа**, который `deploy-backend.sh` делает сам перед
запуском нового образа: это состояние базы ровно до миграции, снятое самим деплоем. Ничего не нужно
делать заранее, и не нужно угадывать окно между снимком и выкладкой. Сверка — одна команда (вторая
строка блока); первая только печатает бэкапы, из которых выбирают префикс:

```bash
cd /opt/signal-desk
sudo python3 deploy/db_counters.py data/service.sqlite3 --against-backup
sudo python3 deploy/db_counters.py data/service.sqlite3 --against-backup YYYYmmddTHH
```

`YYYYmmddTHH` — место для префикса, его заменяют перед запуском. Вставленный как есть, он
отклоняется кодом `2` раньше, чем прочитан любой файл: реальный штамп в блоке был бы бэкапом
прошлого релиза, который лежит на ВМ месяц (`BACKUP_RETENTION_DAYS`, §11), и сверка со следующим
релизом молча прошла бы против него. Бэкап называется `service-YYYYmmddTHHMMSSZ-pre-deploy.sqlite3`,
штамп в имени — время UTC, и префикс — это начало штампа: восемь цифр даты, дальше по желанию `T`
и от двух до шести цифр времени. Например, для R1 префикс `20260927T20` — «pre-deploy бэкап,
снятый 27 сентября 2026 года между 20:00 и 20:59 UTC». Префикс должен указывать **ровно на один**
бэкап: в тот день деплоев было два (R1 и сразу за ним PR #24), и `20260927` подходит к обоим —
такой префикс отклоняется. Где взять префикс своего деплоя:

- в логе шага `Deploy backend to Yandex Cloud` run-а `deploy-production` есть строка вида
  `backup service-20260927T204912Z-pre-deploy.sqlite3 (356.2 MiB, quick_check ok)` — это имя
  бэкапа этого деплоя, префикс — его цифры;
- или первая строка блока, `--against-backup` без значения: она ничего не сравнивает, а печатает
  пять последних pre-deploy бэкапов с их временем UTC и завершается кодом `2` — выберите бэкап
  проверяемого релиза по времени его деплоя.

Команда печатает, с каким файлом сравнивает (строка `baseline: …`). Сравнения нет — код `2` и
список бэкапов, — если префикс не задан, пуст (переменная shell, которой не присвоили значение)
или под него подходят несколько бэкапов: какой из них снял проверяемый релиз, решает оператор, а
не скрипт, и префикс удлиняют до единственного совпадения (при нескольких совпадениях печатаются
все). Префикс не из цифр штампа (пробелы, угловые скобки, дефисы) отклоняется кодом `2` раньше,
чем прочитан любой файл.

**Повторный деплой меняет «до».** Нужен бэкап того деплоя, который принёс проверяемый релиз.
Каждый следующий деплой — hotfix, «Re-run jobs» (§14, «SFTP deployment завершается ошибкой») —
снимает свой pre-deploy бэкап, уже после миграции, и самый свежий бэкап перестаёт быть «до»:
прежняя команда `ls -1t … | head -1` молча сравнивала с ним и ничего не доказывала. Так было после
R1: сразу за ним вышел PR #24. Поэтому префикс обязателен: без него команда только перечисляет
бэкапы.

**Правило оператора: команду с `<…>` в bash не вставлять.** Для bash `<имя>` — перенаправление
ввода из файла «имя»: команда падает, не запустившись, или запускается с пустой переменной. На
этом дважды срывалась сверка — 2026-09-25 (`restore-backend.sh` с плейсхолдером, журнал таблицы
`leads` ниже) и акт P-6 после R1 (пустая переменная с именем бэкапа, пустой снимок, код `1` без
смысла). Плейсхолдер сначала заменяют значением, потом вставляют команду.

`sudo` нужен потому, что файл базы принадлежит пользователю контейнера (`10001`). Скрипт кладёт на
ВМ тот же workflow, что и остальные файлы `deploy/`, шагом `Prepare backend release files` — раньше,
чем стартует новый образ, поэтому у сверки всегда версия скрипта из проверяемого релиза. Он из
стандартной библиотеки, ему не нужны ни venv, ни контейнер, а базы он открывает только на чтение
(`mode=ro`).

Каждый сдвиг сохраняемого счётчика помечен: `grew` (число или ISO-дата выросли), `lowered`
(уменьшился счётчик, который сервис уменьшает сам: пост или дайджест скрыт или снят, заявка или
канал удалены, публикация отозвана, настройка сброшена, цены пересчитаны, журнал и заявки очищены
по сроку хранения; перечень — `LOWERED_BY_USE` в `deploy/db_counters.py`), `shrank` (уменьшился
счётчик, который в приложении не уменьшает ничто), `introduced` (`None -> 0`: таблицу вводит этот
релиз, в бэкапе её ещё нет, после старта она пуста), `activity` (`moderator_sessions_live` — входы
и выходы двигают его в обе стороны), `changed` (всё прочее: `None -> N`, пропавшая таблица, смена
типа). Изменения, ради которых миграция и делалась (номер версии, число строк без владельца, число
настроек), печатаются отдельно как «changed as expected» и на код выхода не влияют.

| Код | Что значит | Что делать |
|---|---|---|
| `0` | «every preserved counter matches»: ни один сохраняемый счётчик не сдвинулся (кроме `introduced`) | Записать акт |
| `3` | Сдвиги только `grew` и `activity` — работа сервиса между бэкапом и сверкой (журнал безопасности, сессии, вышедший пост). **Это не потеря** | Не восстанавливать. Записать в акт блок «activity since the baseline» и объяснить каждый сдвиг |
| `4` | Блок «LOWERED»: кроме роста есть `lowered`, но ничего `shrank` или `changed` | **Не восстанавливать сразу.** Каждое уменьшение объяснить по журналу окна с момента бэкапа: `moderation_events` (`hide`, `unpublish`), журнал безопасности (`lead_deleted`, `surface_deleted`, `surface_retracted`, `usage_repriced`; сводку за окно печатает `deploy/ops_check.py --since-hours`, §10.2), очистка по сроку хранения (`SECURITY_AUDIT_RETENTION_DAYS`, `LEADS_RETENTION_DAYS`, §13). Объяснено всё — записать в акт вместе с объяснениями; хоть одно уменьшение не объяснено — путь потери, как код `1` |
| `1` | «LOST OR REWRITTEN»: `shrank` (уменьшилось то, что в приложении не уменьшает ничто) или `changed`, либо `integrity_check` не `ok` | Путь потери: **восстанавливать из pre-deploy бэкапа** (§11), не разбираясь на живой базе |
| `2` | Неверна сама команда: нет файла, пустой файл, не SQLite, префикс не из цифр штампа, не задан или подходит к нескольким бэкапам, базовый снимок не JSON этого скрипта | Прочитать сообщение и исправить команду; о данных код `2` ничего не говорит |

Перед восстановлением по коду `1` прочтите метки в блоке «LOST OR REWRITTEN»: `changed` вида
`None -> N` у таблицы, которой в бэкапе ещё нет, — её ввёл этот же релиз или, при сверке со старым
бэкапом, более поздний, — это строки, пришедшие после бэкапа (сверьте их `created_at` со временем
бэкапа), а не потеря; восстановление их сотрёт. Так, сверка с бэкапом старше 2026-09-25
показывает `leads: None -> N`, старше 2026-09-28 — `surface_showcases: None -> N`.

Сверку снимают сразу после деплоя: рост, который код `3` признаёт работой сервиса, может скрыть
потерю того же размера, и чем короче окно, тем меньше в нём законного роста. Окно деплоя — после
`PUBLISH_TIME` рабочего дня, не в субботу и не в воскресенье (в воскресенье тик пишет дайджест).

Запасной путь — когда «до» не pre-deploy бэкап (например, копия репетиции): снимок в JSON и
сверка с ним. `service-YYYYmmddTHHMMSSZ-LABEL.sqlite3` заменяют именем файла «до» (копия репетиции
v4, например, называлась `service-20260923T165929Z-rehearsal-v4.sqlite3`). Первая команда при
отсутствующем или пустом файле — в том числе с именем, вставленным как есть, — завершается кодом
`2` и ничего не пишет в stdout, вторая отклоняет пустой или чужой снимок тем же кодом `2`:

```bash
cd /opt/signal-desk
sudo python3 deploy/db_counters.py data/backups/service-YYYYmmddTHHMMSSZ-LABEL.sqlite3 > /tmp/counters-before.json
sudo python3 deploy/db_counters.py data/service.sqlite3 --compare /tmp/counters-before.json
```

**Миграция v3 «owner dimension»** (этап «Платформа»): добавляет колонки владельца, таблицу
`account_settings` и индексы, присваивает весь существующий материал администратору и копирует его
редакционные настройки в новую таблицу, оставляя оригиналы в `runtime_settings`. Аддитивна:
прежний образ работает на мигрированном файле, поэтому откат — штатный `rollback-backend.sh` без
восстановления базы.

**Миграция v4 «week unique per owner»** (этап «Платформа»): перестраивает `weekly_summaries`, снимая
`UNIQUE(week_key)`, — теперь у недели свой дайджест у каждого владельца, а уникальна пара
`(owner_account_id, week_key)` (индекс `uq_weekly_summaries_owner_week`). Данные не меняются:
строки копируются по явному списку колонок **с сохранением `id`**, потому что обложки
(`post_image_links.owner_id`) и публикации в каналы (`surface_publications.entity_key`) ссылаются на
дайджест по ключу, а счётчик AUTOINCREMENT следует за максимальным `id`. Ожидаемые сдвиги в
`changed as expected`: `user_version: 3 -> 4`, `weekly_summaries_week_autoindex: 1 -> 0`;
`weekly_summaries_max_id` — среди сохраняемых, он сдвинуться не должен.

**Это точка невозврата для отката кодом.** Прежний образ на файле после v4 стартует, но
воскресный дайджест перестаёт писаться: `digest_desk` делает `INSERT … ON CONFLICT(week_key)`, а
такого ограничения больше нет — SQLite отказывает. Поэтому:

- v4 выходит **одним релизом с кодом**, который её использует (писатели дайджеста по владельцу);
- откат — `rollback-backend.sh` **и** `restore-backend.sh <pre-deploy бэкап> --yes` (§12.2, §11);
  данные, записанные между деплоем и откатом, теряются, поэтому окно — тихий час буднего дня;
- перед выкладкой миграция прогоняется на копии прод-базы на стенде, как v3 (акт ниже), и
  счётчики «до» берутся из pre-deploy бэкапа тем же `deploy/db_counters.py`.

> Скрипт счётчиков попадает на ВМ тем же деплоем, который несёт миграцию, — значит, на релизе,
> который его вводит, счётчиков «до» им снять нельзя. Берите файл из дерева коммита (`scp` или
> `git clone` в `/tmp`) и запускайте оттуда; со следующего релиза он уже лежит в
> `/opt/signal-desk/deploy/`.

**Таблица `leads` (change `presale-landing-leads-v1`, предпродажа)** — заявки с публичной страницы
`/business/`. Аддитивна: создаётся `CREATE TABLE IF NOT EXISTS` при старте, шага в `app/migrations.py`
нет, `user_version` остаётся `4`; прежний образ на файле с этой таблицей работает и просто её не
видит, поэтому откат — штатный `rollback-backend.sh` без восстановления базы. Снимок счётчиков
«до/после» снимается как обычно. В релизе, который ввёл таблицу, счётчик `leads` стоял в блоке
`changed as expected` (`leads: None -> 0`, акт ниже); с релиза R1 серии замечаний владельца
(ветка `owner-remarks`) он в сохраняемых (`PRESERVED` в `deploy/db_counters.py`), и его сдвиг
означает потерю заявок, то есть персональных данных.

**Таблица `surface_showcases` (change `channel-showcase-v1`, релиз витрины канала, 2026-09-28)** —
витрины каналов модераторов: имя в адресе, токен, выключатель. Аддитивна, как `leads`: создаётся
`CREATE TABLE IF NOT EXISTS` при старте, шага в `app/migrations.py` нет, `user_version` остаётся `4`.
Тот же релиз ставит ссылку витрины в посты модераторов в MAX и Telegram, поэтому строки появляются
ещё до сверки: владелец открыл витрину в кабинете, первая отправка в канал модератора создала её.
В релизе витрины счётчик стоял среди меняющихся: в сверке `changed as expected` строка
`surface_showcases: None -> N`, где `N` — витрины, созданные к моменту сверки (`0`, если ни одной).
С релиза R2 серии замечаний владельца (OR-5) он в сохраняемых: токены уже в сообщениях MAX, которые
не правятся, и пропавшая строка — это мёртвая ссылка. Строку не удаляет ничто в приложении
(удалённый канал оставляет свою), поэтому уменьшение — `shrank`, путь потери, а витрина, созданная
между бэкапом и сверкой, — `grew`. Откат образом возможен (прежний образ таблицу не видит), но с
момента первой отправки ссылка витрины в отправленных постах после отката показывает «Витрина
недоступна», как и восстановление бэкапа старше отправки (design D11 change).

**Колонки согласия `moderator_accounts` (change `registration-consent-v1`)** — редакция политики и
момент согласия учётной записи: `privacy_consent_version` и `privacy_consent_at`. Аддитивны: их добавляет
`_ensure_column` при старте, шага в `app/migrations.py` нет, `user_version` остаётся `4`. У учётных
записей, созданных раньше, в колонках `NULL`. Таблиц и строк изменение не добавляет, поэтому в сверке
«до/после» нового счётчика нет и сдвигов из-за него быть не должно. Прежний образ на файле с колонками
работает и их не видит, так что откат — штатный `rollback-backend.sh` без восстановления базы. Но
регистрации на прежнем образе снова идут без согласия.

**Посев планов тем модераторам (change `moderator-empty-topic-plan-v1`, релиз R2 серии замечаний
владельца).** Не миграция схемы: шага в `app/migrations.py` нет, `user_version` остаётся `4`. С этого
релиза план модератора без сохранённой записи пуст, поэтому при первом старте нового образа сервис
один раз записывает каждому модератору без плана его нынешние пять тем из `DAILY_TOPICS` /
`TOPIC_KEYWORDS` (`account_settings`, ключ `topic_plan`, автор `system:configuration`) и ставит
отметку `runtime_settings.topic_plan_moderators_seeded` — одной транзакцией. Администратору строка не
пишется. Если план конфигурации не проходит валидатор плана, в журнале контейнера ошибка
`moderators' topic plans not seeded`, строк и отметки нет — исправьте `.env` и перезапустите `api`.

До выкладки — P-4(b) и P-5, обе только читают. **P-4(b)** — кому посев запишет план. Запрос читает
живую базу по её пути (`mode=ro`, сервис при этом работает как обычно) хостовым `python3`, как
`db_counters.py`. Путь написан в команде, а не взят из переменной shell: на пустой переменной
сорвалась первая сверка после R1 (журнал реестра, 2026-09-28), а `mode=ro` несуществующий файл не
создаёт — опечатка в пути даёт `unable to open database file`, а не пустой ответ:

```bash
cd /opt/signal-desk
sudo python3 - data/service.sqlite3 <<'PY'
import sqlite3, sys
conn = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
print("marker:", conn.execute("SELECT value FROM runtime_settings WHERE key = 'topic_plan_moderators_seeded'").fetchall())
print("without a plan (login, status, automation):")
for row in conn.execute("""
    SELECT a.login, a.status,
           (SELECT value FROM account_settings s WHERE s.account_id = a.account_id AND s.key = 'daily_schedule_enabled')
    FROM moderator_accounts a
    WHERE a.role = 'moderator' AND NOT EXISTS (
      SELECT 1 FROM account_settings s WHERE s.account_id = a.account_id AND s.key = 'topic_plan')
    ORDER BY a.login"""):
    print(" ", row)
print("seeded from the configuration (login, updated_at):")
for row in conn.execute("""
    SELECT a.login, s.updated_at
    FROM moderator_accounts a JOIN account_settings s ON s.account_id = a.account_id AND s.key = 'topic_plan'
    WHERE s.updated_by = 'system:configuration'
    ORDER BY a.login"""):
    print(" ", row)
PY
```

До выкладки: `marker: []`; «without a plan» — модераторы, которым посев запишет план, их число —
ожидаемое `K` (`None` в третьей колонке — автовыпуск выключен, умолчание модератора; `'true'` —
включён, и без посева этот модератор остался бы без поста дня); «seeded» пуст.

**P-5** — план конфигурации проходит валидатор плана. Сборку плана из конфигурации (`default_plan`) и
валидатор (`validate_plan_payload`) R2 не меняет, а `.env` у нового образа тот же, поэтому ответ
работающего контейнера — ответ нового образа. Команда ничего не пишет и в сеть не ходит:

```bash
cd /opt/signal-desk
docker compose --env-file .release.env -f compose.production.yml exec -T api python -c "from app.config import get_settings; from app.topic_plan import default_plan, validate_plan_payload; validate_plan_payload(default_plan(get_settings()).as_dict()); print('ok')"
```

`ok` — посев пройдёт. `ValueError` с причиной — посев на старте ничего не запишет, и модераторы из
списка «without a plan» останутся с пустым планом: без тем и без поста дня. Тогда сначала исправить
`DAILY_TOPICS` / `TOPIC_KEYWORDS` в `.env` (§13), повторить P-5 и только потом выкладывать.

После выкладки — акт счётчиков этим разделом (`--against-backup` с префиксом pre-deploy бэкапа
деплоя R2 из лога шага `Deploy backend to Yandex Cloud`). Код `0` или `3` (рост от работы
сервиса); отметка из сохраняемого `runtime_settings` исключена, `surface_showcases` — среди
сохраняемых (выше). В `changed as expected`:

- `topic_plan_moderators_seeded: None -> K`
- `account_settings_topic_plan: N -> N+K`
- `account_settings: M -> M+K`

Затем повтор запроса P-4(b) по живой базе: `marker: [('K',)]`, «without a plan» пуст, в «seeded» —
модераторы из списка «до». Откат — штатный `rollback-backend.sh` без восстановления базы: прежний
образ читает записанный план (он совпадает с его собственным умолчанием) и не знает об отметке.
Модератор, заведённый в окне отката, при повторной выкладке плана не получит — отметка уже стоит, и
он начнёт с пустого плана. Такие учётные записи — в списке «without a plan» того же запроса; с
`'true'` в третьей колонке тик отвечает `no_topics` без трат. Темы набирает сам модератор («Взять
темы из шаблона») либо администратор за него через селектор владельца.

**Схема S1 Discovery v2 (change `topic-policy-v1`, шаг DS-1.1, релиз волны 1 этапа 2)** — шесть
таблиц политики тем и брифа: `topic_briefs` (версии брифов тем), `policy_denylist` и `policy_names`
(домены, префиксы и имена из реестров и ручного списка), `policy_sync_runs` (синхронизации
реестров), `policy_decisions` (журнал решений по темам) и `discovery_queries` (журнал поисковых
запросов и загрузок страниц — доказательство по ст. 13.53 КоАП, поэтому он в основной базе и в
бэкапе). Аддитивна, как `leads`: создаётся `CREATE TABLE IF NOT EXISTS` при старте, шага в
`app/migrations.py` нет, `user_version` остаётся `4`. Выкладка — в будний день после `PUBLISH_TIME`;
акт счётчиков — сразу после деплоя, командой этого раздела с префиксом pre-deploy бэкапа этого
деплоя; флаги волны, в том числе `POLICY_SYNC_ENABLED=true`, включаются только после акта
(`docs/discovery/stage2/plan.md` §4, §6). В релизе ввода все шесть счётчиков — среди меняющихся: в
`changed as expected` строки `<таблица>: None -> N`, где `N` — строки, записанные между стартом и
сверкой. Журнал Q-гейтов GNews пишет с первого дня (режим `log`), поэтому у `discovery_queries`
`N` бывает больше нуля; таблицы реестров до включения синхронизации пусты — `None -> 0`. Код выхода
ни одна из шести не решает. Следующая схема (S2, шаг 2.1a) переводит `topic_briefs` в сохраняемые,
счётчики журналов — в `LOWERED_BY_USE`, а их рост — в сохраняемые по `sqlite_sequence`;
`policy_denylist` и `policy_names` остаются меняющимися навсегда: их перезаписывает синхронизация.

Откат S1 — образом, без восстановления базы: прежний образ этих таблиц не видит, строки остаются и
снова работают после возврата нового образа. Но **откат на образ до волны 1 снимает Q-гейты GNews**:
запросы GNews v1 по темам модераторов снова уходят без проверки политики (риск ст. 13.53 КоАП).
Поэтому перед таким откатом очистите `GNEWS_API_KEY` в `.env` на ВМ (§13) — день собирается из
лент, — а ключ верните вместе с новым образом (`docs/discovery/stage2/plan.md` §4, «Старый код на
новой базе»).

**Схема S2 Discovery v2 (change `discovery-retrieval-v1`, шаг DS-2.1a, релиз волны 2 этапа 2)** —
четыре таблицы каталога и прогонов: `owner_sources` (каталог источников темы и исключённые
сайты), `discovery_runs` (прогоны дня: владелец, плательщик, версии брифа и
политики, состояние), `discovery_operations` (оплаченные отложенные операции поиска: строка пишется
до отправки запроса) и `discovery_quota_days` (дневные счётчики лимитов владельца). Аддитивна, как
S1: `CREATE TABLE IF NOT EXISTS` при старте, шага в `app/migrations.py` нет, `user_version` остаётся
`4`. Кандидаты, тексты, векторы и кэши в основную базу не входят — они в отдельном файле поиска
`data/discovery.sqlite3` (`docs/discovery/adr/ADR-D03-two-databases.md`). Выкладка и акт — как у
S1: будний день после `PUBLISH_TIME`, акт сразу после деплоя
командой этого раздела, флаги волны — только после акта. Релиз волны 2 выходит после релиза волны 1
и его акта (шлюз G-S1): в этом релизе таблицы S1 уже есть в бэкапе «до».

Что ждать в акте релиза схемы S2:

- четыре счётчика S2 — среди меняющихся: в `changed as expected` строки `<таблица>: None -> N`.
  При флагах волны 2 (`DISCOVERY_ENABLED=false`, `docs/discovery/stage2/plan.md` §6) таблицы S2
  никто не пишет, поэтому ожидается `None -> 0`. Код выхода они не решают. Следующая схема (S3a, шаг
  3.8a) переводит `owner_sources` в счётчики, которые сервис уменьшает сам, журналы
  `discovery_runs` и `discovery_operations` — так же, как журналы S1 ниже;
  `discovery_quota_days` остаётся меняющимся навсегда: новые сутки — новые строки, старые уходят;
- `topic_briefs` — впервые среди сохраняемых: версии брифа не удаляются ничем, уменьшение — путь
  потери, новая версия между бэкапом и сверкой — `grew`;
- журналы `policy_sync_runs`, `policy_decisions` и `discovery_queries` — двумя счётчиками. Число
  строк — среди тех, что сервис уменьшает сам (`LOWERED_BY_USE`): задание `discovery` чистит их по
  сроку (синхронизации — через 90 дней, решения и журнал запросов — через 12 месяцев) и пишет в
  журнал контейнера, сколько удалило; уменьшение объясняют этой строкой (код `4`). Рост — счётчики
  `<журнал>_sequence` среди сохраняемых: это наибольший выданный журналу `id`
  (`sqlite_sequence`), очистка его не уменьшает; уменьшается он только у подменённого или
  перестроенного файла — путь потери. Журнал, в котором ещё не было ни одной строки, показывает `0`;
- `policy_denylist` и `policy_names` остаются меняющимися навсегда: их перезаписывает
  синхронизация.

Откат S2 — образом, без восстановления базы: прежний образ таблиц S2 не видит, строки остаются и
снова работают после возврата нового образа. Правила S1 для отката на образ до волны 1 (выше)
действуют и здесь.

**Схема S3a Discovery v2 (шаг DS-3.8a, релиз волны 3 этапа 2)** — сравнение тени вслепую, метрика шлюза
G-S3, хранится постоянно. Две таблицы: `discovery_shadow_comparisons` — строка на день тени владельца
(прогон, сторона «А» или «Б», на которой показан прежний подбор, одна оценка «лучше / так же / хуже», кто
и когда её поставил, цена прогона на момент оценки) и `discovery_shadow_ratings` — источники двух
списков в показанном порядке с разметкой каждого (2, 1 или 0 по `docs/discovery/09-evaluation.md` §2.4).
Заголовок и выдержка источника — не больше 300 знаков, текстов нет. Аддитивна, `user_version`
по-прежнему 4. В релизе ввода оба счётчика среди меняющихся (`None -> 0`, пока тень не включена); со
следующей схемы — среди сохраняемых: ничто их не удаляет. С этого релиза `owner_sources`,
`discovery_runs` и `discovery_operations` — среди сохраняемых и среди тех, что сервис уменьшает сам
(владелец удаляет источник; ретенция снимает прогон и операцию через 90 дней); их
`<таблица>_sequence` — среди сохраняемых. `discovery_quota_days` остаётся меняющимся.

**Схема S3 Discovery v2 (шаг DS-4.1, релиз волны 4 этапа 2)** — отметки модератора на источниках
черновика, собранного из пула поиска: «Не по теме…» с одной из шести причин, «Исключить сайт…» (тема
или вся ниша), «Добавить в каталог». Одна таблица `discovery_feedback`, хранится постоянно — вход
правил отбора (Р-Д24) и метрики приёмки FB-08 шлюза G-S4: владелец, черновик, прогон, выпуск (дата,
рубрика, версия брифа), адрес и сайт источника, вид отметки и причина, кто и когда. «Отменить»
отметку пишет в строку время и автора отмены — строки не удаляются. Текстов источников в таблице
нет; слова модератора к причине «Другое…» — не больше 200 знаков. Аддитивна, `user_version`
по-прежнему 4. Что ждать в акте релиза схемы S3:

- `discovery_feedback` — среди меняющихся: в `changed as expected` строка `discovery_feedback: None ->
  N`; до `live` пилота (шаг 4.6) её никто не пишет, поэтому ожидается `None -> 0`. Код выхода она не
  решает. Среди сохраняемых она станет отдельной правкой счётчиков в релизе после релиза S3
  (`docs/discovery/stage2/plan.md` §4): отметки не удаляются. Пока правки нет — и в актах следующих
  релизов — счётчик остаётся среди меняющихся;
- `discovery_shadow_comparisons` и `discovery_shadow_ratings` — впервые среди сохраняемых (уточнение
  У-20): их не удаляет ничто, поэтому уменьшение — путь потери, а день тени, оценённый между
  бэкапом и сверкой, — `grew`.

Откат S3 — образом, без восстановления базы: прежний образ таблицы не видит и отбор по отметкам не
меняет; строки остаются и снова действуют после возврата нового образа.

**Репетиция миграции v3 — проведена дважды, зафиксировано 2026-09-22 (владелец).** На той же ВМ,
в каталоге `/opt/signal-desk-drill` и compose-проекте `signal-desk-drill`, без Caddy и без портов
на хост, с `SCHEDULER_ENABLED=false` и `local`-провайдерами. Прод не останавливался и не менял образ.

Источник — согласованная копия живой базы `VACUUM INTO`:
`data/backups/service-20260922T194038Z-rehearsal.sqlite3` (355 МБ; скрипт бэкапа оставляет файл
только после `quick_check ok`). Образ учения собран на ВМ из коммита `cab5809` ветки
`owner-schema-v3`, тег `ai-news-web-service:drill-cab5809`. В GHCR этого образа нет: workflow
публикует образ только с `main`.

Оба прогона начинались с этого файла (`integrity_check ok`, `user_version 2`). Контейнер учения
стал `healthy`, `/healthz` и `/readyz` вернули `{"status":"ok"}`. Сверка
`deploy/db_counters.py --compare` оба раза завершилась кодом `0` и строкой
`every preserved counter matches`. Блок `changed as expected` совпал:

- `user_version: 2 -> 3`
- `account_settings: None -> 6`
- `post_drafts_ownerless`, `weekly_summaries_ownerless`, `surface_accounts_ownerless`,
  `generation_usage_ownerless`: `None -> 0`
- `weekly_summaries_unkeyed: None -> 0`

Потерь нет. Живой контейнер в обоих `docker ps` оставался
`ghcr.io/alexanderswift89/tg_bot_ai_news_channel_v2/ai-news-web-service:a2c3959a38bfa7db05264826f6966a3ee9d94e2f`.

Что пришлось сделать иначе, чем описано выше: скрипт счётчиков взят из дерева `cab5809`
(`/tmp/owner-schema-src/deploy/db_counters.py`), потому что на ВМ его ещё нет; каталог учения после
`sudo install` принадлежал root, владельца сменили на `yc-user`; перед вторым прогоном
мигрированный файл убран, а `-wal`/`-shm` удалены, чтобы SQLite не накатил их на свежую копию.

Бэкап `service-20260922T194038Z-rehearsal.sqlite3` не удалять: он — исходное состояние, с которым
сверяется боевая миграция. После репетиции остаётся убрать её контейнер (`docker compose -p
signal-desk-drill … down`) и каталог `/opt/signal-desk-drill`.

**Репетиция миграции v4 — проведена, зафиксировано 2026-09-23 (владелец).** Там же и так же: ВМ,
отдельный каталог и compose-проект учения, без Caddy и без портов на хост. Прод не мигрировал и не
перезапускался.

Источник — согласованная копия живой базы `VACUUM INTO`:
`data/backups/service-20260923T165929Z-rehearsal-v4.sqlite3` (356 МБ). До старта копия была
`integrity_check ok`, `user_version 3`, `weekly_summaries_week_autoindex 1`,
`weekly_summaries_max_id 580`. Образ учения собран на ВМ из коммита
`2a9d4934f02e23f0aafe97a973e56e6759940e46` ветки `owner-generation`, тег
`ai-news-web-service:drill-2a9d493`.

Контейнер учения стал `healthy`, `/healthz` и `/readyz` вернули `{"status":"ok"}`. Сверка
`deploy/db_counters.py --compare` завершилась кодом `0` и строкой
`every preserved counter matches`. Блок `changed as expected`:

- `user_version: 3 -> 4`
- `weekly_summaries_week_autoindex: 1 -> 0`

`weekly_summaries_max_id` — среди сохраняемых счётчиков и остался `580`: перестройка таблицы
скопировала строки с их `id`, поэтому обложки и публикации в каналы по-прежнему разрешаются, а
счётчик AUTOINCREMENT не переехал. Потерь нет.

Живой контейнер в `docker ps` оставался `9a50c1e6472e1c120771a94ca6f7c895e8c27dc3`,
`Up 11 hours (healthy)`; `user_version` живой базы — `3`.

Что пришлось сделать иначе, чем описано выше: каталог учения после `sudo install` принадлежал root,
владельца сменили; исходники приехали на ВМ архивом, а не `git clone`.

Контейнер учения удалён. Оба бэкапа-исходника на месте и не удаляются:
`service-20260922T194038Z-rehearsal.sqlite3` (355 МБ, 22 сентября, исходное состояние для v3) и
`service-20260923T165929Z-rehearsal-v4.sqlite3` (356 МБ, 23 сентября, исходное состояние для v4).

**Таблица `leads` на проде — сверена, зафиксировано 2026-09-25 (владелец).** Change
`presale-landing-leads-v1`, волна R1. Таблицу принёс деплой после слияния PR #19 (`63053a0`,
11:00Z); следующий деплой — после слияния PR #20 (`8e0ad12`, 13:16Z). Прод не восстанавливался:
три вызова `restore-backend.sh` с плейсхолдером `<тот-самый-pre-deploy>` вместо имени файла bash
отклонил ещё до запуска скрипта, живой файл базы не подменялся.

Таблица аддитивная, шага в `app/migrations.py` нет. Доказательный снимок «до» — pre-deploy бэкап
деплоя, который её создал: `data/backups/service-20260925T110706Z-pre-deploy.sqlite3` (таблицы в нём
ещё нет). Бэкап следующего деплоя, `service-20260925T132335Z-pre-deploy.sqlite3`, уже содержит
`leads 0` и переход `None -> 0` доказать не может. Сверка `deploy/db_counters.py --compare` с живой
базой: `integrity_check ok`, `user_version` остался `4`. Блок `changed as expected`:

- `leads: None -> 0`

Код выхода `1`, а не `0`, и строки `every preserved counter matches` не было. Блок
`LOST OR REWRITTEN` — работа сервиса между 11:07Z и сверкой, а не перепись миграцией:

- `security_events: 473 -> 485` — журнал вырос. В бэкапе 13:23:35Z их уже 483 (и `leads 0`); две
  строки новее — `login_failed` в 13:27:42 и `lead_submitted` / `denied` в 13:27:44 — это пробы
  smoke-теста деплоя 13:23Z (отказ входа и honeypot-заявка);
- `moderator_sessions_live: 16 -> 14` — счётчик живых сессий (`revoked_at IS NULL`) двигают входы и
  выходы; в журнале, например, `session_revoked` в 13:19:33;
- `runtime_settings: 8 -> 9` — новая строка `landing_enabled`: переключатель страницы, записан
  2026-09-25T11:15:56 от `admin:sup_admin`.

Черновики, публикации, дайджесты (`weekly_summaries_max_id` 580), леджер, обложки и поверхности
между бэкапом 11:07Z и живой базой не сдвинулись. Потерь нет.

Что вышло иначе, чем описано выше: сверка снята не в окне деплоя, а после следующего деплоя и
против более раннего бэкапа — единственного, где таблицы ещё нет. `security_events`,
`moderator_sessions_live` и `runtime_settings` двигает любая работа сервиса, даже пробы smoke-теста
самого деплоя, поэтому код `1` здесь не означал потерю, а восстановление из бэкапа 11:07Z стёрло бы
всё записанное после него. `deploy/smoke-test.sh` и `/readyz` в этой сверке вручную не снимались.

**Сверка после R1 (P-6) — снята, зафиксировано 2026-09-29 (владелец).** Релиз R1 серии замечаний
владельца: PR #23, деплой #111 от 2026-09-27. Сверка снята 2026-09-29 около 17:53 UTC — на день
раньше назначенной среды (пункт 12 очереди реестра). База не восстанавливалась.

База «до» — `data/backups/service-20260927T204941Z-pre-deploy.sqlite3`, pre-deploy бэкап деплоя
#111, снят 2026-09-27 в 20:49:41 UTC. Команда — вторая строка первого блока этого раздела с
префиксом `20260927T20`; он совпал ровно с этим файлом. Соседний
`service-20260927T212912Z-pre-deploy.sqlite3` — повторный деплой PR #24, уже после R1, в сверку не
входил.

Код выхода `3`: `integrity_check ok`, `user_version 4`, строка скрипта — рост с момента снимка есть
работа сервиса, а не потеря. В `changed as expected` — `surface_showcases: None -> 1`: таблицу
принёс релиз витрины 2026-09-28 (PR #26), к сверке в ней одна строка; к R1 сдвиг не относится.
Блок `activity since the baseline` за окно около 45 часов, с 20:49 UTC 27.09:

| Счётчик | Было | Стало |
|---|---|---|
| `generation_usage` | 846 | 969 |
| `generation_usage_cost_micros` | 1 690 739 398 | 1 907 288 448 |
| `latest_post_date` | 2026-09-26 | 2026-09-29 |
| `latest_publication_at` | 2026-09-26T06:30:09 | 2026-09-29T06:00:28 |
| `moderation_events` | 703 | 725 |
| `moderator_sessions_live` | 15 | 17 |
| `post_drafts` | 250 | 257 |
| `post_image_links` | 438 | 450 |
| `post_images` | 495 | 507 |
| `published_posts` | 40 | 42 |
| `published_posts_public` | 27 | 29 |
| `security_events` | 543 | 596 |
| `surface_content` | 40 | 47 |
| `surface_publications` | 26 | 32 |
| `surface_publications_published` | 16 | 20 |

Не сдвинулись, среди прочего: `leads` 1 (впервые среди сохраняемых — с R1), `moderator_accounts` 3,
`weekly_summaries` 6, `weekly_summaries_max_id` 582, `runtime_settings` 10, `surface_accounts` 3,
`usage_rates` 26. Уменьшений нет — ни `lowered`, ни `shrank`. Потерь не найдено.

**Допущение.** Окно около 45 часов вместо «сразу после деплоя»: рост того же размера мог скрыть
потерю (выше: «Сверку снимают сразу после деплоя»). Сверка принята как отложенный акт P-6, а не как
снимок в минуту деплоя; восстановление не требуется. Акт «после» v4 (пункт 5a очереди реестра) тем
же заходом не снят.

**Сверка после R2 — снята, зафиксировано 2026-09-29 (владелец).** Релиз R2 серии замечаний
владельца (OR-5): PR #27, слит 2026-09-29 (`bd79ac5`). База «до» —
`data/backups/service-20260929T195416Z-pre-deploy.sqlite3`, pre-deploy бэкап этого деплоя (19:54:16
UTC); префикс `20260929` совпал ровно с ним — других деплоев в тот день не было. Сверка снята сразу
после деплоя: новый `api` стартовал около 19:55 UTC.

Код выхода `3`: `integrity_check ok`, `user_version 4`. В `changed as expected` одна строка —
`topic_plan_moderators_seeded: None -> 0`; в `activity since the baseline` — `security_events:
603 -> 605`. Остальные сохраняемые счётчики не сдвинулись, среди них `surface_showcases` 1 — первый
акт, где он среди сохраняемых; `account_settings_topic_plan` 2 и `account_settings` 9 — без
изменений. Потерь нет.

Посев записал `0` планов: P-4(b) до выкладки не нашла модераторов без плана (в базе уже было два
сохранённых плана тем), P-5 — `ok`. Поэтому строки `gave … moderator(s) the configured topics as
their own plan` в журнале контейнера нет: её пишет только посев, записавший хотя бы один план; строки
отказа `moderators' topic plans not seeded` тоже нет. Повтор P-4(b) по живой базе:
`marker: [('0',)]`, списки «without a plan» и «seeded» пусты. Отметка `0` закрывает шаг навсегда:
следующий новый модератор начнёт с пустого плана.

### 11.3 Место на диске данных: замер и прогноз

На диске данных (`/opt/signal-desk/data`, 10 ГБ — §5.1) лежат база и все её копии: ночные за 30
дней и по одной на каждый деплой за те же 30 дней (ретенция — §11). Поэтому мегабайт базы занимает
на диске столько мегабайт, сколько копий держит ретенция, плюс один. Растёт база обложками: они
хранятся в ней самой (`post_images`) и при перегенерации не удаляются — это история обложек
материала (`post_image_links`, `app/db.py`).

Свободное место, размер базы и копий показывает раздел `disk` ежедневной проверки (§10.2). Замер
ниже добавляет обложки и даёт всё для прогноза. Он только читает (база открывается `mode=ro`) и
ничего не удаляет:

```bash
cd /opt/signal-desk
df -h data                                   # Mounted on — /opt/signal-desk/data
sudo du -sh data/service.sqlite3 data/backups
sudo ls data/backups | grep -c -- -pre-deploy
sudo ls data/backups | grep -c -- -nightly
sudo ls -l --time-style=long-iso data data/backups
sudo python3 - data/service.sqlite3 <<'PY'
import sqlite3, sys
db = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
for title, where in (("covers", ""), ("covers, 30 days", " WHERE created_at >= date('now', '-30 days')")):
    count, size = db.execute("SELECT COUNT(*), COALESCE(SUM(LENGTH(bytes)), 0) FROM post_images" + where).fetchone()
    print(f"{title}: {count}, {size / 2**20:.1f} MiB, {size / 2**20 / max(count, 1):.2f} MiB each")
PY
```

**Прогноз.** Все величины — в МиБ:

- `A` — `Avail` из `df`: сколько ещё может записать сервис. Это меньше, чем `Size − Used`: ext4
  держит 5 % диска за root, а база и копии пишутся от пользователя контейнера `10001`;
- `S` — база (`du` по `service.sqlite3`; `-wal` — в списке `ls`);
- `B` — копии (`du` по `data/backups`);
- `n` — сколько копий держит ретенция: 30 ночных плюс копии перед деплоем — первое число `grep`, их
  столько, сколько было деплоев за 30 дней. Пока ночной таймер не установлен (второе число — 0),
  ночных всё равно брать 30: по §11 таймер должен стоять;
- `g` — рост базы за месяц: МиБ строки `covers, 30 days`. Текст, журналы и леджер v1 добавляют
  единицы МиБ в месяц;
- `g_v2` — рост базы от Discovery v2: ≈ 1,5 МиБ на владельца в месяц × `v`, где `v` — владельцы, чей
  режим не `off` (тень тоже пишет). Из чего: строка прогона ≈ 1,3 КБ, строка журнала запросов и
  загрузок `discovery_queries` ≈ 0,74 КБ (запросы плана, `site:` и каждая загруженная страница —
  до 120 в день), операция поиска ≈ 0,26 КБ, строка леджера ≈ 0,3 КБ — замер красной команды G-S2
  (роль 9). Журнал хранится 12 месяцев, прогоны и операции — 90 дней: первый год рост не
  уравновешивается очисткой;
- `F` — файл поиска с его `-wal` (`ls -l data/discovery.sqlite3*`, раздел `disk` ежедневной проверки).
  Он вне копий: на диске один раз, его держит ретенция (кандидаты 14 дней, тексты не дольше 7 суток,
  §11.4). Оценка — ≈ 16–20 МиБ на владельца v2 (`docs/discovery/11-cost-and-ops.md` O4.7); `ΔF` —
  на сколько он ещё вырастет, когда в v2 придут новые владельцы.

Диск полон, когда база дорастёт до `S_max = (A + S + B − ΔF) / (n + 2)`: `n` копий, сама база и
ещё одна копия — `backup-backend.sh` пишет новую раньше, чем удаляет старые; файл поиска уже сидит в
`A`, а его рост `ΔF` отнимается один раз. Запас — `(S_max − S) / (g + g_v2)` месяцев: каждый МиБ роста
базы стоит на диске `n + 2` МиБ, то есть владелец v2 при 55 копиях — ≈ 85 МиБ диска в месяц. Если
`S ≥ S_max`, ретенция не помещается на диск и без роста базы: пока ночных копий меньше 30, каждая
ночь добавляет копию, и место кончится примерно через `A / S` ночей. Пример с условными числами:
`A` = 4096, `S` = 150, `B` = 3072 при 25 копиях перед деплоем; `n` = 55, `S_max` = 7318 / 57 ≈ 128 <
`S` — диск заполнится примерно через 27 ночей после установки ночного таймера.

**Если прогноз тревожный** (`S ≥ S_max` или запас — считанные месяцы), решает владелец. Без кода,
сразу:

1. Увеличить диск `signal-desk-data`. Yandex Cloud делает это и на запущенной ВМ
   ([инструкция](https://yandex.cloud/ru/docs/compute/operations/disk-control/update#change-disk-size));
   файловая система диска данных занимает всё устройство (§5.2), её расширяет
   `sudo resize2fs /dev/disk/by-id/<data-disk-id>`. Плата за диск растёт с размером.
2. Хранить копии меньше: строка `Environment=BACKUP_RETENTION_DAYS=14` в юните
   `signal-desk-backup.service` (§11) и `sudo systemctl daemon-reload`. Скрипт уже читает эту
   переменную; ночной запуск удаляет все копии старше срока, в том числе копии перед деплоем, и `n`
   падает до 14 плюс деплои за 14 дней. Цена — глубина отката, и сверку счётчиков (§11.2) против
   копии релиза нужно снять за эти 14 дней.
3. Удалить то, чего ретенция не удаляет никогда: `data/backups/manual.sqlite3` и файлы
   `data/service.sqlite3.before-restore-*` (раздел `disk` называет их число и объём) — когда они
   точно не нужны.

Правкой кода, отдельными изменениями:

4. Ступенчатая ретенция в `backup-backend.sh`: каждая копия — неделю, дальше одна в неделю до
   месяца, копий перед деплоем — несколько последних; `n` — около дюжины вместо 30 плюс деплои.
5. Копии вне диска ВМ, в Yandex Object Storage (рекомендация (5) находки 11-1.1-02 в
   `docs/review/findings/stage1.1/11-sre.md`): на диске остаются две-три последние, а потеря диска
   больше не уносит базу вместе со всеми копиями.
6. Обложки вне SQLite — файлами или в Object Storage (шаг 5.9 и R-08 в
   `docs/review/findings/stage1.1/00-registry.md`): копия базы — единицы МиБ текста, а неизменяемую
   обложку не нужно копировать 30 раз.

### 11.4 Файл поиска `data/discovery.sqlite3`

Второй файл SQLite держит данные поиска Discovery v2: кандидатов дня, тексты статей, векторы,
сюжеты, кэши лент и `robots.txt`, подробный журнал загрузок (`docs/discovery/adr/ADR-D03-two-databases.md`;
код — `app/discovery/store.py`). Путь — `DISCOVERY_SQLITE_PATH`, в образе
`/app/data/discovery.sqlite3`: тот же том, что у основной базы. Ни ночной, ни pre-deploy бэкап его
**не копирует** — `deploy/backup-backend.sh` берёт только `service.sqlite3`; восстановление
(`deploy/restore-backend.sh`) его **не трогает**; акт счётчиков (`deploy/db_counters.py`) его **не
считает**: у файла свой `user_version`, а схема меняется пересозданием файла. Потеря файла стоит
пулов текущих дней и кэшей: и день, и перегенерация черновика, чей пул потерян, идут по запасному
пути владельца. Данных, которые написал человек, в нём нет.

- Файл создаётся, только если `DISCOVERY_ENABLED=true`. Если файл уже есть, сервис открывает его
  всегда, и задание `discovery` раз в час чистит его по сроку и при выключенном поиске: тексты —
  через 72 ч после решения по черновику, не позже 7 суток после загрузки (Р-Д7); кандидаты, сюжеты
  и журнал загрузок — через 14 дней; кэш лент — через 7 дней; `robots.txt` — через сутки. После
  очистки свободные страницы возвращаются диску, журнал WAL обнуляется: удалённое не остаётся ни в
  файле, ни в `-wal`. Сколько удалено — строка `discovery retention: …` в журнале контейнера.
- Файл другой версии (новый образ поменял его схему) сервис удаляет вместе с `-wal` и `-shm` и при
  `DISCOVERY_ENABLED=true` создаёт заново; в журнале контейнера — `discovery store: … removed`.
- Удаляет сервис только файл поиска — с его меткой (`PRAGMA application_id`, ставится при создании
  файла). Любой другой файл SQLite по пути `DISCOVERY_SQLITE_PATH` — основная база из-за ошибки в
  пути, её копия — остаётся на месте, сервис работает без файла поиска, в журнале контейнера —
  `discovery store: … is not a search file`: исправьте `DISCOVERY_SQLITE_PATH` в `.env`. Путь, который
  называет сам файл основной базы — через `..`, ссылку на каталог или жёсткую ссылку, — сервис не
  принимает вовсе и не стартует: `discovery_sqlite_path must name another file than sqlite_path`.
- После восстановления основной базы файл поиска не трогать: пул отдаётся только после сверки
  прогона и владельца с основной базой, а пулы без прогона очистка убирает по сроку.
- **Порча файла** — в журнале контейнера `discovery store: … cannot be opened` (сервис работает без
  файла поиска, дни идут по запасному пути) или `database disk image is malformed`:

  ```bash
  cd /opt/signal-desk
  docker compose --env-file .release.env -f compose.production.yml stop api
  broken=data/discovery-broken-$(date -u +%Y%m%d)
  sudo mkdir -p "$broken"
  sudo mv data/discovery.sqlite3 data/discovery.sqlite3-wal data/discovery.sqlite3-shm "$broken"/
  docker compose --env-file .release.env -f compose.production.yml start api
  ```

  `mv` ругается на `-wal` и `-shm`, которых нет после чистой остановки, — это не ошибка. При
  `DISCOVERY_ENABLED=true` файл создастся пустым. Перемещённую копию удалить не позже чем через 7
  суток: в ней полные тексты статей (Р-Д7).
- Снимки диска и Cloud Backup содержат файл; срок их хранения задаёт владелец (Р-Д42).
- Откат образа на версию без поиска файл не трогает, но и не чистит: при откате дольше 2 суток
  переместите файл тем же блоком (`docs/discovery/stage2/plan.md` §4, «Старый код на новой базе»).

## 12. Rollback

### 12.1 Автоматический

Если новый backend не отвечает на `/healthz` за 90 секунд или не проходит
`/readyz`, `deploy-backend.sh` печатает последние 200 строк лога контейнера,
возвращает image из `.previous-image` и завершает workflow с ошибкой.

Лог печатается всегда: без него отказ виден только как
`container signal-desk-api-1 is unhealthy`, а причина — traceback процесса,
который умер до того, как uvicorn открыл сокет, — остаётся внутри контейнера.

Обновление затрагивает только сервис `api` (`up -d --no-deps api`). Caddy
объявляет `depends_on: api: condition: service_healthy`, поэтому обычный
`up -d` сам ждёт health-check и при неудаче завершает скрипт под `set -eu` —
до ожидания, до лога и до отката. Health-check выполняет сам скрипт, который
умеет отчитаться и откатиться; caddy поднимается последним, когда `api` уже
признан здоровым.

### 12.1.1 Отказ на предполётной проверке

Если сообщение выглядит так:

```
The deployed configuration is not accepted by <image>; deployment aborted.
Nothing was replaced: the previous release is still serving.
preflight: configuration rejected
  - scheduler_enabled is false in production: no drafts, no publications and no retention purge will run
```

— значит `/opt/signal-desk/.env` не удовлетворяет требованиям нового релиза.
Продакшен при этом не тронут. Исправьте `.env` (см. `.env.production.example`)
и перезапустите `deploy-production`.

### 12.2 Ручной backend rollback

```bash
ssh yc-user@<yc-host>
cd /opt/signal-desk
APP_DIR=/opt/signal-desk sh deploy/rollback-backend.sh
YANDEX_LOGIN_ENABLED=true sh deploy/smoke-test.sh \
  https://api.ainewsdesk.ru https://ainewsdesk.ru
```

`YANDEX_LOGIN_ENABLED` должен совпадать с `PRODUCTION_YANDEX_LOGIN_ENABLED`.

### 12.3 Rollback на конкретный commit

Запустите `deploy-production` вручную и укажите успешный `image_sha`. Image должен существовать в GHCR.

Откат backend на образ до change `ai-content-disclosure-v1` возвращает в сообщения MAX и Telegram,
в ленту Дзена и на страницы `/news/`, `/digest/` имена моделей вместо строки раскрытия ИИ, которую
требуют условия провайдеров (решение владельца 19). Каждое сообщение, ушедшее в канал на таком образе,
так и останется без раскрытия: деплой его не исправит. Поэтому откат по постороннему поводу — на
образ с раскрытием, а если такого нет — с паузой публикаций в каналы до возврата (поверхность
выключается в кабинете).

Откат backend на образ до change `startup-keeps-material-text-v1` возвращает выравнивание длины
текстов при старте: первый же старт старого образа обрежет тексты черновиков и опубликованных постов
длиннее `POST_BODY_MAX_CHARS` и допишет шаблонный абзац к коротким — правки модераторов и посты,
написанные под собственный диапазон длины владельца (`post-body-length-range-v1`), в том числе.
Такой откат — только вместе с восстановлением pre-deploy бэкапа (§11).

### 12.4 Frontend rollback

Запустите deployment для предыдущего commit SHA. Workflow checkout'ит этот commit,
заново создаст весь frontend-артефакт и загрузит его на REG.RU.

SFTP не удаляет файлы: после отката на SHA до change `presale-landing-leads-v1` страницы
`/business/`, `/privacy/`, их английские издания и файлы остаются на хостинге, а форма на них бьёт в API, который
отвечает `404` или `405` — страница показывает почтовый ящик, витрина не страдает. Убрать
осиротевшие файлы можно только руками (`sftp … rm`); это единственное допустимое ручное действие
в каталоге сайта, и оно записывается в журнал `docs/platform/00-registry.md`.

Витрина канала (`channel-showcase-v1`) — исключение из этого исключения: каталог `c/` и
`channel-showcase.js` не удаляются руками никогда. С выкладки витрины на них ведут ссылки в
отправленных сообщениях MAX, которые не исправить (`CLAUDE.md`, «Что необратимо»); откат статики
на SHA до витрины
оставляет их на хостинге, и отправленные ссылки продолжают открываться, хотя старый `styles.css`
не знает правил страницы.

### 12.5 Discovery v2: откат по ступеням

От мягкого к жёсткому (`docs/discovery/stage2/plan.md` §6): следующая ступень — только если не помогла
предыдущая. На ступенях 1–3 задание `discovery` продолжает свои обязанности — досматривает уже
оплаченные операции, чистит файл поиска по сроку, синхронизирует реестры: оплаченная выдача не
пропадает, тексты не переживают Р-Д7. Ступени 1 и 2 — без деплоя, из консоли кабинета
администратора (F12 → Console на странице кабинета, как в §10.3); `account_id` владельца — в ответе
`GET /api/admin/discovery/modes`, список `owners`.

1. **Режим владельца → `off`:**

   ```js
   await apiFetch("/api/admin/discovery/modes/<account_id>", { method: "PUT", body: JSON.stringify({ mode: "off" }) })
   ```

   Прогон владельца встаёт: ни платных шагов, ни загрузок. Режим, вернувшийся до среза, продолжает
   прогон; прогон, застигнутый срезом в `off`, получает `failed`, день идёт по v1.
2. **Выключатель администратора** — новые платные шаги v2 не начинаются ни у кого:

   ```js
   await apiFetch("/api/admin/discovery/switch", { method: "PUT", body: JSON.stringify({ enabled: false }) })
   ```

3. **`DISCOVERY_ENABLED=false`** в `/opt/signal-desk/.env` и пересоздание `api` по §13. Маршруты v2
   отвечают `discovery_disabled`, эффективный режим всех владельцев — `off`.

   На ступенях 2 и 3 владелец с хранимым `live` получает свой запасной путь (`plan.md` §2.4, правило 1):
   у администратора это v1, у модератора по умолчанию — тонкий день, то есть день без черновика, и
   «Собрать черновик дня» ему отказывает. Модератору в `live` сначала дайте ступень 1 — режим `off`, день
   пойдёт по v1, — или запасной путь `v1` в его профиле выпуска (без деплоя; `fallback=-` — вернуть
   умолчание):

   ```bash
   docker compose --env-file .release.env -f compose.production.yml exec api python -m app.discovery.ranking profile <account_id> fallback=v1
   ```
4. **Образ:** `APP_DIR=/opt/signal-desk sh deploy/rollback-backend.sh`, затем smoke (§12.2). Старый
   образ на новой базе (`docs/discovery/stage2/plan.md` §4, «Старый код на новой базе»):
   - не добавлять цены во вкладке «Расходы», пока новый образ не вернётся: новая цена пересчитывает
     леджер со своей даты, а старый образ не знает цены поиска и обнулит её у строк v2;
   - старый образ не чистит тексты: если откат дольше 2 суток, переместить файл поиска блоком §11.4;
   - откат на образ до волны 1 снимает Q-гейты GNews: до него очистить `GNEWS_API_KEY` (§11.2, схема S1);
   - модератору с темой не про ИИ на старом образе — выключить «Автовыпуск по расписанию».
5. **Восстановление базы** — только если акт счётчиков релиза дал код `1` (§11.2). Схемы v2
   аддитивны: откат образом базу не трогает, строки v2 снова работают с новым образом.

После каждой ступени — `/readyz` и `sudo python3 deploy/ops_check.py --logs` (§10.2): операции,
открытые дольше часа, после ступеней 1–3 закрываются опросом сами.

## 13. Обновление production-конфигурации

Изменения `/opt/signal-desk/.env` не выполняются CI. Это намеренное разделение кода и секретов.

Порядок:

1. Сделайте backup текущего `.env` в защищённое место.
2. Измените значения на VM.
3. Проверьте права `600`.
4. Пересоздайте API:

```bash
cd /opt/signal-desk
docker compose --env-file .release.env -f compose.production.yml up -d --force-recreate api
```

5. Выполните smoke и moderator login.

При ротации `SESSION_SECRET` все текущие browser-сессии станут недействительными. При ротации `MODERATOR_PASSWORD_HASH` изменится пароль модератора. При ротации `SURFACE_SECRET_KEY` сохранённые токены Telegram, Дзена и MAX станут нечитаемыми — их нужно ввести в кабинете заново.

Настройки приёма заявок (`presale-landing-leads-v1`): `LEADS_ENABLED` (по умолчанию `true`: форма
принимает, пока страница включена в кабинете; `false` закрывает только `POST /api/public/leads`,
административные маршруты заявок открыты всегда), `LEADS_NOTIFY_EMAIL` (по умолчанию
`ainewsdesk4u@gmail.com` — Gmail, трансграничная передача, см. playbook §8; пустая строка —
`ADMIN_EMAIL`), `LEADS_RETENTION_DAYS` (по умолчанию 365; адрес в строке заявки чистится по
`SECURITY_AUDIT_RETENTION_DAYS`). Меняются, как и остальные, правкой `.env` и
`docker compose up -d api`; деплой статики для этого не нужен (§7.1).

Восстановление пароля по ссылке (`moderator-password-recovery-v1`): `PASSWORD_RESET_ENABLED` (по
умолчанию `false` — маршруты `/api/auth/password/*` отвечают `404`, кнопки «Забыли пароль?» в окне
входа нет) и `PASSWORD_RESET_TTL_MINUTES` (срок ссылки). Релиз выходит с выключенным флагом;
включает владелец после приёмки на стенде, в таком порядке:

1. Убедиться, что SMTP прода доставляет: письмо с кодом входа администратора или приглашения
   пришло.
2. Дописать `PASSWORD_RESET_ENABLED=true` в `/opt/signal-desk/.env` и пересоздать `api` командой
   из шага 4 выше.
3. Проверить: `curl -s https://api.ainewsdesk.ru/api/auth/session` отвечает `"password_reset": true`;
   сброс тестовой не-администраторской учётной записи проходит, запрос по логину администратора
   письма не шлёт (в журнале — `admin_excluded`); в DevTools в запросах `mc.yandex.ru` нет
   `reset=`.

Выключение — обратной правкой и тем же пересозданием; данных оно не трогает, выпущенные ссылки
просто перестают приниматься. Деплой статики не нужен: кабинет узнаёт флаг из сессии.

Форма адреса витрины канала (`channel-showcase-v1`, design D2): `CHANNEL_SHOWCASE_ADDRESSING`.
Адрес строится на `FRONTEND_BASE_URL`:

| Значение | Адрес | Что нужно от хостинга |
|---|---|---|
| `fragment` (по умолчанию) | `https://ainewsdesk.ru/c/#<имя>/<токен>` | ничего: сервер сайта видит только `/c/` |
| `path` | `https://ainewsdesk.ru/c/<имя>/<токен>` | исполняемое правило `mod_rewrite` в `c/.htaccess` (выкладывается с витриной, `03-reg-ru.ru.md` §6) |

**Проверка P-2 — до переключения на `path`.** План серии задумывал её пробным каталогом на REG.RU
с разрешения владельца (исключение к §12.4). Теперь `c/.htaccess` с правилом пути выкладывает сам
деплой витрины, файл действует только в `/c/`, а посты несут форму по умолчанию (`fragment`),
которой правило не нужно, — поэтому пробный каталог не нужен, и P-2 проводится по готовому
релизу, только чтением:

1. В логе шага `Verify public deployment` деплоя витрины — строка
   `site /c/: the path form of a showcase address opens the page`, а не `WARN`.
2. `curl -s https://ainewsdesk.ru/c/p2-probe/p2probe000000000000000 | grep -c 'id="showcaseFeed"'` → `1`;
   `curl -sI https://ainewsdesk.ru/c/` → `200`; `curl -sI https://ainewsdesk.ru/` и `/business/` →
   `200` (`03-reg-ru.ru.md` §7, пп. 10–11).
3. Витрина канала пилота — адрес из диалога «Витрина канала», открытого администратором через
   выбор владельца, — открывается в обеих формах: `…/c/#<имя>/<токен>` и `…/c/<имя>/<токен>`.
4. Итог — дата, строка smoke-теста и коды ответов, **без токена** — строкой в журнал
   `docs/platform/00-registry.md`.

`WARN` на шаге 1 или `404` на шаге 2 — хостинг правило пути не исполняет: остаётся `fragment`, делать
ничего не нужно. `403` или `500` на `/c/` — порядок в `03-reg-ru.ru.md` §7 п. 10.

Когда: сразу после выкладки витрины, до следующей публикации пилота. `c/.htaccess` выходит тем же
релизом, что и ссылка в постах, поэтому раньше его не проверить; переключение, сделанное до первого
поста, даёт каналу ссылки пути с самого начала, а без него первые посты несут форму с решёткой — она
тоже открывается всегда (`channel-showcase-v1`, design D11).

Переключение — строка `CHANNEL_SHOWCASE_ADDRESSING=path`
в `/opt/signal-desk/.env` и пересоздание `api` командой из шага 4 выше; деплой статики не нужен.
Страница `/c/` читает обе формы всегда, поэтому ссылка, уже отправленная в канал, открывается после
переключения в любую сторону — но ссылка пути открывается, только пока хостинг исполняет
`c/.htaccess`. Ссылки витрин уходят в сообщения MAX с первой отправки после выкладки, поэтому
первая отправленная ссылка пути делает `c/.htaccess` обязательным навсегда; до переключения посты
несут форму с решёткой.

### 13.1 Discovery v2: включение по волнам

Переключатели и их состояние после каждой волны — `docs/discovery/stage2/plan.md` §2.4 и §6. Волна
со схемой выходит в будний день после поста в MAX, акт счётчиков — сразу после деплоя (§11.2), флаги
волны — только после акта. Строки `.env` — по `.env.production.example`. Preflight (§12.1.1) не
примет релиз, который включает поиск без ключа и каталога `signal-desk-discovery`, без синхронизации
реестров или с файлом поиска в памяти, и релиз, где адрес поиска, операций или Alice AI не `https`.

| Волна | Схема, акт | Что включить после акта | Проверить |
|---|---|---|---|
| 1 | S1, §11.2 | `POLICY_SYNC_ENABLED=true`; неделя Q-гейтов GNews в `log`, затем `python -m app.discovery.policy.gnews set enforce` (`CHANGELOG.md`, блок этапа 2 Discovery v2, `topic-policy-v1`) | `/readyz`: `registers.sync` — `on`, обязательные реестры — `ok`; раздел `registers` ежедневной проверки — числа первой синхронизации |
| 2 | S2, §11.2 | ничего: `DISCOVERY_ENABLED` остаётся `false` | в акте таблицы S2 — `None -> 0` |
| 3 | S3a, §11.2 | поиск — по порядку ниже (шаг 3.11) | неделя `ops_check --logs`, сверка на следующий день (ниже) |
| 4 | S3 (шаг 4.1) | `live` администратора — после выхода из тени (ниже); `DISCOVERY_LIVE_ENABLED=true` — только после ответов юриста (Р-Д27, шаг 4.6) | панель «Проверка упоминаний» на столе администратора: спорное совпадение имени держит «Одобрить» и отправку материала любого владельца, пока администратор не решит (уровень P, `07-surfaces.ru.md` §8); правило остановки `live` — ниже |

**Включение поиска (волна 3, шаг 3.11).** Вне окна `G − 75 … G` каждого владельца (при публикации в
09:00 и черновике за 3 часа — не с 04:45 до 06:00 МСК; с отправкой за 90 минут — с 04:15):

1. Копия `/opt/signal-desk/.env` в защищённое место.
2. Дописать `DISCOVERY_YANDEX_API_KEY` и `DISCOVERY_YANDEX_FOLDER_ID` сервисного аккаунта
   `signal-desk-discovery` (Р-Д37) и `DISCOVERY_ENABLED=true`. `POLICY_SYNC_ENABLED=true` — с волны 1.
3. `chmod 600 .env`.
4. Preflight — `configuration accepted`:

   ```bash
   cd /opt/signal-desk
   docker compose --env-file .release.env -f compose.production.yml run --rm --no-deps -T api python -m app.preflight
   ```

5. `docker compose --env-file .release.env -f compose.production.yml up -d --force-recreate api`.
6. Smoke (§10), вход в кабинет; в `/readyz` — задание `discovery` с `last_error: null` и раздел
   `discovery` (§10, п. 14).
7. Проверка ключа — `GetRegionsTree`, токенизатор, `textEmbedding` (≈ 0,0001 ₽) и один отложенный
   запрос с опросом; команды — `docs/discovery/11-cost-and-ops.md`, O1.
8. Курс доллара — вкладка «Расходы»: без него шаги за счёт платформы не начинаются
   (`platform_limit_reached`, У-2). Параметры платформы по умолчанию не трогать; посмотреть их:

   ```bash
   docker compose --env-file .release.env -f compose.production.yml exec api python -m app.discovery.limits show
   docker compose --env-file .release.env -f compose.production.yml exec api python -m app.discovery.schedule show
   docker compose --env-file .release.env -f compose.production.yml exec api python -m app.discovery.embeddings show
   ```

9. Выключатель администратора и режим `shadow` себе — консоль кабинета (F12 → Console, как в §10.3);
   `account_id` — в ответе `GET /api/admin/discovery/modes`, список `owners`:

   ```js
   await apiFetch("/api/admin/discovery/switch", { method: "PUT", body: JSON.stringify({ enabled: true }) })
   await apiFetch("/api/admin/discovery/modes/<account_id>", { method: "PUT", body: JSON.stringify({ mode: "shadow" }) })
   ```

   До волны 4 маршрут режима отказывает в `live` всем, администратору тоже (`live_not_available`); с
   волны 4 (шаг 4.4b, уровень P) ставит и `live`. `live` модератора при `DISCOVERY_LIVE_ENABLED=false`
   действует как тень; `live` администратора действует сразу — абзац «`live` администратора» ниже.

Дальше ступени тени — шаг 3.11 (`plan.md` §3): тень администратора на теме ИИ; после ответов на Ю-1 и
Ю-5 — ниша пилота на служебной учётной записи модератора без поверхностей и без автовыпуска, не меньше
5 рабочих дней (Р-Д44); затем тень клиента. Откат — §12.5.

**`live` администратора** (волна 4). Флаг `DISCOVERY_LIVE_ENABLED` на администратора не действует
(`app/discovery/modes.py`): режим `live`, поставленный себе тем же маршрутом, сразу меняет ежедневный пост
продового канала MAX — черновик дня пишется из выпуска пула прогона. Пула нет или день тонкий — день
по v1 с причиной в черновике (запасной путь `v1` администратора по умолчанию, уточнение У-21); расход
идёт на счёт администратора и в дневной предел платформы не входит (У-15). Ставить — только после выхода
из тени по порогам шлюза G-S3 на пяти рабочих днях (`plan.md` §3, G-S3) и при свежих реестрах
(уровень P); первую неделю — ежедневно `ops_check --logs` и сверка на следующий день (ниже). Вернуть —
режим `shadow` или `off` (§12.5, ступень 1).

**Оценки тени и шлюз G-S3** (шаг 3.8b). Сравнение каждого дня тени задание `discovery` складывает само,
когда прогоны дня закончились и v1 написал черновик (без черновика — через три часа после окна
черновика). Владелец размечает и оценивает его на столе, раздел «Сравнение подборов»; день служебной
учётной записи (Р-Д44) — администратор, выбрав её в списке владельцев. Сводка шлюза за окно дат постов —
P@k разметки v2, покрытие разметкой, знаковый тест оценок — из консоли кабинета:

```js
await apiFetch("/api/admin/discovery/shadow?from=2026-10-19&to=2026-10-30")
```

`&owner=<account_id>` — одного владельца. Сравнения хранятся постоянно, и сводка читается и после того,
как прогоны уйдут по сроку в 90 дней.

**Расписание дня прогона** — параметр платформы `runtime_settings.discovery_schedule`: минуты до окна
черновика `G` — `submit_min` (отправка `S`, по умолчанию 60), `cutoff_min` (срез, 10) и `site_min`
(запросы `site:`, 180), и `grace_min` — сколько минут после `G` тик владельца в `live` ждёт идущий прогон,
прежде чем взять его запасной путь (20, шаг DS-3.6b). Вариант Р-Д40 — если p95 готовности отложенного
поиска больше 45 минут, отправка за 90 минут:

```bash
docker compose --env-file .release.env -f compose.production.yml exec api python -m app.discovery.schedule set submit_min=90
```

Границы проверяются до записи, отказ ничего не меняет: срез — за 5–30 минут до `G`; отправка — не
позже чем за 30 минут до среза (У-1) и не раньше чем за 180 минут до `G`; `site:` — не позже отправки
и не раньше чем за 360 минут; ожидание тика — 5–60 минут после `G`. Прогон берёт свои моменты при
заявке (с 00:05 местного времени), поэтому правка действует с прогонов, заявленных после неё, — днём это
прогоны следующего дня; ожидание тик читает на каждом проходе. `… schedule reset` — назад к умолчаниям.
Ни деплоя, ни пересоздания `api` не нужно.

**Сверка на следующий день** — после включения и после каждой выкладки волны (`plan.md` §6).
Плательщика строк прогонов и строки без цены проверяет `ops_check` (§10.2). Запросы поиска владельца
за сутки — не больше 150, синхронных из них — не больше 30 (Р-Д1); их счётчики:

```bash
cd /opt/signal-desk
sudo python3 - data/service.sqlite3 <<'PY'
import sqlite3, sys
db = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
for row in db.execute(
    "SELECT local_day, substr(account_id, 1, 8), mode, used FROM discovery_quota_days "
    "WHERE kind = 'search' AND topic_slug = '' AND local_day >= date('now', '-2 days') ORDER BY local_day, used DESC"
):
    print(row)
PY
```

Затем — детализация биллинга каталога прода за те же сутки против вкладки «Расходы» (провайдеры
`yandexsearch` и `yandexai`): расхождение не больше ±10 % (шлюз G-S3).

**Правило остановки `live`** (`plan.md` §6). `live` владельца переводится в `shadow` до разбора — тем же
маршрутом режима, что в п. 9 выше, с `"mode": "shadow"`, — если случилось хоть одно: инцидент политики
(признаки — шлюз G-S3, «Политика»: запрос или загрузка по неразрешённой теме, материал запрещённой
категории в выпуске, пост без пометки); два выпуска подряд дороже потолка Р-Д1 (раздел `discovery`
ежедневной проверки, §10.2); три тонких дня подряд; отметки «не по теме» в трёх выпусках подряд. Два
последних — запросом по базе, только чтение:

```bash
cd /opt/signal-desk
sudo python3 - data/service.sqlite3 <<'PY'
import sqlite3, sys
db = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
print("days of live (outcome thin -- a thin day):")
for row in db.execute(
    "SELECT post_date, substr(account_id, 1, 8), topic_slug, attempt, state, "
    "json_extract(counters_json, '$.ladder.outcome') FROM discovery_runs "
    "WHERE mode = 'live' AND post_date >= date('now', '-7 days') ORDER BY account_id, post_date, attempt"
):
    print(row)
print("issues with an off-topic mark:")
for row in db.execute(
    "SELECT post_date, substr(account_id, 1, 8), COUNT(*) FROM discovery_feedback "
    "WHERE kind = 'off_topic' AND reason = 'off_topic' AND withdrawn_at IS NULL "
    "AND post_date >= date('now', '-7 days') GROUP BY account_id, post_date ORDER BY account_id, post_date"
):
    print(row)
PY
```

## 14. Диагностика

### CI не может скачать GHCR image на VM

- проверьте, что CI успешно опубликовал тег commit SHA;
- проверьте package Actions access;
- проверьте `packages: read` в `deploy.yml`;
- повторите workflow, не заменяйте immutable SHA тегом `latest`.

### Caddy не получает сертификат

- DNS API-домена ещё не указывает на VM;
- порт 80/443 закрыт Security Group или локальным firewall;
- `API_DOMAIN` или `ACME_EMAIL` ошибочны;
- смотрите `docker compose ... logs caddy`.

### Login работает напрямую, но не с REG.RU

- `CORS_ALLOW_ORIGINS` должен в точности совпасть с frontend origin;
- URL должен быть HTTPS без лишнего path;
- frontend и API должны быть sibling subdomains;
- `SESSION_COOKIE_SECURE=true`, `SESSION_COOKIE_SAMESITE=lax`;
- запросы frontend должны уходить на URL из `runtime-config.js`.

### Публичный smoke падает на AssertionError в `runtime-config.js`

Шаг *Verify public deployment* читает `https://ainewsdesk.ru/runtime-config.js`.
Он требует:

- `apiBaseUrl` равен `PRODUCTION_API_BASE_URL`;
- флага `demoLoginEnabled` нет (демо-вход удалён, а не выключен значением `false`);
- `yandexLoginEnabled` совпадает с GitHub variable `PRODUCTION_YANDEX_LOGIN_ENABLED`.

Проверьте файл вручную: `curl -sS https://ainewsdesk.ru/runtime-config.js`.
Если видна старая версия, в ISPmanager для `runtime-config.js` задайте
`Cache-Control: no-cache` и повторите деплой.

### SFTP deployment завершается ошибкой

**Сначала о состоянии релиза, потом о причине.** Шаг SFTP идёт *после* выкладки бэкенда: если job
красный на нём, значит шаги `Prepare backend release files` и `Deploy backend to Yandex Cloud`
прошли — новый образ уже работает, миграции уже применены, health-check пройден (иначе
`deploy-backend.sh` откатил бы сам). Красный job в этом случае означает одно: **на REG.RU осталась
прежняя статика**. Что делать:

1. Сверить счётчики базы, если релиз несёт миграцию (§11.2) — бэкенд выложен, значит миграция прошла.
2. Проверить публичный контур вручную: `sh deploy/smoke-test.sh "$API_BASE_URL" "$FRONTEND_URL"`.
   Шаг `Verify public deployment` выполняется и после упавшей загрузки (`if: !cancelled()`), но на
   релизах до 2026-09-22 он пропускался.
3. Сравнить, менялась ли статика в релизе: `git diff --stat <прежний SHA>..<новый SHA> -- app/static`.
   Пусто — на сайте ничего не потеряно, артефакт побайтно тот же, и повторная выкладка не срочна.
4. Повторить job («Re-run failed jobs»). Это заново выложит и бэкенд: тот же образ, новый pre-deploy
   бэкап, перезапуск контейнера; миграции идемпотентны, но окно недоступности будет. Сверка
   счётчиков после повтора — по префиксу бэкапа первого прогона (§11.2): новый снят уже после
   миграции.

Причины самой ошибки:

- таймаут подключения к хосту REG.RU (порт 22 недоступен с раннера — блокировка по IP или сбой
  хостинга). **Первым делом повторите job:** единственный наблюдавшийся случай (2026-09-22, релиз
  `b5e299c4`) был временным и со второй попытки прошёл;
- проверьте `REG_RU_REMOTE_PATH` и права пользователя;
- проверьте port и known_hosts;
- убедитесь, что хостинг поддерживает SFTP для указанного аккаунта;
- выполните ручной `sftp` с теми же реквизитами.

### API не стартует после изменения `.env`

```bash
docker compose --env-file .release.env -f compose.production.yml logs api
```

Чаще всего production validator отклоняет demo login, default secrets, пустой password hash, wildcard CORS или insecure cookie.

### SQLite недоступен

- `findmnt /opt/signal-desk/data`;
- права каталога должны разрешать запись UID 10001 из контейнера;
- проверьте свободное место `df -h`;
- не запускайте вторую API-реплику.

Для UID контейнера:

```bash
sudo chown -R 10001:10001 /opt/signal-desk/data
```

## 15. Контрольный чеклист публикации

- [ ] `pytest -q` проходит локально.
- [ ] Локальный Docker `/healthz` проходит.
- [ ] Offline ingest/moderate/publish/UI проверен.
- [ ] Реальные providers проверены локально.
- [ ] Yandex data disk смонтирован и не auto-delete.
- [ ] На VM существуют защищённые `.env` и `.deploy.env`.
- [ ] DNS frontend/API настроен.
- [ ] Порты 80/443 открыты, 8000 закрыт.
- [ ] REG.RU SFTP и HTTPS проверены.
- [ ] GitHub `production` environment, variables и secrets настроены.
- [ ] Required reviewer включён.
- [ ] CI публикует immutable SHA image.
- [ ] Production deployment и публичный smoke прошли.
- [ ] Moderator E2E прошёл с REG.RU frontend.
- [ ] Во вкладке **Расходы** у DeepSeek статус цен `актуально` (страница тарифов
      доступна с ВМ), у GigaChat и Alice AI ART введены проверенные цены вручную или
      настроены `USAGE_PRICE_FEED_*`; после первой генерации плитки показывают ненулевые
      суммы в обеих валютах.
- [ ] Persistence после restart проверена.
- [ ] Аварийная команда оператора есть в образе: `cd /opt/signal-desk && docker compose --env-file .release.env -f compose.production.yml exec api python -m app.manage_moderator reset-password --help` печатает справку.
- [ ] Если публикация во внешние каналы нужна: `SURFACES_ENABLED=true`, `SURFACE_SECRET_KEY` задан, учётные данные введены администратором в кабинете ([07](07-surfaces.ru.md) / [08](08-max-surface-manual.ru.md)).
- [ ] Cloud Backup или расписание снимков data disk настроено; SQLite backup и тест восстановления запланированы.
- [ ] Rollback на предыдущий SHA проверен.
- [ ] После релиза: сверка счётчиков по префиксу pre-deploy бэкапа этого деплоя (§11.2), код `0`
      или `3`, код `4` — с объяснением каждого `lowered` по журналу; первую неделю — ежедневно
      `sudo python3 deploy/ops_check.py --logs` (§10.2).

## 16. Официальные справочные материалы

- Yandex Cloud: VM с Docker/Container Registry и дополнительным диском: <https://yandex.cloud/en/docs/compute/tutorials/vm-create-with-second-disk>
- Yandex Cloud: запуск Docker image на VM: <https://yandex.cloud/en/docs/compute/tutorials/docker-cloud-registry>
- REG.RU: SFTP: <https://help.reg.ru/support/hosting/dostupy-i-podklyucheniye-panel-upravleniya-ftp-ssh/protokol-peredachi-dannykh-sftp>
- GitHub: environments и deployment protection: <https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/control-deployments>

## Доступ, аудит и восстановление

Учётные записи модераторов лежат в SQLite. `MODERATOR_LOGIN` и `MODERATOR_PASSWORD_HASH`
из `.env` — **посев**: при первом старте из них создаётся одна запись с ролью `admin`, после
чего источником истины становится база и правка `.env` пароль больше не меняет.

Хеш пароля получают командой:

```bash
python -m app.manage_moderator hash-password
```

На ВМ, в контейнере `api`:

```bash
cd /opt/signal-desk && docker compose --env-file .release.env -f compose.production.yml exec api python -m app.manage_moderator hash-password
```

Файл compose и `.release.env` названы явно, как в `deploy/*.sh`: в `/opt/signal-desk` нет
`docker-compose.yml`, и короткая форма `docker compose exec api …` там отвечает «no configuration
file provided». Короткая форма — только для локального `docker-compose.yml`.

Пароль читается из терминала или stdin, но никогда из аргументов командной строки — они видны
в `ps` и попадают в историю оболочки.

Что доступно в кабинете, вкладка **Доступ**:

- действующие сессии с адресом и устройством, завершение любой из них;
- журнал входов с фильтрами (администратору — по всему сервису);
- подтверждение адреса почты и переключатель кода при входе;
- смена логина и пароля под кодом с почты (завершает все прочие сессии); у полей пароля — показ
  введённого, у полей нового пароля — строка правила, индикатор надёжности и генератор;
- привязка и отвязка Yandex ID;
- список пользователей, приглашения и роли — только администратору.

**Если пароль забыт или войти не может никто** — лестница восстановления в
[`06-access-manual-setup.ru.md`](06-access-manual-setup.ru.md) §8: «Забыли пароль?» в окне входа
(все, кроме администратора, пока включён `PASSWORD_RESET_ENABLED`, §13), команда `reset-password`
на ВМ (единственный путь администратора), операционный токен, пересев из `.env`. Команда — в той же
полной форме, что `hash-password` выше:

```bash
cd /opt/signal-desk && docker compose --env-file .release.env -f compose.production.yml exec api python -m app.manage_moderator reset-password --login <логин>
```

Что открывает операционный токен, пока доступа к кабинету нет: `X-Moderator-Token` продолжает
работать на операционных эндпойнтах (`/ops/*`), на чтении и на `reject`/`reopen`/`regenerate`.
Решения, меняющие сайт (`approve`, `publish`, `unpublish`, `hide`, `edit` поста и дайджеста),
настройки стола и записи в каналы — только под учётной записью (сужение N-12, ярусы 1–2);
аварийный путь токена — `POST /ops/publish-approved`, он публикует только уже одобренное.

**Смена адреса администратора:**

1. Поправить `ADMIN_EMAIL` в `.env` на VM.
2. Перезапустить контейнер API.
3. Сервис перепишет адрес в базе, пометит его подтверждённым и закроет все сессии
   администратора; следующий вход потребует кода уже на новый ящик.

Через кабинет этот адрес не меняется — там он закрыт, потому что за ним закреплена роль.
Опечатка в переменной рабочий адрес не затирает: расхождение сохраняется, а в журнал
безопасности попадает событие `admin_email_changed` с результатом «неудача».

**Замечания по эксплуатации:**

- Cookie прежнего формата не принимаются: после выката все входят заново, один раз.
- За обратным прокси обязателен `TRUSTED_PROXY_IPS`, иначе весь трафик попадает в одну корзину
  блокировки входа и один атакующий закрывает вход всей редакции.
- Ротация `SESSION_SECRET` остаётся аварийным рубильником «завершить все сессии сразу».
- Журнал безопасности содержит адреса и user-agent — персональные данные; срок хранения задаёт
  `SECURITY_AUDIT_RETENTION_DAYS`.
- История сессий живёт в тех же строках `moderator_sessions` и хранится по своему сроку —
  `SESSION_HISTORY_RETENTION_DAYS`. Персональные данные в ней те же, поэтому разводить два срока
  стоит осознанно.
- Леджер расходов (`generation_usage`, `usage_rates`) лежит в том же файле SQLite и попадает в
  те же бэкапы; отдельной очистки по сроку у него нет — строки хранятся бессрочно, в них нет ни
  промптов, ни ответов, ни персональных данных.
