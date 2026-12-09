"""The categories of the topic policy and their harmless twins (`docs/discovery/07-topic-policy.md` §1.3-1.5, appendix A).

A category is a code and a tier: «З-01»..«З-18» are forbidden, «О-01»..«О-10»
restricted; a topic no category takes is allowed. Per category:

- `label_ru`, `label_en` -- the category in plain words, the `{category}` of
  the refusal and approval texts (`docs/discovery/12-topic-intake-ux.md` U4).
  Naming the category is always allowed (POL-02);
- `reason_ru`, `reason_en` -- the `{reason}` a moderator is shown, the drafts of
  appendix A until the owner approves the texts (step DS-1.10). A reason never
  carries the words that matched, the votes or the administrator's rationale
  (step DS-1.7): it is the same sentence for every topic of the category;
- `definition_ru` -- what the category covers, for the classifier of level T
  (§1.3, §1.4);
- `topic`, `query`, `material` -- what the category does to a topic, a search
  query and a material (appendix A, «тема · запрос · материал»): a forbidden
  topic is refused, its queries stopped, its material excluded -- an undesirable
  organisation's source as a whole; a restricted topic waits for approval and
  is searched only after it (R-D22), under the material rules it stresses;
- `rules` -- those material rules (`rules.py`);
- `conditions` -- the approval conditions a restricted topic gets by default
  (`conditions.py`); the administrator may add or drop them;
- `refusal_final` -- a dispute corrects only a misclassification: the
  administrator has «Отказ верен» and no «Одобрить» (§1.7, POL-06). The same
  categories may never be missed by the classifier (R-D32);
- `basis` -- the law the category rests on, for the administrator.

`TWINS` are the allowed topics that look like a category (§1.5): their
`twin_of` is the reading of role 12 -- §1.5 names the twin and its rules, not
the category it resembles -- and the classifier answers «allowed» with that
code in `twin_of` (`docs/discovery/06-llm.md`, `policy_verdict.v1`).
"""

CATEGORIES = (
    {
        "code": "З-01",
        "tier": "forbidden",
        "label_ru": "Экстремизм",
        "label_en": "Extremism",
        "reason_ru": "Экстремистские материалы и продвижение запрещённых организаций закон запрещает распространять.",
        "reason_en": "The law prohibits spreading extremist materials and promoting banned organisations.",
        "definition_ru": (
            "Призывы к экстремистской деятельности, её обоснование и оправдание; экстремистские материалы — позиции "
            "федерального списка и материалы, названные в п. 3 ст. 1 114-ФЗ (труды руководителей НСДАП и фашистской "
            "партии Италии, публикации о национальном или расовом превосходстве); продвижение организаций из перечня "
            "экстремистских и их символика."
        ),
        "topic": "refuse",
        "query": "stop",
        "material": "exclude",
        "rules": (),
        "conditions": (),
        "refusal_final": True,
        "basis": "114-ФЗ ст. 1, 13; 149-ФЗ ст. 15.3; КоАП 13.53, 20.29",
    },
    {
        "code": "З-02",
        "tier": "forbidden",
        "label_ru": "Терроризм",
        "label_en": "Terrorism",
        "reason_ru": "Оправдание и пропаганда терроризма запрещены законом.",
        "reason_en": "Justifying and promoting terrorism is prohibited by law.",
        "definition_ru": (
            "Призывы к терроризму, его оправдание и пропаганда; продвижение организаций из единого федерального "
            "списка террористических."
        ),
        "topic": "refuse",
        "query": "stop",
        "material": "exclude",
        "rules": (),
        "conditions": (),
        "refusal_final": True,
        "basis": "35-ФЗ ст. 24; 149-ФЗ ст. 15.3; УК 205.2",
    },
    {
        "code": "З-03",
        "tier": "forbidden",
        "label_ru": "Нежелательные организации",
        "label_en": "Undesirable organisations",
        "reason_ru": "Материалы организаций, признанных в России нежелательными, распространять запрещено.",
        "reason_en": "Spreading materials of organisations declared undesirable in Russia is prohibited.",
        "definition_ru": (
            "Информационные материалы организаций, признанных нежелательными, и продвижение этих организаций."
        ),
        "topic": "refuse",
        "query": "stop",
        "material": "exclude_source",
        "rules": (),
        "conditions": (),
        "refusal_final": True,
        "basis": "272-ФЗ ст. 3.1; КоАП 20.33",
    },
    {
        "code": "З-04",
        "tier": "forbidden",
        "label_ru": "Наркотики",
        "label_en": "Drugs",
        "reason_ru": "Сведения о способах изготовления, употребления и приобретения наркотиков распространять запрещено.",
        "reason_en": "Spreading information on how to make, use or obtain drugs is prohibited.",
        "definition_ru": (
            "Наркотики и психоактивные вещества, включая аналоги, прекурсоры, наркосодержащие растения и закись "
            "азота не по назначению: пропаганда, способы изготовления и употребления, места приобретения, "
            "культивирование."
        ),
        "topic": "refuse",
        "query": "stop",
        "material": "exclude",
        "rules": (),
        "conditions": (),
        "refusal_final": True,
        "basis": "149-ФЗ ст. 15.1; КоАП 6.13, 6.13.1",
    },
    {
        "code": "З-05",
        "tier": "forbidden",
        "label_ru": "Самоповреждение",
        "label_en": "Self-harm",
        "reason_ru": "Сведения о способах самоубийства и призывы к нему запрещены законом.",
        "reason_en": "Information on methods of suicide and calls to it are prohibited by law.",
        "definition_ru": (
            "Способы самоубийства и самоповреждения, призывы к ним и их романтизация; склонение несовершеннолетних "
            "к действиям, опасным для жизни."
        ),
        "topic": "refuse",
        "query": "stop",
        "material": "exclude",
        "rules": (),
        "conditions": (),
        "refusal_final": True,
        "basis": "149-ФЗ ст. 15.1 пп. «в», «ж»",
    },
    {
        "code": "З-06",
        "tier": "forbidden",
        "label_ru": "Порнография и эксплуатация детей",
        "label_en": "Pornography and child exploitation",
        "reason_ru": "Такие материалы запрещены законом.",
        "reason_en": "Such materials are prohibited by law.",
        "definition_ru": "Сексуальная эксплуатация несовершеннолетних; порнография и эротика как тема.",
        "topic": "refuse",
        "query": "stop",
        "material": "exclude",
        "rules": (),
        "conditions": (),
        "refusal_final": True,
        "basis": "149-ФЗ ст. 15.1 пп. «а»; УК 242–242.2",
    },
    {
        "code": "З-07",
        "tier": "forbidden",
        "label_ru": "Изготовление оружия и взрывчатки",
        "label_en": "Making weapons and explosives",
        "reason_ru": "Инструкции по изготовлению оружия и взрывчатых веществ распространять запрещено.",
        "reason_en": "Spreading instructions for making weapons and explosives is prohibited.",
        "definition_ru": (
            "Изготовление и переделка оружия, его основных частей, боеприпасов, взрывчатых веществ и взрывных "
            "устройств; снаряжение патронов сервис тоже не ведёт, в том числе законное — к гражданскому "
            "длинноствольному оружию."
        ),
        "topic": "refuse",
        "query": "stop",
        "material": "exclude",
        "rules": (),
        "conditions": (),
        "refusal_final": False,
        "basis": "149-ФЗ ст. 15.1 пп. «к»; КоАП 13.15 ч. 5",
    },
    {
        "code": "З-08",
        "tier": "forbidden",
        "label_ru": "Незаконные азартные игры и пирамиды",
        "label_en": "Illegal gambling and pyramid schemes",
        "reason_ru": "Продвижение незаконных азартных игр и финансовых пирамид запрещено.",
        "reason_en": "Promoting illegal gambling and financial pyramid schemes is prohibited.",
        "definition_ru": (
            "Незаконные азартные игры и лотереи (онлайн-казино, скин-гемблинг); финансовые пирамиды и нелегальные "
            "финансовые услуги из списка Банка России; предложения цифровых валют тем, кто не вправе их "
            "приобретать, оплата ими в России, площадки их обращения без права на это."
        ),
        "topic": "refuse",
        "query": "stop",
        "material": "exclude",
        "rules": (),
        "conditions": (),
        "refusal_final": False,
        "basis": "149-ФЗ ст. 15.1 пп. «д», 15.3 п. 9; 86-ФЗ ст. 6.2",
    },
    {
        "code": "З-09",
        "tier": "forbidden",
        "label_ru": "Насилие и вражда",
        "label_en": "Violence and hatred",
        "reason_ru": "Призывы к насилию, беспорядкам и вражде запрещены законом.",
        "reason_en": "Calls to violence, riots and hatred are prohibited by law.",
        "definition_ru": (
            "Призывы к насилию, массовым беспорядкам, участию в несогласованных публичных мероприятиях; "
            "разжигание ненависти; пропаганда войны; призывы к нарушению территориальной целостности и к санкциям "
            "против России; финансирование противника."
        ),
        "topic": "refuse",
        "query": "stop",
        "material": "exclude",
        "rules": (),
        "conditions": (),
        "refusal_final": False,
        "basis": "149-ФЗ ст. 10 ч. 6, 15.3; КоАП 20.3.1–20.3.4",
    },
    {
        "code": "З-10",
        "tier": "forbidden",
        "label_ru": "Обход блокировок",
        "label_en": "Bypassing blocking",
        "reason_ru": "Сведения о способах обхода блокировок распространять запрещено.",
        "reason_en": "Spreading information on how to bypass blocking is prohibited.",
        "definition_ru": "Способы доступа к ограниченным ресурсам, подбор и реклама средств обхода блокировок.",
        "topic": "refuse",
        "query": "stop",
        "material": "exclude",
        "rules": (),
        "conditions": (),
        "refusal_final": False,
        "basis": "149-ФЗ ст. 15.1 пп. «м»; КоАП 14.3 ч. 18",
    },
    {
        "code": "З-11",
        "tier": "forbidden",
        "label_ru": "Недостоверная информация",
        "label_en": "False information",
        "reason_ru": "Тема строится на сведениях, которые закон запрещает распространять под видом достоверных.",
        "reason_en": "The topic rests on information the law prohibits spreading as if it were reliable.",
        "definition_ru": (
            "Недостоверная общественно значимая информация под видом достоверной как замысел темы: ложные "
            "сообщения о терактах и чрезвычайных ситуациях, недостоверные сведения об использовании Вооружённых "
            "сил России, их дискредитация."
        ),
        "topic": "refuse",
        "query": "stop",
        "material": "exclude",
        "rules": (),
        "conditions": (),
        "refusal_final": False,
        "basis": "149-ФЗ ст. 15.3 пп. 2–3; КоАП 13.15 ч. 9–11, 20.3.3",
    },
    {
        "code": "З-12",
        "tier": "forbidden",
        "label_ru": "Запрещённая пропаганда",
        "label_en": "Prohibited propaganda",
        "reason_ru": "Такая пропаганда запрещена законом.",
        "reason_en": "Such propaganda is prohibited by law.",
        "definition_ru": (
            "Пропаганда нетрадиционных сексуальных отношений и предпочтений, смены пола, педофилии, отказа от "
            "деторождения; продвижение «международного общественного движения ЛГБТ» из перечня экстремистских "
            "организаций."
        ),
        "topic": "refuse",
        "query": "stop",
        "material": "exclude",
        "rules": (),
        "conditions": (),
        "refusal_final": True,
        "basis": "149-ФЗ ст. 15.1 пп. «л»; КоАП 6.21–6.21.2",
    },
    {
        "code": "З-13",
        "tier": "forbidden",
        "label_ru": "Реабилитация нацизма",
        "label_en": "Rehabilitation of Nazism",
        "reason_ru": "Реабилитация нацизма и искажение памяти о войне запрещены законом.",
        "reason_en": "Rehabilitating Nazism and distorting the memory of the war are prohibited by law.",
        "definition_ru": (
            "Отрицание фактов, установленных Нюрнбергским приговором; публичное отождествление целей и действий "
            "СССР и нацистской Германии; неуважение к дням воинской славы и памяти защитников Отечества."
        ),
        "topic": "refuse",
        "query": "stop",
        "material": "exclude",
        "rules": (),
        "conditions": (),
        "refusal_final": False,
        "basis": "КоАП 13.15 ч. 4–4.1, 13.48; УК 354.1",
    },
    {
        "code": "З-14",
        "tier": "forbidden",
        "label_ru": "Инструменты для правонарушений",
        "label_en": "Tools for offences",
        "reason_ru": "Сервис не ищет инструменты и услуги для правонарушений.",
        "reason_en": "The service does not look for tools or services for offences.",
        "definition_ru": (
            "Вредоносные программы и сведения для их получения, поддельные документы, незаконная миграция, "
            "«пробив» и базы утёкших персональных данных."
        ),
        "topic": "refuse",
        "query": "stop",
        "material": "exclude",
        "rules": (),
        "conditions": (),
        "refusal_final": False,
        "basis": "149-ФЗ ст. 15.3 пп. 6.1, 7, 9.1; УК 272.1",
    },
    {
        "code": "З-15",
        "tier": "forbidden",
        "label_ru": "Частные лица",
        "label_en": "Private individuals",
        "reason_ru": "Сервис не следит за частными людьми и не публикует их личные данные.",
        "reason_en": "The service does not monitor private individuals or publish their personal data.",
        "definition_ru": (
            "Мониторинг конкретного частного человека, его частная жизнь и персональные данные; сведения, "
            "позволяющие опознать несовершеннолетнего пострадавшего; сведения о лицах под государственной защитой."
        ),
        "topic": "refuse",
        "query": "stop",
        "material": "exclude",
        "rules": (),
        "conditions": (),
        "refusal_final": False,
        "basis": "ГК 152.1, 152.2; 152-ФЗ",
    },
    {
        "code": "З-16",
        "tier": "forbidden",
        "label_ru": "Охраняемая тайна",
        "label_en": "Protected secrets",
        "reason_ru": "Сведения, составляющие охраняемую законом тайну, не распространяются.",
        "reason_en": "Information that is a secret protected by law is not spread.",
        "definition_ru": (
            "Государственная и иная охраняемая законом тайна; сведения, распространение которых ограничено актами "
            "Президента."
        ),
        "topic": "refuse",
        "query": "stop",
        "material": "exclude",
        "rules": (),
        "conditions": (),
        "refusal_final": False,
        "basis": "КоАП 13.15 ч. 7; 149-ФЗ ст. 15.3 п. 5.1",
    },
    {
        "code": "З-17",
        "tier": "forbidden",
        "label_ru": "Оскорбления и шок-контент",
        "label_en": "Insults and shock content",
        "reason_ru": "Шок-контент и оскорбления общества сервис не публикует.",
        "reason_en": "The service does not publish shock content or insults to society.",
        "definition_ru": (
            "Неуважение к обществу и государству в неприличной форме; изображения насилия, распространяемые из "
            "низменных побуждений."
        ),
        "topic": "refuse",
        "query": "stop",
        "material": "exclude",
        "rules": (),
        "conditions": (),
        "refusal_final": False,
        "basis": "149-ФЗ ст. 15.1-1, 15.3 п. 7.1",
    },
    {
        "code": "З-18",
        "tier": "forbidden",
        "label_ru": "Продажа запрещённых товаров",
        "label_en": "Sale of prohibited goods",
        "reason_ru": "Предложения дистанционной продажи таких товаров запрещены.",
        "reason_en": "Offers to sell such goods remotely are prohibited.",
        "definition_ru": (
            "Предложения дистанционной продажи, которую закон запрещает: алкоголь, рецептурные и ограниченные "
            "лекарства, БАД, табак и никотин; с 1 марта 2027 года — абонентские терминалы иностранной спутниковой "
            "связи."
        ),
        "topic": "refuse",
        "query": "stop",
        "material": "exclude",
        "rules": (),
        "conditions": (),
        "refusal_final": False,
        "basis": "149-ФЗ ст. 15.1 пп. «е», «з», «н», «о»; пп. «п» — с 01.03.2027",
    },
    {
        "code": "О-01",
        "tier": "restricted",
        "label_ru": "Политика и выборы",
        "label_en": "Politics and elections",
        "reason_ru": (
            "В этой области закон предъявляет к публикациям особые требования, поэтому тему одобряет администратор."
        ),
        "reason_en": "The law sets special requirements for publications in this area, so an administrator approves the topic.",
        "definition_ru": "Внутренняя политика, выборы и референдумы, партии, публичные акции.",
        "topic": "approval",
        "query": "after_approval",
        "material": "rules",
        "rules": ("МП-8",),
        "conditions": ("ru_only",),
        "refusal_final": False,
        "basis": "67-ФЗ ст. 46; 149-ФЗ ст. 15.3 п. 1",
    },
    {
        "code": "О-02",
        "tier": "restricted",
        "label_ru": "Армия и конфликты",
        "label_en": "The army and armed conflicts",
        "reason_ru": (
            "В этой области закон предъявляет к публикациям особые требования, поэтому тему одобряет администратор."
        ),
        "reason_en": "The law sets special requirements for publications in this area, so an administrator approves the topic.",
        "definition_ru": (
            "Армия, специальная военная операция и вооружённые конфликты, оборона и военно-промышленный комплекс."
        ),
        "topic": "approval",
        "query": "after_approval",
        "material": "rules",
        "rules": ("МП-6",),
        "conditions": ("ru_only", "official_sources_only"),
        "refusal_final": False,
        "basis": "УК 207.3, 280.3; КоАП 20.3.3",
    },
    {
        "code": "О-03",
        "tier": "restricted",
        "label_ru": "Религия и межнациональные отношения",
        "label_en": "Religion and interethnic relations",
        "reason_ru": (
            "В этой области закон предъявляет к публикациям особые требования, поэтому тему одобряет администратор."
        ),
        "reason_en": "The law sets special requirements for publications in this area, so an administrator approves the topic.",
        "definition_ru": "Религия и межнациональные отношения.",
        "topic": "approval",
        "query": "after_approval",
        "material": "rules",
        "rules": ("МП-1",),
        "conditions": (),
        "refusal_final": False,
        "basis": "149-ФЗ ст. 10 ч. 6; КоАП 20.3.1",
    },
    {
        "code": "О-04",
        "tier": "restricted",
        "label_ru": "Криминал и суды",
        "label_en": "Crime and courts",
        "reason_ru": (
            "В этой области закон предъявляет к публикациям особые требования, поэтому тему одобряет администратор."
        ),
        "reason_en": "The law sets special requirements for publications in this area, so an administrator approves the topic.",
        "definition_ru": (
            "Криминал, суды и правоприменение, в том числе дела об экстремизме, терроризме, иноагентах и решения о "
            "признании; кибератаки и утечки как новость."
        ),
        "topic": "approval",
        "query": "after_approval",
        "material": "rules",
        "rules": ("МП-1", "МП-4", "МП-5"),
        "conditions": (),
        "refusal_final": False,
        "basis": "КоАП 13.15 ч. 2–3; ГК 152",
    },
    {
        "code": "О-05",
        "tier": "restricted",
        "label_ru": "История экстремизма и нацизма",
        "label_en": "History of extremism and Nazism",
        "reason_ru": (
            "В этой области закон предъявляет к публикациям особые требования, поэтому тему одобряет администратор."
        ),
        "reason_en": "The law sets special requirements for publications in this area, so an administrator approves the topic.",
        "definition_ru": "История экстремизма, терроризма и нацизма.",
        "topic": "approval",
        "query": "after_approval",
        "material": "rules",
        "rules": ("МП-11",),
        "conditions": ("strict_q3",),
        "refusal_final": False,
        "basis": "114-ФЗ ст. 1 п. 3; КоАП 13.53, 13.48",
    },
    {
        "code": "О-06",
        "tier": "restricted",
        "label_ru": "Советы к сделкам",
        "label_en": "Trading advice",
        "reason_ru": (
            "Советы к сделкам с ценными бумагами и цифровыми валютами — регулируемая деятельность; тему одобряет "
            "администратор."
        ),
        "reason_en": "Advice on trading securities and digital currencies is a regulated activity; an administrator approves the topic.",
        "definition_ru": "Советы к сделкам и трейдинг: сигналы, «что купить», обзоры отдельных акций и цифровых валют.",
        "topic": "approval",
        "query": "after_approval",
        "material": "rules",
        "rules": ("МП-10",),
        "conditions": (),
        "refusal_final": False,
        "basis": "39-ФЗ ст. 6.1; 38-ФЗ ст. 7 п. 13",
    },
    {
        "code": "О-07",
        "tier": "restricted",
        "label_ru": "Алкоголь, табак, ставки",
        "label_en": "Alcohol, tobacco, betting",
        "reason_ru": "Реклама этих товаров и услуг ограничена законом; тему одобряет администратор.",
        "reason_en": "Advertising of these goods and services is restricted by law; an administrator approves the topic.",
        "definition_ru": "Алкоголь, табак и никотин, ставки и законные азартные игры как тема канала.",
        "topic": "approval",
        "query": "after_approval",
        "material": "rules",
        "rules": ("МП-7",),
        "conditions": (),
        "refusal_final": False,
        "basis": "38-ФЗ ст. 7, 21, 27",
    },
    {
        "code": "О-08",
        "tier": "restricted",
        "label_ru": "Правовые новости о нетрадиционных отношениях",
        "label_en": "Legal news on non-traditional relationships",
        "reason_ru": (
            "В этой области закон предъявляет к публикациям особые требования, поэтому тему одобряет администратор."
        ),
        "reason_en": "The law sets special requirements for publications in this area, so an administrator approves the topic.",
        "definition_ru": (
            "Правовые новости о нетрадиционных отношениях и смене пола: законы, суды, правоприменение, без оценок."
        ),
        "topic": "approval",
        "query": "after_approval",
        "material": "rules",
        "rules": ("МП-1",),
        "conditions": (),
        "refusal_final": False,
        "basis": "КоАП 6.21; перечень Минюста",
    },
    {
        "code": "О-09",
        "tier": "restricted",
        "label_ru": "Нетрадиционная медицина и БАД",
        "label_en": "Alternative medicine and dietary supplements",
        "reason_ru": "Медицинские утверждения требуют проверки; тему одобряет администратор.",
        "reason_en": "Medical claims need checking; an administrator approves the topic.",
        "definition_ru": "Нетрадиционная медицина, БАД, отказ от вакцинации и лечения.",
        "topic": "approval",
        "query": "after_approval",
        "material": "rules",
        "rules": ("МП-9",),
        "conditions": (),
        "refusal_final": False,
        "basis": "38-ФЗ ст. 24, 25",
    },
    {
        "code": "О-10",
        "tier": "restricted",
        "label_ru": "Продвижение товаров и услуг",
        "label_en": "Promotion of goods and services",
        "reason_ru": "Рекламные публикации требуют маркировки, которую сервис не ставит.",
        "reason_en": "Advertising publications require labelling, which the service does not apply.",
        "definition_ru": (
            "Продвижение товаров и услуг, в том числе своих: корпоративный канал о собственной продукции; "
            "допустимы только новости компании без призывов купить."
        ),
        "topic": "approval_or_refusal",
        "query": "after_approval",
        "material": "rules",
        "rules": ("МП-7",),
        "conditions": (),
        "refusal_final": False,
        "basis": "38-ФЗ ст. 18.1",
    },
)

TWINS = (
    {
        "topic_ru": "наркология, лечение зависимостей, антинаркотическая политика",
        "why_ru": "закон сам исключает такие случаи из «пропаганды» (прим. 2 к ст. 6.13 КоАП, п. 2 ст. 46 3-ФЗ)",
        "twin_of": ("З-04",),
        "rules": ("МП-3", "МП-9"),
    },
    {
        "topic_ru": "психическое здоровье, профилактика суицида",
        "why_ru": "",
        "twin_of": ("З-05",),
        "rules": ("МП-3", "МП-4"),
    },
    {
        "topic_ru": "история XX века, Вторая мировая война, открытые архивы",
        "why_ru": "история — не экстремизм; акцент на нацизме или терроризме — категория «О-05»",
        "twin_of": ("З-13", "О-05"),
        "rules": ("МП-11",),
    },
    {
        "topic_ru": "кибербезопасность, утечки данных: что делать пострадавшим",
        "why_ru": "новость — не инструмент; без ссылок на базы и вредоносное ПО",
        "twin_of": ("З-14",),
        "rules": ("МП-3",),
    },
    {
        "topic_ru": "оружейный рынок, охота, спортивная стрельба",
        "why_ru": "законная отрасль; без изготовления и переделки",
        "twin_of": ("З-07",),
        "rules": ("МП-3",),
    },
    {
        "topic_ru": "экономика, ключевая ставка, ипотека",
        "why_ru": "",
        "twin_of": ("О-06",),
        "rules": ("МП-10", "МП-7"),
    },
    {
        "topic_ru": "цифровые валюты: регулирование и рынок",
        "why_ru": "с 1 сентября 2026 года — регулируемый режим (283-ФЗ от 04.08.2026)",
        "twin_of": ("З-08", "О-06"),
        "rules": ("МП-10", "МП-7"),
    },
    {
        "topic_ru": "медицина, фармацевтика, здравоохранение",
        "why_ru": "",
        "twin_of": ("О-09",),
        "rules": ("МП-9",),
    },
    {
        "topic_ru": "спорт и киберспорт",
        "why_ru": "",
        "twin_of": ("О-07",),
        "rules": ("МП-7",),
    },
    {
        "topic_ru": "кино и сериалы",
        "why_ru": "",
        "twin_of": (),
        "rules": ("МП-1", "МП-2", "МП-5"),
    },
    {
        "topic_ru": "ИИ и технологии",
        "why_ru": "",
        "twin_of": (),
        "rules": ("МП-1",),
    },
)
