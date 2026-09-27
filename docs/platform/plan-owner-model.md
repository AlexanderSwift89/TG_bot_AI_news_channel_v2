# План реализации: многопользовательский AI News Desk («владелец материала = учётная запись»)

Состояние кода: `main` @ `366298c`. Все ссылки `файл:строки` проверены чтением. Язык плана — русский, идентификаторы — как в коде.

## 1. Контекст

**Зачем.** Сервис сегодня — одна редакция на процесс: единственный план тем, единственное `publish_time`, общий стол, общие поверхности, общий леджер. Владелец 2026-09-21 решил превратить его в платформу, где **каждый модератор ведёт собственную линию публикаций** в свои каналы (MAX / Дзен / Telegram), а сайт `ainewsdesk.ru` остаётся витриной администратора. Это отменяет решение № 1 `openspec/specs/product-decisions.md:19-21` («инстанс на клиента») и сужает модель из брифинга `docs/platform/00-team-prompt.md` §2.1: **без workspaces, членства, платформенной БД и сайта на арендатора** — владелец материала = `moderator_accounts.account_id`.

**Решения владельца (2026-09-21), зафиксировать датированными строками:**

| # | Решение |
|---|---|
| 1 | Админ один, вход прежний (`ADMIN_EMAIL`, обязательная 2FA, `_reconcile_admin_email`); админ — надмножество: видит и делает всё, в кабинете — селектор владельца |
| 2 | Модератор (существующая роль, путь регистрация → guest → заявка → админ выдаёт) владеет своими черновиками, дайджестом, планом тем, `publish_time`, квотой RU/EN, **своими провайдерами и пресетами** (ключи — платформенные из `.env`), своими поверхностями (свои токены) |
| 3 | Сайт — витрина админа: на сайт публикуется **только материал админа**; site-actions для чужого материала недоступны |
| 4 | Расходы: модератор видит своё; админ задаёт **месячный лимит в ₽** (по умолчанию без лимита); при исчерпании — отказ **до** платного вызова, код `budget_exhausted` |
| 5 | Дайджест модератора — из **его одобренных постов недели**; дайджест админа — как сегодня (публичные посты) |
| 6 | Пост модератора, отправленный в поверхность, получает **техническую страницу** `GET /news/{slug}` на API-домене; MAX/TG ссылаются на неё «Читать полностью» |
| 7 | Вкладки модератора: Редакция, Недельный дайджест, Контроль выпуска, Расходы, Тематики, **Доступ в личном виде** |
| 8 | Одобренный пост модератора **автоматически** ставится в его поверхности в его `publish_time` — под тумблером «Автовыпуск по расписанию» |
| 9 | Поиск (Discovery v2) — отдельным планом; часовой пояс остаётся общим (ограничение) |

**Что останется прежним:** регистрация, роли, сессии, 2FA, Yandex ID, журнал, прайс-лист и синк цен, `runtime_scheduler.py` (не трогается), `published_posts` (без колонки владельца — инвариант держится отказом).

## 2. Целевая модель

| Сущность | Таблица / ключ | Владелец | Действия |
|---|---|---|---|
| Черновик | `post_drafts` + `owner_account_id` | на чьём столе сгенерирован | владелец — редакционные; **site-actions только admin и только над своим** |
| Публикация на сайт | `published_posts` (без изменений) | всегда admin | `publish/unpublish/hide/restore/schedule/unschedule` → `admin_auth`; чужой материал → 409 `site_not_allowed` |
| Дайджест | `weekly_summaries` + `owner_account_id`, **`digest_id`**, `UNIQUE(owner_account_id, week_key)` | владелец | admin — из публичных постов; модератор — из своих `approved` за неделю; `visibility='public'` только у admin |
| Поверхность | `surface_accounts` + `owner_account_id` | создатель | CRUD/check — `moderator_account_auth` + владелец; чужая → 404 |
| Публикация на поверхность | `surface_publications` (через `surface_id`) | — | инвариант `surface.owner == material.owner` при постановке **и** в `_prepare_dispatch` |
| Настройки редакции | **новая** `account_settings(account_id, key, value, updated_at, updated_by, PK(account_id,key))` | владелец | ключи `publish_time`, `language_quota`, `content_provider`, `image_provider`, `generation_profile`, `topic_plan`, новый `daily_schedule_enabled` |
| Бюджет | `moderator_accounts.monthly_budget_rub_micros` (NULL = без лимита) | admin | модератор видит остаток |
| Леджер | `generation_usage` + `account_id` | владелец материала (не тот, кто нажал) | модератор — своё; admin — всё + `by_actor` |
| Прогресс задач | `JobRegistry` (память) + `owner_account_id` в снимке | владелец | фильтр в `jobs/active` |

`digest_id`: для строк admin = `week_key` (ни одна ссылка во вторичных таблицах — `surface_publications.entity_key`, `post_image_links.owner_id`, `moderation_events.draft_id='digest:…'` — не переписывается); для модераторов `f"{week_key}-{account_id[:8]}"`.

**Глобальное:** `runtime_settings` (`usage_rates_synced_at`, `security_purge_last_run`, новый `budget_fx_usd_rub`), `Settings` из `.env`, `usage_rates`, календарь дня, `generation_lock`, `dispatch_due()`, три `PeriodicJob`.

**Инварианты (каждый — тест):** I-1 изоляция (чужой id → 404, листинги без чужих строк); I-2 витрина (`published_posts` и публичные дайджесты — только admin, самолечение в `_reconcile_persisted_data`); I-3 каналы (нет строки `surface_publications`, связывающей материал одного владельца с поверхностью другого); I-4 каждый платный вызов — после `owner_generation(owner)` (настройки применены, бюджет проверен, `usage_account` установлен) и несёт `account_id`; I-5 при единственном владельце результат `run_scheduler_tick` байт-в-байт прежний (`tests/test_scheduler_tick.py:145-149` сравнивает весь словарь); I-6 ops-токен (`api/auth.py:194-198`, `account_id=None`) = владелец admin; I-7 один `TIMEZONE`.

## 3. Волны и шаги

Роли — из `docs/platform/00-team-prompt.md` §5 (1 Tech Lead, 3 Архитектор, 4 Аналитик, 5 Backend-доступ, 6 Backend-конвейер, 8 LLM, 9 Frontend, 10 SRE, 11 AppSec, 12 SDET, 13 QA). Один шаг = один коммит с `Registry:`; S ≤ 0,5 дня, M ≤ 2 дня. Тесты-вперёд обязательны для `surface_service.py`, `surfaces/*`.

### Волна 0 — предпосылки (без кода)

| Шаг | Роль | Что | Выход |
|---|---|---|---|
| 0.1 | 10 | **Учение по восстановлению уровня A** (`docs/review/findings/stage1.1/11-sre.md` Прил. A, `deploy/restore-backend.sh`) | акт в `deployment-guide.ru.md` §11.1 (сейчас :657-663 «не проводилось»). **Без акта — ни одной миграции** |
| 0.2 | 2, 4 | Решения 1–9 датированными строками в `product-decisions.md` (после п. 5); `service-spec-v1.md:712` — снять «не проектируется заранее»; в `docs/platform/00-team-prompt.md` — раздел «Уточнение владельца 2026-09-21» со ссылкой сюда (модель сужена) | dated lines |
| 0.3 | 1, 3 | Ветка `platform`; `docs/platform/00-registry.md`; ADR-001 «Owner = account (v1), путь к `workspace_id`», ADR-002 «Единый генератор, настройки владельца на входе», ADR-003 «Бюджет: RUB + FX админа только для проверки» | ADR приняты |
| 0.4 | владелец, 10 | Пробный MAX-канал для пилотного модератора (Р-8б реестра Stage 1.1) | без него шаг 4.5 не проверяется вживую |
| 0.5 | 4 | OpenSpec proposals (8 changes, §3.7); `openspec validate --all` | changes «предложен» |

### Волна 1 — швы в `main` (поведение не меняется; `refactor(...)` + строка в `docs/review/refactoring-log-stage1.1.md`)

| Шаг | Роль | Объём | Файлы / функции | Что именно | Тесты |
|---|---|---|---|---|---|
| 1.1 Снимок схемы v2 | 12 | S | новые `tests/snapshots/schema_v2.sql`, `tests/test_schema_snapshot.py` | `SELECT type,name,tbl_name,sql FROM sqlite_schema ORDER BY name` свежей БД = снимок; это фикстура «БД текущей формы» для теста миграции и гейт дрейфа | новый |
| 1.2 `OwnerScope` | 5 | M | новый `app/api/owner_scope.py`; `service.py` (`admin_account_id`, кэш после `_bootstrap_moderator_account` :285-322) | `OwnerScope(account_id, is_admin, viewing, all)`; фабрика `owner_scope_for(gate)` → зависимость **без суффикса `_auth`** (иначе `test_auth_matrix._gates_of` :239-256 сочтёт гейтом), внутри `Depends(gate)`. Пока резолвит только admin (`?owner` ∈ {absent, admin id, `all`}); маршруты `drafts/digests/settings/surfaces/usage` получают `scope` параметром | счётчики `test_auth_matrix.py:328-352` не меняются; новый `tests/test_owner_scope.py` |
| 1.3 `EditorialSettings` → поля + `apply_to` | 6, 8 | M | `app/editorial_settings.py` (`load` :84-95; push в генератор :251-256, :327-350, :518-528; **`provider_settings()` :258-266 читает генератор, а не владельца** — это надо исправить); новый `app/owner_settings.py` (`SettingsStore`: `read/write/delete/row`; реализация над `runtime_settings`); `service.py:202-203, 359-426` | `load()` читает в поля; `apply_to(generator)` толкает overrides/profile/catalogue; карточки провайдеров/профиля считаются из **своих** полей (чистая `resolve_provider(selection, settings)` вынесена из `content_generation.py:2516-2524`). Реестр `OwnerEditorialSettings.for_owner(id)` — пока один элемент (admin); фасад `service.editorial_for(owner_id)` | `test_generation_profile.py`, `test_language_quota.py`, `test_publish_time_setting.py`, `test_provider_selection.py`, `test_topic_plan.py` — без правок |
| 1.4 `site_allowed` | 5 | S | `state_machine.py:106-135, 148-149`; `serializers.py:198-200, 432-437` | `allowed_publication_actions(..., site_allowed=True)`: при `False` вычесть `{publish, unpublish, hide, restore, schedule, unschedule}`; сериализаторы передают `True` | `test_state_machine.py` |
| 1.5 `SurfacePayload.link_label` | 6 | S | `surfaces/base.py:212-237`; `surfaces/messenger.py:147-150` | поле `link_label=""`; непустое — вместо «Читать на {site_host}». **Тесты-вперёд**: пустая метка → рендер как сегодня | `test_messenger_render.py`, `test_max_render.py`, `test_telegram_render.py` |
| 1.6 Тик: `_tick_for_owner` | 6 | M | `service.py:785-926` → общие шаги (:801-822) + `_tick_for_owner(owner, now_local, allow_generation)` (:824-926); `last_pipeline_error` → `dict` + property-шим (:187, :1359-1361; `serializers.py:274`) | цикл по `[admin]`, результат — словарь админа без новых ключей | `test_scheduler_tick.py`, `test_manual_saturday_post.py`, `test_scheduled_publication.py`, `test_manual_draft_generation.py` — без правок |
| 1.7 `usage_account` | 6 | S | `usage_tracking.py:84-137` (`_account`, `usage_account()`, `current_account()`, `stamp_scope`); `UsageRecord.account_id` | пока не сохраняется в БД | `test_usage_ledger.py` + случай |
| 1.8 `digest_id` как алиас | 6 | S | `digest_desk.py` (`_digest_row` :321 → `digest_id` = `week_key`); `material.py:64-71` | внутренние вызовы через `row["digest_id"]` | тесты дайджеста |

**Шлюз G-1:** `pytest -q` зелёный, `main` задеплоен, прод не изменил поведения.

### Волна 2 — схема (ветка `platform`; **только после акта 0.1**)

| Шаг | Роль | Объём | Что | Тесты |
|---|---|---|---|---|
| 2.1 Миграция v3 | 5, 12 | M | `migrations.py:124-135` + `Migration(3, "owner dimension", …)`; `db.py` DDL свежих БД (:123-138, :220-231, :316-331, :416-442), `_ensure_column` (:480-498): `post_drafts.owner_account_id`, `surface_accounts.owner_account_id`, `generation_usage.account_id`, `moderator_accounts.monthly_budget_rub_micros`; `_ACCOUNT_UPDATABLE_COLUMNS` (:676-691); индексы `idx_post_drafts_owner_date(owner_account_id, scheduled_post_date, created_at)`, `idx_generation_usage_account(account_id, local_day)`, `idx_surface_accounts_owner(owner_account_id, kind, title)`; `account_settings`. **Только схема + backfill, ни один читатель/писатель не меняется** | `tests/test_migration_v3.py` (§4); `test_cover_binding.py:205-261`, `test_publication_archive.py:41-75` — зелёные |
| 2.2 Писатели ставят владельца | 5, 6 | M | `draft_store.py:34-61` (`save`), `models.py` (`Draft.owner_account_id`), `digest_desk.py:257-295` (INSERT с `owner_account_id`, `digest_id`, `ON CONFLICT(owner_account_id, week_key)`), `surface_service.py:530-619` (`save_account(owner_account_id=…)` — **тесты-вперёд** на прежнюю форму `serialize_account`), `db.py:1736-1765` (`insert_usage`), новый `AINewsService._adopt_ownerless_material()` после бутстрапа: `UPDATE … SET owner_account_id=? WHERE owner_account_id IS NULL` для четырёх таблиц, идемпотентно, под `db.lock` | `test_api_shapes.py` без новых ключей; тест adopt |
| 2.3 Настройки владельца в `account_settings` | 6 | S | `owner_settings.py` (реализация над `account_settings`); `service.py:202` | admin читает `account_settings` (скопировано миграцией) с fallback на `.env`; копии в `runtime_settings` **не удаляются** (откатопригодность; снести миграцией v4 после стабилизации) | «после v3 admin видит прежние значения» |

`surface_accounts UNIQUE(kind,title)` **не перестраивается** в v3: глобальная уникальность заголовка остаётся, `IntegrityError` → 409 `surface_title_taken` (ограничение; перестройка отдельной миграцией при необходимости).

**Шлюз G-2:** миграция прогнана на копии прод-БД на стенде с актом счётчиков (§6); тесты зелёные.

### Волна 3 — владение и изоляция (ветка `platform`)

| Шаг | Роль | Объём | Файлы / функции | Что именно | API / тесты |
|---|---|---|---|---|---|
| 3.1 Читатели по владельцу | 5 | M | `draft_store.py:115-147` (`existing_daily(post_date, owner)`, `approved_daily`), `api/drafts.py:66-72` (`DESK_COLUMNS` += `d.owner_account_id`), `:103-222` (фильтр `d.owner_account_id = ?` / `IN` для `all`), `:225-301` (events/prompts/images/jobs — 404 на чужое), `api/digests.py:27-53, 315-330`, `serializers.py:190-262` (+ `owner {account_id, login, display_name}`, `site_allowed`), `:403-481` (`serialize_moderation_digest(week_key, owner)` + `digest_id`), `job_progress.py` (снимок несёт `owner_account_id`) | `OwnerScope` резолвит модератора: `viewing = own`, `?owner` ≠ own → 404; admin: absent → own, `all` → всё в листингах, id → как владелец | **`tests/test_owner_isolation.py`** (§8.1); `test_api_shapes.py` `DRAFT`/`DIGEST` += `owner`, `site_allowed`, `digest_id`; `test_desk_date_grouping.py` |
| 3.2 Витрина только у admin | 5 | M | `api/drafts.py:626-779` (гейты `publish/unpublish/hide/restore/schedule/unschedule` → `admin_auth`), `api/digests.py:103-127` (`publish/unpublish/hide/restore` → `admin_auth`), `site_publisher.py:103-170, 224-246` и `digest_desk.py:384-487` (отказ для не-admin владельца), `api/errors.py:29-72` (+ `site_not_allowed` 409), `service.py:450-539` (самолечение I-2) | 409 `site_not_allowed`; кнопки следуют `allowed_actions` (`app.js:1372-1431`) | **счётчики `test_auth_matrix.py:328-352` в том же коммите:** `{moderator_auth}` 50→46, `{account_auth,moderator_account_auth}` 26→20, `{account_auth,admin_auth}` 16→26; `test_moderation_api_auth.py`, `test_publication_archive.py:221`, `test_api_error_codes.py` (+ `error.site_not_allowed` RU/EN в `i18n.js`) |
| 3.3 Настройки владельца → генератор | 6, 8 | M | `owner_settings.py` (реестр, ленивая загрузка, `invalidate`); `service.py` — контекст `owner_generation(owner_id)`: (1) `editorial_for(owner).apply_to(self.generator)`, (2) `ensure_budget(owner)` (4.2), (3) `usage_account(owner)`; декоратор `generating_for(owner_from=…)` = `generating` + контекст. Точки входа: `service.py` `ingest_from_sources:558`, `ingest_and_prepare:593` (+ `owner_account_id`; `ru_ratio` :651,661,716 и тема :612 — от `editorial_for(owner)`), `generate_daily_draft_now:928`, `_create_daily_draft:1329`; `draft_desk.py` :114, :371, :591, :662, :752, :772 (владелец из строки черновика; `_regenerate_from_sources:940`); `digest_desk.py` :87, :489, :526, :550, :742, :775, :1034; `covers.py:200` (`default_topic(owner, date)`); `surface_service.py` `adapt:957`, `review:1140`, `_run_adaptation:1104` (**тесты-вперёд**); `resolve_topic_for_date(date, owner)` :1401; `_daily_moderation_deadline_floor(post_date, owner)` :1320; `api/settings.py:159-352` — через `scope.viewing` | `?owner=all` на POST настроек → 422 `owner_required`; новый `POST /api/moderation/schedule/automation {enabled}` (`moderator_account_auth`), поле `daily_schedule_enabled` в `publication_schedule()`; `{moderator_account_auth}` 20→21 | инвентарный тест «каждый `@generating` в `app/` — либо `generating_for`, либо в allow-list (`run_scheduler_tick`)»; тест происхождения: A (`gigachat`, пресет P) и admin (`deepseek`) генерируют подряд на `local` — `metadata.content_provider/generation_preset_id` каждого = его владельца; карточка провайдеров A не меняется после генерации admin |
| 3.4 Дайджест модератора | 6 | M | `digest_desk.py:213-255` (`_digest_inputs_locked(owner, week_key, dates)`: admin — как сегодня; модератор — `post_drafts WHERE owner_account_id=? AND scheduled_post_date IN (…) AND state='approved'`, новейшая строка на день), `:257-295` (`digest_id`, `request_auto_adaptation(ENTITY_DIGEST, digest_id, …)`), `material.py:64-71` (`load_material('digest', key)` → `WHERE digest_id = ?`), ключи `IMAGE_OWNER_DIGEST`/`moderation_events` → `digest_id`; `api/digests.py` — действия через `(scope.viewing, week_key)` | `regenerate` без одобренных → `digest_no_posts`; авто-пересборка при одобрении/возврате поста **не делается** в v1 (платно и неожиданно) — воскресная сборка + ручная перегенерация | `test_scheduler_tick.py:157-187` без правок; новые: два владельца, одна `week_key`, разные `digest_id` и входы |

### Волна 4 — планировщик, бюджет, поверхности, страница (ветка `platform`)

| Шаг | Роль | Объём | Файлы / функции | Что именно | Тесты |
|---|---|---|---|---|---|
| 4.1 Тик по владельцам | 6 | M | `service.py` `run_scheduler_tick`, `_scheduled_owners()`, `_tick_for_owner`, `last_pipeline_errors`; `serializers.py:264-372` (`load_pipeline_status(run_id, owner)`: новейшая строка **владельца**; стадия `publish` для модератора — из `surfaces.describe_all`) | алгоритм §5; `runtime_scheduler.py` не трогается | `test_scheduler_tick.py` без правок (I-5); новый `tests/test_owner_scheduler.py` (§8.2) |
| 4.2 Бюджет | 6 | M | новый `app/budget.py` (`month_spend(db, account_id, month) → {currency: micros}`, `to_rub(spend, fx)`, `BudgetState(limit, spent, remaining, unconverted, unpriced_calls, fx)`, `ensure_budget(owner)`), `api/errors.py` (+ `budget_exhausted` 409, `budget_fx_required` 422), `db.py` (`usage_totals/usage_breakdown/usage_by_actor/series` + `account_id`), `usage_reports.py` (`account_id` сквозь `overview/summary/series`), `api/usage.py:73-76` (`_usage_actor_filter` → фильтр по **`account_id`** для модератора — иначе строки `actor='scheduler'` за его материал не видны; admin: `?owner=` и/или `?actor=`); новые `GET /api/moderation/budget` → `{month, limit_rub, spent_rub, remaining_rub, unconverted, unpriced_calls, fx:{usd_rub, updated_at}}`, `PUT /api/admin/accounts/{account_id}/budget {monthly_budget_rub: str|null}`, `PUT /api/admin/budget/fx {usd_rub}` (`runtime_settings.budget_fx_usd_rub`); `api/accounts.py:1182-1188` (`serialize_account(include_admin_fields)` += `monthly_budget_rub`) | проверка в `owner_generation` **до** любого сетевого вызова; тик: `owners[X].action="budget_exhausted"`; конечный лимит при доступном USD-провайдере без FX → 422 `budget_fx_required`; перерасход ≤ стоимости одного прогона — задокументированное ограничение | `{moderator_account_auth}` 21→22, `{admin}` 26→28; `test_usage_ledger.py:732-826`; новые §8.3 |
| 4.3 Поверхности — тесты-вперёд | 12, 6 | S | `tests/test_owner_surfaces.py` — пакет `xfail(strict=True)` T-S1…T-S7 (§8.6) | **до** любой правки `surface_service.py`/`surfaces/*` | — |
| 4.4 Поверхности владельца — код | 6 | M | `surface_service.py`: `list_accounts(owner)` :492, `save_account(owner_account_id)` :530 (владелец неизменяем при PATCH), `delete_account/check_account` — владелец, `_version_holder` :769-784 (`AND owner_account_id = ?`), `adaptation_targets(owner)` :998, `request_auto_adaptation` :1018 (→ `AdaptationJob.owner_account_id`), `describe_all` :1315, `schedule/schedule_many/publish_now` :1328-1393, :1628 (`surface.owner == material.owner`, иначе `ValueError` → 404), `_prepare_dispatch` :1494 (инвариант → `SurfaceError`, не retryable); `api/surfaces.py:135-197` гейты → `moderator_account_auth` + владелец; `:304-362` явные `surface_ids` проверяются; `dispatch_due` :1595 — **без изменений** | `{admin}` 28→24, `{moderator_account_auth}` 22→26; `test_surface_api.py:68-103` («токен → 403» сохраняется), `test_surface_publications.py`, `test_surface_gate.py`, `test_surface_dispatch.py`, `test_surface_lock_contention.py` |
| 4.5 Автовыдача модератора в его каналы | 6 | S | `service.py::_tick_for_owner`: модератор, `now ≥ publish_time`, черновик `approved`, `daily_schedule_enabled` и `scheduler_auto_publish_approved` → `surfaces.schedule_many(поверхности владельца с записью absent/idle, ENTITY_POST, draft_id)` → `action="daily_surfaces_scheduled"`; `retracted/published/scheduled` не трогаются | T-S5 из 4.3 |
| 4.6 Техстраница и «Читать полностью» | 6 | M | `surface_service.py:363-386` (`publication_by_slug`: 1) `published_posts … visibility='public'`; 2) fallback: `post_drafts d WHERE owner_account_id != :admin AND draft_id LIKE ? AND state IN ('approved','published') AND EXISTS(SELECT 1 FROM surface_publications sp WHERE sp.entity_kind='post' AND sp.entity_key=d.draft_id AND sp.state IN ('claimed','published'))`), `build_payload` :814-889 (для `MESSENGER_KINDS` и владельца ≠ admin: `public_url = public_post_url(...)`, `link_label = "Читать полностью"`), `api/feeds.py:154-203` (страница из строки черновика: `post_date = scheduled_post_date`; `X-Robots-Tag: noindex`, если нет публикации в Дзен), новый `GET /digest/{key}` (сегодня `public_digest_url` :330-334 ведёт на несуществующий маршрут) | `test_dzen_feed.py`; рендер-тесты (1.5) — новые ожидания: материал A → `/news/{slug}` + «Читать полностью»; admin — как сегодня; страница 404 до отправки и после `retract`/`reopen` |

### Волна 5 — кабинет (ветка `platform`; `docs/design/material-guide.ru.md`; после — `python scripts/build_frontend.py --api-base-url https://api.example.test`)

| Шаг | Роль | Объём | Файлы | Что именно | Тесты |
|---|---|---|---|---|---|
| 5.1 Селектор владельца | 9 | M | `index.html:80-84` (`<select id="ownerSelect" class="auth-input admin-only hidden">`: «Моя редакция», «Все», модераторы из `GET /api/admin/accounts` роли `moderator`, статус `active`), `app.js:542-576` (`apiFetch`: для admin при `ownerScope !== 'own'` добавлять `owner=` к `/api/moderation/*`, `/api/surfaces*`, `/api/pipeline/*`; не к `/api/auth|security|admin|public`), `:1515-1534` (`refreshAuthUi`), `localStorage.ownerScope`, при смене — перезагрузка активной вкладки; при «Все» формы настроек/генерации задизейблены с ⓘ; чип владельца на карточках очереди | ключи `owner.*` RU/EN в `i18n.js`; все правки `app.js` — в одном блоке `// --- owner scope ---` (F10 не смешивать) | `test_material_console_gates.py`, `test_frontend_gates.py`, новые UI-тесты через `tests/_frontend.document()` |
| 5.2 Site-кнопки и поверхности модератора | 9 | S | `index.html:726, 734` — снять `admin-only` с `opsSurfacesPanel`/`surfaceAdminBox`; `createSurfacePanel` (`app.js:1865+`) без правок; дайджест → `entity_key = item.digest_id` | кнопки `publishBtn/unpublishBtn/hideBtn/restoreBtn/scheduleBtn/unscheduleBtn` гаснут сами по `allowed_actions` | `test_surface_ui.py`, `test_weekly_digest_ui.py`, `test_desk_publication_reliability_ui.py` |
| 5.3 Расходы: бюджет | 9 | M | `index.html:778+` — карточка `#usageBudgetCard` (остаток, потрачено за месяц, предупреждение `unconverted`/FX старше 30 дней); admin-блок `.admin-only`: бюджет выбранного владельца, поле FX; `app.js` — рендер | `error.budget_exhausted`, `error.budget_fx_required` в словаре | `test_api_error_codes.py:58`, новые UI-тесты |
| 5.4 Контроль выпуска | 9 | S | `index.html:662-776` — тумблер «Автовыпуск по расписанию» (`POST /api/moderation/schedule/automation`) в `opsPublishTimePanel`; стадии — от `load_pipeline_status(owner)`; строка «владелец: …» при просмотре admin | ключи `publishTime.automation*` | `test_job_progress_ui.py`, новые |
| 5.5 Доступ | 9 | S | уже гейтится `.admin-only` (`index.html:969, 983, 1021, 1197`); проверить, что персональная форма и журнал модератора не зависят от `ownerScope` | — | `test_security_ui.py` |

### Волна 6 — документация, слияние, выкладка

| Шаг | Роль | Что |
|---|---|---|
| 6.1 | 4 | OpenSpec: 8 changes заполнены (`design.md` → ссылки на ADR-001…003, `tasks.md` `[x]`), `openspec validate --all`; `CHANGELOG.md` «Не выпущено» — блок на change |
| 6.2 | 4, 10 | `deployment-guide.ru.md` — §«Миграция v3» (runbook §6), §11.1 акт, ограничения (часовой пояс, потолок тика, одна поверхность с заголовком, перерасход ≤ одного прогона); `07-surfaces.ru.md`/`08-max-surface-manual.ru.md` — поверхности модератора; `05-acceptance-ui.ru.md`, `manual-scenarios-checklist.md` — сценарии M-P01…; `CLAUDE.md` карта кода (+ `owner_scope.py`, `owner_settings.py`, `budget.py`); `glossary-identifiers-and-keys.md` (+ `owner_account_id`, `digest_id`, `account_settings`, `budget_fx_usd_rub`) |
| 6.3 | 1, 10, 13 | Слияние `platform` → `main` по шлюзу G-3 (§6) → автодеплой; пилот модератора ≥ 5 рабочих дней |

### 3.7 Имена OpenSpec-changes

`owner-schema-v3` (2.1) · `owner-scoped-desk-v1` (3.1–3.2) · `owner-editorial-settings-v1` (1.3, 2.3, 3.3) · `owner-digest-v1` (3.4) · `owner-scheduler-v1` (1.6, 4.1, 4.5) · `owner-budget-v1` (4.2) · `owner-surfaces-v1` (1.5, 4.3–4.6) · `owner-console-v1` (волна 5).

## 4. Миграция v3 — процедура и тесты

`_owner_dimension_v3(conn)` выполняется из `apply_pending` (`migrations.py:142-161`, коммит после каждого шага → открытой транзакции нет) под `db.lock` (`db.py:625-626`), **после** `_ensure_column` (аддитивные колонки уже есть).

```
BEGIN IMMEDIATE                                   -- try/except → ROLLBACK; raise. Без executescript (он коммитит)
admin := SELECT account_id FROM moderator_accounts WHERE role='admin' ORDER BY created_at, account_id LIMIT 1
         -- NULL в легаси-фикстурах → backfill пропускается, `_adopt_ownerless_material` доделает на старте
CREATE TABLE IF NOT EXISTS account_settings(...PRIMARY KEY(account_id, key))
INSERT OR IGNORE INTO account_settings SELECT :admin, key, value, updated_at, updated_by FROM runtime_settings
  WHERE key IN (6 редакционных ключей) AND :admin IS NOT NULL
UPDATE post_drafts / surface_accounts SET owner_account_id=:admin WHERE owner_account_id IS NULL
UPDATE generation_usage SET account_id=:admin WHERE account_id IS NULL
-- перестройка weekly_summaries (sqlite.org/lang_altertable.html §7) — только если PRAGMA index_list
-- показывает одноколоночный autoindex по week_key (свежая БД уже в новой форме → пропуск):
DROP TABLE IF EXISTS weekly_summaries__v3
CREATE TABLE weekly_summaries__v3(id INTEGER PRIMARY KEY AUTOINCREMENT, week_key TEXT NOT NULL, state ..., body_ru ..., body_en, image_url,
  source_links_json ..., created_at ..., visibility ..., metadata_json ..., owner_account_id TEXT, digest_id TEXT NOT NULL,
  UNIQUE(owner_account_id, week_key))
INSERT INTO weekly_summaries__v3(<явный список колонок>) SELECT <те же>, :admin, week_key FROM weekly_summaries
DROP TABLE weekly_summaries; ALTER TABLE weekly_summaries__v3 RENAME TO weekly_summaries
CREATE UNIQUE INDEX IF NOT EXISTS uq_weekly_summaries_digest_id ON weekly_summaries(digest_id)
CREATE INDEX ... (индексы владельца)
COMMIT
```

Копирование `id` сохраняет `sqlite_sequence`; явный список колонок — потому что в легаси-БД часть колонок добавлена `_ensure_column`. **Откат v3 = восстановление из бэкапа:** старый код на новой схеме стартует, но `INSERT … ON CONFLICT(week_key)` (`digest_desk.py:274`) падает — воскресный дайджест и `refresh_for_date` перестанут писаться. Точка невозврата для отката кодом.

**`tests/test_migration_v3.py`:** (а) БД из `schema_v2.sql` + строки во всех 22 таблицах (2 дайджеста, 2 поверхности, 30 строк леджера, admin + модератор) → `Database(path).init_schema()` → `user_version == 3`, `integrity_check == 'ok'`, прежние колонки равны (сравнение `ORDER BY rowid` до/после), все `owner_account_id`/`account_id` = admin, `digest_id == week_key`, `account_settings` = 6 строк, индексы по `PRAGMA index_list`; (б) второй дайджест той же `week_key` с другим владельцем проходит, с тем же — `IntegrityError`; (в) свежая БД: `init_schema()` дважды — идемпотентно; (г) легаси-БД без admin-строки — миграция проходит с NULL, `AINewsService(...)` усыновляет; (д) `schema_v3.sql` и гейт дрейфа.

## 5. Алгоритм тика (после 4.1, 4.2, 4.5)

```
run_scheduler_tick(now):                 # @generating, @usage_scoped(actor="scheduler")
  общие шаги: _apply_moderation_sla; _run_moderation_reminders; purge_if_due; publish_due_scheduled (сайт, admin)
  owners = [admin] + [m: role=='moderator', status=='active', account_settings[m].daily_schedule_enabled=='true']
  generation_spent = False; per_owner = {}
  for owner in owners:
      try:
          with owner_generation(owner, budget=(owner != admin)):
              outcome = _tick_for_owner(owner, now_local, allow_generation=not generation_spent)
      except BudgetExhausted as exc:
          outcome = {"action": "budget_exhausted"}; last_pipeline_errors[owner] = str(exc)
      generation_spent |= outcome.pop("generated", False)
      per_owner[owner] = outcome
  result = {"date": ..., **per_owner[admin]}        # контракт test_scheduler_tick — байт-в-байт
  if len(owners) > 1: result["owners"] = per_owner  # только при участии модераторов
  return result

_tick_for_owner(owner, now_local, allow_generation):
  publish_time/generation_time из editorial_for(owner); decision = day_decision(today)
  Сб: admin — как сегодня (:830-846); модератор — "skip_day" (ручной субботний пост → его каналы по 4.5)
  будни: окно закрыто → "waiting_draft_window"
         draft = existing_daily(date, owner) or (allow_generation ? _create_daily_draft(date, owner) : DEFER)
         DEFER → {"action": "daily_generation_deferred"}     # следующий проход через 30 с
         до publish_time → "daily_draft_prepared"
         admin: :866-897 без изменений (publish_if_approved → сайт)
         модератор: approved + авто → schedule_many(его поверхности) → "daily_surfaces_scheduled"; иначе f"daily_{state}"
  Вс: до publish_time → "waiting_publish_time"; дайджест владельца по (owner, week_key); нет → allow_generation ? build : DEFER
```

Потолок: одна генерация за проход → K владельцев с одним `publish_time` получают черновики за ≈ K × (t_gen + 30 с); при t_gen ≈ 4 мин и 10 владельцах последний готов через ≈ 45 мин после открытия окна (`DRAFT_LEAD_TIME_HOURS=3` покрывает). Записать как ограничение; дальше — очередь заданий (`00-team-prompt.md` §4.4).

## 6. Выкладка в прод

**Шлюз G-3 (всё обязательно):** акт учения §11.1; миграция v3 прогнана **дважды** на копии прод-БД на стенде с совпадением счётчиков; `test_owner_isolation.py` — 100 % owner-scoped маршрутов; `pytest -q` зелёный на 3.11 и 3.13; фронтенд собран; пробный MAX-канал пилотного модератора существует; регресс витрины (§8.7) записан.

**Ветки:** `platform` — интеграционная; в `main` напрямую — только волна 1. Слияние одним merge-коммитом в тихий час: **после** дневного `publish_time` в будний день, не в Сб/Вс (Sunday-ветка тика пишет дайджест).

| # | Шаг | Проверка |
|---|---|---|
| 1 | Счётчики «до» на живой БД (`mode=ro`): `post_drafts`, `published_posts` (+ `visibility='public'`), `weekly_summaries`, `surface_accounts`, `surface_publications`, `surface_content`, `post_images`, `post_image_links`, `moderator_accounts`, live `moderator_sessions`, `generation_usage`, `runtime_settings`; `user_version` (=2), `integrity_check`; curl-снимки `/api/public/weeks/current`, `/api/public/posts/latest`, `/feeds/dzen.xml`, `/news/{slug}`, `GET /api/moderation/dates` | акт |
| 2 | Слияние → CI → `deploy.yml` → `deploy-backend.sh` pre-deploy backup (`:111-113`) → `init_schema` → `apply_pending` v3 → `_adopt_ownerless_material` | лог: `applied: owner dimension` |
| 3 | Счётчики «после»: прежние равны; `owner_account_id IS NULL` = 0 в трёх таблицах, `account_id IS NULL` = 0; `account_settings` = число редакционных ключей из `runtime_settings`; `digest_id == week_key`; `user_version` = 3; `integrity_check` ok | акт |
| 4 | `/readyz`, `deploy/smoke-test.sh`; вход admin; снимки шага 1 — байт-в-байт | акт |
| 5 | Следующий тик: `/ops/scheduler/tick` — прежняя форма без `owners` | лог |
| 6 | Пилот: модератору `daily_schedule_enabled`, поверхность — **пробный** MAX-канал, бюджет 300 ₽; ≥ 5 рабочих дней без вмешательства | акт пилота |

**Откат:** автооткат образа (`rollback-backend.sh`) **недостаточен** после v3 → `rollback-backend.sh` + `restore-backend.sh <pre-deploy backup> --yes`; данные между деплоем и откатом теряются — поэтому тихий час и счётчики. Копии редакционных ключей в `runtime_settings` сохранены, восстановленная БД со старым кодом ведёт себя как до деплоя.

## 7. Риски и принятые решения

| # | Риск / вопрос | Решение |
|---|---|---|
| R1 | v3 — точка невозврата для отката кодом | тихий час, акт счётчиков, репетиция на стенде дважды |
| R2 | «ровно один admin» (`find_admin_account` :260-266 берёт первого; `reset_account_from_env` :332-367 может дать роль admin другому логину) | стартовая проверка: >1 admin → `logger.error`, владелец по умолчанию — старейший; тест |
| R3 | утечка состояния генератора между владельцами (`last_*`, overrides) | `generating_for` + инвентарный тест + тест происхождения (3.3); карточки настроек — из состояния владельца |
| R4 | потолок тика K × минут | одна генерация за проход; ограничение в docs; очередь заданий — следующий этап |
| R5 | бюджет: перерасход ≤ одного прогона; FX устаревает | проверка на входе; `fx.updated_at` в ответе, предупреждение > 30 дней; неконвертируемые валюты — отдельным полем |
| R6 | материал модератора попадает в **продовый** MAX-канал админа (необратимо) | I-3 в двух местах (постановка и `_prepare_dispatch`), T-S1 до правок, репетиция на `LocalPublisher`, пилот на пробном канале |
| R7 | глобальная уникальность заголовка поверхности | 409 `surface_title_taken`; перестройка — отдельной миграцией при необходимости |
| R8 | `app.js` 9,5 тыс. строк, ещё +600 | один помеченный блок `// --- owner scope ---`; F10 не смешивать |
| R9 | автоадаптация после генерации тратит бюджет модератора (`request_auto_adaptation` :1369) | это его расход; при `budget_exhausted` адаптация пропускается с сообщением в `adapt_error` |
| R10 | легаси-БД без admin → NULL-владельцы; `UNIQUE(owner_account_id, week_key)` при NULL не срабатывает | `_adopt_ownerless_material` на каждом старте; писатели никогда не пишут NULL (assert) |
| D1 | скоуп листингов admin по умолчанию | своё (как сегодня, снимки тестов); селектор помнит выбор |
| D2 | где admin задаёт бюджет | «Расходы» с выбранным владельцем; FX там же |
| D3 | статус `budget_exhausted` | 409 — словарь статусов не расширяется, фронтенд ветвится по `code` |
| D4 | техстраница для одобренного, но не опубликованного на сайт материала **admin** | нет (семантика витрины) |
| D5 | копии ключей admin в `runtime_settings` после v3 | хранить до миграции v4 |

## 8. Верификация

### 8.1 Матрица изоляции (`tests/test_owner_isolation.py`)

Фикстура: admin, модераторы A и B (`insert_account`, как в `test_auth_matrix.py:76-87`); у A — черновик, дайджест, поверхность (`LocalPublisher` по образцу `test_api_shapes.py:56-60`), строки леджера, настройки. Обход `_all_routes(app)` (`test_auth_matrix.py:259-276`) с классификацией каждого маршрута в {public, account, global, owner-scoped}; **неклассифицированный маршрут — падение теста**.

| Принципал → объект A | черновик A | дайджест A | поверхность A | публикация A на поверхность | расходы/бюджет | настройки | задания A |
|---|---|---|---|---|---|---|---|
| anonymous | 401 | 401 | 401 | 401 | 401 | 401 | 401 |
| guest | 403 | 403 | 403 | 403 | 403 | 403 | 403 |
| B | **404** | **404** | **404** | **404**; `surface_ids=[A]` для материала B → 404 | своё | свои | **404** |
| A | 200; site-actions → 403 | 200; `publish` → 403 | 200 | 200 | своё, остаток | свои | 200 |
| admin (own) | листинги без A | — | без A | — | своё + `by_actor` | свои | — |
| admin `?owner=A` | 200; `publish` → 409 `site_not_allowed` | 200; 409 | 200 | 200 | A + бюджет | A | 200 |
| admin `?owner=all` | листинги с чипом владельца | листинги; действия и изображения дайджеста — 422 `owner_required` | список каналов (`GET`/`POST /api/surfaces`) — 422 `owner_required`; состояние каналов материала — все | — | расходы — всё; бюджет — 422 `owner_required` | 422 `owner_required` на `GET` и `POST` | все |
| токен | как admin own | | | | 403 (как сегодня) | own | |

### 8.2 Планировщик (`tests/test_owner_scheduler.py`, `now=` как в `test_scheduler_tick.py`)

(а) один владелец → словарь равен сегодняшнему, без `owners`; (б) admin 09:00 и A 12:00: 06:30 — admin `daily_draft_prepared`, `owners[A].action == "waiting_draft_window"`; 09:30 — A `daily_generation_deferred`, следующий проход — `daily_awaiting_moderation`, черновик A с `owner_account_id=A` и метаданными провайдера/пресета A; (в) A одобряет, 12:00 → `daily_surfaces_scheduled`, `dispatch_due` доставляет **только** в поверхность A; (г) без `daily_schedule_enabled` — A отсутствует в `owners`; (д) A `disabled` → пропущен; (е) воскресенье: два дайджеста одной `week_key`, `post_count` A = число его одобренных; (ж) `budget_exhausted` → `owners[A]`, генератор не вызывался.

### 8.3 Бюджет

Лимит 1 ₽ при расходе 0 → генерация проходит; лимит 1 ₽ при расходе 2 ₽ → `POST /api/moderation/generate` 409 `budget_exhausted`, ни одной строки леджера, `ContentGenerator` не вызван (monkeypatch → `AssertionError`); USD-строки конвертируются по `budget_fx_usd_rub`; без FX при доступном DeepSeek `PUT budget` → 422; месяц — по `local_day` (как `test_usage_ledger.py:383`); `GET /api/moderation/budget`: A — остаток, admin `?owner=A` — то же, B — своё.

### 8.4 Дайджест по владельцам

`test_scheduler_tick.py:157-187` без правок; A: 3 одобренных + 1 отклонённый + 1 `awaiting` → дайджест из 3; `regenerate` без одобренных → 409 `digest_no_posts`; `publish` дайджеста A → 403/409; `visibility` A никогда не `public`; `/api/public/digest/{week_key}` — только admin.

### 8.5 Техстраница

Одобренный пост A без публикации → `/news/{slug}` 404; после `publish_now` на MAX A (`LocalPublisher`) → 200, `<link rel="canonical">` = `public_post_url`; после `retract`/`reopen` → 404; публичный пост admin → 200 как сегодня; одобренный неопубликованный пост admin → 404. Рендер MAX/Telegram для A: ссылка `/news/{slug}` + «Читать полностью»; admin — «Читать на ainewsdesk.ru».

### 8.6 Тесты-ожидания поверхностей (до правок `surface_service.py`)

T-S1 чужая поверхность при `schedule/schedule_many/publish_now` → `ValueError`; скрещённая строка в `_prepare_dispatch` → `failed`, не retryable, издатель не вызван. T-S2 `adaptation_targets/describe_all` — только поверхности владельца материала. T-S3 `_version_holder` — среди поверхностей владельца. T-S4 метка/ссылка мессенджера по владельцу. T-S5 тик вооружает поверхности модератора один раз, никогда — admin. T-S6 CRUD: admin как сегодня; модератор — своё, чужое 404; токен — 403. T-S7 `dispatch_due` доставляет due-строки всех владельцев.

### 8.7 Регресс витрины

Весь набор (1349) зелёный; `test_api_shapes.py` — `POST` без изменений, `DRAFT`/`DIGEST` — аддитивные ключи; на стенде с копией прод-БД до/после миграции: JSON `/api/public/weeks/current`, `/api/public/posts/latest`, `/feeds/dzen.xml`, HTML `/news/{slug}`, `GET /api/moderation/dates` — идентичны; `/ops/scheduler/tick` — прежняя форма; `test_lock_contention.py`, `test_surface_lock_contention.py`, `test_runtime_scheduler.py` — без правок.

**Ручные сценарии (роль 13, `manual-scenarios-checklist.md`):** M-P01 модератор от заявки до первого поста в пробный MAX; M-P02 изоляция в двух браузерах; M-P03 site-кнопки не видны модератору, витрина не изменилась; M-P04 бюджет исчерпан — отказ и остаток; M-P05 дайджест модератора в воскресенье; M-P06 перенос прода на стенде по §6; M-P07 продовый MAX-канал в окно переноса не получил ни одного сообщения.

## 9. Критические файлы

- `app/service.py` — тик по владельцам, `owner_generation`/`generating_for`, `ingest_and_prepare`, `admin_account_id`, `_adopt_ownerless_material`
- `app/db.py`, `app/migrations.py` — DDL, `_ensure_column`, миграция v3 с перестройкой `weekly_summaries`, запросы леджера по `account_id`
- `app/editorial_settings.py` + новый `app/owner_settings.py` — настройки на владельца, `apply_to(generator)`, карточки из своих полей
- `app/surface_service.py` — владение поверхностями, `_version_holder`, `build_payload`, `publication_by_slug`, инвариант I-3 (тесты-вперёд)
- `app/api/auth.py` + новый `app/api/owner_scope.py`; `app/api/drafts.py`, `digests.py`, `surfaces.py`, `settings.py`, `usage.py` — `OwnerScope`, гейты site-actions, 404 на чужое; `tests/test_auth_matrix.py` — счётчики
- новый `app/budget.py`; `app/usage_tracking.py`, `usage_reports.py` — бюджет и леджер по владельцу
- `app/digest_desk.py`, `app/material.py` — `digest_id`, входы дайджеста по владельцу
- `app/static/index.html`, `app.js`, `i18n.js` — селектор владельца, бюджет, тумблер автовыпуска
