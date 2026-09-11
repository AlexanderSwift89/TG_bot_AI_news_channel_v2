# Tasks: digest-editorial-corrections-v1

## 1. Сервис

- [x] 1.1 Вынести `_apply_digest_review(week_key, rounds)` из `review_weekly_digest_again`
      без записи события в журнал; `review_weekly_digest_again` вызывает его и пишет
      `review_digest`.
- [x] 1.2 Вынести `_apply_digest_cover(week_key, force=True)` из
      `regenerate_weekly_digest_image` без события; regenerate-image вызывает его
      и пишет `regenerate_digest_image`.
- [x] 1.3 Добавить `edit_weekly_digest` с семантикой `edit_draft`: дословный текст,
      отзыв рекомендаций, commit до review/cover, `200`+ошибки генерации, аудит
      `edit` с `draft_id=digest:{week_key}`, идемпотентность по `request_id`.
- [x] 1.4 Добавить `select_digest_cover`: связь только `owner_kind=digest` этой
      недели, pointer move, копирование prompt/provider, событие `select_image`.
      Проверка: сервисные тесты в `tests/test_digest_editing.py` и
      `tests/test_digest_cover_selection.py`.

## 2. API

- [x] 2.1 `POST /api/moderation/digests/{week_key}/edit` на `DraftEditRequest`,
      `moderator_auth`, ответ-зеркало daily плюс `week_key`/`item`.
- [x] 2.2 `POST /api/moderation/digests/{week_key}/select-image` на
      `SelectCoverRequest`; чужой `image_id` → 404.
- [x] 2.3 В `serialize_moderation_digest` убрать фильтр `edit`/`select_image` и
      отдать `text_guidance`, `image_guidance`, `image_prompt_override`,
      `image_prompt`, `image_prompt_source`, `manual_edit_*`.
      Проверка: HTTP-кейсы в тех же тестовых файлах; обновить
      `allowed_actions` в `tests/test_weekly_digest_regeneration.py`.

## 3. Консоль

- [x] 3.1 Вынести dirty-save daily в `createCorrectionEditor` в
      `app/static/index.html`; существующие `tests/test_draft_editing_ui.py`
      продолжают проходить.
- [x] 3.2 Разметка формы правок и `#digestCoverHistory` на вкладке дайджеста
      между generation и extra-cycles; отдельные id, ключи i18n `edit.*`.
- [x] 3.3 Подключить фабрику к дайджесту: dirty Save, локальное превью без
      `select-image`, persist на Save, image-only не ходит в `/edit`, flush
      перед Approve/Publish/Regenerate/regenerate-image/review, смена недели
      сбрасывает pending.
      Проверка: `tests/test_digest_editing_ui.py`, расширить
      `tests/test_weekly_digest_ui.py`.

## 4. Спеки и документация

- [x] 4.1 Снять исключение дайджеста из §4.2b, §4.7, §5.4f
      `openspec/specs/service-spec-v1.md` и
      `openspec/specs/stage_1/service-architecture/04-external-scenarios-and-api-contracts.md`.
- [x] 4.2 Обновить README, `docs/runbook-local.md`, `docs/runbook-local.ru.md`,
      `docs/manual-scenarios-checklist.md`,
      `docs/deployment/05-acceptance-ui.ru.md`: форма и галерея на вкладке
      дайджеста, ручной сценарий dirty-save.

## 5. Верификация

- [x] 5.1 Прогнать `pytest tests/test_digest_editing.py tests/test_digest_cover_selection.py tests/test_digest_editing_ui.py tests/test_draft_editing_ui.py tests/test_weekly_digest_regeneration.py tests/test_weekly_digest_ui.py tests/test_cover_binding.py tests/test_cover_selection.py tests/test_auth_matrix.py`.
- [x] 5.2 Убедиться, что change не трогает SLA, RU/EN-квоту, анти-дубли
      `source_links` и календарное правило будни/суббота/воскресенье.
      GitHub Actions подхватывает pytest; отдельный workflow и деплой в
      Yandex Cloud этим change не затрагиваются.
