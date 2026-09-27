# Tasks: responsive-forms-v1

Замечание владельца OR-3, ветка `owner-remarks` (Р-П10), релиз R1. Шаги FORMS — из плана серии
(2026-09-27); предложение — коммит `docs(openspec): propose responsive-forms-v1`. CSS-шаги идут после
шагов TOPICS 4–6 (поле идентификатора темы убрано) и после формы лимита (FORMS 7).

Роли — по номерам `docs/platform/00-team-prompt.md` §5: 4 — системный аналитик и документация,
9 — frontend и сборка, 12 — SDET, 13 — QA. Коммиты — по одному на задачу, сообщение
`type(scope): фраза (Model)` и строка `Registry: OR-3`. Тесты пишутся вперёд: красные до правки.
После каждой правки статики — `python scripts/build_frontend.py --api-base-url https://api.example.test`;
`index.html` остаётся CRLF.

- [x] T1. FORMS 10 — `fix(ui)`: блок `@media (any-pointer: coarse), (max-width: 680px)` в конце
      `styles.css` (16 px во всех полях, включая селект размера страницы; `min-width: 0` и
      `text-align: start` у полей дат), блок `@media (pointer: coarse)` (44 px у кнопок, чипов и строки
      дат); прежний список 16 px из последнего блока 680 убирается. Гайд §7.1, §8, §9. Роль 9.
      Проверка: новый `tests/test_responsive_forms_ui.py` (каждое правило поля мельче 16 px повторено в
      блоке; цели 44 px; `viewport` без `user-scalable`/`maximum-scale`), `tests/test_floating_ui.py`.
- [x] T2. FORMS 11 — `feat(ui)`: ограничение высоты `100vh` → `100dvh` у каждого `.auth-dialog`; лист во
      весь экран на ≤ 680 px (порт `landing.css:556-571`); главное действие последним в разметке четырёх
      рядов `.auth-actions`. Гайд §7.8. Роль 9.
      Проверка: `tests/test_responsive_forms_ui.py` (порядок vh → dvh, лист, последняя кнопка ряда —
      `approve`), `tests/test_auth_password_toggle.py`, `tests/test_surface_ui.py`,
      `tests/test_generation_profile_ui.py`, `tests/test_landing_build.py`.
- [x] T3. FORMS 12 — `fix(ui)`: перенос длинных строк (`min-width: 0; overflow-wrap: anywhere`), поля
      дат строкой на ≤ 680 px, фильтр заявок в `.publish-time-unit`; гайд §8 приводится к коду. Роль 9.
      Проверка: `tests/test_responsive_forms_ui.py`, `tests/test_leads_console_ui.py`;
      `tests/test_share_ui.py`, `tests/test_sidebar_independent_scroll.py` не меняются.
- [x] T4. FORMS 13 — `docs`: пункт «Формы на матрице устройств» в
      `docs/deployment/05-acceptance-ui.ru.md` (§9a — матрица, нижняя граница и таблица результатов
      перенесены туда по плану серии; `design.md` объясняет, почему матрица такая, и ссылается на §9a),
      `CHANGELOG.md`, строка журнала реестра. Роль 4.
- [ ] T5. Стенд и устройства: проход по матрице `05-acceptance-ui.ru.md` §9a на стенде (эмуляция
      ширины, роли, диалоги с клавиатурой), затем реальные iPhone, iPad и Android; результаты — в
      таблице того же §9a. Роль 13 и владелец.
