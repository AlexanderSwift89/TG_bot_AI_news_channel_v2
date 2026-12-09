# Tasks: prompt-catalogue-v1

Шаги — `docs/discovery/stage2/plan.md` §3, волна 0. Шаг — один коммит со строкой
`Registry: DS-<шаг>`.

## Волна 0

- [x] DS-0.7a. `refactor`: снимок промптов → `app/prompts/`, `PromptSpec(name, version, system,
      build_user, schema)`. Текст побайтно прежний; строка в `docs/review/refactoring-log-stage1.1.md`.
      Роль 7; M. Проверка: новый снапшот-тест промптов.
- [x] DS-0.7b. `Edition` (03-1.1-08): издание владельца вместо констант ниши ИИ — персоны и рубрики в
      `app/content_generation.py` и `app/editorial_review.py`; `AI_DOMAIN_TERMS` и добор про ИИ остаются
      до DS-0b.2. Роль 7; M; после DS-0.7a. Проверка: снапшот — для ниши ИИ побайтно прежний; для
      другой ниши — без формулировок ниши ИИ.

      После ревью части 3 волны 0: описание ленты Дзена — из издания владельца
      (`feed_description_ru`).

## Выкладка

- [ ] DS-0.7b выложен через GitHub Actions после зелёных CI (3.11 и 3.13) и ruff; строка в
      `CHANGELOG.md`.
