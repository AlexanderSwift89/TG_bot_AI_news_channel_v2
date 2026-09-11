# Развертывание AI News Desk

Публичный сайт называется **AI News Desk** (`https://ainewsdesk.ru`). Пути на ВМ
и имена Compose (`/opt/signal-desk`) — инфраструктурный идентификатор, его не
меняют вместе с брендом UI.

Каталог собирает всю документацию по выводу сервиса в production. Пошаговые
инструкции по каждому внешнему сервису описаны отдельно и рассчитаны на работу
через веб-интерфейсы; терминал остается только там, где UI объективно нет.

## Порядок прохождения

| # | Документ | Сервис | Что получаем |
|---|---|---|---|
| 1 | [01-yandex-cloud.ru.md](01-yandex-cloud.ru.md) | Yandex Cloud Console | ВМ, диск под SQLite, статический IP, порты, API-ключ Alice AI ART |
| 2 | [03-reg-ru.ru.md](03-reg-ru.ru.md) | REG.RU / Яндекс Вебмастер | DNS для API и сайта, HTTPS, SFTP, SEO-файлы и регистрация индексации |
| 3 | [04-content-providers.ru.md](04-content-providers.ru.md) | GNews, DeepSeek, GigaChat, Alice AI ART | ключи провайдеров в `/opt/signal-desk/.env` |
| 4 | [02-github.ru.md](02-github.ru.md) | GitHub | environment `production`, переменные, секреты, доступ к GHCR, первый деплой и откат |
| 5 | [06-access-manual-setup.ru.md](06-access-manual-setup.ru.md) | Postbox, Yandex ID, `.env` | доступ: администратор, почта для кодов, вход через Yandex ID |
| 6 | [05-acceptance-ui.ru.md](05-acceptance-ui.ru.md) | кабинет AI News Desk | приемка конвейера и прав доступа через браузер |
| 7 | [07-surfaces.ru.md](07-surfaces.ru.md) | Telegram, Дзен, MAX, кабинет | публикация постов во внешние каналы: боты, RSS-лента Дзена, учётные данные |
| 8 | [08-max-surface-manual.ru.md](08-max-surface-manual.ru.md) | MAX для бизнеса, кабинет | только MAX: бот, числовой `chat_id`, `.env`, независимая и совместная публикация |

Нумерация файлов отражает их роль, а не жесткую очередность: GitHub (`02`)
настраивается после REG.RU, потому что в его переменные попадают SFTP-путь и
доменные имена.

## Сводные документы

- [deployment-guide.ru.md](deployment-guide.ru.md) — полный технический гайд:
  архитектура, локальная проверка перед CI/CD, конфигурация ВМ, бэкапы SQLite,
  откаты, диагностика инцидентов и итоговый чеклист публикации.
- [deployment-preparation.md](deployment-preparation.md) — краткая сводка
  топологии и канонических команд (EN).

Пошаговые файлы отвечают на вопрос «куда нажимать», сводный гайд — на вопрос
«как это устроено и что делать при инциденте». При расхождении деталей верным
считается сводный гайд: он ближе всего к скриптам в `deploy/` и workflow в
`.github/workflows/`.

## Где какие секреты живут

| Где | Что хранится | Кто меняет |
|---|---|---|
| `/opt/signal-desk/.env` на ВМ | пароль и токен модератора, `SESSION_SECRET`, `SURFACE_SECRET_KEY`, ключи провайдеров | оператор вручную по SSH |
| таблица `surface_accounts` в SQLite | учётные данные Telegram, Дзена и MAX, зашифрованные `SURFACE_SECRET_KEY` | администратор через кабинет |
| `/opt/signal-desk/.deploy.env` на ВМ | `API_DOMAIN`, `ACME_EMAIL` | оператор вручную по SSH |
| GitHub environment `production` (secrets) | доступы SSH и SFTP для деплоя | оператор через UI GitHub |
| GitHub environment `production` (variables) | публичные URL и путь каталога сайта | оператор через UI GitHub |
| репозиторий | только код и шаблоны `*.example` | pull request |

CI не изменяет `.env` на ВМ — это осознанное разделение кода и секретов. После
правки `.env` контейнер API нужно пересоздать вручную.

## Что нужно помнить про Stage 1

- Ровно одна реплика `api`: SQLite и внутрипроцессный планировщик не имеют
  распределенной блокировки.
- Публикация привязана к `PUBLISH_TIME`, а подготовка черновика — к
  `PUBLISH_TIME` минус `DRAFT_LEAD_TIME_HOURS`. Пустая очередь до открытия окна
  подготовки — штатное поведение.
- Обложка обязательна (`IMAGE_REQUIRED=true`): сбой генератора изображений
  отменяет весь черновик, причина видна в `GET /api/pipeline/status/latest`.
- Наружу открыты только порты 80/443 на Caddy; порт 8000 остается внутренним.
- Публикация во внешние каналы выключена по умолчанию (`SURFACES_ENABLED=false`).
  Домен API закрыт от индексации целиком, кроме `/feeds/*` и `/news/*`: их
  обязан читать краулер Дзена. Подробности — в
  [07-surfaces.ru.md](07-surfaces.ru.md); отдельно MAX —
  [08-max-surface-manual.ru.md](08-max-surface-manual.ru.md).

## Смежная документация

- [../runbook-local.ru.md](../runbook-local.ru.md) — локальный запуск, проверка
  провайдеров, функциональный сценарий и диагностика.
- [../manual-scenarios-checklist.md](../manual-scenarios-checklist.md) — ручные
  сценарии, которые не заменяются автотестами.
- [../../deploy/yandex-vm-template.md](../../deploy/yandex-vm-template.md) —
  раскладка каталогов на ВМ и ручные команды деплоя/отката.
