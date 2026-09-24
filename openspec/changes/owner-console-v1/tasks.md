# Tasks: owner-console-v1

Волна 5 (`platform`), после серверных changes. После каждой правки статики —
`python scripts/build_frontend.py --api-base-url https://api.example.test`.

- [x] T1. Селектор владельца: `index.html` (`#ownerSelect` в `sessionBar`), `app.js` блок `// --- owner scope ---`
      (`apiFetch` с `owner=`, `refreshAuthUi`, `localStorage.ownerScope`, перезагрузка активной вкладки,
      выключение форм при «Все», чип владельца), ключи `owner.*` в `i18n.js`. Роль 9.
      Проверка: `tests/test_owner_console_ui.py`, `test_frontend_gates.py`, `test_material_console_gates.py`.
- [x] T2. Панели поверхностей: снять `admin-only` с `opsSurfacesPanel` и `surfaceAdminBox`; дайджест →
      `entity_key = item.digest_id`. Роль 9. Проверка: `test_surface_ui.py`, `test_weekly_digest_ui.py`.
- [x] T3. Карточка бюджета `#usageBudgetCard`; администраторский блок лимита и курса; рендер `by_actor` прежний. Роль 9.
      Проверка: новые UI-тесты, `test_api_error_ui.py`.
- [x] T4. Тумблер «Автовыпуск по расписанию» в `opsPublishTimePanel`; строка состояния по `daily_schedule_enabled`;
      «владелец: …» при просмотре администратором. Роль 9. Проверка: `test_job_progress_ui.py`, новые.
- [x] T5. Словарь: `error.site_not_allowed`, `error.budget_exhausted`, `error.budget_fx_required`,
      `error.owner_required`, `error.surface_title_taken`, `publishTime.automation*`, `usage.budget.*`, `owner.*` — RU и EN.
      Роль 9. Проверка: паритет словарей, потолки гейтов 0.
- [x] T6. «Доступ»: персональная форма и журнал модератора не зависят от `ownerScope`. Роль 9.
      Проверка: `tests/test_owner_console_ui.py` — `withOwnerScope` не трогает `/api/security/*`,
      `/api/auth/*` и `/api/admin/*`; `test_security_ui.py` без правок.
- [x] T7. `docs/deployment/05-acceptance-ui.ru.md`, `docs/manual-scenarios-checklist.md`: сценарии M-P01…M-P07. Роли 4, 13.
