# REG.RU + ISPmanager: домен `ainewsdesk.ru`

Здесь описано все, что оператор делает для production-домена `ainewsdesk.ru`:
DNS-запись API, HTTPS для статики, доступы SFTP и проверка выложенного frontend.
Панель хостинга — **ISPmanager 6**. Почти все шаги через UI; терминал нужен для
DNS-проверки и пробного SFTP.

Итог главы: `https://ainewsdesk.ru` отдает статику по HTTPS,
`https://api.ainewsdesk.ru` указывает на Yandex Cloud ВМ, а GitHub Actions умеет
загружать файлы по SFTP.

---

## 0. Схема имен

| Имя | Куда указывает | Что отдает |
|---|---|---|
| `ainewsdesk.ru` | хостинг REG.RU (ISPmanager) | frontend, favicon, `robots.txt`, `sitemap.xml` |
| `api.ainewsdesk.ru` | статический IP ВМ Yandex Cloud | FastAPI за Caddy |

Соседние имена одного домена нужны для cookie-сессии модератора в режиме
`SameSite=lax`. Если API вынести на несвязанный домен, потребуется
`SameSite=none`, и браузеры с блокировкой сторонних cookie не пустят модератора
в кабинет.

NS домена должны быть хостинговыми REG.RU (типично `ns1.hosting.reg.ru` и
`ns2.hosting.reg.ru`). Тогда зона правится в ISPmanager, а не в отдельном
редакторе «свободной» DNS-зоны карточки домена.

---

## 1. Найдите домен и услугу хостинга

1. Войдите в личный кабинет <https://www.reg.ru/user/account>.
2. Раздел **Домены и услуги**.
3. Найдите домен **`ainewsdesk.ru`** и услугу хостинга с панелью ISPmanager.
4. Убедитесь, что домен активен и не истекает в ближайшие дни, а хостинг имеет
   статус «Активна».
5. Откройте карточку домена → блок **DNS-серверы и управление зоной**: должны
   быть `ns1.hosting.reg.ru` и `ns2.hosting.reg.ru` (или аналог hosting NS
   REG.RU). Если стоят другие NS — зона в ISPmanager на публичный DNS не влияет.

**Проверка.** В списке услуг видны и домен `ainewsdesk.ru`, и активный хостинг;
NS — hosting.reg.ru.

---

## 2. Создайте DNS-запись для API в ISPmanager

Запись `api` создаётся в панели хостинга, потому что NS указывают на hosting.

1. В карточке услуги хостинга нажмите **Панель управления** — откроется
   ISPmanager 6.
2. В левом меню: **Управление DNS**.
3. В списке зон откройте **`ainewsdesk.ru`** (кнопка управления записями /
   переход в зону).
4. Откроется **Управление записями домена — ainewsdesk.ru**. Нажмите
   **+ Создать запись**.
5. Заполните форму:
   - **Имя**: `api` (не `api.ainewsdesk.ru` целиком — панель допишет зону сама;
     в списке запись может отображаться как `api.ainewsdesk.ru.`);
   - **TTL**: `300` на время настройки (позже можно вернуть `3600`);
   - **Тип**: `A (адрес Internet v4)`;
   - **IP-адрес**: публичный IPv4 ВМ из
     [01-yandex-cloud.ru.md](01-yandex-cloud.ru.md) — не `192.168.*` и не IP
     хостинга REG.RU (`31.31.*` и т.п.).
6. Нажмите **Создать**.
7. В той же таблице убедитесь, что записи `ainewsdesk.ru.` и `www.ainewsdesk.ru.`
   типа `A` указывают на IP хостинга (их обычно создаёт REG.RU при привязке
   домена). Их не меняйте под IP ВМ.

**Проверка.** С локальной машины (PowerShell или другой терминал):

```powershell
nslookup api.ainewsdesk.ru ns1.hosting.reg.ru
```

Должен вернуться IP вашей ВМ. Эта проверка идёт к authoritative NS и не зависит
от кэша домашнего роутера.

Затем обычный резолвер:

```powershell
nslookup api.ainewsdesk.ru
```

Если тут `Non-existent domain`, а запрос к `ns1.hosting.reg.ru` уже отдаёт IP —
подождите 5–30 минут и при необходимости выполните `ipconfig /flushdns`.

Пока DNS не разошёлся, Caddy на ВМ не сможет выпустить TLS для
`api.ainewsdesk.ru` — частая причина «сайт есть, API не открывается».

> Не создавайте для `api` запись CNAME на домен хостинга и не включайте для него
> прокси/защиту, подменяющую IP: ACME-проверка Let's Encrypt должна попадать
> прямо на порт 80 вашей ВМ.

---

## 3. Сайт и HTTPS в ISPmanager

1. В ISPmanager откройте **Сайты** (Sites).
2. Убедитесь, что в списке есть **`ainewsdesk.ru`**. Если нет — создайте сайт,
   указав домен `ainewsdesk.ru` и корневой каталог (document root).
3. Раздел **SSL-сертификаты**: выпустите бесплатный Let's Encrypt для
   `ainewsdesk.ru` (и `www.ainewsdesk.ru`, если используется).
4. В настройках сайта включите **перенаправление на HTTPS** (redirect HTTP→HTTPS).

**Проверка.** `https://ainewsdesk.ru` открывается без предупреждения о
сертификате; `http://ainewsdesk.ru` редиректится на `https://`.

> Смешанный контент недопустим: страница по HTTPS, обращающаяся к API по HTTP,
> будет заблокирована браузером. В GitHub variable `PRODUCTION_API_BASE_URL`
> всегда указывайте `https://api.ainewsdesk.ru`.

---

## 4. Получите доступы SFTP

1. Вернитесь в личный кабинет REG.RU → карточка услуги хостинга → **Пароли и
   доступы** (или **Инструкция по доступам**; те же данные приходят в письме о
   создании услуги).
2. Запишите:
   - хост SFTP (обычно вида `serverNNN.hosting.reg.ru`);
   - порт — как правило `22`;
   - имя пользователя;
   - пароль (при необходимости смените его в том же разделе).
3. В ISPmanager при необходимости создайте отдельного FTP/SFTP-пользователя с
   доступом только к каталогу сайта: раздел пользователей FTP / **Создать**.
   Для CI лучше отдельный пользователь с правами на один каталог.

**Проверка.**

```powershell
sftp -P 22 <user>@<host>
```

Подключение должно завершиться приглашением `sftp>`. Используйте именно SFTP;
незашифрованный FTP для деплоя не годится.

---

## 5. Определите точный путь до каталога сайта

Это значение попадёт в GitHub variable `REG_RU_REMOTE_PATH`. Ошибка здесь —
самая частая причина падения шага SFTP-деплоя.

1. В ISPmanager откройте **Менеджер файлов** (или карточку сайта → путь к
   корневому каталогу).
2. Дойдите до каталога, из которого отдаётся `ainewsdesk.ru`. На shared-хостинге
   REG.RU с ISPmanager типичный вид:
   `/var/www/<пользователь>/data/www/ainewsdesk.ru`.
3. Скопируйте путь **целиком, как он показан в панели**, и запишите его.
4. Проверьте права SFTP-пользователя из шага 4: создайте в этом каталоге
   тестовый файл и удалите его.

**Проверка.** В `sftp` команда `cd <путь>` не выдаёт `No such file`.

---

## 6. Что именно загружает CI

GitHub Actions кладёт в каталог сайта frontend-артефакт:

| Файл | Содержимое |
|---|---|
| `index.html` | публичная лента AI News Desk и кабинет модератора |
| `runtime-config.js` | `apiBaseUrl` = `https://api.ainewsdesk.ru`, без `demoLoginEnabled`; `yandexLoginEnabled` = значение `PRODUCTION_YANDEX_LOGIN_ENABLED` (должно совпадать с `YANDEX_OAUTH_ENABLED` на API); флага формы заявок здесь нет — страницы спрашивают API |
| `favicon.ico` | ICO со слоем 32×32 |
| `apple-touch-icon.png` | 180×180, непрозрачный, домашний экран iOS |
| `icon-192.png` | 192×192 PNG; первый `rel="icon"` для Google/Яндекс (сторона кратна 48) |
| `icon-512.png` | 512×512 PNG; PWA и Open Graph |
| `site.webmanifest` | имя **AI News Desk**, theme-color `#f4f1ea` |
| `robots.txt` | разрешает обход публичного сайта и указывает sitemap |
| `sitemap.xml` | канонические URL главной, `/business/`, `/en/business/`, `/privacy/` и `/en/privacy/` с hreflang |
| `business/index.html`, `en/business/index.html` | страница предложения «Для бизнеса» и её английское издание (`presale-landing-leads-v1`) |
| `privacy/index.html`, `en/privacy/index.html` | политика обработки персональных данных и её английское издание |
| `landing.css`, `landing.js` | стиль и скрипт страниц предложения и политики (кабинет их не грузит) |
| `og-business.png` | превью ссылки 1200×630 для мессенджеров и соцсетей |
| `llms.txt` | краткая справка о сервисе для ИИ-краулеров |
| `news/.htaccess`, `digest/.htaccess` | одно правило `mod_rewrite` в каждом: `https://ainewsdesk.ru/news/<slug>` и `/digest/<key>` отвечают `302` на тот же путь `https://api.ainewsdesk.ru` (`channel-showcase-v1`, D10). Ссылка «Читать полностью» в постах модераторов называет `PUBLIC_SITE_BASE_URL`, а страницы материала живут на API; когда это этот сайт, без правила хостинг отвечает `404` (проверка координатора серии 2026-09-27; на проде это сайт — ссылка из поста модератора в MAX открывала несуществующую страницу, сообщение владельца 2026-09-28). Собираются из `--api-base-url`, действуют только в своём каталоге, директивы внутри `<IfModule>`: хостинг без `mod_rewrite` отвечает прежним `404`, а не `500`. Если хостинг `.htaccess` не исполняет, smoke-тест пишет `WARN`, деплой не падает |
| `c/index.html`, `channel-showcase.js` | витрина канала модератора (`channel-showcase-v1`): что вышло в одном его канале MAX или Telegram, по ссылке с токеном, по неделям и с «Поделиться» на карточках (`channel-showcase-weeks-v1`); неделя, на которую перешёл читатель, — в запросе адреса (`?week=`), правило `c/.htaccess` его не трогает. Адрес `https://ainewsdesk.ru/c/#<имя>/<токен>` (по умолчанию) или `/c/<имя>/<токен>` — форму выбирает `CHANNEL_SHOWCASE_ADDRESSING` на ВМ (`deployment-guide.ru.md` §13); страница читает обе. Закрыта от поиска и Referer, не в `sitemap.xml`, `robots.txt` не трогает; кабинетного `app.js` не грузит; только на русском |
| `c/.htaccess` | действует только в `/c/`, каждая директива внутри `<IfModule>`. `mod_headers`: `X-Robots-Tag: noindex, nofollow`, `Referrer-Policy: no-referrer`, `Cache-Control: no-cache` для документа — в любой форме адреса. `mod_rewrite`: адрес пути `/c/<имя>/<токен>` получает страницу `/c/index.html`; при форме с решёткой браузер спрашивает только `/c/`, и правило ничего не делает. Не собирается из аргументов, а копируется из `app/static/c/.htaccess`: правится только в репозитории. Хостинг правило пути не исполнил — smoke-тест пишет `WARN`, адрес остаётся с решёткой; `/c/` ответил `403` или `500` — smoke-тест падает, порядок — §7 п. 10 |

Ничего вручную загружать не нужно. Не редактируйте эти файлы в менеджере файлов:
следующий деплой перезапишет правки. Все изменения вносятся в репозиторий.

Если в ISPmanager можно задать заголовки для файлов, укажите для `index.html` и
`runtime-config.js` значение `Cache-Control: no-cache` или короткий TTL — иначе
после деплоя пользователи будут видеть старую версию сайта. Favicon можно кэшировать дольше.

---

## 7. Проверьте результат деплоя

После успешного запуска `deploy-production` (см. [02-github.ru.md](02-github.ru.md)):

1. В ISPmanager → **Менеджер файлов**: у `index.html`, `runtime-config.js`,
   `robots.txt`, `sitemap.xml` и `icon-192.png` свежие дата и время.
2. Откройте `https://ainewsdesk.ru` в приватном окне браузера.
3. DevTools (F12) → **Console**: не должно быть ошибок CORS и mixed content.
4. Вкладка **Network**: запросы `/api/public/...` уходят на
   `https://api.ainewsdesk.ru`, а не на `ainewsdesk.ru`.
5. В шапке нет полей логина. Кнопки **Демо-вход** / **Use demo** не должно быть:
   демо-вход удалён из кабинета; если включён Yandex ID, артефакт собирается
   с флагом `--yandex-login-enabled`, иначе кнопка входа не появится.
6. На вкладке браузера отображается favicon сигнала, не иконка по умолчанию.
   `https://ainewsdesk.ru/icon-192.png` и `https://ainewsdesk.ru/favicon.ico`
   возвращают `200 OK` без редиректа. В исходнике главной первым `rel="icon"`
   стоит PNG 192×192 — Google не показывает SVG в сниппете.
7. `https://ainewsdesk.ru/robots.txt` возвращает `200 OK` и строку
   `Sitemap: https://ainewsdesk.ru/sitemap.xml`.
8. `https://ainewsdesk.ru/sitemap.xml` возвращает `200 OK` и содержит
   `<loc>https://ainewsdesk.ru/</loc>`.
9. `curl -sI https://ainewsdesk.ru/news/probe` отвечает `302` с
   `Location: https://api.ainewsdesk.ru/news/probe`, и так же `/digest/probe` (сама страница
   `probe` на API — `404`, это нормально). Прежний `404` сайта означает, что хостинг не исполнил
   `news/.htaccess` — ссылки из постов модераторов, называющие домен сайта, не открываются (§6).
10. Витрина канала (§6): `curl -s https://ainewsdesk.ru/c/ | grep -c 'noindex, nofollow'` → `1`;
    `curl -sI https://ainewsdesk.ru/c/` → `200`, при исполненном `c/.htaccess` — с
    `X-Robots-Tag: noindex, nofollow` и `Referrer-Policy: no-referrer` (без них мета-теги страницы
    говорят то же, smoke-тест пишет `WARN`). `https://ainewsdesk.ru/` и `/business/` по-прежнему `200`:
    файл действует только в `/c/`. Если `/c/` отвечает `403` или `500` — хостинг запрещает директиву
    `c/.htaccess` (например, `mod_rewrite` без `FollowSymLinks`): витрина недоступна в любой форме
    адреса. Исправление — коммит, убирающий блок из `app/static/c/.htaccess` (сначала `mod_rewrite`), и
    повторный деплой; до него адрес остаётся с решёткой. Руками файл на хостинге не правят (§6).
11. Форма пути (проверка P-2, `deployment-guide.ru.md` §13): в логе шага `Verify public deployment`
    строка `site /c/: the path form of a showcase address opens the page`, и
    `curl -s https://ainewsdesk.ru/c/p2-probe/p2probe000000000000000 | grep -c 'id="showcaseFeed"'` → `1`.
    `WARN` вместо неё — хостинг правило пути не исполняет; ничего делать не нужно, адрес остаётся с
    решёткой.

Функциональная приёмка кабинета — в [05-acceptance-ui.ru.md](05-acceptance-ui.ru.md).

---

## 8. Подключите Яндекс Вебмастер

Код и деплой делают сайт доступным для робота, но не регистрируют его в
поисковой системе автоматически.

1. Добавьте `https://ainewsdesk.ru` в
   [Яндекс Вебмастер](https://webmaster.yandex.ru/).
2. Подтвердите права через существующий счётчик Яндекс Метрики или предложенный
   Вебмастером HTML/meta-способ.
3. В разделе **Индексирование → Файлы Sitemap** добавьте
   `https://ainewsdesk.ru/sitemap.xml`.
4. В разделе **Индексирование → Переобход страниц** отправьте
   `https://ainewsdesk.ru/` и `https://ainewsdesk.ru/business/`.
5. В **Оптимизация сайта → Диагностика** проверьте статус фавиконки
   («Всё в порядке»). Если в выдаче глобус, робот ещё не скачал PNG:
   после успешного деплоя подождите до двух недель или повторите переобход.
   Google Search игнорирует SVG; для сниппета нужен `/icon-192.png`
   (192×192, сторона кратна 48).
6. Если используется `www.ainewsdesk.ru`, настройте постоянный редирект на
   канонический `https://ainewsdesk.ru/` (со страницами предложения это обязательно:
   `CORS_ALLOW_ORIGINS` называет только apex, и форма заявки с `www` не отправится). Иконка на `http`/`www` должна
   совпадать с каноническим доменом, иначе в сниппет может попасть
   favicon хостинга.

Stage 1 имеет одну клиентскую HTML-страницу, поэтому sitemap содержит только
корень сайта. Отдельные публикации появятся в индексе как самостоятельные
страницы только после реализации стабильных URL с SSR или пререндерингом.

---

## Чеклист главы

- [ ] Домен `ainewsdesk.ru` активен, хостинг активен, NS = hosting.reg.ru.
- [ ] В ISPmanager → **Управление DNS** есть `A`-запись `api` → IP ВМ.
- [ ] `nslookup api.ainewsdesk.ru ns1.hosting.reg.ru` возвращает IP ВМ.
- [ ] Сайт `ainewsdesk.ru` есть в **Сайты**, Let's Encrypt выпущен, HTTPS-редирект включён.
- [ ] SFTP-доступ проверен ручным подключением.
- [ ] Точный путь каталога сайта записан в `REG_RU_REMOTE_PATH`.
- [ ] После деплоя frontend-файлы обновились, консоль браузера чистая.
- [ ] `robots.txt` и `sitemap.xml` доступны с `200 OK`.
- [ ] `icon-192.png` и `favicon.ico` отвечают `200 OK`; во вкладке виден сигнал.
- [ ] `/c/` отвечает `200` с `noindex, nofollow`; итог проверки формы пути (§7 п. 11) записан в журнал реестра.
- [ ] Сайт подтверждён в Яндекс Вебмастере, sitemap добавлен, главная отправлена на переобход.

---

## Официальные материалы

- Протокол SFTP в REG.RU: <https://help.reg.ru/support/hosting/dostupy-i-podklyucheniye-panel-upravleniya-ftp-ssh/protokol-peredachi-dannykh-sftp>
- Управление DNS-зоной домена: <https://help.reg.ru/support/dns/upravleniye-dns-zonoy>
- Бесплатный SSL-сертификат для сайта: <https://help.reg.ru/support/ssl-sertifikaty>
- Favicon в Google Search: <https://developers.google.com/search/docs/appearance/favicon-in-search>
- Favicon в Яндекс Вебмастере: <https://yandex.ru/support/webmaster/ru/search-results/favicon>
