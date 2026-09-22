# Design: owner-console-v1

Визуальные правила — `docs/design/material-guide.ru.md`; гейты — `tests/test_frontend_gates.py`,
`tests/test_material_console_gates.py`.

## Селектор владельца

`<select id="ownerSelect" class="auth-input admin-only hidden">` в `sessionBar`; опции —
«Моя редакция» (`own`), «Все» (`all`), модераторы из `GET /api/admin/accounts` с ролью `moderator`
и статусом `active`. Состояние `ownerScope` в `localStorage`; `apiFetch` добавляет `owner=` только
к владельческим префиксам. Смена значения перезагружает активную вкладку теми же загрузчиками,
что и обычное обновление — новых путей загрузки не появляется.

## Кнопки и панели

Кнопки `publishBtn/unpublishBtn/hideBtn/restoreBtn/scheduleBtn/unscheduleBtn` и их аналоги у
дайджеста управляются `updateActionButtons` по `allowed_actions` — серверная сторона
(`site_allowed`) уже убирает site-actions для материала не-администратора, кабинет не дублирует
правило. С панелей `opsSurfacesPanel` и `surfaceAdminBox` снимается класс `admin-only`: их видит
модератор для своих поверхностей, список приходит уже отфильтрованным сервером.

## Бюджет и автовыпуск

Карточка `#usageBudgetCard` во вкладке «Расходы»: месяц, лимит, потрачено, остаток, предупреждение
о неконвертированных валютах и о курсе старше 30 дней. Администраторский блок (`admin-only`) — поле
лимита выбранного владельца и поле курса. Тумблер «Автовыпуск по расписанию» — в панели времени
публикации вкладки «Контроль выпуска», состояние из `publication_schedule().daily_schedule_enabled`.

## Один блок правок

Все изменения `app.js` собраны в блоке `// --- owner scope ---` — так последующее разделение
на ES-модули (F10) переносит его целиком. Литералы — только через `t()` (гейт словаря).
