# Tasks: headline-prefix-v1

- [x] T1. Скелет `render_structure_template()`: пост — `<Название рубрики>: <заголовок поста>`; дайджест — `Недельный дайджест: <название, выведенное из текстов постов недели>`. `HEADLINE_MAX_CHARS=120`.
- [x] T2. `_STRUCTURE` / `_NO_META`: префикс обязателен; запрещены «Тема дня» и копирование «Заголовок»; процесс сборки — мета, префикс рубрики — нет.
- [x] T3. `normalize_structure()` не режет первый блок с заглавным хвостом после двоеточия; зеркало `keepHeadline` в `app/static/index.html`.
- [x] T4. Промпты author / digest / editor / revision / translator; `ensure_prefixed_headline()` после review.
- [x] T5. Маркер дайджеста на одной строке; `digest_headline()` = первая строка целиком; `DIGEST_LEAD_LINES=1`; `build_title` до 140.
- [x] T6. Local headline и local digest в том же формате; перевод поста клеит `topic_label_en`.
- [x] T7. Тесты: `tests/test_headline_prefix.py`, правки `test_digest_title.py`, `test_post_structure.py`, `test_local_demo_content.py`, `test_bilingual_content.py`, `test_editorial_review.py`.
- [x] T8. Спека 4.3 / 4.9, README, оба runbook, чеклист (`Weekly digest:`).
