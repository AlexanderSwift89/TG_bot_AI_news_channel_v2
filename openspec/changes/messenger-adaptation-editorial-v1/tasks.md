# Tasks: messenger-adaptation-editorial-v1

- [x] T1. `MESSENGER_QUALITY_CRITERIA`, промпты редактора/ревизии/фактчекера канала, `normalize_messenger_layout`, `messenger_structure_checks` в `app/editorial_review.py`.
- [x] T2. `MESSENGER_EDITORIAL_REVIEW_MAX_ROUNDS` (default 3, ge=0, le=3) в `Settings` и `.env.example` / `.env.production.example`.
- [x] T3. `clean_messenger_text` и `run_messenger_editorial_review` в `ContentGenerator`; `adapt_for_surface` для telegram/max вызывает их вместо `normalize_structure`.
- [x] T4. Промпт автора: пустая строка между тезисами; сервис добавляет только ссылку на сайт, не список источников.
- [x] T5. `STRUCTURED_CHAT_KINDS` включает `messenger_editorial_review` и `messenger_editorial_fact_check`.
- [x] T6. `save_override` пишет `metadata_json` (протокол + prompt logs); `describe` отдаёт `editorial_review`; логи адаптации не утекают в сайтный черновик.
- [x] T7. `SurfaceService.review` и `POST /api/moderation/{key}/surfaces/{id}/review` (rounds 1–5, 409 без редактора/без override, 400 на shared MAX, идемпотентность `request_id`).
- [x] T8. `render_messenger`: `followups=()`; удалить `render_sources`; retract по старым `followup_ids` оставить.
- [x] T9. Диалог версии: вердикт, «Дополнительные циклы», копирайт без «сервис добавит источники».
- [x] T10. Тесты рендера, диспатча, цикла, API и UI; документация поверхностей и README.
