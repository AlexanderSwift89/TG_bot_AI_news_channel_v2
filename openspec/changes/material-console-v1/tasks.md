# Tasks: material-console-v1

- [x] T0. Гейт-тест множества `id` и ключей `data-i18n*` документа (`tests/test_material_console_gates.py`).
- [x] T1. `docs/design/material-guide.ru.md`.
- [x] T2. Слой токенов `--md-sys-*` в `styles.css`, прежние переменные — алиасы (нулевой визуальный дифф).
- [x] T3. Классы компонентов Material в `styles.css`; фокус-кольцо ≥ 3:1.
- [x] T4. `app/job_progress.py`: `JobProgress`, `JobRegistry`, `job_progress()`/`report_stage()`; отчёт из `_log_prompt`.
- [x] T5. Обёртки `job_progress` в десках поста, дайджеста и адаптации.
- [x] T6. `GET /api/moderation/jobs/active`, `GET /api/moderation/jobs/{kind}/{entity_key}`; тесты замков и матрицы auth.
- [x] T7. Клиент: `createJobTracker`, общая полоса прогресса, точки показа, опрос с паузой в скрытой вкладке.
- [x] T8. Виджет `md-expansion`, строки состояния, tooltip, снекбар; перенос разделов по карте.
- [x] T9. Компоненты: кнопки, поля, switch, chips, вкладки, карточки, диалоги, верхняя панель.
- [ ] T10. Приёмка: скриншоты 375/768/1440 до/после, `05-acceptance-ui.ru.md`, `CHANGELOG.md`, реестр.
