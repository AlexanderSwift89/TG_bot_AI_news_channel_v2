# Change Proposal: presale-landing-leads-v1

## Почему

Этап «Платформа» закрыт по шлюзам G-0…G-3 (2026-09-24, PR #16). Владелец открывает монетизацию.
Первый шаг — предпродажа: публичная страница о возможностях сервиса плюс сбор заявок. Оплаты нет:
онлайн-оплата, BYOK и рабочие пространства переданы дальше (`docs/platform/00-registry.md`).

Сегодня `ainewsdesk.ru` — один документ `app/static/index.html`: витрина администратора и кабинет.
В коде нет ни тарифов, ни заявок, ни политики обработки персональных данных, ни согласия;
Яндекс.Метрика с `clickmap:true` работает без уведомления посетителя (находка R-53).

Решения владельца 2026-09-25 (решение 12 в `openspec/specs/product-decisions.md`):

- размещение — отдельная страница на том же домене; витрина остаётся на `/`, с неё ссылка «Для бизнеса»;
- цены — тарифы без цен, «по запросу»;
- языки — RU и EN сразу;
- оператор персональных данных — самозанятый / физическое лицо; форма — минимум полей;
- оффер — линия публикаций на общей платформе: учётная запись модератора со столом, планом тем,
  временем выхода, лимитом в рублях и своими каналами;
- каналы — MAX работает; Telegram и Дзен — «готово к подключению по запросу»;
- тематика — любая ниша как обещание. Ниша ИИ зашита в код (`AI_DOMAIN_TERMS`, роль в промптах,
  общие `RSS_URLS`); формулировка на странице — «настраиваем под вашу отрасль при подключении»;
  до первого клиента не-ИИ ниши нужен отдельный этап «ниша и источники владельца» — non-goal здесь;
- Метрика / cookie — одна политика и одно уведомление на весь сайт, включая витрину и кабинет.

## Что меняется

- **Лендинг** `/business/` (RU) и `/en/business/` (EN) — второй документ статики
  `app/static/business/index.html`, собирается тем же `scripts/build_frontend.py` из одного источника;
  английская версия — из отдельного словаря `app/static/landing.i18n.js`. Блоки: оффер, определение
  сервиса, для кого, как это работает, что получает редакция, доказательство, сравнение,
  предварительные тарифы без цен (Пилот · Редакция · Агентство), честные границы, FAQ из восьми
  вопросов в раскрывающихся блоках, блок призыва, футер; кнопки «Оставить заявку» и «Записаться на
  пилот» открывают форму заявки в диалоге; переключатель RU/EN — как на витрине, выбор языка общий
  для сайта. JSON-LD (`Organization`, `Service` с `PreOrder`, `FAQPage`, `WebPage`,
  `BreadcrumbList`) генерируется при сборке из словаря. Добавляются `llms.txt`, OG-изображение,
  адреса страниц и их английских изданий в `sitemap.xml`, ссылки «Для бизнеса» и «Политика» в
  футере витрины — на издание выбранного языка.
- **Политика** `/privacy/` и `/en/privacy/` — полные редакции на двух языках из того же словаря
  (при расхождении действует русская): оператор, цели, состав, основание, сроки, третьи лица, права
  субъекта, история редакций; дата версии политики равна `consent_version` формы
  (`data-policy-version`).
- **Приём заявки** `POST /api/public/leads` (`app/api/leads.py`, `app/leads.py`, `LeadRequest` в
  `app/api/requests.py`): четыре поля — `first_name` и `email` обязательны, `last_name` и `phone` нет;
  `interest` — кнопка, открывшая форму (`other` или `pilot`); согласие обязательно (`consent: true`); honeypot `website` — непустое
  значение даёт `202` без строки и письма; троттл по IP через журнал безопасности (лимит
  `login_attempt_limit` за `login_attempt_window_minutes`) и общий часовой потолок 60 созданных строк
  → `429` с `Retry-After`; повтор того же e-mail в течение 7 дней дописывается в существующую заявку;
  ответ всегда `202 {"status":"accepted"}` без идентификатора; `404`, пока приём закрыт; `403` при
  чужом `Origin`; письмо о каждой заявке на `LEADS_NOTIFY_EMAIL` (по умолчанию `ainewsdesk4u@gmail.com`)
  — синхронно после коммита строки, вне `db.lock`.
- **Админские маршруты** `GET /api/admin/leads`, `PATCH /api/admin/leads/{lead_id}`,
  `DELETE /api/admin/leads/{lead_id}` — только `admin_auth`, не зависят от флага; неизвестный
  `lead_id` → `404 not_found`; события `lead_updated`, `lead_deleted`.
- **Таблица `leads`** — `CREATE TABLE IF NOT EXISTS` в `init_schema` (аддитивно, `user_version`
  остаётся 4), снимок `tests/snapshots/schema_v5.sql`; счётчик `leads` в `deploy/db_counters.py` —
  в `CHANGING` вводящего релиза, со следующего — в `PRESERVED`.
- **Три настройки**: `LEADS_ENABLED` (по умолчанию `true`; `false` — жёсткое выключение приёма),
  `LEADS_NOTIFY_EMAIL` (по умолчанию `ainewsdesk4u@gmail.com`, пусто → `admin_email`),
  `LEADS_RETENTION_DAYS=365` (`30…3650`); в обоих `.env*.example`.
- **Выключатели приёма — на сервисе**: страница в кабинете и `LEADS_ENABLED`; `LEADS_ENABLED`
  закрывает только `POST`. Страницы читают оба ответом `GET /api/public/landing` при каждой
  загрузке; при закрытом приёме диалог показывает адрес ящика, на `404`/`405` от API — тоже. Флага
  формы в сборке статики нет (снят 2026-09-25, design D4).
- **Уведомление о cookie и Метрике на всём сайте**: статичная плашка над футером на `/`, `/business/`,
  `/privacy/` и их английских изданиях с кнопкой «Понятно»; ссылка на политику в футере витрины; на лендинге Метрика с
  `clickmap:false, webvisor:false`. Закрывает R-53.
- **Сроки хранения**: `purge_if_due` удаляет заявки старше `LEADS_RETENTION_DAYS` и обнуляет `ip`
  у строк старше `security_audit_retention_days` (180 дней).
- **Кабинет** (последняя волна): карточка `#adminLeadsCard` во вкладке «Доступ» — список, фильтр по
  статусу, смена статуса с причиной закрытия и заметкой, удаление.
- **Переключатель страницы** (решение владельца 2026-09-25): администратор включает и выключает
  `/business/` из кабинета, карточкой «Страница «Для бизнеса»» во вкладке «Доступ», без деплоя.
  Состояние — строка `landing_enabled` в `runtime_settings`, по умолчанию выключено;
  `GET /api/public/landing` → `{enabled, leads_enabled}` читают все страницы сайта при загрузке;
  `GET`/`PUT /api/admin/landing` — только `admin_auth`, событие `landing_toggled`. Выключенная
  страница отправляет посетителя на ленту, кроме предпросмотра `?preview=1` с плашкой; ссылки на неё
  скрыты; приём заявок закрыт (`404`) и при `LEADS_ENABLED=true`. Выключение мягкое: HTML остаётся
  на хостинге.

Модерационный gate, расписание публикаций и RU/EN-квота не меняются: заявка — не материал, через
стол не проходит; ни один маршрут стола, планировщик и поверхности не затронуты.

## Возможности

- Компания оставляет заявку на пилот с телефона за минуту: кнопка «Оставить заявку» или
  «Записаться на пилот», имя и электронная почта, по желанию фамилия и телефон, согласие.
- Заявка не теряется: строка в базе попадает в ночной бэкап, письмо уходит на ящик продаж с
  `Reply-To` заявителя; при сбое SMTP заявка уже сохранена, сбой — в журнале безопасности.
- Администратор ведёт воронку `new → contacted → closed` с причиной и заметкой и удаляет заявку по
  запросу субъекта из кабинета.
- Форму можно закрыть без деплоя статики: страница в кабинете или `LEADS_ENABLED=false` → `404` на
  `POST`, доступ к собранным заявкам сохраняется.
- Английские версии страницы и политики собираются из того же источника; поисковики и
  ИИ-ассистенты получают структурированные данные из словаря, а не из ручной копии.

## Влияние

- Код: новые `app/leads.py`, `app/api/leads.py`; правки `app/api/requests.py`, `app/db.py`,
  `app/config.py`, `app/security_audit.py`, `app/email_sender.py` (`reply_to`),
  `app/moderation_api.py` (одиннадцатый роутер), `app/api/web.py` (маршруты страниц,
  `DOCUMENT_ASSETS`, `BRAND_ASSETS`), `scripts/build_frontend.py` (таблица `PAGES`, английские
  издания, `localize_links`); новые `app/static/business/index.html`, `app/static/privacy/index.html`,
  `landing.css`, `landing.js`, `landing.i18n.js`, `llms.txt`, `og-business.png`; правки `sitemap.xml`,
  `index.html`, `i18n.js`, `app.js` (футер, плашка, `WebSite.publisher`, карточка заявок, ссылки по
  языку).
- Тесты: новые `tests/test_leads_store.py`, `tests/test_leads_api.py`, `tests/test_leads_admin.py`,
  `tests/test_leads_retention.py`, `tests/test_landing_build.py`; снимок `tests/snapshots/schema_v5.sql`.
  Гейты-счётчики: `tests/test_auth_matrix.py` (ungated 35 → 48, `{account_auth, admin_auth}`
  24 → 29), `tests/test_owner_isolation.py` (`PUBLIC_PATHS` += страницы, PUBLIC 35 → 48, PLATFORM
  11 → 16, всего 161; каждое число — с комментарием-обоснованием), `tests/test_frontend_gates.py`,
  `tests/test_deployment_artifacts.py`, `tests/test_security_ui.py`, `tests/test_env_examples_parity.py`,
  `tests/test_bilingual_ui.py`, `tests/test_material_console_gates.py`, снапшоты `console_document_*`.
- Схема и счётчики: таблица аддитивна, шага в `MIGRATIONS` нет; снимок счётчиков «до/после» по
  `docs/deployment/deployment-guide.ru.md` §11.2 обязателен — в «changed» ожидается `leads: None -> 0`.
- Деплой (Yandex Cloud, GitHub Actions): `.github/workflows/deploy.yml` — `-mkdir business`,
  `-mkdir privacy`, `-mkdir en/business`, `-mkdir en/privacy`, `put` новых файлов до `index.html` и
  `runtime-config.js`; `deploy/smoke-test.sh` — страницы обоих языков, ответ приёма против
  `GET /api/public/landing`, проба `POST` с полями формы; `.env` на ВМ — три настройки. Включение —
  без деплоя: страница в кабинете.
- REG.RU: новые каталоги на статике; SFTP не удаляет файлы — откат статики оставляет `/business/`,
  `/privacy/` и их английские издания живыми, форма уходит в fallback-адрес; 301 `www → apex` и `Cache-Control` для
  `runtime-config.js` — в панели ISPmanager вручную.
- Caddy (`deploy/Caddyfile`): `request_body max_size 16KB` на `/api/public/leads`.
- Документы: `CHANGELOG.md`, `docs/deployment/deployment-guide.ru.md`, `03-reg-ru.ru.md`,
  `02-github.ru.md`, новый `docs/sales/presale-playbook.ru.md`, `docs/manual-scenarios-checklist.md`
  (M-L01…M-L08), `docs/design/material-guide.ru.md` («Публичные страницы»), `README.md`, `CLAUDE.md`,
  `docs/platform/00-registry.md`.

## Non-goals

- Оплата, эквайринг, оферта, чеки; тарифы и саморегистрация «Создать редакцию» в коде.
- Публичные цены — до подтверждения продажами (ключи `landing.plan.<id>.price` остаются пустыми, D9).
- Автоответ посетителю — вектор рассылки на чужие адреса.
- CSV-экспорт заявок и отдельная вкладка «Заявки».
- Капча: Yandex SmartCaptcha — только при фактическом спаме, отдельным решением.
- Этап «ниша и источники владельца» — обязателен до первого клиента не-ИИ ниши, отдельный план.
- `.htaccess` с заголовками безопасности и CSP на статике (после запуска); self-hosted шрифты;
  отдельный workflow только для статики; подключение Telegram и Дзена в проде — решение владельца
  до первого пилота.
- ADR-005 о статике REG.RU — отдельно.
- Остальные пункты очереди реестра `docs/review/findings/stage1.1/00-registry.md` (кроме U-1 по
  D13) — не в этом change.
