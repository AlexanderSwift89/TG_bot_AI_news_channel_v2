# AI News Desk — контекст для агентов и новых участников

Одна страница. Это не спека и не README: здесь только то, без чего первая правка выйдет неверной.
При расхождении с любым документом **побеждают `app/*.py` и `tests/`**.

## Что это

Web-сервис `ainewsdesk.ru`: сбор AI-новостей → ежедневный пост RU/EN с обложкой → **обязательная ручная
модерация** → публикация на сайт → адаптация и доставка во внешние каналы (Telegram, MAX, Дзен) →
леджер расходов на модели. С этапа «Платформа» редакция не одна: **у каждого материала есть владелец**
(`moderator_accounts.account_id`), модератор ведёт свою линию в свои каналы, сайт — витрина
администратора. Четыре имени одной вещи: репозиторий `TG_bot_AI_news_channel_v2`
(историческое, бота нет — Telegram здесь только поверхность публикации), инфраструктура `signal-desk`
(`/opt/signal-desk`, compose), пакет и образ `ai-news-web-service`, продукт **AI News Desk**.
Не переименовывать.

## Факты от владельца (в коде их нет)

1. В проде подключена **только поверхность MAX**; публикации в этот канал идут. Telegram и Дзен
   реализованы и покрыты тестами, но не подключены. Пробного канала нет — продовый MAX-канал единственный.
2. Telegram недоступен с ВМ; обход — HTTP-прокси на Timeweb, `TELEGRAM_PROXY_URL` только в `.env` на ВМ.
3. Учение по восстановлению, уровень A, **проведено** (акт — `docs/deployment/deployment-guide.ru.md`
   §11.1, зафиксировано 2026-09-22): сервис поднимается из pre-deploy бэкапа и копии `.env`.
   Допущение: сверка счётчиков не снималась — поэтому **любая миграция схемы идёт только со снимком
   счётчиков «до/после»** (порядок — §11.1 и `docs/platform/plan-owner-model.md` §6).
4. На поверхность публикуется материал в состоянии `approved` или `published` — по расписанию,
   заданному для этого поста, либо вручную. Ничего в `awaiting_moderation`/`rejected` в канал не уходит.

## Карта кода (после рефакторинга Stage 1.1)

- `app/moderation_api.py` — только `build_app()`: middleware, `app.state`, двенадцать роутеров из `app/api/*`
  (`web`, `public`, `feeds`, `usage`, `settings`, `discovery`, `surfaces`, `drafts`, `digests`, `accounts`, `leads`,
  `ops`; `discovery` — до `surfaces` и `drafts`, порядок монтирования — порядок сопоставления);
  формы ответов — `app/api/serializers.py`, модели запросов — `app/api/requests.py`, гейты — `app/api/auth.py`.
- `app/service.py` — фасад `AINewsService`: конструктор, генерация дня, тик планировщика, леджер, делегаты.
  Домены — коллабораторы: `editorial_settings.py` (настройки модератора), `covers.py` (обложки),
  `draft_store.py` (строки черновика), `draft_desk.py` (действия над постом), `digest_desk.py`
  (воскресный дайджест), `site_publisher.py` (публикация на сайт), `surface_service.py` (каналы).
  Общее для столов — `material.py` (кодек `metadata_json`, лимиты формы, события) и `state_machine.py`.
  Владелец материала (этап «Платформа», `docs/platform/00-registry.md`): `app/api/owner_scope.py` — чей
  материал запрос; `app/owner_settings.py` — хранилище настроек и их набор по владельцу; `app/budget.py` —
  месячный лимит и расход владельца; в `service.py` — `admin_account_id`, `editorial_for(owner)`,
  `_tick_for_owner`, `owner_generation(owner)`. Термины владельца —
  `openspec/specs/glossary-identifiers-and-keys.md`.
  Предпродажа (`presale-landing-leads-v1`): `app/leads.py` — словарь, троттл, приём заявки, письмо;
  `app/api/leads.py` — `POST /api/public/leads` (гейты — `Depends` на маршруте, чтобы ответить
  раньше 422; `LEADS_ENABLED=false` — жёсткое выключение) и стол администратора; `app/landing.py` —
  переключатель страницы (`runtime_settings.landing_enabled`, копия в памяти, по умолчанию выключено;
  страницы спрашивают `GET /api/public/landing`, приём закрыт, пока страница выключена; флага формы в
  сборке нет); страницы `app/static/business/`, `privacy/` с английскими изданиями — строки таблицы
  `PAGES` в `scripts/build_frontend.py`, словарь `landing.i18n.js` (листовые `data-i18n`, в артефакт
  не выкладывается; ссылка на страницу сайта — с `data-localized-href`), `landing.js` без `app.js`.
  Витрина канала модератора (`channel-showcase-v1`; «витрина» без уточнения — сайт администратора):
  `app/channel_showcase.py` — годность, токен, адрес, выборка канала по неделям сайта
  (таблица `surface_showcases`; недели и «Поделиться» — `channel-showcase-weeks-v1`);
  страница `app/static/c/` и `channel-showcase.js` без `app.js`, читает обе формы адреса. Ссылку поста
  модератора `build_payload` берёт через внедрённый `showcase_link`. Строку витрины создают первое
  обращение владельца (`GET`/`PATCH /api/surfaces/{id}/showcase`, `POST …/rotate` — `_ensure`) и
  отправка сообщения (`sending=True` — один вызов, в `_prepare_dispatch`); `build_payload` вне
  отправки её не создаёт (design D5).
  Раскрытие ИИ (`ai-content-disclosure-v1`, решение 19): `app/ai_disclosure.py` — правило и русская
  строка; `build_payload` кладёт её в `SurfacePayload.credit` (последняя строка сообщения, статьи
  Дзена, подвал `/news`, `/digest`), публичный API отдаёт вид `ai_disclosure`, сайт и витрина канала
  формулируют его своими словарями. Имена моделей (`generated_by`) читателю не показываются — только
  кабинету и в API.
  Прогресс длительных задач — `job_progress.py` (реестр в памяти, отчёт стадий из `_log_prompt`,
  `GET /api/moderation/jobs/*`); визуальные правила кабинета — `docs/design/material-guide.ru.md`.
  Промпты — каталог `app/prompts/` (`PromptSpec`, снимок `tests/snapshots/prompts/`), голос владельца —
  `app/edition.py`; свои ленты владельца (v1.5) — `app/source_feeds.py`; тексты пометок — `app/policy_marks.py`.
- Поиск по описанию темы — Discovery v2 (`docs/discovery/stage2/plan.md`, ADR `docs/discovery/adr/`, термины —
  глоссарий; маршруты — `app/api/discovery.py`), пакет `app/discovery/`. Политика тем `policy/`: данные под
  версией (`catalogue.py`, `content/`), уровни T (`verdict.py`, `topic_level.py`), Q (`gates.py`, GNews v1 —
  `gnews.py`), S (`source_level.py`), M (`material_level.py`), P (`post_level.py`, `mentions.py`,
  `mention_check.py`), реестры (`registers.py`, `index.py`, `freshness.py`, отказ издателя в дне v1 —
  `manual_sites.py`). Тема: бриф — `brief.py`, спор — `disputes.py`, пауза — `refusal_pause.py`, эффективный
  режим и плательщик — `modes.py`. Деньги: `paid.py` (вход в платный вызов, пулы потоков), `limits.py`,
  `prices.py`. Сеть: `fetcher.py` — единственный путь в открытый веб, `robots.py`, `feeds.py`, `registries.py`;
  платные клиенты — `search_client.py`, `llm_client.py`, `embeddings.py`. Файл поиска — `store.py`,
  `extract.py`, `retention.py`; слова журнала запросов — `journal.py`. Конвейер: `planner.py` (план L2),
  `catalog.py` (каталог темы), `runs.py` (прогон дня), `scoring.py`, `ranking.py`, `stories.py` (выпуск),
  `desk.py` (день `live`: шов тика, кнопки стола), `shadow.py` (тень), `feedback.py` (отметки источников),
  `publishers.py` (отказ издателя), `schedule.py` (моменты дня), `job.py` (задание `discovery`).
- Замки: `db.lock` — только основная база, у файла поиска свой замок `DiscoveryStore`;
  `generation_lock` — каждый разговор общего генератора
  `ContentGenerator` (`@generating`, порядок «генератор → база», старт генерации под `db.lock` —
  `RuntimeError`); платные клиенты `app/discovery/*` его не берут (ADR-D02); фоновые задания —
  четыре потока `PeriodicJob` (`runtime_scheduler.py`): `surface_dispatch`, `price_check`, `editorial_tick` и
  `discovery` (`app/discovery/job.py`, вне обоих замков), метки — в `/readyz`.
- Фронтенд: `app/static/index.html` — разметка; `styles.css`, `i18n.js`, `app.js` — рядом, со штампом
  `?v=<hash>` в сборке. Тесты читают документ через `tests/_frontend.document()` (склеивает скрипты обратно).

## Где правда, где ловушки

- Актуальный код — только `app/`, `tests/`, `scripts/`, `deploy/`. **Не читать и не искать** в `build/lib/`,
  `dist/`, `app/__pycache__/`, `.venv/` — там копия от 2026-08-22 без `surfaces/` и `api/`.
- Starlette 1.4: `include_router` **не** кладёт маршруты в `app.routes` — они в `original_router`
  (`tests/test_auth_matrix.py`); `add_event_handler` удалён, `router.on_startup` в `app/main.py` —
  рабочий код; `httpx2` — правильная зависимость. Гейт роутера — только `Depends(...)` на маршруте
  или `APIRouter(dependencies=…)`, никогда `include_router(dependencies=…)`.
- DeepSeek: `deepseek-chat` мёртв с 2026-07-24; идентификаторы моделей — `app/generation_models.py`.
- Платный вызов начинается только в контексте оплаты: бюджет плательщика проверен, `usage_account`
  установлен. Контекстов два, оба на общем ядре `owner_billing` (ADR-D02):
  `owner_generation(owner)` — общий генератор, вход под `generation_lock`, настройки владельца
  применены; `discovery_billing(service, owner, payer=…)` — клиенты `app/discovery/*` без
  `generation_lock`, вход под `db.lock` или `generation_lock` — `RuntimeError`. Поэтому в `app/**`
  нет голого `@generating` — только `@generating_for(...)` или запись в allow-list инвентарного
  теста (`tests/test_owner_settings.py`). Функция с транспортом в `PAID_MODULES` первой строкой
  зовёт `require_billing(provider=…, model=…)`: без контекста, под замком, на чужом счёте, без пары
  или без ставки — отказ до сети. Задача в пуле потоков во всём `app` — только через очередь
  `app/discovery/paid.py` (под замком — отказ): платная — `submit_in_context`, иначе строка леджера
  теряет плательщика и при старте достаётся администратору; бесплатная — `submit_free` в пул
  `free_pool`, в пустом контексте (извлечение текста, ≤ 4 потоков, Р-Д38). Своих потоков и пулов в
  `app/discovery` нет (`tests/test_owner_billing.py`).
- Чужой материал — `404 not_found`, никогда `403`: иначе ответ подтверждает, что материал есть
  (`tests/test_owner_isolation.py`).
- Одно соединение SQLite на файл, общее для всех потоков: `Database` над `data/service.sqlite3` и
  `DiscoveryStore` над `data/discovery.sqlite3` (ADR-D03), у каждого свой замок. Замки двух файлов
  не вкладываются друг в друга (вход в один под другим — `RuntimeError`, `app/db.py`), сеть не идёт
  ни под одним. Метод хранилища, который зовут из HTTP-потока или задания без замка вызывающего,
  берёт замок своего файла сам (образцы — `insert_security_event`, `load_active_session`). Кэш
  выражений выключен (`cached_statements=0`) на обоих соединениях — иначе параллельный поиск сессии
  отдавал строку чужой учётной записи (`tests/test_session_concurrency.py`). Пул поиска отдаётся
  только после сверки `run_id` и владельца с `discovery_runs` основной базы; файл поиска не входит
  в бэкап (`deployment-guide.ru.md` §11.4).
- Шов тика v2 — только в эффективном `live` (`app/discovery/desk.py`, `tick_decision`): в `off` и `shadow`
  день, перегенерация и кнопки стола — v1 как были, ничего v2 не оплачивается; прогон тени не пишет
  черновиков и не трогает поверхности (I-D5). Хранимый `live` модератора при `DISCOVERY_LIVE_ENABLED=false`
  действует как тень, а `live` администратора — нет: его пост продового канала MAX пишется из пула.
  Проверки тика (`no_topics`, приостановленная рубрика, одна генерация прохода) — до шва.
- Тонкий день — в выпуске меньше трёх подходящих (`THIN_FLOOR`, `app/discovery/ranking.py`): черновика нет,
  день ждёт модератора («Собрать всё равно», «Искать заново»); у владельца с запасным путём `v1` — по
  умолчанию у администратора — день пишется по v1 с причиной (У-21). Выпуск v2 не добирается чужими темами.
- Уровень P (`app/discovery/policy/post_level.py`) — общий для постов и дайджестов v1 и v2: пометка
  ставится при каждой выдаче публичной копии по реестрам в силе, снять её правкой нельзя; «Одобрить» —
  `409 material_source_excluded` и `409 mentions_pending`; перед каналом — `SurfaceService._ensure_level_p`.
  Спорное совпадение имени (человек, название из одного слова) не помечается, пока не решит администратор
  (очередь `GET /api/admin/discovery/mentions`; решение — в `metadata_json` материала,
  `policy_mentions_json`). Новая публичная копия материала проходит уровень P, иначе она выйдет без пометки.
- Отказ издателя (`app/discovery/publishers.py`, порядок — `deployment-guide.ru.md` §10.3) — сайт в ручном
  реестре `policy_denylist`: v2 его не открывает (уровень S — до DNS и на каждом редиректе, поэтому
  открытый веб — только через `Fetcher`), файл поиска его забывает (`DiscoveryStore.drop_site`), день v1
  его не читает (`policy/manual_sites.py`). Выдержки до 300 знаков в основной базе отказ не стирает.
- Всплывающий слой кабинета (подсказка, меню) закрыт — значит `display: none`/`hidden`, а не
  прозрачность: прозрачный блок перехватывает наведение и клики элементов под ним. Подсказки
  живут в `<body>` и ставятся `chooseFloatingPlacement` (`tests/test_floating_ui.py`).
- Переводы строк пофайловые: часть файлов CRLF (`git ls-files --eol`). Не нормализовать «заодно»;
  скриптовые правки писать байтами, не `write_text`.
- Опровергнутое прошлыми ревью не поднимать заново: `docs/review/findings/stage1.1/00-registry.md`,
  раздел «Опровергнутое».

## Что необратимо

- Сообщение в канал MAX не откатывается деплоем. Правка `app/surface_service.py`, `app/surfaces/*`,
  `app/runtime_scheduler.py` — только с тестом-ожиданием, написанным до правки.
- Сеть никогда не под `db.lock`: вызовы общего генератора идут под `generation_lock` (`@generating`,
  порядок блокировок «генератор → база», старт генерации под `db.lock` — RuntimeError); платные
  вызовы `app/discovery/*` — вне обоих замков, в `discovery_billing`; `dispatch_due()`,
  `sync_usage_rates_if_due()` и ход `discovery` — вне обоих, каждое на своём потоке (`PeriodicJob` в
  `runtime_scheduler.py`; метки заданий — в `/readyz`). Защищают `tests/test_lock_contention.py`,
  `tests/test_surface_lock_contention.py` и `tests/test_owner_billing.py`. Сетевой вызов под
  `@synchronized` — регрессия.
- Учётные данные поверхностей — AES-GCM под `SURFACE_SECRET_KEY` из `.env` на ВМ; потеря ключа = ввод заново.
- Токен витрины канала (`surface_showcases`) печатается в отправленных сообщениях MAX: смена
  токена, выключение витрины, удаление канала, восстановление бэкапа или откат образа на версию без
  витрины делают
  такие ссылки «Витрина недоступна»; страница `/c/` читает обе формы адреса всегда, а после первой
  отправленной ссылки пути `c/.htaccess` обязателен навсегда (`deployment-guide.ru.md` §13).
- Схема v4 перестроила `weekly_summaries`: старый код на новой базе больше не пишет дайджест
  (`ON CONFLICT(week_key)` без уникальности недели). Откат — только восстановлением из pre-deploy
  бэкапа, порядок — `docs/deployment/deployment-guide.ru.md` §11.2.

## Правила изменений

- Одно изменение — один коммит; в сообщении — модель-автор и строка `Registry: <ID>` (ID находки
  из реестра) или `Registry: none`.
- Change OpenSpec нужен, когда меняются требования, контракт или схема. Рефакторинг без изменения
  поведения — коммит `refactor(...)` + запись в `docs/review/refactoring-log-stage1.1.md`
  (что, почему, ID находки, защищающие тесты). Если рефакторинг задел спеку — остановиться и разделить.
- Не смешивать: вынос роутера ↔ правка сериализаторов; разделение `index.html` ↔ UI-исправления;
  архивация changes ↔ слияние канона; ввод линтера ↔ исправления; lock-файл ↔ обновление зависимостей;
  миграция схемы ↔ код, который её использует.
- Перед фичей — один пункт из очереди `docs/review/findings/stage1.1/00-registry.md`
  («Очередь на ближайшую сессию»).
- Документация: история изменений → `CHANGELOG.md`; поведение → OpenSpec-дельта/канон; «почему» →
  комментарий в коде (образцы: `app/surfaces/__init__.py`, `app/migrations.py`, `app/surface_secrets.py`,
  `pyproject.toml`). Ни один факт не записывается во второй документ — только ссылка.
- Язык: документация, спеки, отчёты — русский; идентификаторы, env-имена, пути API, логи, комментарии
  в коде, сообщения коммитов — английский. Внутри файла не смешивать.

## Как проверять

- `pytest -q` из корня (`pyproject.toml` задаёт `pythonpath`): ≈ 5 500 тестов, 10–13 минут — в фоне, с
  выводом в файл и своим кодом выхода (конвейер `| tail` его маскирует). Точечно — `pytest tests/test_x.py -q`.
  Полный прогон — перед коммитом, не после каждой правки. Сети в тестах нет: сокет-страж в `tests/conftest.py`.
- После правки `index.html`, `styles.css`, `i18n.js`, `app.js`: `python scripts/build_frontend.py --api-base-url https://api.example.test`
  (артефакт в `dist/frontend/`, туда же смотрит деплой на REG.RU).
- `python -m ruff check app tests scripts` — гейт CI (шаг `Lint` в job `test`), падает там же, где
  локально: неиспользованный импорт и порядок импортов тесты не видят. Версия — пин из
  `pyproject.toml` (`ruff>=0.16,<1`).
- После правки `app/main.py` или `app/config.py`: `python -c "import app.main"`.
- Скрипты вне репозитория — только с `PYTHONPATH=.`: в site-packages лежит устаревшая копия пакета.
- `openspec validate --all` — после любой правки `openspec/`.
