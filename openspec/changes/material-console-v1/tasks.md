# Tasks: material-console-v1

- [ ] T0. Гейт-тест множества `id` и ключей `data-i18n*` документа (`tests/test_material_console_gates.py`).
- [ ] T1. `docs/design/material-guide.ru.md`.
- [ ] T2. Слой токенов `--md-sys-*` в `styles.css`, прежние переменные — алиасы (нулевой визуальный дифф).
- [ ] T3. Классы компонентов Material в `styles.css`; фокус-кольцо ≥ 3:1.
- [ ] T4. `app/job_progress.py`: `JobProgress`, `JobRegistry`, `job_progress()`/`report_stage()`; отчёт из `_log_prompt`.
- [ ] T5. Обёртки `job_progress` в десках поста, дайджеста и адаптации.
- [ ] T6. `GET /api/moderation/jobs/active`, `GET /api/moderation/jobs/{kind}/{entity_key}`; тесты замков и матрицы auth.
- [ ] T7. Клиент: `createJobTracker`, общая полоса прогресса, точки показа, опрос с паузой в скрытой вкладке.
- [ ] T8. Виджет `md-expansion`, строки состояния, tooltip, снекбар; перенос разделов по карте.
- [ ] T9. Компоненты: кнопки, поля, switch, chips, вкладки, карточки, диалоги, верхняя панель.
- [ ] T10. Приёмка: скриншоты 375/768/1440 до/после, `05-acceptance-ui.ru.md`, `CHANGELOG.md`, реестр.
