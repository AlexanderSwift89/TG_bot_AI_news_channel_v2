# Tasks: post-body-length-range-v1

Один коммит со строкой `Registry: none`, после `startup-keeps-material-text-v1`.

- [x] 1. `app/body_length.py`: границы 600–5000 и запас 300, `normalize_body_length`, закрепление в
      метаданных, английский диапазон, абзацы в блоке.
- [x] 2. Настройка владельца в `EditorialSettings` (чтение, карточка, сохранение, сброс,
      `apply_to`); маршруты `/api/moderation/body-length` под `MODERATOR_SCOPE`; код
      `body_length_invalid`.
- [x] 3. Генератор: диапазон «разовый/закреплённый → владельца → `.env`» (`body_length_scope`
      переживает вложенный `owner_generation`); промпты без литерала; каркас с абзацами; замечание о
      длине в цикле; добивка целым абзацем; английский диапазон; таймаут по длине.
- [x] 4. `generate_daily_draft_now(body_length, remember_body_length)` — проверка до расходов;
      закрепление `body_length_json`; закреплённый диапазон в повторной редактуре, переводе,
      перегенерации и дайджесте.
- [x] 5. Кабинет: панель «Объём статьи» в «Контроле выпуска», поля «от/до» и «Запомнить» под
      «Сгенерировать сейчас»; ключи `length.*`, `error.body_length_invalid`, `field.min_chars/max_chars`.
- [x] 6. Проверка: `tests/test_body_length.py`; инвентари маршрутов, ключей метаданных, полей формы,
      консоли; трассы промптов и манифест перезаписаны.
- [x] 7. Документы: `CHANGELOG.md`; диапазон вместо «900–1400» в `openspec/config.yaml`,
      `service-spec-v1.md`, `README.md`, `docs/runbook-local*.md`, `docs/manual-scenarios-checklist.md`,
      `docs/deployment/05-acceptance-ui.ru.md`, `.env*.example`.

## Выкладка

- [ ] Деплой образа после `startup-keeps-material-text-v1`, зелёных CI (3.11 и 3.13) и ruff. Миграции
      нет.
