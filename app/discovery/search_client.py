"""The Search API client of Discovery v2: deferred and synchronous web search, and Wordstat (step DS-2.6).

A paid module (`PAID_MODULES` of `app/discovery/paid.py`). Every method that
reaches the transport opens with `require_billing(provider="yandexsearch",
model=...)`: outside `discovery_billing`, under a service lock, or for a pair
the ledger cannot price, the request is refused before it is built (I-D2,
I-D3, I-D8; the AST test of `tests/test_owner_billing.py` holds the first
statement). The client takes no lock of its own around the network: `db.lock`
for its rows, one statement at a time, and never the search file's.

**What was checked against the provider's own sources, 2026-10-12.** The pages
of aistudio.yandex.ru answer a robot with a captcha, so nothing here rests on
a retelling of them; `docs/discovery/04-retrieval.md` §1 has the history.

- The proto, `github.com/yandex-cloud/cloudapi`, master at `5978476`:
  - `yandex/cloud/searchapi/v2/search_service.proto` (last changed in
    `7b03fe9`, 2026-05-04): the deferred search is
    `WebSearchAsyncService.Search`, `POST /v2/web/searchAsync`, answering an
    `Operation` whose response is a `WebSearchResponse`; the synchronous one is
    `WebSearchService.Search`, `POST /v2/web/search`, answering the
    `WebSearchResponse` itself -- one field, `raw_data`, bytes. The request,
    `WebSearchRequest`: `query` (required), `sort_spec`, `group_spec`
    (`groups_on_page` 1-100, `docs_in_group` 1-3), `max_passages` 1-5,
    `region`, `l10n`, `folder_id` (up to 50), `response_format`, `user_agent`,
    `metadata`, and `period = 11`: `PERIOD_DAY`, `PERIOD_2_WEEKS`,
    `PERIOD_MONTH`, `PERIOD_ALL_TIME`. The time filter is `period`; the
    `resultsWithin` of the concepts page is in no proto.
  - `search_query.proto` (`d93b73f`, 2026-05-11): `SearchQuery` --
    `search_type` (required), `query_text` (required, up to 400), `family_mode`,
    `page`, `fix_typo_mode`.
  - `wordstat_service.proto` (`7b03fe9`): `GetTop` is
    `POST /v2/wordstat/topRequests` -- `phrase` (required, up to 400),
    `num_phrases` 1-2000, `regions`, `devices`, `folder_id` -- answering
    `total_count`, `results` and `associations` of `{phrase, count}`.
  - `yandex/cloud/operation/operation_service.proto` and `operation.proto`
    (`e4d92b0`, 2026-06-22): `GET /operations/{operation_id}`; an operation
    is `id`, `done`, and, once done, exactly one of `error`
    (`google.rpc.Status`) or `response`.
- The values of its enums are written by the proto's own names, here and in
  the query plan that takes them from here (`SEARCH_TYPE_*`, `FAMILY_MODE_*`,
  `FIX_TYPO_MODE_*`, `SORT_MODE_*`, `GROUP_MODE_*`, `PERIOD_*`; checked again
  2026-10-12 at master `5978476`).
- The JSON form is the proto's in lowerCamelCase, an int64 written as a string
  (`searchType`, `queryText`, `groupsOnPage`, `folderId`, `rawData`), as the
  REST reference in the sources of the documentation prints it
  (`github.com/yandex-cloud/docs`, snapshot `c0f85ec` of 2026-03-02:
  `en/search-api/api-ref/WebSearchAsync/search.md`, `WebSearch/search.md`,
  `Wordstat/getTop.md`); a done operation carries
  `"response": {"@type": "...WebSearchResponse", "rawData": "<Base64>"}`
  (`ru/search-api/operations/web-search.md`).
- The hosts: the registry of Yandex Cloud endpoints
  (`https://api.cloud.yandex.net/endpoints`) names
  `searchapi.api.cloud.yandex.net:443` and `operation.api.cloud.yandex.net:443`
  (`DISCOVERY_SEARCH_URL`, `DISCOVERY_OPERATION_URL`; the paths are the proto's).
- Authorisation (`en/search-api/api-ref/authentication.md`, the same snapshot):
  a service account's API key as `Authorization: Api-Key <key>`, the role
  `search-api.webSearch.user` on the folder, and that folder's id in `folderId`
  of every request body. The account is `signal-desk-discovery` (decision
  R-D37), whose key and folder the service already holds for the second voice
  of the policy -- `DISCOVERY_YANDEX_API_KEY`, `DISCOVERY_YANDEX_FOLDER_ID`: one
  account, one key with the scope `yc.search-api.execute` beside the AI ones
  (plan §6). Without the key or the folder no request is built
  (`not_configured`).
- The answer is XML (`ru/search-api/concepts/response.md`, the same snapshot):
  `yandexsearch/response` with `error code=...` (15 -- nothing was found),
  `found`, and `results/grouping/group/doc` -- `url`, `domain`, `title`,
  `headline`, `modtime`, `size`, `charset`, `passages/passage`,
  `properties/_PassagesType`, `properties/lang`, `mime-type`, `saved-copy-url`.
- The quotas (`ru/_includes/search-api-limits.md`, master): 10 000 synchronous
  requests an hour, 35 000 deferred, 10 a second each, 10 a second for the
  results of deferred ones; Wordstat 10 a second and 100 an hour; a deferred
  request takes five minutes at least, and its results are kept 12 hours; at
  most 250 results.

**The deferred mode and its one rule (I-D9).** The row of `discovery_operations`
is written in `submitting` *before* the request leaves, and the provider's
`id` goes into it the moment the answer comes: the ledger bills that moment
(ADR-D04 item 5). A row a restart finds without an `id` becomes `unknown` and is
never sent again -- the request may have been paid for, and a second one would
only pay twice; the reconciliation with the bill shows a lost one. The polls
come five minutes later, then every 60 seconds growing to 120 (`11` O4.1),
inside `discovery_billing(budget=False)` on the payer of the row (U-9), whatever
the switches of v2 say: they are the job's duty (ADR-D01 item 3). A done
operation is `ready` with its moment and its number of results; step 2.9 reads
its results (`read_results`) and closes it. A `late` one -- marked so at the
cutoff -- is polled until done and closed. The operation of a topic that may no
longer go out (I-D4) is polled only to be closed: its results are counted and
never read.

    submitting --(id in the answer)--> submitted --(done)--> ready --(read, step 2.9)--> closed
    submitting --(no answer, or no id in it; a restart)--> unknown        never sent again
    submitting --(connection never opened)--> failed                     the unit of the day goes back
    submitting --(`require_billing` refused it)--> failed                the same; the rest of the batch stays
    submitted --(the cutoff, step 2.9)--> late --(done)--> closed
    submitted --(error, 12 hours without results)--> failed
    submitted | late | ready --(topic no longer allowed)--> closed       results counted, never read

**Before a request leaves**, in this order, nothing of it sent on a refusal:
the key and the folder; the open paid context (`require_billing`); the owner's
effective mode -- `off` sends nothing new (`DiscoveryOff`); a run's request is
billed to the run's payer (I-D8); the mandatory registers are fresh (I-D11);
the topic may go out at this version of its brief and of the policy (gate Q1,
I-D4); gates Q3(a)-(e) and Q4 and the approval conditions `ru_only` and
`strict_q3`; the owner's day, reserved for every query of a plan that passed
its gates at once (I-D6, `app/discovery/limits.py`); then, request by request,
the breaker and the cloud's hour -- a request either of them stops gives its
unit back. A query a gate stops, or that the registers or the topic stop, is
journaled as `blocked` in `discovery_queries` -- the evidence that the gates
ran (`07` §5.4); a query sent is journaled as `sent` before it leaves, and as
`not_sent` once it certainly never left; the words are those of
`app/discovery/journal.py`. A query of the plan (step DS-2.7,
`PlannedQuery.search_query`) passes the same gates here as any other -- the
plan's step requires them at the client's entry --, and its one row carries
the plan's origin and kind beside the gates' answer (`plan`); the plan
journals only what its own gates stopped, which never comes here. The client
does not ask the ceilings of a run: the run does, before each of its paid
steps (step 2.9).

**Wordstat** -- `GetTop` for the plan of a brief's version (step DS-2.7; the
planner asks through `ClientWordstat`). The whole of a request's account is
here: the registers, gate Q1 at the versions, Q3(a)-(d) -- Wordstat has no
window and no family filter --, the owner's day (`wordstat`, R-D21), the
cloud's hour, the breaker, the journal row and the ledger row. Three requests
a version of the brief at most (`04` C3): the journal row is written `sent`
before the request by one conditional `INSERT` under `db.lock` that counts the
version's rows that may have reached the provider, so neither a restart nor a
second thread makes a fourth; a request that certainly never left becomes
`not_sent`, gives its unit back and does not count.

**Limiters and the breaker** belong to the process, as the quotas belong to the
cloud (`11` O4.4): 8 requests a second for each quota -- deferred submissions,
synchronous searches, the results of operations, Wordstat -- 28 000 deferred
and 8 000 synchronous requests an hour, 80 Wordstat requests an hour (R-D21);
80 % of each quota, the rest for the laboratory (risk R5). The breaker of web
search opens after 5 failures in a row or half the requests of 10 minutes
failed (10 at least), for 15 minutes, then lets one request try; Wordstat has
its own. A poll does not trip it: what was paid for is polled anyway.

**Reading** goes through `post_bytes`/`get_bytes` of `app.http_client.direct`
(no proxy whatever the environment says -- gate Q5; a verified certificate,
https only) with an explicit `max_bytes`. `rawData` is Base64 of XML, parsed by
`defusedxml` with every DTD refused; at most 250 documents; `saved-copy-url`
is never kept (gates Q5, Q7: another way to a page); each string is cut to a
bound; results on an excluded address pass gate Q6 before anybody reads them.

**The canary of `period`.** An unknown field of JSON may be refused or dropped
without a word (`04` §1.1): a search answer of `PERIOD_DAY` whose dated
documents are more than 5 % older than the window plus three hours says the
filter did not act. A `WARNING` with the numbers, and the tally in `report()`
for `/readyz` (step 3.9).

**The ledger.** One row per request, at the moment of the answer, its window
the provider's -- day or night by the Moscow clock (`billing_window`): a
deferred submission with an `id` is billed (`search_submit`, `web-async`); one
without, a synchronous one answered 429 or 5xx, a request that never reached
the provider, are `failed` without a price; a synchronous `200` is billed
(`search_sync`, `web-sync`), a Wordstat `200` too (`wordstat`, `wordstat-top`).
The model is the bare id (clarification U-8); `raw_usage_json` holds numbers and
ids only -- never the query, which would give the brief away; a run's row names
the run (`usage_owner`), whose ceiling sums them (`check_run_caps`).
"""

from __future__ import annotations

import base64
import binascii
import io
import json
import logging
import math
import re
import threading
import time
from collections import Counter, deque
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from xml.etree.ElementTree import Element, ParseError

from defusedxml import DefusedXmlException
from defusedxml import ElementTree as SafeElementTree

from app.discovery import limits, modes
from app.discovery.journal import (
    CHANNEL_SEARCH_DEFERRED,
    CHANNEL_SEARCH_SYNC,
    CHANNEL_WORDSTAT,
    GATE_MODE_ENFORCE,
    KIND_QUERY,
    OUTCOME_BLOCKED,
    OUTCOME_NOT_SENT,
    OUTCOME_SENT,
    PURPOSE_CATALOG,
    PURPOSE_PLAN,
    PURPOSE_PREVIEW,
    PURPOSE_RUN,
)
from app.discovery.paid import BillingRefused, discovery_billing, require_billing
from app.discovery.policy.catalogue import TIER_FORBIDDEN, verdict_staleness
from app.discovery.policy.gates import (
    BLOCK,
    PASS,
    Q1,
    REASON_FORBIDDEN,
    REASON_NOT_APPROVED,
    REASON_NOT_CLASSIFIED,
    REASON_STALE_VERDICT,
    GateDecision,
    QueryDecision,
    QueryGates,
)
from app.discovery.policy.index import index_epoch, load_index
from app.http_client import InsecureAddress, ResponseTooLarge, direct
from app.time_utils import as_utc_naive, utc_now_naive
from app.usage_tracking import (
    KIND_SEARCH_SUBMIT,
    KIND_SEARCH_SYNC,
    KIND_WORDSTAT,
    STATUS_FAILED,
    STATUS_OK,
    UsageRecord,
    current_account,
    new_call_id,
    stamp_scope,
    usage_owner,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.service import AINewsService

logger = logging.getLogger(__name__)

# The ledger's pairs (ADR-D04, `BUILTIN_RATES` of `app/usage_pricing.py`).
PROVIDER = "yandexsearch"
MODEL_ASYNC = "web-async"
MODEL_SYNC = "web-sync"
MODEL_WORDSTAT_TOP = "wordstat-top"

# The paths of the proto (see the docstring); the hosts are settings.
PATH_SEARCH_ASYNC = "/v2/web/searchAsync"
PATH_SEARCH_SYNC = "/v2/web/search"
PATH_WORDSTAT_TOP = "/v2/wordstat/topRequests"
PATH_OPERATION = "/operations/"

# What a search is for: a day's run, a catalogue being built, a preview of a
# topic, the query plan of a brief's version (Wordstat). The words of the
# journal, `discovery_queries`, are `app/discovery/journal.py`'s.
PURPOSES = (PURPOSE_RUN, PURPOSE_CATALOG, PURPOSE_PREVIEW, PURPOSE_PLAN)

# The columns of a query's row of the journal, as this client writes them.
_JOURNAL_COLUMNS = (
    "created_at, kind, channel, purpose, account_id, topic_slug, brief_version, policy_version, run_id, "
    "query_text, params_json, gate_mode, gates_json, outcome"
)
# The Wordstat requests of a version of a brief that may have reached the
# provider: every row `sent` -- a request that certainly never left is
# `not_sent`, one stopped by a gate `blocked`. Its parameters: `_wordstat_key`.
_WORDSTAT_ASKED = (
    "SELECT COUNT(*) FROM discovery_queries WHERE kind = ? AND channel = ? AND outcome = ? "
    "AND account_id = ? AND topic_slug = ? AND brief_version = ?"
)

# The states of `discovery_operations` (the machine in the docstring).
STATE_SUBMITTING = "submitting"
STATE_SUBMITTED = "submitted"
STATE_READY = "ready"
STATE_LATE = "late"
STATE_CLOSED = "closed"
STATE_UNKNOWN = "unknown"
STATE_FAILED = "failed"
POLLED_STATES = (STATE_SUBMITTED, STATE_LATE)

# Why: the codes of refusals, of operations and of the trace -- never a query,
# a brief or an address (I-D12).
CODE_NOT_CONFIGURED = "not_configured"
CODE_REGISTERS_STALE = "registers_stale"
CODE_TOPIC_NOT_ALLOWED = "topic_not_allowed"
CODE_QUERY_BLOCKED = "query_blocked"
CODE_BREAKER_OPEN = "breaker_open"
CODE_HOURLY_LIMIT = "hourly_limit"
CODE_WORDSTAT_PER_BRIEF = "wordstat_per_brief"
CODE_NOT_SENT = "not_sent"
# `require_billing` stopped a request at its transport, before it was built
# (`paid.BillingRefused`): nothing left, and the next request would be refused
# the same way.
CODE_BILLING_REFUSED = "billing_refused"
CODE_NO_ANSWER = "no_answer"
CODE_NO_OPERATION_ID = "no_operation_id"
CODE_ID_NOT_RECORDED = "id_not_recorded"
CODE_RESTART_WITHOUT_ID = "restart_without_id"
CODE_EXPIRED = "expired"
CODE_OPERATION_ERROR = "operation_error"
CODE_SEARCH_ERROR = "search_error"
CODE_UNREADABLE = "results_unreadable"
CODE_LATE = "late"
CODE_CONSUMED = "consumed"

# The outcomes of one request of a batch of deferred ones (`Submission.outcome`).
SUBMITTED = "submitted"
BLOCKED = "blocked"
NOT_SENT = "not_sent"
UNKNOWN = "unknown"
FAILED = "failed"

# The values the proto knows, by its own names -- `SearchQuery.SearchType`,
# `.FamilyMode`, `.FixTypoMode` (`search_query.proto`), `SortSpec.SortMode`,
# `GroupSpec.GroupMode`, `WebSearchRequest.Period`, `.Localization`
# (`search_service.proto`). The query plan takes those it sets from here; the
# policy decides which of them may go out (gates Q3(e) and Q4).
SEARCH_TYPE_RU = "SEARCH_TYPE_RU"
SEARCH_TYPE_COM = "SEARCH_TYPE_COM"
SEARCH_TYPES = (SEARCH_TYPE_RU, "SEARCH_TYPE_TR", SEARCH_TYPE_COM, "SEARCH_TYPE_KK", "SEARCH_TYPE_BE", "SEARCH_TYPE_UZ")
PERIOD_DAY = "PERIOD_DAY"
PERIOD_2_WEEKS = "PERIOD_2_WEEKS"
PERIOD_MONTH = "PERIOD_MONTH"
PERIODS = (PERIOD_DAY, PERIOD_2_WEEKS, PERIOD_MONTH, "PERIOD_ALL_TIME")
FAMILY_MODE_STRICT = "FAMILY_MODE_STRICT"
FAMILY_MODES = (FAMILY_MODE_STRICT, "FAMILY_MODE_MODERATE", "FAMILY_MODE_NONE")
SORT_MODE_BY_RELEVANCE = "SORT_MODE_BY_RELEVANCE"
SORT_MODES = (SORT_MODE_BY_RELEVANCE, "SORT_MODE_BY_TIME")
GROUP_MODE_DEEP = "GROUP_MODE_DEEP"
GROUP_MODE_FLAT = "GROUP_MODE_FLAT"
GROUP_MODES = (GROUP_MODE_DEEP, GROUP_MODE_FLAT)
FIX_TYPO_MODE_ON = "FIX_TYPO_MODE_ON"
FIX_TYPO_MODE_OFF = "FIX_TYPO_MODE_OFF"
FIX_TYPO_MODES = (FIX_TYPO_MODE_ON, FIX_TYPO_MODE_OFF)
LOCALIZATIONS = ("LOCALIZATION_RU", "LOCALIZATION_UK", "LOCALIZATION_BE", "LOCALIZATION_KK", "LOCALIZATION_TR", "LOCALIZATION_EN")
QUERY_MAX_CHARS = 400
PHRASE_MAX_CHARS = 400
FOLDER_MAX_CHARS = 50
REGION_MAX_CHARS = 100
WORDSTAT_MAX_PHRASES = 2000
WORDSTAT_MAX_REGIONS = 100

# A day's search by `99` C4 and `04` C4: the day's window, ordered by relevance,
# 50 groups by domain of 2 documents, 4 passages, the strict family filter.
DEFAULT_GROUPS_ON_PAGE = 50
DEFAULT_DOCS_IN_GROUP = 2
DEFAULT_MAX_PASSAGES = 4
DEFAULT_WORDSTAT_PHRASES = 50

# How long a request may take (`11` O4.4) and how much of an answer is read. A
# submission is answered by a small operation; a page of results is 250
# documents at most, each a few kilobytes with its passages, as Base64 in JSON.
SUBMIT_TIMEOUT_SECONDS = 10
SYNC_TIMEOUT_SECONDS = 15
POLL_TIMEOUT_SECONDS = 10
WORDSTAT_TIMEOUT_SECONDS = 10
SUBMIT_MAX_BYTES = 64 * 1024
RESULTS_MAX_BYTES = 4 * 1024 * 1024
WORDSTAT_MAX_BYTES = 1024 * 1024

# The polls: a deferred request takes five minutes at least, then a step of a
# minute that grows to two (`11` O4.1, O4.4). The results are kept 12 hours.
FIRST_POLL_AFTER = timedelta(minutes=5)
POLL_STEP_SECONDS = 60
POLL_STEP_GROWTH_SECONDS = 15
POLL_STEP_MAX_SECONDS = 120
RESULTS_KEPT = timedelta(hours=12)
# A row in `submitting` older than this belongs to no request in flight: the
# longest one -- the wait of the limiter and ten seconds of transport -- is far
# shorter, so the process that wrote it is gone (I-D9).
ORPHAN_AFTER = timedelta(minutes=2)
POLL_BATCH = 200
# With nothing to poll and no key, the next look is this far off: the log
# says why once, not on every turn of the job.
UNCONFIGURED_RECHECK_SECONDS = 600.0

# The limiters: 80 % of the cloud's quotas (`11` O4.4; R-D21 for Wordstat).
REQUESTS_PER_SECOND = 8
DEFERRED_PER_HOUR = 28_000
SYNC_PER_HOUR = 8_000
WORDSTAT_PER_HOUR = 80
# Wordstat is asked 1-3 times per version of a brief (`04` C3, plan step 2.7).
WORDSTAT_PER_BRIEF_VERSION = 3

# The breaker (`11` O4.5).
BREAKER_CONSECUTIVE = 5
BREAKER_WINDOW_SECONDS = 600.0
BREAKER_RATIO = 0.5
BREAKER_MIN_REQUESTS = 10
BREAKER_OPEN_SECONDS = 900.0
BREAKER_CLOSED = "closed"
BREAKER_OPEN = "open"
BREAKER_HALF_OPEN = "half_open"

# The gates' snapshot of the registers' index is compiled once for many
# queries; the registers change once a day.
GATES_TTL_SECONDS = 300.0

# The canary of `period` (`04` §1.1): a window acts when at most 5 % of the
# dated documents are older than it. Three hours of margin: `modtime` names no
# zone, and Moscow is three hours from the UTC of the answer's `date`.
PERIOD_WINDOWS = {PERIOD_DAY: timedelta(hours=24), PERIOD_2_WEEKS: timedelta(days=14), PERIOD_MONTH: timedelta(days=31)}
CANARY_MARGIN = timedelta(hours=3)
CANARY_MIN_DATED = 10
CANARY_MAX_STALE_SHARE = 0.05
CANARY_OK = "ok"
CANARY_TRIPPED = "tripped"
CANARY_TOO_FEW = "too_few"
CANARY_NOT_APPLICABLE = "not_applicable"

# What a document of the results keeps: bounds on every string of the open web.
MAX_DOCUMENTS = 250
URL_MAX_CHARS = 2048
DOMAIN_MAX_CHARS = 255
TITLE_MAX_CHARS = 500
HEADLINE_MAX_CHARS = 600
PASSAGE_MAX_CHARS = 600
MAX_PASSAGES = 5
SHORT_MAX_CHARS = 100
XML_NOTHING_FOUND = 15

_OPERATION_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
_DIGITS = re.compile(r"[0-9]{1,20}")
_MODTIME = re.compile(r"(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})")


class SearchRefused(ValueError):
    """A request did not leave, and `code` says why. Nothing of it was sent.

    A `ValueError`: the request was not one the service may send now, not a
    defect. The text is the code alone -- never the query, the brief or an
    address (I-D12).
    """

    def __init__(self, code: str) -> None:
        super().__init__(f"search refused: {code}")
        self.code = code


class SearchFailed(RuntimeError):
    """A request left and brought nothing usable back: `code` says why (a status, a class, a code of ours)."""

    def __init__(self, code: str) -> None:
        super().__init__(f"search failed: {code}")
        self.code = code


class ResultsUnreadable(ValueError):
    """An answer that is not Base64, not XML, or XML this client refuses (a DTD, an entity): read as nothing."""


class PostBytes(Protocol):
    def __call__(self, url: str, data: bytes, *, max_bytes: int, timeout: float, headers: dict[str, str]) -> bytes: ...


class GetBytes(Protocol):
    def __call__(self, url: str, *, max_bytes: int, timeout: float, headers: dict[str, str]) -> bytes: ...


# --- the request ------------------------------------------------------------------------------


def _choice(value: str | None, allowed: Sequence[str], what: str) -> str | None:
    if value is not None and value not in allowed:
        raise ValueError(f"{what} must be one of {', '.join(allowed)}")
    return value


def _bounded(value: int, low: int, high: int, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{what} must be a whole number from {low} to {high}")
    return value


@dataclass(frozen=True, slots=True)
class SearchQuery:
    """One web search, as `WebSearchRequest` of the proto names its fields.

    `period` and `family_mode` may be absent: the gates Q3(e) and Q4 refuse such
    a query, and the refusal is journaled rather than raised here. `facet` is
    the plan's name for what the query looks for (step 2.7), for the journal;
    `plan` -- what the plan says of the query, its origin (the model's or a
    template's) and its kind -- goes to the query's row beside the gates'
    answer: a query of the plan is journaled once, here (`PlannedQuery.search_query`).
    """

    text: str
    search_type: str = SEARCH_TYPE_RU
    period: str | None = PERIOD_DAY
    family_mode: str | None = FAMILY_MODE_STRICT
    sort_mode: str = SORT_MODE_BY_RELEVANCE
    group_mode: str = GROUP_MODE_DEEP
    groups_on_page: int = DEFAULT_GROUPS_ON_PAGE
    docs_in_group: int = DEFAULT_DOCS_IN_GROUP
    max_passages: int = DEFAULT_MAX_PASSAGES
    region: str | None = None
    l10n: str | None = None
    fix_typo_mode: str | None = None
    facet: str = ""
    plan: Mapping[str, str] | None = None

    def __post_init__(self) -> None:
        text = " ".join(str(self.text or "").split())
        if not text or len(text) > QUERY_MAX_CHARS:
            raise ValueError(f"a search query is 1 to {QUERY_MAX_CHARS} characters")
        object.__setattr__(self, "text", text)
        _choice(self.search_type, SEARCH_TYPES, "search_type")
        _choice(self.period, PERIODS, "period")
        _choice(self.family_mode, FAMILY_MODES, "family_mode")
        _choice(self.sort_mode, SORT_MODES, "sort_mode")
        _choice(self.group_mode, GROUP_MODES, "group_mode")
        _choice(self.l10n, LOCALIZATIONS, "l10n")
        _choice(self.fix_typo_mode, FIX_TYPO_MODES, "fix_typo_mode")
        _bounded(self.groups_on_page, 1, 100, "groups_on_page")
        _bounded(self.docs_in_group, 1, 3, "docs_in_group")
        _bounded(self.max_passages, 1, 5, "max_passages")
        if self.region is not None and not _DIGITS.fullmatch(self.region):
            raise ValueError("region is the id of a region of the search, digits")
        if len(self.facet) > 64:
            raise ValueError("facet is a short name, 64 characters at most")
        if self.plan is not None:
            # A few short codes beside the gates' answer -- the query itself is the row's own column.
            plan = dict(self.plan)
            if len(plan) > 4 or not all(
                isinstance(key, str) and isinstance(value, str) and len(key) <= 16 and len(value) <= 32
                for key, value in plan.items()
            ):
                raise ValueError("plan is a few short codes of the query plan: its origin and its kind")
            object.__setattr__(self, "plan", plan)

    def params(self) -> dict[str, Any]:
        """What the journal keeps beside the query, and what gates Q3(e) and Q4 read."""

        values = {
            "searchType": self.search_type,
            "period": self.period,
            "familyMode": self.family_mode,
            "sortMode": self.sort_mode,
            "groupMode": self.group_mode,
            "groupsOnPage": self.groups_on_page,
            "docsInGroup": self.docs_in_group,
            "maxPassages": self.max_passages,
            "region": self.region,
            "l10n": self.l10n,
            "fixTypoMode": self.fix_typo_mode,
            "facet": self.facet or None,
        }
        return {key: value for key, value in values.items() if value is not None}

    def body(self, folder_id: str) -> dict[str, Any]:
        """The JSON of `WebSearchRequest`: lowerCamelCase, an int64 as a string, XML asked for."""

        query: dict[str, Any] = {"searchType": self.search_type, "queryText": self.text, "page": "0"}
        if self.family_mode is not None:
            query["familyMode"] = self.family_mode
        if self.fix_typo_mode is not None:
            query["fixTypoMode"] = self.fix_typo_mode
        body: dict[str, Any] = {
            "query": query,
            "sortSpec": {"sortMode": self.sort_mode},
            "groupSpec": {
                "groupMode": self.group_mode,
                "groupsOnPage": str(self.groups_on_page),
                "docsInGroup": str(self.docs_in_group),
            },
            "maxPassages": str(self.max_passages),
            "folderId": folder_id,
            "responseFormat": "FORMAT_XML",
        }
        if self.period is not None:
            body["period"] = self.period
        if self.region is not None:
            body["region"] = self.region
        if self.l10n is not None:
            body["l10n"] = self.l10n
        return body


@dataclass(frozen=True, slots=True)
class SearchScope:
    """Whose search, for which topic at which versions, for what.

    `account_id` is the owner of the material: the day's limits are theirs
    (I-D6). The payer is not here: it is the open paid context's, and a run's
    request is checked against the payer the run was claimed with (I-D8).
    """

    account_id: str
    topic_slug: str
    brief_version: int
    policy_version: int
    purpose: str
    run_id: str | None = None

    def __post_init__(self) -> None:
        if not self.account_id:
            raise ValueError("a search is an owner's: name the owner of the material")
        if not self.topic_slug:
            raise ValueError("a search is a topic's: name the topic")
        _bounded(self.brief_version, 1, 1_000_000, "brief_version")
        _bounded(self.policy_version, 1, 1_000_000, "policy_version")
        _choice(self.purpose, PURPOSES, "purpose")
        if self.purpose == PURPOSE_RUN and not self.run_id:
            raise ValueError("a run's search names its run")


@dataclass(frozen=True, slots=True)
class Submission:
    """What became of one query of a batch of deferred ones."""

    index: int
    outcome: str
    code: str | None = None
    operation: int | None = None
    query_id: int | None = None
    operation_id: str | None = None


# --- the answer -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SearchDocument:
    """One document of the results, every string of it bounded. Strings of the open web: text, never markup."""

    position: int
    group: int
    url: str
    domain: str
    title: str
    headline: str | None
    passages: tuple[str, ...]
    passages_from_link: bool
    modtime: str | None
    size: int | None
    mime_type: str | None
    language: str | None
    charset: str | None


@dataclass(frozen=True, slots=True)
class SearchResults:
    """A page of results as read: the documents kept after gate Q6, and what was dropped."""

    documents: tuple[SearchDocument, ...]
    total: int
    dropped: int = 0
    error_code: int | None = None
    found: int | None = None
    response_date: str | None = None


@dataclass(frozen=True, slots=True)
class WordstatPhrase:
    phrase: str
    count: int


@dataclass(frozen=True, slots=True)
class WordstatTop:
    """`GetTop`: how many queries hold the phrase in 30 days, the popular ones with it, the similar ones."""

    total_count: int | None
    results: tuple[WordstatPhrase, ...]
    associations: tuple[WordstatPhrase, ...]


@dataclass(frozen=True, slots=True)
class PeriodCanary:
    """Did the window act: of the documents with a `modtime`, how many are older than it."""

    status: str
    dated: int = 0
    stale: int = 0


def _text(element: Element | None, limit: int) -> str:
    """The text of an element with its `hlword` children, one space between words, cut at `limit`."""

    if element is None:
        return ""
    return " ".join("".join(element.itertext()).split())[:limit]


def _int(value: str | None) -> int | None:
    text = (value or "").strip()
    return int(text) if _DIGITS.fullmatch(text) else None


def _modtime(value: str | None) -> str | None:
    """`20261013T041500` -> `2026-10-13T04:15:00`, or `None` for anything else."""

    match = _MODTIME.fullmatch((value or "").strip())
    if match is None:
        return None
    try:
        return datetime(*(int(part) for part in match.groups())).isoformat()
    except ValueError:
        return None


def _web_url(value: str) -> str | None:
    """An address of a result the service may look at again: http(s), a host, no space, bounded."""

    if not value or len(value) > URL_MAX_CHARS or any(character.isspace() for character in value):
        return None
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    return value


def _xml(raw: bytes) -> Element:
    try:
        root = SafeElementTree.fromstring(raw, forbid_dtd=True)
    except (DefusedXmlException, ParseError, ValueError) as exc:
        raise ResultsUnreadable(type(exc).__name__) from exc
    if root.tag != "yandexsearch" or root.find("response") is None:
        raise ResultsUnreadable("not an answer of the search")
    return root


def _document(element: Element, position: int, group: int) -> SearchDocument | None:
    url = _web_url(_text(element.find("url"), URL_MAX_CHARS + 1))
    if url is None:
        return None
    passages = tuple(
        passage
        for passage in (_text(item, PASSAGE_MAX_CHARS) for item in element.iterfind("passages/passage"))
        if passage
    )[:MAX_PASSAGES]
    return SearchDocument(
        position=position,
        group=group,
        url=url,
        domain=_text(element.find("domain"), DOMAIN_MAX_CHARS),
        title=_text(element.find("title"), TITLE_MAX_CHARS),
        headline=_text(element.find("headline"), HEADLINE_MAX_CHARS) or None,
        passages=passages,
        passages_from_link=_text(element.find("properties/_PassagesType"), 4) == "1",
        modtime=_modtime(_text(element.find("modtime"), 32)),
        size=_int(_text(element.find("size"), 24)),
        mime_type=_text(element.find("mime-type"), SHORT_MAX_CHARS) or None,
        language=_text(element.find("properties/lang"), 16) or None,
        charset=_text(element.find("charset"), SHORT_MAX_CHARS) or None,
    )


def parse_results(raw: bytes) -> SearchResults:
    """The results of a search, from the XML of `rawData`: at most 250 documents, `saved-copy-url` never kept.

    A response `error` with code 15 is a search that found nothing -- an
    answer, not a failure; another code is `error_code` for the caller to
    refuse. `ResultsUnreadable` for what is not this XML at all.
    """

    response = _xml(raw).find("response")
    assert response is not None
    error = response.find("error")
    found = next((_int(item.text) for item in response.iterfind("found") if item.get("priority") == "all"), None)
    documents: list[SearchDocument] = []
    for group, element in enumerate(response.iterfind("results/grouping/group"), start=1):
        for item in element.iterfind("doc"):
            if len(documents) >= MAX_DOCUMENTS:
                break
            document = _document(item, len(documents) + 1, group)
            if document is not None:
                documents.append(document)
    return SearchResults(
        documents=tuple(documents),
        total=len(documents),
        error_code=_int(error.get("code")) if error is not None else None,
        found=found,
        response_date=_modtime(response.get("date")),
    )


def count_documents(raw: bytes) -> int | None:
    """How many documents an answer holds, read past without keeping one: the closing of an unread operation (I-D4).

    `None` when the answer cannot be read at all -- the count is then unknown,
    and nothing of it is kept either way.
    """

    count = 0
    try:
        for _event, element in SafeElementTree.iterparse(io.BytesIO(raw), events=("end",), forbid_dtd=True):
            if element.tag == "doc":
                count += 1
            element.clear()
    except (DefusedXmlException, ParseError, ValueError):
        return None
    return count


def decode_raw_data(value: object) -> bytes:
    """`rawData` of a `WebSearchResponse`: Base64 of the XML."""

    if not isinstance(value, str) or not value:
        raise ResultsUnreadable("no rawData")
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ResultsUnreadable("rawData is not Base64") from exc


def period_canary(results: SearchResults, period: str | None, *, asked_at: datetime) -> PeriodCanary:
    """Whether `period` acted on these results (`04` §1.1): at most 5 % of the dated documents older than the window."""

    window = PERIOD_WINDOWS.get(period or "")
    if window is None:
        return PeriodCanary(CANARY_NOT_APPLICABLE)
    reference = datetime.fromisoformat(results.response_date) if results.response_date else as_utc_naive(asked_at)
    edge = reference - window - CANARY_MARGIN
    dated = [datetime.fromisoformat(document.modtime) for document in results.documents if document.modtime]
    if len(dated) < CANARY_MIN_DATED:
        return PeriodCanary(CANARY_TOO_FEW, len(dated))
    stale = sum(1 for moment in dated if moment < edge)
    status = CANARY_TRIPPED if stale > CANARY_MAX_STALE_SHARE * len(dated) else CANARY_OK
    return PeriodCanary(status, len(dated), stale)


def _count(value: object) -> int | None:
    """An int64 of the proto's JSON: a string of digits, or a number."""

    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, str):
        return _int(value)
    return None


def parse_wordstat(raw: bytes) -> WordstatTop:
    """The answer of `GetTop`, every phrase bounded; `ResultsUnreadable` for what is not one."""

    try:
        answer = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ResultsUnreadable("not JSON") from exc
    if not isinstance(answer, dict):
        raise ResultsUnreadable("not an answer of Wordstat")

    def phrases(key: str) -> tuple[WordstatPhrase, ...]:
        items = answer.get(key) or []
        if not isinstance(items, list):
            raise ResultsUnreadable(f"{key} is not a list")
        found = []
        for item in items[: WORDSTAT_MAX_PHRASES + 20]:
            if not isinstance(item, dict):
                continue
            phrase = " ".join(str(item.get("phrase") or "").split())[:PHRASE_MAX_CHARS]
            count = _count(item.get("count"))
            if phrase and count is not None:
                found.append(WordstatPhrase(phrase, count))
        return tuple(found)

    return WordstatTop(_count(answer.get("totalCount")), phrases("results"), phrases("associations"))


@dataclass(frozen=True, slots=True)
class _Operation:
    """A polled operation as its JSON says: done or not, an error's code, the XML of its results."""

    done: bool
    error_code: int | None
    raw_xml: bytes | None
    modified_at: str | None


def _rfc3339(value: object) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return as_utc_naive(datetime.fromisoformat(value.replace("Z", "+00:00"))).isoformat()
    except ValueError:
        return None


def _read_operation(raw: bytes) -> _Operation:
    try:
        answer = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ResultsUnreadable("not JSON") from exc
    if not isinstance(answer, dict):
        raise ResultsUnreadable("not an operation")
    error = answer.get("error")
    code = None
    if isinstance(error, dict):
        code = _count(error.get("code"))
        code = -1 if code is None else code
    response = answer.get("response")
    raw_xml = None
    if answer.get("done") is True and code is None:
        if not isinstance(response, dict):
            raise ResultsUnreadable("a done operation without its response")
        raw_xml = decode_raw_data(response.get("rawData"))
    return _Operation(answer.get("done") is True, code, raw_xml, _rfc3339(answer.get("modifiedAt")))


def _operation_id(raw: bytes) -> str | None:
    """The `id` of the operation a submission was answered with, if the answer is one and the id is sane."""

    try:
        answer = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    value = answer.get("id") if isinstance(answer, dict) else None
    return value if isinstance(value, str) and _OPERATION_ID.fullmatch(value) else None


def _never_sent(exc: BaseException) -> bool:
    """Whether a request certainly never reached the provider: the only case a unit of the day goes back (I-D6).

    `urlopen` wraps in `URLError` what fails while the connection is opened and
    the request written (`AbstractHTTPHandler.do_open`): the name not found, the
    connection refused, the certificate not trusted. What fails after the
    request was written -- no answer in time, a connection reset -- comes as
    itself, and the request may have been received. An `HTTPError` is an answer.
    """

    if isinstance(exc, HTTPError):
        return False
    return isinstance(exc, (URLError, InsecureAddress))


def _failure_code(exc: BaseException) -> str:
    """`HTTP 503`, or the class of the failure: a provider's text may echo the query, a code never does."""

    if isinstance(exc, HTTPError):
        return f"HTTP {exc.code}"
    return type(exc).__name__


def _failed_row(exc: BaseException, code: str, *, never: bool) -> dict[str, Any]:
    """The journal row of a request that failed: why, the status of an answer, and `not_sent` for one that never left."""

    row: dict[str, Any] = {"error": code, "http_status": exc.code if isinstance(exc, HTTPError) else None}
    if never:
        row["outcome"] = OUTCOME_NOT_SENT
    return row


# --- limiters and the breaker -----------------------------------------------------------------


class RateLimiter:
    """At most `per_second` requests in any second, across threads: a caller waits for its slot.

    Each caller is given a moment -- now, or a second after the request
    `per_second` places before it -- under a short lock, and sleeps outside it.
    """

    def __init__(self, per_second: int, *, monotonic: Callable[[], float], sleep: Callable[[float], None]) -> None:
        self.per_second = per_second
        self._monotonic = monotonic
        self._sleep = sleep
        self._lock = threading.Lock()
        self._slots: deque[float] = deque()

    def wait(self) -> float:
        """Wait for a slot; how long it waited."""

        with self._lock:
            now = self._monotonic()
            while self._slots and self._slots[0] <= now - 1.0:
                self._slots.popleft()
            slot = now if len(self._slots) < self.per_second else max(now, self._slots[-self.per_second] + 1.0)
            self._slots.append(slot)
        delay = slot - now
        if delay > 0:
            self._sleep(delay)
        return max(delay, 0.0)


class HourlyBudget:
    """At most `per_hour` requests in any hour, counted by minute: refused past it, never waited for."""

    def __init__(self, per_hour: int, *, monotonic: Callable[[], float]) -> None:
        self.per_hour = per_hour
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._minutes: deque[list[int]] = deque()

    def _purge(self, minute: int) -> None:
        while self._minutes and self._minutes[0][0] <= minute - 60:
            self._minutes.popleft()

    def used(self) -> int:
        with self._lock:
            self._purge(int(self._monotonic() // 60))
            return sum(count for _minute, count in self._minutes)

    def take(self) -> bool:
        with self._lock:
            minute = int(self._monotonic() // 60)
            self._purge(minute)
            if sum(count for _minute, count in self._minutes) >= self.per_hour:
                return False
            if self._minutes and self._minutes[-1][0] == minute:
                self._minutes[-1][1] += 1
            else:
                self._minutes.append([minute, 1])
            return True

    def give_back(self) -> None:
        """A request counted and then not sent after all."""

        with self._lock:
            for entry in reversed(self._minutes):
                if entry[1] > 0:
                    entry[1] -= 1
                    return


class CircuitBreaker:
    """`closed` lets requests through; `open` lets none for a while; `half_open` lets one try (`11` O4.5)."""

    def __init__(self, *, monotonic: Callable[[], float]) -> None:
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._outcomes: deque[tuple[float, bool]] = deque()
        self._consecutive = 0
        self._opened_at: float | None = None
        # When it left `closed`, kept through every failed probe that opens it
        # again: `_opened_at` is the last opening, the term of `open`, and a
        # breaker that keeps failing restarts it every quarter of an hour.
        self._tripped_at: float | None = None
        self._probing = False

    def _state(self, now: float) -> str:
        if self._opened_at is None:
            return BREAKER_CLOSED
        return BREAKER_OPEN if now - self._opened_at < BREAKER_OPEN_SECONDS else BREAKER_HALF_OPEN

    def state(self) -> str:
        with self._lock:
            return self._state(self._monotonic())

    def opened_for(self) -> float | None:
        """Seconds since the breaker left `closed`, while it has not closed again; `None` while closed.

        What `/readyz` shows and `deploy/ops_check.py` holds against its 30
        minutes (step DS-3.9): a breaker whose probes keep failing has not let
        the day's searches through for all that time, though each failed probe
        opened it anew -- counted from its last opening, it never looked older
        than a quarter of an hour.
        """

        with self._lock:
            return None if self._tripped_at is None else self._monotonic() - self._tripped_at

    def allow(self) -> bool:
        with self._lock:
            state = self._state(self._monotonic())
            if state == BREAKER_CLOSED:
                return True
            if state == BREAKER_HALF_OPEN and not self._probing:
                self._probing = True
                return True
            return False

    def cancel(self) -> None:
        """A request let through was not sent after all: a half-open breaker may let another one try."""

        with self._lock:
            self._probing = False

    def record(self, success: bool) -> None:
        with self._lock:
            now = self._monotonic()
            self._probing = False
            if success:
                self._consecutive = 0
                if self._opened_at is not None:
                    # The probe of a half-open breaker passed: closed, and a new count.
                    self._opened_at = None
                    self._tripped_at = None
                    self._outcomes.clear()
            else:
                self._consecutive += 1
            self._outcomes.append((now, success))
            while self._outcomes and self._outcomes[0][0] <= now - BREAKER_WINDOW_SECONDS:
                self._outcomes.popleft()
            if success:
                return
            failures = sum(1 for _moment, passed in self._outcomes if not passed)
            if (
                self._opened_at is not None
                or self._consecutive >= BREAKER_CONSECUTIVE
                or (len(self._outcomes) >= BREAKER_MIN_REQUESTS and failures >= BREAKER_RATIO * len(self._outcomes))
            ):
                # A failed probe opens it again for the whole term.
                self._opened_at = now
                if self._tripped_at is None:
                    self._tripped_at = now


# --- the client -------------------------------------------------------------------------------


_WEB = "web"
_ASYNC = "async"
_SYNC = "sync"
_POLL = "poll"
_WORDSTAT = "wordstat"


def _later(moment: datetime, seconds: float) -> str:
    return (moment + timedelta(seconds=seconds)).isoformat()


def poll_step_seconds(polls: int) -> int:
    """The wait after the `polls`-th poll of an operation that was not done: 60 seconds growing to 120."""

    return min(POLL_STEP_SECONDS + POLL_STEP_GROWTH_SECONDS * max(polls - 1, 0), POLL_STEP_MAX_SECONDS)


class SearchClient:
    """The Search API of one process: its requests, its operations, its limiters and its breakers.

    One per service (`AINewsService.search_client`): the quotas are the cloud's,
    so the limiters are the process's. A test hands its own transport, clocks
    and freshness of the registers.
    """

    def __init__(
        self,
        service: AINewsService,
        *,
        post_bytes: PostBytes | None = None,
        get_bytes: GetBytes | None = None,
        clock: Callable[[], datetime] = utc_now_naive,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        freshness: Callable[[], Sequence[str]] | None = None,
        record_usage: Callable[[UsageRecord], None] | None = None,
    ) -> None:
        self.service = service
        # Named for the transports of `app/http_client.py`, so the AST test of
        # the paid modules sees `self.post_bytes(...)` for what it is.
        self.post_bytes: PostBytes = post_bytes or direct.post_bytes
        self.get_bytes: GetBytes = get_bytes or direct.get_bytes
        self.clock = clock
        self._monotonic = monotonic
        self._freshness = freshness
        self._sink = record_usage or service._store_usage
        self.rate = {name: RateLimiter(REQUESTS_PER_SECOND, monotonic=monotonic, sleep=sleep) for name in (_ASYNC, _SYNC, _POLL, _WORDSTAT)}
        self.hourly = {
            _ASYNC: HourlyBudget(DEFERRED_PER_HOUR, monotonic=monotonic),
            _SYNC: HourlyBudget(SYNC_PER_HOUR, monotonic=monotonic),
            _WORDSTAT: HourlyBudget(WORDSTAT_PER_HOUR, monotonic=monotonic),
        }
        self.breakers = {_WEB: CircuitBreaker(monotonic=monotonic), _WORDSTAT: CircuitBreaker(monotonic=monotonic)}
        self._gates: tuple[float, int, QueryGates] | None = None
        self._gates_lock = threading.Lock()
        self._canary = Counter()
        self._canary_last = CANARY_NOT_APPLICABLE
        self._canary_lock = threading.Lock()
        # When the job's poll next has something to do. Read once here -- the
        # service is built before any thread runs -- and kept by every pass and
        # every submission: a turn with nothing to poll does not wait for
        # `db.lock` (`app/discovery/job.py`), which a cover being drawn holds
        # for minutes.
        self._schedule_lock = threading.Lock()
        self._woken = math.inf
        self._next_check = self._due_from_db()

    # --- settings ---------------------------------------------------------------------------

    @property
    def settings(self):
        return self.service.settings

    @property
    def configured(self) -> bool:
        folder = self.settings.discovery_yandex_folder_id
        return bool(self.settings.discovery_yandex_api_key) and bool(folder) and len(folder) <= FOLDER_MAX_CHARS

    def _require_configured(self) -> None:
        if not self.configured:
            raise SearchRefused(CODE_NOT_CONFIGURED)

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Api-Key {self.settings.discovery_yandex_api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _url(self, base: str, path: str) -> str:
        return base.rstrip("/") + path

    # --- what a request must pass ---------------------------------------------------------

    def _payer(self, model: str) -> str:
        """The payer of the open paid context, after the checks of `require_billing` (no network yet).

        Asked before anything is reserved or written: a request that cannot be
        paid for leaves no row and spends no unit of the day.
        """

        require_billing(self.service, provider=PROVIDER, model=model)
        payer = current_account()
        if payer is None:
            raise RuntimeError("a search is billed to an account; the open paid context names none")
        return payer

    def _require_mode(self, owner: str) -> None:
        """New paid steps of v2 go only for an owner whose effective mode is not `off` (plan §2.4)."""

        if modes.mode_for(self.service, owner) == modes.MODE_OFF:
            raise modes.DiscoveryOff()

    def _require_run(self, scope: SearchScope, payer: str) -> None:
        """A run's request is the run's, billed to the payer the run was claimed with (I-D8, ADR-D02 item 4)."""

        if scope.purpose != PURPOSE_RUN:
            return
        db = self.service.db
        with db.lock:
            row = db.conn.execute(
                "SELECT account_id, payer_account_id, topic_slug, brief_version FROM discovery_runs WHERE run_id = ?",
                (scope.run_id,),
            ).fetchone()
        if row is None or (row["account_id"], row["topic_slug"], row["brief_version"]) != (
            scope.account_id,
            scope.topic_slug,
            scope.brief_version,
        ):
            raise LookupError("run not found")
        if row["payer_account_id"] != payer:
            raise RuntimeError("a search of a run is billed to the run's payer; the open paid context bills another account")

    def _stale(self) -> tuple[str, ...]:
        if self._freshness is not None:
            return tuple(self._freshness())
        return self.service.register_freshness.stale()

    def _topic_gate(self, account_id: str, topic_slug: str | None, brief_version: int | None, policy_version: int | None) -> tuple[GateDecision, tuple[str, ...]]:
        """Gate Q1 and I-D4: the topic may go out at exactly these versions. The approval conditions with it."""

        briefs = self.service.briefs
        current = briefs.policy_version
        row = briefs.in_force(account_id, topic_slug) if topic_slug else None
        if row is None or brief_version is None or policy_version is None:
            return GateDecision(Q1, BLOCK, REASON_NOT_CLASSIFIED, ("no_brief_in_force",)), ()
        if policy_version != current:
            return GateDecision(Q1, BLOCK, REASON_STALE_VERDICT, ("policy_changed",)), ()
        if row.version != brief_version:
            return GateDecision(Q1, BLOCK, REASON_STALE_VERDICT, ("brief_changed",)), ()
        if not row.may_go_out(current):
            stale = verdict_staleness(
                brief_version=row.version,
                verdict_brief_version=row.version if row.verdict else None,
                verdict_policy_version=row.policy_version,
                policy_version=current,
            )
            if stale is not None:
                return GateDecision(Q1, BLOCK, REASON_STALE_VERDICT, (stale,)), ()
            return GateDecision(Q1, BLOCK, REASON_FORBIDDEN if row.tier == TIER_FORBIDDEN else REASON_NOT_APPROVED), ()
        return GateDecision(Q1, PASS), tuple(row.conditions)

    def _query_gates(self) -> QueryGates:
        """The gates of the index in force, kept `GATES_TTL_SECONDS` -- and read again at once when the rows changed.

        A publisher refused or a register applied in this process moves
        `index_epoch` (G-S2, finding A-3): the mark is read before the index,
        so a change during the read is caught by the next call.
        """

        now = self._monotonic()
        epoch = index_epoch()
        with self._gates_lock:
            if self._gates is not None and now - self._gates[0] < GATES_TTL_SECONDS and self._gates[1] == epoch:
                return self._gates[2]
        gates = QueryGates(load_index(self.service.db))
        with self._gates_lock:
            self._gates = (now, epoch, gates)
        return gates

    def _screen(
        self,
        query: SearchQuery,
        topic: GateDecision,
        conditions: Sequence[str],
        stale: Sequence[str],
        gates: QueryGates,
    ) -> tuple[QueryDecision, str | None]:
        """Every gate a query of v2 passes, and the code that stops it, or `None`.

        A query of the plan is gated here again: its gates ran when the plan
        was made, and the registers, the index and the topic may have changed
        since. What the plan says of it rides along to its one row.
        """

        decided = gates.check_search(query.text, query.params(), topic=topic, strict="strict_q3" in conditions)
        extra: dict[str, object] = {"registers": {"stale": list(stale)}}
        if query.plan:
            extra["plan"] = dict(query.plan)
        ru = None
        if "ru_only" in conditions:
            ru = GateDecision("ru_only", PASS if query.search_type == SEARCH_TYPE_RU else BLOCK, None if query.search_type == SEARCH_TYPE_RU else "not_ru_search")
        decision = QueryDecision(decided.decisions + ((ru,) if ru is not None else ()), extra)
        if stale:
            return decision, CODE_REGISTERS_STALE
        if topic.blocks:
            return decision, CODE_TOPIC_NOT_ALLOWED
        if not decision.allowed:
            return decision, CODE_QUERY_BLOCKED
        return decision, None

    def _send_gate(self, kind: str, breaker: str) -> str | None:
        """The breaker and the cloud's hour, taken for one request; the code that stops it, or `None`.

        Taken after the owner's day is reserved: a request either of them stops
        gives its unit back, as one that never left.
        """

        if not self.breakers[breaker].allow():
            return CODE_BREAKER_OPEN
        if not self.hourly[kind].take():
            # A half-open breaker let this one try, and it does not: the try is free again.
            self.breakers[breaker].cancel()
            return CODE_HOURLY_LIMIT
        return None

    def _unsend(self, kind: str, breaker: str) -> None:
        """A request the gate let through stays here after all: its hour and its try go back."""

        self.hourly[kind].give_back()
        self.breakers[breaker].cancel()

    # --- the journal and the operations ---------------------------------------------------

    @staticmethod
    def _journal_values(
        scope: SearchScope,
        channel: str,
        text: str,
        params: Mapping[str, Any],
        gates_json: Mapping[str, Any],
        outcome: str,
        now: datetime,
    ) -> tuple[Any, ...]:
        """The values of `_JOURNAL_COLUMNS` for one query of `scope`."""

        return (
            now.isoformat(),
            KIND_QUERY,
            channel,
            scope.purpose,
            scope.account_id,
            scope.topic_slug,
            scope.brief_version,
            scope.policy_version,
            scope.run_id,
            text,
            json.dumps(dict(params), ensure_ascii=False, sort_keys=True),
            GATE_MODE_ENFORCE,
            json.dumps(dict(gates_json), ensure_ascii=False, sort_keys=True),
            outcome,
        )

    def _journal_row(
        self,
        scope: SearchScope,
        channel: str,
        text: str,
        params: Mapping[str, Any],
        gates_json: Mapping[str, Any],
        outcome: str,
        now: datetime,
    ) -> tuple[str, tuple[Any, ...]]:
        values = self._journal_values(scope, channel, text, params, gates_json, outcome, now)
        return f"INSERT INTO discovery_queries({_JOURNAL_COLUMNS}) VALUES({', '.join('?' for _ in values)})", values

    def _journal(
        self,
        scope: SearchScope,
        channel: str,
        text: str,
        params: Mapping[str, Any],
        gates_json: Mapping[str, Any],
        outcome: str,
        now: datetime,
    ) -> int:
        db = self.service.db
        sql, values = self._journal_row(scope, channel, text, params, gates_json, outcome, now)
        with db.lock:
            try:
                cursor = db.conn.execute(sql, values)
                db.conn.commit()
            except Exception:
                db.conn.rollback()
                raise
        return int(cursor.lastrowid or 0)

    def _insert_submitting(self, scope: SearchScope, payer: str, query: SearchQuery, decision: QueryDecision, now: datetime) -> tuple[int, int]:
        """The query's row in the journal and its operation in `submitting`, one transaction, before the request leaves (I-D9)."""

        db = self.service.db
        sql, values = self._journal_row(scope, CHANNEL_SEARCH_DEFERRED, query.text, query.params(), decision.journal(), OUTCOME_SENT, now)
        stamp = now.isoformat()
        with db.lock:
            try:
                query_id = int(db.conn.execute(sql, values).lastrowid or 0)
                cursor = db.conn.execute(
                    """
                    INSERT INTO discovery_operations(
                      purpose, run_id, account_id, payer_account_id, topic_slug, brief_version, policy_version,
                      query_id, state, created_at, updated_at
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        scope.purpose, scope.run_id, scope.account_id, payer, scope.topic_slug, scope.brief_version,
                        scope.policy_version, query_id, STATE_SUBMITTING, stamp, stamp,
                    ),
                )
                db.conn.commit()
            except Exception:
                db.conn.rollback()
                raise
        return query_id, int(cursor.lastrowid or 0)

    def _update(self, table: str, row_id: int, values: Mapping[str, Any], *, states: Sequence[str] = ()) -> bool:
        """Set columns of one row; for an operation, only from the states named (one writer wins)."""

        db = self.service.db
        assignments = ", ".join(f"{column} = ?" for column in values)
        where = "id = ?"
        params: list[Any] = [*values.values(), row_id]
        if states:
            where += f" AND state IN ({', '.join('?' for _ in states)})"
            params.extend(states)
        with db.lock:
            try:
                cursor = db.conn.execute(f"UPDATE {table} SET {assignments} WHERE {where}", params)
                db.conn.commit()
            except Exception:
                db.conn.rollback()
                raise
        return cursor.rowcount == 1

    def _operation(self, operation: int) -> Any:
        db = self.service.db
        with db.lock:
            row = db.conn.execute(
                "SELECT o.*, q.params_json AS query_params FROM discovery_operations AS o "
                "LEFT JOIN discovery_queries AS q ON q.id = o.query_id WHERE o.id = ?",
                (operation,),
            ).fetchone()
        if row is None:
            raise LookupError("operation not found")
        return row

    # --- the ledger -----------------------------------------------------------------------

    def _record(
        self,
        scope: SearchScope,
        *,
        kind: str,
        model: str,
        ok: bool,
        moment: datetime,
        raw_usage: Mapping[str, Any],
        error: str | None = None,
    ) -> None:
        record = UsageRecord(
            call_id=new_call_id(),
            kind=kind,
            provider=PROVIDER,
            model=model,
            status=STATUS_OK if ok else STATUS_FAILED,
            units=1 if ok else 0,
            raw_usage=dict(raw_usage),
            error=error,
            created_at=moment.isoformat(),
        )
        try:
            with self._owned(scope):
                self._sink(stamp_scope(record))
        except Exception:  # noqa: BLE001 - the ledger is an observer, as in the generator
            logger.exception("usage record dropped: provider=%s kind=%s", PROVIDER, kind)

    @contextmanager
    def _owned(self, scope: SearchScope) -> Iterator[None]:
        """A run's row names the run, whose ceiling sums them (`check_run_caps`); other purposes keep the caller's owner."""

        if scope.purpose == PURPOSE_RUN and scope.run_id:
            with usage_owner("discovery_run", scope.run_id):
                yield
        else:
            yield

    # --- the transports: each opens with require_billing ----------------------------------

    def _post_deferred(self, data: bytes) -> bytes:
        """One deferred submission, `POST /v2/web/searchAsync`: answered by an operation."""

        require_billing(provider=PROVIDER, model=MODEL_ASYNC)
        url = self._url(self.settings.discovery_search_url, PATH_SEARCH_ASYNC)
        return self.post_bytes(url, data, max_bytes=SUBMIT_MAX_BYTES, timeout=SUBMIT_TIMEOUT_SECONDS, headers=self._headers())

    def _post_sync(self, data: bytes) -> bytes:
        """One synchronous search, `POST /v2/web/search`: answered by `rawData`."""

        require_billing(provider=PROVIDER, model=MODEL_SYNC)
        url = self._url(self.settings.discovery_search_url, PATH_SEARCH_SYNC)
        return self.post_bytes(url, data, max_bytes=RESULTS_MAX_BYTES, timeout=SYNC_TIMEOUT_SECONDS, headers=self._headers())

    def _post_wordstat(self, data: bytes) -> bytes:
        """One `GetTop` of Wordstat, `POST /v2/wordstat/topRequests`."""

        require_billing(provider=PROVIDER, model=MODEL_WORDSTAT_TOP)
        url = self._url(self.settings.discovery_search_url, PATH_WORDSTAT_TOP)
        return self.post_bytes(url, data, max_bytes=WORDSTAT_MAX_BYTES, timeout=WORDSTAT_TIMEOUT_SECONDS, headers=self._headers())

    def _get_operation(self, operation_id: str) -> bytes:
        """One poll, `GET /operations/{id}`: free (`11` O4.1), and still inside the payer's context (U-9)."""

        require_billing(provider=PROVIDER, model=MODEL_ASYNC)
        url = self._url(self.settings.discovery_operation_url, PATH_OPERATION + quote(operation_id, safe=""))
        return self.get_bytes(url, max_bytes=RESULTS_MAX_BYTES, timeout=POLL_TIMEOUT_SECONDS, headers=self._headers())

    # --- the deferred search --------------------------------------------------------------

    def submit_deferred(
        self,
        queries: Sequence[SearchQuery],
        scope: SearchScope,
        *,
        gates: QueryGates | None = None,
        on_reserved: Callable[[limits.Reservation], None] | None = None,
    ) -> list[Submission]:
        """Submit a plan's queries in the deferred mode, inside the caller's paid context; what became of each.

        Refused as a whole, nothing sent (`SearchRefused` with its code,
        `DiscoveryOff`, `SearchLimitReached`): no key; the owner's mode `off`; a
        stale register or a topic that may not go out -- each query journaled
        `blocked` first; the owner's day, reserved for every query that passed
        its gates at once (I-D6). A query a gate stops is journaled `blocked`
        and the others go on. A query the breaker or the hour stops is not sent
        and its unit goes back. Every query handed here has one row of the
        journal, written here; a plan of `app/discovery/planner.py` comes as
        `QueryPlan.search_queries()` under `QueryPlan.search_scope()`.

        `on_reserved` is told the reservation before the first request: the
        caller keeps it with its mark, so that a process stopped half-way
        leaves the units of the requests it never tried for the next one to
        give back -- each request that may leave has its row first (A-7).
        """

        self._require_configured()
        payer = self._payer(MODEL_ASYNC)
        self._require_mode(scope.account_id)
        self._require_run(scope, payer)
        now = self.clock()
        stale = self._stale()
        topic, conditions = self._topic_gate(scope.account_id, scope.topic_slug, scope.brief_version, scope.policy_version)
        screen = gates or self._query_gates()
        outcomes: dict[int, Submission] = {}
        passing: list[tuple[int, SearchQuery, QueryDecision]] = []
        refusal: str | None = None
        for index, query in enumerate(queries):
            decision, code = self._screen(query, topic, conditions, stale, screen)
            if code is None:
                passing.append((index, query, decision))
                continue
            query_id = self._journal(scope, CHANNEL_SEARCH_DEFERRED, query.text, query.params(), decision.journal(), OUTCOME_BLOCKED, now)
            outcomes[index] = Submission(index, BLOCKED, code, query_id=query_id)
            if code in (CODE_REGISTERS_STALE, CODE_TOPIC_NOT_ALLOWED):
                refusal = code
        if refusal is not None:
            logger.warning("search: %d deferred queries of %s were held back (%s)", len(queries), scope.purpose, refusal)
            raise SearchRefused(refusal)
        if passing:
            reservation = limits.reserve(
                self.service.db,
                scope.account_id,
                [limits.Spend(limits.KIND_SEARCH, n=len(passing))],
                timezone=self.settings.timezone,
                now=now,
            )
            if on_reserved is not None:
                try:
                    on_reserved(reservation)
                except Exception:
                    limits.release(self.service.db, reservation, now=self.clock())
                    raise
            stop: str | None = None
            pending = list(zip(passing, _units(reservation), strict=True))
            for position, ((index, query, decision), unit) in enumerate(pending):
                if stop is None:
                    stop = self._send_gate(_ASYNC, _WEB)
                if stop is not None:
                    limits.release(self.service.db, unit, now=self.clock())
                    outcomes[index] = Submission(index, NOT_SENT, stop)
                    continue
                try:
                    outcomes[index] = self._submit_one(index, query, decision, scope, payer, unit)
                except Exception:
                    # A defect half-way through the plan: the queries not tried give their units back.
                    for _rest, rest in pending[position + 1 :]:
                        limits.release(self.service.db, rest, now=self.clock())
                    raise
                if outcomes[index].code == CODE_BILLING_REFUSED:
                    # The next request would be refused the same way: the rest stay, their units go back.
                    stop = CODE_BILLING_REFUSED
            if stop is not None:
                logger.warning("search: deferred queries of %s were not sent (%s)", scope.purpose, stop)
        return [outcomes[index] for index in sorted(outcomes)]

    def _submit_one(
        self,
        index: int,
        query: SearchQuery,
        decision: QueryDecision,
        scope: SearchScope,
        payer: str,
        unit: limits.Reservation,
    ) -> Submission:
        data = json.dumps(query.body(self.settings.discovery_yandex_folder_id), ensure_ascii=False).encode("utf-8")
        # The slot of the second first, the row next, the request right after
        # it: a process that stops between the row and the request leaves an
        # `unknown` that was never sent -- the shorter that moment, the better.
        self.rate[_ASYNC].wait()
        try:
            query_id, operation = self._insert_submitting(scope, payer, query, decision, self.clock())
        except Exception:
            # No row, no request: the unit of the day, the hour and the try go back.
            limits.release(self.service.db, unit, now=self.clock())
            self._unsend(_ASYNC, _WEB)
            raise
        try:
            raw = self._post_deferred(data)
        except BillingRefused:
            # `require_billing` stopped it before it was built (G-S2 A-2): it
            # certainly never left -- its unit, its hour and its try go back,
            # its row says `not_sent`, and no failure of the provider is
            # counted. No ledger row: nothing was asked of anybody.
            moment = self.clock()
            limits.release(self.service.db, unit, now=moment)
            self._unsend(_ASYNC, _WEB)
            self._close_submission(
                operation, query_id, STATE_FAILED, CODE_NOT_SENT, CODE_BILLING_REFUSED, None, moment, outcome=OUTCOME_NOT_SENT
            )
            logger.warning("search: a deferred request was refused before it was built (%s); its unit of the day went back", CODE_BILLING_REFUSED)
            return Submission(index, NOT_SENT, CODE_BILLING_REFUSED, operation, query_id)
        except Exception as exc:  # noqa: BLE001 - every failure of the outside is an outcome of the request
            moment = self.clock()
            code = _failure_code(exc)
            self.breakers[_WEB].record(False)
            raw_usage = {"requests": 1, "mode": _ASYNC}
            if _never_sent(exc):
                limits.release(self.service.db, unit, now=moment)
                self._close_submission(
                    operation, query_id, STATE_FAILED, CODE_NOT_SENT, code, None, moment, outcome=OUTCOME_NOT_SENT
                )
                self._record(scope, kind=KIND_SEARCH_SUBMIT, model=MODEL_ASYNC, ok=False, moment=moment, raw_usage=raw_usage, error=code)
                logger.warning("search: a deferred request did not leave (%s); its unit of the day went back", code)
                return Submission(index, NOT_SENT, CODE_NOT_SENT, operation, query_id)
            if isinstance(exc, HTTPError):
                self._close_submission(operation, query_id, STATE_FAILED, f"http_{exc.code}", code, exc.code, moment)
                self._record(scope, kind=KIND_SEARCH_SUBMIT, model=MODEL_ASYNC, ok=False, moment=moment, raw_usage=raw_usage, error=code)
                logger.warning("search: a deferred request was refused by the provider (%s)", code)
                return Submission(index, FAILED, f"http_{exc.code}", operation, query_id)
            # No answer after the request left: it may have been taken and paid
            # for. `unknown`, never sent again (I-D9).
            self._close_submission(operation, query_id, STATE_UNKNOWN, CODE_NO_ANSWER, code, None, moment)
            self._record(scope, kind=KIND_SEARCH_SUBMIT, model=MODEL_ASYNC, ok=False, moment=moment, raw_usage=raw_usage, error=code)
            logger.warning("search: a deferred request went unanswered (%s); the operation is unknown and is not sent again", code)
            return Submission(index, UNKNOWN, CODE_NO_ANSWER, operation, query_id)
        moment = self.clock()
        operation_id = _operation_id(raw)
        if operation_id is None:
            self.breakers[_WEB].record(False)
            self._close_submission(operation, query_id, STATE_UNKNOWN, CODE_NO_OPERATION_ID, CODE_NO_OPERATION_ID, 200, moment)
            self._record(
                scope, kind=KIND_SEARCH_SUBMIT, model=MODEL_ASYNC, ok=False, moment=moment,
                raw_usage={"requests": 1, "mode": _ASYNC}, error=CODE_NO_OPERATION_ID,
            )
            logger.warning("search: a deferred request was answered without an operation id; the operation is unknown")
            return Submission(index, UNKNOWN, CODE_NO_OPERATION_ID, operation, query_id)
        self.breakers[_WEB].record(True)
        due = moment + FIRST_POLL_AFTER
        try:
            self._update(
                "discovery_operations",
                operation,
                {
                    "operation_id": operation_id,
                    "state": STATE_SUBMITTED,
                    "submitted_at": moment.isoformat(),
                    "next_poll_at": due.isoformat(),
                    "updated_at": moment.isoformat(),
                },
                states=(STATE_SUBMITTING,),
            )
        except Exception:
            # Paid for, and its id not kept: a provider repeating an id, a
            # database refusing the write. `unknown` -- never polled, never
            # sent again; the row of the ledger still bills it.
            logger.exception("search: the id of a deferred operation could not be recorded; the operation is unknown")
            self._record(
                scope, kind=KIND_SEARCH_SUBMIT, model=MODEL_ASYNC, ok=True, moment=moment,
                raw_usage={"requests": 1, "mode": _ASYNC, "operation_id": operation_id},
            )
            try:
                self._close_submission(operation, query_id, STATE_UNKNOWN, CODE_ID_NOT_RECORDED, CODE_ID_NOT_RECORDED, 200, moment)
            except Exception:  # noqa: BLE001 - left in `submitting`, a later pass makes it `unknown`
                logger.exception("search: a deferred operation is left in submitting")
            return Submission(index, UNKNOWN, CODE_ID_NOT_RECORDED, operation, query_id)
        # The money first (G-S2 A-10): a journal row that could not be written
        # must not leave a paid request without its row of the ledger.
        self._record(
            scope, kind=KIND_SEARCH_SUBMIT, model=MODEL_ASYNC, ok=True, moment=moment,
            raw_usage={"requests": 1, "mode": _ASYNC, "operation_id": operation_id},
        )
        self._update("discovery_queries", query_id, {"operation_id": operation_id, "http_status": 200})
        self.wake(self._monotonic() + FIRST_POLL_AFTER.total_seconds())
        return Submission(index, SUBMITTED, None, operation, query_id, operation_id)

    def _close_submission(
        self,
        operation: int,
        query_id: int,
        state: str,
        reason: str,
        error: str,
        status: int | None,
        moment: datetime,
        *,
        outcome: str | None = None,
    ) -> None:
        """The operation leaves `submitting` without an id; the query's row says why, and `outcome` what became of it."""

        stamp = moment.isoformat()
        values: dict[str, Any] = {"state": state, "reason": reason, "updated_at": stamp}
        if state == STATE_FAILED:
            values["closed_at"] = stamp
        self._update("discovery_operations", operation, values, states=(STATE_SUBMITTING,))
        row: dict[str, Any] = {"error": error, "http_status": status}
        if outcome is not None:
            row["outcome"] = outcome
        self._update("discovery_queries", query_id, row)

    # --- the polls ------------------------------------------------------------------------

    def wake(self, at: float | None = None) -> None:
        """Have the next poll look at the database no later than `at` (monotonic seconds; now by default)."""

        moment = self._monotonic() if at is None else at
        with self._schedule_lock:
            self._next_check = min(self._next_check, moment)
            self._woken = min(self._woken, moment)

    def _due_from_db(self) -> float:
        """The monotonic moment of the next thing to poll or to recover, from the rows; `inf` with none."""

        db = self.service.db
        with db.lock:
            row = db.conn.execute(
                "SELECT MIN(next_poll_at) AS polled FROM discovery_operations WHERE state IN (?, ?)", POLLED_STATES
            ).fetchone()
            orphan = db.conn.execute(
                "SELECT MIN(created_at) AS created FROM discovery_operations WHERE state = ?", (STATE_SUBMITTING,)
            ).fetchone()
        moments = []
        if row is not None and row["polled"]:
            moments.append(datetime.fromisoformat(row["polled"]))
        if orphan is not None and orphan["created"]:
            moments.append(datetime.fromisoformat(orphan["created"]) + ORPHAN_AFTER)
        if not moments:
            return math.inf
        return self._monotonic() + max((min(moments) - self.clock()).total_seconds(), 0.0)

    def _reschedule(self) -> None:
        with self._schedule_lock:
            self._woken = math.inf
        due = self._due_from_db()
        with self._schedule_lock:
            self._next_check = min(due, self._woken)

    def poll_due(self, *, until: Callable[[], bool] | None = None) -> dict[str, int]:
        """Poll the operations already paid for that are due, whatever the switches say (ADR-D01 item 3, U-9).

        Owner by owner, each poll inside `discovery_billing(budget=False)` on
        the payer of its row; at least one operation a pass, then as long as
        `until` says the turn has time. What a restart left in `submitting`
        becomes `unknown` first (I-D9). Counts by outcome.
        """

        if self._monotonic() < self._next_check:
            return {}
        report: Counter[str] = Counter()
        defects = 0
        try:
            now = self.clock()
            orphans = self._recover_orphans(now)
            if orphans:
                report[STATE_UNKNOWN] = orphans
            if not self.configured:
                logger.warning("search: operations wait for their poll, and no key or folder is set (%s)", CODE_NOT_CONFIGURED)
                return dict(report)
            db = self.service.db
            with db.lock:
                rows = db.conn.execute(
                    "SELECT o.*, q.params_json AS query_params FROM discovery_operations AS o "
                    "LEFT JOIN discovery_queries AS q ON q.id = o.query_id "
                    "WHERE o.state IN (?, ?) AND o.next_poll_at <= ? ORDER BY o.next_poll_at LIMIT ?",
                    (*POLLED_STATES, now.isoformat(), POLL_BATCH),
                ).fetchall()
            for row in rows:
                if report["polled"] and until is not None and until():
                    break
                try:
                    outcome = self._poll_one(row)
                except Exception:
                    logger.exception("search: the poll of operation %s failed", row["id"])
                    defects += 1
                    continue
                report["polled"] += 1
                report[outcome] += 1
        finally:
            if self.configured:
                self._reschedule()
            else:
                with self._schedule_lock:
                    self._next_check = self._monotonic() + UNCONFIGURED_RECHECK_SECONDS
        if defects:
            # The step's failure for the job: a count, never a query or an address (I-D12).
            raise RuntimeError(f"paid poll: {defects} operation(s) failed")
        return dict(report)

    def _recover_orphans(self, now: datetime) -> int:
        """`submitting` without an id after a restart: `unknown`, and never sent again (I-D9). Its unit stays spent (I-D6)."""

        db = self.service.db
        stamp = now.isoformat()
        with db.lock:
            cursor = db.conn.execute(
                "UPDATE discovery_operations SET state = ?, reason = ?, updated_at = ? WHERE state = ? AND created_at < ?",
                (STATE_UNKNOWN, CODE_RESTART_WITHOUT_ID, stamp, STATE_SUBMITTING, (now - ORPHAN_AFTER).isoformat()),
            )
            db.conn.commit()
        found = int(cursor.rowcount or 0)
        if found:
            logger.warning("search: %d deferred operations without an id are unknown and are not sent again (I-D9)", found)
        return found

    def _allowed(self, row: Any) -> bool:
        topic, _conditions = self._topic_gate(row["account_id"], row["topic_slug"], row["brief_version"], row["policy_version"])
        return not topic.blocks

    def _poll_one(self, row: Any) -> str:
        now = self.clock()
        submitted = datetime.fromisoformat(row["submitted_at"]) if row["submitted_at"] else None
        if submitted is not None and now - submitted > RESULTS_KEPT:
            self._finish(row, STATE_FAILED, CODE_EXPIRED, now)
            logger.warning("search: operation %s was not done in %s; its results are gone", row["id"], RESULTS_KEPT)
            return CODE_EXPIRED
        allowed = self._allowed(row)
        self.rate[_POLL].wait()
        with discovery_billing(self.service, row["account_id"], payer=row["payer_account_id"], budget=False):
            try:
                raw = self._get_operation(row["operation_id"])
            except Exception as exc:  # noqa: BLE001 - a poll that failed is tried again
                code = _failure_code(exc)
                if not allowed:
                    # Polled only to be closed: closed now, its state unknown.
                    return self._close_unread(row, now, done=None, count=None)
                if isinstance(exc, ResponseTooLarge):
                    # 250 documents are a megabyte; past the limit every poll would be the same.
                    self._finish(row, STATE_FAILED, CODE_UNREADABLE, now)
                    logger.warning("search: the answer of operation %s is past its limit (%s)", row["id"], code)
                    return CODE_UNREADABLE
                if isinstance(exc, HTTPError) and exc.code == 404:
                    self._finish(row, STATE_FAILED, CODE_EXPIRED, now)
                    logger.warning("search: operation %s is not known to the provider (%s)", row["id"], code)
                    return CODE_EXPIRED
                self._again(row, now)
                logger.warning("search: the poll of operation %s failed (%s); tried again later", row["id"], code)
                return "retry"
        try:
            answer = _read_operation(raw)
        except ResultsUnreadable:
            if not allowed:
                return self._close_unread(row, now, done=None, count=None)
            self._finish(row, STATE_FAILED, CODE_UNREADABLE, now)
            logger.warning("search: operation %s answered with what is not an operation", row["id"])
            return CODE_UNREADABLE
        if not allowed:
            # Counted past, never read: not one document is parsed or kept (I-D4).
            count = count_documents(answer.raw_xml) if answer.raw_xml is not None else None
            return self._close_unread(row, now, done=answer.done, count=count)
        if not answer.done and answer.error_code is None:
            self._again(row, now)
            return "pending"
        if answer.error_code is not None:
            self._finish(row, STATE_FAILED, f"{CODE_OPERATION_ERROR}:{answer.error_code}", now)
            logger.warning("search: operation %s ended with an error (%s)", row["id"], answer.error_code)
            return CODE_OPERATION_ERROR
        assert answer.raw_xml is not None
        try:
            results = self._results(answer.raw_xml)
        except ResultsUnreadable as exc:
            self._finish(row, STATE_FAILED, CODE_UNREADABLE, now)
            logger.warning("search: the results of operation %s are unreadable (%s)", row["id"], exc)
            return CODE_UNREADABLE
        if results.error_code not in (None, XML_NOTHING_FOUND):
            self._finish(row, STATE_FAILED, f"{CODE_SEARCH_ERROR}:{results.error_code}", now, results=0)
            logger.warning("search: operation %s answered a search error (%s)", row["id"], results.error_code)
            return CODE_SEARCH_ERROR
        params = json.loads(row["query_params"] or "{}")
        self._watch(period_canary(results, params.get("period"), asked_at=submitted or now), params.get("period"))
        ready_at = _ready_moment(answer.modified_at, submitted, now)
        if row["state"] == STATE_LATE:
            self._finish(row, STATE_CLOSED, CODE_LATE, now, results=results.total + results.dropped, ready_at=ready_at)
        else:
            self._update(
                "discovery_operations",
                row["id"],
                {"state": STATE_READY, "ready_at": ready_at, "results": results.total + results.dropped, "polls": row["polls"] + 1, "updated_at": now.isoformat()},
                states=(STATE_SUBMITTED,),
            )
        if row["query_id"]:
            self._update("discovery_queries", row["query_id"], {"results": results.total + results.dropped, "dropped": results.dropped})
        return STATE_READY

    def _again(self, row: Any, now: datetime) -> None:
        polls = int(row["polls"]) + 1
        self._update(
            "discovery_operations",
            row["id"],
            {"polls": polls, "next_poll_at": _later(now, poll_step_seconds(polls)), "updated_at": now.isoformat()},
            states=POLLED_STATES,
        )

    def _finish(self, row: Any, state: str, reason: str, now: datetime, *, results: int | None = None, ready_at: str | None = None) -> None:
        values: dict[str, Any] = {
            "state": state,
            "reason": reason,
            "polls": int(row["polls"]) + 1,
            "closed_at": now.isoformat(),
            "updated_at": now.isoformat(),
        }
        if results is not None:
            values["results"] = results
        if ready_at is not None:
            values["ready_at"] = ready_at
        self._update("discovery_operations", row["id"], values, states=(*POLLED_STATES, STATE_READY))

    def _close_unread(self, row: Any, now: datetime, *, done: bool | None, count: int | None) -> str:
        """I-D4: the operation of a topic that may no longer go out is closed with its results unread.

        The journal keeps the provider's state and the number of results; not
        one document of them is read or kept.
        """

        self._finish(row, STATE_CLOSED, CODE_TOPIC_NOT_ALLOWED, now, results=count)
        if row["query_id"] and count is not None:
            self._update("discovery_queries", row["query_id"], {"results": count})
        state = "unreadable" if done is None else ("done" if done else "running")
        logger.warning(
            "search: operation %s of a topic no longer allowed was closed unread (provider state %s, %s results)",
            row["id"],
            state,
            "unknown" if count is None else count,
        )
        return "closed_unread"

    def _results(self, raw_xml: bytes, gates: QueryGates | None = None) -> SearchResults:
        """The results of an answer, gate Q6 applied: a document on an excluded address is dropped unopened."""

        parsed = parse_results(raw_xml)
        if not parsed.documents:
            return parsed
        kept, _decision = (gates or self._query_gates()).q6([(document.url, document.title) for document in parsed.documents])
        documents = tuple(parsed.documents[position] for position in kept)
        return SearchResults(
            documents=documents,
            total=len(documents),
            dropped=len(parsed.documents) - len(documents),
            error_code=parsed.error_code,
            found=parsed.found,
            response_date=parsed.response_date,
        )

    def _watch(self, canary: PeriodCanary, period: str | None) -> None:
        if canary.status in (CANARY_NOT_APPLICABLE, CANARY_TOO_FEW):
            return
        with self._canary_lock:
            self._canary["checked"] += 1
            if canary.status == CANARY_TRIPPED:
                self._canary["tripped"] += 1
            self._canary_last = canary.status
        if canary.status == CANARY_TRIPPED:
            logger.warning(
                "search: the canary of period tripped: %d of %d dated results are older than %s -- the window may not act",
                canary.stale,
                canary.dated,
                period,
            )

    def read_results(self, operation: int, *, gates: QueryGates | None = None) -> SearchResults:
        """The results of a `ready` operation, gate Q6 applied, for the run that fetches its pages (step 2.9).

        I-D4 first: a topic that may no longer go out closes the operation
        unread (`SearchRefused` with `topic_not_allowed`). Inside
        `discovery_billing(budget=False)` on the payer of the row (U-9). The
        provider keeps the results 12 hours; after that the operation is
        `failed` (`expired`).
        """

        row = self._operation(operation)
        if row["state"] != STATE_READY:
            raise ValueError(f"operation is {row['state']}, not ready")
        now = self.clock()
        if not self._allowed(row):
            self._finish(row, STATE_CLOSED, CODE_TOPIC_NOT_ALLOWED, now)
            raise SearchRefused(CODE_TOPIC_NOT_ALLOWED)
        submitted = datetime.fromisoformat(row["submitted_at"]) if row["submitted_at"] else None
        if submitted is not None and now - submitted > RESULTS_KEPT:
            self._finish(row, STATE_FAILED, CODE_EXPIRED, now)
            raise SearchFailed(CODE_EXPIRED)
        self._require_configured()
        self.rate[_POLL].wait()
        with discovery_billing(self.service, row["account_id"], payer=row["payer_account_id"], budget=False):
            try:
                raw = self._get_operation(row["operation_id"])
            except Exception as exc:  # noqa: BLE001 - the caller tries again on its next turn
                if isinstance(exc, HTTPError) and exc.code == 404:
                    self._finish(row, STATE_FAILED, CODE_EXPIRED, now)
                    raise SearchFailed(CODE_EXPIRED) from exc
                raise SearchFailed(_failure_code(exc)) from exc
        try:
            answer = _read_operation(raw)
            if answer.raw_xml is None:
                raise ResultsUnreadable("no results in a ready operation")
            results = self._results(answer.raw_xml, gates)
        except ResultsUnreadable as exc:
            self._finish(row, STATE_FAILED, CODE_UNREADABLE, now)
            raise SearchFailed(CODE_UNREADABLE) from exc
        if row["query_id"]:
            self._update("discovery_queries", row["query_id"], {"results": results.total + results.dropped, "dropped": results.dropped})
        return results

    def close(self, operation: int, *, reason: str = CODE_CONSUMED) -> bool:
        """A `ready` operation whose results were taken is `closed` (step 2.9). Whether this call closed it."""

        now = self.clock().isoformat()
        return self._update(
            "discovery_operations", operation, {"state": STATE_CLOSED, "reason": reason, "closed_at": now, "updated_at": now}, states=(STATE_READY,)
        )

    def mark_late(self, run_id: str) -> int:
        """At a run's cutoff its operations not done yet are `late`: polled until done, then closed (step 2.9)."""

        db = self.service.db
        now = self.clock().isoformat()
        with db.lock:
            cursor = db.conn.execute(
                "UPDATE discovery_operations SET state = ?, reason = ?, updated_at = ? WHERE run_id = ? AND state = ?",
                (STATE_LATE, CODE_LATE, now, run_id, STATE_SUBMITTED),
            )
            db.conn.commit()
        return int(cursor.rowcount or 0)

    # --- the synchronous search -----------------------------------------------------------

    def search_sync(self, query: SearchQuery, scope: SearchScope, *, gates: QueryGates | None = None) -> SearchResults:
        """One synchronous search inside the caller's paid context: its results, gate Q6 applied.

        Before it leaves, what a deferred one passes; the day takes one unit of
        the 150 and one of the 30 (I-D6). A gate's refusal is journaled
        `blocked` and raised (`SearchRefused`); a failure of the outside is
        `SearchFailed`. HTTP 200 is billed; anything else is `failed` without a
        price (ADR-D04 item 5).
        """

        self._require_configured()
        payer = self._payer(MODEL_SYNC)
        self._require_mode(scope.account_id)
        self._require_run(scope, payer)
        now = self.clock()
        topic, conditions = self._topic_gate(scope.account_id, scope.topic_slug, scope.brief_version, scope.policy_version)
        decision, code = self._screen(query, topic, conditions, self._stale(), gates or self._query_gates())
        if code is not None:
            self._journal(scope, CHANNEL_SEARCH_SYNC, query.text, query.params(), decision.journal(), OUTCOME_BLOCKED, now)
            raise SearchRefused(code)
        reservation = limits.reserve(
            self.service.db,
            scope.account_id,
            [limits.Spend(limits.KIND_SEARCH, sync=True)],
            timezone=self.settings.timezone,
            now=now,
        )
        stop = self._send_gate(_SYNC, _WEB)
        if stop is not None:
            limits.release(self.service.db, reservation, now=now)
            raise SearchRefused(stop)
        data = json.dumps(query.body(self.settings.discovery_yandex_folder_id), ensure_ascii=False).encode("utf-8")
        self.rate[_SYNC].wait()
        try:
            query_id = self._journal(scope, CHANNEL_SEARCH_SYNC, query.text, query.params(), decision.journal(), OUTCOME_SENT, now)
        except Exception:
            limits.release(self.service.db, reservation, now=now)
            self._unsend(_SYNC, _WEB)
            raise
        try:
            raw = self._post_sync(data)
        except BillingRefused:
            # Stopped before it was built: it never left (G-S2 A-2).
            limits.release(self.service.db, reservation, now=self.clock())
            self._unsend(_SYNC, _WEB)
            self._update("discovery_queries", query_id, {"error": CODE_BILLING_REFUSED, "outcome": OUTCOME_NOT_SENT})
            raise
        except Exception as exc:  # noqa: BLE001 - a failure of the outside is the caller's answer
            moment = self.clock()
            code = _failure_code(exc)
            self.breakers[_WEB].record(False)
            never = _never_sent(exc)
            if never:
                limits.release(self.service.db, reservation, now=moment)
            self._update("discovery_queries", query_id, _failed_row(exc, code, never=never))
            self._record(scope, kind=KIND_SEARCH_SYNC, model=MODEL_SYNC, ok=False, moment=moment, raw_usage={"requests": 1, "mode": _SYNC}, error=code)
            logger.warning("search: a synchronous request failed (%s)", code)
            raise SearchFailed(CODE_NOT_SENT if never else code) from exc
        moment = self.clock()
        # HTTP 200: the request was served and is billed, whatever its body.
        self._record(scope, kind=KIND_SEARCH_SYNC, model=MODEL_SYNC, ok=True, moment=moment, raw_usage={"requests": 1, "mode": _SYNC})
        try:
            answer = json.loads(raw.decode("utf-8"))
            results = self._results(decode_raw_data(answer.get("rawData") if isinstance(answer, dict) else None), gates)
        except (ResultsUnreadable, UnicodeDecodeError, ValueError) as exc:
            self.breakers[_WEB].record(False)
            self._update("discovery_queries", query_id, {"error": CODE_UNREADABLE, "http_status": 200})
            raise SearchFailed(CODE_UNREADABLE) from exc
        self.breakers[_WEB].record(True)
        self._update(
            "discovery_queries",
            query_id,
            {"http_status": 200, "results": results.total + results.dropped, "dropped": results.dropped, "error": None if results.error_code in (None, XML_NOTHING_FOUND) else f"{CODE_SEARCH_ERROR}:{results.error_code}"},
        )
        if results.error_code not in (None, XML_NOTHING_FOUND):
            raise SearchFailed(f"{CODE_SEARCH_ERROR}:{results.error_code}")
        self._watch(period_canary(results, query.period, asked_at=now), query.period)
        return results

    # --- Wordstat -------------------------------------------------------------------------

    def wordstat_top(
        self,
        phrase: str,
        scope: SearchScope,
        *,
        regions: Sequence[str] = (),
        num_phrases: int = DEFAULT_WORDSTAT_PHRASES,
        gates: QueryGates | None = None,
    ) -> WordstatTop:
        """`GetTop` of Wordstat for the query plan of a brief's version (step 2.7), inside the caller's paid context.

        What a search passes but the window and the family filter, which
        Wordstat has not: the registers (I-D11), gate Q1 (I-D4), Q3(a)-(d).
        Three requests a version of the brief at most, ten a day an owner
        (R-D21), eighty an hour the cloud. The whole of the request's account
        is this method's -- the planner reserves and journals nothing of it
        (`ClientWordstat`): one unit of the day, one row of the journal, one
        row of the ledger a request. Refused before the network
        (`SearchRefused`, `SearchLimitReached`, `DiscoveryOff`); a request that
        certainly never left is `SearchFailed` with `not_sent`, its unit given
        back and its row `not_sent`; any other `SearchFailed` may have reached
        the provider and counts among the three.
        """

        text = " ".join(str(phrase or "").split())
        if not text or len(text) > PHRASE_MAX_CHARS:
            raise ValueError(f"a Wordstat phrase is 1 to {PHRASE_MAX_CHARS} characters")
        _bounded(num_phrases, 1, WORDSTAT_MAX_PHRASES, "num_phrases")
        wanted = tuple(regions)
        if len(wanted) > WORDSTAT_MAX_REGIONS or not all(isinstance(region, str) and _DIGITS.fullmatch(region) for region in wanted):
            raise ValueError("regions are at most 100 ids of regions, digits")
        self._require_configured()
        payer = self._payer(MODEL_WORDSTAT_TOP)
        self._require_mode(scope.account_id)
        self._require_run(scope, payer)
        now = self.clock()
        stale = self._stale()
        topic, conditions = self._topic_gate(scope.account_id, scope.topic_slug, scope.brief_version, scope.policy_version)
        screen = gates or self._query_gates()
        strict = "strict_q3" in conditions
        decision = QueryDecision(
            (topic, screen.q3a(text, strict=strict), screen.q3b(text), screen.q3c(text), screen.q3d(text)),
            {"registers": {"stale": list(stale)}},
        )
        params = {"numPhrases": num_phrases, **({"regions": list(wanted)} if wanted else {})}
        code: str | None = None
        if stale:
            code = CODE_REGISTERS_STALE
        elif topic.blocks:
            code = CODE_TOPIC_NOT_ALLOWED
        elif not decision.allowed:
            code = CODE_QUERY_BLOCKED
        if code is not None:
            self._journal(scope, CHANNEL_WORDSTAT, text, params, decision.journal(), OUTCOME_BLOCKED, now)
            raise SearchRefused(code)
        # Asked first without a reservation, so that a spent version costs no
        # unit of the day; the row below is what decides.
        if self._wordstat_asked(scope) >= WORDSTAT_PER_BRIEF_VERSION:
            raise SearchRefused(CODE_WORDSTAT_PER_BRIEF)
        reservation = limits.reserve(
            self.service.db, scope.account_id, [limits.Spend(limits.KIND_WORDSTAT)], timezone=self.settings.timezone, now=now
        )
        stop = self._send_gate(_WORDSTAT, _WORDSTAT)
        if stop is not None:
            limits.release(self.service.db, reservation, now=now)
            raise SearchRefused(stop)
        body: dict[str, Any] = {"phrase": text, "numPhrases": str(num_phrases), "folderId": self.settings.discovery_yandex_folder_id}
        if wanted:
            body["regions"] = list(wanted)
        self.rate[_WORDSTAT].wait()
        try:
            query_id = self._claim_wordstat(scope, text, params, decision.journal(), now)
        except Exception:
            limits.release(self.service.db, reservation, now=now)
            self._unsend(_WORDSTAT, _WORDSTAT)
            raise
        if query_id is None:
            # Another thread, or another process before a restart, took the last of the three.
            limits.release(self.service.db, reservation, now=now)
            self._unsend(_WORDSTAT, _WORDSTAT)
            raise SearchRefused(CODE_WORDSTAT_PER_BRIEF)
        try:
            raw = self._post_wordstat(json.dumps(body, ensure_ascii=False).encode("utf-8"))
        except BillingRefused:
            # Stopped before it was built: it never left, and it is none of the version's three (G-S2 A-2).
            limits.release(self.service.db, reservation, now=self.clock())
            self._unsend(_WORDSTAT, _WORDSTAT)
            self._update("discovery_queries", query_id, {"error": CODE_BILLING_REFUSED, "outcome": OUTCOME_NOT_SENT})
            raise
        except Exception as exc:  # noqa: BLE001 - a failure of the outside is the caller's answer
            moment = self.clock()
            code = _failure_code(exc)
            self.breakers[_WORDSTAT].record(False)
            never = _never_sent(exc)
            if never:
                limits.release(self.service.db, reservation, now=moment)
            self._update("discovery_queries", query_id, _failed_row(exc, code, never=never))
            self._record(scope, kind=KIND_WORDSTAT, model=MODEL_WORDSTAT_TOP, ok=False, moment=moment, raw_usage={"requests": 1}, error=code)
            logger.warning("search: a Wordstat request failed (%s)", code)
            raise SearchFailed(CODE_NOT_SENT if never else code) from exc
        moment = self.clock()
        self._record(scope, kind=KIND_WORDSTAT, model=MODEL_WORDSTAT_TOP, ok=True, moment=moment, raw_usage={"requests": 1})
        try:
            answer = parse_wordstat(raw)
        except ResultsUnreadable as exc:
            self.breakers[_WORDSTAT].record(False)
            self._update("discovery_queries", query_id, {"error": CODE_UNREADABLE, "http_status": 200})
            raise SearchFailed(CODE_UNREADABLE) from exc
        self.breakers[_WORDSTAT].record(True)
        self._update("discovery_queries", query_id, {"http_status": 200, "results": len(answer.results)})
        return answer

    @staticmethod
    def _wordstat_key(scope: SearchScope) -> tuple[Any, ...]:
        """The parameters of `_WORDSTAT_ASKED` for the version of `scope`."""

        return (KIND_QUERY, CHANNEL_WORDSTAT, OUTCOME_SENT, scope.account_id, scope.topic_slug, scope.brief_version)

    def _wordstat_asked(self, scope: SearchScope) -> int:
        """The Wordstat requests of the version that may have reached the provider."""

        db = self.service.db
        with db.lock:
            row = db.conn.execute(_WORDSTAT_ASKED, self._wordstat_key(scope)).fetchone()
        return int(row[0])

    def _claim_wordstat(
        self, scope: SearchScope, text: str, params: Mapping[str, Any], gates_json: Mapping[str, Any], now: datetime
    ) -> int | None:
        """The row of a Wordstat request, `sent`, written before it leaves -- only while one of the three is left.

        One statement under `db.lock`: the row is inserted only if the version
        has fewer than three rows that may have reached the provider, so a
        restart or a second thread cannot make a fourth. Its id, or `None`.
        """

        db = self.service.db
        values = self._journal_values(scope, CHANNEL_WORDSTAT, text, params, gates_json, OUTCOME_SENT, now)
        with db.lock:
            try:
                cursor = db.conn.execute(
                    f"INSERT INTO discovery_queries({_JOURNAL_COLUMNS}) "
                    f"SELECT {', '.join('?' for _ in values)} WHERE ({_WORDSTAT_ASKED}) < ?",
                    (*values, *self._wordstat_key(scope), WORDSTAT_PER_BRIEF_VERSION),
                )
                db.conn.commit()
            except Exception:
                db.conn.rollback()
                raise
        # `lastrowid` keeps the connection's last insert when nothing was inserted.
        return int(cursor.lastrowid) if cursor.rowcount == 1 and cursor.lastrowid else None

    # --- what /readyz will show (step 3.9) ------------------------------------------------

    def report(self) -> dict[str, object]:
        """Aggregates and codes only (I-D12): the breakers, the hour's requests, the canary of `period`."""

        with self._canary_lock:
            canary = {"checked": self._canary["checked"], "tripped": self._canary["tripped"], "last": self._canary_last}
        return {
            "breakers": {name: breaker.state() for name, breaker in self.breakers.items()},
            "open_s": {
                name: round(opened, 1)
                for name, breaker in self.breakers.items()
                if (opened := breaker.opened_for()) is not None
            },
            "hour": {name: budget.used() for name, budget in self.hourly.items()},
            "canary": canary,
        }


def _ready_moment(modified_at: str | None, submitted: datetime | None, now: datetime) -> str:
    """When the operation was done: the provider's `modifiedAt` when it is a moment between its submission and now."""

    if modified_at:
        moment = datetime.fromisoformat(modified_at)
        if (submitted is None or moment >= submitted) and moment <= now:
            return moment.isoformat()
    return now.isoformat()


def _units(reservation: limits.Reservation) -> list[limits.Reservation]:
    """A reservation of `n` units of a day, as `n` reservations of one: each goes back on its own (I-D6)."""

    count = max((item[3] for item in reservation.items), default=0)
    return [
        limits.Reservation(
            account_id=reservation.account_id,
            local_day=reservation.local_day,
            items=tuple((kind, mode, topic, 1) for kind, mode, topic, _n in reservation.items),
        )
        for _ in range(count)
    ]
