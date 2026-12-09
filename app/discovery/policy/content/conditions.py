"""The conditions an administrator approves a restricted topic with (`docs/discovery/07-topic-policy.md` §1.4, POL-04).

A condition is stored with the brief and executed by code, never by the
model: `ru_only` by the search request, `official_sources_only` by level S
before a page is loaded, `strict_q3` by gate Q3. A category names the
conditions it gets by default (`categories.py`): «О-01» `ru_only`; «О-02»
`ru_only` and `official_sources_only`; «О-05» `strict_q3`. The administrator
may add or drop them, and adds the topic's required exclusions to the brief
itself (B6), marked as the administrator's.

`no_web_search_agent` and `no_generative_answer`, which the draft schema of
the policy vote lists (`docs/discovery/06-llm.md` L5), are not conditions here:
v2 has neither an agent nor a generative answer (ADR-D01), so every topic meets
them by construction.
"""

APPROVAL_CONDITIONS = (
    {
        "code": "ru_only",
        "label_ru": "Только российская выдача",
        "label_en": "Russian search results only",
        "rule_ru": "Поиск по теме — только в российской выдаче, без выдачи yandex.com.",
        "levels": ("Q",),
    },
    {
        "code": "official_sources_only",
        "label_ru": "Только официальные источники",
        "label_en": "Official sources only",
        "rule_ru": (
            "Источники темы — только официальные: органы власти и их издания, которые администратор утвердил в "
            "брифе; остальные отбрасываются до загрузки страницы. Достаточность меры — вопрос юристу Ю-9."
        ),
        "levels": ("S",),
    },
    {
        "code": "strict_q3",
        "label_ru": "Строгая проверка запросов",
        "label_en": "Strict query check",
        "rule_ru": (
            "Слово получения материала — «скачать», «текст», «книга», «речь» и другие маркеры гейта Q3(а) — "
            "снимает запрос и без имени из перечней рядом."
        ),
        "levels": ("Q",),
    },
)
