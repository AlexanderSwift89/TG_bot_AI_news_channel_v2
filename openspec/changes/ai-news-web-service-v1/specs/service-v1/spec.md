# service-v1 Specification Delta

## Статус и границы

Требования ниже относятся к Stage 1 MVP и проверяются текущим кодом и автотестами либо pending-ручными сценариями из `docs/manual-scenarios-checklist.md`. Инфраструктурные возможности после MVP перечислены отдельно и не являются заявленным поведением текущей версии.

## ADDED Requirements

### Requirement: Расписание публикаций
Система SHALL выполнять публикации по расписанию в таймзоне `Europe/Moscow`.

#### Scenario: Публикация в рабочий день
- **WHEN** наступает Пн-Пт и scheduler tick выполняется в `publish_time` или позже
- **THEN** сервис создаёт или использует daily draft и публикует его только при статусе `approved`
- **AND** действие approve само по себе публикацию не запускает
- **AND** авторизованный `POST /ops/publish-approved` является отдельным немедленным override без проверки времени

#### Scenario: Поведение в субботу
- **WHEN** наступает суббота
- **THEN** публикация не выполняется

#### Scenario: Воскресный дайджест
- **WHEN** наступает воскресенье и scheduler tick выполняется в `publish_time` или позже
- **THEN** сервис формирует weekly digest по предыдущим пяти рабочим дням и сохраняет его в `weekly_summaries`
- **AND** digest доступен через отдельный API и не создаёт запись в ежедневном `published_posts`

### Requirement: Обязательная модерация
Система SHALL требовать ручное подтверждение перед публикацией.

#### Scenario: Черновик ожидает модерацию
- **WHEN** ежедневный черновик сформирован
- **THEN** его статус становится `awaiting_moderation`
- **AND** черновик доступен модератору в защищенном разделе

#### Scenario: Напоминания о дедлайне
- **WHEN** до дедлайна модерации остается 60 и 30 минут
- **THEN** runtime определяет due reminder и пишет его в stdout
- **AND** доставка уведомления во внешний канал не входит в MVP
- **AND** при default `moderation_sla_minutes=30` значение 60 минут не достигается

#### Scenario: Нарушение SLA
- **WHEN** статус `approved` не получен до `moderation_deadline_at`, вычисленного как `created_at + moderation_sla_minutes`
- **THEN** статус черновика становится `expired_sla`
- **AND** публикация переводится в `skipped`
- **AND** автопубликация не выполняется

### Requirement: Контент ежедневного поста
Система SHALL формировать единый аналитический RU-материал по выбранным статьям и выводить ссылки на использованные источники отдельным блоком после текста.

#### Scenario: Базовый состав поста
- **WHEN** выбран итоговый набор новостей
- **THEN** генерируется самостоятельный аналитический материал на русском языке, а не список ссылок или независимых карточек
- **AND** текст начинается с факта или вопроса и не содержит мета-описаний процесса сборки
- **AND** ссылки сохраняются отдельно в `source_links`
- **AND** UI выводит `source_links` после `body_ru` в нижнем блоке `Статьи-источники`
- **AND** `_generate_post_local()` формирует детерминированный аналитический RU-текст без URL, без независимых bullet-карточек и без фраз вроде `Тема дня:`

#### Scenario: Публичная мета-строка
- **WHEN** пост отображается в публичной ленте
- **THEN** мета-строка имеет вид `Публикация: HH:MM · D месяц YYYY · Язык: RU`

#### Scenario: Аудит промптов для модератора
- **WHEN** черновик сформирован
- **THEN** использованные content/image prompts сохраняются в `metadata_json.prompt_logs_json`
- **AND** авторизованный модератор может просмотреть их в кабинете/pipeline и через `GET /api/moderation/{draft_id}/prompts`

#### Scenario: Живые RSS при заданных лентах
- **WHEN** в `.env` заданы `RSS_URLS`
- **THEN** collector забирает текущие статьи из лент (заголовок, описание, permalink)
- **AND** URL самой ленты не попадает в `source_links`
- **AND** `body_ru` анализирует эти статьи, а не перечисляет адреса фидов

#### Scenario: Локальный source collector
- **WHEN** `SOURCE_PROVIDER=local` или `auto` при пустых RSS/GNews
- **THEN** возвращается встроенный демо-корпус статей с реалистичными заголовками и permalink
- **AND** служебные строки `RSS item from {url}` и URL `{feed}/article` не используются
- **AND** offline image provider сохраняет отображаемый inline SVG в `image_url`
- **AND** при непустых `RSS_URLS` или `GNEWS_API_KEY` collector всё равно забирает живые материалы (как при `auto`); `real` всегда ходит в сеть

#### Scenario: Подготовка prompt для изображения
- **WHEN** финальный `body_ru` готов
- **THEN** сервис выполняет отдельный вызов DeepSeek или GigaChat
- **AND** передаёт `body_ru` вместе со специализированным system prompt для image-prompt generation
- **AND** передаёт полученный image prompt в YandexART
- **AND** локальная шаблонная сборка prompt не считается выполнением этого требования для YandexART

Implementation status: отдельный DeepSeek/GigaChat-вызов по полному `body_ru` реализован для YandexART; результат второго вызова передаётся image provider. Локальный prompt используется только offline image provider.

#### Scenario: Обязательность изображения
- **WHEN** изображение к посту не сгенерировано
- **THEN** публикация запрещена
- **AND** пост получает финальный статус `skipped` с указанием причины

### Requirement: Языковая квота и fallback
Система SHALL стремиться к квоте `70% RU / 30% EN` среди итоговых карточек.

#### Scenario: Квота соблюдена
- **WHEN** качество источников достаточно
- **THEN** итоговый набор карточек соответствует целевой квоте

#### Scenario: Квота не может быть соблюдена без потери качества
- **WHEN** доступные источники не позволяют сохранить целевой баланс
- **THEN** допускается отклонение от квоты
- **AND** причина отклонения сохраняется в `post_drafts.metadata_json`

### Requirement: Машина состояний поста
Система SHALL поддерживать корректные переходы состояния поста.

#### Scenario: Номинальный переход
- **WHEN** создается новый черновик
- **THEN** переходы соответствуют `draft_created -> awaiting_moderation -> approved -> published`

#### Scenario: Reject
- **WHEN** модератор выбирает `rejected`
- **THEN** финальное состояние публикации — `skipped`

#### Scenario: Regenerate до дедлайна
- **WHEN** модератор запрашивает `regenerate` до дедлайна и лимит попыток не исчерпан
- **THEN** текущий черновик получает `superseded`
- **AND** создается новый `draft_id` в `awaiting_moderation`
- **AND** дедлайн не продлевается
- **AND** новый draft копирует текст, изображение и ссылки; повторный вызов провайдеров в Stage 1 не выполняется

### Requirement: Хранение и идемпотентность
Система SHALL сохранять историю и предотвращать некорректные повторные действия.

#### Scenario: Аудит событий
- **WHEN** успешно выполняется `approve`, `reject` или `regenerate`
- **THEN** действие записывается в `moderation_events`
- **AND** неуспешная авторизация и ошибки внешних API не имеют отдельной гарантированной audit-записи в Stage 1

#### Scenario: Анти-дубликация
- **WHEN** обрабатываются входящие новости
- **THEN** текущая выборка дедуплицируется по `canonical_url` и exact `dedup_signature`
- **AND** уникальность исторических записей обеспечивается при вставке в SQLite, но historical rows пока не исключаются из candidate list

#### Scenario: Идемпотентность moderation API
- **WHEN** повторно приходит запрос модерации с тем же `request_id`
- **THEN** финальный статус черновика не изменяется повторно

### Requirement: Конфигурируемые параметры
Система SHALL позволять настройку параметров этапа v1.

#### Scenario: Параметры применяются в Stage 1
- **WHEN** сервис настраивается для окружения Stage 1
- **THEN** следующие параметры читаются и применяются текущей бизнес-логикой
- `publish_time`
- `timezone`
- `items_per_post`
- `moderation_sla_minutes`
- `moderation_reminders_minutes`
- `on_moderation_timeout`
- `max_regenerate_attempts`
- `ru_ratio`, `en_ratio`
- `image_required`

#### Scenario: Зарезервированные параметры
- **WHEN** заданы `moderation_required`, `draft_lead_time_hours`, `default_style`, `humor_topic_style` или `post_without_image_allowed`
- **THEN** Settings принимает и валидирует их
- **AND** Stage 1 не обещает изменение runtime-поведения по этим значениям

## Planned после MVP (не требования текущей версии)

- автоматизированный SSH deploy из GHCR на Yandex Cloud VM;
- отдельный health endpoint и production monitoring/alerting;
- production-grade доставка модерационных уведомлений во внешние каналы вместо текущей runtime-обработки напоминаний.
