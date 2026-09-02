# Tasks: gigachat-source-quota-v1

- [x] T1. `parse_selected_indices()` / `coerce_selection_index()` в `app/content_generation.py`.
  - Результат: 1-based индексы из JSON, в том числе `1.0` и `"2"`, markdown-обёртка;
    `true`/`false` отбрасываются.
- [x] T2. Промпт `_select_indices_via_llm()`: `[ru]`/`[en]`, набор ближе к `limit`,
  не отбрасывать английские карточки.
- [x] T3. `_build_summary_prompt()` опирается на все перечисленные источники.
- [x] T4. `ContentGenerator.expand_topic_pool()` — language-aware merge LLM + keyword
  remainder, добор AI-доменом только до `topic_selection_min_items`.
- [x] T5. `AINewsService.ingest_and_prepare()` всегда вызывает merge до квоты и пишет
  `topic_selection_reason`.
- [x] T6. Тесты `tests/test_llm_topic_selection.py`: короткий RU-ответ GigaChat,
  перекос языка, грязный JSON, keyword fallback, тихий день без пауков.
- [x] T7. Регрессия `tests/test_source_relevance.py` и
  `tests/test_language_quota.py` (`test_the_quota_reaches_a_generated_post`).
- [x] T8. Документация: README, оба runbook, чеклист ручных сценариев,
  `openspec/config.yaml`, `service-spec-v1.md`.
- [x] T9. Единый путь `LLM_TEXT_PROVIDERS` / `_generate_via_llm`; тесты на обоих
  провайдерах и тождество `source_links` при одинаковых ответах модели.
