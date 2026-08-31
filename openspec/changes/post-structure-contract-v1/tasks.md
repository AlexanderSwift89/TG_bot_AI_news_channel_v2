# Tasks: post-structure-contract-v1

## Контракт разметки

- [x] T1. Ввести в `app/editorial_review.py` константы контракта: `CONCLUSION_HEADING`, `CONCLUSION_HEADING_EN`, `HEADLINE_MAX_CHARS`, `SUBHEADING_MAX_CHARS`, `PARAGRAPH_MAX_CHARS`, `MIN_SEMANTIC_BLOCKS`, `MAX_SEMANTIC_BLOCKS`.
      Причина: числа, которые цитируют промпты, проверки и нормализация, должны иметь одно определение.
- [x] T2. Реализовать `render_structure_template(digest=)` — скелет разметки блок в блок плюс правила, называющие разделители буквально.
      Проверка: `tests/test_post_structure.py::test_the_author_the_editor_and_the_reviser_receive_the_same_skeleton`, `::test_the_digest_skeleton_asks_for_week_wide_blocks_and_the_same_closing_line`.
- [x] T3. Встроить скелет в `_build_summary_prompt()`, `_build_digest_prompt()`, `build_editor_prompt()` и `build_revision_prompt()`.
      Причина: автор, правщик и редактор должны спорить об одном определении разметки, а не о трёх похожих.
      Проверка: `::test_the_author_the_editor_and_the_reviser_receive_the_same_skeleton`.

## Системные промпты

- [x] T4. Переписать `POST_SYSTEM_PROMPT` и `DIGEST_SYSTEM_PROMPT`: разметка как нумерованный контракт с числовыми границами вместо описания «пиши структурированно».
      Проверка: `::test_the_system_prompts_state_the_layout_the_template_repeats`.
- [x] T5. Дополнить `EDITOR_SYSTEM_PROMPT` требованием проверять вёрстку так же строго, как факты, с перечислением дефектов уровня blocker.
- [x] T6. Дополнить `REVISION_SYSTEM_PROMPT` требованием выпускать исправленную версию по тому же скелету.
- [x] T7. Дополнить `TRANSLATION_SYSTEM_PROMPT` и `_build_translation_prompt()` требованием сохранить разметку блок в блок и назвать финальный заголовок дословно.
      Проверка: `::test_the_translation_prompt_asks_for_the_layout_to_survive`.
- [x] T8. Переписать правило и блокер критерия `structure`: перечислить элементы разметки и назвать блокером склеенный подзаголовок и сплошное полотно.

## Измерение вёрстки

- [x] T9. Реализовать `analyze_structure()` и `StructureReport`: строка заголовка, строки-подзаголовки, позиция финального блока, самый длинный абзац.
      Проверка: `::test_a_well_formed_body_reports_a_headline_subheadings_and_a_conclusion`.
- [x] T10. Реализовать `structure_checks()` и добавить его результат в `deterministic_checks()` рядом с длиной и Markdown-остатками.
      Причина: вёрстка — арифметика по пустым строкам, и редактор не должен угадывать её так же, как не должен угадывать длину.
      Проверка: `::test_the_checks_name_a_missing_headline_and_a_missing_conclusion`, `::test_the_checks_call_out_a_paragraph_that_is_a_wall_of_text`, `::test_a_dangling_closing_heading_is_reported_as_missing_its_conclusion`, `::test_the_editor_checks_carry_the_layout_next_to_the_length`.

## Восстановление разметки

- [x] T11. Реализовать `normalize_structure()`: вынос финального заголовка из проглотившего его предложения, пункты списка отдельными блоками, отделение подзаголовка от приклеенного абзаца.
      Проверка: `::test_the_closing_heading_swallowed_by_the_previous_sentence_becomes_its_own_block`, `::test_list_items_become_blocks_instead_of_invisible_lines`, `::test_a_subheading_glued_to_its_own_paragraph_is_split_off`.
- [x] T12. Ограничить срабатывание: обычное употребление формулировки и короткое пояснение после двоеточия не трогаются.
      Проверка: `::test_the_same_words_inside_an_ordinary_clause_are_left_alone`, `::test_a_short_clause_after_a_colon_stays_one_sentence`.
- [x] T13. Обеспечить инварианты «соответствующее тело не меняется» и «повторный проход ничего не меняет».
      Проверка: `::test_a_body_that_already_follows_the_skeleton_passes_through_untouched`, `::test_normalisation_never_changes_the_characters_only_where_the_breaks_are`.
- [x] T14. Вызвать `normalize_structure()` внутри `clean_editorial_text()` и убрать удаление маркеров списка на месте.
      Причина: `clean_editorial_text()` — единственная точка, через которую проходит любое тело, поэтому инвариант «в базу не попадает несвёрстанное тело» получается без дублирования вызова.
      Проверка: `::test_cleaning_a_wall_of_text_answer_restores_the_blocks`.
- [x] T15. Привести локальный офлайн-генератор к тому же контракту: финальный заголовок отдельным блоком.
      Проверка: `::test_the_offline_writer_produces_a_body_that_satisfies_the_contract`.

## Интерфейс

- [x] T16. Повторить нормализацию в `app/static/index.html` как `normalizeDisplayStructure()` и вызвать её из `cleanDisplayText()`.
      Причина: тела, сохранённые до change, лежат полотном, а миграция ради вёрстки означала бы переписывание опубликованного текста.
      Проверка: `::test_the_console_repairs_the_same_layout_for_bodies_stored_before_the_contract`.
- [x] T17. Написать регулярные выражения зеркала без lookbehind.
      Причина: ошибка разбора регулярного выражения в старом браузере ломает не абзац, а весь скрипт страницы.

## Документация

- [x] T18. Добавить в `README.md` раздел «Post structure» и связать его с разделом «Editorial review».
- [x] T19. Обновить `docs/runbook-local.md` и `docs/runbook-local.ru.md`: ожидаемый вид локального демо описан через блоки, а не через «конкретную структуру».
- [x] T20. Оформить change `post-structure-contract-v1` (proposal, design, spec delta, tasks).

## Верификация

- [x] T21. Полный прогон `pytest`: существующие 288 тестов проходят без изменений, добавлено 22 теста контракта разметки.
