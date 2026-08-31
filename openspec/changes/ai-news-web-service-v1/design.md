# Design: ai-news-web-service-v1 (Stage 1 MVP)

## Контекст

Цель дизайна — зафиксировать техническую реализацию Stage 1 для локального контура:
`ingestion -> draft -> moderation -> publish -> audit`.

Дизайн опирается на действующие требования `openspec/specs/service-spec-v1.md` и компонентные документы Stage 1.

## Ключевые бизнес-правила

### Календарная логика

- Пн-Пт: первый scheduler tick в `publish_time` или позже создаёт daily draft; следующий tick после `approved` публикует его.
- Сб: публикация по умолчанию не выполняется.
- Вс: строится и сохраняется недельный дайджест по публичным постам Пн-Сб; новый вариант получает `awaiting_moderation/unpublished`, проходит ручные `approve -> publish` и не создаёт строку в `published_posts`. После публикации на недельной странице это отдельная карточка: `week_key` (воскресенье) ставит её над постами Пн-Сб.
- Таймзона для всех вычислений: `Europe/Moscow`.

### Модерационный gate и SLA

- Переход в `awaiting_moderation` обязателен перед публикацией.
- Runtime сравнивает целое число оставшихся минут со значениями `60` и `30` и пишет due reminders в stdout. При default SLA `30` значение `60` недостижимо; внешняя доставка уведомлений относится к planned scope.
- Дедлайн вычисляется как `created_at + moderation_sla_minutes` в UTC и не привязан к `publish_time`.
- При нарушении SLA автопубликация запрещена, но модератор может вернуть `expired_sla` в рабочий цикл.
- Ручные действия не зависят от `publish_time`, scheduler или даты: approve, publish-now, reject, unpublish, hide, restore, reopen, regenerate и regenerate cover доступны по текущему состоянию для daily-постов и дайджестов.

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
2. `body_ru` очищается от служебной Markdown-разметки модели (`**`, `__`, `#`, backticks) и проходит обязательную проверку длины 900–1400 символов.
3. `source_links` сохраняются как уникальные `{title, url}` (без повторов canonical URL и нормализованного заголовка) и отображаются после `body_ru` нумерованным блоком `Статьи-источники`; текст гиперссылки — заголовок статьи. Воскресный дайджест склеивает источники дней недели с той же проверкой уникальности. UI сразу показывает не более трёх ссылок; остальные доступны в свёрнутом `details` («Ещё N источников»), данные API не обрезаются.
4. Использованные content/image prompts сохраняются в `metadata_json.prompt_logs_json` для аудита модератором.
5. Готовый `body_ru` передаётся text LLM повторно вместе со специализированным system prompt для image-prompt generation.
6. Результат второго LLM-вызова передаётся в YandexART; черновик не сохраняется без обязательного изображения.

Статус реализации:
- local content fallback формирует детерминированный аналитический RU-текст без URL, без независимых bullet-карточек и без мета-фраз вроде `Тема дня:`;
- перед YandexART шаг 4 выполняется отдельным вызовом выбранного DeepSeek/GigaChat по полному `body_ru`, а результат передаётся image provider;
- локальный шаблон image prompt используется только offline image provider и не подменяет целевую YandexART-цепочку;
- публичная мета-строка: `Публикация: HH:MM · D месяц YYYY · Язык: RU` плюс подпись нейросетей `ИИ: <текстовая LLM>/<image-провайдер>`;
- модератор выбирает провайдеров текста и изображения в кабинете; выбор хранится в `runtime_settings`, имеет приоритет над `.env` и применяется к следующей генерации. В `metadata_json` черновика и дайджеста сохраняется фактически сработавший провайдер, поэтому подпись отражает реальный результат, а не заказанный.
- web-интерфейс использует редакционную иерархию, безопасно собирает абзацы/подзаголовки через DOM API без `innerHTML`, адаптируется к мобильному экрану и показывает действия через неблокирующие уведомления.

## Модель данных (минимум)

Обязательные сущности Stage 1:
- `sources`
- `news_raw`
- `news_normalized`
- `post_drafts`
- `moderation_events`
- `published_posts`
- `weekly_summaries`
- `runtime_settings` — key/value для настроек, меняемых модератором из кабинета (выбор провайдеров генерации); секреты провайдеров здесь не хранятся

Ключевые связи:
- `post_drafts(draft_id)` -> `moderation_events(draft_id)`
- `post_drafts(draft_id)` -> `published_posts(draft_id)`
- `published_posts` используется для сборки воскресного дайджеста; `weekly_summaries.state` и `visibility` хранят его moderation/publication lifecycle.

## Машина состояний поста

Состояния являются рабочими статусами, а не необратимыми финалами:

- `awaiting_moderation -> approved -> published`;
- `published -> awaiting_moderation` при снятии с публикации;
- `rejected|expired_sla|skipped|superseded -> awaiting_moderation` при reopen;
- regenerate доступен без лимита и создаёт новый полный дочерний черновик с новым текстом и изображением;
- исходный черновик получает `superseded` только после успешного создания дочернего, поэтому сбой провайдера не блокирует исходную версию;
- backend возвращает conflict с понятным сообщением для повторного действия, а UI отключает действие, уже соответствующее текущему статусу.
- недельный дайджест применяет ту же матрицу `allowed_actions`: `awaiting_moderation -> approved|rejected`, `approved -> published|awaiting_moderation|rejected`, `published -> awaiting_moderation` при unpublish; `hide/restore` меняют `visibility`, а regenerate возвращает новый контент в `awaiting_moderation/unpublished`;
- `regenerate_image` не меняет state/visibility ни daily-поста, ни дайджеста.

## Обработка сбоев и edge-cases

### Отсутствие модерации в SLA

- Фиксируется `expired_sla` в `post_drafts`.
- Автопубликация не выполняется; ручные reopen/approve/regenerate остаются доступны.

### Нехватка качественных источников

- Допускается отклонение от RU/EN таргета.
- Причина сохраняется в `post_drafts.metadata_json`.

### Дубли и повторные модерационные запросы

- Дедупликация входящих новостей: `canonical_url` + exact `dedup_signature`.
- Список источников поста: уникальность по canonical URL и нормализованному заголовку; первое вхождение сохраняется.
- Идемпотентность модерации: повторный `request_id` не должен повторно менять финальный статус.

### Ошибка генерации изображения

- Для YandexART выполняются до двух попыток полной цепочки image-prompt + image generation; итоговый positive prompt вместе со style сокращается по границе слова до provider-limit 500 символов.
- При отсутствии `image_url` новый черновик не сохраняется; при сбое regenerate исходный черновик остаётся в прежнем рабочем состоянии.
- YandexART operation опрашивается на `https://llm.api.cloud.yandex.net/operations/{id}`. Для legacy-черновика без изображения approve/publish повторно запускает генерацию, сохраняет `image_url` и записывает диагностическую причину в metadata при неуспехе.

## Ограничения деплоя и эксплуатации

- Целевой runtime: Yandex Cloud VM (Ubuntu 22.04).
- Упаковка и запуск: Docker Compose.
- Текущий pipeline: GitHub Actions запускает `pytest`, собирает frontend и
  Docker image; для `main` публикует immutable image в GHCR.
- `deploy-production` доставляет backend на VM по SSH, выполняет backup,
  health-check и автоматический rollback, затем загружает frontend на REG.RU
  по SFTP.
- Каноническая проверка доступности backend выполняется через `GET /healthz`;
  public smoke также проверяет auth/session, latest post, frontend,
  `robots.txt` и `sitemap.xml`.

## Planned после MVP

- централизованная production-наблюдаемость;
- горизонтальное масштабирование и отказоустойчивость хранилища/провайдеров.

## Риски и trade-offs

- Зависимость от внешних API влияет на стабильность окна подготовки черновика.
- Жесткий moderation gate улучшает контроль качества, но увеличивает риск пропусков при отсутствии модератора.
- SQLite ускоряет MVP, но ограничивает горизонтальное масштабирование.
