# Tasks: ai-news-web-service-v1

## Принципы выполнения

- Каждая задача закрывается только при наличии проверяемого результата.
- Для каждого важного edge-case добавляется тест или воспроизводимый ручной сценарий.
- Отметка выполнения: `- [ ]` -> `- [x]`.

## 1) Базовая реализация Stage 1 (локально)

- [x] **T1. Конфигурация и каркас сервиса**
  - Результат: загружаются все обязательные параметры (`publish_time`, `timezone`, `moderation_*`, `ru_ratio/en_ratio`, API keys).
  - Проверка: конфиг валидируется при старте, ошибки конфигурации читаемы.

- [x] **T2. Планировщик и календарная логика**
  - Результат: реализованы триггеры Пн-Пт, Сб skip, Вс digest.
  - Проверка: моделирование дат подтверждает корректное поведение календаря.

- [x] **T3. Ingestion и нормализация новостей**
  - Результат: RSS + GNews поток формирует `news_raw` и `news_normalized`.
  - Проверка: для тестового запуска появляются записи в обеих сущностях.

- [x] **T4. Дедупликация и отбор карточек**
  - Результат: текущая выборка дедуплицируется по `canonical_url` + `dedup_signature` и по нормализованному заголовку, а SQLite не вставляет повторную пару.
  - Проверка: unit-тест подтверждает дедупликацию внутри набора и уникальность `source_links` поста. Фильтрация candidate list по historical rows пока не реализована.

- [x] **T5. Генерация общего текста поста**
  - Результат: каждый provider path, включая local fallback, возвращает самостоятельный аналитический RU-материал длиной 900–1400 символов.
  - Проверка: `source_links` хранят уникальные `{title, url}` без повторов URL/заголовка, а UI выводит нумерованный список заголовков-гиперссылок (первые 3 сразу, остальные в `details`).
  - Реализация: DeepSeek/GigaChat получают prompt на аналитический пост; `_generate_post_local()` формирует детерминированный текст без URL, без bullet-карточек и без мета-фраз вроде `Тема дня:`.

- [x] **T5a. Аудит промптов для модератора**
  - Результат: все content/image prompts сохраняются в `metadata_json.prompt_logs_json` и доступны в кабинете модератора, pipeline UI и `GET /api/moderation/{draft_id}/prompts`.
  - Проверка: после ingest pending/pipeline ответы содержат непустой список `prompt_logs`.

- [x] **T5b. Публичная мета-строка даты**
  - Результат: публичный UI показывает `Публикация: HH:MM · D месяц YYYY · Язык: RU`.
  - Проверка: ручная проверка веб-ленты и smoke по `published_at`.

- [x] **T6. Генерация обязательного изображения**
  - Результат: реализован низкоуровневый вызов YandexART/local image provider и сохранение `image_url`; неполный черновик без обязательного изображения не сохраняется.
  - Проверка: сбой regenerate не переводит исходную версию в `superseded`.

- [x] **T6a. LLM-подготовка image prompt по тексту статьи**
  - Результат: готовый `body_ru` отдельным запросом передаётся DeepSeek или GigaChat вместе со специализированным system prompt; возвращённый image prompt передаётся в YandexART.
  - Проверка: unit/integration test подтверждает два отдельных text-LLM этапа (`source articles -> body_ru`, `body_ru -> image_prompt`) и передачу результата второго этапа в image provider.
  - Реализация: YandexART вызывается только с результатом второго text-LLM этапа; при отсутствии/ошибке text LLM изображение считается отсутствующим. Локальный шаблон используется только offline image provider.

- [x] **T7. Web-модерация и авторизация**
  - Результат: guest видит только публичную ленту; модератор — закрытые разделы.
  - Проверка: неавторизованный вызов moderation API отклоняется.

- [x] **T8. Машина состояний поста**
  - Результат: реализован обратимый ручной lifecycle с publish-now, unpublish, reopen и regenerate.
  - Проверка: API отдаёт `allowed_actions`; UI отключает недоступные/повторные действия, backend возвращает понятный conflict.

## 2) Edge-cases и надежность поведения

- [x] **T9. SLA timeout модерации**
  - Результат: при отсутствии `approved` до дедлайна ставится `expired_sla`.
  - Проверка: автопубликация не происходит, ручной возврат в цикл остаётся доступен.

- [x] **T10. Нехватка качественных источников / RU-EN fallback**
  - Результат: разрешено отклонение квоты только с явной причиной.
  - Проверка: причина fallback сохраняется в `post_drafts.metadata_json`.

- [x] **T11. Идемпотентность решения модерации**
  - Результат: повторный `request_id` не меняет финальный статус повторно.
  - Проверка: повтор POST moderation безопасно игнорируется.

- [x] **T12. Неограниченная regenerate**
  - Результат: новый полный вариант контента создаётся без лимита; старый черновик помечается `superseded` только после успеха.
  - Проверка: при ошибке text/image provider исходный draft остаётся рабочим.

## 3) Тестирование

- [x] **T13. Unit tests**
  - Результат: покрыты календарная логика, state machine, дедупликация, идемпотентность.
  - Проверка: тесты стабильны локально и в CI.

- [x] **T14. Integration tests**
  - Результат: интеграционный happy path на уровне сервиса `ingestion -> draft -> moderation -> publish`.
  - Проверка: состояние доходит до `published`, а запись появляется в `published_posts`; покрытие UI и HTTP API этой задачей не заявляется.

- [ ] **T15. Manual scenarios**
  - Результат: вручную пройдены сценарии `approved`, `rejected`, `expired_sla`, `image_fail`.
  - Проверка: `docs/manual-scenarios-checklist.md` заполнен доказательствами по каждому сценарию. Текущий статус чек-листа — pending.

## 4) Deploy и CI/CD (подготовка к Stage 2/3)

- [x] **T16. Docker Compose локального контура**
  - Результат: сервис поднимается командой compose с персистентным volume SQLite.
  - Проверка: restart не теряет историю.

- [x] **T17. Шаблон деплоя в Yandex Cloud VM**
  - Результат: описаны env, registry/image, SSH deploy шаги.
  - Проверка: шаблон согласован с GHCR, существующим Compose-файлом и canonical API; фактический VM dry-run не заявлен.

- [x] **T18. GitHub Actions baseline pipeline**
  - Результат: `pytest`, сборка frontend и Docker smoke; для `main` — публикация immutable image в GHCR, SSH deploy на Yandex Cloud VM и SFTP deploy frontend на REG.RU.
  - Проверка: `.github/workflows/ci.yml` содержит test и GHCR image jobs, `.github/workflows/deploy.yml` — backup/rollback backend deploy, сборку frontend, SFTP и public smoke.

- [x] **T19. Совместимость с legacy-данными и UI-регрессии**
  - Результат: `suspended` мигрируется в `superseded`, старые URL-only источники обогащаются заголовками из SQLite, старые тела постов очищаются от Markdown-маркеров и приводятся к диапазону 900–1400. Legacy-черновик без картинки восстанавливает YandexART-обложку при approve/publish.
  - Проверка: автотесты покрывают migration, allowed actions, повторные действия, атомарную regenerate, правильный YandexART operations endpoint и восстановление отсутствующей обложки.

- [x] **T20. Редизайн web-кабинета**
  - Результат: публичная лента и кабинет модератора оформлены как адаптивный editorial desk; введены читаемая типографика, явная иерархия, доступные focus-состояния, безопасное форматирование абзацев/подзаголовков, image diagnostics и toast-уведомления.
  - Проверка: UI не отображает служебные Markdown-маркеры, не использует alert для рабочих действий и сохраняет доступность всех состояний lifecycle на desktop/mobile.

- [x] **T21. Отдельная перегенерация обложки**
  - Результат: действие `regenerate_image` и `POST /api/moderation/{draft_id}/regenerate-image` перезапускают только image-флоу по неизменённому `body_ru`; `draft_id`, текст, источники и статус сохраняются, обложка публикации синхронизируется, промпты дописываются в metadata. Кнопка **Regenerate cover** добавлена в Editorial desk.
  - Проверка: `tests/test_cover_regeneration.py` покрывает замену обложки, неизменность текста, идемпотентность по `request_id`, сохранение прежней обложки при отказе провайдера, синхронизацию публикации и HTTP-контракты.

- [x] **T22. Перегенерация воскресного дайджеста и его обложки**
  - Результат: дайджест получил собственную обложку (`weekly_summaries.image_url`) и metadata с prompt logs; текст собирается через `ContentGenerator.generate_weekly_digest()` (LLM-first с локальным fallback). Добавлены `GET /api/moderation/digests`, `POST /api/moderation/digests/{week_key}/regenerate` и `/regenerate-image`, а также вкладка **Weekly digest** в кабинете.
  - Проверка: `tests/test_weekly_digest_regeneration.py` покрывает первую сборку с обложкой, пересборку текста и обложки, перегенерацию только обложки, идемпотентность, сохранение обложки при обычном refresh и публичную выдачу `image_url`.

- [x] **T23. Ручной субботний пост**
  - Результат: `day_decision()` различает пропуск планировщиком и допустимость ручного поста; `POST /api/moderation/generate` принимает `allow_skipped_day`, помечает черновик `manual_day_post` и оставляет публикацию за модератором. Окно недели и дайджеста расширено до Пн-Сб.
  - Проверка: `tests/test_manual_saturday_post.py` покрывает отказ без флага, создание с флагом, неизменный `skip_day` планировщика, ручную публикацию, попадание поста в архив недели и дайджест, и зарезервированное воскресенье.

- [x] **T24. Индексация публичного frontend**
  - Результат: главная содержит canonical, description, Open Graph и Schema.org metadata; `robots.txt` и `sitemap.xml` входят в REG.RU artifact, а API закрыт через Caddy `X-Robots-Tag` и отдельный `robots.txt`.
  - Проверка: deployment artifact tests и public smoke проверяют SEO-файлы; документация описывает регистрацию sitemap и переобход в Яндекс Вебмастере.

- [x] **T25. Порядок актуальности дайджеста в публичной ленте**
  - Результат: публичная недельная страница ставит Sunday digest выше daily-постов той же недели. Ключ актуальности дайджеста — `week_key`, daily-поста — `post_date`; чем ближе дата к текущей, тем выше карточка.
  - Проверка: `tests/test_publication_archive.py` фиксирует, что `week_key` дайджеста новее всех `post_date`; `tests/test_deployment_artifacts.py` проверяет, что UI сортирует ленту по этим ключам.

- [x] **T26. Свёртка списка источников в UI**
  - Результат: публичная лента, кабинет черновика и кабинет дайджеста показывают не более трёх источников сразу; остальные скрыты в `<details class="sources-more">` с подписью «Ещё N источников». API и SQLite продолжают хранить полный уникальный `source_links[]`.
  - Проверка: `tests/test_source_links_ui.py` фиксирует лимит 3, `slice`/`details`/`ol.start` и согласованность макета и спецификаций.

- [x] **T27. Полный moderation lifecycle недельного дайджеста**
  - Результат: `weekly_summaries` хранит `state` и `visibility`; новый/пересобранный дайджест ожидает модерацию. API и вкладка **Weekly digest** поддерживают Approve, Publish, Reject, Unpublish, Hide from site, Restore, Reopen, Regenerate и Regenerate cover по той же матрице действий, что daily-пост.
  - Проверка: `tests/test_weekly_digest_regeneration.py` покрывает переходы, видимость, public gate, идемпотентность, аудит и legacy migration; `tests/test_weekly_digest_ui.py` фиксирует полный набор UI-кнопок и canonical endpoints.

- [x] **T28. Выбор нейросетей в кабинете и подпись публикации**
  - Результат: таблица `runtime_settings` хранит выбранные модератором `content_provider` и `image_provider`; `ContentGenerator` применяет их поверх `.env`, а `auto` снимает override. Добавлены `GET|POST /api/moderation/providers` и блок **Нейросети генерации** во вкладке **Editorial desk**, вверху правой колонки над `Generate today's draft` — там, где модератор запускает генерацию. Провайдер без API-ключа помечен недоступным и отклоняется с `409`. Черновик и дайджест сохраняют фактически сработавшие провайдеры в `metadata_json`, а public API поста и дайджеста отдаёт `generated_by`; подзаголовок ежедневного поста и недельного дайджеста показывает подпись вида `ИИ: DeepSeek/YandexART`.
  - Проверка: `tests/test_provider_selection.py` покрывает приоритет override над `.env`, семантику `auto`, флаги доступности, отказ `409`/`422`, персистентность выбора после рестарта, запись фактического провайдера в metadata (включая local fallback), сохранение провайдера у неперегенерированной обложки дайджеста, поля `generated_by` в public/moderation API и наличие UI-контролов.

## 5) Критерии завершения change

Статус: **implementation done / verification pending** — код и автотесты Stage 1 MVP, включая T28, закрыты; незакрыты только ручная верификация T15 и финальные критерии ниже.

- [ ] `proposal.md`, `design.md`, `tasks.md`, spec-дельта заполнены и согласованы.
- [ ] Все задачи Stage 1, помеченные как обязательные для MVP, закрыты.
- [ ] Пройдены автотесты и ручные сценарии edge-cases.
- [ ] Проверены `docs/runbook-local.md` / `docs/runbook-local.ru.md` и `docs/manual-scenarios-checklist.md`.
