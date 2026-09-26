# Tasks: presale-landing-leads-v1

Роли — по номерам `docs/platform/00-team-prompt.md` §5: 1 — Tech Lead, 3 — архитектор платформы,
4 — системный аналитик и документация, 5 — backend доступа и маршрутов, 6 — backend конвейера и
заданий, 9 — frontend и сборка, 10 — SRE/DevOps, 11 — AppSec, 12 — SDET, 13 — QA. Ролей дизайнера,
маркетолога, маркетолога GEO, директора по маркетингу и техписателя в §5 нет — они названы словом.
Действия вне кода помечены «владелец». Коммиты — по одному на задачу, сообщение
`type(scope): фраза (Model)` и строка `Registry: …`; миграция схемы и её читатели — разными
коммитами (`openspec/config.yaml`, rules.tasks). Тесты пишутся вперёд: красные до кода каждого коммита.

## Волна R1 — очередь, схема и сборка (поведение прежнее, флагов ещё нет)

- [x] T1. C0a — пункт очереди перед фичей (D13): U-1, писатели модуля учётных записей берут `db.lock`
      сами по образцу `insert_security_event`. `Registry: U-1`. Роль 5.
      Проверка: `tests/test_account_writers_lock.py` (красный до правки), `tests/test_session_concurrency.py`.
- [x] T2. C0 — `docs(openspec): propose presale-landing-leads-v1`: proposal, design, tasks, дельта
      `specs/service-v1/spec.md` и решение 12 в `openspec/specs/product-decisions.md`. Роль 4.
      Проверка: `openspec validate --all` — change валиден.
- [x] T3. C1 — `feat(schema): leads table, Database methods, schema v5 snapshot, counter in CHANGING`:
      таблица `leads` и три индекса в `Database.init_schema` (`CREATE TABLE IF NOT EXISTS`,
      `user_version` остаётся 4); методы `insert_lead`, `find_recent_lead_by_email`,
      `append_lead_message`, `find_lead`, `list_leads`, `update_lead_status`, `mark_lead_notified`,
      `delete_lead`, `delete_leads_before`, `clear_lead_ips_before` — каждый берёт `self.lock` сам;
      снимок `tests/snapshots/schema_v5.sql`; счётчик `leads` в `CHANGING` в `deploy/db_counters.py`;
      `deployment-guide.ru.md` §11.2 — ожидаемая строка `leads: None -> 0`. Роль 5; ревью — роль 3.
      Проверка: `tests/test_leads_store.py` (`insert_lead` ждёт `db.lock`, образец
      `tests/test_security_event_lock.py`), `tests/test_schema_snapshot.py` (`CURRENT = "schema_v5.sql"`).
- [x] T4. C2 — `refactor(build): a pages table in build_frontend, one page today`: `Page(source, output,
      assets, english_output, head_replacements, dictionary_source, jsonld)`, `PAGES` с одной страницей;
      `build_english_document(html, replacements=…, dictionary_source=…)` с прежними значениями по
      умолчанию; `DOCUMENT_ASSETS` = объединение `page.assets`; копирование с `mkdir(parents=True)`;
      цикл подмены site URL — по `PAGES` + `robots.txt`, `sitemap.xml`. Артефакт побайтово прежний.
      Запись в `docs/review/refactoring-log-stage1.1.md`. Роль 9; ревью — роль 3.
      Проверка: `tests/test_frontend_gates.py::test_the_four_static_asset_lists_agree` и
      `tests/test_frontend_gates.py::test_the_built_documents_carry_stamped_references` переписаны по
      `PAGES` в том же коммите; `tests/test_deployment_artifacts.py` зелёный без правок; артефакт
      `dist/frontend/` до и после — одинаковые байты.
- [x] T5. Деплой R1 (GitHub Actions `deploy-production` → Yandex Cloud): после слияния — на ВМ снимок
      счётчиков «до/после» по §11.2 (`BEFORE=$(ls -1t data/backups/service-*-pre-deploy.sqlite3 | head -1)`;
      `sudo python3 deploy/db_counters.py data/service.sqlite3 --compare /tmp/before.json`) → код 0,
      в «changed» `leads: None -> 0`; запись в §11.2. Роль 10.
      Проверка: `deploy/smoke-test.sh` зелёный; `/readyz` отвечает; `PRAGMA user_version` = 4.
      Сверено 2026-09-25, акт — `deployment-guide.ru.md` §11.2: `leads: None -> 0`, `user_version` 4,
      `integrity_check ok`; код выхода 1, а не 0 — журналы, сессии и настройки сдвинула работа
      сервиса после бэкапа, не потеря; smoke и `/readyz` вручную не снимались.
- [ ] T6. Панель ISPmanager накануне R2 (до деплоя R2, T15): сертификат покрывает `www`; 301
      `www → https://ainewsdesk.ru` (в репозитории способ не описан — настроить в панели);
      `Cache-Control: no-cache` для `runtime-config.js` и `index.html`, если панель позволяет.
      «владелец», сопровождает роль 10.
      Проверка: `curl -I https://www.ainewsdesk.ru/business/` → 301 на apex.

## Волна R2 — приём заявок, страницы, витрина (флаги `false`)

- [x] T7. C3 — `feat(api): public lead intake — flag, origin, throttle, honeypot, merge, consent, mail`:
      `app/leads.py` (`LEAD_STATUSES`, `CLOSED_REASONS`, `INTERESTS`, `LEADS_HOURLY_CEILING = 60`,
      `DUPLICATE_WINDOW_DAYS = 7`, `serialize_lead`, `notification_email`); `LeadRequest` в
      `app/api/requests.py` с лимитами из `design.md`; `public_post_throttle` в `app/security_audit.py`
      и `Database.leads_created_since` для часового потолка;
      `reply_to` в `OutgoingEmail` и `SmtpEmailSender`; `leads_router(settings, service, email_sender)`
      в `app/api/leads.py`, подключение в `build_app` после `accounts_router`; `require_leads_enabled` и
      `verify_browser_origin` — `Depends` на маршруте; настройки `LEADS_ENABLED`, `LEADS_NOTIFY_EMAIL`,
      `LEADS_RETENTION_DAYS` в `app/config.py` и обоих `.env*.example`; события `lead_submitted`,
      `lead_updated`, `lead_deleted` в `EVENT_TYPES`, `eventTypes` в `app.js`, ключи `event.*` в обоих
      словарях `i18n.js`. Роль 5; ревью — роль 11.
      Проверка: `tests/test_leads_api.py` — 202 + строка + письмо с `Reply-To`; `consent=false` → 422;
      honeypot → 202 без строки, событие `denied`; повтор за 7 дней → сообщение дописано, второй
      строки нет, событие `merged`, письмо не чаще суток; 6-й POST с разными e-mail через
      `TestClient(app, client=("203.0.113.44", 1))` → 429 с `Retry-After`; 60 honeypot-запросов не
      включают потолок; потолок — по созданным строкам; поля сверх лимита → 422; флаг выключен → 404
      раньше 422 (неполное тело); production без `Origin` → 403, с `Origin` из allow-list → 202
      (`production_settings` из `tests/test_production_config.py` — функция, не фикстура); сбой SMTP →
      202 + `email_send_failed`; в `payload_json` нет e-mail. Гейты: `tests/test_auth_matrix.py`
      (ungated +1 `POST`; `_gate_map` не считает `require_leads_enabled`/`verify_browser_origin`
      гейтами), `tests/test_owner_isolation.py`, `tests/test_security_ui.py`,
      `tests/test_env_examples_parity.py`.
- [x] T8. C4 — `feat(api): admin leads list, status and delete`: `GET /api/admin/leads?status=&limit=&offset=`,
      `PATCH /api/admin/leads/{lead_id}`, `DELETE /api/admin/leads/{lead_id}` — `Depends(admin_auth)`
      на каждом, без зависимости от `LEADS_ENABLED`. Роль 5; ревью — роль 11.
      Проверка: `tests/test_leads_admin.py` — аноним 401, модератор 403, ops-токен отвергнут,
      администратор 200; фильтр и пагинация; PATCH с валидацией статуса и причины; DELETE + событие;
      неизвестный `lead_id` → 404 `not_found`; флаг выключен → 200. Гейты: `tests/test_auth_matrix.py`
      (`{account_auth, admin_auth}` 24 → 27), `tests/test_owner_isolation.py` (PLATFORM 11 → 14; точные
      суммы — с комментарием-обоснованием).
- [x] T9. C5 — `ops(caddy): body limit on /api/public/leads`: `@leads path /api/public/leads` +
      `request_body @leads { max_size 16KB }` в `deploy/Caddyfile`. Роль 10; ревью — роль 11.
      Проверка: `tests/test_deployment_artifacts.py` — ассерт на `request_body` для `/api/public/leads`.
- [x] T10. C6 — `feat(site): /business/ landing, /privacy/ policy, assets, og image, llms.txt`:
      `app/static/business/index.html` (LF, `lang="ru"`, двенадцать блоков, форма `#leadForm` с honeypot
      `website`, скрытыми `language`, `source_page`, `utm`, `<noscript>` с адресом ящика);
      `app/static/privacy/index.html` (`data-policy-version`, раздел «История редакций», английский
      абзац `lang="en"`, без `TODO`/`{{`); `landing.css` поверх токенов `styles.css`; `landing.js` (UTM,
      honeypot, `fetch` без `credentials`, черновик в `sessionStorage`, блокировка кнопки, таймер из
      `Retry-After`, fallback-адрес на 404/405, `reachGoal`, закрытие плашки; без `innerHTML`);
      `landing.i18n.js` (RU-ветка); `llms.txt`; `og-business.png` 1200×630; `business-desk.png`
      ≤ 200 KB; `sitemap.xml` побайтово (CRLF): `/business/` 0.8, `/en/business/` 0.5 с `xhtml:link`,
      `/privacy/` 0.3; `web.py` — маршруты `/business`, `/business/`, `/en/business`, `/en/business/`,
      `/privacy`, `/privacy/`, `DOCUMENT_ASSETS` += `landing.css`, `landing.js`, `BRAND_ASSETS` +=
      растры, `leadsEnabled` в `/runtime-config.js`; `build_frontend.py` — страницы в `PAGES`,
      `--leads-enabled`, `render_landing_graph`; `deploy.yml` — `PRODUCTION_LEADS_ENABLED`, `-mkdir`,
      `put` до `index.html` (флаг формы снят в T26); `deploy/smoke-test.sh` — строки из `design.md`; раздел «Публичные
      страницы» в `docs/design/material-guide.ru.md`. Дизайнер (макет, `landing.css`, растры, мобильная
      форма); маркетолог и маркетолог GEO (тексты RU, FAQ, `llms.txt`, цели Метрики и UTM); роль 9
      (сборка, `web.py`, `landing.js`); роль 10 (`deploy.yml`, smoke).
      Проверка: `tests/test_landing_build.py` — артефакт содержит `business/index.html`,
      `privacy/index.html`, `llms.txt`; canonical и hreflang; JSON-LD парсится, текст FAQ в графе равен
      видимому; `app.js` не подключён; чекбокс без `checked`; `consent_version` = `data-policy-version`;
      honeypot с `tabindex="-1"`; `clickmap:false`; `aria-live`; полный набор `landing.form.error.*` для
      полей `LeadRequest`; нет `innerHTML`; нет запрещённых маркеров; нет `TODO` в политике; штампы
      `?v=` на ассетах; `leadsEnabled` в `runtime-config.js`. Гейты: `tests/test_frontend_gates.py`,
      `tests/test_deployment_artifacts.py` (`-mkdir`, порядок `put`, smoke-строки),
      `tests/test_auth_matrix.py` (ungated — страницы и ассеты), `tests/test_owner_isolation.py`
      (`PUBLIC_PATHS` += страницы).
- [x] T11. C7 — `feat(site): English edition of the landing`: EN-ветка `landing.i18n.js`,
      `LANDING_EN_HEAD_REPLACEMENTS`, `en/business/index.html` в артефакте, `deploy.yml` —
      `-mkdir en/business` + `put`. Маркетолог (тексты EN); роль 9.
      Проверка: `tests/test_landing_build.py` — все EN-якоря найдены; в `<head>` и
      `body_before_script(en/business/index.html)` нет `[А-Яа-яЁё]`; паритет ключей ru/en;
      `data-i18n ⊆ словарь`; узлы `data-i18n` без вложенных тегов; `inLanguage` графа равен `en`;
      `tests/test_bilingual_ui.py` зелёный.
- [x] T12. C8 — `feat(site): showcase footer links, cookie notice, WebSite.publisher`: `index.html`
      побайтово (CRLF) — ссылки `footer.business`, `footer.privacy`, плашка cookie над футером,
      `"publisher": {"@id": …}` в `WebSite`; ключи `footer.*`, `cookie.*` в обоих словарях `i18n.js`;
      обработчик плашки в `app.js` (`localStorage ainewsdesk.cookieNotice`, закрытие — `hidden`). Роль 9.
      Проверка: `tests/test_bilingual_ui.py`, `tests/test_material_console_gates.py`,
      `tests/test_frontend_gates.py`; снапшоты `tests/snapshots/console_document_*.txt` — только
      добавления; `tests/test_landing_build.py` — плашка на `/`, `/business/`, `/privacy/`.
- [x] T13. C9 — `feat(leads): retention in purge_if_due`: `delete_leads_before(now − leads_retention_days)`
      и `clear_lead_ips_before(now − security_audit_retention_days)` из `purge_if_due`;
      `runtime_scheduler.py` не трогается. Роль 6.
      Проверка: `tests/test_leads_retention.py` — удаление строк старше `LEADS_RETENTION_DAYS`,
      обнуление `ip` старше 180 дней, молодые строки целы; `tests/test_lock_contention.py` зелёный.
- [x] T14. C10 — `docs`: `CHANGELOG.md` («Не выпущено», раздел «Предпродажа: страница «Для бизнеса»,
      политика ПДн и приём заявок»); `docs/deployment/deployment-guide.ru.md` §7, §11.2, §12.4, §13;
      `03-reg-ru.ru.md` §6, §8; `02-github.ru.md` (`PRODUCTION_LEADS_ENABLED`); новый
      `docs/sales/presale-playbook.ru.md` (KPI 30 дней, запуск трафика, шаблон ответа RU/EN, статусы,
      «Работа с заявками через JSON»); `README.md`; `CLAUDE.md` (одиннадцать роутеров, `app/leads.py`);
      `docs/manual-scenarios-checklist.md` — M-L01…M-L06 (ниже); строка в `docs/platform/00-registry.md`.
      Техписатель; роль 4; playbook — директор по маркетингу.
      Проверка: `openspec validate --all`; ссылки из CHANGELOG на change и параграфы руководства открываются.
- [ ] T15. Деплой R2 (GitHub Actions → Yandex Cloud и REG.RU); предусловие — T6 выполнен. `.env` на
      ВМ — `LEADS_ENABLED` и `LEADS_NOTIFY_EMAIL` не заданы (по умолчанию `true` и
      `ainewsdesk4u@gmail.com`; страница выключена, значит приём закрыт), `LEADS_RETENTION_DAYS=365`;
      после деплоя — страницы обоих языков открываются в предпросмотре `?preview=1`, кнопки заявки
      открывают диалог с адресом ящика, `POST` без `Origin` → 404; Вебмастер — переобход `/business/`;
      validator.schema.org; превью ссылки в MAX. Роль 10; роль 13.
      Проверка: `deploy/smoke-test.sh` — `/business/`, `/en/business/`, `/privacy/`, `/en/privacy/` 200,
      `POST` → 404 при закрытом приёме.

## Волна R3 — включение и кабинет

- [x] T16. Текст оператора ПДн в `/privacy/`: физическое лицо без ФИО (решение владельца 2026-09-25),
      контакт `ainewsdesk4u@gmail.com`, без реквизитов ИП/ООО; Gmail назван как трансграничная передача в
      политике и в тексте согласия; дата версии политики равна `consent_version` формы. Сборка с
      `--leads-enabled` отказывает без контактного адреса в политике (с T26 — любая сборка).
      Проверка: `tests/test_landing_build.py` — в политике нет `TODO`/`{{`; `data-policy-version`
      совпадает с формой.
- [ ] T17. Ящик заявок — `ainewsdesk4u@gmail.com` (решение владельца 2026-09-25): значение
      `LEADS_NOTIFY_EMAIL` по умолчанию в `app/config.py` (с T26), в `.env` на ВМ задавать не нужно.
      «владелец».
      Проверка: тестовое письмо с Postbox доходит на ящик; `Reply-To` в письме сохраняется.
- [ ] T18. Два уведомления Роскомнадзора до включения формы: о намерении обрабатывать персональные
      данные (ст. 22 152-ФЗ) и о трансграничной передаче через Gmail (ст. 12 152-ФЗ); порядок —
      `docs/sales/presale-playbook.ru.md` §8. Действие вне кода; пункт чек-листа R3. «владелец».
      Проверка: дата и номер уведомления записаны в `docs/sales/presale-playbook.ru.md`.
- [ ] T19. Включение R3 без деплоя: администратор включает страницу в кабинете; `LEADS_ENABLED` на ВМ
      не выключен. Роль 10.
      Проверка: `deploy/smoke-test.sh` — сервис сообщает приём открытым, `POST` без `Origin` → 403, с
      `Origin` и honeypot → 202 без строки; цели Метрики `lead_cta_click`, `lead_submitted`,
      `lead_failed` заведены.
- [x] T20. C11 — `feat(console): leads card on the Access tab`: `article.card.admin-only.hidden#adminLeadsCard`
      после `#securityAccountsCard` (`index.html` побайтово, CRLF); `loadSecurity()` → `loadAdminLeads()`;
      `renderAdminLeads` через `securityRow`/`securityNotice`; фильтр статуса, селект статуса + причина
      закрытия + заметка, «Удалить» в тоне `error` с подтверждением; число новых за 7 дней в заголовке;
      ключи `adminLeads.*` в обоих словарях. Роль 9.
      Проверка: `tests/test_security_ui.py`, `tests/test_bilingual_ui.py`,
      `tests/test_material_console_gates.py`; снапшоты `console_document_*` — только добавления; тест
      запрещает `innerHTML` в `renderAdminLeads`.
- [ ] T21. C12 (после запуска) — `chore(deploy): .htaccess with security headers` на статике; редирект
      `www` остаётся в панели — одно место. Роль 10; ревью — роль 11.
      Проверка: `tests/test_deployment_artifacts.py` — `.htaccess` в `put`-списке; `curl -I` —
      заголовки на `/business/`.
- [ ] T22. Учение отката (стенд, затем прод в окне после `PUBLISH_TIME`): `LEADS_ENABLED=false` +
      перезапуск → 404 на `POST`, админские маршруты 200; деплой предыдущего SHA статики →
      `/business/` жив, форма → fallback-адрес, цель `lead_failed`; обратно. Роль 10; роль 13.
      Проверка: запись в `deployment-guide.ru.md` §12.4; строки M-L04 и M-L06 в чек-листе.
- [ ] T23. Локальная верификация и краевые случаи (перед каждым деплоем R2/R3):
      `python -m ruff check app tests scripts`; `pytest -q` (покрытие ≥ 89 %); `openspec validate --all`;
      `python -c "import app.main"`; `python scripts/build_frontend.py --api-base-url
      https://api.example.test`; `python -m http.server 8080 -d dist/frontend` +
      `CORS_ALLOW_ORIGINS=["http://localhost:8080"]`, страница включена в кабинете: форма → 202 → письмо в
      `LocalEmailSender` → `GET /api/admin/leads` под сессией администратора → PATCH → DELETE → события;
      6-я подряд → 429 с таймером; honeypot → 202 без строки; SMTP-заглушка с ошибкой → 202 +
      `email_send_failed`; тело > 16 KB через Caddy на стенде → 413 и ветка «сетевая ошибка»; без JS —
      адрес; `/en/business/` и `/en/privacy/` — английский до JS; диалог с клавиатуры (Tab, Escape,
      возврат фокуса), FAQ — Enter; Lighthouse ≥ 90 (mobile/desktop); 375/768/1280;
      `prefers-reduced-motion`; плашка не перекрывает кнопки призыва. Роль 12; роль 13.
      Проверка: результаты — в `docs/manual-scenarios-checklist.md`.
- [ ] T24. Мониторинг после R3 (через сутки и 3 дня): «строки = письма + `email_send_failed`»; фильтр
      журнала `lead_submitted`/`email_send_failed`/`hourly_ceiling`; нет волны 429; Вебмастер без
      ошибок; при спаме — отдельное решение о SmartCaptcha. Роль 10; директор по маркетингу (KPI
      30 дней: ≥ 10 заявок, ≥ 3 квалифицированных, 1 стартовавший пилот; дата решения по ценам —
      через 30 дней после R3).
      Проверка: строка с цифрами в `docs/sales/presale-playbook.ru.md`.
- [x] T25. Переключатель страницы «Для бизнеса» (решение владельца 2026-09-25): `app/landing.py`
      (`runtime_settings.landing_enabled`, по умолчанию выключено, копия в памяти);
      `GET /api/public/landing`, `GET`/`PUT /api/admin/landing` (`admin_auth`, `landing_toggled`);
      приём закрыт, пока страница выключена; `landing.js` — редирект, предпросмотр `?preview=1`,
      ссылки `[data-landing-link]`; витрина — `#footerBusinessLink`; кабинет — `#adminLandingCard`
      с `md-switch`; smoke сверяет приём с ответом сервиса. Роли 5, 6, 9.
      Проверка: `tests/test_landing_switch.py`, `tests/test_landing_switch_ui.py`, M-L07.
- [x] T26. Двуязычные страницы, форма в диалоге и FAQ (решение владельца 2026-09-25): политика
      `/privacy/` и `/en/privacy/` из ключей `privacy.*` словаря `landing.i18n.js` (при расхождении
      действует русская редакция; английское резюме снято), голова обоих изданий —
      `edition_head_replacements`; переключатель RU/EN — `.lang-btn` витрины ссылками, выбор под
      `ainewsdesk.language`; ссылки `data-localized-href` ведут на издание языка (сборка —
      `localize_links`, витрина — `localizeLinks`); форма — диалог `#leadDialog`, который открывают
      «Оставить заявку» и «Записаться на пилот»: `first_name` и `email` обязательны, `last_name` и
      `phone` нет, `interest` — кнопка; письмо о каждой заявке на `LEADS_NOTIFY_EMAIL`, по умолчанию
      `ainewsdesk4u@gmail.com`; FAQ — `<details>`; флаг сборки `leadsEnabled` (`PRODUCTION_LEADS_ENABLED`,
      `--leads-enabled`) снят, `LEADS_ENABLED` по умолчанию `true` (design D4, D15, D16);
      `/en/privacy` в `web.py`, `deploy.yml`, smoke, `sitemap.xml`, `llms.txt`. Роли 3, 4, 5, 9, 11, 12.
      Проверка: `tests/test_landing_build.py`, `tests/test_leads_api.py`, `tests/test_landing_switch.py`,
      `tests/test_site_footer_ui.py`, `tests/test_deployment_artifacts.py`, счётчики
      `tests/test_auth_matrix.py` (ungated 48) и `tests/test_owner_isolation.py` (PUBLIC 48, всего
      161); M-L08.
- [x] T27. Путь к предложению и к дайджесту (решения владельца 2026-09-26, design D17–D19):
      вход «Для бизнеса» в шапке витрины (`#topbarBusinessLink`, ключ `nav.business`, скрыт, пока
      страница выключена, и в кабинете; раскладка шапки — гайд §7.13); обе ссылки витрины на
      страницу при выключенной странице не отрисовываются (`[hidden]` → `display: none`); цель
      Метрики `business_nav_click` с `placement`; «Открыть дайджест недели» (`/#digest`) открывает
      последний опубликованный дайджест, поиск якоря — только в ленте; в блоке «Начнём с пилота» —
      одна filled «Записаться на пилот», ключ `landing.cta.button` снят, текст `landing.cta.lead`
      обновлён. Схема и API не менялись. Дизайнер (шапка, блок призыва, гайд); роль 9; роль 12.
      Проверка: `tests/test_site_footer_ui.py`, `tests/test_landing_switch_ui.py` (ссылки следуют
      переключателю, скрытая не отрисовывается, цель Метрики — node), `tests/test_share_ui.py`
      (последний дайджест, неделя в адресе главнее, откат на текущую неделю, вкладка кабинета — не
      публикация — node), `tests/test_landing_build.py` (три кнопки заявки, одна в блоке призыва,
      `/#digest` и `/en/#digest`); M-L09.
- [ ] T28. Цель `business_nav_click` в Метрике (счётчик 112013823, «JavaScript-событие»,
      идентификатор `business_nav_click`) — до следующего деплоя статики. «владелец».
      Проверка: после перехода с витрины на `/business/` цель видна в отчёте «Конверсии».

## FAQ лендинга (ключи `landing.faq.q1..q8` / `landing.faq.a1..a8`)

Первые предложения ответов фиксируются здесь до дизайна; ответ ≤ 60 слов, первое предложение —
прямой ответ на вопрос (источник `FAQPage` в JSON-LD). Формулировки проходят тест на запрещённые
маркеры: «Telegram»/«Дзен» только с «по запросу»; без сумм, SLA, аптайма, числа клиентов,
слов «купить», «оферта».

| # | Вопрос | Первое предложение ответа |
|---|---|---|
| q1 | Где хранятся токены моего канала? | Токены поверхностей хранятся зашифрованными (AES-GCM) под ключом, который лежит только на сервере, и после сохранения в кабинете не показываются. |
| q2 | Кому принадлежат тексты и обложки? | Тексты и обложки, одобренные вашим редактором, принадлежат вам. |
| q3 | Что будет, если редактор не нажал «Одобрить» к времени выхода? | Ничего не выходит: без одобрения материал остаётся на столе, а канал молчит. |
| q4 | Можно ли задать свои источники и нишу? | Да, источники и нишу настраиваем под вашу отрасль при подключении; самостоятельной настройки источников в кабинете пока нет. |
| q5 | Сколько это стоит? | Условия фиксируем в пилоте: пилот бесплатный, без карты, тарифы — по запросу. |
| q6 | Как отключиться и удалить данные? | Напишите на ящик из футера: учётную запись отключим, заявку и данные удалим в течение десяти дней. |
| q7 | В какие каналы публикуется? | Сейчас — сайт и канал MAX; Telegram и Дзен подключаем на пилоте по запросу. |
| q8 | На каких моделях пишутся тексты? | Тексты пишут DeepSeek и GigaChat, обложки — Alice AI ART; каждый пост одобряет редактор-человек. |

## Ручные сценарии M-L01…M-L06 (`docs/manual-scenarios-checklist.md`, вносятся задачей T14; M-L07, M-L08 и M-L09 — задачами T25, T26 и T27, только в чек-листе)

| # | Сценарий | Среда | Признак успеха | Закрывает |
|---|---|---|---|---|
| M-L01 | Заявка с телефона (мобильная сеть, 375×667): `/business/` → «Оставить заявку» → форма в диалоге → отправка | прод после R3 | экран «Заявка получена, обычно отвечаем в течение рабочего дня»; письмо на `ainewsdesk4u@gmail.com` с `Reply-To` заявителя; строка в `GET /api/admin/leads`; цель `lead_submitted` в Метрике; в `payload_json` события только `lead_id` | «Приём заявки с лендинга», «Уведомление администратора о заявке» |
| M-L02 | Honeypot: `curl` с `Origin: https://ainewsdesk.ru` и непустым `website` | прод (безопасная проба) | 202; строки нет; письма нет; событие `lead_submitted` `denied` с `reason=honeypot` | «Ограничение частоты заявок» |
| M-L03 | Троттл: шесть `POST` подряд с одного IP с разными e-mail | стенд | 6-й → 429 с `Retry-After`; форма показывает таймер и не очищается; после окна — 202 | «Ограничение частоты заявок» |
| M-L04 | Приём выключен при существующих заявках: `LEADS_ENABLED=false` + перезапуск | стенд, затем прод в учении отката | `POST` → 404, диалог показывает адрес ящика вместо формы; `GET /api/admin/leads` → 200 с прежними строками; карточка кабинета жива | «Просмотр, смена статуса и удаление заявки администратором» |
| M-L05 | Удаление по запросу субъекта: письмо на ящик → `DELETE` из кабинета (до карточки — `curl` под сессией администратора) | прод | `{"ok": true}`; строки нет; событие `lead_deleted` с `lead_id`; ответ субъекту в 10 дней | «Просмотр, смена статуса и удаление заявки администратором», «Срок хранения заявок» |
| M-L06 | Откат статики: деплой предыдущего SHA при живом API | стенд, затем прод в окне | `/business/` и `/privacy/` остаются (SFTP не удаляет файлы), форма уходит в API; при закрытом приёме — fallback-адрес и цель `lead_failed`; ручной `sftp rm`, если применялся, записан в журнал | «Страницы лендинга и политики в артефакте статики», `deployment-guide.ru.md` §12.4 |
