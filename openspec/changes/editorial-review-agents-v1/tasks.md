# Tasks: editorial-review-agents-v1

## Рубрика и разбор

- [x] T1. Создать `app/editorial_review.py` с `QUALITY_CRITERIA` (семь критериев) и `criteria_for(digest=)`, подменяющим `topic_relevance` на «Связность недели» для дайджеста.
      Проверка: `tests/test_editorial_review_criteria.py::test_the_digest_rubric_swaps_topic_relevance_for_week_coherence`.
- [x] T2. Добавить системные промпты редактора, фактчекера и автора-правщика и сборщики `build_editor_prompt` / `build_fact_check_prompt` / `build_revision_prompt`.
      Проверка: `::test_the_editor_prompt_carries_the_rubric_the_checks_and_the_sources`, `::test_the_revision_prompt_lists_the_issues_and_hides_advisory_notes`.
- [x] T3. Реализовать `parse_review()`, возвращающий `None` только когда ответ не содержит ни вердикта, ни оценок, ни замечаний.
      Причина: нечитаемое ревью не должно молча засчитываться как одобрение.
      Проверка: `::test_an_answer_without_any_review_is_unreadable`, `::test_unknown_criteria_and_severities_are_normalised_instead_of_crashing`.
- [x] T4. Реализовать `is_ready()`: вердикт модели плюс отсутствие блокеров плюс порог по сообщённым оценкам.
      Проверка: `::test_a_blocking_issue_overrides_the_models_own_approval`, `::test_scores_the_editor_omitted_are_not_treated_as_failures`.
- [x] T5. Реализовать `pick_best()` с порядком «одобренная → меньше блокеров → меньше major → выше средний балл → позднее».
      Проверка: `::test_pick_best_ranks_by_blockers_then_majors_then_score_then_round`.
- [x] T6. Реализовать `deterministic_checks()` — длина, Markdown-остатки, URL, число абзацев — и подавать их редактору как данность.
      Причина: длина это арифметика, а не суждение; посчитав её на Python, мы освобождаем внимание редактора для критериев, требующих чтения.
      Проверка: `::test_deterministic_checks_report_the_shortfall_in_characters`.
- [x] T7. Реализовать `parse_fact_check()`, разделяющий неподтверждённые утверждения (блокеры) и догадки модели (advisory).
      Проверка: `::test_fact_check_splits_unsupported_claims_from_advisory_doubts`.

## Цикл генерации

- [x] T8. Добавить `ContentGenerator.run_editorial_review()` и телеметрию `last_editorial_review`.
      Проверка: `tests/test_editorial_review.py::test_editor_approval_on_the_first_round_leaves_the_body_untouched`, `::test_editor_revision_request_produces_a_rewritten_body_approved_on_round_two`.
- [x] T9. Гарантировать, что цикл никогда не роняет генерацию: нечитаемый вердикт, пустая правка и молчащий провайдер возвращают вошедший текст и пишут причину.
      Проверка: `::test_unparsable_editor_answer_keeps_the_original_body_and_records_the_error`, `::test_an_empty_revision_keeps_the_reviewed_body`, `::test_review_never_fails_generation_when_the_provider_returns_nothing`.
- [x] T10. Отбрасывать непроверенную правку и фиксировать это в протоколе.
      Проверка: `::test_an_unreviewed_revision_is_dropped_rather_than_published`.
- [x] T11. Вызывать `_apply_fact_check()` только на первом раунде и только при задетом `grounding`.
      Проверка: `::test_fact_check_runs_only_when_the_editor_flags_grounding`, `::test_no_fact_check_when_the_editor_never_doubts_the_sourcing`.
- [x] T12. Встроить цикл в `generate_post()` **до** `enforce_body_length()`.
      Причина: иначе редактор оценивает текст, уже добитый `_LENGTH_FILLER`, и не имеет повода потребовать содержания.
      Проверка: `::test_short_body_is_expanded_by_the_author_instead_of_the_length_filler`.
- [x] T13. Встроить тот же цикл в `generate_weekly_digest()` до добавления `WEEKLY_DIGEST_HEADER`, передав опубликованные посты недели как источники.
      Проверка: `::test_weekly_digest_body_passes_through_the_same_review_loop`.
- [x] T14. Добавить `resolve_review_provider()` с откатом на провайдера автора и оставить правки за моделью автора.
      Проверка: `::test_the_review_provider_can_differ_from_the_author`, `::test_a_review_provider_without_credentials_falls_back_to_the_author`.
- [x] T15. Выходить из цикла до первого `_log_prompt` при локальном провайдере и при нуле раундов.
      Проверка: `::test_local_provider_skips_the_review_and_logs_no_extra_prompts`, `::test_zero_rounds_disables_the_loop_entirely`, `tests/test_local_demo_content.py` (набор `kind` не изменился).

## Логирование переписки

- [x] T16. Расширить `PromptLogEntry` полями `response` и `round`, сохранив сигнатуру `as_dict() -> dict[str, str]`.
- [x] T17. Заставить `_log_prompt()` возвращать запись, а `_complete_text()` — записывать в неё ответ или причину его отсутствия, оставив запись промпта до запроса.
      Проверка: `::test_prompt_logs_carry_the_agent_responses_and_round_numbers`, `::test_a_single_shot_call_logs_no_round_number`.
- [x] T18. Прокинуть `response` и `round` через `parse_prompt_logs()` в `moderation_api`.

## Сервис и API

- [x] T19. Добавить `editorial_review_metadata()` и записывать протокол в `ingest_and_prepare` и `build_weekly_digest`.
      Причина отдельного помощника: черновик без проверки не должен получать ни одного нового ключа метаданных.
      Проверка: `::test_the_draft_carries_the_review_protocol_and_the_dialogue_into_the_console`, `::test_a_local_draft_carries_no_review_metadata_at_all`.
- [x] T20. Очищать `EDITORIAL_REVIEW_METADATA_KEYS` при пересборке дайджеста, чтобы вердикт прошлой сборки не остался рядом с новым телом.
- [x] T21. Отдавать разобранное поле `editorial_review` в `serialize_draft`, `serialize_moderation_digest` и `_load_pipeline_status`.
- [x] T21a. Убедиться, что узкие пересборки (`regenerate_image`, `regenerate_translation`) сохраняют вердикт: они не трогают `body_ru`, значит проверка остаётся действительной.
      Проверка: `::test_regenerating_the_cover_keeps_the_review_verdict`, `::test_regenerating_the_translation_keeps_the_review_verdict`.
- [x] T21b. Убедиться, что пересборка дайджеста без проверки снимает прошлый вердикт.
      Проверка: `::test_a_digest_rebuild_without_a_review_drops_the_previous_verdict`.

## Конфигурация

- [x] T22. Добавить `EDITORIAL_REVIEW_ENABLED`, `EDITORIAL_REVIEW_MAX_ROUNDS` (`ge=0, le=3`), `EDITORIAL_REVIEW_MIN_SCORE`, `EDITORIAL_REVIEW_PROVIDER`, `EDITORIAL_FACT_CHECK_ENABLED` в `Settings`.
      Проверка: `::test_the_round_budget_is_capped_at_three`, `::test_a_round_budget_above_three_is_rejected_by_configuration`.
- [x] T23. Описать их в `.env.example` и `.env.production.example` с указанием стоимости раунда и аварийного выключателя.

## Интерфейс

- [x] T24. Показывать в карточке промпта номер раунда и ответ агента; не рисовать пустой блок ответа для черновиков, созданных до change.
      Проверка: `tests/test_editorial_review_ui.py::test_the_prompt_card_shows_the_round_number_and_the_agent_answer`, `::test_a_draft_without_recorded_responses_renders_no_empty_response_block`.
- [x] T25. Заменить захардкоженные литералы `system` / `user` / `(empty)` на ключи `prompts.*` и локализовать оставшиеся английские заглушки блока промптов.
      Проверка: `::test_the_prompt_card_labels_are_translated_instead_of_hardcoded`, `::test_the_remaining_prompt_empty_states_are_localised`.
- [x] T26. Добавить панель **Редакторская проверка** (`#editorialReviewBox`, `#digestEditorialReview`) над блоком промптов на обеих вкладках.
      Проверка: `::test_the_editorial_desk_and_the_digest_both_carry_a_quality_panel`, `::test_the_quality_panel_is_wired_into_the_draft_and_the_digest_views`.
- [x] T27. Добавить ключи `prompts.*` и `review.*` в оба словаря `I18N` с совпадающими плейсхолдерами.
      Проверка: `::test_both_editions_ship_the_prompt_and_review_dictionaries`, `::test_every_review_placeholder_has_a_matching_translation_variable`.

## Документация

- [x] T28. Раздел «Editorial review» в `README.md` и пункт 5 в «Core flow».
- [x] T29. Глава 6 «Редакторская проверка (мультиагентный цикл)» в `docs/deployment/04-content-providers.ru.md` с честной границей фактчека и пунктом чеклиста.
      Там же исправлено устаревшее утверждение «пост генерируется двумя запросами»: их пять, плюс раунды проверки.
- [x] T30. Дельта спецификации `specs/service-v1/spec.md`.
- [x] T31. Сценарий ручной приёмки «multi-agent editorial review and its agent dialogue» в `docs/manual-scenarios-checklist.md` (11 шагов, включая бюджет раундов, правило готовности, путь сбоя и аварийный выключатель).
- [x] T32. Раздел 7b «Проверка редакторской проверки» в `docs/runbook-local.ru.md` и `docs/runbook-local.md` с рабочими `curl`-командами для протокола и переписки агентов.
- [x] T33. Блок «Редакторская проверка» в перечне карточки черновика и два пункта чеклиста приёмки в `docs/deployment/05-acceptance-ui.ru.md`.

## Не сделано намеренно

- Ревью английского перевода: `body_en` выводится из уже проверенного русского тела.
- Автоотклонение черновика по итогам проверки: решение остаётся за модератором.
- Настройка рубрики из кабинета: критерии живут в коде рядом с промптами.
- Параметризация `temperature` для ролей: потребовала бы менять сигнатуру `_complete_text` во всех заглушках тестов ради недоказанного выигрыша.
