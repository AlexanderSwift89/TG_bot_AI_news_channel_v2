"""What every search query carries, and what gate Q3 looks for in it (`docs/discovery/07-topic-policy.md` §5.3, §7.5).

- `SEARCH` -- the request of a v2 search. Gate Q3(e) as decision R-D30 reads it:
  a query needs its `period` window, `PERIOD_DAY` or `PERIOD_2_WEEKS`, and may
  be ordered by relevance -- a literal «ordered by time» would have dropped
  every query. The window binds search, `site:` and the catalogue alike
  (plan step 2.7). Gate Q4: the strict family filter by default (§7.5).
  `ru_only`: the Russian search type. The values are the Search API's own
  (proto `yandex/cloud/searchapi/v2/search_query.proto`) and go out as they are.
- `GNEWS_GATES` -- the gates a GNews query of v1 passes (R-D19): Q3(a)-(d) and
  Q6. A GNews query has no window, so Q3(e) does not apply to it.
- `PRIVATE_DATA_MARKERS` -- gate Q3(d): words that announce a private person's
  data in a query; the digits of a phone number or an e-mail address are
  patterns for the gate's code (step 1.4), not words. The same markers keep an
  input from leaving for a model (step 1.5).

The words of getting a material that gate Q3(a) looks for next to a name
from the registers are the intent group `material` of `dictionaries.py`: one
list for the gate and the dictionaries.
"""

SEARCH = {
    "window_required": True,
    "windows": ("PERIOD_DAY", "PERIOD_2_WEEKS"),
    "time_order_required": False,
    "family_mode": "FAMILY_MODE_STRICT",
    "ru_search_type": "SEARCH_TYPE_RU",
}

GNEWS_GATES = ("Q3a", "Q3b", "Q3c", "Q3d", "Q6")

PRIVATE_DATA_MARKERS = (
    "номер телефона",
    "номера телефона",
    "по номеру телефона",
    "домашний адрес",
    "домашнего адреса",
    "адрес проживания",
    "адреса проживания",
    "место жительства",
    "места жительства",
    "паспортные данные",
    "паспортных данных",
    "номер паспорта",
    "серия и номер паспорта",
    "по номеру паспорта",
    "снилс",
    "дата рождения",
    "даты рождения",
    "дату рождения",
    "пробить",
    "пробив",
    "phone number",
    "home address",
    "passport number",
    "passport details",
    "date of birth",
    "social security number",
)
