# Tasks: discovery-feedback-v1

Шаги — `docs/discovery/stage2/plan.md` §3, волна 4. Шаг — один коммит со строкой
`Registry: DS-<шаг>`.

## Волна 4

- [x] DS-4.1. Схема S3 — отдельным коммитом: `discovery_feedback`. Роль 9; S; после G-S3. Проверка:
      снимок, счётчики. Сделано: снимок `schema_v11.sql`; `discovery_feedback` — `CHANGING` в релизе
      ввода, таблицы S3a — `PRESERVED` (У-20); правила таблицы и индексы под Р-Д24 и FB-08 —
      `tests/test_schema_s3.py`; руководство §11.2.
- [x] DS-4.2. Источник в черновике:
      - сведения: «домен · давность · язык», «ещё N о том же», «Почему»;
      - действия: «Не по теме…» (шесть причин), «Исключить сайт…», «вне каталога» с «Добавить в
        каталог», «Перегенерировать без отмеченных»;
      - как отметки меняют отбор — Р-Д24;
      - новое поле стола `discovery`; `source_links` не трогать.

      Роли 5, 8; L; после DS-4.1. Проверка: изоляция отметок; перегенерация без поиска; XSS.
      Сделано: `app/discovery/feedback.py`, пять маршрутов `/api/moderation/discovery/drafts/{id}/…`,
      поле `discovery` в `serialize_draft`, доверие к сайту в `RunScoring._authority`, кабинет — раздел
      «Источники»; тесты — `tests/discovery/test_feedback.py`, `tests/test_feedback_console_ui.py`.
- [x] DS-4.3. Прозрачность: баннер тонкого дня; «Сводка дня» — без правки закреплённой разметки
      `#public-feed`; стадии прогона — кодами; «Расходы» — строки поиска и дневные лимиты. Роль 8; M;
      после DS-4.2. Проверка: UI-тесты.
      Сделано (параллельно с DS-4.2, не после него): сервис — `app/discovery/desk.py` (`run_stages`,
      `issue_view`, `detail_date`; в `day_view` — стадии, лестница подбора, цена быстрого поиска `top_up`
      и все дневные лимиты владельца; в метаданных черновика — `round` лестницы и
      `discovery_run_reason`), `app/discovery/prices.py` (верхняя граница цены «Собрать черновик дня»),
      `app/api/serializers.py` (`discovery_issue` у черновика, `discovery` у «Сводки дня»,
      `discovery_day` и код `discovery_day` строки планировщика у «Контроля выпуска», `live_day_view`),
      `app/usage_reports.py` (`by_discovery`). Новых маршрутов нет: лимиты и цена — в
      `GET /api/moderation/discovery/day`. Кабинет — блок «Transparency of the day» в `app.js`, ключи
      `thinDay.*`, `daySummary.*`, `runStage.*`, `runReason.*`, `topUp.*`, `opsDay.*`,
      `usage.discovery.*`, `usage.limits.*`. Тесты — `tests/discovery/test_day_transparency.py`,
      `tests/test_transparency_console_ui.py`.
- [x] DS-4.5. «Для бизнеса» при первом `live` клиента: `landing.faq.a4`, `landing.limits.item1`,
      `landing.how.step1.text`, `landing.limits.lead`, RU и EN. Роли 2, 8; S; после DS-4.4b. Проверка:
      `tests/test_landing_build.py`.
      Сделано: четыре текста в `app/static/landing.i18n.js` и русский текст страницы
      `app/static/business/index.html` — тема своими словами, каталог по описанию и поиск, свой сайт и
      исключение сайта, проверка темы по правилам, мало новостей у узкой темы без чужих тем; дата границ —
      ноябрь 2026 (месяц релиза уточняется при выкладке). Сверх строки плана — ответ «Сколько это стоит?»
      (`landing.faq.a5`): модель цены Р-Д48 черновиком — цены провайдеров, цена шага до нажатия и в
      «Расходах», только комиссия сервиса, без цифр. Тексты ждут утверждения владельцем; выходят с релизом
      первого `live` клиента (шаг 4.6).

## Выкладка

- [ ] Схема S3 выложена с актом счётчиков; после правки статики — сборка
      `python scripts/build_frontend.py --api-base-url https://api.example.test` и выкладка фронтенда
      шагом `deploy.yml`.
