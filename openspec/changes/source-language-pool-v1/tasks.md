# Tasks: source-language-pool-v1

- [x] T1. Readonly-аудит: в локальной SQLite нет 2026-09-03; 2026-09-02 — fallback с `available ru>0`. Dual GNews не берём в MVP.
- [x] T2. `_guess_language(text, url)`: кириллица или RU-хост (`habr.com`, `*.ru`, `*.su`, `.рф`).
- [x] T3. Двуязычные дефолтные `TOPIC_KEYWORDS` (особенно `robotics_and_hardware`); примеры `.env` и runbook.
- [x] T4. Metadata `feed_ru`/`feed_en`/`pool_ru`/`pool_en`/`selected_ru`/`selected_en` и строка Daily brief.
- [x] T5. Совет в UI тематик про стемы на обоих языках.
- [x] T6. Тесты `tests/test_source_language_pool.py`; регрессия `tests/test_language_quota.py` / `tests/test_llm_topic_selection.py`.
- [x] T7. Спека 4.1b / 4.4, runbook 7.11, чеклист quota (language JSON, не locale title).
