# Tasks: moderator-password-recovery-v1

Замечание владельца OR-8, релиз R1 серии OR под выключенным флагом (ветка `owner-remarks`,
`docs/platform/00-registry.md` Р-П10). Коммиты — по одному на задачу, сообщение
`type(scope): фраза (Model)` и строка `Registry: …`. Тесты пишутся вперёд: красные до кода каждого
коммита. Рефакторинг `authenticate_challenge` + `spend_challenge` и правило пароля — задачи T2–T3
`moderator-password-policy-v1`; здесь они — предпосылка T5–T8. Задачи кабинета (T9, T10) — после
общих помощников форм `form-input-contracts-v1` и телефонной раскладки диалогов
`responsive-forms-v1`.

- [x] T1. `docs(openspec)`: proposal, design, tasks, дельта `specs/service-v1/spec.md`.
      `Registry: OR-8`. Проверка: `openspec validate --all` — change валиден.
- [x] T2. `fix(auth)`: приглашение задаёт только первый пароль — `admin_resend_invite` `409` для
      записи с паролем, `auth_invite_accept` `401` для неё. Проверка: `tests/test_admin_accounts.py`
      (повтор записи с паролем — `409` и нет письма; код приглашения для записи с паролем и живой
      сессией — `401`, пароль прежний, сессия жива); `test_an_invitation_can_be_sent_again` зелёный.
- [x] T3. `feat(auth)`: цель `password_reset` в `app/auth_challenges.py` — секрет
      `token_urlsafe(32)`, срок `PASSWORD_RESET_TTL_MINUTES` (30, 10…60, `app/config.py`, оба
      `.env*.example`), ссылка `#reset=<id>.<секрет>`, письмо; новый запрос не гасит прежние живые
      ссылки. Проверка: `tests/test_auth_challenges.py` (формат ссылки, нет шестизначного кода,
      срок, изоляция целей в обе стороны, пауза повтора, секрет не хранится),
      `tests/test_env_examples_parity.py`, `python -c "import app.main"`.
- [x] T4. `fix(db)`: читатели, которые зовёт выпуск ссылки из фоновой задачи и сброс
      (`latest_live_challenge`, `count_challenges_since`, `find_challenge`, `find_account`,
      `find_account_by_login`), берут `db.lock` сами. Проверка: `tests/test_account_writers_lock.py`
      (читатель ждёт замок; повторный вход допустим) — красный до правки.
- [x] T5. `feat(auth)`: `POST /api/auth/password/forgot` и `/reset` за `PASSWORD_RESET_ENABLED`
      (`false`; `404` до разбора тела), `app/password_reset.py`, `list_accounts_by_email`, выпуск и
      письмо в `BackgroundTasks`, один ответ `202`, одна строка журнала на запрос; сброс — секрет,
      адрес ссылки = нынешний, правило, расход, отзыв всех сеансов, погашение всех кодов, удаление
      внешних привязок, уведомление, без сессии; события `password_reset_*` в `EVENT_TYPES`,
      `eventTypes` кабинета и `event.*` (ru/en); `password_reset` в `GET /api/auth/session`.
      Проверка: новый `tests/test_password_reset.py`; `tests/test_auth_matrix.py` (без гейта 48 → 50),
      `tests/test_owner_isolation.py` (PUBLIC 48 → 50, всего 161 → 163),
      `tests/test_moderation_api_auth.py` (форма сессии), `tests/test_security_ui.py`;
      `python -c "import app.main"`; сборка фронтенда.
- [x] T6. `feat(auth)`: повтор незавершённой регистрации с тем же логином, адресом и паролем —
      новый код, прежний погашен; другой адрес или пароль — ответ занятого логина; не больше 10
      кодов подтверждения адреса на запись за сутки (поправка по ревью R1 — пароль и суточный
      предел). Проверка: `tests/test_admin_email_and_registration.py` (повтор — `202`, первый код
      отвергнут, новый подтверждает; другой адрес и другой пароль — одинаковый `409`, письма нет,
      код владельца жив; повтор в предел регистраций; повтор раньше минуты и сверх суток — `429`),
      `tests/test_auth_challenges.py` (суточный предел, очистка хранит коды суток).
- [x] T7. `feat(ops)`: `python -m app.manage_moderator reset-password --login X [--database PATH]
      [--no-notify]`. Проверка: `tests/test_manage_moderator.py` (stdin, правило, отзыв сеансов,
      погашение кодов, удаление привязок, журнал без секрета, неизвестный логин, отсутствующая база не
      создаётся, нет параметра пароля, `--no-notify`).
- [ ] T8. Деплой R1 (GitHub Actions `deploy-production` → Yandex Cloud) с выключенным флагом:
      `GET /api/auth/session` — `password_reset: false`; `POST /api/auth/password/forgot` — `404`;
      `cd /opt/signal-desk && docker compose --env-file .release.env -f compose.production.yml exec api python -m app.manage_moderator reset-password --help`
      работает.
      Проверка: смоук деплоя зелёный; `/readyz` отвечает; журнал не изменился.
- [x] T9. `fix(site)`: скрипт в `<head>` `index.html` до счётчика Метрики снимает `#reset=…` с
      адреса в `window.__passwordResetFragment`, а `?invite=` — в `window.__inviteChallengeId`
      (остальные параметры адреса остаются). Проверка: `tests/test_password_reset_ui.py`
      (порядок в исходнике и в обоих собранных документах, `webvisor:false`); сборка фронтенда.
- [x] T10. `feat(console)`: «Забыли пароль?», шаг запроса, шаг нового пароля, разбор ссылки до
      глубоких ссылок и в `hashchange`; `auth.*` в `i18n.js` (ru/en). Проверка:
      `tests/test_password_reset_ui.py` (статика и Node), `tests/test_auth_password_toggle.py`,
      `tests/test_security_ui.py`; сборка фронтенда.
- [x] T11. `docs`: `CHANGELOG.md`, `docs/deployment/06-access-manual-setup.ru.md` §8 (лестница:
      «Забыли пароль?» → `reset-password` → токен операций → хеш и посев) и §9,
      `deployment-guide.ru.md`, runbooks, README, `04-external-scenarios-and-api-contracts.md` §5.3,
      `01-app-ai-news-web-service.md`, `03-mod-moderator-user.md`,
      `WEB-SITE-DETAILED-DESCRIPTION.md` §5, `docs/manual-scenarios-checklist.md`, журнал реестра.
      Проверка: `openspec validate --all`.
- [ ] T12. Включение флага (владелец, после приёмки R1 на стенде): SMTP на проде доставляет;
      `PASSWORD_RESET_ENABLED=true` в `/opt/signal-desk/.env`, пересоздание `api` в продовой форме
      команды (`deployment-guide.ru.md` §13).
      Приёмка OR-8: сессия сообщает `password_reset: true`; сброс тестовой не-админской учётной
      записи; запрос по логину администратора письма не шлёт (в журнале `admin_excluded`);
      в запросах `mc.yandex.ru` нет `reset=`.
