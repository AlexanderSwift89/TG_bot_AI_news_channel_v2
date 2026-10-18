# Tasks: discovery-foundation-v1

Шаги — `docs/discovery/stage2/plan.md` §3, волна 0. Шаг — один коммит со строкой
`Registry: DS-<шаг>`.

## Волна 0

- [x] DS-0.3. Бюджет до сети в `/ops/ingest`: `ingest_from_sources` →
      `@generating_for(owner_is="owner_account_id")`, запись allow-list `DELEGATED_GENERATIONS` убрать.
      Роли 9, 6; S. Проверка: `tests/test_owner_budget.py` — исчерпанный месяц → `fetch_rss` не вызван,
      строк леджера нет (`test_ops_ingest_answers_budget_exhausted_before_the_sources`,
      `test_a_spent_month_is_refused_before_the_sources_are_asked`). Строка в `CHANGELOG.md`. Порядок
      отказов `ingest_from_sources` меняется намеренно: бюджет раньше пустого плана (`proposal.md`,
      «Влияние»).
- [x] DS-0.4a. Тесты-ожидания `owner_billing`, `xfail(strict=True)`:
      - ядро не берёт `generation_lock` и не зовёт `apply_to`;
      - `discovery_billing` под `db.lock` или `generation_lock` → `RuntimeError`, а `owner_generation` под
        `generation_lock` работает как сегодня;
      - бюджет читается под `db.lock`;
      - строка из рабочего потока несёт `account_id`;
      - модуль-подкидыш с голым `@generating` в подпакете валит инвентарь.

      Роль 11; S; после DS-0.1. Тесты — `tests/test_owner_billing.py`, инвентарь —
      `tests/test_owner_settings.py`.
- [x] DS-0.4b. `owner_billing(owner, *, payer=None, budget=True)`; `owner_generation` = `owner_billing` +
      `apply_to`; `app/discovery/paid.py` (`discovery_billing`, `require_billing`, `submit_in_context`);
      инвентарь `rglob`, AST-тест `PAID_MODULES` и обратный тест бесплатных модулей; три правила
      `CLAUDE.md` — по ADR-D02. Роли 3, 9; M; после DS-0.4a. Проверка: ожидания DS-0.4a сняты, прежние
      тесты бюджета и генерации зелёные.
      - [x] Ревью части 2 волны 0, находки 1, 3–5 (ожидания — `8c9ab38`, исправление — `f4bbf44`):
        `submit_in_context` под замком — отказ, ставки ждут `db.lock` не дольше
        `PRICE_LIST_WAIT_SECONDS`; контекст хранит плательщика и закрывается с блоком; вызов без пары —
        отказ; инвентари «модуль с сетью — в одном из списков» и «задача — только через
        `submit_in_context`».
- [x] DS-0.5. Леджер по ADR-D04:
      - провайдеры `yandexsearch` и `yandexai`; форма цены по паре (провайдер, модель);
      - окна `day` и `night` по Москве; категории `search` и `embedding`;
      - ставка «за 1 000 запросов» — явно, с тестом против ошибки ×1000;
      - правило «`units > 0` — обложка» заменено в `app/usage_reports.py`, `app/db.py`,
        `app/static/app.js`;
      - строки `BUILTIN_RATES` — с датой сверки.

      Роль 9; M; после DS-0.1. Проверка: `tests/test_usage_ledger.py` (обложка по прежней цене; поиск днём и
      ночью; эмбеддинг; Alice AI LLM Flash), `tests/test_usage_rates_sync.py` (×1000),
      `tests/test_owner_budget.py` (`unpriced_calls == 0` по каждому провайдеру этапа).
      - [x] Ревью части 2 волны 0, находка 2: окна ставки — по паре (`PRICE_WINDOWS`, `windows_for`);
        ставка «всегда» для `web-async` и `web-sync` — отказ с кодом `rate_window_day_night`; форма
        предлагает окна пары. Строка в `CHANGELOG.md`.
- [x] DS-0.8. `deepseek-flash` во встроенных моделях (`app/generation_profile.py`);
      `DISCOVERY_LLM_MODEL`, по умолчанию `deepseek-v4-flash` (Р-Д36). Роль 7; S. Проверка:
      `tests/test_generation_profile.py`; `python -c "import app.main"` из пустого каталога.

## Выкладка

- [ ] DS-0.4b и DS-0.5 выложены отдельно от остальных шагов волны, через GitHub Actions (CI 3.11 и 3.13,
      ruff), в будний день после поста в MAX; назавтра — сверка леджера с детализацией биллинга
      (шлюз G-S0, `plan.md` §6).

      Не сделано так, как записано: волна 0 слита в `main` одним PR #41 (2026-10-14) — все три части
      сразу, а не по одной (У-13); сверка леджера после выкладки не записана. Правки change после ревью
      части 2 и в волне 2 (`da2ce12`, `cdec412`, `32bbe35`) — в ветках волн, в `main` их ещё нет: они
      выходят с волнами 1–2. Где ведётся — реестр этапа, шлюз G-S0 («ждут проверки после выкладки»).
