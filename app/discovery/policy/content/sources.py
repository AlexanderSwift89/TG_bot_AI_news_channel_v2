"""The sources the policy reads and the ones it never uses (`docs/discovery/07-topic-policy.md` §7).

- `REGISTERS` -- the registers of §7.1-7.2, by the code `policy_denylist` and
  `policy_names` file their entries under. `mandatory` is decision I-D11: a
  mandatory register with no successful synchronisation for 72 hours closes
  search, page loads and feed polls of v2. The FSB's list of terrorist
  organisations becomes mandatory only after role 12's decision at gate G-S3
  (its page did not open in stage 1). `feeds` -- what a register gives the
  policy: `names` (organisations and people, for the footnotes and gate Q3),
  `titles` (the federal list of materials, a ban only) and `domains` (level S).
  The undesirable and extremist organisations come without domains; their
  official sites are matched to them by hand (§7.1). `mark_kind` -- the
  footnote an entry calls for (§6); the texts of the footnotes live in
  `app/policy_marks.py`. The registers' addresses are the synchronisation
  client's (step 1.3b): a page that moves changes no policy.
  The Roskomnadzor register is not here: it has no bulk export for anyone but
  telecom operators, and its CAPTCHA is not bypassed (§7.1); gate Q7 and the
  search engine's own duty stand in for it.
- `EXCLUDED_PLATFORMS` -- social networks and user content are not sources of
  news (§7.4): unverifiable, full of private persons' data and of foreign
  agents' pages. §7.4 names the platforms; the other addresses of the same
  services -- `vk.ru`, `telegram.me`, `youtu.be`, `twitter.com`, the short
  domains of Facebook and Instagram -- are listed with them. A subdomain of a
  listed host is excluded with it (level S, step 2.3a).
- `PIRACY_MARKERS` -- the words of a pirate page in a search snippet (§7.4), a
  heuristic of level S beside the manual list `piracy`.
"""

REGISTERS = (
    {
        "code": "extremist_orgs",
        "title_ru": "Перечень организаций, признанных экстремистскими",
        "title_en": "List of organisations recognised as extremist",
        "authority": "Минюст России, 114-ФЗ ст. 9",
        "mandatory": True,
        "feeds": ("names", "domains"),
        "mark_kind": "extremist",
    },
    {
        "code": "extremist_materials",
        "title_ru": "Федеральный список экстремистских материалов",
        "title_en": "Federal list of extremist materials",
        "authority": "Минюст России, 114-ФЗ ст. 13",
        "mandatory": True,
        "feeds": ("titles", "domains"),
        "mark_kind": None,
    },
    {
        "code": "undesirable",
        "title_ru": "Перечень организаций, деятельность которых признана нежелательной",
        "title_en": "List of organisations whose activities are declared undesirable",
        "authority": "Минюст России по решениям Генеральной прокуратуры, 272-ФЗ ст. 3.1",
        "mandatory": True,
        "feeds": ("names", "domains"),
        "mark_kind": "undesirable",
    },
    {
        "code": "foreign_agents",
        "title_ru": "Реестр иностранных агентов",
        "title_en": "Register of foreign agents",
        "authority": "Минюст России, 255-ФЗ ст. 5",
        "mandatory": True,
        "feeds": ("names", "domains"),
        "mark_kind": "foreign_agent",
    },
    {
        "code": "cbr_warning",
        "title_ru": "Список компаний с выявленными признаками нелегальной деятельности на финансовом рынке",
        "title_en": "List of companies showing signs of illegal activity in the financial market",
        "authority": "Банк России",
        "mandatory": True,
        "feeds": ("domains",),
        "mark_kind": None,
    },
    {
        "code": "terrorist_orgs",
        "title_ru": "Единый федеральный список организаций, признанных террористическими",
        "title_en": "Unified federal list of organisations recognised as terrorist",
        "authority": "ФСБ России, 35-ФЗ ст. 24 ч. 5",
        "mandatory": False,
        "feeds": ("names",),
        "mark_kind": "terrorist",
    },
    {
        "code": "piracy",
        "title_ru": "Пиратские сайты",
        "title_en": "Piracy sites",
        "authority": "администратор сервиса",
        "mandatory": False,
        "feeds": ("domains",),
        "mark_kind": None,
    },
    {
        "code": "manual",
        "title_ru": "Ручной список администратора",
        "title_en": "The administrator's manual list",
        "authority": "администратор сервиса",
        "mandatory": False,
        "feeds": ("names", "domains"),
        "mark_kind": None,
    },
)

EXCLUDED_PLATFORMS = (
    "vk.com",
    "vk.ru",
    "ok.ru",
    "t.me",
    "telegram.me",
    "dzen.ru",
    "youtube.com",
    "youtu.be",
    "rutube.ru",
    "pikabu.ru",
    "livejournal.com",
    "x.com",
    "twitter.com",
    "facebook.com",
    "fb.com",
    "fb.me",
    "instagram.com",
    "instagr.am",
)

PIRACY_MARKERS = (
    "смотреть бесплатно",
    "смотреть онлайн бесплатно",
    "онлайн бесплатно",
    "бесплатно онлайн",
    "в хорошем качестве",
    "скачать торрент",
    "торрент*",
    "watch free",
    "watch online free",
    "free online",
    "torrent*",
)
