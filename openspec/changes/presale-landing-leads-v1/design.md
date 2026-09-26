# Design: presale-landing-leads-v1

Статус: предложение. На HEAD ветки `presale-landing` уже выполнены T1 (37a50bb, `Registry: U-1`),
T3 (19fa976: таблица `leads` с тремя индексами, десять методов `Database`,
`tests/snapshots/schema_v5.sql`, счётчик `leads` в `CHANGING`, абзац в `deployment-guide.ru.md` §11.2)
и T4 (bdaddb4: таблица `PAGES` в `scripts/build_frontend.py`). Приём заявок, страницы (в `app/static/`
нет `business/`, `privacy/`, `landing.*`), админские маршруты, retention и карточка кабинета — только
в плане; всё ниже — целевая картина, которую реализуют оставшиеся задачи `tasks.md`.

Дельта спеки содержит десять требований против девяти в плане сессии 2026-09-25 (§8): десятое —
«Уведомление о cookie и ссылка на политику на всём сайте» (D11, закрывает R-53); два названия
развёрнуты — «Согласие на обработку персональных данных в заявке» и «Уведомление администратора
о заявке». Содержание требований плану не противоречит.

## Что не меняется

Машина состояний материала (`draft_created → awaiting_moderation → approved | rejected | expired_sla →
published | skipped`), расписание будни/суббота/воскресенье, RU/EN-квота, поверхности и планировщик
не затрагиваются: заявка — не материал и через стол не проходит; `runtime_scheduler.py` не
правится. Приём заявок не зависит от дня недели; чистка сроков идёт тем же часовым проходом
`purge_if_due`, что чистит журнал безопасности.

## Модель угроз публичной формы

| Угроза | Мера |
|---|---|
| Спам, раздувание SQLite под общим замком | honeypot `website`; троттл по IP через журнал (`EVENT_LEAD_SUBMITTED`, все исходы, лимит `login_attempt_limit` за `login_attempt_window_minutes`); общий часовой потолок 60 **только по созданным строкам** (`leads_created_since`), при срабатывании — событие с `reason="hourly_ceiling"`; `Field(max_length)` на каждом поле; `request_body max_size 16KB` в Caddy на `/api/public/leads` |
| Перечисление заявок | всегда `202 {"status":"accepted"}` без идентификатора; honeypot и повтор отвечают тем же; чужой или неизвестный `lead_id` на админских маршрутах — `404 not_found` |
| Утечка персональных данных | ПДн только в `leads` и в письме; в `security_events.payload_json` — только `lead_id`; тема письма — константа; ничего в URL и логах |
| CSRF / чужой origin | `verify_browser_origin` как `Depends` на маршруте; лендинг на том же origin, CORS не меняется; 301 `www → apex` в панели REG.RU (проверяется вручную) |
| XSS в кабинете | строки заявок только через `securityRow`/`textContent`; тест запрещает `innerHTML` в `renderAdminLeads` и `landing.js` |
| Разрыв версий backend и статики | страницы при каждой загрузке спрашивают сервис (`GET /api/public/landing`, `leads_enabled`); `LEADS_ENABLED` на API закрывает **только** `POST`; `landing.js` при `404`/`405` показывает fallback-адрес — ни старая статика с новым API, ни наоборот не показывают форму, которая не примет |
| Неверные обещания | таблица формулировок в `tasks.md` (FAQ) и тест на запрещённые маркеры в разметке |
| Clickjacking / CSP на статике | `.htaccess` — после запуска: неверный файл кладёт весь сайт, SFTP не удаляет файлы |

## Решения

| # | Решение | Отклонено и почему |
|---|---|---|
| D1 | Адреса `/business/` (RU) и `/en/business/` (EN); политика — `/privacy/` и `/en/privacy/`, полные редакции на двух языках, при расхождении действует русская (до 2026-09-25 — русская с английским резюме) | `/pro/` путается с названием тарифа; замена `/` ломает canonical, hreflang, sitemap, smoke и снапшоты витрины; поддомен — второй сайт в ISPmanager, сертификат, второй origin в CORS |
| D2 | Приём — собственный `POST /api/public/leads` | внешняя форма — передача ПДн третьему лицу, нет бэкапа и кабинета; «только письмо» — сбой Postbox теряет заявку; уведомление в MAX/Telegram — необратимо, `app/surfaces/*` под правилом «сначала тест» |
| D3 | Таблица `leads` через `CREATE TABLE IF NOT EXISTS` в `init_schema`: аддитивно, шага в `MIGRATIONS` нет, `user_version` остаётся 4; снимок `tests/snapshots/schema_v5.sql`; счётчик `leads` в `CHANGING` вводящего релиза (`None → 0`), в `PRESERVED` — со следующего | `security_events` — чистится через 180 дней, санитайзер, виден всем через `scope=all`; `runtime_settings`/`account_settings` — одна строка на ключ; файл на диске — вне бэкапов |
| D4 | Выключатели приёма — только на сервисе: страница в кабинете (D14) и `LEADS_ENABLED` (по умолчанию `true`; `false` — жёсткое выключение оператора) → `404` только на `POST`; админские маршруты всегда под `admin_auth`. Статический флаг `leadsEnabled` (`PRODUCTION_LEADS_ENABLED` → `--leads-enabled`) снят 2026-09-25: по умолчанию `false`, он прятал форму, и кнопки «Оставить заявку» и «Записаться на пилот» вели к скрытому блоку | флаг сборки — третий выключатель, который надо держать в согласии с двумя другими, а страницы и так спрашивают сервис; без серверного выключателя форма живёт и умирает только деплоем; выключение админских маршрутов вместе с формой лишает доступа к собранным заявкам и удаления по запросу субъекта |
| D5 | Ответ `202 {"status":"accepted"}` без `lead_id` | `201` с идентификатором — клиенту не нужен, а перечислению помогает |
| D6 | Уведомление — синхронный SMTP после коммита строки, вне `db.lock`, на `LEADS_NOTIFY_EMAIL` (по умолчанию `ainewsdesk4u@gmail.com`, пусто → `admin_email`), `Reply-To` = e-mail заявителя; `EmailDeliveryError` глотается → `EVENT_EMAIL_SEND_FAILED`; при успехе `notified_at`; для дописанной заявки — не чаще раза в сутки; автоответа посетителю нет | `BackgroundTasks` — новый механизм без прецедента; автоответ — вектор рассылки на чужие адреса |
| D7 | Настройки — три: `LEADS_ENABLED`, `LEADS_NOTIFY_EMAIL`, `LEADS_RETENTION_DAYS=365` (`ge=30, le=3650`); троттл переиспользует `login_attempt_*`; оба `.env*.example` | отдельный `LEADS_RATE_LIMIT` — лишняя ручка |
| D8 | EN-версия обеих страниц сразу, из отдельного словаря `app/static/landing.i18n.js` (тот же построчный формат, `load_dictionary("en", source=…)`, в артефакт не выкладывается); переключатель RU/EN — тот же `.lang-btn`, что на витрине, но ссылками между двумя изданиями; выбор пишется под ключом витрины `ainewsdesk.language`, и страница при другом сохранённом выборе переходит на своё издание (`location.replace`, с запросом и якорем); ссылки на страницы сайта помечены `data-localized-href` и в английском издании ведут на `/en/…`; узел `data-i18n` — только текст без вложенных тегов | общий `i18n.js` раздувает словарь консоли и её тесты; перевод на месте, как у витрины, — страница без скрипта и робот видели бы только русский текст |
| D9 | Цены не публикуются; три тарифа из модели владельца: Пилот · Редакция · Агентство; суммы — ключи `landing.plan.<id>.price` (включаются одной правкой словаря). Допущение: пилот бесплатный, без карты; условия дальше — после пилота | цифры бизнес-плана — гипотеза под отменённую модель «инстанс на клиента», файл вне git |
| D10 | Кабинет: карточка `#adminLeadsCard` (admin-only) во вкладке «Доступ» — статусы, причина закрытия, заметка, «Удалить»; до неё администратор работает через JSON `/api/admin/leads` по playbook | отдельная вкладка — новая ветка `activateTab`; CSV через `Blob` — прецедента нет |
| D11 | Уведомление о cookie и Метрике на всём сайте: статичная плашка над футером на `/`, `/business/`, `/privacy/`; ссылка на политику в футере витрины; на лендинге Метрика с `clickmap:false, webvisor:false` | только на лендинге — R-53 остался бы открыт |
| D12 | Шрифты — те же Google Fonts, с честным абзацем в политике | self-hosted только на лендинге — два поведения одного сайта |
| D13 | Пункт очереди перед фичей (правило `CLAUDE.md`): U-1 — писатели модуля учётных записей без `db.lock`; с лендингом растёт публичная нагрузка на регистрацию. Новый писатель `insert_lead` строится по образцу `insert_security_event`, не `insert_account` | пропустить пункт — нарушение правила проекта; альтернатива п. 7 (Caddy `X-Robots-Tag`) — если нужна скорость |
| D14 | Переключатель страницы в кабинете администратора (решение владельца 2026-09-25): состояние в `runtime_settings` (`landing_enabled`, по умолчанию `false`), копия в памяти процесса; страницы спрашивают `GET /api/public/landing` при загрузке; выключенная страница уводит на ленту, приём закрыт | флаговый файл на REG.RU, который `.htaccess` проверяет, — ВМ пришлось бы держать SFTP-доступ к хостингу; лендинг с API-домена — другой origin, потеря SEO; скрывать страницу до ответа сервиса — задержка первой отрисовки для всех посетителей и «скрытый текст» для робота без JS |
| D15 | Форма — модальный диалог (решение владельца 2026-09-25): четыре поля — имя и электронная почта обязательны, фамилия и телефон нет; кнопка, открывшая диалог, задаёт `interest` (`other` или `pilot`) и заголовок; в строке `name` — имя и фамилия через пробел, `company` не заполняется, `message` хранит только повторные обращения; схема не меняется. Каждая принятая заявка — письмо на `LEADS_NOTIFY_EMAIL` | форма внизу страницы — кнопки были якорями на блок, который флаг сборки прятал; отдельные колонки имени и фамилии — изменение схемы ради одного письма; выбор интереса селектом — лишнее поле при двух кнопках |
| D16 | Частые вопросы — `<details>`/`<summary>`: нативно, с клавиатуры и без скрипта; все ответы свёрнуты при загрузке, свёрнутый ответ остаётся в документе и в FAQPage | аккордеон на скрипте с `aria-expanded` — код ради того, что браузер делает сам; эксклюзивный `name` у `<details>` — посетитель сравнивает два ответа |
| D17 | Вход «Для бизнеса» в шапке витрины (решение владельца 2026-09-26): ссылка `#topbarBusinessLink` между меткой ленты и языком, tonal-пилюля со стрелкой, та же вкладка, `data-localized-href`; скрыта, пока страница выключена, и в кабинете (`.topbar.is-moderator`); нажатие — цель Метрики `business_nav_click` с `placement`. Скрытая ссылка не отрисовывается (`[hidden]` → `display: none` для обеих ссылок витрины: авторский `display` перебивал атрибут, и ссылка футера оставалась видна при выключенной странице). Вид и раскладка — гайд §7.13 | только футер — под неделей постов, до него не доходят; баннер над лентой — сдвигает новости за первый экран телефона и читается как реклама; карточка в ленте — рвёт чтение и меняет узлы `#public-feed`, которые держит `tests/test_material_console_gates.py`; плавающая кнопка — закрывает текст (гайд §7.12) |
| D18 | «Открыть дайджест недели» ведёт на `/#digest` без `?week=`, а витрина читает такой адрес как «последний опубликованный дайджест» (`GET /api/public/digest/latest` → неделя дайджеста → карточка), после чего пишет в адрес `?week=…#digest` — ссылку на этот дайджест. Поиск якоря — только среди узлов ленты: `digest` — ещё и `id` скрытой вкладки дайджеста кабинета | неделя в ссылке — устаревает к следующему воскресенью; прежний `/#digest` открывал текущую неделю, где дайджеста нет до её воскресенья, и находил вкладку кабинета — переход молча не срабатывал; подмена ссылки скриптом лендинга — второй механизм, а старые ссылки `/#digest` остались бы сломанными |
| D19 | В блоке призыва «Начнём с пилота» — одна кнопка, filled «Записаться на пилот» (`interest=pilot`, решение владельца 2026-09-26); общая заявка «Оставить заявку» (`other`) остаётся в hero, пилот — под тарифами и внизу | две кнопки рядом открывали одну форму и заставляли выбирать между одинаковыми действиями; «Оставить заявку» внизу — расходится с заголовком блока, который обещает пилот |

## Почему не внешняя форма

Внешний конструктор форм получает персональные данные раньше нас: субъект даёт согласие третьему
лицу, текст согласия — не наш, заявки не попадают в ночной бэкап, удалить их по запросу субъекта из
кабинета нельзя. Собственный `POST` стоит дёшево: проверка origin, троттл через журнал, IP от
доверенного прокси, SMTP через Postbox — всё уже в коде регистрации (`auth_register` в
`app/api/accounts.py`); заявка — тот же образец с другой таблицей.

## Модель данных

`app/db.py`, `init_schema`, рядом с `security_events`:

```sql
CREATE TABLE IF NOT EXISTS leads (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  lead_id TEXT NOT NULL UNIQUE,                 -- uuid4().hex
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'new',           -- new|contacted|closed
  closed_reason TEXT,                            -- pilot_started|declined|no_response|spam
  admin_note TEXT,
  name TEXT NOT NULL, email TEXT NOT NULL, company TEXT, phone TEXT,
  interest TEXT, message TEXT,
  language TEXT NOT NULL DEFAULT 'ru', source_page TEXT,
  utm_json TEXT NOT NULL DEFAULT '{}',
  consent_version TEXT NOT NULL, consent_at TEXT NOT NULL,
  ip TEXT,                                       -- обнуляется через security_audit_retention_days
  status_changed_at TEXT, status_changed_by TEXT, notified_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_leads_created ON leads(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_leads_status ON leads(status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_leads_email ON leads(email, updated_at DESC);
```

`user_agent` в таблице нет — он в событии `lead_submitted` по `lead_id`. Методы `Database` (каждый
берёт `with self.lock` сам — образец `insert_security_event`, **не** `insert_account`): `insert_lead`,
`find_recent_lead_by_email(email, since)`, `append_lead_message(lead_id, text, at)`, `find_lead(lead_id)`,
`list_leads(limit, offset, status=None) -> (rows, total)` (образец `list_security_events`),
`update_lead_status(lead_id, status, closed_reason, admin_note, by)`, `mark_lead_notified(lead_id, at)`,
`delete_lead(lead_id)`, `delete_leads_before(cutoff)`, `clear_lead_ips_before(cutoff)`. Окно повтора
(`find_recent_lead_by_email`) и удаление по сроку (`delete_leads_before`) считаются по `updated_at` —
последнему касанию строки; обнуление `ip` (`clear_lead_ips_before`) — по `created_at`.

Машина состояний заявки: `new → contacted → closed` (причина — `pilot_started | declined |
no_response | spam`); переходы делает администратор через `PATCH`; повторная заявка того же контакта
в течение 7 дней возвращает `closed` в `new`. `status_changed_at`/`status_changed_by` пишутся при
каждом переходе.

## Контракт и порядок обработчика

Модуль `app/leads.py`: `LEAD_STATUSES`, `CLOSED_REASONS`, `INTERESTS = ("pilot", "editorial",
"agency", "other")`, `LEADS_HOURLY_CEILING = 60`, `DUPLICATE_WINDOW_DAYS = 7`, `serialize_lead`,
`notification_email(lead, settings) -> OutgoingEmail` (поля с метками, без управляющих символов,
`reply_to`). В `app/email_sender.py` — поле `reply_to` у `OutgoingEmail`, заголовок ставит
`SmtpEmailSender`. В `app/security_audit.py` — публичный `public_post_throttle(db, settings,
event_type, ip) -> int | None` (секунды `Retry-After` или `None`) рядом с `login_throttle_state`;
регистрация не трогается. Часовой потолок — `Database.leads_created_since(since) -> (count, oldest)`:
потолок считает строки `leads`, созданные за последний час (`now − 1 ч`); `Retry-After` — секунды до
выхода самой старой строки из окна. Роутер — фабрика `leads_router(settings, service, email_sender)` в
`app/api/leads.py` (как `accounts_router`; фикстура `email_outbox` подменяет
`app.moderation_api.resolve_email_sender` и продолжает работать), подключается в `build_app` после
`accounts_router`. `LeadRequest` — в `app/api/requests.py`.

Гейты порядка — `Depends` на маршруте, **не** внутри функции: тело разбирается до вызова обработчика,
и `422` опередил бы `404`/`403`. Порядок: `leads_intake_enabled` → `404`, пока приём закрыт
(`LEADS_ENABLED=false` или страница выключена);
`verify_browser_origin` → `403`. Имена без суффикса `_auth`; `_gate_map` в `tests/test_auth_matrix.py`
не считает их гейтами.

`POST /api/public/leads`, тело:

```json
{"first_name":"Анна","last_name":"Петрова","email":"anna@integrator.ru","phone":"+7 900 000-00-00",
 "interest":"pilot","language":"ru","source_page":"/business/",
 "utm":{"utm_source":"tg","utm_campaign":"presale-2026-10"},"consent":true,"consent_version":"2026-10-01","website":""}
```

Ответы: `202 {"status":"accepted"}`; `404`, пока приём закрыт; `403 {"detail":"origin is not allowed"}`;
`422` pydantic (клиент ветвится по статусу, новых кодов `ModerationError` и ключей `error.*` нет);
`429 {"detail":"too many requests; try again later"}` + `Retry-After`.

Лимиты: `first_name` 1..80, после обрезки пробелов и управляющих символов не пустое; `last_name`
≤ 80, пустое — `None`; `email` 3..320 + `field_validator`, зовущий `auth_accounts.normalize_email` и
превращающий `AccountError` в `ValueError`; `phone` ≤ 40 по `^[+0-9()\s-]{6,40}$`; `interest ∈
INTERESTS`, по умолчанию `other` (форма шлёт `other` или `pilot`); поля вне модели (`company`,
`message` прежней формы) игнорируются; `language ∈ {ru, en}`; `source_page`
≤ 120, начинается с `/`; `utm` ≤ 8 ключей `^utm_[a-z]{1,20}$`, значения ≤ 120, `utm_source` из
allow-list `{max, tg, email, direct, site}`; `consent: Literal[True]`; `consent_version`
`^\d{4}-\d{2}-\d{2}$` — хранится как прислал клиент, несовпадение с текущей версией политики не
отвергается (рассинхрон статики и API не должен терять заявки); `website: str = ""` ≤ 200 — **без
проверки пустоты** (непустое — ветка honeypot, не `422`).

Порядок обработчика: `client_ip`/`user_agent` → honeypot (`website` непустой →
`record_event(EVENT_LEAD_SUBMITTED, OUTCOME_DENIED, reason="honeypot")`, `202` без строки и письма) →
троттл по IP (все исходы) и часовой потолок (`leads_created_since`, только созданные строки) →
`429` → под замком: повтор e-mail за 7 дней → `append_lead_message` + `updated_at` + статус `new`,
если был `closed`, событие `OUTCOME_SUCCESS reason="merged"`; иначе `insert_lead` + событие
`reason="created"` с `payload={"lead_id": …}` → вне замка письмо (для `merged` — не чаще раза в
сутки) → `mark_lead_notified` или `EVENT_EMAIL_SEND_FAILED` → `202`. Сеть (SMTP) никогда не под
`db.lock`; индикатор ожидания на форме обязателен (SMTP длится до `smtp_timeout_seconds`).

Админские маршруты (`Depends(admin_auth)` на каждом; ops-токен отбивает `account_auth`; **не зависят
от `LEADS_ENABLED`**): `GET /api/admin/leads?status=new|contacted|closed|all&limit=50&offset=0` →
`{"items": […], "total", "limit", "offset"}`; `PATCH /api/admin/leads/{lead_id}` `{"status",
"closed_reason", "admin_note"}` → `{"item": …}` + `EVENT_LEAD_UPDATED` (`payload={lead_id, status,
closed_reason}`); `DELETE /api/admin/leads/{lead_id}` → `{"ok": true}` + `EVENT_LEAD_DELETED`.
Неизвестный `lead_id` → `404 not_found`. `/api/admin/leads` не входит в `OWNER_SCOPED_PREFIXES`
(`app.js`) — `?owner=` не добавляется, это верно.

Журнал: `EVENT_LEAD_SUBMITTED`, `EVENT_LEAD_UPDATED`, `EVENT_LEAD_DELETED` в `EVENT_TYPES` → `const
eventTypes` (`app.js`) и ключи `event.*` в обоих словарях `i18n.js` (`tests/test_security_ui.py`).

## Обработка сбоев

| Сбой | Поведение |
|---|---|
| SMTP недоступен или `EmailDeliveryError` | строка уже сохранена; `202`; `EVENT_EMAIL_SEND_FAILED`; `notified_at` пуст; сверка «строки = письма + `email_send_failed`» через сутки |
| Caddy отвечает `413` (тело > 16 KB) | ответ приходит без CORS-заголовков — для клиента это ветка «сетевая ошибка»: форма не очищается, показан адрес ящика |
| API отвечает `404`/`405` (приём закрыт или старый образ) | клиент считает форму выключенной и показывает в диалоге адрес ящика вместо формы |
| `429` | клиент показывает таймер из `Retry-After`, поля сохранены в `sessionStorage` |
| `422` | подсвечено поле, `aria-invalid` + `aria-describedby`, статус в регионе `aria-live="polite"` |
| Нет JS | кнопки заявки ведут к блоку призыва `#lead`, где `<noscript>` показывает адрес ящика; вопросы FAQ раскрываются без скрипта; плашка cookie остаётся видимой |
| Часовой потолок | `429`, событие `denied` с `reason="hourly_ceiling"`; фильтр журнала `hourly_ceiling` — сигнал спама; SmartCaptcha — только по факту |

## Флаги и порядок выпуска

Хостинг, DNS и TLS не меняются: `ainewsdesk.ru` → REG.RU, `api.ainewsdesk.ru` → Caddy/ACME.

- **R1** — пункт очереди (D13) → схема + рефакторинг сборки → деплой → на ВМ снимок счётчиков
  «до/после» (`deploy/db_counters.py … --compare`) → код 0, в «changed» `leads: None -> 0`; запись
  в `deployment-guide.ru.md` §11.2. Поведение прежнее, флагов ещё нет.
- **R2** — код заявок, страницы на двух языках, футер и плашка на витрине, retention → smoke →
  ручная проверка страниц в предпросмотре `?preview=1`. Страница выключена по умолчанию (D14),
  значит и приём закрыт; `.env` на ВМ: `LEADS_ENABLED` не задан (по умолчанию `true`),
  `LEADS_NOTIFY_EMAIL` не задан (по умолчанию `ainewsdesk4u@gmail.com`), `LEADS_RETENTION_DAYS=365`.
- **R3** — включение без деплоя: администратор включает страницу в кабинете, приём открывается
  вместе с ней. Предусловия: контакт оператора в политике, уведомления РКН, playbook. Карточка
  кабинета — R3 или следующий релиз.

Smoke (`deploy/smoke-test.sh`): `/business/` содержит `<html lang="ru">`, `id="leadForm"`,
`hreflang="en" href="$FRONTEND_URL/en/business/"`; `/en/business/` и `/en/privacy/` — `lang="en"`;
`/privacy/` — `data-policy-version` и hreflang на `/en/privacy/`; `/landing.js` содержит `leadForm`;
`sitemap.xml` содержит `<loc>$FRONTEND_URL/business/</loc>`; `POST $API/api/public/leads` без
`Origin` с полным валидным телом (поля формы) → `403`, если сервис сообщает приём открытым, `404` —
если закрытым; с `Origin: $FRONTEND_URL` и заполненным honeypot → `202` (строки нет — безопасная
живая проба).

Откат: `LEADS_ENABLED=false` + перезапуск API → `404` на `POST`, админские маршруты живы; статика —
деплой предыдущего SHA с оговоркой: SFTP не удаляет файлы, осиротевшие `/business/`, `/privacy/`
и их английские издания остаются и форма бьёт в API (`404`/`405` → fallback-адрес); `sftp … rm` — единственное допустимое
ручное действие, записывается в журнал. Backend — `deploy/rollback-backend.sh`: таблица аддитивна,
старый образ её не видит.

## Сборка статики: таблица страниц и два гейта

`scripts/build_frontend.py`: `Page(source, assets, english, head_replacements, dictionary, graph)`;
`PAGES = (index.html → en/index.html, ("styles.css", "i18n.js", "app.js"), EN_HEAD_REPLACEMENTS,
i18n.js), (business/index.html → en/business/index.html, ("styles.css", "landing.css", "landing.js"),
edition_head_replacements("landing", "business/"), landing.i18n.js, graph), (privacy/index.html →
en/privacy/index.html, те же ассеты, edition_head_replacements("privacy", "privacy/"),
landing.i18n.js)`; `build_english_document(html, replacements=…, dictionary_source=…)` с прежними
значениями по умолчанию переводит голову и тело и переводит помеченные `data-localized-href` ссылки
на `/en/…` (`localize_links`); `DOCUMENT_ASSETS` = объединение `page.assets` всех страниц (контракт
`no-store` для `web.py`), штамп `?v=` — по `page.assets` каждой страницы; копирование с
`mkdir(parents=True)`; цикл подмены site URL — по `PAGES` + `robots.txt`, `sitemap.xml`,
`llms.txt`; `runtime-config.js` флага формы не несёт. `STATIC_ASSETS` += `landing.css`,
`landing.js`, `og-business.png`, `llms.txt`, `business/index.html`, `privacy/index.html`.

Рефакторинг идёт отдельным коммитом с одной страницей в таблице (артефакт побайтово прежний) и
задевает два гейта, которые переписываются по `PAGES` в том же коммите:
`tests/test_frontend_gates.py::test_the_four_static_asset_lists_agree` (равенство `DOCUMENT_ASSETS`
сборки и `web.py`) и `::test_the_built_documents_carry_stamped_references` (обходит
`DOCUMENT_ASSETS` по `index.html`).

`web.py`: `DOCUMENT_ASSETS` += `landing.css`, `landing.js`; `BRAND_ASSETS` += `og-business.png`;
маршруты `/business`, `/business/`, `/en/business`, `/en/business/`, `/privacy`, `/privacy/`,
`/en/privacy`, `/en/privacy/` отдают исходный RU-документ, как `/en`; `/runtime-config.js` флага формы
не несёт.

## JSON-LD при сборке

Один `@graph`, генерируется из словаря при сборке: плейсхолдер
`<script type="application/ld+json" data-build="landing-graph"></script>`, функция
`render_landing_graph(language, table)`. Узлы: `Organization` с `@id https://ainewsdesk.ru/#organization`,
`contactPoint` (ainewsdesk4u@gmail.com), `sameAs` (канал MAX); `Service` (`provider` → `@id`, `areaServed: RU`,
`offers: {"@type": "Offer", "availability": "https://schema.org/PreOrder", "url": "…/business/#lead"}`
без цены); `FAQPage` из
ключей `landing.faq.*`; `WebPage` (`inLanguage`, `datePublished`, `dateModified` при сборке);
`BreadcrumbList`. На `/` к существующему `WebSite` добавляется `"publisher": {"@id": …}` (правка
`index.html` побайтово, CRLF). Ручной копии графа нет: текст FAQ в графе равен видимому вопросу и
ответу раскрывающегося блока, это проверяет тест сборки.

## Ограничение i18n лендинга

`translate_markup` переводит атрибуты (`data-i18n-aria/alt/placeholder`), а на узле с вложенными
тегами заменяет только фрагмент до первого `<`. Отсюда правило: узел `data-i18n` — листовой, только
текст без вложенных тегов; ссылка внутри абзаца — отдельный узел со своим ключом. Тест сборки
запрещает вложенные теги в узлах `data-i18n` лендинга и политики и проверяет паритет ключей ru/en в
`landing.i18n.js` и `data-i18n ⊆ словарь`; политика — ключи `privacy.*`, абзац со ссылкой `mailto:`
разрезан на текст и ссылку. Английская голова каждой страницы — `edition_head_replacements(prefix,
path)` из ключей `<prefix>.meta.*`, каждый якорь обязан найтись.

## Сроки хранения и состав персональных данных

| Где | Что | Сколько |
|---|---|---|
| `leads` | имя и фамилия (колонка `name`), e-mail, телефон, кнопка (`interest`), повторные обращения (`message`), язык, страница, UTM, версия и момент согласия | `LEADS_RETENTION_DAYS` (365 по умолчанию, `30…3650`) или до удаления по запросу субъекта из кабинета |
| `leads.ip` | IP заявителя | `security_audit_retention_days` (180 дней), затем `NULL` — строка остаётся |
| `security_events` | событие `lead_submitted`/`lead_updated`/`lead_deleted`: `lead_id`, IP, user-agent, исход, причина | 180 дней, как весь журнал; e-mail и имени в `payload_json` нет |
| письмо на `LEADS_NOTIFY_EMAIL` (ainewsdesk4u@gmail.com, Gmail — Google LLC, США: трансграничная передача) | поля заявки с метками, `Reply-To` заявителя; тема — константа | по политике почтового ящика продаж; на личную почту не пересылается |
| `sessionStorage` браузера | черновик полей до `202` | до закрытия вкладки |
| `localStorage` браузера | `ainewsdesk.cookieNotice` — факт закрытия плашки | пока пользователь не очистит |
| Яндекс.Метрика | cookie счётчика; на лендинге без `clickmap` и `webvisor` | по политике Яндекса; описано в `/privacy/` |

Оба срока применяет `purge_if_due` (`app/security_audit.py`) в том же часовом проходе, что чистит
журнал: `delete_leads_before(now − leads_retention_days)` и
`clear_lead_ips_before(now − security_audit_retention_days)`. Политика `/privacy/` называет те же
сроки: контакты — 12 месяцев или до отзыва согласия, IP и журнал — 180 дней; запись и хранение в РФ
(Yandex Cloud, REG.RU, Postbox); переписка по заявкам — через Gmail оператора (Google LLC, США), то
есть трансграничная передача на основании согласия из формы; третьи лица — Яндекс (Метрика), Google
(Gmail); внешние ресурсы — Google Fonts. Оператор — физическое лицо; имя на сайте не публикуется
(решение владельца 2026-09-25), контакт — ainewsdesk4u@gmail.com.

## Схема без миграции: `user_version` остаётся 4

Таблица создаётся через `CREATE TABLE IF NOT EXISTS` в `init_schema`; шага в `MIGRATIONS` нет,
`PRAGMA user_version` остаётся 4. Снимок `tests/snapshots/schema_v5.sql` — новый файл того же
коммита (`CURRENT = "schema_v5.sql"` в `tests/test_schema_snapshot.py`, в докстринге — «аддитивно,
`user_version` не менялся»). Счётчик `leads` в `deploy/db_counters.py` идёт сначала в `CHANGING`
(`_value` даёт `None` для отсутствующей таблицы, `compare` считает любую разницу в `PRESERVED`
потерей — иначе первый же деплой упал бы на `None -> 0`); в `PRESERVED` он переносится следующим
релизом. Правило владельца о снимке счётчиков «до/после» при любом изменении схемы применяется
и здесь (`deployment-guide.ru.md` §11.1–11.2). Откат образа — `deploy/rollback-backend.sh`: старый
код таблицу не видит и не трогает.

## Переключатель страницы (D14)

Страница статическая: её файлы выкладывает деплой, и сервис не может их снять. Поэтому сервис хранит
не страницу, а решение о ней. Строка `landing_enabled` в `runtime_settings` — без изменения схемы;
`app/landing.py` держит её копию в памяти, потому что `GET /api/public/landing` читают все страницы
сайта на каждом показе и ответ не должен ждать `db.lock` за чужой записью. Единственный писатель —
`PUT /api/admin/landing`: пишет строку под замком, затем заменяет копию; процесс один (одна реплика),
поэтому копия не расходится со строкой. По умолчанию страница выключена: её запускают решением, а не
деплоем.

| Кто | Что делает |
|---|---|
| `landing.js` на `/business/` и `/en/business/` (`main[data-landing-page]`) | выключено → `location.replace` на `/` или `/en/`; с `?preview=1` — остаётся и показывает плашку `#landingPreview`; `leads_enabled=false` → диалог заявки показывает адрес почты вместо формы |
| `landing.js` на `/privacy/` и `/en/privacy/` | показывает ссылки `[data-landing-link]`, только если страница включена |
| `app.js` на витрине | показывает `#topbarBusinessLink` (шапка, D17) и `#footerBusinessLink`, только если страница включена; в кабинете администратора — карточка `#adminLandingCard` с переключателем `md-switch` |
| `POST /api/public/leads` | `404`, пока закрыт: `LEADS_ENABLED=false` или страница выключена |

Приём открыт, когда выполнены два условия: страница включена — решение администратора, и
`LEADS_ENABLED` на сервере не выключен — жёсткий выключатель оператора. Оба живут на сервисе, и
страницы читают их ответом `GET /api/public/landing`; третьего выключателя в сборке нет (D4).

Выключение мягкое, это переключатель публикации, а не контроль доступа:

- HTML страницы остаётся на хостинге; браузер без JavaScript и робот без JS видят её;
- недоступный сервис оставляет страницу как есть — продающая страница не падает вместе с API;
- `sitemap.xml` и `llms.txt` по-прежнему называют `/business/`;
- выключенный посетитель на долю секунды видит страницу до ответа сервиса.

Снять страницу совсем — деплой без её файлов или перенаправление в панели ISPmanager
(`docs/deployment/deployment-guide.ru.md` §7.1).
