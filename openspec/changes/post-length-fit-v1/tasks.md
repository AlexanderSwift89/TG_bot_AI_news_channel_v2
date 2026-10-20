# Tasks: post-length-fit-v1

Один коммит со строкой `Registry: none`, после `headline-title-case-v1`.

- [x] 1. Тесты-ожидания `tests/test_post_length_fit.py` на цифрах черновика 2026-10-19 (1765 против
      1493, обрезка 1793 → 1228) написаны до правки и падали на старом коде.
- [x] 2. `app/editorial_review.py`: критерий «Формат» без длины; `ReviewIssue.about_length`,
      `mark_length_remarks`; `ReviewCandidate.length_gap`, `length_gap`; `fit_to_max` и
      `cut_at_sentence`.
- [x] 3. `app/editorial_chain.py`: `pick_best_checked` — блокеры и `major` без длины, затем
      `length_gap`. Цикл каналов не меняется: его кандидаты без `length_gap` и замечаний о длине.
- [x] 4. `app/content_generation.py`: префикс рубрики до цикла (`headline_prefix`); замечания
      редактора о длине — заметки; `fit_body_length` и способ обрезки в протоколе. `app/digest_desk.py`
      передаёт префикс дайджеста.
- [x] 5. `app/body_length.py` `block_budget`; строка ориентира в промптах автора, дайджеста и правок
      (`render_block_budget`); строка редактора о длине. Версии промптов подняты, трассы и манифест
      перезаписаны.
- [x] 6. `CHANGELOG.md`, `README.md` (раздел «Editorial review»).

## Выкладка

- [ ] Деплой образа. Миграции нет.
- [ ] Оператору: «Контроль выпуска» администратора → «Объём статьи» 2500–3500.
