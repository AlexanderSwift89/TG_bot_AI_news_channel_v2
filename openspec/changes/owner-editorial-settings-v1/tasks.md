# Tasks: owner-editorial-settings-v1

## Волна 1 (`main`, поведение прежнее)

- [x] T1. `app/owner_settings.py`: протокол `SettingsStore`, реализация над `runtime_settings`.
      `EditorialSettings`: `load()` в поля, `apply_to(generator)`, карточки из полей (`resolve_provider`,
      `effective_text_preset` — чистые функции). Реестр `OwnerEditorialSettings.for_owner` с одним владельцем;
      `service.editorial_for(owner_id)`. Роли 6, 8. Проверка: тесты настроек без правок; юнит-тесты хранилища.

## Волна 2–3 (`platform`)

- [x] T2. Реализация `SettingsStore` над `account_settings`; администратор читает мигрированные значения,
      fallback `.env`. Роль 6. Проверка: «после v3 администратор видит прежние значения».
- [x] T3. `owner_generation(owner_id)` и `generating_for(owner_from=…)` в `app/service.py`; перевод входов:
      `ingest_from_sources`, `ingest_and_prepare`, `generate_daily_draft_now`, `_create_daily_draft`;
      `draft_desk.py` (`regenerate_draft_image`, `edit_draft`, `review_draft_again`, `regenerate_draft_translation`,
      `moderate`, `moderate_with_result`, `_regenerate_from_sources`); `digest_desk.py` (`build_weekly_digest`,
      `regenerate_*`, `review_weekly_digest_again`, `edit_weekly_digest`, `refresh_for_date`);
      `covers.default_topic(owner, date)`; `resolve_topic_for_date(date, owner)`;
      `_daily_moderation_deadline_floor(post_date, owner)`. Роли 6, 8.
      Проверка: инвентарный тест `generating_for`; тест происхождения (два владельца, разные провайдеры).
- [x] T4. `surface_service.adapt/review/_run_adaptation` под владельцем материала — тест-ожидание
      написан до правки (`tests/test_owner_surfaces.py`, «adaptation and review are billed to the
      material»); `_run_adaptation` входит в контекст через `adapt`. Роль 6.
- [x] T5. Маршруты `api/settings.py` через `scope.viewing`; `?owner=all` на POST → 422 `owner_required`;
      `POST /api/moderation/schedule/automation`, `daily_schedule_enabled` в `publication_schedule()`.
      Роль 5. Проверка: `test_auth_matrix.py` (`{account_auth, moderator_account_auth}` +1), `tests/test_owner_settings.py`.
- [x] T6. Словарь кабинета: ключи `publishTime.automation*` — вместе с тумблером в `owner-console-v1` T4. Роль 9.
