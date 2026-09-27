# Tasks: moderator-password-policy-v1

Замечание владельца OR-9, релиз R1 серии OR (ветка `owner-remarks`, `docs/platform/00-registry.md`
Р-П10). Коммиты — по одному на задачу, сообщение `type(scope): фраза (Model)` и строка
`Registry: …`. Тесты пишутся вперёд: красные до кода каждого коммита. Задачи кабинета (T4, T5) —
после общих помощников форм `form-input-contracts-v1` и телефонной раскладки диалогов
`responsive-forms-v1`.

- [x] T1. `docs(openspec)`: proposal, design, tasks, дельта `specs/service-v1/spec.md`.
      `Registry: OR-9`. Проверка: `openspec validate --all` — change валиден.
- [x] T2. `refactor(auth)`: `verify_challenge` → `authenticate_challenge` + `spend_challenge`
      (`app/auth_challenges.py`); отображение отказа кода — `_refuse_challenge` в
      `app/api/accounts.py`; запись в `docs/review/refactoring-log-stage1.1.md`. Поведение прежнее.
      Проверка: `tests/test_auth_challenges.py` (новый тест: после `authenticate_challenge` код жив,
      попытка учтена; `spend_challenge` гасит; второй расход — отказ), существующие
      `tests/test_moderator_credentials_2fa.py`, `tests/test_admin_accounts.py` без правок.
- [x] T3. `feat(auth)`: правило пароля — словарь `app/password_blocklist.txt` (package-data в
      `pyproject.toml`), правила предсказуемости, логин и имя ящика; пять строк `_RULES`
      (`password_*`, `422`); коды отказа на регистрации, приглашении и смене учётных данных;
      потолки pydantic 1024; у приглашения — общее правило до секрета, правило с логином после,
      расход последним; `error.password_*` в `i18n.js` (ru/en). `Registry: OR-9, N-34`.
      Проверка: новый `tests/test_password_policy.py` (правило, словарь поставляется, коды,
      маршруты), строки `tests/test_api_error_codes.py`, коды в существующих тестах слабого пароля;
      полный `pytest -q` — ни один тестовый пароль не попал под новые правила.
- [x] T4. `feat(console)`: кнопки показа у полей пароля во вкладке «Доступ»; сброс показа при
      очистке формы. Проверка: `tests/test_auth_password_toggle.py`; сборка фронтенда.
- [x] T5. `feat(console)`: строка правила, `minlength`/`passwordrules` без `maxlength`, `novalidate`
      на `#authForm`, проверка до запроса, отказ `password_*` под полем, индикатор надёжности,
      генератор; `PASSWORD_POLICY` из `FIELD_LIMITS`; `password.*` в `i18n.js` (ru/en).
      Проверка: новый `tests/test_password_policy_ui.py` (статика и Node: `checkNewPassword`,
      `estimatePasswordStrength`, `generatePassword`, `randomIndex`), `tests/test_bilingual_ui.py`,
      `tests/test_frontend_gates.py`; сборка фронтенда.
- [x] T6. `docs`: `CHANGELOG.md`, `openspec/specs/stage_1/service-architecture/04-external-scenarios-and-api-contracts.md`
      §5.3 (коды `password_*`), `web-mockup-stage1/WEB-SITE-DETAILED-DESCRIPTION.md` §5,
      `docs/manual-scenarios-checklist.md` (генератор, отказы под полем), `material-guide.ru.md`
      (генератор как подсказка §7.12). Проверка: `openspec validate --all`. Сделано: гайд описывает
      поле нового пароля в §7.2, как его построил T5 (одна строка правила под полем, генератор —
      панель за текстовой кнопкой, а не подсказка §7.12), и `auth-link` в таблице классов §7.1.
- [ ] T7. Деплой R1 (GitHub Actions `deploy-production` → Yandex Cloud) и приёмка OR-9 на стенде и
      в проде: строка правила и генератор при регистрации, приглашении и в «Доступе»;
      распространённый пароль и пароль с логином отклоняются под полем на языке интерфейса.
      Проверка: смоук деплоя зелёный; `/readyz` отвечает.
