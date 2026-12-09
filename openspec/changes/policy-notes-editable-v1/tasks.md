# Tasks: policy-notes-editable-v1

Замечание владельца OR-14 (`docs/platform/00-registry.md`, «Замечания владельца 2026-10-22»); решение
21 `openspec/specs/product-decisions.md`. Схема и данные не меняются; откат — образом и статикой
предыдущего коммита.

## Сервис

- [x] T1. Спека: proposal, design (D1–D7), дельта; решение 21; OR-14; `openspec validate --all`.
- [x] T2. Тесты-ожидания вперёд: правило «текст копии», вариант модератора в копиях статьи и канала,
      форма API, поля кабинета. Проверка: `tests/test_policy_notes.py`, `tests/test_policy_notes_ui.py`;
      пример поста 2026-10-22 — `tests/test_policy_marks.py`.
- [x] T3. `app/policy_marks.py`: упоминание — только текст копии, версия 3; вариант модератора
      (`edition_marks`, `copy_marks`, `apply_policy_notes`, `policy_notes_view`). Сайт, витрина,
      страницы `/news/{slug}` и `/digest/{key}`, `build_payload`. Проверка: `tests/test_policy_marks.py`,
      `tests/test_policy_notes.py`.
- [x] T4. API правки поста и дайджеста: `policy_notes_*`, `policy_notes_changed`, `policy_notes` в
      ответе и в элементах кабинета. Проверка: `tests/test_policy_notes.py`, `tests/test_api_shapes.py`.

## Кабинет

- [x] T5. Поля «Сноска под текстом (RU/EN)» в обеих формах, строка состояния, «Вернуть
      автоматическую», предпросмотр со сносками; словарь RU и EN; сборка фронтенда. Проверка:
      `tests/test_policy_notes_ui.py`, `tests/test_owner_console_ui.py`; стенд 2026-10-22 (офлайн-
      провайдеры, база в scratchpad): удаление, возврат, своя формулировка — лента и API совпадают с
      формой; 375 px без прокрутки вбок, шрифт поля 16 px.

## Документы

- [x] T6. `CHANGELOG.md`; канон `service-spec-v1.md` §4.2b; описание действия A5a
      (`03-mod-moderator-user.md`); `runbook-local.md` и `.ru.md` §7.9a; `07-surfaces.ru.md`; реестр OR-14;
      уточнение к Ю-3; отметки о решении 21 в POL-10 (`02-product.md`), DS-4.4b (`plan.md`) и
      `topic-policy-v1`.

## Выкладка и приёмка (владелец)

- [ ] T7. Деплой `main` (образ и статика) в будний день после поста в MAX. После деплоя: пост 2026-10-22
      на сайте — без сноски о Meta; пост, где Meta названа в тексте, — со сноской; в кабинете у такого
      поста поле «Сноска под текстом (RU)» заполнено. Приёмка — владелец.
