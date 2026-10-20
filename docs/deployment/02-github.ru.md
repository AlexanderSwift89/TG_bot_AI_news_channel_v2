# GitHub: пошаговые действия в веб-интерфейсе

Здесь описано все, что оператор делает в GitHub: подготовка репозитория,
environment `production`, переменные и секреты, доступ к GHCR-образу, запуск и
одобрение деплоя, чтение логов и откат. Весь процесс, кроме генерации SSH-ключа
и снятия host key, выполняется через UI.

Итог главы: merge в `main` автоматически собирает образ, деплоит backend на
Yandex Cloud ВМ и выкладывает frontend на REG.RU.

> Предпосылки: пройдены [01-yandex-cloud.ru.md](01-yandex-cloud.ru.md)
> (есть IP, SSH-доступ, подготовленная ВМ) и [03-reg-ru.ru.md](03-reg-ru.ru.md)
> (есть SFTP-реквизиты и точный путь до каталога сайта).

---

## 1. Проверьте, что Actions включены

1. Репозиторий → **Settings** (шестеренка в верхней панели репозитория).
2. Слева **Actions → General**.
3. Раздел *Actions permissions*: выберите **Allow all actions and reusable workflows**.
4. Раздел *Workflow permissions*: достаточно **Read repository contents and packages permissions** —
   права на запись пакетов workflow запрашивает сам через `permissions` в файле.
5. Нажмите **Save** в каждом измененном разделе.

**Проверка.** Вкладка **Actions** репозитория показывает workflow `ci` и
`deploy-production` (файлы `.github/workflows/ci.yml` и `deploy.yml`).

## 2. Создайте environment `production`

1. **Settings → Environments → New environment**.
2. Имя: `production` (ровно так — оно указано в `deploy.yml`). Нажмите
   **Configure environment**.
3. **Deployment protection rules**:
   - включите **Required reviewers** и добавьте 1–2 человек. Деплой будет ждать
     ручного подтверждения;
   - при желании включите **Prevent self-review**;
   - **Wait timer** можно оставить пустым.
4. **Deployment branches and tags**: выберите **Selected branches and tags** и
   добавьте правило `main`. Это запрещает деплой из произвольной ветки.
5. Нажмите **Save protection rules**.

**Проверка.** На странице environment видны включенные правила и пустые пока
списки Variables и Secrets.

## 3. Добавьте environment variables

На той же странице environment, блок **Environment variables → Add variable**.
Переменные не шифруются и видны в логах — это ожидаемо, секретов среди них нет.

| Variable | Значение | Откуда взять |
|---|---|---|
| `PRODUCTION_API_BASE_URL` | `https://api.ainewsdesk.ru` | поддомен API из [03-reg-ru.ru.md](03-reg-ru.ru.md) |
| `PRODUCTION_FRONTEND_URL` | `https://ainewsdesk.ru` | основной домен сайта |
| `REG_RU_REMOTE_PATH` | точный путь каталога сайта на хостинге | панель REG.RU, «Менеджер файлов» |
| `REG_RU_SFTP_PORT` | `22` | панель REG.RU, раздел доступов |

Обе ссылки обязаны начинаться с `https://` и не содержать завершающего слэша и
пути: workflow валидирует это на шаге *Validate deployment configuration* и падает
при несоответствии.

Кнопка Yandex ID на статическом сайте включается отдельной переменной
`PRODUCTION_YANDEX_LOGIN_ENABLED` — см. [06-access-manual-setup.ru.md](06-access-manual-setup.ru.md).

Публичный архив может быть пустым: после переноса ВМ снимка базы нет, и смоук
не требует пост в `posts/latest`. Это значение по умолчанию. Когда на сайте
появится первый публичный пост, задайте необязательную переменную
`PRODUCTION_SMOKE_EXPECT_CONTENT` равной `true` — пустой ответ снова остановит
выкладку. В таблице выше её нет, проверка «четыре строки» её не считает.

Переменной для формы заявок на `/business/` нет: страницы спрашивают сервис при каждой загрузке, а
приём включают страница в кабинете и `LEADS_ENABLED` в `.env` на ВМ
([deployment-guide.ru.md](deployment-guide.ru.md) §7.1). Оставшуюся от прежних релизов
`PRODUCTION_LEADS_ENABLED` workflow не читает — её можно удалить.
Публичный smoke сравнивает её с `yandexLoginEnabled` в `runtime-config.js`.

**Проверка.** В таблице Variables ровно четыре строки с ожидаемыми значениями.

## 4. Добавьте environment secrets

Блок **Environment secrets → Add secret**. После сохранения значение секрета
нельзя посмотреть — только перезаписать.

| Secret | Что вставить |
|---|---|
| `YC_HOST` | публичный IP ВМ из Yandex Cloud |
| `YC_USER` | `yc-user` |
| `YC_SSH_PRIVATE_KEY` | содержимое приватного ключа `~/.ssh/signal-desk` целиком, включая строки `-----BEGIN...` и `-----END...` |
| `YC_SSH_KNOWN_HOSTS` | строка host key ВМ |
| `REG_RU_HOST` | SFTP-хост хостинга |
| `REG_RU_USER` | SFTP-пользователь |
| `REG_RU_PASSWORD` | SFTP-пароль |
| `REG_RU_SSH_KNOWN_HOSTS` | строка host key хостинга |

Ключ из [01-yandex-cloud.ru.md](01-yandex-cloud.ru.md) создаётся без пароля.
Если пароль у него всё же есть, добавьте необязательный секрет
`YC_SSH_KEY_PASSPHRASE`: workflow снимает пароль на раннере и на ВМ ходит уже
без него. В таблице выше этой строки нет — без пароля секрет не нужен, и
проверка «восемь строк» его не считает.

Строки host key снимаются локально (UI для этого нет):

```bash
ssh-keyscan -H <публичный-IP-ВМ>
ssh-keyscan -H -p 22 <sftp-хост-reg-ru>
```

Сверьте отпечаток с тем, что показывает панель провайдера или ваша первая
SSH-сессия. Сам по себе `ssh-keyscan` подлинность сервера не подтверждает: если
вставить в секрет ключ атакующего, проверка known_hosts перестанет защищать.

**Проверка.** В таблице Secrets восемь строк, у каждой указано время обновления.

## 5. Откройте Actions доступ к GHCR-образу

Образ публикуется как package репозитория. Пока доступ не выдан, CI не сможет
выполнить `docker push`, а deploy — `docker login`/`pull` на ВМ.

1. Главная страница репозитория → правая колонка **Packages** → пакет
   `ai-news-web-service`. Если пакета еще нет, сначала выполните шаг 6 и
   вернитесь сюда.
2. **Package settings** (справа).
3. Раздел **Manage Actions access** → **Add repository** → выберите свой
   репозиторий → роль **Write**. Она нужна workflow `ci` для публикации новых
   образов; workflow `deploy-production` использует входящее в неё право чтения.
4. Видимость пакета менять не обязательно: приватный образ полностью
   работоспособен, так как `deploy.yml` логинится в GHCR временным `GITHUB_TOKEN`
   с правом `packages: read`. Отдельный постоянный PAT не нужен.

**Проверка.** В разделе Manage Actions access указан ваш репозиторий с ролью Write.

## 6. Запустите первый деплой

1. Создайте pull request с изменениями.
2. Вкладка **Actions** → workflow **ci**: дождитесь зеленых job `test` и
   `docker-image`. Job `test` выполняет `pytest -q` и сборку frontend-артефакта,
   `docker-image` собирает образ и проверяет `/healthz`.
3. Нажмите **Merge pull request** в PR.
4. После успешного `ci` на ветке `main` автоматически стартует
   **deploy-production**.
5. Если включены Required reviewers, в списке запусков появится статус
   *Waiting*. Откройте запуск → **Review deployments** → отметьте `production` →
   **Approve and deploy**.
6. Следите за шагами job `deploy`:
   - *Validate deployment configuration* — проверка переменных;
   - *Configure SSH trust* — запись ключа и known_hosts;
   - *Prepare backend release files* — копирование `compose.production.yml`,
     `Caddyfile` и скриптов деплоя на ВМ;
   - *Deploy backend to Yandex Cloud* — бэкап SQLite, запуск нового образа,
     health-check, авто-откат при неудаче;
   - *Build REG.RU frontend artifact* — сборка `index.html`, `runtime-config.js`, копирование favicon-набора из `app/static/`, `robots.txt` и `sitemap.xml`;
   - *Deploy frontend to REG.RU over SFTP* — загрузка статики сайта;
   - *Verify public deployment* — публичный smoke-тест API и сайта, включая
     `runtime-config.js` (`apiBaseUrl`, нет `demoLoginEnabled`,
     `yandexLoginEnabled` совпадает с `PRODUCTION_YANDEX_LOGIN_ENABLED`).

**Проверка.** Job `deploy` зеленый; на странице **Settings → Environments →
production** появилась запись деплоя со ссылкой на `PRODUCTION_FRONTEND_URL`.

## 7. Ручной запуск и откат через UI

Оба сценария выполняются кнопкой **Run workflow** без единой команды в терминале.

1. **Actions → deploy-production → Run workflow**.
2. Ветка: `main`.
3. Поле **image_sha**:
   - оставьте пустым, чтобы задеплоить текущий `main`;
   - укажите полный commit SHA предыдущего успешного релиза, чтобы откатиться.
     Образ с этим SHA должен существовать в GHCR — проверьте список тегов на
     странице пакета.
4. **Run workflow**, при необходимости снова **Approve and deploy**.

Workflow делает checkout указанного SHA, поэтому frontend пересобирается из того
же коммита: откат затрагивает и backend, и статику.

> Откат кода не откатывает базу. Публикации, созданные после предыдущего релиза,
> остаются: это данные пользователя. Восстановление SQLite — отдельная процедура,
> см. [deployment-guide.ru.md](deployment-guide.ru.md), раздел 11.

## 8. Где смотреть, что пошло не так

- **Actions → нужный запуск → job → шаг**: разверните упавший шаг, GitHub
  показывает stdout/stderr. Кнопка **Re-run failed jobs** перезапускает только
  упавшую часть.
- Ошибка на *Validate deployment configuration* — пустая или не-HTTPS переменная
  из шага 3.
- Ошибка `Permission denied (publickey)` на *Prepare backend release files* —
  неверный `YC_SSH_PRIVATE_KEY` или ключ не добавлен на ВМ.
- Ошибка на *Configure SSH trust* (`scripts/normalize_ssh_material.py`):
  - `error in libcrypto` — файл не разобрался (нет перевода строки, CR, ключ
    одной строкой, кавычки вокруг). Это workflow чинит сам. Если шаг всё равно
    красный и текст говорит, что ключ обрезан, вставьте файл целиком, со
    строками `BEGIN` и `END`.
  - `YC_SSH_PRIVATE_KEY is encrypted` — у ключа есть пароль. Уберите его
    (`ssh-keygen -p -N ""`) и вставьте ключ заново, либо задайте
    `YC_SSH_KEY_PASSPHRASE`. 16 октября 2026 после починки перевода строки
    OpenSSH написал `incorrect passphrase`: так он называет и пароль, и
    испорченное тело. Скрипт эти два случая различает и пароль вслепую больше
    не подставляет.
- Ошибка `Host key verification failed` — устаревший `*_SSH_KNOWN_HOSTS`
  (host key меняется при пересоздании ВМ).
- Ошибка `denied` при pull образа — не выдан Actions-доступ к пакету (шаг 5).
- Ошибка на *Deploy frontend to REG.RU over SFTP* — неверный `REG_RU_REMOTE_PATH`
  или у пользователя нет прав на запись в каталог сайта.
- Ошибка на *Verify public deployment* — backend поднялся, но публичный URL не
  отвечает: смотрите DNS, сертификат Caddy и раздел 14 сводного гайда.
  Строка `posts/latest returned no item` значит, что архив пуст и при этом
  задана `PRODUCTION_SMOKE_EXPECT_CONTENT=true`. Без этой переменной пустой
  архив в логе отмечен `posts/latest: empty archive` и выкладку не останавливает.
  Строка `a login POST with no Origin answered 401` значит, что в
  `/opt/signal-desk/.env` не `APP_ENV=production`: правило источника выключено,
  и смоук это ловит. Рядом должен быть `CORS_ALLOW_ORIGINS` с адресом сайта.
  Минимум остальных полей production — [deployment-guide.ru.md](deployment-guide.ru.md) §5.4.
  После правки `.env` контейнер нужно пересоздать, иначе процесс держит старые значения.

## Чеклист главы

- [ ] Actions включены, оба workflow видны.
- [ ] Environment `production` создан, деплой ограничен веткой `main`.
- [ ] Required reviewers включены.
- [ ] Четыре environment variables заполнены, ссылки на HTTPS без слэша в конце.
- [ ] Восемь environment secrets заполнены, host keys сверены.
- [ ] Actions-доступ к GHCR-пакету выдан.
- [ ] Первый деплой прошел, запись видна на странице environment.
- [ ] Ручной запуск с `image_sha` проверен как процедура отката.

## Официальные материалы

- Environments и правила защиты деплоя: <https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/control-deployments>
- Секреты и переменные окружения: <https://docs.github.com/en/actions/how-tos/security-for-github-actions/security-guides/using-secrets-in-github-actions>
- Управление доступом к packages: <https://docs.github.com/en/packages/learn-github-packages/configuring-a-packages-access-control-and-visibility>
- Ручной запуск workflow: <https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow>
