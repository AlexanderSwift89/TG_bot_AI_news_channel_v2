# service-v1 Specification Delta: surface-actions-after-publication-v1

## Статус и границы

Требования ниже проверяются автотестами `tests/test_surface_publications.py`
(раздел «after publication, the work is not over»), `tests/test_surface_api.py`
и `tests/test_surface_ui.py`. Совместимость — `tests/test_surface_dispatch.py`,
`tests/test_auth_matrix.py`, `tests/test_messenger_render.py`.

Change уточняет `messenger-post-format-v1` в одной точке: у поверхности с
общей версией `actions` содержит `adapt` и `edit`, а кабинет направляет их
держателю версии. Остальные требования `publication-surfaces-v1`,
`max-surface-v1` и `messenger-post-format-v1` остаются в силе.

## ADDED Requirements

### Requirement: Действия доступны после публикации и после снятия
Система SHALL предлагать действия `adapt`, `edit` и `publish` для публикации
на поверхности в состояниях `idle`, `scheduled`, `published`, `failed` и
`retracted`; в состоянии `claimed` действия SHALL отсутствовать.

#### Scenario: Опубликованная карточка
- **WHEN** публикация в состоянии `published`
- **THEN** `describe()["actions"]` содержит `publish`, `retract`, `adapt`, `edit`
- **AND** кабинет показывает кнопку «Опубликовать заново» вместо «Опубликовать»

#### Scenario: Снятая карточка
- **WHEN** публикация снята (`retracted`)
- **THEN** `describe()["actions"]` содержит `publish`, `adapt`, `edit`
- **AND** `external_id` и `external_url` пусты

### Requirement: Переопубликация заменяет сообщение в канале
Система SHALL при публикации строки, у которой есть сообщение в канале,
сначала снять это сообщение и его ответы с источниками, затем отправить
текущую версию; отказ снятия SHALL не блокировать отправку. Версию, которой
поверхность откажет до сети как длинной, система SHALL NOT предварять
снятием.

#### Scenario: Прежнее сообщение снимается перед новым
- **WHEN** опубликованная строка публикуется снова после правки версии
- **THEN** адаптер получает `retract` с прежним `external_id` и `followup_ids`, затем `publish` новой версии
- **AND** `external_id` строки — идентификатор нового сообщения, `last_error` пуст

#### Scenario: Окно удаления прошло
- **WHEN** `retract` прежнего сообщения отказывает (`SurfaceError`)
- **THEN** новая версия всё равно отправляется, состояние `published`
- **AND** `last_error` содержит «прежнее сообщение не удалено (…) — удалите его в канале вручную»

#### Scenario: После снятия нечего удалять
- **WHEN** строка была снята и публикуется снова
- **THEN** адаптер не получает `retract` перед `publish`

#### Scenario: Новая версия длиннее лимита
- **WHEN** опубликованная строка публикуется снова с версией длиннее лимита поверхности
- **THEN** адаптер не получает `retract`, прежнее сообщение остаётся в канале
- **AND** строка — `failed` с отказом «текст длиннее лимита», `external_id` прежний

### Requirement: Кнопки последователя действуют на общую версию
Кабинет SHALL показывать «Адаптировать» и «Править версию» на карточке
поверхности с общей версией и SHALL направлять их держателю версии.

#### Scenario: Правка с карточки MAX
- **WHEN** модератор нажимает «Править версию» на карточке MAX при включённом Telegram
- **THEN** открывается редактор «Версия для Telegram · <канал>» с текстом общей версии
- **AND** подсказка кнопки называет обе поверхности

#### Scenario: Адаптация с карточки MAX
- **WHEN** модератор нажимает «Адаптировать» на карточке MAX при включённом Telegram
- **THEN** вызывается `POST …/surfaces/{telegram}/adapt`
- **AND** обе карточки показывают обновлённую общую версию

## MODIFIED Requirements

### Requirement: Общая версия Telegram и MAX (из messenger-post-format-v1)
`describe(max)["actions"]` содержит `adapt` и `edit`; ограничение действует
на уровне API (`PUT …/content` и `POST …/adapt` для последователя — 400), а
кабинет направляет кнопки держателю.
