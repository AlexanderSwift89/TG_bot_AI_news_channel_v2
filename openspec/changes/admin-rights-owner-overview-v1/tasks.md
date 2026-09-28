# Tasks: admin-rights-owner-overview-v1

Замечания владельца OR-1 и OR-6 (`docs/platform/00-registry.md`), ветка `owner-remarks`, релиз R1
(Р-П10). Роли — `docs/platform/00-team-prompt.md` §5. Каждая задача — один коммит со строкой
`Registry: OR-1` или `Registry: OR-6`; тест-ожидание пишется первым и виден красным до правки. После
правки статики — `python scripts/build_frontend.py --api-base-url https://api.example.test`; перед
коммитом — полный `pytest -q` с прочитанным кодом выхода и `python -m ruff check app tests scripts`.

- [x] T1. Change: `proposal.md`, `design.md`, `tasks.md`, дельта `specs/service-v1/spec.md`. Роль 4.
      Проверка: `openspec validate --all` — новый change проходит, прежние итоги не ухудшились.
- [x] T2. Сервер: `409` с `code = email_unverified` в `admin_set_role` (выдача `moderator`) и в
      `admin_set_status` (`active: true`) для `created_by = 'self-registration'` с
      `email_verified_at IS NULL`; признак `self_registered_unverified` в админских полях
      `serialize_account`; правило в `app/api/errors.py`, `error.email_unverified` RU/EN; канон
      `04-external-scenarios-and-api-contracts.md` §5.3.3. Роли 5, 11.
      Проверка: `tests/test_admin_email_and_registration.py` (регистрация → `409`; отключить → выдать
      → `409`; отключить → включить → `409`; приглашённый — `200`; выдача без заявки —
      `account_role_changed`), `tests/test_api_error_codes.py`, `tests/test_auth_matrix.py`,
      `tests/test_moderator_roles.py`, `tests/test_admin_accounts.py`.
      Поправка по ревью R1-fixes: включение такой записи не `409`, а перевод в `pending`
      (отключённая до кода регистрация иначе застревала навсегда); кабинет предлагает отключённой
      «Включить» со строкой `admin.unverifiedDisabledNote` — `design.md`, «Включить» — назад к
      подтверждению.
- [x] T3. Кабинет: `accountRoleActions(item)` и `setModeratorRights(item, grant)` вместо
      `setAccountRole`/`grantAccess`; подтверждение снятия; `aria-label` с логином; нет выдачи и
      «Включить» у `self_registered_unverified`; ключи `admin.makeModerator`, `admin.makeGuest`,
      `admin.roleChanged` удалены. Роль 9. Проверка: `tests/test_security_ui.py`,
      `tests/test_bilingual_ui.py`, `tests/test_console_palette.py`.
- [x] T4. Кабинет: `refreshOwnerAccounts()` после каждого успешного действия в «Пользователях» —
      список из `adminAccountList`, перезагрузка видов только при выпадении выбранного владельца;
      сбой списка не сбрасывает выбор. Роль 9. Проверка: `tests/test_owner_console_ui.py`.
- [x] T5. Кабинет: `reportLoadFailure` молчит на `owner_required` до окна дедупликации; одна точка в
      `common.loadFailed`. Роль 9. Проверка: `tests/test_api_error_ui.py`.
- [x] T6. Кабинет: загрузчики карточек одного владельца под обзором не запрашивают; рендеры не
      включают формы; подсказка `owner.singleOnly` в строке состояния; `owner.all` → «Все владельцы
      (обзор)»; `.owner-scope-note` — три. Роль 9. Проверка: `tests/test_owner_console_ui.py`,
      `tests/test_topic_plan.py`, `tests/test_frontend_gates.py`, `tests/test_material_console_gates.py`.
- [x] T7. Кабинет: «Контроль выпуска» под обзором — `owner.pickForStatus`, сводка дня скрыта, список
      каналов без запроса; `loadSurfaceAccounts` в `reloadOwnedViews`. Роль 9.
      Проверка: `tests/test_owner_console_ui.py`, `tests/test_surface_ui.py`.
- [x] T8. Кабинет: дайджесты под обзором с чипом владельца, выбор, история решений и редактор — по
      `digest_id`. Роль 9. Проверка: `tests/test_owner_console_ui.py`, `tests/test_weekly_digest_ui.py`,
      `tests/test_digest_editing_ui.py`, `tests/test_job_progress_ui.py`.
- [x] T9. Кабинет: обзор ничего не решает — стол, форма правки, выбор обложки, панель каналов,
      дайджест; галерея поста читается, галерея дайджеста не запрашивается. Роль 9.
      Проверка: `tests/test_owner_console_ui.py`, `tests/test_draft_editing_ui.py`, `tests/test_surface_ui.py`.
- [x] T10. Кабинет: выбранный модератор переживает перезагрузку и вход (`ownerAccountsLoaded`,
      `loadOwnerAccounts` и `applyOwnerScope` в обработчике входа). Роль 9.
      Проверка: `tests/test_owner_console_ui.py`.
- [x] T11. Кабинет: выход сбрасывает `isAdmin` и `hasAccount`. Роль 9.
      Проверка: `tests/test_owner_console_ui.py`, `tests/test_security_ui.py`.
- [x] T12. Документы: `05-acceptance-ui.ru.md` §8a, `01-acceptance.md` П-0.2/П-2.2,
      `06-access-manual-setup.ru.md` (ссылка на контракт, не пересказ), чек-лист, глоссарий,
      `plan-owner-model.md` (матрица изоляции), CHANGELOG, журнал реестра. Роли 4, 13.
      Проверка: `openspec validate --all`.
- [ ] T13. Стенд (никогда не из корня репозитория): строки «Пользователи» во всех состояниях,
      подтверждение снятия — «Отмена» не отправляет запрос; «Все владельцы (обзор)» — без тоста и
      без запросов карточек одного владельца во вкладке сети; выбор модератора переживает
      перезагрузку и вход. Роли 13, 12.
- [ ] T14. Деплой: релиз R1 через GitHub Actions (`ci.yml` зелёный на 3.11 и 3.13, затем
      `deploy.yml` → `deploy-production`, смоук). Сразу после деплоя и до любого входа — сверка
      счётчиков по `docs/deployment/deployment-guide.ru.md` §11.2:
      `deploy/db_counters.py --against-backup` с префиксом pre-deploy бэкапа R1 (схема не
      меняется); что делать при каждом коде выхода — таблица кодов там же. На проде только
      смотреть: у гостя одна «Выдать права модератора», у модератора — «Снять права
      модератора»; подтверждение не открывать и роли пилота не менять; «Все владельцы (обзор)» —
      без тоста. Роли 10, 1.
