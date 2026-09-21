# Design: owner-scoped-desk-v1

Решения — `docs/platform/adr/ADR-001-owner-is-account.md`.

## `OwnerScope` — зависимость, а не гейт

`app/api/owner_scope.py`: `OwnerScope(account_id, is_admin, viewing: str | None, all: bool)`.
Фабрика `owner_scope_for(gate)` возвращает зависимость, внутри которой `Depends(gate)` — так
гейт остаётся на маршруте и виден инвентарю `tests/test_auth_matrix.py::_gates_of`, который
собирает зависимости по суффиксу `_auth`; имя фабрики суффикса не имеет, поэтому счётчики матрицы
от её появления не меняются. Резолюция: модератор → `viewing = own`, любой `?owner` кроме своего →
404; администратор → `absent` = своё, `all` = всё (только листинги), `<account_id>` активной
учётной записи = как этот владелец; ops-токен (`account_id=None`) = администратор.

## 404 на чужое

Материал грузится через `load_material`/`DraftStore` с владельцем; несовпадение владельца
эквивалентно отсутствию строки — ответ `ModerationError(404, code="not_found")`. Так существование
чужого материала не раскрывается перечислением идентификаторов.

## Site-actions

Гейты маршрутов `publish/unpublish/hide/restore/schedule/unschedule` (посты и дайджесты) →
`admin_auth`; внутри `SitePublisher` и `DigestDesk` — отказ `site_not_allowed`, если владелец
материала не администратор. `allowed_publication_actions(..., site_allowed)` вычитает site-actions
для такого материала; сериализаторы вычисляют `site_allowed = owner == admin`. Счётчики
`test_auth_matrix.py` меняются в том же коммите, что гейты.

## Самолечение витрины

`_reconcile_persisted_data` переводит публичные дайджесты не-администратора в `unpublished`
(инвариант I-2) — на случай данных, записанных до появления отказа.
