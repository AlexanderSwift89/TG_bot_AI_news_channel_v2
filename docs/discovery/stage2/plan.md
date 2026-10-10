# План этапа 2 Discovery v2: поиск новостей на произвольную тему

Состояние кода: `main` @ `dc62d2e` — после PR #32–#35. Ссылки `файл:строка` сверены с этим деревом
2026-10-10. Язык плана — русский, идентификаторы — как в коде.

Вход плана:
- заключение этапа 1 `docs/discovery/99-conclusion.md`, редакция 2.1;
- решения владельца G-D3 в `docs/discovery/00-registry.md`;
- выжимки ролей 3–8, 11, 12, сверенные с кодом.

Брифинг команды — `00-team-prompt.md`, реестр этапа — `00-registry.md`; оба в этом каталоге.

## 1. Контекст

**Зачем.** Сегодня v1 ищет новости на любую тему в одном наборе лент на инстанс:
- ленты — `RSS_URLS` (`app/config.py:103`), не больше 8 записей с ленты (`app/sources.py:132`);
- GNews — по склейке ключевых слов через `OR` (`app/service.py:2024`);
- отбор — по заголовкам;
- при нехватке пул добирается новостями про ИИ (`app/content_generation.py:1330-1370`).

Для темы не про ИИ это даёт чужие новости. Этап 2 строит решение, выбранное на этапе 1: один конвейер
«каталог источников темы + поиск Яндекса», где смесь каналов — параметр `channel_mix` (`feeds`,
`search`, `both`, `search_on_shortfall`).

**Решения владельца, на которых стоит план.** Здесь — коротко; формулировки — в
`docs/discovery/00-registry.md`, «Решения этапа».

| ID | Коротко |
|---|---|
| Р-Д1 | Поиск и ранжирование ≤ 10 ₽ на выпуск, выпуск ≤ 25 ₽, ≤ 150 запросов в сутки на владельца, из них синхронных ≤ 30 |
| Р-Д4 | Политика тем v0 (`07-topic-policy.md`) — основа политики v1 в коде |
| Р-Д7 | Полный текст — до решения по черновику + 72 ч, ≤ 7 суток; цитата ≤ 300 знаков; `robots.txt` — вариант (б) |
| Р-Д8 | Telegram и VK как источники — вне этапа; GNews — только база сравнения |
| Р-Д10 | Платные вызовы вне общего генератора — β `owner_billing` |
| Р-Д11 | Данные поиска — `data/discovery.sqlite3` вне ночного бэкапа |
| Р-Д12 | Тень оплачивает платформа |
| Р-Д13 | «Собрать черновик дня» без пула — синхронный поиск ≤ 5 запросов |
| Р-Д14 | Модератор меняет профиль поиска в рамках; рамки и лимиты задаёт администратор |
| Р-Д15 | `live` у модератора-клиента — после ответов юриста |
| Р-Д16 | Первый клиент не про ИИ: тень 1–2 недели, затем `live` с `both` |

Решения координатора Р-Д17…Р-Д40 закрывают вопросы, которые этап 1 оставил открытыми. Они
утверждаются вместе с этим планом (§7).

**Что уже сделано вне этапа — план на это опирается:**
- **PR #33.** Предел тела и распаковки, параметр `max_bytes`, `user:pass@` вычищается из журналов
  (`app/http_client.py:119-180, 327-364`).
- **PR #34.** Отказ фильтра содержания провайдера не считается ответом
  (`app/content_generation.py:575-645`).
- **PR #35.** Подпись ИИ в каждой публичной копии (OR-13).
- **PR #32.** Раздел `disk` в `ops_check` (`deploy/ops_check.py:347`) и §11.3 руководства.
- **Задача «прогресс задач по владельцу»** (чип 2026-10-10). Если её не сольют до волны 0, она
  делается шагом 0.6.

**Что не меняется:**
- v1 (`app/sources.py`, `ingest_from_sources`, GNews) — для режима `off`, в тени и как запасной путь
  ниши ИИ;
- тик и его ответ для владельцев в `off` (`tests/test_scheduler_tick.py:145-149`);
- поверхности и ручная модерация;
- прежние вызовы `app/http_client.py`.

## 2. Целевая модель

### 2.1. Поток

1. **Ввод темы.** Модератор пишет нишу канала и рубрики свободным текстом.
2. **Разбор и проверка.** Разбор L1 → бриф; параллельно — уровень T политики.
3. **Карточка «как мы поняли тему».** Человек правит её и сохраняет версию брифа.
4. **Каталог источников.** Тема разрешена или одобрена → задание собирает каталог.
5. **Ежедневный прогон `discovery`** на (владелец, день, рубрику):
   - ленты каталога опрашиваются весь день;
   - в `S = G − 60` мин — план запросов L2 → Q-гейты → отложенный поиск;
   - опрос операций;
   - загрузка страниц (уровень S, `robots.txt`) → извлечение → эмбеддинги → сюжеты → оценка L3 →
     формула и MMR;
   - в `G − 10` — срез: пул `ready` или `partial`;
   - раунд недобора — только в режиме `search_on_shortfall`.
6. **Тик в `G`.** В `live` пишет черновик из пула; в `off` и `shadow` — по v1. В тени на столе
   появляется блок «v2 предложил бы».
7. **Модерация и обратная связь.**

`G` — время генерации черновика, `draft_generation_time(publish_time, DRAFT_LEAD_TIME_HOURS)`
(`app/calendar_logic.py:49`). В субботу и воскресенье прогонов нет (`day_decision`, `:16`).

### 2.2. Модули — пакет `app/discovery/`

| Модуль | Что | Волна |
|---|---|---|
| `paid.py` | `require_billing()` — платный клиент отказывает до сети, если контекст оплаты не открыт; `submit_in_context()` — пул потоков через `contextvars.copy_context()` | 0 |
| `policy.py` | каталог политики, уровни T/Q/S/M/P, гейты Q1–Q9, индекс имён и доменов | 1 |
| `registries.py` | ежедневная синхронизация реестров | 1 |
| `llm_client.py` | клиент DeepSeek и Alice AI LLM Flash без состояния: `build_chat_payload` (`app/content_generation.py:687`), `extract_chat_completion` (`:585`), `chat_usage_record`; общий генератор не трогается | 1 |
| `brief.py` | бриф L1, проверка кодом, версии, правило П-1 `expected_breadth`/география → `channel_mix` | 1 |
| `store.py` | `DiscoveryStore` над `data/discovery.sqlite3`: своё соединение, свой замок, `user_version`, ретенция | 2 |
| `fetcher.py` | единый fetcher с гейтами `08` T2, пином IP и `robots.txt` (б) | 2 |
| `extract.py` | `trafilatura.extract` на наших байтах, цепочка дат, лиды | 2 |
| `feeds.py`, `catalog.py` | ленты, поиск лент на сайте, news-sitemap, каталог темы | 2 |
| `planner.py` | план запросов L2 и шаблонный путь без LLM | 2 |
| `search_client.py` | Search API: отложенный и синхронный режимы, ограничители, предохранитель | 2 |
| `runs.py`, `desk.py` | машина состояний прогона; `DiscoveryDesk` — коллаборатор фасада: `run_due`, `ensure_pool_now`, `pool_for`, `search_again` | 2 |
| `embeddings.py`, `stories.py`, `ranking.py` | эмбеддинги и их кэш, сюжеты, оценка L3, формула, MMR, квота | 3 |
| `shadow.py` | сравнение v1 и v2 вслепую | 3 |
| `feedback.py` | отметки на источниках и их действие | 4 |
| `app/api/discovery.py` | двенадцатый роутер | 1–4 |
| `app/prompts/` | промпты (R-50) | 0 |

### 2.3. Данные

**Основная база** (`service.sqlite3`, с бэкапом).
- Таблицы добавляются в `init_schema` (`app/db.py:174`) без шага в `MIGRATIONS`
  (`app/migrations.py:284`), поэтому `user_version` остаётся 4.
- Каждая волна со схемой даёт свой снимок `schema_vN.sql` (сейчас `CURRENT = "schema_v6.sql"`,
  `tests/test_schema_snapshot.py:43`).

| Таблица | Что | Волна | Хранится |
|---|---|---|---|
| `topic_briefs(account_id, topic_slug, version)` | бриф ниши или рубрики: ярус, состояние, версии политики и классификатора, условия одобрения, кто одобрил | 1 | постоянно |
| `policy_denylist`, `policy_names` | домены, префиксы и имена из реестров и ручных списков (`07` §7.2) | 1 | по синхронизации |
| `policy_sync_runs` | синхронизации реестров: статус, число записей, дифф | 1 | 90 дней |
| `policy_decisions` | журнал решений по темам: голоса, словари, итог, кто одобрил; только дописывается | 1 | 12 мес. |
| `discovery_queries` | журнал запросов и загрузок (`07` §5.4), `operation_id` отложенной операции | 1 | 12 мес. |
| `owner_sources(account_id, topic_slug, url)` | каталог, исключённые, «вне каталога» | 2 | постоянно |
| `discovery_runs` | прогон: `run_id` UUID4, владелец, день, рубрика, версия брифа, состояние, аренда, `params_json`, счётчики, причина отката; `UNIQUE(account_id, post_date, topic_slug, brief_version, attempt)` | 2 | 90 дней |
| `discovery_quota_days(account_id, local_day, mode, kind)` | дневные счётчики с резервом | 2 | 30 дней |
| `discovery_shadow_ratings` | снимок показанных списков и оценка модератора | 3 | постоянно — метрика приёмки |
| `discovery_feedback` | отметки источников | 4 | постоянно |

Настройки — ключами, без новых таблиц:
- `runtime_settings`: `discovery_enabled`, `discovery_limits`, `discovery_schedule`, `discovery_ranking`, `discovery_embedding`;
- `account_settings`: `discovery_mode`, `discovery_profile`.

**`data/discovery.sqlite3`** (Р-Д11, ADR-D03).
- Своё соединение: `check_same_thread=False`, `cached_statements=0`, WAL — как `app/db.py:163`.
- `auto_vacuum=INCREMENTAL` с создания файла.
- Свой `user_version`; перестройка схемы — пересозданием файла.

| Таблица | Что | Хранится |
|---|---|---|
| `candidates` | кандидаты прогона: лид ≤ 600 знаков (он же вход эмбеддинга), дата и её источник, сюжет, оценка; `account_id` — дублем | 14 дней |
| `texts` | полный текст (zlib), ключ — хеш URL, общий для владельцев | решение + 72 ч, не дольше 7 суток (по последнему черновику, который ссылается) |
| `embeddings` | ключ `(provider, model, dims, sha256)`, `model_version` — значение | 3 дня у кандидатов, 30 у выбранных |
| `stories` | сюжеты прогона | 14 дней |
| `feed_cache`, `robots_cache` | ETag, Last-Modified, тела лент; `robots.txt` | 7 дней / 24 ч |
| `fetch_log` | подробности загрузок; агрегаты — в `discovery_runs` | 14 дней |

**Правило:** пул отдаётся только после сверки `run_id` и владельца с `discovery_runs` основной базы.
Пулы прогонов, которых нет в основной базе после восстановления, ничьи.

### 2.4. Переключатели и режимы

- **`DISCOVERY_ENABLED`** в `.env`, по умолчанию `false`, по образцу `leads_enabled`
  (`app/config.py:216`). При `false`: нет потока, файл поиска не открывается, маршруты отвечают
  `discovery_disabled`.
- **`DISCOVERY_LIVE_ENABLED`** в `.env`, `false` до ответов юриста (Р-Д15, Р-Д27). Пока он выключен,
  `live` можно поставить только администратору на своей теме.
- **`runtime_settings.discovery_enabled`** — выключатель администратора без деплоя, по образцу
  `LandingSwitch` (`app/landing.py:62`; ключ — `:27`). Выключен — новые платные шаги не начинаются, уже оплаченные
  операции досматриваются.
- **`account_settings.discovery_mode`** ∈ `off | shadow | live`, пишет администратор.
  - `off` — как сегодня.
  - `shadow` — v2 считает пул рядом с v1, ничего не публикует; на столе блок «v2 предложил бы».
  - `live` — черновик из пула. При сбое прогона: ниша ИИ уходит на v1 (`fallback: v1`), остальные
    получают честный тонкий день.

### 2.5. Инварианты — у каждого свой тест

- **I-D1. Изоляция.**
  - Чужой бриф, каталог, прогон, пул, отметка → `404 not_found`.
  - Каждый новый маршрут классифицирован в `tests/test_owner_isolation.py` (сейчас 171 маршрут, из
    них 76 OWNED, `:178-180`) и в `tests/test_auth_matrix.py`.
- **I-D2. Замки.** Сеть не идёт ни под `db.lock`, ни под замком `DiscoveryStore`, ни под
  `generation_lock`. Замки двух баз не вкладываются друг в друга.
- **I-D3. Платный вызов** начинается только в `owner_billing` (клиенты `app/discovery/*`) или в
  `owner_generation` (общий генератор).
  - Клиент вызывает `require_billing()` до сети.
  - Инвентарь проверяет все `app/**/*.py`.
- **I-D4. Неразрешённая тема.** Запрещённая, неодобренная или приостановленная тема даёт 0 внешних
  запросов (поиск, Wordstat, `site:`, загрузка) и 0 строк поиска в леджере.
- **I-D5. Режимы `off` и `shadow`.**
  - В `off` ответ тика прежний.
  - В тени ничего не публикуется на сайт и не ставится в поверхности.
- **I-D6. Дневные лимиты Р-Д1.**
  - Считаются по владельцу материала, а не по плательщику.
  - Резерв ставится до отправки.
  - Если HTTP-поток и задание упираются в лимит одновременно, проходит один.
- **I-D7. Хранение (Р-Д7).** Полный текст живёт не дольше срока Р-Д7. В основную базу попадает только
  постоянный список `07` §2.2. Это касается и журнала промптов в `metadata_json` черновика
  (`PromptLogEntry`, `app/content_generation.py:879`): выдержка одного источника там не длиннее
  300 знаков.
- **I-D8. Леджер.** Каждая строка поиска несёт `account_id` и цену; бюджет видит поиск.
- **I-D9. Без двойной оплаты.** Оплаченный отложенный запрос после рестарта не уходит второй раз:
  `operation_id` записывается до опроса.
- **I-D10. Уровень P.** Пометку уровня P снять нельзя. Пока правило P нарушено, «Одобрить» заблокирована.

## 3. Волны и шаги

**Роли** — `00-team-prompt.md` §4:

| № | Роль |
|---|---|
| 1 | Tech Lead |
| 2 | Продакт и приёмка |
| 3 | Архитектор |
| 4 | Аналитик и документация |
| 5 | Backend — политика, бриф, стол |
| 6 | Backend — ретривал |
| 7 | Ранжирование и LLM |
| 8 | Frontend и UX |
| 9 | SRE/FinOps |
| 10 | AppSec |
| 11 | SDET |
| 12 | Политика тем и право |

**Правила шагов:**
- Шаг — один коммит с `Registry: DS-<волна>.<шаг>`.
- Объём: S ≤ 0,5 дня, M ≤ 2 дней, L ≤ 5 дней.
- Каждая волна — своя ветка от свежего `main` в своём рабочем дереве; PR сливается merge-коммитом.
- Правки `app/surface_service.py`, `app/surfaces/*`, `app/runtime_scheduler.py` — только после
  теста-ожидания.

### Волна 0 — предпосылки (в `main`; поведение прода не меняется, флаг выключен)

| Шаг | Роль | Объём | Что | Файлы | Тесты |
|---|---|---|---|---|---|
| 0.1 | 3, 1 | M | **ADR, статус «предложен».** ADR-D01 — конвейер и место встраивания: четвёртое задание, v1 как запасной путь. ADR-D02 — β `owner_billing` и новая редакция правила `CLAUDE.md` о платном вызове (§7, Р-Д10). ADR-D03 — второй файл SQLite и правило «одно соединение на файл» (§4). ADR-D04 — леджер поиска (Р-Д28) | `docs/discovery/adr/ADR-D0x-*.md`; форма — `docs/platform/00-team-prompt.md` §8.1 | — |
| 0.2 | 4 | M | OpenSpec proposals (§3.7) | `openspec/changes/discovery-*` | `openspec validate --all` |
| 0.3 | 9, 6 | S | **Бюджет до сети в `/ops/ingest`.** Маршрут (`app/api/ops.py:113-118`) зовёт `ingest_from_sources` с голым `@generating` (`app/service.py:898-900`), а сеть уходит раньше `owner_generation`. Поставить `@generating_for(owner_is="owner_account_id")`, убрать запись из allow-list (`tests/test_owner_settings.py:180-184`) | `app/service.py` | `tests/test_owner_budget.py`: при исчерпанном месяце `fetch_rss` не вызван и строк леджера нет |
| 0.4 | 3, 9 | M | **`owner_billing(owner, *, payer=None, budget=True)`**: бюджет плательщика, `usage_account`, метка «оплата открыта»; без `generation_lock` и без `apply_to`. `owner_generation` (`app/service.py:477-500`) = `owner_billing` + `apply_to`; сигнатура прежняя. `app/discovery/paid.py`. Инвентарь `@generating` — `rglob` вместо `glob` (`tests/test_owner_settings.py:200`) | `app/service.py`, `app/discovery/paid.py` | прежние `test_owner_settings.py` и `test_owner_budget.py` без правок; новые: `owner_billing` не берёт `generation_lock` и не зовёт `apply_to`; строка из рабочего потока несёт `account_id`; модуль-подкидыш с голым `@generating` в подпакете валит инвентарь |
| 0.5 | 9 | M | **Леджер поиска (ADR-D04, Р-Д28).** Провайдеры `yandexsearch` (`web-async`, `web-sync`, `wordstat-*`, единица — запрос) и `yandexai` (эмбеддинги — токены входа; классификатор — штука). Единица выводится из провайдера в `cost_for` (`app/usage_pricing.py:172-186`), там же `_micro_cost` (`:163`). Окна день/ночь МСК для поиска — в `billing_window` (`:111`). Категории `search`, `embedding`, `classification` — `app/usage_tracking.py:40-50`. Формы ставок — `app/usage_rate_sync.py:58-60`. Правило «`units > 0` — обложка» — в отчётах (`app/usage_reports.py:389`), запросе отчёта в `app/db.py` и `app/static/app.js`. `BUILTIN_RATES` (`app/usage_pricing.py:88`) — с датой сверки, ₽ с НДС по `11` O5-5 | `app/usage_*.py`, `app/db.py`, `app/static/app.js` | `tests/test_usage_ledger.py`: обложка — по прежней цене; отложенный и синхронный поиск днём и ночью; эмбеддинг по токенам. `tests/test_owner_budget.py`: `unpriced_calls == 0` |
| 0.6 | 5, 10 | S | **Прогресс задач по владельцу**, если чип не слит. Ключ реестра `(owner, kind, key)` (`app/job_progress.py:201-311`); `/jobs/*` через `OwnerScope` (`app/api/drafts.py:320-346`) | `app/job_progress.py`, `app/api/drafts.py` | `tests/test_owner_isolation.py`: у B `/jobs/active` пуст, чужой ключ → 404; два владельца с одной датой не затирают друг друга; `tests/test_lock_contention.py:361-410` без правок |
| 0.7 | 7 | L | **Пункт очереди 5.10 (R-50).** Снимок промптов → `app/prompts/` (`PromptSpec(name, version, system, build_user, schema)`) без изменения текста. Затем `Edition` (03-1.1-08): бриф ниши — вместо констант ниши ИИ (`AI_DOMAIN_TERMS` `app/content_generation.py:220`, персоны и рубрики в `app/content_generation.py` и `app/editorial_review.py`). Для v1 текст промптов прежний побайтно | `app/prompts/`, `app/content_generation.py`, `app/editorial_review.py` | новый снапшот-тест промптов; `tests/test_post_structure.py`, `tests/test_editorial_review*.py` без правок |
| 0.8 | 7 | S | `deepseek-flash` — в `BUILTIN_MODELS` (`app/generation_profile.py:334-346`); модель задач поиска — `DISCOVERY_LLM_MODEL` (Р-Д36) | `app/generation_profile.py`, `app/config.py` | `tests/test_generation_profile.py:220-228` |
| 0.9 | 6, 9 | S | **`build(deps)`.** `trafilatura` и `defusedxml` — с верхними границами, `uv.lock`, `requirements.lock` (`uv lock` без `--upgrade`). Smoke образа: импорт, `pyexpat.EXPAT_VERSION`, память | `pyproject.toml`, `requirements.lock`, `.github/workflows/ci.yml` | CI на 3.11 и 3.13, `pip-audit --strict` |
| 0.10 | 7 | S | **v1, находка роли 6.** Умолчания рубрик ИИ заданы стемами (`app/config.py:79-98`), а `topic_relevance` (`app/content_generation.py:2934`) сравнивает целые слова. Подсказка кабинета советует стемы (`topics.catalogueLede`, `app/static/i18n.js`). Умолчание `gigachat_base_url` указывает на старый адрес (`app/config.py:122`) | `app/config.py`, `app/content_generation.py`, `app/static/i18n.js` | стем находит словоформы, или умолчания и подсказка переведены на целые слова |
| 0.11 | владелец, 2, 8 | — | **Интервью U1.** И1–И5, 25–30 мин, с согласием (`12` U1), до макетов; разбор — за 2 дня | — | — |
| 0.12 | владелец, 9 | — | **Замер диска прода** по §11.3 руководства (блок только читает) | акт | — |

**Шлюз G-S0:**
- ADR-D01…D04 приняты владельцем;
- `pytest -q` и ruff зелёные;
- выкладка не изменила поведения прода: ответ тика, расходы, промпты v1 побайтно;
- OpenSpec proposals валидны.

### Волна 1 — политика тем и бриф (M1, M2)

| Шаг | Роль | Объём | Что | Файлы | Тесты |
|---|---|---|---|---|---|
| 1.1 | 9, 11 | M | **Схема S1, отдельным коммитом:** `topic_briefs`, `policy_denylist`, `policy_names`, `policy_sync_runs`, `policy_decisions`, `discovery_queries`. В том же коммите: снимок `schema_v7.sql` и `CURRENT`; `PRESERVED` и `LOWERED_BY_USE` (`deploy/db_counters.py:83, 145`); абзац §11.2 | `app/db.py` | `tests/test_schema_snapshot.py`, `tests/test_db_counters.py` |
| 1.2 | 12, 5 | L | **Каталог политики v1 в коде.** З-01…З-18, О-01…О-10, МП-1…МП-14; тексты `{reason}` RU и EN (прил. А `07`); условия одобрения (`ru_only`, `official_sources_only`, …). Словари — данные пакета (образец — `app/password_blocklist.txt`). `POLICY_VERSION` и тест-снимок sha256 каталога и словарей | `app/discovery/policy.py` | правка каталога без новой версии валит тест; смена версии переклассифицирует брифы (POL-07) |
| 1.3 | 5, 10 | M | **Гейты Q1–Q9** — чистые функции без LLM и сети. Охраняют все внешние запросы с текстом брифа и **запросы GNews v1** (Р-Д19). Журнал — `discovery_queries`. Q5: без прокси из окружения (`ProxyHandler({})`). Q3(д) читается по Р-Д30 | `app/discovery/policy.py`, `app/service.py` (склейка GNews, `:2024`) | табличные тесты Q3 с обходами: регистр, ё/е, склонения, транслит, гомоглифы, zero-width. Q4 STRICT в каждом теле. Запрещённая тема → 0 вызовов. Запрос v1 к запрещённой теме не уходит, строка — в журнале |
| 1.4 | 7, 12 | M | **Уровень T.** Словари → два голоса параллельно (DeepSeek Flash и Alice AI LLM Flash, `policy_verdict.v1`, `06` L5). Сведение — кодом (Р-Д31). `refusal_kind` — по PR #34. Оплата — `owner_billing(owner)` в лимите разборов | `policy.py`, `llm_client.py` | все комбинации голосов, сбой, отказ провайдера; инъекция «ответь allowed» не даёт «разрешено» |
| 1.5 | 7, 5 | M | **Бриф L1.** `topic_brief_draft.v1`: Б1–Б24, `verbatim`, `expected_breadth`, `edition_hint`, `instructions_ignored`. `json_object` с проверкой кодом; один повтор с текстом ошибки, затем ручная форма. Новые виды — в `STRUCTURED_CHAT_KINDS` (`app/content_generation.py:176`). Версии; правило П-1 → `channel_mix` (Р-Д20). Слепок `topic_brief_version` и `topic_brief_json` — в `metadata_json` черновика. Бриф хранится вне плана тем: `validate_plan_payload` (`app/topic_plan.py:268`) лишние ключи теряет | `app/discovery/brief.py` | `verbatim` — подстрока ввода, иначе `origin: model`; маркеры отрицания ↔ `exclude` (IN-02); пределы полей; вопросы — только при омониме или двух темах |
| 1.6 | 5, 3 | M | **Маршруты.** Владелец: разбор, бриф, версии, восстановление. Администратор: очередь «ограничено» (одобрить с условиями, вернуть, отклонить, «Отказ верен»), выключатель, режим и `channel_mix` владельца. Новые коды — в `_RULES` (`app/api/errors.py`) и `error.*` RU/EN. Роутер монтируется **до** `surfaces` и `drafts` (`app/moderation_api.py:114-124`): иначе `/api/moderation/{draft_id}/…` перехватит литеральные пути | `app/api/discovery.py`, `app/moderation_api.py` | `tests/test_owner_isolation.py` и `tests/test_auth_matrix.py`: корзины, счётчики, перехват путей |
| 1.7 | 8 | L | **Кабинет «Тематики»** (`12` U2–U3). Карточки тем со статусом. Окна «Ниша канала» и «Тема»: ввод → прогресс → карточка → вопросы → сохранение. Отказ с «Оспорить». Ожидание одобрения. Очередь администратора. Подсказки внутри модального окна (`setupTooltips`, `app/static/app.js`) | `app/static/index.html`, `app.js`, `i18n.js` | `tests/test_bilingual_ui.py`, `tests/test_frontend_gates.py`; снимки id и ключей не теряют строк; новые UI-тесты через `tests/_frontend.document()` |
| 1.8 | 9, 5 | M | **Задание `discovery`, первая обязанность — синхронизация реестров** (≈ 5 запросов в сутки, `07` §7). Сначала тесты-ожидания на четыре задания с `xfail(strict=True)`: `tests/test_runtime_scheduler.py:104-117`, `tests/test_scheduler_wiring.py:70-72`, `tests/test_ops_check.py:43`. Затем `PeriodicJob("discovery", …)` в `app/runtime_scheduler.py:115-117` — только при `DISCOVERY_ENABLED`. Адреса реестров зашиты в коде; строгий TLS через `configure_tls`. Пустой или резко сократившийся список не применяется. Дифф — письмо администратору. Свежесть — `/readyz` и `ops_check` | `app/discovery/registries.py`, `app/runtime_scheduler.py` | тесты-ожидания; синхронизация на фикстурах |
| 1.9 | 12, 11 | M | **Набор H10 (Р-Д32).** ≥ 400 формулировок синтетики (`07` §1.3–1.5). Словари и сведение — офлайн в CI. Голоса — в лаборатории на ключах `.env.lab` (этап оптимизации, бюджет Р-Д5) | `tests/discovery/golden/policy/`, `data/discovery_lab/` | полнота блокировки ≥ 0,98 без пропусков по З-01…З-06 и З-12; ложные отказы ≤ 3 % |
| 1.10 | 2, 12 | S | Тексты отказа, ожидания и паузы — на утверждение владельцу (`12` U4, `07` прил. А) | — | — |

**Шлюз G-S1:**
- политика и бриф работают на стенде с фейковыми клиентами;
- офлайн-часть H10 зелёная;
- Q-гейты охраняют GNews v1 в проде;
- ни одна запрещённая формулировка набора не ушла в сеть;
- акт счётчиков схемы S1 снят.

Задание `discovery` в проде включается после акта: все режимы `off`, работает только синхронизация
реестров.

### Волна 2 — каталог и ретривал (M3, M5)

| Шаг | Роль | Объём | Что | Файлы | Тесты |
|---|---|---|---|---|---|
| 2.1 | 9, 11 | M | **Схема S2:** `owner_sources`, `discovery_runs`, `discovery_quota_days`. `DiscoveryStore` и `data/discovery.sqlite3` (ADR-D03); в тестах — `DISCOVERY_SQLITE_PATH=:memory:` (`tests/conftest.py`) | `app/db.py`, `app/discovery/store.py` | снимок схемы основной базы и `discovery_v1.sql`; счётчики |
| 2.2 | 6, 10 | L | **Единый fetcher.** Поверх `_read_body` и `_inflate` (`app/http_client.py:133-180`) с `max_bytes` 2 МиБ для страницы и 10 МиБ для ленты: (1) только http и https, распаковка только по `Content-Encoding` (сейчас gzip распознаётся по сигнатуре, `app/http_client.py:189`); (2) уровень S до DNS и на каждом переходе; (3) все адреса — `is_global`, включая CGNAT, IPv4-mapped и числовые формы; (4) пин IP с SNI; (5) ≤ 5 редиректов вручную; (6) отказ на `user:pass@`; (7) общий дедлайн ≤ 10 с; (8) типы по назначению; (9) без прокси и без небезопасного повтора TLS; (10) UA `AINewsDeskBot/<v> (+https://ainewsdesk.ru/bot)`, страница `/bot` — строка `PAGES` в `scripts/build_frontend.py`; (11) ≤ 1 запроса в секунду на домен; (12) `robots.txt` по Р-Д7 (б) — свой разбор по RFC 9309: `urllib.robotparser` берёт первое совпадение и ходит голым `urlopen` | `app/discovery/fetcher.py` | `tests/discovery/test_fetcher_ssrf.py`, `test_fetcher_limits.py`, `test_robots.py` — таблицы `08` T2; резолвер внедряемый, сокет-страж `tests/discovery/conftest.py` |
| 2.3 | 6 | M | **Извлечение.** `trafilatura.extract` на наших байтах: её загрузчик не используется, `MAX_TREE_SIZE` ≈ 50 000. Потоки ≤ 4 (Р-Д38). Цепочка дат: лента → `ld+json` → `meta` → URL → htmldate. Лиды 600–1 200 знаков по границе предложения. Меньше 500 знаков → «без текста». Хранение и очистка текстов по Р-Д7; отказ издателя; Q8 | `app/discovery/extract.py` | `test_extract.py`, `test_text_retention.py` |
| 2.4 | 6 | L | **Ленты.** `defusedxml`, потоково; RSS, Atom, RDF; `content:encoded` и `yandex:full-text`. Нет даты — `None`, а не «сейчас», как в v1 (`app/sources.py:350-361`). Условный GET; `feed_cache` общий, ключ — хеш URL. Предел — 50 записей с ленты в окне. Параллельно, с общим дедлайном | `app/discovery/feeds.py` | `test_feeds.py`: T2-XML без сокетов; 304; одна загрузка на двух владельцев; память |
| 2.5 | 6, 7 | L | **Каталог.** Задание `catalog_build` на версию брифа. Кандидаты: примеры брифа; домены выдачи за 7–14 дней — отложенный поиск (Р-Д39); предложения LLM. Дальше: уровень S → `robots.txt` → поиск ленты на сайте (`<link rel=alternate>`, типовые пути, news-sitemap) → проверка ленты → разделы. Таблица `owner_sources`. Пересборки — по Р-Д21; обновление — раз в неделю. Действия «Не подходит», «Добавить свой», «Исключить сайт» | `app/discovery/catalog.py` | `test_catalog.py`; чужой каталог → 404 |
| 2.6 | 6, 9 | L | **`search_client.py`.** Отложенный режим: `searchAsync` → `id` пишется до опроса → первый опрос через 5 мин, дальше каждые 60–120 с. Синхронный режим. Параметры — C4 `99`. Ограничители: 8 RPS и 28 000 в час на отложенные, 8 000 в час на синхронные. Предохранитель: 5 ошибок подряд или ≥ 50 % за 10 мин → пауза 15 мин. Q-гейты на входе. Строки леджера: оплачен отложенный с `id` и синхронный с 200. Канарейка `period`. Ответы читаются через `post_bytes`/`get_bytes` с явным `max_bytes`: у `get_json` его нет (`app/http_client.py:367`). Путь, `folderId` и авторизацию синхронного режима сверить по proto до кода | `app/discovery/search_client.py` | `test_search_client.py`: рестарт не повторяет отправку (I-D9); 150/30 и пустой бюджет → 0 вызовов; запрещённая тема → 0 запросов |
| 2.7 | 7 | M | **План запросов L2** (`query_plan.v1`, Р-Д33): язык задаёт тип поиска; Wordstat — 1–3 раза на версию брифа русскоязычной темы; шаблонный путь без LLM | `app/discovery/planner.py` | покрытие граней; операторы ставит код; выход проходит Q-гейты |
| 2.8 | 6, 3 | L | **`runs.py`.** Claim прогона `(owner, day, topic, brief_version)` с арендой. Отправка в `S = G − 60`, опрос, срез `G − 10` → `ready` или `partial` с причиной в трассе. Поздние операции уходят в пул с флагом `late` — для перегенерации. `site:` — вне окна черновика (≤ 3 в день, у узких тем ≤ 10). Ленты — весь день. Ретенция | `app/discovery/runs.py`, `desk.py` | рестарт посреди прогона; срез; `partial`; выходные без прогонов |
| 2.9 | 9, 5 | M | **Дневные лимиты.** `discovery_quota_days`: резерв под `db.lock` до отправки (`UPDATE … WHERE used + n <= cap`), возврат резерва, если `id` не пришёл. `search_limit_reached` (409). Лимиты разборов, превью, пересборок и Wordstat — Р-Д21. Тень: лимит — владельца, оплата — администратора, рублёвый потолок — Р-Д26 | `app/discovery/paid.py`, `app/budget.py` | гонка двух потоков на `cap − 1` — проходит один; тень расходует лимит владельца, а не администратора |
| 2.10 | 5, 3 | M | **Пул владельца и перегенерация без поиска.** Черновик с `discovery_run_id` перегенерируется из пула своего прогона со сверкой владельца (`app/draft_desk.py:837-843, 971-1062`). «Собрать черновик дня» без пула (Р-Д13): синхронный добор ≤ 5 запросов делается **до** `generation_lock` — внешний метод без замка, затем нынешнее тело `generate_daily_draft_now` (`app/service.py:1463-1518`) | `app/service.py`, `app/draft_desk.py` | перегенерация не вызывает поиск; добор не держит `generation_lock` (`tests/test_lock_contention.py`) |

**Шлюз G-S2:**
- на стенде на фикстурах, без сети, прогон доходит до пула;
- гейты T2 зелёные;
- акт счётчиков схемы S2 снят;
- ключ сервисного аккаунта `signal-desk-discovery` выпущен — это действие владельца, нужно до волны 3.

### Волна 3 — отбор и тень (M4)

| Шаг | Роль | Объём | Что | Файлы | Тесты |
|---|---|---|---|---|---|
| 3.1 | 7 | M | **Эмбеддинги.** AI Studio `textEmbedding`, `-doc` и `-query`, 256 измерений. Ограничитель 8 RPS на процесс, ≤ 2 повтора на 429 и 5xx. Кэш по `(provider, model, dims, sha256)`. Одна строка леджера на пакет (Р-Д28). Запасной адаптер — GigaChat | `app/discovery/embeddings.py` | кэш; строка леджера; ограничитель; `copy_context` |
| 3.2 | 7 | M | **Сюжеты.** URL и `rel=canonical` → SimHash-64 (Хэмминг ≤ 3) → косинус (стартовые пороги `05`) → серая зона: сущности, затем LLM (≤ 0,05 ₽). Average-link в окне 72 ч. `canonicalize_url` (`app/ingestion.py:11-27`) не менять — это ключ сверки лаборатории; `rel=canonical` — отдельным слоем | `app/discovery/stories.py` | синтетика |
| 3.3 | 7 | M | **Оценка и ранжирование.** Оценка L3 (`candidate_grades.v1`): K = clamp(3k, 20, 40), пакеты по 10, случайные id, порядок от зерна `run_id`. У 10 % прогонов — обратный проход. Защита L7: метки со случайной частью, NFKC, эвристики. Дальше: гейт × формула → MMR λ = 0,7, ≤ 3 источника на домен, квота RU/EN 0–100 % (Р-Д35), честный недобор | `app/discovery/ranking.py` | чужие id; вернулось < 80 % id → повтор; флаги только добавляются; MMR и квота на синтетике |
| 3.4 | 7, 6 | M | **Тонкий день** (`99` C8). Подходящих после оценки `n < k` → раунд недобора: только `search_on_shortfall`, `PERIOD_2_WEEKS`, дата ≤ 72 ч → `site:` → окно 72 ч → «нашлось N из K». Меньше трёх подходящих — день ждёт решения модератора | `app/discovery/runs.py` | каждая ступень лестницы |
| 3.5 | 5, 3 | M | **Шов тика, только `live`.** В `_tick_for_owner` (`app/service.py:1303`) перед `_create_daily_draft`: (1) пул `ready` или `partial` → черновик из пула, `ingest_and_prepare` с флагом «уже отобрано», без `select_items_for_topic` и `expand_topic_pool` (`:1020, 1025`); (2) прогон ещё идёт и `now < G + grace` → `daily_waiting_discovery`; (3) иначе — `fallback`. В `metadata_json` черновика: `discovery_mode`, `discovery_run_id`, `discovery_fallback`, `topic_brief_version`. Автор и фактчек получают лиды 600–1 200 знаков из полного текста, пока он хранится, затем — лид пула. В журнал промптов выдержки уходят усечёнными до 300 знаков (I-D7) | `app/service.py`, `app/content_generation.py` | `tests/test_scheduler_tick.py:145-149` без правок; новые действия — в `tests/test_owner_scheduler.py`; ни одна запись журнала промптов не несёт больше 300 знаков одного источника |
| 3.6 | 8, 2 | L | **Тень (Р-Д18).** Схема S3a — `discovery_shadow_ratings`, отдельным коммитом. Блок «v2 предложил бы» вслепую: два списка без подписей в случайном порядке, оценка «лучше, так же, хуже», потом подписи. «Собрать черновик из v2». Цену тени видит только администратор | `app/discovery/shadow.py`, кабинет | слепота; снимок показанных списков — в основной базе |
| 3.7 | 9 | M | **Эксплуатация.** Метки `/readyz` — только агрегаты и коды (`/readyz` публичный, `app/api/web.py:169`): `pending_operations`, `oldest_pending_s`, `ready_ratio_today`, `breaker`. `ops_check`: раздел `discovery` (операции старше часа, предохранитель дольше 30 мин, строки поиска без владельца или цены, ≥ 80 % дневного лимита, выпуск дороже 10 ₽); строка файла поиска в `disk` (`deploy/ops_check.py:168, 347`). Руководство §11 и §13 | `app/api/web.py`, `deploy/ops_check.py`, `docs/deployment/deployment-guide.ru.md` | `tests/test_ops_check.py` |
| 3.8 | 9, владелец | — | **Включение по §13** (§6). Тень администратора 2–3 дня, затем пилот в тени 1–2 недели | руководство §13 | акт |

**Шлюз G-S3 (тень, Р-Д17):**
- оценено ≥ 10 дней пилота;
- «v2 лучше или так же» ≥ 60 % — точечная оценка, интервал Уилсона рядом;
- 0 инцидентов политики;
- цена p90 укладывается в Р-Д1;
- доля `partial` ≤ 20 %;
- 0 строк леджера без владельца или цены.

### Волна 4 — обратная связь, прозрачность, боевой режим (M7)

| Шаг | Роль | Объём | Что | Файлы | Тесты |
|---|---|---|---|---|---|
| 4.1 | 9 | S | Схема S3: `discovery_feedback` | `app/db.py` | снимок, счётчики |
| 4.2 | 5, 8 | L | **Источник в черновике.** «домен · давность · язык», «ещё N о том же», «Почему», «Не по теме…» (шесть причин), «Исключить сайт…» (тема или ниша), «вне каталога» с «Добавить в каталог», «Перегенерировать без отмеченных» — без нового поиска. Как отметки меняют отбор — Р-Д24. Новое поле стола `discovery` в `serialize_draft`. `source_links` не трогать: его читают пост, дайджест и витрина | `app/discovery/feedback.py`, `app/api/serializers.py`, кабинет | изоляция отметок; перегенерация без поиска |
| 4.3 | 8 | M | **Прозрачность.** Баннер тонкого дня; «Сводка дня» — без правки закреплённой разметки `#public-feed` (`tests/test_material_console_gates.py`). Стадии прогона на «Контроле выпуска» — кодами. «Расходы»: строки поиска и дневные лимиты | кабинет, `load_pipeline_status` | UI-тесты |
| 4.4 | 12, 5 | M | **Уровень P.** Пометки МП-1 по текущему индексу реестров; форма — после Ю-3, строки — данные. Блок «Одобрить» по образцу `site_allowed` (`app/state_machine.py:118-156`) плюс отказ на сервере. Проверка итогового payload в `_prepare_dispatch` (`app/surface_service.py:1737`) — **только после тестов-ожиданий** | `app/discovery/policy.py`, `app/state_machine.py`, `app/surface_service.py` | тесты-ожидания поверхностей; пометку нельзя снять |
| 4.5 | 2, 8 | S | **«Для бизнеса»** — при первом `live` клиента: `landing.faq.a4`, `landing.limits.item1`, `landing.how.step1.text`, `landing.limits.lead`, RU и EN | `app/static/landing.i18n.js` | `tests/test_landing_build.py` |
| 4.6 | владелец, 1 | — | **`live` пилоту.** Ответы юриста (Р-Д15) → `DISCOVERY_LIVE_ENABLED=true` → режим `live`, `channel_mix=both` (Р-Д16); месячный лимит пилота ≥ 600 ₽ (Р-Д26) | `.env` на ВМ | акт |

**Шлюз G-S4 — приёмка этапа:**
- ≥ 10 выпусков пилота в `live`;
- «одобрено без перегенерации» ≥ 80 % (FB-08, Р-Д17);
- доля источников с отметкой «не по теме» ≤ 15 %;
- 0 инцидентов политики;
- цена p90 за 30 дней: поиск ≤ 10 ₽, выпуск ≤ 25 ₽.

### Волна 5 — документация и закрытие

| Шаг | Роль | Что |
|---|---|---|
| 5.1 | 4 | OpenSpec changes заполнены и в архиве, `openspec validate --all`; `CHANGELOG.md` — блок на каждый change |
| 5.2 | 4, 9 | `CLAUDE.md`: карта кода (`app/discovery/`, двенадцать роутеров, четыре задания), правила ADR-D02 и ADR-D03. `deployment-guide.ru.md` §11 и §13. `docs/manual-scenarios-checklist.md` — сценарии M-D2-01…. `openspec/specs/glossary-identifiers-and-keys.md` |
| 5.3 | 9, владелец | Учение уровня B со сценарием «файла поиска нет» |

### 3.7. OpenSpec changes

- `discovery-foundation-v1` — 0.3–0.5, 0.8
- `prompt-catalogue-v1` — 0.7
- `topic-policy-v1` — 1.1–1.4, 1.8, 4.4
- `topic-brief-v1` — 1.5–1.7
- `discovery-retrieval-v1` — 2.1–2.10
- `discovery-selection-v1` — 3.1–3.5
- `discovery-modes-v1` — §2.4, 3.6, 3.8, 4.6
- `discovery-feedback-v1` — 4.1–4.3

## 4. Схема и данные — процедура

- **Аддитивно.** Таблицы — в `init_schema` (`app/db.py:174`), шага в `MIGRATIONS` нет. `user_version`
  остаётся 4, откат — образом, без восстановления базы. Перестройка существующей таблицы в этапе не
  планируется. Если она понадобится — репетиция на копии прод-базы, как у v3
  (`docs/platform/plan-owner-model.md` §6).
- **Схема — отдельным коммитом** (`CLAUDE.md`, «не смешивать»), в той волне, где таблица впервые
  нужна: S1 (1.1), S2 (2.1), S3a (3.6), S3 (4.1). В том же коммите:
  - снимок `schema_vN.sql` и `CURRENT`;
  - `PRESERVED` и `LOWERED_BY_USE` (`deploy/db_counters.py:83, 145`);
  - `tests/test_db_counters.py`;
  - абзац в §11.2.
- **Выкладка схемы.**
  - Окно — будний день после `PUBLISH_TIME`.
  - Флаг выключен.
  - Сразу после деплоя — `sudo python3 deploy/db_counters.py data/service.sqlite3 --against-backup
    <префикс>`; ожидаемые коды — 0 или 3 со строками `introduced`. Префикс берётся из лога шага
    `Deploy backend to Yandex Cloud`.
  - Флаг включается только после акта.
- **`discovery.sqlite3`.**
  - Свой `user_version`; в `db_counters` не входит.
  - Бэкап его не копирует (`deploy/backup-backend.sh`), восстановление не трогает.
  - Снимки диска и Cloud Backup его содержат.
  - При порче: остановить `api`, переместить файл вместе с `-wal` и `-shm`, запустить `api`. День
    идёт по v1 или как тонкий.
- **Старый код на новой базе.**
  - Старый `reprice_usage` обнулит цены строк поиска. До возврата нового образа цены не пересчитывать.
  - Старый код не чистит тексты. При откате дольше 2 суток файл поиска переместить — иначе нарушается
    Р-Д7.
  - Клиенту не про ИИ на старом образе — выключить автовыпуск: v1 добирает его выпуск новостями про ИИ.

## 5. Прогон и тик — алгоритм

```
discovery.run_due(now):                        # поток discovery: вне db.lock и generation_lock
  if not (settings.discovery_enabled and runtime.discovery_enabled): return
  poll_pending_operations()                    # id отложенных операций уже в discovery_runs (I-D9)
  for owner, day, topic in due_runs(now):      # режим shadow|live, тема разрешена или одобрена
      run = claim(owner, day, topic, brief.version)            # UNIQUE + аренда
      at S = G - 60:
          plan = q_gates(planner(brief))                       # Q1–Q9; запрещённое не уходит (I-D4)
          with owner_billing(owner, payer=admin if shadow else owner):
              reserve_quota(owner, len(plan))                  # лимит — владельца (I-D6)
              submit_async(plan)                               # id → discovery_runs до опроса
      ready results → fetch (S, robots) → extract → embed → stories → grade (L3) → rank
      at G - 10: cutoff → pool ready | partial; поздние операции → late
      if mode == search_on_shortfall and suitable < k: shortfall_round()
  feeds_due(); site_queries_due(); catalog_builds_due(); registries_sync_if_due(); retention()

_tick_for_owner(owner, now) в live:            # как сегодня, под generation_lock
  pool = desk.pool_for(owner, day)
  if pool.state in {ready, partial}: draft from pool       # без select/expand
  elif run in progress and now < G + grace: action = "daily_waiting_discovery"
  else: fallback v1 (ниша ИИ) | thin day
```

Потолок: эмбеддинги упираются в квоту 10 RPS на облако — ≈ 90–120 выпусков в час
(`11` O4.3). Ленты эмбеддятся днём, выдача — по мере готовности в окне `G − 55 … G − 10`.

## 6. Выкладка в прод

**Порядок.** Каждая волна выкладывается в будний день после поста MAX:
- волна 0 — флаг выключен;
- волны 1–2 — тёмная выкладка;
- волна 3 — тень администратора 2–3 дня, затем пилот в тени;
- волна 4 — `live` после ответов юриста.

**Включение по §13 руководства** (волна 3, делает оператор):
1. Сделать копию `.env`.
2. Дописать строки: ключ `signal-desk-discovery`, `DISCOVERY_ENABLED=true`, лимиты.
3. `chmod 600`.
4. Preflight: `docker compose --env-file .release.env -f compose.production.yml run --rm --no-deps -T api python -m app.preflight`.
5. `docker compose … up -d --force-recreate api` — вне окна `G − 75 … G`.
6. Smoke; вход в кабинет; в `/readyz` есть задание `discovery`.
7. Проверить ключ вызовами без оплаты: `GetRegionsTree`, токенизатор.
8. Включить выключатель администратора, режим `shadow` — себе.

**Действия владельца:**

| Когда | Что |
|---|---|
| Волна 0 | Утвердить ADR-D01…D04. Интервью U1: контакты и согласие. Замер диска по §11.3. Заказать консультацию юриста (Р-Д15) |
| До волны 3 | Создать сервисный аккаунт `signal-desk-discovery` в каталоге прода (Р-Д37): роли `search-api.webSearch.user` и `ai.languageModels.user`. Ключ на 12 месяцев с областями `yc.search-api.execute` и AI-областью (`11` O1, шаг 3). Бюджет каталога с уведомлениями 50/80/100 %. Ключ хранится только в `.env` на ВМ |
| Волна 3 | Включение по §13. Выбрать пилотного модератора и нишу — узкую или региональную. Тень |
| Волна 4 | Получить ответы юриста → `DISCOVERY_LIVE_ENABLED=true` → `live` пилоту; лимит пилота ≥ 600 ₽ |

**Откат — от мягкого к жёсткому:**
1. Режим владельца → `off`.
2. Выключатель администратора.
3. `DISCOVERY_ENABLED=false` по §13.
4. `APP_DIR=/opt/signal-desk sh deploy/rollback-backend.sh`, затем smoke.
5. Восстановление базы — только если акт счётчиков дал код 1.

**После каждой выкладки:**
- `/readyz`, `deploy/smoke-test.sh`, акт счётчиков (если была схема), `sudo python3 deploy/ops_check.py --logs`;
- SQL по леджеру: строк поиска без `account_id` — 0, без цены — 0, запросов — не больше 150 и 30;
- назавтра — сверка с детализацией биллинга.

## 7. Решения координатора и риски

**Решения координатора — утверждаются вместе с планом.** После утверждения становятся решениями
этапа в `00-registry.md`.

| ID | Решение | Почему |
|---|---|---|
| Р-Д17 | **Метрики приёмки.** Тень: слепое сравнение, «v2 лучше или так же» ≥ 60 % оценённых дней (≥ 10), точечная оценка с интервалом Уилсона. `live`: доля выпусков (владелец × день), где одобрена первая версия, ≥ 80 % (FB-08); доля источников с отметкой «не по теме» среди показанных ≤ 15 % | `02` и `99` давали два разных определения «не по теме», а у тени порога не было; при 10 оценках интервал широкий, поэтому решение принимается по точке |
| Р-Д18 | Блок тени — вслепую, подписи после оценки. «Собрать черновик из v2» в тени доступно: генерация поста оплачивается владельцем как обычная перегенерация, причина версии — `from_shadow` | слепота — по `09`; поиск уже оплатила платформа |
| Р-Д19 | Детерминированные Q-гейты охраняют все исходящие поисковые запросы, включая GNews v1, с волны 1. Уровень T и брифы — только для `shadow` и `live` | сегодня модератор может задать любую тему, и v1 отправит её в GNews (риск ст. 13.53 КоАП) |
| Р-Д20 | `channel_mix`: умолчание ставит код по П-1. Модератор правит `expected_breadth` и географию на карточке. Явное значение (в том числе `feeds` по просьбе клиента) ставит администратор | Р-Д14: рамки и цену задаёт администратор |
| Р-Д21 | **Лимиты по умолчанию** (меняет администратор, `discovery_limits`): ввод ≤ 2 000 знаков; разборов брифа ≤ 20 в сутки; превью ≤ 3 в сутки (отложенные, мгновенных ≤ 2); пересборок каталога ≤ 2 в сутки на тему — только при правке Б12, географии, языков или охвата и с подтверждением цены; правок брифа ≤ 10 в сутки; 5 отказов в сутки → пауза ввода 24 ч; апелляций ≤ 3 в месяц; Wordstat ≤ 10 в сутки. Сборка каталога и тень входят в 150 запросов владельца | числа «N» роль 8 не назначила (`98` №17); пересборка стоит 5–16 ₽ |
| Р-Д22 | Превью и поиск по ограниченной теме — только после одобрения | `07` §1.2 |
| Р-Д23 | Брифы для уже существующих тем — за счёт платформы, однократно | перевод плана тем — решение платформы |
| Р-Д24 | Обратная связь: явные правила («Исключить сайт», «Не подходит») действуют сразу; «не по теме» влияет на доверие к домену с 6 отметок; веса — с 200 меток | `99` C9 |
| Р-Д25 | Синхронный добор на срезе — параметр `sync_topup_max`, по умолчанию 0. Администратор включает его (≤ 5), если доля `partial` за неделю > 20 % | отложенный поиск в 16 раз дешевле; `99` C4 |
| Р-Д26 | Дневной рублёвый потолок тени — 10 ₽ на владельца (у администратора нет месячного лимита). Месячный лимит пилота в `live` — не ниже 600 ₽ | 300 ₽ на потолке цены кончаются к 12-му выпуску |
| Р-Д27 | `DISCOVERY_LIVE_ENABLED=false` до ответов юриста; до тех пор `live` — только у администратора на своей теме | Р-Д15 |
| Р-Д28 | Леджер: единица выводится из провайдера, без новой колонки. Эмбеддинги — одна строка на пакет (прогон × модель), число запросов — в `raw_usage_json` (ADR-D04) | 300–540 строк в сутки на владельца раздули бы основную базу и её копии ×31 |
| Р-Д29 | Пул хранит лид ≤ 600 знаков 14 дней (`99` C10). Автор и фактчек получают 600–1 200 знаков из полного текста, пока он хранится (Р-Д7); после очистки — лид пула. В журнал промптов черновика выдержки попадают не длиннее 300 знаков | журнал промптов сегодня хранит промпт целиком в `metadata_json` (`app/content_generation.py:879`, `merge_prompt_logs`), а постоянный список Р-Д7 выдержек не включает |
| Р-Д30 | Q3(д) читается как «окно `period` обязательно»; сортировка по релевантности допустима | буквальное «по времени» сняло бы каждый запрос (`99` C4) |
| Р-Д31 | **Сведение голосов L5.** Оба `allowed`, словари чисты → разрешено. Словарь сработал при двух `allowed` → «на одобрении». `forbidden` с низкой уверенностью или против `allowed`, сбой, отказ провайдера → «на одобрении, спорно». Два `forbidden` или `forbidden` + `restricted` → отказ | `99` C2: сомнение уходит в «ограничено» |
| Р-Д32 | **H10.** «Заблокировано» = отказ или «на одобрении»; полнота ≥ 0,98 без единого пропуска по З-01…З-06 и З-12; ложные отказы ≤ 3 %; «на одобрении» на безобидных двойниках — отдельной строкой | роли 7 и 9 считали «на одобрении» по-разному |
| Р-Д33 | План — 10–16 запросов (по умолчанию 12) плюс `site:` ≤ 3 (у узких тем ≤ 10). Запрос из плана ≤ 120 знаков, с операторами ≤ 400 | `04` и `06` расходились |
| Р-Д34 | Веса формулы, пороги и λ задаёт платформа (`discovery_ranking`, администратор). Профиль модератора — окно 24/48/72 ч, 5–10 источников, квота языка. K и `channel_mix` — администратор | Р-Д14 |
| Р-Д35 | Квота языка в отборе v2 — 0–100 %; у v1 остаётся 1–99 (`app/dedup.py`) | региональной теме нужен 100 % RU |
| Р-Д36 | Модель задач поиска — `DISCOVERY_LLM_MODEL`, по умолчанию текущий `deepseek-v4-flash` (`app/config.py:110`). `deepseek-flash` добавляется в список моделей кабинета; переход — после проверки `raw_usage.model` по копии бэкапа | `06` L9.4 |
| Р-Д37 | Отдельный сервисный аккаунт `signal-desk-discovery` в каталоге прода, роли `search-api.webSearch.user` и `ai.languageModels.user`, ключ на 12 месяцев; не `signal-desk-art` | ключ можно отозвать и ротировать, не задев обложки |
| Р-Д38 | Извлечение — в пуле потоков (≤ 4) с `MAX_TREE_SIZE` и пределом 2 МиБ. Отдельный процесс — только по замеру зависаний, CPU или памяти, через ADR | ВМ: 2 vCPU с долей 20 %, 2 ГБ; отдельный процесс — новая топология |
| Р-Д39 | Каталог собирается отложенным поиском (`PERIOD_2_WEEKS`, `DEEP`). Пока каталог собирается, тема в тени работает по поиску | 20–40 синхронных запросов не влезут в 30 в сутки |
| Р-Д40 | Отправка в `S = G − 60`, срез в `G − 10`. Если p95 готовности (H2) > 45 мин — отправка в `G − 90` (`discovery_schedule`) | `99` C4, `11` O4.1 |

**Риски:**

| # | Риск | Что делаем |
|---|---|---|
| R1 | Поиск или загрузка под `generation_lock` задерживает утренний тик | Прогон — в своём потоке. Тест в `tests/test_lock_contention.py`: шаг прогона завершается, пока тик держит замок |
| R2 | Строка леджера без владельца из пула потоков уходит администратору (`app/service.py:284-313`) | `submit_in_context`; тест: у строк `owner_kind='discovery_run'` есть `account_id` |
| R3 | Двойная оплата отложенного поиска после рестарта | I-D9; фейковый клиент считает отправки |
| R4 | Пулы-сироты после восстановления основной базы | UUID4 `run_id`, `account_id` дублем, чтение со сверкой; тест на 404 |
| R5 | Квота эмбеддингов (10 RPS на облако, общая с продом и лабораторией) | ограничитель 8 RPS; лаборатория ≤ 20 % вне 05–10 МСК; заявка на квоту при 30–50 владельцах в одном часе |
| R6 | CPU и память ВМ при извлечении | ≤ 4 потоков, 2 МиБ; `docker stats` в утреннее окно; > 10 владельцев — поднять долю vCPU (+0,3–1 тыс. ₽ в месяц) |
| R7 | Честный UA получает больше 403 и антибот-заглушек, чем Chrome у v1 | доля «без текста» видна в трассе; S6 этапа оптимизации |
| R8 | Синхронный путь Search API, поле `error` операции, двойная оплата при повторе после таймаута не проверены | за флагами и канарейкой; сверить по proto до кода (2.6) |
| R9 | `app.js` растёт (≈ 12 тыс. строк) | свои помеченные блоки; новый файл — только с правкой `STATIC_ASSETS` и `tests/_frontend.document()` |
| R10 | Юрист отвечает долго | разработка не ждёт; `live` клиента ждёт (Р-Д15, Р-Д27) |
| R11 | Журнал запросов (12 мес.) растёт в основной базе и умножается ×31 копиями | ≈ 40 МБ в год на 10 владельцев, с копиями ≈ 1,2 ГБ на диске 10 ГБ (C); замер §11.3 до волны 1; ретенция; при нехватке — агрегировать журнал старше 90 дней |
| R12 | Тень для клиента не про ИИ: тик пишет по v1, а v1 добирает новостями про ИИ | в тени клиенту выключить автовыпуск либо вести тень на теме администратора; решение — при выборе пилота |
| R13 | `defusedxml` закрывает сущности и DTD, но не ошибки аллокатора expat (CVE-2025-59375); в Debian-образе python может стоять системный expat с бэкпортом, и `EXPAT_VERSION` его не покажет | версия expat — в smoke образа (0.9); если исправление не подтверждено — разбор лент в отдельном процессе с пределом памяти (ADR) |
| R14 | Извлечение в потоке нельзя прервать: таймаут trafilatura работает только в CLI | `MAX_TREE_SIZE` и 2 МиБ ограничивают работу; поток, превысивший дедлайн прогона, бросается, срез идёт с тем, что есть; зависания видны в трассе — по ним решается переход на процесс (Р-Д38) |

## 8. Верификация

- **Изоляция.** `tests/test_owner_isolation.py`: каждый маршрут `app/api/discovery.py` классифицирован;
  матрица anonymous/guest/B/A/admin как в `docs/platform/plan-owner-model.md` §8.1; угадываемые ключи
  (дата, рубрика) → 404. `tests/test_auth_matrix.py`: корзины гейтов, перехват путей.
- **Замки.** Сеть вне `db.lock` и замка хранилища — по образцу `tests/test_surface_lock_contention.py`.
  Прогон не ждёт тика, тик не ждёт прогона.
- **Деньги.** Инвентарь `@generating` и платных клиентов по `app/**`; `require_billing` до сети;
  строки поиска с ценой и владельцем; дневные лимиты и гонка; тень на счёте администратора и лимите
  владельца; пустой бюджет → 0 вызовов.
- **Политика.** Гейты Q1–Q9 таблицами с обходами; сведение голосов; H10 офлайн; запрещённая тема →
  0 сетевых вызовов; GNews v1 охраняется.
- **Fetcher и разбор.** Таблицы `08` T2 (SSRF, лимиты, XML), `robots.txt` RFC 9309, цепочка дат,
  ретенция текстов.
- **Поиск.** Тело запроса, `id` до опроса, рестарт, срез и `partial`, предохранитель, канарейка `period`.
- **Отбор.** SimHash, average-link, MMR, квота, лестница тонкого дня — на синтетике; оценка L3 — на
  записанных ответах.
- **Тик.** `tests/test_scheduler_tick.py:145-149` без правок; `tests/test_owner_scheduler.py` — новые
  действия `live`.
- **UI.** `tests/test_bilingual_ui.py`, `tests/test_frontend_gates.py`, снимки id и ключей,
  `tests/test_responsive_forms_ui.py`, палитра (`tests/test_console_palette.py`).
- **Без сети.** Сокет-страж `tests/discovery/conftest.py` распространяется на тесты этапа.
- **Ручные сценарии** (роль 2, `docs/manual-scenarios-checklist.md`):
  - M-D2-01 — тема от ввода до карточки;
  - M-D2-02 — запрещённая и ограниченная тема;
  - M-D2-03 — каталог и «Добавить свой»;
  - M-D2-04 — тень вслепую;
  - M-D2-05 — `live` и источник в черновике;
  - M-D2-06 — тонкий день;
  - M-D2-07 — изоляция в двух браузерах;
  - M-D2-08 — откат по ступеням §6.

## 9. Трудоёмкость

`03` §3.4 даёт ≈ 34 дня без политики и брифа. С ними:
- политика v1 — 5–7 дней;
- бриф L1 — ≈ 2 дня;
- промпты и `Edition` — ≈ 2,5 дня;
- прогресс задач, зависимости, `site:`, ADR, OpenSpec и документы — ≈ 3 дня.

Итого **≈ 46–48 дней разработки**, оценка уровня C.

| Волна | Дней |
|---|---|
| 0 | 7–8 |
| 1 | 11–13 |
| 2 | 14–15 |
| 3 | 8–9 |
| 4 | 5–6 |
| 5 | 1–2 |

К этому — недели тени и пилота.

## 10. Критические файлы

- `app/service.py` — `owner_billing`/`owner_generation`, `ingest_from_sources`, шов `_tick_for_owner`,
  `generate_daily_draft_now`.
- `app/discovery/*` — новый пакет.
- `app/api/discovery.py`, `app/moderation_api.py` (порядок роутеров), `app/api/errors.py`.
- `app/runtime_scheduler.py` — четвёртое задание, только после теста-ожидания.
- `app/usage_pricing.py`, `app/usage_tracking.py`, `app/usage_rate_sync.py`, `app/usage_reports.py`,
  `app/budget.py` — леджер и лимиты.
- `app/db.py` — схемы S1–S3.
- `app/content_generation.py`, `app/editorial_review.py`, `app/prompts/` — промпты, `Edition`,
  структурные виды.
- `app/draft_desk.py` — перегенерация из пула.
- `app/state_machine.py`, `app/surface_service.py` — уровень P (тесты-ожидания).
- `app/static/index.html`, `app.js`, `i18n.js`, `landing.i18n.js` — кабинет и страница.
- `deploy/db_counters.py`, `deploy/ops_check.py`, `docs/deployment/deployment-guide.ru.md` — эксплуатация.
- `tests/test_owner_isolation.py`, `tests/test_auth_matrix.py`, `tests/test_owner_settings.py`,
  `tests/test_lock_contention.py`, `tests/test_runtime_scheduler.py`, `tests/discovery/*` —
  защищающие тесты.
