# Tasks: generation-spend-ledger-v1

## Сверка форматов и цен (этап 0)

- [x] T1. Подтвердить поля `usage` DeepSeek (`prompt_cache_hit_tokens`, `prompt_cache_miss_tokens`,
      `completion_tokens_details.reasoning_tokens`, `model` в ответе) и GigaChat
      (`prompt_tokens`, `completion_tokens`, `precached_prompt_tokens`) по документации.
      Причина: два провайдера отдают кэш в разных полях; чтение «по памяти» дало бы двойной счёт.
      Проверка: `tests/test_usage_ledger.py::test_a_retried_completion_leaves_two_rows_sharing_the_call_id`,
      `::test_gigachat_precached_tokens_are_beside_prompt_tokens_and_free`.

- [x] T2. Снять цены: DeepSeek с окнами пик / вне пика по UTC, Alice AI ART за изображение.
      Цены GigaChat официально недоступны — заложить сторонние с пометкой в `note`.
      Причина: DeepSeek ввёл тарификацию по часу суток; планировщик работает в пик.
      Проверка: `::test_deepseek_bills_peak_on_weekday_mornings_and_off_peak_otherwise`.

- [ ] T3. *(перенесено в DoD Stage 1.1 п. 4, владелец; два допустимых исхода — ревью 2026-09-18, 02-1.1-09)* Сверить цены GigaChat с `developers.sber.ru`; при расхождении добавить новую строку
      `Rate` и выполнить `POST /api/moderation/usage/reprice`. **Открыто: владелец.**

## Леджер и перехват (этап 1)

- [x] T4. Создать `app/usage_tracking.py`: `UsageRecord`, `usage_scope` (внешний побеждает),
      `usage_owner` (внутренний побеждает), декораторы `usage_scoped` / `usage_owned`,
      разбор `usage` для chat и Images API.
      Причина: генератор не должен знать ни о БД, ни о том, кто нажал кнопку.
      Проверка: `::test_scopes_are_outermost_wins_and_owners_innermost_wins`.

- [x] T5. Таблицы `generation_usage` и `usage_rates` с индексами в `init_schema`; методы
      `insert_usage`, `seed_usage_rates`, `list_usage_rates`, `reprice_usage`,
      `usage_totals`, `usage_breakdown`, `usage_by_actor`, `usage_tracking_since` в `app/db.py`.
      Причина: `CREATE TABLE IF NOT EXISTS` идемпотентен, бэкфилла нет — миграция не нужна.
      Проверка: `::test_seeding_the_price_list_twice_adds_nothing`,
      `::test_a_late_evening_request_is_filed_under_the_moscow_day`.

- [x] T6. `PromptLogEntry.call_id`; запись в `_complete_text` после каждого `_post_chat`
      (обе попытки) и в `_generate_image_via_images_api` на каждой попытке;
      `usage_sink` и `drain_usage_records` в `ContentGenerator`.
      Причина: две воронки — все текстовые вызовы и все картинки — уже сходятся в этих точках.
      Проверка: `::test_a_retried_completion_leaves_two_rows_sharing_the_call_id`,
      `::test_each_images_api_attempt_is_one_row_and_a_picture_is_one_unit`,
      `::test_the_local_provider_leaves_no_rows`.

- [x] T7. В `ingest_and_prepare` минтить `draft_id` до первого вызова модели и обернуть сборку в
      `usage_owner`; декораторы на публичных точках входа `AINewsService` и
      `SurfaceService.adapt/review`; `run_scheduler_tick` с `actor=scheduler`;
      `generate_daily_draft_now(actor=...)` из API.
      Причина: упавшая сборка — тоже счёт; без раннего `draft_id` её не к чему отнести.
      Проверка: `::test_a_draft_that_fails_after_the_model_answered_is_still_billed`,
      `::test_manual_generation_is_billed_to_the_moderator_and_the_draft`,
      `::test_scheduled_generation_is_billed_to_the_scheduler`.

## Тарифы, отчёты, API (этап 2)

- [x] T8. `app/usage_pricing.py`: `BUILTIN_RATES`, `billing_window`, `select_rates`, `cost_for`,
      `format_micros`; деньги в целых микроединицах, `Decimal` с half-even.
      Причина: float за год не сойдётся с инвойсом.
      Проверка: `::test_deepseek_cost_splits_cache_hits_and_does_not_double_count_reasoning`,
      `::test_an_image_costs_the_per_image_rate_and_a_failed_one_costs_nothing`,
      `::test_an_unknown_model_is_unpriced_rather_than_free`,
      `::test_a_rate_added_later_reprices_stored_tokens_from_its_effective_date`.

- [x] T9. `app/usage_reports.py`: `period_for` (день / неделя Пн–Вс / месяц / год), `overview`,
      `summary`, `rates_payload`.
      Причина: неделя расходов обязана совпадать с неделей дайджеста.
      Проверка: `::test_periods_are_calendar_periods_and_the_week_is_the_digest_week`.

- [x] T10. Маршруты `GET /api/moderation/usage/overview|summary|rates` на `moderator_account_auth`,
      `POST /api/moderation/usage/reprice` на `admin_auth` с `EVENT_USAGE_REPRICED`;
      `UsageRepriceRequest` на уровне модуля (внутри `build_app` модель с
      `from __future__ import annotations` превращается в query-параметр).
      Причина: финансы недоступны безымянному токену; пересчёт меняет отчётность и журналируется.
      Проверка: `::test_the_admin_sees_every_actor_and_the_moderator_only_themselves`,
      `::test_the_operations_token_and_a_guest_cannot_read_spend`,
      `::test_only_the_admin_may_reprice_and_it_is_journaled`,
      `::test_the_summary_refuses_a_bad_granularity_and_a_far_anchor`,
      `tests/test_auth_matrix.py::test_the_gate_inventory_matches_the_recorded_shape`.

## Кабинет (этап 3)

- [x] T11. Вкладка `usage` в `app/static/index.html`: плитки, навигация периода, три блока,
      тарифы, «Как считаем», состояния, i18n RU/EN, перерисовка при смене языка, загрузка
      при входе и при открытии вкладки; событие `usage_repriced` в фильтре журнала.
      Причина: в консоли нет `<table>` и тёмной темы — вкладка идёт в языке строк-карточек.
      Проверка: `tests/test_bilingual_ui.py::test_both_dictionaries_carry_the_same_keys`,
      `tests/test_security_ui.py::test_the_console_knows_every_event_type_the_server_writes`,
      ручная проверка на 1280 и 390 px.

## Документация и приёмка (этап 4)

- [x] T12. README («Generation spend», маршруты, перечень разделов кабинета), оба
      `docs/runbook-local*.md` (§7.12, диагностика), `docs/deployment/04-content-providers.ru.md`
      (справочник цен и пометка GigaChat), `docs/deployment/05-acceptance-ui.ru.md`
      (вкладка и чеклист), `docs/manual-scenarios-checklist.md` (сценарий с живыми ключами).

- [x] T14. Разбивка периода по времени: поле `by_period` в `summary` — непрерывный ряд
      интервалов агрегации (`usage_reports.series`) за диапазон сводки; блок под графиком
      называется по агрегации и листается страницами. (Первая редакция — календарная
      `timeline` по дням / месяцам — заменена в T18.)
      Причина: четыре плитки говорят «сколько», но не «когда»; сумма строк обязана сходиться
      с итогом периода — это первое, что проверит владелец.
      Проверка: `::test_a_month_breaks_down_by_day_and_the_rows_add_up_to_the_range`,
      `::test_a_year_breaks_down_by_month_from_tracking_start_up_to_now_only`,
      `::test_a_week_breaks_down_by_day_and_a_day_by_the_hour_and_the_reader_may_pick_the_bucket`.

- [x] T15. Актуальность цен: `app/usage_rate_sync.py` (разбор таблицы DeepSeek, JSON-фиды,
      `check_provider` с fetch вне лока, `check_if_due`, `freshness`), таблица
      `usage_rate_checks`, настройки `USAGE_PRICE_SOURCE_DEEPSEEK` / `USAGE_PRICE_FEED_*` /
      `USAGE_RATES_SYNC_HOURS` / `USAGE_RATES_STALE_HOURS`, вызов из цикла планировщика рядом
      с диспетчеризацией поверхностей.
      Причина: API цен нет ни у одного провайдера; страница DeepSeek разбирается, остальное —
      фид владельца или ручной ввод; изменившаяся страница — ошибка, а не неверная цена.
      Проверка: `tests/test_usage_rates_sync.py::test_the_deepseek_page_parses_into_both_windows_for_every_model`,
      `::test_a_changed_page_is_a_failure_not_a_guess`,
      `::test_an_unchanged_page_confirms_and_a_changed_price_adds_one_row`,
      `::test_a_network_failure_is_a_failed_check_with_a_reason`,
      `::test_a_feed_replaces_the_page_and_the_check_runs_once_a_day`,
      `::test_freshness_turns_stale_then_failed`.

- [x] T16. Ручной ввод и проверка по требованию: `AINewsService.add_usage_rate` (append +
      пересчёт с даты + `superseded_from`), `sync_usage_rates`; маршруты
      `POST /api/moderation/usage/rates` и `.../rates/sync` на `admin_auth` с событиями
      `usage_rate_added` / `usage_rates_checked`; статус актуальности в `GET .../rates`;
      форма и кнопка в правой колонке вкладки.
      Проверка: `::test_an_admin_enters_a_price_by_hand_and_the_ledger_is_repriced`,
      `::test_only_an_admin_may_enter_prices_or_run_the_check`,
      `tests/test_auth_matrix.py::test_the_gate_inventory_matches_the_recorded_shape`.

- [x] T17. График: `Database.usage_moments`, `usage_reports.series` (интервалы в часовом
      поясе сервиса, пустые включены, предел 1 000 точек), `GET /api/moderation/usage/series`;
      в кабинете — `<canvas>` без библиотек: линия / гистограмма, быстрые периоды, «с — по»,
      агрегация час / день / месяц / год, переключение валюты, подсказка при наведении.
      Проверка: `::test_the_series_buckets_local_hours_and_fills_the_gaps`,
      `::test_the_series_endpoint_validates_and_filters`, ручная проверка на 1100 и 390 px.

- [x] T18. Один период на всю вкладку: `usage_reports.Range`, `range_for_period` (текущий
      период до «сейчас», начало не раньше первой строки леджера, агрегация по умолчанию —
      час / день / день / месяц) и `range_between`; `Database.usage_breakdown` /
      `usage_by_actor` по диапазону `created_at`; `GET /api/moderation/usage/summary`
      принимает `granularity`+`anchor` либо `from`+`to`, всегда `bucket`, отвечает
      `period.from_at/to_at/bucket`; в кабинете график и все блоки строятся из одной
      сводки, поля «С» / «По» / «Агрегация» показывают использованный диапазон, стрелки
      сдвигают календарный период или диапазон на его длину; блок по времени — «По часам» /
      «По дням» / «По месяцам» / «По годам», от новых к старым, 5 / 10 / 15 / 20 / 25 на
      страницу, «Новее» / «Старше».
      Причина: «По видам» и «По дням» считались за период плиток, а график — за поля «С» /
      «По»; два периода на одном экране расходились в цифрах.
      Проверка: `tests/test_usage_ledger.py::test_a_named_range_is_half_open_and_its_breakdowns_agree_with_its_buckets`,
      `::test_the_admin_sees_every_actor_and_the_moderator_only_themselves` (оба способа
      задать диапазон, `422` на оба сразу и на превышение точек), ручная проверка
      пагинации и синхронизации полей на 1400 и 375 px.

- [x] T19. Причины «нет тарифа»: `Database.usage_unpriced`, `usage_reports.unpriced_reasons`
      (`no_rate` / `rate_later` с `rate_from` / `window` / `no_tokens` / `currency_mix`,
      моменты в местном времени), поле `unpriced_reasons` в сводке; в кабинете подсказка
      при наведении и фокусе на пометке (одна фиксированная подсказка, не обрезается
      карточкой), у администратора клик заполняет форму тарифа.
      Причина: пометка «нет тарифа» говорила «что», но не «почему» и «что сделать».
      Проверка: `::test_unpriced_reasons_name_the_missing_unit_and_the_date_a_rate_must_start_from`.

- [x] T20. Модель в форме тарифа — выпадающий список: `usage_reports.model_choices`
      (конфигурация → леджер → справочник, без `*`), поле `models` в
      `GET /api/moderation/usage/rates`; `<select>` с пунктами «любая модель провайдера (*)»
      и «другая модель…» (текстовое поле), смена провайдера подставляет единицу и валюту.
      Причина: id модели набирали руками и ошибались в регистре — вызовы оставались без
      тарифа.
      Проверка: `::test_the_rate_form_lists_the_configured_model_first_then_the_ledger_and_the_price_list`,
      `::test_the_summary_refuses_a_bad_granularity_and_a_far_anchor` (`models` в ответе).

- [ ] T13. Прогнать сценарий «generation spend ledger» из `docs/manual-scenarios-checklist.md`
      на живых ключах и сверить с кабинетами провайдеров. **Открыто: владелец — тратит деньги.**
