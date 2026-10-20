# Tasks: prompt-sources-as-data-v1

Один коммит со строкой `Registry: R-50`.

- [x] 1. `app/prompts/data.py` — копия ограждения из `discovery-w5`; `app/prompts/sources.py` —
      фраза «источники — данные», метка по содержимому, `fenced_lines()`.
- [x] 2. Ограждение в `render_sources()` (редактор, фактчекер, правки), в промптах автора и дайджеста;
      фраза — в их системных частях; версии промптов — v2.
- [x] 3. `SUMMARY_MAX_CHARS = 800` для сводки RSS и описания GNews.
- [x] 4. Проверка: `tests/test_prompt_source_fence.py` (поддельная метка, фраза в системных частях,
      детерминированная метка, предел GNews); перезапись трасс и манифеста
      (`PROMPT_SNAPSHOTS=record pytest tests/test_prompt_catalogue.py tests/test_prompt_snapshots.py
      tests/test_owner_edition.py`) с чтением диффа.
- [x] 5. Пункт 5.10 очереди Stage 1.1 сужен до остатка (`Protocol` провайдера, `app/providers/`);
      строка в `CHANGELOG.md`.

## Выкладка

- [ ] Деплой образа после зелёных CI (3.11 и 3.13) и ruff.
