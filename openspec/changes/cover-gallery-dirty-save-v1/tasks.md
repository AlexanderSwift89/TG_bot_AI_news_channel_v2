# Tasks: cover-gallery-dirty-save-v1

## 1. Консоль: dirty-state

- [x] 1.1 Добавить `savedCoverImageId` / `pendingCoverImageId` и расширить `editFormIsDirty()`
      полями, обложкой и чекбоксами `editRunReview` / `editRegenerateImage`.
- [x] 1.2 Реализовать `syncEditSaveState()`: `disabled`, `aria-disabled`, `aria-busy`, `title`
      только у `editSaveBtn` и `editRevertBtn`. Вызывать из `updateActionButtons`.
- [x] 1.3 Повесить `input`/`change` на поля формы правок и чекбоксы.
      Проверка: `tests/test_draft_editing_ui.py` — Save/Revert завязаны на dirty-state.

## 2. Консоль: превью галереи

- [x] 2.1 Реализовать `previewCover(imageId)` и `applyDraftCover(url)`: клик по карточке
      меняет героя и бейджи без `select-image` и без `loadPendingDrafts`.
- [x] 2.2 Не затирать pending при redraw того же черновика; сбрасывать при смене `draft_id`.
- [x] 2.3 Стили и i18n: бейдж сохранённой и pending-обложки, кольцо выбора, клик по
      картинке. «Пересобрать обложку» и выбор кадра взаимоисключающие. Карточка не
      получает `role=button`, если внутри уже есть кнопка (нет вложенных interactive).
      У сохранённой обложки при pending-превью остаётся `Сделать обложкой`, чтобы
      вернуть её с клавиатуры.
- [x] 2.4 `bindCoverFallback` на `#draftCover` не оставляет героя скрытым после смены `src`.
      Проверка: галерея зовёт `previewCover`, а не сразу `select-image`.

## 3. Консоль: persist

- [x] 3.1 `saveDraftEdits`: при pending ≠ saved вызвать `select-image`; image-only не
      уходит в `edit.nothingToSave`; после успеха кнопка inactive.
- [x] 3.2 `persistPendingCover()` перед Approve / Publish / Regenerate /
      regenerate_image / regenerate_translation на том же черновике.
- [x] 3.3 `revertDraftEdits` возвращает и поля, и сохранённую обложку.
      Проверка: `saveDraftEdits` содержит `select-image` для pending-обложки.

## 4. Спеки, документация, тесты

- [x] 4.1 Обновить `openspec/specs/service-spec-v1.md` (WHEN/THEN dirty Save и превью).
- [x] 4.2 Обновить §A5c в `openspec/specs/stage_1/service-architecture/03-mod-moderator-user.md`.
- [x] 4.3 Обновить `docs/runbook-local.ru.md` и `docs/runbook-local.md` §7.9a и §7.9b.
- [x] 4.4 Обновить `docs/manual-scenarios-checklist.md` пункты 2 и 2a,
      mockup `web-mockup-stage1` и §5.4h API-контракта.
- [x] 4.5 Расширить `tests/test_draft_editing_ui.py`; серверные
      `tests/test_cover_selection.py` не менять.
- [x] 4.6 Прогнать `pytest tests/test_draft_editing_ui.py tests/test_cover_selection.py`.
      CI GitHub Actions подхватывает pytest без отдельного workflow: новых маршрутов нет,
      деплой в Yandex Cloud этим change не затрагивается.

## 5. Крайние случаи (вне scope кода, регрессия не ломает)

- [x] 5.1 Убедиться, что change не трогает SLA, анти-дубли `source_links` и недельный дайджест:
      галереи на карточке дайджеста по-прежнему нет.
