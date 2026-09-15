# service-v1 Specification Delta: desk-publication-reliability-v1

## Статус и границы

Требования ниже проверяются автотестами
`tests/test_desk_publication_reliability.py`,
`tests/test_desk_publication_reliability_ui.py`,
`tests/test_manual_saturday_post.py` и обновлёнными сценариями
`tests/test_scheduled_publication.py`,
`tests/test_weekly_digest_regeneration.py`. Совместимость —
`tests/test_scheduler_tick.py`, `tests/test_surface_api.py`,
`tests/test_surface_publications.py`, `tests/test_generation_profile_ui.py`.

Change уточняет `manual-publish-schedule-v1` (суббота), `publication-surfaces-v1`
(происхождение версий), `generation-tuning-presets-v1` (переключение пресета) и
`editorial-desk-date-grouping-v1` (какой пост открывает день). Остальные их
требования остаются в силе.

## MODIFIED Requirements

### Requirement: Суббота и одобренный ручной пост
Система SHALL публиковать одобренный ручной субботний черновик без назначенного
момента в общее `publish_time`, как пост будня; без одобренного черновика
суббота SHALL оставаться `skip_day`.

#### Scenario: До общего времени
- **WHEN** в субботу есть черновик `approved` без назначенного момента, tick выполняется до `publish_time`
- **THEN** `action = waiting_publish_time`, `draft_id` — этот черновик, публикаций нет

#### Scenario: В общее время
- **WHEN** тот же tick выполняется в `publish_time` или позже
- **THEN** черновик опубликован на субботнюю дату, `action = daily_published`
- **AND** следующий tick возвращает `already_published`

#### Scenario: Назначенный момент
- **WHEN** у субботнего `approved`-черновика назначен момент
- **THEN** до момента tick возвращает `waiting_manual_publish_time`, в момент или позже — `scheduled_published`

#### Scenario: Автопубликация выключена
- **WHEN** `scheduler_auto_publish_approved=false`
- **THEN** суббота остаётся `skip_day`, публикует модератор

### Requirement: Публикуется одобренная версия дня
Система SHALL в `publish_time` или позже публиковать версию дня в статусе
`approved`, даже если она не самая новая.

#### Scenario: Старая версия одобрена, новая ждёт модерации
- **WHEN** версия 1 возвращена в работу и одобрена, версия 2 — `awaiting_moderation`
- **THEN** tick в `publish_time` возвращает `daily_published` с `draft_id` версии 1, `published_posts` содержит версию 1
- **AND** версия 2 остаётся `awaiting_moderation`

#### Scenario: До общего времени
- **WHEN** тот же день, tick до `publish_time`
- **THEN** `action = daily_draft_prepared`, `draft_id` — версия 2

### Requirement: Дайджест переживает отказ провайдера обложки
Система SHALL сохранять собранный дайджест при отказе провайдера изображений,
заимствуя обложку у поста недели.

#### Scenario: Обложка заимствована
- **WHEN** воскресный tick собирает дайджест, провайдер изображений не вернул обложку, у дайджеста её нет
- **THEN** `action = digest_built`, `weekly_summaries.image_url` равен `image_url` самого свежего публичного поста окна
- **AND** `metadata_json` содержит `image_fallback = inherited_post_cover`, `image_inherited_from = <draft_id>`, `image_generation_error`
- **AND** обложка привязана к дайджесту в `post_image_links`
- **AND** следующий tick возвращает `digest_awaiting_moderation`, а не собирает заново

#### Scenario: Заимствовать нечего
- **WHEN** ни у одного публичного поста окна нет обложки и она обязательна
- **THEN** `action = digest_generation_failed` с причиной, строка дайджеста не создаётся

#### Scenario: Собственная обложка заменяет заимствованную
- **WHEN** `regenerate-image` вернул обложку
- **THEN** `image_url` меняется, `image_fallback`, `image_inherited_from`, `image_generation_error` сняты

## ADDED Requirements

### Requirement: Автоматическая адаптация для поверхностей
Система SHALL после каждой генерации черновика дня, перегенерации и сборки
дайджеста ставить в очередь адаптацию материала для каждой включённой
поверхности со своей версией и выполнять её на рабочем потоке.

#### Scenario: Новый черновик
- **WHEN** создан черновик дня, включены Telegram и MAX
- **THEN** задание `adaptation` для черновика имеет `status = done`, `total = 1`, `done = 1`
- **AND** у Telegram `has_override = true`, `adapted_by = telegram`; MAX наследует версию Telegram

#### Scenario: Отказ одной поверхности
- **WHEN** модель не ответила для Дзена, ответила для Telegram
- **THEN** `status = failed`, `errors = {<dzen>: <причина>}`, у Telegram версия есть, у Дзена — `adapt_error = <причина>`, `has_override = false`

#### Scenario: Выключатель
- **WHEN** `surface_auto_adapt = false` или нет поверхностей со своей версией
- **THEN** задание не создаётся, `adaptation = null`

#### Scenario: API
- **WHEN** запрошен `GET /api/moderation/{entity_key}/surfaces`
- **THEN** ответ содержит `adaptation` (задание или `null`) и `adapt_error` у каждой поверхности

### Requirement: Прогресс адаптации в кабинете
Кабинет SHALL показывать прогресс-бар, пока адаптация выполняется, и строку
результата, когда она закончилась.

#### Scenario: Автоматическое задание
- **WHEN** панель поверхностей получила `adaptation.status` pending или running
- **THEN** под списком виден определённый бар `done/total` с названием текущей поверхности, панель опрашивает API каждые 3 с
- **AND** при `done`/`failed` бар сменяется строкой результата

#### Scenario: Ручное «Адаптировать»
- **WHEN** нажата кнопка на карточке или в диалоге версии
- **THEN** до ответа виден бегущий бар, после — строка «выполнена» или «не выполнена: причина»

### Requirement: Переключение пресета явное и подтверждённое
Кабинет SHALL переключать пресет только кнопкой «Применить пресет» после
подтверждения и всегда называть активный пресет.

#### Scenario: Выбор в списке
- **WHEN** модератор выбрал другой пресет в списке
- **THEN** пресет не переключён, кнопка «Применить пресет» активна, строка называет активный пресет и ожидающий выбор

#### Scenario: Применение
- **WHEN** нажата кнопка и подтверждение принято
- **THEN** отправлен `POST /api/moderation/generation/profile/activate`, строка называет новый пресет с сетью и моделью, выбор переживает перезагрузку страницы
- **AND** отказ от подтверждения возвращает список к активному пресету

#### Scenario: Диалог
- **WHEN** нажато «Сделать активным» в диалоге тонких настроек
- **THEN** запрашивается то же подтверждение

### Requirement: Модель в поле «Текст поста (LLM)»
API SHALL отдавать `model` на каждой опции `content_options`/`image_options`
`GET /api/moderation/providers`, а кабинет SHALL показывать её рядом с сетью.

#### Scenario: Опции
- **WHEN** активен пресет с `content_model = deepseek-v4-pro`
- **THEN** опция `deepseek` подписана `DeepSeek · deepseek-v4-pro`, `auto` — моделью сети, к которой разрешается конфигурация, `local` — без модели

### Requirement: День открывается на опубликованном или одобренном посте
Кабинет SHALL при открытии дня выбирать публичный пост, затем `published`,
`approved`, `awaiting_moderation`, `expired_sla`, и только затем первый в
списке.

#### Scenario: Одобренная старая версия
- **WHEN** день содержит `awaiting_moderation` (новее) и `approved` (старее)
- **THEN** при открытии дня выбрана `approved`-версия
