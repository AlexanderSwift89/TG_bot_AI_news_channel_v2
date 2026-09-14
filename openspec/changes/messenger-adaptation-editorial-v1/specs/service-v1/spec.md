# service-v1 Specification Delta: messenger-adaptation-editorial-v1

## Статус и границы

Требования ниже проверяются автотестами `tests/test_messenger_editorial.py`,
`tests/test_messenger_render.py`, `tests/test_telegram_render.py`,
`tests/test_max_render.py`, `tests/test_max_api.py`,
`tests/test_surface_publications.py`, `tests/test_surface_api.py`,
`tests/test_surface_ui.py`.

Change не отменяет `publication-surfaces-v1`, `max-surface-v1`,
`editorial-review-agents-v1`, `manual-editorial-cycles-v1`. Он заменяет
требование «Список источников отдельным сообщением» из
`messenger-post-format-v1` на публикацию одного сообщения и добавляет цикл
автор → редактор на адаптации Telegram/MAX. Дзен, сайтная генерация и
`EDITORIAL_REVIEW_MAX_ROUNDS` сайта остаются в силе.

## ADDED Requirements

### Requirement: Цикл автор — редактор на адаптации мессенджера
Система SHALL после авторского rewrite короткой версии для Telegram и MAX
прогонять текст через агента-редактора по рубрике мессенджера не более
`MESSENGER_EDITORIAL_REVIEW_MAX_ROUNDS` раундов (по умолчанию 3, не больше 3)
и SHALL останавливаться раньше, если редактор признал текст готовым.

#### Scenario: Одобрение на первом раунде
- **WHEN** автор вернул короткую версию и редактор ответил `approve` без
  блокирующих замечаний и без оценок ниже порога
- **THEN** ревизии автора не вызываются
- **AND** сохранённая версия — текст автора после `normalize_messenger_layout`

#### Scenario: Правка внутри бюджета
- **WHEN** редактор на раунде 1 потребовал `revise`
- **THEN** автор выпускает новую версию, редактор читает её на раунде 2
- **AND** в протокол попадают оба вердикта, публикуется лучший прочитанный текст

#### Scenario: Local и выключенный редактор
- **WHEN** `content_provider=local` или `EDITORIAL_REVIEW_ENABLED=false` или
  `MESSENGER_EDITORIAL_REVIEW_MAX_ROUNDS=0`
- **THEN** цикл редактора не вызывается
- **AND** адаптация возвращает нормализованный текст автора (для local —
  обрезку канона, как раньше)

#### Scenario: Дзен без этого цикла
- **WHEN** адаптируется поверхность `dzen`
- **THEN** вызывается только авторский rewrite Дзена
- **AND** `normalize_structure` сайта по-прежнему применяется к телу Дзена

### Requirement: Рубрика короткой версии
Система SHALL оценивать адаптацию мессенджера по критериям `grounding`,
`topic_relevance`, `structure`, `specificity`, `no_meta`, `format`, `language`,
где `structure` требует заголовок первой строкой и 3–5 тезисов с эмодзи,
разделённых пустой строкой, а `grounding` сверяется с каноническим `body_ru`,
а не с RSS.

#### Scenario: Канон — единственный источник фактов
- **WHEN** формируется запрос редактору или фактчекеру адаптации
- **THEN** в него входит канонический русский текст материала
- **AND** утверждение, которого нет в каноне, становится блокером `grounding`

### Requirement: Дополнительные циклы версии поверхности
Система SHALL принимать запрос модератора на дополнительные циклы редактуры
сохранённой версии Telegram/MAX числом от 1 до 5 и SHALL отказывать, если
редактора вызвать нельзя.

#### Scenario: Ручной прогон по override
- **WHEN** модератор вызывает `POST /api/moderation/{key}/surfaces/{id}/review`
  с `rounds` от 1 до 5 и у поверхности есть `body_override`
- **THEN** цикл идёт по сохранённому тексту, канон не переписывается заново
- **AND** ответ содержит потраченные раунды, вердикт, `body_changed` и новую версию

#### Scenario: Нет версии
- **WHEN** override отсутствует
- **THEN** ответ 409 с текстом, что сначала нужна адаптация

#### Scenario: Нет редактора
- **WHEN** провайдер `local` или `EDITORIAL_REVIEW_ENABLED=false`
- **THEN** ответ 409 до первого обращения к модели

#### Scenario: Общая версия MAX
- **WHEN** MAX наследует версию Telegram
- **THEN** `POST …/review` на MAX даёт 400 «версия общая с Telegram»

#### Scenario: Идемпотентность
- **WHEN** тот же `request_id` приходит повторно
- **THEN** цикл не запускается второй раз
- **AND** возвращается текущая сохранённая версия

### Requirement: Вёрстка тезисов короткой версии
Система SHALL хранить и отдавать адаптацию мессенджера как заголовок и тезисы,
где каждый тезис начинается с новой строки и отделён от предыдущего пустой
строкой, и SHALL не прогонять этот текст через `normalize_structure`.

#### Scenario: Соседние строки не склеиваются
- **WHEN** модель вернула заголовок и два тезиса подряд без пустых строк
- **THEN** `normalize_messenger_layout` вставляет пустую строку между ними
- **AND** `RenderedPost.text` содержит `\n\n` между тезисами

#### Scenario: Несколько тезисов в одной строке
- **WHEN** в одной строке стоят два фрагмента, каждый начинается с эмодзи
- **THEN** они становятся отдельными тезисами, разделёнными пустой строкой

### Requirement: Протокол адаптации в версии поверхности
Система SHALL сохранять протокол редактуры и логи промптов адаптации в
`surface_content.metadata_json` и SHALL отдавать протокол в `describe()`.

#### Scenario: Адаптация пишет протокол
- **WHEN** «Адаптировать» завершилось при включённом редакторе
- **THEN** `describe()["editorial_review"]` содержит вердикт, раунды и оценки
- **AND** логи `surface_adapt_*` / `messenger_editorial_*` не попадают в
  `prompt_logs` следующего сайтного черновика

#### Scenario: Ручная правка снимает вердикт
- **WHEN** модератор сохраняет текст кнопкой «Сохранить версию»
- **THEN** ключи `editorial_review_*` с версии снимаются
- **AND** тело сохраняется как `adapted_by=manual`

## MODIFIED Requirements

### Requirement: Единый пост мессенджера (из messenger-post-format-v1)
Система SHALL формировать для Telegram и MAX один и тот же текст публикации:
жирный заголовок, тезисы через пустую строку, ссылку «Читать на {host}» и
строку авторства; заголовок и тезисы SHALL укладываться в 700 видимых знаков.
`RenderedPost.followups` SHALL быть пуст.

#### Scenario: Один payload — один текст, без ответов
- **WHEN** один `SurfacePayload` рендерится адаптерами Telegram и MAX
- **THEN** `RenderedPost.text` совпадает
- **AND** `RenderedPost.followups` у обоих пуст
- **AND** `RenderedPost.limit` равен 700

#### Scenario: Источники не в канале
- **WHEN** у материала есть источники
- **THEN** `RenderedPost.text` не содержит «Источники»
- **AND** ни одно follow-up сообщение не формируется
- **AND** ссылка «Читать на {host}» присутствует, если задан `public_url`

### Requirement: Доставка ответов и их снятие (из messenger-post-format-v1)
Новые публикации SHALL не отправлять ответы. Система SHALL по-прежнему
удалять сохранённые `followup_ids` при снятии публикации, чтобы посты,
вышедшие до этого change, не оставляли в канале ответы «Источники:».

#### Scenario: Новая публикация — одно сообщение
- **WHEN** адаптер публикует свежий пост
- **THEN** выполняется один вызов отправки поста
- **AND** `PublicationReceipt.followup_ids` пуст

#### Scenario: Снятие старого поста с ответами
- **WHEN** модератор снимает публикацию с непустыми `followup_ids`
- **THEN** адаптер удаляет каждый ответ, затем пост
- **AND** уже удалённый вручную ответ не мешает удалению остальных и поста

### Requirement: Дайджест в мессенджерах (из messenger-post-format-v1)
Дайджест публикуется тем же одним сообщением; источники недели не уходят
ответами.

#### Scenario: Дайджест рендерится как пост
- **WHEN** `build_payload` вызывается для `entity_kind=digest`
- **THEN** `public_url` указывает на `/digest/{week_key}`
- **AND** `followups` пуст
