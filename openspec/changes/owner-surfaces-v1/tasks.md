# Tasks: owner-surfaces-v1

Правило: правки `app/surface_service.py` и `app/surfaces/*` — только после теста-ожидания.

## Волна 1 (`main`, поведение прежнее)

- [x] T1. Тесты рендера вперёд (`xfail(strict)` → сняты вместе с кодом): подпись вместо «Читать на …», пустая
      подпись → текст как сегодня, экранирование (`test_messenger_render.py`). Роль 12.
- [x] T2. `SurfacePayload.link_label: str = ""`; `messenger.py` подставляет подпись при непустом значении. Роль 6.

## Волна 4 (`platform`)

- [x] T3. `tests/test_owner_surfaces.py` — пакет ожиданий T-S1…T-S6 `xfail(strict=True)` (§8.6 плана)
      **до** правок; T-S7 (`dispatch_due` обслуживает всех владельцев) проходит уже сегодня и оставлен
      без маркера как защита от сужения. Роли 12, 6.
- [x] T4. `surface_service.py`: `list_accounts(owner)`, `save_account(owner_account_id)` (владелец неизменяем),
      `delete_account/check_account` по владельцу, `_version_holder`, `adaptation_targets(owner)`,
      `request_auto_adaptation` (владелец в `AdaptationJob`), `describe_all`, инвариант I-3 в
      `schedule/schedule_many/publish_now` и `_prepare_dispatch`; `IntegrityError` заголовка → 409
      `surface_title_taken`. Роль 6. Проверка: T-S1…T-S3, T-S6, T-S7 сняты с `xfail`.
- [x] T5. `api/surfaces.py`: гейты `POST/PATCH/DELETE /api/surfaces*`, `/check` → `moderator_account_auth` + владелец;
      явные `surface_ids` в публикации — по владельцу. Роль 5. Проверка: `test_auth_matrix.py`
      (`{account_auth, admin_auth}` −4, `{account_auth, moderator_account_auth}` +4), `test_surface_api.py`
      («токен → 403» сохраняется), `test_owner_isolation.py`.
- [ ] T6. `publication_by_slug` с fallback на одобренный материал не-администратора с живой публикацией;
      `api/feeds.py` рендерит страницу из строки черновика, `X-Robots-Tag` по наличию публикации в Дзен;
      новый `GET /digest/{key}`. Роль 6. Проверка: `test_dzen_feed.py`, тесты §8.5 плана.
- [x] T7. `build_payload`: для `MESSENGER_KINDS` и владельца не-администратора — `public_post_url` +
      «Читать полностью»; администратор — прежнее. Роль 6. Проверка: T-S4, рендер-тесты.
- [ ] T8. Документация: `07-surfaces.ru.md`, `08-max-surface-manual.ru.md` — поверхности модератора,
      техническая страница; README «Publication surfaces». Роль 4.
