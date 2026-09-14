# service-v1 Specification Delta: messenger-post-format-v1

## Статус и границы

Требования ниже проверяются автотестами `tests/test_messenger_render.py`,
`tests/test_telegram_render.py`, `tests/test_max_render.py`, `tests/test_max_api.py`,
`tests/test_surface_publications.py`, `tests/test_surface_api.py`,
`tests/test_surface_error_reporting.py` и `tests/test_surface_ui.py`.
Совместимость с уже действующими гарантиями — `tests/test_surface_dispatch.py`,
`tests/test_auth_matrix.py`, `tests/test_dzen_feed.py`.

Change не отменяет ни одного требования `publication-surfaces-v1`,
`max-surface-v1` (кроме бюджета адаптации MAX и нумерованных источников,
которые заменяются требованиями ниже), `ai-news-web-service-v1` и
`moderator-roles-admin-v1`. Публикация на сайт, обязательность модерации,
обложки, перевода, длины тела и RU/EN-квота остаются в силе без изменений.

## ADDED Requirements

### Requirement: Единый пост мессенджера
Система SHALL формировать для поверхностей Telegram и MAX один и тот же текст
публикации: жирный заголовок (первая строка версии), тезисы, ссылку на сайт
`Читать на {host}` (host из `PUBLIC_SITE_BASE_URL`, при его отсутствии —
«Читать на сайте») и строку авторства; заголовок и тезисы SHALL укладываться
в 700 видимых знаков.

#### Scenario: Один payload — один текст на обеих поверхностях
- **WHEN** один и тот же `SurfacePayload` рендерится адаптерами Telegram и MAX
- **THEN** `RenderedPost.text` и `RenderedPost.followups` совпадают
- **AND** `RenderedPost.limit` у обоих равен 700

#### Scenario: Ссылка на сайт и авторство не входят в бюджет
- **WHEN** заголовок и тезисы занимают ровно 700 видимых знаков
- **THEN** `RenderedPost.visible_length` равен 700 и `over_budget` ложен
- **AND** текст содержит `<a href="{public_url}">Читать на {host}</a>` и `<i>{credit}</i>`
- **AND** `public_url` для Telegram и MAX — адрес архивной карточки `/?week={week_key}#post-{id}` (дайджест — `#digest`), а не slug Дзена `/news/{date}-{prefix}`

#### Scenario: Текст длиннее 700 отклоняется без обрезки
- **WHEN** заголовок и тезисы занимают 701 видимый знак
- **THEN** `publish` отказывает с сообщением «текст длиннее лимита — 701 из 700»
- **AND** ни один запрос к площадке не выполняется

### Requirement: Список источников отдельным сообщением
Система SHALL отправлять список источников отдельным сообщением-ответом на
пост, где каждая строка — порядковый номер и гиперссылка с полным названием
источника (при отсутствии названия — адрес), и SHALL резать список на
несколько сообщений по лимиту площадки.

#### Scenario: Источники не в посте, а в ответе
- **WHEN** у материала есть источники
- **THEN** `RenderedPost.text` не содержит «Источники»
- **AND** `RenderedPost.followups[0]` начинается с `Источники:` и содержит `1. <a href="{url}">{title}</a>`
- **AND** название экранировано как HTML

#### Scenario: Длинный список режется на несколько ответов
- **WHEN** пятьдесят источников с длинными названиями не помещаются в одно сообщение
- **THEN** `followups` содержит более одного сообщения, каждое не длиннее лимита площадки по видимому тексту
- **AND** второе и последующие начинаются с `Источники (продолжение):`
- **AND** нумерация сквозная и все источники присутствуют

#### Scenario: Материал без источников
- **WHEN** у материала нет источников
- **THEN** `followups` пуст и второе сообщение не отправляется

### Requirement: Доставка ответов и их снятие
Система SHALL отправлять ответы после поста как ответы на него, хранить их
идентификаторы и удалять их при снятии публикации; сбой ответа после
успешного поста SHALL фиксироваться как предупреждение на состоявшейся
публикации, а не как повод для повторной отправки.

#### Scenario: Telegram — ответ на пост
- **WHEN** пост ушёл `sendPhoto`/`sendMessage` с `message_id = M`
- **THEN** каждый элемент `followups` уходит `sendMessage` с `reply_parameters.message_id = M` и `parse_mode = HTML`
- **AND** `PublicationReceipt.followup_ids` содержит идентификаторы ответов

#### Scenario: MAX — ответ на пост
- **WHEN** пост ушёл `POST /messages` с `mid = M`
- **THEN** каждый элемент `followups` уходит `POST /messages` с `link = {type: reply, mid: M}` и `format = html`
- **AND** `PublicationReceipt.followup_ids` содержит `mid` ответов

#### Scenario: Ответ не доставлен
- **WHEN** пост принят площадкой, а отправка ответа отклонена
- **THEN** публикация записывается в состоянии `published`
- **AND** `surface_publications.last_error` содержит «пост отправлен, но список источников … не доставлен»
- **AND** повторная отправка не планируется

#### Scenario: Снятие удаляет ответы и пост
- **WHEN** модератор снимает публикацию с сохранёнными `followup_ids`
- **THEN** адаптер удаляет каждый ответ, затем пост
- **AND** ответ, уже удалённый вручную, не мешает удалению остальных и поста

### Requirement: Общая версия Telegram и MAX
Система SHALL публиковать в MAX версию текста поверхности Telegram, пока
существует включённая поверхность Telegram, и SHALL отклонять запись
собственной версии MAX в этом состоянии.

#### Scenario: MAX наследует версию Telegram
- **WHEN** у Telegram сохранена версия «Заголовок\n\n🚀 Тезис»
- **THEN** `build_payload` для MAX возвращает тот же текст
- **AND** `describe(max)["shared_from"]` называет вид, идентификатор и название поверхности Telegram
- **AND** `describe(max)["actions"]` содержит `adapt`, `edit` и `publish` — кабинет направляет первые два на версию Telegram

#### Scenario: Собственная версия MAX игнорируется
- **WHEN** у MAX сохранён override, а поверхность Telegram включена
- **THEN** `build_payload` для MAX возвращает версию Telegram или общий текст

#### Scenario: Запись версии MAX отклоняется
- **WHEN** модератор вызывает `PUT …/surfaces/{max}/content` или `POST …/surfaces/{max}/adapt`
- **THEN** ответ 400 с текстом «версия общая с Telegram «…» — адаптируйте и правьте её там»

#### Scenario: MAX без Telegram самостоятелен
- **WHEN** поверхности Telegram нет или она выключена
- **THEN** MAX публикует собственный override или общий текст
- **AND** `shared_from` равен `null`

#### Scenario: Бюджет адаптации
- **WHEN** запрашивается `GET /api/surfaces`
- **THEN** `adapt_budget` видов `telegram` и `max` равен 700
- **AND** `adapt_for_surface` для обоих видов использует один промпт `MESSENGER_ADAPT_SYSTEM_PROMPT`

### Requirement: Явная привязка действий к поверхности
Кабинет SHALL называть поверхность в каждом элементе, который на неё
действует, и открывать редактор версии на тексте, который реально уйдёт.

#### Scenario: Карточка называет вид
- **WHEN** отображается список поверхностей
- **THEN** перед названием канала стоит чип вида (`kind_title_ru` / `kind_title_en` из `describe()`)
- **AND** у каждой кнопки `title` и `aria-label` вида «{действие} — {вид} · {канал}»
- **AND** статус выполнения и подтверждения содержат «{вид} · {канал}»

#### Scenario: Редактор называет поверхность и показывает действующий текст
- **WHEN** модератор открывает «Править версию» у поверхности без собственной версии
- **THEN** заголовок диалога — «Версия для {вид} · {канал}»
- **AND** поле заполнено `effective_body`
- **AND** подсказка называет поверхности, которые получат этот же текст

#### Scenario: Отказ сохранения виден
- **WHEN** `PUT …/content` завершился ошибкой
- **THEN** сообщение показано под полем (выделено) и в строке состояния панели
- **AND** диалог остаётся открытым

### Requirement: Preflight для всех методов кабинета
Система SHALL разрешать в CORS каждый метод, которым кабинет обращается к API.

#### Scenario: PUT сохранения версии проходит preflight
- **WHEN** браузер шлёт `OPTIONS /api/moderation/{key}/surfaces/{id}/content` с `Access-Control-Request-Method: PUT` от разрешённого origin
- **THEN** ответ 200 и `access-control-allow-methods` содержит `PUT`

### Requirement: Дайджест в мессенджерах
Кабинет SHALL показывать блок «Внешние поверхности» во вкладке «Недельный
дайджест» и публиковать дайджест теми же адаптерами с `entity_kind=digest`.

#### Scenario: Дайджест рендерится как пост
- **WHEN** `build_payload` вызывается для `entity_kind=digest` на поверхности Telegram или MAX
- **THEN** `public_url` указывает на карточку архива `/?week={week_key}#digest`
- **AND** источники недели уходят ответами по тем же правилам

#### Scenario: Версия дайджеста отдельна от версии поста
- **WHEN** для Telegram сохранена версия с `entity_kind=digest`
- **THEN** `describe(telegram, "post", …)` не видит её как override

## MODIFIED Requirements

### Requirement: Публикация в MAX (из max-surface-v1)
Лимит адаптации MAX — 700 знаков (общий с Telegram), а не 3600; источники
уходят отдельным сообщением с названиями, а не номерами в тексте. Платформенный
лимит 4000 сохраняется для нарезки ответов.
