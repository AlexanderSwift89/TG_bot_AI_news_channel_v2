# Tasks: form-input-contracts-v1

Замечание владельца OR-2, ветка `owner-remarks` (Р-П10), релиз R1. Шаги FORMS — из плана серии
(2026-09-27); предложение — коммит `docs(openspec): propose form-input-contracts-v1`.

Роли — по номерам `docs/platform/00-team-prompt.md` §5: 4 — системный аналитик и документация,
5 — backend доступа и маршрутов, 6 — backend конвейера и заданий, 9 — frontend и сборка,
10 — SRE/DevOps, 12 — SDET, 13 — QA. Коммиты — по одному на задачу, сообщение
`type(scope): фраза (Model)` и строка `Registry: OR-2`. Тесты пишутся вперёд: красные до кода каждого
коммита.

- [x] T1. FORMS 3 — `fix(budget)`: строгий `rub_micros_from_text` (правила `design.md`), константы
      `MAX_MONTHLY_BUDGET_RUB`, `BUDGET_FRACTION_DIGITS`, `FX_*`; `fx_from_text` для ввода курса,
      терпимый `parse_fx` для чтения (конечный, больше 0, не больше 1 000 000); `budget_state` не
      показывает нечитаемый курс; `admin_set_budget_fx` хранит каноничный текст; «Decision 9» →
      «Decision 8» в докстринге. Роль 6.
      Проверка: `tests/test_owner_budget.py` — `1 500,50` и родственные принимаются, отказ без 500 для
      `300.505`, `1e5`, `NaN`, `Infinity`, `１２３` и прочих (API — 422 `budget_invalid`, лимит прежний),
      курс `92,5` → `92.5`, недопустимые курсы, сохранённый `Infinity`/`1e999999` не ломает бюджет.
- [x] T2. FORMS 4 — `fix(usage,tuning)`: `_micros` — конечная цена, ненулевая не меньше микроединицы,
      `validate_rate_fields` ловит `ArithmeticError`; `_clean_number` — `OverflowError` и
      `math.isfinite`. Роль 6.
      Проверка: `tests/test_usage_rates_sync.py` (функция и `POST /api/moderation/usage/rates` с
      `Infinity` → 422 без строки и события), `tests/test_generation_profile.py` (`NaN`, `inf`, целое
      из 400 цифр; сырой JSON `NaN` через API → 422, профиль читается).
- [x] T3. FORMS 5 — `feat(console)`: помощники раздела «form fields» (`ApiError.fields`,
      `error.validation`, `setFieldError`/`clearFieldError`, `parseDecimalField`, `parseIntegerField`,
      `moneyInputValue`, `FIELD_LIMITS`, `CONSOLE_LOGIN_PATTERN`), словарь RU/EN, стиль ошибки поля.
      Роль 9. Проверка: `tests/test_api_error_ui.py`, новые `tests/test_form_fields_ui.py`,
      `tests/test_form_limits.py`; `python scripts/build_frontend.py --api-base-url https://api.example.test`.
- [x] T4. FORMS 6 — `fix(api)`: серверные границы `comment_text`, версии для поверхности, учётных
      данных поверхности (у значений — только верхняя граница), `publish_at` поверхности (40 + окно
      90 дней, `publish_time_invalid`), параметров истории сеансов. Роль 5.
      Проверка: новый `tests/test_request_bounds.py` (ни один тест не публикует), `tests/test_surface_api.py`,
      `tests/test_auth_matrix.py` без изменения счётчиков.
- [x] T5. FORMS 7 — `feat(console)`: форма лимита и курса — две формы в `#usageBudgetAdmin`,
      `inputmode=decimal`, подсказка с примером, ошибка под полем, копейки в поле и в карточке. Роль 9.
      Проверка: `tests/test_owner_console_ui.py`, `tests/test_form_limits.py`, снимки id и ключей словаря.
- [x] T6. FORMS 8 — `feat(console)`: `maxlength` каждого текстового поля равен серверному пределу;
      гейт полноты в `tests/test_form_limits.py` с единственным исключением `autocomplete="new-password"`;
      правило логина под полем. Роль 9, проверка — роль 12.
- [x] T7. FORMS 9 — `fix(console)`: `parseIntegerField` вместо `parseInt` (квота, раунды), проверка
      цены до отправки, `min`/`max` у полей дат. Роль 9.
      Проверка: `tests/test_form_fields_ui.py`, `tests/test_manual_review_cycles.py`,
      `tests/test_language_quota.py`, `tests/test_generation_profile_ui.py`.
- [ ] T8. FORMS 13 — `docs`: `deployment-guide.ru.md` (следствие для оператора со ссылкой на этот
      change, без чисел), уточнение в ADR-003, `CHANGELOG.md`, строка журнала реестра. Роль 4.
      Проверка: `openspec validate --all` без новых провалов, полный `pytest -q`.
- [ ] T9. Владелец или SRE: до выкладки — запросы только для чтения из `design.md` («Прежние
      значения»), результат в журнал реестра; после — карточка «Расходы» показывает копейки,
      `GET /api/moderation/budget` отвечает 200. Лимит и курс на проде не сохранять без решения
      владельца. Роль 10.
