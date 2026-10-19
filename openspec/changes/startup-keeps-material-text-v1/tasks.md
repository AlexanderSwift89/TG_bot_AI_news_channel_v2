# Tasks: startup-keeps-material-text-v1

Один коммит со строкой `Registry: R-60`.

- [x] 1. Тест-ожидание `tests/test_startup_keeps_text.py` написан до правки и падал на ней: правленный
      черновик на 2500 знаков, короткая правка и длинный `body_en` в `post_drafts` и `published_posts`
      переживают `_reconcile_persisted_data()` и новый `AINewsService` на той же базе.
- [x] 2. Цикл `enforce_body_length` убран из `_reconcile_persisted_data`; причина — комментарием в коде.
- [x] 3. `tests/test_edge_cases.py`: «длина 900–1400» → «текст не изменился».
- [x] 4. Строка R-60 в реестре Stage 1.1, запись в `CHANGELOG.md` с предупреждением оператору об откате.

## Выкладка

- [ ] Выложить отдельным деплоем раньше `post-body-length-range-v1`.
