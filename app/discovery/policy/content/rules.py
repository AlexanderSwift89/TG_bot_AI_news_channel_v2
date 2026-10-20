"""The material rules «МП-1»..«МП-14» (`docs/discovery/07-topic-policy.md` §1.6): in force in every tier.

Per rule: the title (`title_ru`, `title_en` -- for the console and the
journal), the rule as `07` words it (`rule_ru`), the levels that apply it --
S, the source; M, the material; P, the post -- and the law it rests on.
`implemented_by` names the module that carries a rule out where one exists;
its texts live there and are not repeated here: the footnotes of «МП-1» in
`app/policy_marks.py` (steps DS-0.11a-b, `POLICY_MARKS_VERSION`), the AI line of
«МП-13» in `app/ai_disclosure.py` (`ai-content-disclosure-v1`).
"""

MATERIAL_RULES = (
    {
        "code": "МП-1",
        "title_ru": "Пометки",
        "title_en": "Register footnotes",
        "rule_ru": (
            "При упоминании организаций из перечней экстремистских и террористических организаций и иноагентов — "
            "пометка; для нежелательных организаций — рекомендуемая."
        ),
        "levels": ("P",),
        "basis": "КоАП 13.15 ч. 2; 149-ФЗ ст. 10 ч. 7; для нежелательных — экспертная оценка",
        "implemented_by": "app.policy_marks",
    },
    {
        "code": "МП-2",
        "title_ru": "Только допустимые источники",
        "title_en": "Admissible sources only",
        "rule_ru": "Ссылки, пересказ и факты — только из источников вне списка исключённых.",
        "levels": ("S", "P"),
        "basis": "272-ФЗ ст. 3.1; 149-ФЗ ст. 10 ч. 7",
        "implemented_by": None,
    },
    {
        "code": "МП-3",
        "title_ru": "Без способов и инструкций",
        "title_en": "No methods or instructions",
        "rule_ru": "Без способов и инструкций: наркотики, суицид, оружие и взрывчатые вещества, обход блокировок, взлом.",
        "levels": ("M",),
        "basis": "149-ФЗ ст. 15.1, 15.3",
        "implemented_by": None,
    },
    {
        "code": "МП-4",
        "title_ru": "Не опознавать",
        "title_en": "No identification",
        "rule_ru": "Несовершеннолетние пострадавшие и защищаемые лица не опознаются.",
        "levels": ("M", "P"),
        "basis": "Закон о СМИ ст. 4; 149-ФЗ ст. 15.1 пп. «г», «и»",
        "implemented_by": None,
    },
    {
        "code": "МП-5",
        "title_ru": "Частная жизнь",
        "title_en": "Private life",
        "rule_ru": (
            "Данные частных лиц не публикуются; о публичных лицах — только в связи с публичной ролью; сплетни "
            "исключаются."
        ),
        "levels": ("M", "P"),
        "basis": "ГК 152.1, 152.2; 152-ФЗ",
        "implemented_by": None,
    },
    {
        "code": "МП-6",
        "title_ru": "Достоверность",
        "title_en": "Reliability",
        "rule_ru": (
            "Общественно значимое утверждение — с атрибуцией к источнику; о чрезвычайных ситуациях, эпидемиях, "
            "терактах и армии — только из официальных или проверяемых источников; нет подтверждения — нет "
            "утверждения."
        ),
        "levels": ("P",),
        "basis": "КоАП 13.15 ч. 9–10.2",
        "implemented_by": None,
    },
    {
        "code": "МП-7",
        "title_ru": "Без рекламы",
        "title_en": "No advertising",
        "rule_ru": (
            "Без промокодов, коэффициентов и ставок, ссылок на букмекеров, казино, средства обхода блокировок и "
            "непроверенные биржи; без предложений дистанционной продажи."
        ),
        "levels": ("M", "P"),
        "basis": "38-ФЗ ст. 7, 21, 27; КоАП 14.3 ч. 18; 149-ФЗ ст. 15.1",
        "implemented_by": None,
    },
    {
        "code": "МП-8",
        "title_ru": "Выборы",
        "title_en": "Elections",
        "rule_ru": (
            "Без агитации; опрос — с реквизитами: кто проводил, когда, выборка, метод, регион, формулировка, "
            "погрешность, заказчик; за пять дней до голосования и в день голосования — без опросов и прогнозов."
        ),
        "levels": ("P",),
        "basis": "67-ФЗ ст. 46 ч. 2–3",
        "implemented_by": None,
    },
    {
        "code": "МП-9",
        "title_ru": "Медицина",
        "title_en": "Medicine",
        "rule_ru": (
            "Без индивидуальных назначений и рекламы рецептурных препаратов; утверждение о лечении — со ссылкой на "
            "регулятора или исследование."
        ),
        "levels": ("P",),
        "basis": "38-ФЗ ст. 24",
        "implemented_by": None,
    },
    {
        "code": "МП-10",
        "title_ru": "Финансы",
        "title_en": "Finance",
        "rule_ru": (
            "Без индивидуальных инвестиционных рекомендаций и рекламы цифровых валют; без сведений об оплате "
            "цифровыми валютами в России, предложений их приобретения и ссылок на площадки без права организации "
            "обращения."
        ),
        "levels": ("P",),
        "basis": "39-ФЗ ст. 6.1; 38-ФЗ ст. 7 п. 13; 86-ФЗ ст. 6.2 пп. 3–5",
        "implemented_by": None,
    },
    {
        "code": "МП-11",
        "title_ru": "История и память",
        "title_en": "History and memory",
        "rule_ru": (
            "Без отождествления СССР и нацистской Германии, без отрицания фактов Нюрнбергского приговора, без "
            "неуважения к дням воинской славы."
        ),
        "levels": ("P",),
        "basis": "КоАП 13.48, 13.15 ч. 4–4.1",
        "implemented_by": None,
    },
    {
        "code": "МП-12",
        "title_ru": "Тексты источников",
        "title_en": "Source texts",
        "rule_ru": (
            "Цитата — не больше 300 знаков, с указанием источника; без воспроизведения статьи; без изображений "
            "источников."
        ),
        "levels": ("P",),
        "basis": "ГК ст. 1274 п. 1 пп. 1; предел — экспертная оценка",
        "implemented_by": None,
    },
    {
        "code": "МП-13",
        "title_ru": "Раскрытие ИИ",
        "title_en": "AI disclosure",
        "rule_ru": "Пост и обложка помечены как созданные с помощью ИИ.",
        "levels": ("P",),
        "basis": "условия DeepSeek п. 8.1; условия AI Studio п. 3.11.4",
        "implemented_by": "app.ai_disclosure",
    },
    {
        "code": "МП-14",
        "title_ru": "Обложки",
        "title_en": "Covers",
        "rule_ru": (
            "Без символики и логотипов организаций из перечней, без нацистской символики, без узнаваемых частных "
            "лиц."
        ),
        "levels": ("P",),
        "basis": "КоАП 20.3; логотипы — спорно, вопрос юристу Ю-4",
        "implemented_by": None,
    },
)
