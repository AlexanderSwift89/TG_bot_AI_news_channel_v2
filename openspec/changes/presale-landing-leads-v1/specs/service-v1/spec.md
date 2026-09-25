# service-v1 Specification Delta: presale-landing-leads-v1

## Статус и границы

Требования будут проверяться `tests/test_leads_api.py`, `tests/test_leads_admin.py`,
`tests/test_leads_retention.py`, `tests/test_landing_build.py` — эти тесты ещё не написаны, их пишут
вперёд коммиты волн R2–R3; на HEAD уже есть `tests/test_leads_store.py` (методы `Database`, ожидание
`db.lock`) и схема — `tests/test_schema_snapshot.py` (`schema_v5.sql`); выкладка — `tests/test_deployment_artifacts.py`,
`tests/test_frontend_gates.py`; доступ — `tests/test_auth_matrix.py`, `tests/test_owner_isolation.py`;
витрина и кабинет — `tests/test_bilingual_ui.py`, `tests/test_security_ui.py`,
`tests/test_material_console_gates.py`. Переключатель страницы — `tests/test_landing_switch.py`,
`tests/test_landing_switch_ui.py`.

Заявка — не материал: стол, машина состояний поста, расписание публикаций, RU/EN-квота, поверхности
и планировщик не затрагиваются. Настраиваемые параметры — `LEADS_ENABLED`, `LEADS_NOTIFY_EMAIL`,
`LEADS_RETENTION_DAYS`, `login_attempt_limit`, `login_attempt_window_minutes`,
`security_audit_retention_days`; строгие — форма ответа `202` без идентификатора, часовой потолок 60,
окно повтора 7 дней, обнуление `ip` по сроку журнала `security_audit_retention_days` (по умолчанию
180 дней).

## ADDED Requirements

### Requirement: Публичная страница предложения /business/
Система SHALL отдавать публичную страницу предложения по адресам `/business/` (русская) и
`/en/business/` (английская), собранные из одного источника `app/static/business/index.html`, с
формой заявки `#leadForm`, и SHALL NOT публиковать на ней цены, гарантии времени выхода и каналы,
не подключённые в проде, без оговорки «по запросу».

#### Scenario: Страница открывается на обоих языках
- **WHEN** посетитель открывает `/business/`
- **THEN** ответ `200`, документ содержит `<html lang="ru">`, `id="leadForm"`, canonical
  `https://ainewsdesk.ru/business/` и hreflang `ru`, `en`, `x-default`
- **AND** `/en/business/` отдаёт `<html lang="en">`, в `<head>` и в тексте до первого `<script>` нет кириллицы

#### Scenario: Форма выключена флагом статики
- **WHEN** `runtime-config.js` несёт `leadsEnabled: false` или JavaScript отключён
- **THEN** вместо формы страница показывает адрес почтового ящика оператора (ainewsdesk4u@gmail.com), ничего не отправляется

#### Scenario: Запрещённые формулировки не проходят сборку
- **WHEN** в разметке лендинга появляется «Telegram» или «Дзен» без «по запросу», сумма в рублях,
  «гарантируем 9:00», SLA, аптайм, число клиентов, «оплата», «купить» или «оферта»
- **THEN** тест сборки падает, артефакт не собирается

#### Scenario: Ссылка с витрины
- **WHEN** посетитель открывает `/`
- **THEN** футер витрины содержит ссылку «Для бизнеса» на `/business/` и ссылку на политику `/privacy/`
  на обоих языках

### Requirement: Приём заявки с лендинга
Система SHALL принимать заявку `POST /api/public/leads` только с полями в пределах лимитов и с
`consent: true`, SHALL сохранять её строкой таблицы `leads` со статусом `new`, и SHALL отвечать
`202 {"status":"accepted"}` без идентификатора заявки.

#### Scenario: Валидная заявка
- **WHEN** `LEADS_ENABLED=true`, запрос с разрешённым `Origin` несёт `name`, `email`, `interest`,
  `language`, `consent: true`, `consent_version` и пустой `website`
- **THEN** ответ `202 {"status":"accepted"}` без `lead_id` и других полей
- **AND** в `leads` одна строка со статусом `new`, `consent_version` — как прислал клиент
- **AND** в журнале событие `lead_submitted` с исходом `success`, `reason="created"` и `payload_json`,
  содержащим только `lead_id` — без e-mail, имени и телефона

#### Scenario: Тело вне контракта
- **WHEN** `name` длиннее 120 знаков, `phone` не по шаблону `^[+0-9()\s-]{6,40}$`, `interest` вне
  `{pilot, editorial, agency, other}`, `utm` содержит более 8 ключей или `utm_source` вне allow-list
- **THEN** ответ `422`, строки нет, письма нет

#### Scenario: Чужой origin в production
- **WHEN** production-настройки, запрос без `Origin` или с origin вне `CORS_ALLOW_ORIGINS`
- **THEN** ответ `403 {"detail":"origin is not allowed"}`, строки нет
- **AND** тот же запрос с `Origin` из allow-list отвечает `202` и создаёт строку

#### Scenario: SMTP недоступен
- **WHEN** строка заявки сохранена, а отправка письма поднимает `EmailDeliveryError`
- **THEN** ответ всё равно `202`, строка остаётся, `notified_at` пуст
- **AND** в журнале событие `email_send_failed`; заявка видна в `GET /api/admin/leads`

### Requirement: Ограничение частоты заявок
Система SHALL отвечать `429` с заголовком `Retry-After`, когда с одного IP за
`login_attempt_window_minutes` пришло `login_attempt_limit` запросов `POST /api/public/leads` с любым
исходом или когда за последний час создано 60 строк `leads` (общий потолок), и SHALL NOT
расходовать часовой потолок на запросы, отклонённые honeypot.

#### Scenario: Троттл по IP
- **WHEN** с адреса `203.0.113.44` за окно приходит шестой запрос при лимите 5, каждый с другим e-mail
- **THEN** ответ `429 {"detail":"too many requests; try again later"}` с заголовком `Retry-After` в секундах,
  строки нет
- **AND** в журнале событие `lead_submitted` с исходом `denied`

#### Scenario: Часовой потолок
- **WHEN** за последний час создано 60 строк `leads` и с нового адреса приходит валидная заявка
- **THEN** ответ `429` с `Retry-After`, строки нет, событие `lead_submitted` `denied` с `reason="hourly_ceiling"`

#### Scenario: Honeypot не расходует потолок
- **WHEN** приходит 60 запросов с непустым полем `website`
- **THEN** каждый отвечает `202 {"status":"accepted"}`, строк нет, писем нет, у каждого событие `denied`
  с `reason="honeypot"`
- **AND** следующая валидная заявка с нового адреса отвечает `202` и создаёт строку — потолок считает
  только созданные строки

#### Scenario: Клиент ждёт окно
- **WHEN** форма получает `429`
- **THEN** поля не очищаются, под кнопкой показан статус с таймером из `Retry-After`, кнопка
  заблокирована до его окончания

### Requirement: Повторная заявка того же контакта
Система SHALL при повторной заявке с тем же нормализованным e-mail в течение 7 дней после последнего
обращения (`updated_at` строки) дописывать сообщение в существующую строку вместо создания новой,
обновлять `updated_at` и возвращать закрытую заявку в статус `new`, и SHALL отвечать `202` так же,
как на первую заявку.

#### Scenario: Повтор в течение 7 дней
- **WHEN** контакт с тем же e-mail присылает вторую заявку через три дня
- **THEN** ответ `202 {"status":"accepted"}`, второй строки нет
- **AND** новое сообщение дописано к существующей строке, `updated_at` обновлён, событие `lead_submitted`
  `success` с `reason="merged"`

#### Scenario: Закрытая заявка возвращается в работу
- **WHEN** существующая заявка в статусе `closed` и тот же контакт пишет снова в течение 7 дней
- **THEN** статус строки становится `new`, `status_changed_at` обновлён, заявка видна в фильтре `status=new`

#### Scenario: Повтор после окна
- **WHEN** тот же e-mail присылает заявку спустя более 7 дней после последнего обращения
- **THEN** создаётся новая строка с `reason="created"`, прежняя не меняется

### Requirement: Согласие на обработку персональных данных в заявке
Система SHALL принимать заявку только с `consent: true` и `consent_version` в формате
`ГГГГ-ММ-ДД`, SHALL хранить `consent_version` и `consent_at` в строке заявки, и SHALL NOT отвергать
заявку, чья `consent_version` отличается от версии политики в текущей статике.

#### Scenario: Без согласия
- **WHEN** запрос несёт `consent: false` или поле отсутствует
- **THEN** ответ `422`, строки нет, письма нет

#### Scenario: Согласие сохранено
- **WHEN** запрос принят с `consent: true` и `consent_version: "2026-10-01"`
- **THEN** строка несёт `consent_version = "2026-10-01"` и `consent_at` — момент приёма по часам сервера

#### Scenario: Рассинхрон версий статики и API не теряет заявку
- **WHEN** форма прислала `consent_version: "2026-10-01"`, а политика в текущей статике датирована `2026-11-01`
- **THEN** ответ `202`, строка сохранена с версией, которую прислал клиент

#### Scenario: Форма и политика согласованы при сборке
- **WHEN** собирается артефакт статики
- **THEN** `consent_version` формы равен `data-policy-version` документа `/privacy/`, чекбокс согласия
  без атрибута `checked`, текст согласия перечисляет имя, компанию, e-mail, телефон и сообщение, рядом —
  ссылка на политику

### Requirement: Уведомление администратора о заявке
Система SHALL после сохранения новой заявки отправлять письмо на `LEADS_NOTIFY_EMAIL` (при пустом
значении — на `admin_email`) синхронно и вне `db.lock`, с `Reply-To`, равным e-mail заявителя, и темой-
константой без персональных данных, SHALL отмечать `notified_at` при успешной отправке, и SHALL NOT
отправлять письмо о дописанной заявке чаще одного раза в сутки.

#### Scenario: Письмо о новой заявке
- **WHEN** строка заявки создана
- **THEN** в исходящих одно письмо на `LEADS_NOTIFY_EMAIL` с `Reply-To` заявителя, темой-константой и
  полями заявки с метками в теле
- **AND** `notified_at` строки заполнен

#### Scenario: Адрес по умолчанию
- **WHEN** `LEADS_NOTIFY_EMAIL` пуст
- **THEN** письмо уходит на `admin_email`

#### Scenario: Дописанная заявка уведомляет не чаще суток
- **WHEN** заявка дописана повтором и `notified_at` моложе 24 часов
- **THEN** нового письма нет
- **AND** если `notified_at` старше 24 часов или пуст — уходит одно письмо и `notified_at` обновляется

#### Scenario: Автоответа посетителю нет
- **WHEN** заявка принята
- **THEN** на e-mail заявителя ничего не отправляется

### Requirement: Просмотр, смена статуса и удаление заявки администратором
Система SHALL предоставлять `GET /api/admin/leads`, `PATCH /api/admin/leads/{lead_id}` и
`DELETE /api/admin/leads/{lead_id}` только под `admin_auth` (сессия администратора; сессия модератора
и ops-токен отвергаются), SHALL отвечать `404 not_found` на неизвестный `lead_id`, и SHALL NOT
ставить эти маршруты в зависимость от `LEADS_ENABLED`.

#### Scenario: Список с фильтром и пагинацией
- **WHEN** администратор запрашивает `GET /api/admin/leads?status=new&limit=50&offset=0`
- **THEN** ответ `200 {"items": […], "total", "limit", "offset"}`, элементы — только со статусом `new`,
  новые первыми; `status=all` возвращает все

#### Scenario: Доступ
- **WHEN** те же маршруты запрашивают аноним, модератор и держатель ops-токена
- **THEN** ответы `401`, `403` и отказ `account_auth` соответственно; администратор получает `200`

#### Scenario: Смена статуса
- **WHEN** администратор отправляет `PATCH /api/admin/leads/{lead_id}` с
  `{"status": "closed", "closed_reason": "declined", "admin_note": "…"}`
- **THEN** ответ `200 {"item": …}` с новыми `status_changed_at` и `status_changed_by`, событие
  `lead_updated` с `payload = {lead_id, status, closed_reason}`
- **AND** статус вне `{new, contacted, closed}` или причина вне
  `{pilot_started, declined, no_response, spam}` отвечают `422`

#### Scenario: Удаление и выключенный флаг
- **WHEN** администратор удаляет существующую заявку
- **THEN** ответ `200 {"ok": true}`, строки нет, событие `lead_deleted` с `lead_id`; неизвестный
  `lead_id` отвечает `404` с `code = not_found`
- **AND** при `LEADS_ENABLED=false` и существующих строках `GET /api/admin/leads` отвечает `200` с ними,
  а `POST /api/public/leads` — `404` даже с неполным телом (раньше `422`)

### Requirement: Срок хранения заявок
Система SHALL удалять строки `leads` старше `LEADS_RETENTION_DAYS` (по умолчанию 365, допустимо
30…3650) и SHALL обнулять поле `ip` у строк старше `security_audit_retention_days` (180 дней) в том же
часовом проходе `purge_if_due`, который чистит журнал безопасности.

#### Scenario: Контакты удаляются по сроку
- **WHEN** строка заявки старше `LEADS_RETENTION_DAYS` и наступает часовой проход
- **THEN** строка удалена; строки моложе срока не тронуты

#### Scenario: IP обнуляется через 180 дней
- **WHEN** строка старше `security_audit_retention_days`, но моложе `LEADS_RETENTION_DAYS`
- **THEN** поле `ip` становится `NULL`, остальные поля строки не меняются

#### Scenario: Срок вне диапазона
- **WHEN** `LEADS_RETENTION_DAYS` задан меньше 30 или больше 3650
- **THEN** настройки не проходят валидацию, сервис не стартует

### Requirement: Страницы лендинга и политики в артефакте статики
Система SHALL собирать `business/index.html`, `en/business/index.html`, `privacy/index.html` и
`llms.txt` в артефакт `dist/frontend/` тем же `scripts/build_frontend.py` из одного источника на
страницу, SHALL генерировать JSON-LD лендинга при сборке из словаря `landing.i18n.js`, и SHALL
выкладывать новые файлы до `index.html` и `runtime-config.js`.

#### Scenario: Артефакт полон
- **WHEN** выполняется `python scripts/build_frontend.py --api-base-url … --leads-enabled`
- **THEN** в `dist/frontend/` есть `business/index.html`, `en/business/index.html`, `privacy/index.html`,
  `llms.txt`, `landing.css`, `landing.js`, `og-business.png`; ссылки на ассеты лендинга несут штамп `?v=`
- **AND** `runtime-config.js` несёт `leadsEnabled: true`; `landing.i18n.js` в артефакт не попадает

#### Scenario: Английская версия из одного источника
- **WHEN** собирается `en/business/index.html`
- **THEN** каждый якорь `LANDING_EN_HEAD_REPLACEMENTS` найден, документ несёт `lang="en"`, ключи ru и en в
  `landing.i18n.js` совпадают, каждый узел `data-i18n` — листовой, без вложенных тегов

#### Scenario: JSON-LD из словаря
- **WHEN** собирается любая из версий лендинга
- **THEN** каждый блок `application/ld+json` разбирается, `inLanguage` совпадает с языком страницы,
  вопросы и ответы `FAQPage` равны видимым `h3` и первым абзацам ответов, `Offer` несёт
  `availability = https://schema.org/PreOrder` без цены

#### Scenario: Порядок выкладки
- **WHEN** выполняется `deploy.yml`
- **THEN** SFTP создаёт `business`, `privacy`, `en/business` и кладёт новые файлы до `index.html` и
  `runtime-config.js`; smoke проверяет `/business/`, `/en/business/`, `/privacy/` и `leadsEnabled`

### Requirement: Уведомление о cookie и ссылка на политику на всём сайте
Система SHALL показывать на `/`, `/business/` и `/privacy/` статичную плашку «Сайт использует cookie
и Яндекс.Метрику» со ссылкой на `/privacy/` и кнопкой «Понятно», запоминая закрытие в `localStorage`
(`ainewsdesk.cookieNotice`), SHALL показывать ссылку на политику в футере витрины, и SHALL NOT
включать `clickmap` и `webvisor` Метрики на лендинге.

#### Scenario: Первый визит
- **WHEN** в `localStorage` нет ключа `ainewsdesk.cookieNotice`
- **THEN** плашка видна над футером, не перекрывает кнопку формы, кнопка «Понятно» не меньше 44px;
  без JavaScript плашка остаётся видимой

#### Scenario: Закрытие
- **WHEN** посетитель нажимает «Понятно» (мышью, Enter или Esc)
- **THEN** плашка скрыта атрибутом `hidden`, не прозрачностью; ключ записан; при следующей загрузке
  плашки нет

#### Scenario: Витрина
- **WHEN** собирается `index.html` витрины
- **THEN** оба словаря `i18n.js` содержат ключи `footer.business`, `footer.privacy` и `cookie.*`,
  футер несёт обе ссылки

#### Scenario: Метрика на лендинге
- **WHEN** собирается `business/index.html`
- **THEN** код счётчика несёт `clickmap:false` и `webvisor:false`

### Requirement: Переключатель страницы «Для бизнеса» в кабинете администратора
Система SHALL позволять только администратору включать и выключать страницу `/business/` из кабинета
без деплоя, SHALL хранить состояние в базе и по умолчанию считать страницу выключенной, и SHALL NOT
принимать заявки, пока страница выключена.

#### Scenario: Страница выключена по умолчанию
- **WHEN** сервис запущен на базе, где администратор ещё не включал страницу
- **THEN** `GET /api/public/landing` отвечает `200 {"enabled": false, "leads_enabled": false}` с
  `Cache-Control: no-store`
- **AND** посетитель `/business/` или `/en/business/` попадает на `/` или `/en/`, ссылки на страницу
  на витрине и в политике скрыты

#### Scenario: Администратор включает страницу
- **WHEN** администратор включает переключатель в карточке «Страница «Для бизнеса»» вкладки «Доступ»
- **THEN** `PUT /api/admin/landing` с `{"enabled": true}` отвечает `200` с состоянием, временем и
  автором изменения, в журнале — событие `landing_toggled`
- **AND** следующая загрузка `/business/` показывает страницу, ссылки на неё видны
- **AND** состояние переживает перезапуск сервиса

#### Scenario: Приём закрыт, пока страница выключена
- **WHEN** `LEADS_ENABLED=true`, а страница выключена
- **THEN** `POST /api/public/leads` отвечает `404` даже с неполным телом, `leads_enabled` в
  `GET /api/public/landing` равен `false`
- **AND** заявки, собранные раньше, остаются доступны администратору и удаляются по запросу субъекта

#### Scenario: Предпросмотр выключенной страницы
- **WHEN** выключенная страница открыта с `?preview=1`
- **THEN** страница остаётся открытой и показывает плашку предпросмотра, вместо формы — адрес почты

#### Scenario: Доступ к переключателю
- **WHEN** `GET` или `PUT /api/admin/landing` приходит от анонима, модератора или с общим токеном
- **THEN** ответ `401` анониму и `403` модератору и токену, состояние не меняется
- **AND** `PUT` с чужим `Origin` отвечает `403`, тело без логического `enabled` — `422`

#### Scenario: Сервис недоступен
- **WHEN** страница не получила ответ `GET /api/public/landing` за четыре секунды
- **THEN** страница остаётся открытой: переключатель — решение о публикации, а не контроль доступа к
  статическим файлам
