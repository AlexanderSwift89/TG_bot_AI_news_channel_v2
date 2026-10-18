"""What the top-up of «Собрать черновик дня» costs at most, said before the click (step DS-4.3).

Decision R-D48 (`docs/discovery/stage2/00-registry.md`): the platform will take
a commission and nothing else, so the moderator sees the price of a paid step
before it is taken. «Собрать черновик дня» of a day of `live` without a pool
first runs the quick search of R-D13 (`DayRuns.top_up`), paid by the owner
(plan §2.6); the desk shows «до N ₽» and who pays (`DiscoveryDesk.day_view`).

N is an upper bound, as the rebuild of a catalogue says it (clarification
U-17): every request the top-up may make by the code's own caps, each at the
dearest of the rates in force from now on (`catalog.dearest_cost`: every
billing window of its pair, every rate typed for a later moment), in roubles
by the administrator's dollar rate. A model is sent a token for every
`CHARS_PER_TOKEN` characters at most -- DeepSeek and AI Studio read some three
characters of Russian and four of English a token. The calls:

- the five synchronous queries of the plan (`TOP_UP_QUERIES`, `web-sync`);
- the plan of the brief's version as a rebuild counts it -- the model's answer
  and one retry, three Wordstat requests --, although a plan the day's run
  already made is not paid for again;
- the vectors: every result of the five queries as «title. lead», the brief's
  facets and the plan's `hyde_texts`, the titles the owner published in the
  days of novelty -- a cached vector is not paid for again either;
- the grades: K and its slack, every card asked twice -- its packet and the
  one repeat of a short answer -- and the reverse pass that one run in ten
  takes, each packet of `batch` cards at the longest a card is shown, with the
  owner's brief, and the longest answer allowed;
- the pairs of the grey zone: one packet of ten pairs.

A price that cannot be said -- a pair without a rate, dollars without the
administrator's rate (U-2) -- is `None`, and the desk says so. Nothing here
reaches a network; the rates and the novelty's titles are read under
`db.lock`, one statement at a time.
"""

from __future__ import annotations

import math
from datetime import datetime
from decimal import ROUND_CEILING, Decimal
from typing import TYPE_CHECKING

from app.budget import BUDGET_FX_SETTING_KEY, parse_fx
from app.discovery import ranking as rk
from app.discovery.brief import NICHE_SLUG, BriefVersion
from app.discovery.catalog import PLAN_INPUT_TOKENS, dearest_cost
from app.discovery.embeddings import TITLE_MAX_CHARS as EMBED_TITLE_CHARS
from app.discovery.embeddings import load_choice, prepare_text
from app.discovery.planner import PLAN_ATTEMPTS, PLAN_MAX_TOKENS, WORDSTAT_PER_VERSION, topic_view
from app.discovery.runs import TOP_UP_GROUPS, TOP_UP_QUERIES
from app.discovery.scoring import ASKS, GRADE_SLACK, GRADES_MAX_TOKENS, PAIR_CALLS, PAIR_LEAD_CHARS, PAIRS_MAX_TOKENS, grading_brief
from app.discovery.search_client import DEFAULT_DOCS_IN_GROUP, MODEL_SYNC, MODEL_WORDSTAT_TOP, PROVIDER
from app.discovery.store import LEAD_MAX_CHARS as EMBED_LEAD_CHARS
from app.prompts.grades import CANDIDATE_GRADES, PAIRS_MAX, STORY_PAIRS
from app.prompts.plan import HYDE_MAX_CHARS, HYDE_TEXTS
from app.time_utils import utc_now_naive
from app.usage_tracking import STATUS_OK, UsageRecord

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.service import AINewsService

# Characters of a prompt to a token, at the fewest: the bound's assumption.
CHARS_PER_TOKEN = 2
# A card at its longest as the grades show it (`ranking.prompt_card`), and
# the moments the prompt names, at the length they are written.
_LONGEST_CARD = {
    "id": "a" * 4,
    "title": "x" * rk.TITLE_CHARS,
    "site": "x" * rk.SITE_CHARS,
    "date": "2026-01-01T00:00",
    "language": "ru",
    "lead": "x" * rk.LEAD_CHARS,
}
_MOMENT = "2026-01-01T00:00"
_MARK = "0" * 8


def _tokens(chars: int) -> int:
    return math.ceil(chars / CHARS_PER_TOKEN)


def _ceil_kopecks(micros: int) -> int:
    return int((Decimal(micros) / 10_000).to_integral_value(ROUND_CEILING)) * 10_000


def _call(provider: str, model: str, **counts: int) -> UsageRecord:
    return UsageRecord(call_id="", kind="", provider=provider, model=model, status=STATUS_OK, **counts)


def top_up_price(
    service: AINewsService, owner: str, slug: str, basis: BriefVersion, post_date: str, *, now: datetime | None = None
) -> int | None:
    """What a top-up of the owner's day costs at most, in micro-roubles to the kopeck up; `None` when it cannot be said."""

    moment = now or utc_now_naive()
    settings = service.settings
    db = service.db
    params = rk.load_params(db)
    selection = rk.selection_for(
        rk.load_profile(db, owner),
        basis.brief,
        conditions=basis.conditions,
        owner_ru_percent=service.editorial_for(owner).ru_percent,
        params=params,
    )
    niche = None if slug == NICHE_SLUG else service.briefs.last_allowed(owner, NICHE_SLUG)
    view = topic_view(basis, niche)
    chat = settings.discovery_llm_model
    calls: list[tuple[UsageRecord, int]] = [
        (_call(PROVIDER, MODEL_SYNC, units=TOP_UP_QUERIES), 1),
        (_call(PROVIDER, MODEL_WORDSTAT_TOP, units=WORDSTAT_PER_VERSION), 1),
        (_call("deepseek", chat, input_tokens=PLAN_INPUT_TOKENS, output_tokens=PLAN_MAX_TOKENS), PLAN_ATTEMPTS),
    ]

    # The vectors: the results, the facets and the plan's texts, the owner's published titles.
    choice = load_choice(db)
    # A query of the plan keeps the Search API's documents of a group (`SearchQuery`), the top-up its groups.
    results = TOP_UP_QUERIES * TOP_UP_GROUPS * DEFAULT_DOCS_IN_GROUP
    documents = results * (EMBED_TITLE_CHARS + 2 + EMBED_LEAD_CHARS) + HYDE_TEXTS * HYDE_MAX_CHARS
    published = service.runs.scoring.published_sources(owner, post_date, params.novelty_days)
    documents += sum(len(prepare_text(title)) for _url, title in published)
    queries = sum(len(text) for pair in view.include for text in pair)
    queries += sum(len(text) for text in (view.label_ru, view.label_en, view.scope_ru, view.scope_en, *view.exclude))
    calls.append((_call(choice.provider, choice.doc_model, input_tokens=_tokens(documents)), 1))
    calls.append((_call(choice.provider, choice.query_model, input_tokens=_tokens(queries)), 1))

    # The grades: every packet at its longest, as many as K, its slack, the repeats and the reverse pass may make.
    packet = len(CANDIDATE_GRADES.system()) + len(
        CANDIDATE_GRADES.build_user(
            brief=grading_brief(view), cards=[_LONGEST_CARD] * params.batch, mark=_MARK, window_hours=rk.WIDEST_WINDOW_HOURS,
            now=_MOMENT,
        )
    )
    packets = 2 * ASKS * math.ceil((selection.grade_count + GRADE_SLACK * params.batch) / params.batch)
    calls.append((_call("deepseek", chat, input_tokens=_tokens(packet), output_tokens=GRADES_MAX_TOKENS), packets))
    short_card = {**_LONGEST_CARD, "lead": "x" * PAIR_LEAD_CHARS}
    pairs = len(STORY_PAIRS.system()) + len(
        STORY_PAIRS.build_user(pairs=[{"id": "p00", "a": short_card, "b": short_card}] * PAIRS_MAX, mark=_MARK)
    )
    calls.append((_call("deepseek", chat, input_tokens=_tokens(pairs), output_tokens=PAIRS_MAX_TOKENS), PAIR_CALLS))

    with db.lock:
        fx = parse_fx(db.read_runtime_setting(BUDGET_FX_SETTING_KEY))
        listed = {provider: db.list_usage_rates(provider) for provider in {call.provider for call, _times in calls}}
    total = 0
    for call, times in calls:
        dearest = dearest_cost(call, listed[call.provider], moment, fx)
        if dearest is None:
            return None
        total += dearest * times
    return _ceil_kopecks(total)
