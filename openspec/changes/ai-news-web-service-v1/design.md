# Design: ai-news-web-service-v1 (Stage 1 MVP)

## Контекст

Цель дизайна — зафиксировать техническую реализацию Stage 1 для локального контура:
`ingestion -> draft -> moderation -> publish -> audit`.

Дизайн опирается на действующие требования `openspec/specs/service-spec-v1.md` и компонентные документы Stage 1.

## Ключевые бизнес-правила

### Календарная логика

- Пн-Пт: первый scheduler tick в `publish_time` или позже создаёт daily draft; следующий tick после `approved` публикует его.
- Сб: публикация по умолчанию не выполняется.
- Вс: строится и сохраняется недельный дайджест только по предыдущим пяти рабочим дням; он доступен через digest API, но не добавляется в ежедневную ленту.
- Таймзона для всех вычислений: `Europe/Moscow`.

### Модерационный gate и SLA

- Черновик создаётся не раньше `publish_time`; `draft_lead_time_hours` зарезервирован и в Stage 1 не применяется.
- Переход в `awaiting_moderation` обязателен перед публикацией.
- Runtime сравнивает целое число оставшихся минут со значениями `60` и `30` и пишет due reminders в stdout. При default SLA `30` значение `60` недостижимо; внешняя доставка уведомлений относится к planned scope.
- Дедлайн вычисляется как `created_at + moderation_sla_minutes` в UTC и не привязан к `publish_time`.
- При нарушении SLA: автопубликация запрещена, пост переводится в `expired_sla -> skipped`.

### Квота RU/EN

- Целевой баланс итоговых карточек: `70% RU / 30% EN`.
- Если соблюдение квоты снижает качество, допускается отклонение с обязательной фиксацией причины.

## Архитектурные решения

- Backend: Python 3.11, единый оркестратор `ai-news-web-service`.
- Scheduler: встроенный `SchedulerRuntime` — daemon thread с настраиваемым polling-интервалом, вызывающий `AINewsService.run_scheduler_tick()`.
- Web-контур:
  - публичная лента доступна без авторизации;
  - модераторские разделы доступны только после логина.
- Data layer: SQLite как единый персистентный журнал состояния и событий.
- Интеграции:
  - сбор источников: RSS + GNews API;
  - генерация аналитического материала по источникам: DeepSeek или GigaChat;
  - отдельная подготовка image prompt по полному тексту поста: второй вызов DeepSeek или GigaChat со специализированным system prompt;
  - генерация изображения по полученному image prompt: YandexART (Yandex Foundation Models API).

Требуемая последовательность контента:

1. Text LLM формирует аналитический `body_ru` по выбранным статьям (без мета-описаний процесса, старт с факта/вопроса).
2. `source_links` сохраняются отдельно и отображаются после `body_ru` блоком `Статьи-источники`.
3. Использованные content/image prompts сохраняются в `metadata_json.prompt_logs_json` для аудита модератором.
4. Готовый `body_ru` передаётся text LLM повторно вместе со специализированным system prompt для image-prompt generation.
5. Результат второго LLM-вызова передаётся в YandexART.

Статус реализации:
- local content fallback формирует детерминированный аналитический RU-текст без URL, без независимых bullet-карточек и без мета-фраз вроде `Тема дня:`;
- перед YandexART шаг 4 выполняется отдельным вызовом выбранного DeepSeek/GigaChat по полному `body_ru`, а результат передаётся image provider;
- локальный шаблон image prompt используется только offline image provider и не подменяет целевую YandexART-цепочку;
- публичная мета-строка: `Публикация: HH:MM · D месяц YYYY · Язык: RU`.

## Модель данных (минимум)

Обязательные сущности Stage 1:
- `sources`
- `news_raw`
- `news_normalized`
- `post_drafts`
- `moderation_events`
- `published_posts`
- `weekly_summaries`

Ключевые связи:
- `post_drafts(draft_id)` -> `moderation_events(draft_id)`
- `post_drafts(draft_id)` -> `published_posts(draft_id)`
- `published_posts` и `weekly_summaries` используются для сборки воскресного дайджеста.

## Машина состояний поста

Обязательные переходы:

`draft_created -> awaiting_moderation -> approved|rejected|expired_sla -> published|skipped`

Дополнительно:
- `awaiting_moderation -> superseded` при `regenerate` до дедлайна;
- `superseded -> awaiting_moderation` для нового `draft_id`;
- `approved -> skipped` допускается только при неустранимой ошибке публикации.

## Обработка сбоев и edge-cases

### Отсутствие модерации в SLA

- Фиксируется `expired_sla` в `post_drafts`.
- Публикация не выполняется, статус финализируется как `skipped`, причина сохраняется в `post_drafts.skip_reason`.

### Нехватка качественных источников

- Допускается отклонение от RU/EN таргета.
- Причина сохраняется в `post_drafts.metadata_json`.

### Дубли и повторные модерационные запросы

- Дедупликация: `canonical_url` + exact `dedup_signature`.
- Идемпотентность модерации: повторный `request_id` не должен повторно менять финальный статус.

### Ошибка генерации изображения

- Провайдер изображения может перейти к local fallback; отдельной общей retry-политики Stage 1 не гарантирует.
- Если `image_url` отсутствует, approved-пост переводится в `skipped` при попытке публикации с сохранением причины.

## Ограничения деплоя и эксплуатации

- Целевой runtime: Yandex Cloud VM (Ubuntu 22.04).
- Упаковка и запуск: Docker Compose.
- Текущий pipeline: GitHub Actions запускает `pytest`; для `main` собирает образ и публикует его в GHCR.
- Ручной запуск на VM описан в `deploy/yandex-vm-template.md`; автоматизированного SSH deploy в текущем workflow нет.
- Канонические проверки доступности выполняются через существующие `GET /`, `GET /api/public/posts/latest` и auth/moderation API; отдельный health endpoint в MVP не реализован.

## Planned после MVP

- автоматизированный SSH deploy образа из GHCR на Yandex Cloud VM;
- отдельный health endpoint и production-наблюдаемость;
- горизонтальное масштабирование и отказоустойчивость хранилища/провайдеров.

## Риски и trade-offs

- Зависимость от внешних API влияет на стабильность окна подготовки черновика.
- Жесткий moderation gate улучшает контроль качества, но увеличивает риск пропусков при отсутствии модератора.
- SQLite ускоряет MVP, но ограничивает горизонтальное масштабирование.
