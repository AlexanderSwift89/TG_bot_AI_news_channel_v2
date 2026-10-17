"""The vectors of Discovery v2: AI Studio `textEmbedding`, a cache shared by the owners, the ledger in batches (step DS-3.1).

`docs/discovery/05-ranking.md` §1 and §5, plan step 3.1 and §2.3, decision
R-D28, clarification U-8, ADR-D02 and ADR-D04 item 6. A paid module
(`PAID_MODULES` of `app/discovery/paid.py`): every function that reaches the
transport opens with `require_billing(provider=..., model=...)` -- outside
`discovery_billing`, under a service lock, or for a pair the ledger cannot
price, nothing is sent (I-D2, I-D3, I-D8; the AST test of
`tests/test_owner_billing.py` holds the first statement). A call asks the same
on its own thread before it queues anything.

**What was checked against the provider's own sources, 2026-10-12.** The pages
of aistudio.yandex.ru answer a robot with a captcha, so nothing here rests on a
retelling of them.

- The proto, `github.com/yandex-cloud/cloudapi`, master at `5978476`:
  `yandex/cloud/ai/foundation_models/v1/embedding/embedding_service.proto`
  (last changed in `e17a117`, 2026-10-01, a link in a comment; the fields are
  those of May): `EmbeddingsService.TextEmbedding`,
  `POST /foundationModels/v1/textEmbedding`. The request: `model_uri`, `text`
  and `dim` -- a `google.protobuf.Int64Value` "to specify embedding dimension
  for models that support multi-dimensional outputs". The answer: `embedding`
  (repeated double), `num_tokens` (int64), `model_version`. One text a
  request: the method takes no batch.
- The JSON form is the proto's in lowerCamelCase, an int64 written as a string
  -- `{"modelUri", "text", "dim": "256"}` and `{"embedding", "numTokens",
  "modelVersion"}` -- as the REST reference in the sources of the
  documentation prints it (`github.com/yandex-cloud/docs`, snapshot `c0f85ec`
  of 2026-03-02, `en/ai-studio/embeddings/api-ref/Embeddings/textEmbedding.md`).
- The host: the registry of Yandex Cloud endpoints
  (`https://api.cloud.yandex.net/endpoints`) names `llm.api.cloud.yandex.net:443`
  for `ai-foundation-models`.
- Authorisation (`en/_includes/ai-studio/ai-before-beginning.md`, the same
  snapshot): a service account's API key as `Authorization: Api-Key <key>`,
  and no folder in a header -- the service takes the folder the account lives
  in -- but the folder in the model's URI, `emb://<folder>/<model>/latest`.
  The role: `ai.languageModels.user` on the folder
  (`en/ai-studio/concepts/embeddings.md`). The scope of the key:
  `yc.ai.foundationModels.execute`, "the AI Studio API" -- the list of its
  specialised APIs has the Embeddings API, while `yc.ai.languageModels.execute`
  names the Text Generation API alone (`en/iam/concepts/authorization/api-key.md`,
  master `5b36f97` of 2026-10-10; `en/ai-studio/concepts/api.md`, the
  snapshot). The account is `signal-desk-discovery` (decision R-D37), the one
  of the second voice and of the search: `DISCOVERY_YANDEX_API_KEY`,
  `DISCOVERY_YANDEX_FOLDER_ID`.
- The models. The documentation as long as it was mirrored on GitHub (until
  2026-03-17) and the provider's SDK (`yandex-ai-studio-sdk`, master `e30f36c`
  of 2026-08-30, `doc` and `query` by their well-known names) know
  `text-search-doc` and `text-search-query`, 256 values (`emb-vector: 256` of
  `presets.yaml`). `text-embeddings-v2-doc` and `-query`, with `dim` of 128,
  256, 512 or 768, are known from the index of the provider's page alone
  (`05` §1.1). So the model is the platform's parameter (`discovery_embedding`
  below), v2 by default as the plan has it, and checked once the key is issued
  (plan §6, «Включение по §13», step 7).

**256 values.** A model of the v2 family is asked for them by `dim`; the
older one answers 256 of its own and is sent no `dim` -- the proto gives it to
"models that support multi-dimensional outputs" only. Either way the length of
every answer is checked: a vector of another length is no vector and is never
kept. The price does not depend on the length (`11` O3.1); 256 is the
provider's default and 1 KiB a vector as float32 (`05` §1.5).

**The cache** is `embeddings` of the search file (`app/discovery/store.py`,
ADR-D03 item 7): the key is `(provider, model, dims, sha256 of the text)`, the
model's version a value. The vectors of the candidates -- public texts -- are
shared by every owner and day: a text met again is not paid for again. Its
term is three days from its last use, a selected one's thirty (`keep_selected`),
and the `discovery` job's retention drops the rest (plan §2.3). A vector made
by another version of the model than the one the provider answers now is not
handed out with the new ones: it is asked again (`05` §1.5). The vectors of a
brief's facets (`-query`) are the owner's words: they never reach the shared
file -- an owner's cache in memory keeps them (`05` §5.3, "Передать ролям",
role 8) --, and so are the plan's conditional headlines, which the `-doc`
model reads (`embed_private_documents`, step DS-3.3).

**Limits.** 8 requests a second for the process, 80 % of the cloud's 10, the
rest the laboratory's (`11` O4.3-O4.4, risk R5); at most `WORKERS` requests at
a time, on a pool made by `paid.paid_pool`, every task queued through
`paid.submit_in_context` -- a pool thread inherits nothing, and the copy of the
caller's context is what carries the payer and the open paid context to it
(risk R2). Ten seconds a request; two more tries at most, on 429, 5xx and a
dropped connection, never after the turn's time. The breaker of the search
(`app/discovery/search_client.py`) guards the provider: five failures in a row
or half of the last ten minutes -- nothing is sent for fifteen minutes, then
one request tries. What is not sent is `deferred`; the next turn asks again,
and the cache keeps what was paid for.

**The ledger** (R-D28, ADR-D04 item 6): a row a batch of at most 50 requests,
retries counted, written after the fiftieth and at the end of a call by the
thread that called -- the open paid context's payer. `input_tokens` is the sum
the provider counted; `raw_usage` holds the number of requests and of failed
ones, never a text. The model is the bare id (U-8), never `emb://...`. The
row is written before the vectors it paid for are kept: a vector the ledger
has not seen is never in the cache. A restart loses at most 49 requests, about
a kopeck.

**The reserve adapter: GigaChat Embeddings** (`05` §1.4; 99 C6). GigaChat
API, `POST /v1/embeddings` on the host of v1's chat (`GIGACHAT_BASE_URL`),
`{"model", "input": [texts]}`, the access token by v1's OAuth exchange with
`GIGACHAT_API_KEY` (developers.sber.ru, «Создать эмбеддинг», updated
2026-10-07): `Embeddings`, `Embeddings-2`, `EmbeddingsGigaR`, no `dim` -- the
vector is the model's own, 1 024 values for `Embeddings`, another series that
never mixes with Yandex's. Up to 16 texts a request, one request at a time
(one stream for a physical person). The ledger has no built-in rate for it --
Sber's packages are sold to its existing clients only, and the new ones pay
through cloud.ru (`11` O1, O5-13) -- so until an administrator enters one,
`require_billing` refuses the adapter before its first request: it is off
until it has a price. It is never used for a restricted topic (role 7: GigaChat
refuses those). The platform has one model at a time (`05`, «Передать ролям»,
role 3): switching is the administrator's command, and a new series of vectors.

**Locks.** None around the network: the store's lock for its rows, `db.lock`
for the ledger and the choice, one at a time, and never while waiting for a
request (I-D2). No address, text or brief goes into a log line (I-D12).
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import threading
import time
import unicodedata
import uuid
from array import array
from collections import Counter, OrderedDict
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import UTC
from http.client import HTTPException
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol
from urllib.error import HTTPError, URLError

from app.discovery import modes, paid
from app.discovery.paid import require_billing
from app.discovery.search_client import BREAKER_OPEN, CircuitBreaker, RateLimiter
from app.discovery.store import LEAD_MAX_CHARS, SELECTED_VECTOR_DAYS, VECTOR_DAYS, text_digest
from app.http_client import InsecureAddress, ResponseTooLarge, direct
from app.time_utils import utc_now_naive
from app.usage_tracking import KIND_EMBEDDING, STATUS_FAILED, STATUS_OK, UsageRecord, new_call_id, stamp_scope

if TYPE_CHECKING:  # pragma: no cover - typing only
    from datetime import datetime

    from app.db import Database
    from app.service import AINewsService

logger = logging.getLogger(__name__)

# --- the provider ----------------------------------------------------------------------------

# The ledger's pairs (`BUILTIN_RATES` of `app/usage_pricing.py`, step DS-0.5).
PROVIDER_YANDEX = "yandexai"
PROVIDER_GIGACHAT = "gigachat"
PROVIDERS = (PROVIDER_YANDEX, PROVIDER_GIGACHAT)
DOC_MODEL = "text-embeddings-v2-doc"
QUERY_MODEL = "text-embeddings-v2-query"
DIMS = 256
GIGACHAT_MODEL = "Embeddings"
# `Embeddings` and `Embeddings-2` answer 1 024 values, `EmbeddingsGigaR` 2 560 (`05` §1.1).
GIGACHAT_DIMS = 1024

EMBEDDING_URL = "https://llm.api.cloud.yandex.net/foundationModels/v1/textEmbedding"
# The models given `dim`: the v2 family. The older one answers 256 of its own.
DIM_MODEL_PREFIXES = ("text-embeddings-",)

# --- the numbers -----------------------------------------------------------------------------

# 80 % of the cloud's quota of 10 requests a second (`11` O4.3; risk R5).
REQUESTS_PER_SECOND = 8
# Requests at a time: a request takes a few hundred milliseconds, so one
# thread would not reach the eight a second the limiter allows.
WORKERS = 4
# `11` O4.4: ten seconds a request, two more tries on 429, 5xx and a dropped connection.
TIMEOUT_SECONDS = 10.0
MAX_RETRIES = 2
RETRY_PAUSES = (0.5, 1.0)
# 768 doubles written as JSON are some 18 KiB; a quarter of that ceiling is an honest answer.
ANSWER_MAX_BYTES = 128 * 1024
# R-D28: a ledger row at least every 50 requests.
BATCH_REQUESTS = 50
# What is embedded: «Заголовок. Лид» -- the title and at most 600 characters
# of the lead (`05` §1.5) -- or a facet of a brief. The model reads up to
# 2 048 tokens; this many characters stay far below them.
TITLE_MAX_CHARS = 400
INPUT_MAX_CHARS = 2000
# The owners' facets kept in memory, across the turns of their runs.
QUERY_CACHE_SIZE = 2048

GIGACHAT_TEXTS_PER_REQUEST = 16
GIGACHAT_TIMEOUT_SECONDS = 30.0
GIGACHAT_ANSWER_MAX_BYTES = 2 * 1024 * 1024
GIGACHAT_OAUTH_TIMEOUT_SECONDS = 20.0
GIGACHAT_OAUTH_MAX_BYTES = 64 * 1024
# A token is not used in its last minute; without an `expires_at` it lives 30 minutes (v1's rule).
GIGACHAT_TOKEN_MARGIN_MS = 60_000
GIGACHAT_TOKEN_LIFE_MS = 30 * 60 * 1000
_CHAT_PATH = "/chat/completions"

# What a text is for: a candidate's «заголовок. лид», a facet of a brief, or a
# text of the owner's own the `-doc` model reads -- the plan's conditional
# headlines (`hyde_texts`, `05` §3.1), the owner's words like a facet: kept in
# the owner's memory with the facets, never in the shared file (step DS-3.3).
KIND_DOC = "doc"
KIND_QUERY = "query"
KIND_PRIVATE_DOC = "doc_private"
_OWNER_KINDS = (KIND_QUERY, KIND_PRIVATE_DOC)

# What became of a text.
CACHED = "cached"
EMBEDDED = "embedded"
FAILED = "failed"
DEFERRED = "deferred"

# Why a text has no vector: codes, never a provider's words.
REASON_EMPTY = "empty_text"
REASON_NOT_CONFIGURED = "not_configured"
REASON_OUT_OF_TIME = "out_of_time"
REASON_BREAKER = "breaker_open"
REASON_UNREADABLE = "unreadable"
REASON_DIMS = "wrong_dims"
REASON_REFUSED = "refused"
CODE_RESTRICTED_TOPIC = "gigachat_restricted_topic"

# The platform's choice: `runtime_settings.discovery_embedding` (plan §2.3; `05`, «Параметры»).
EMBEDDING_SETTING_KEY = "discovery_embedding"
_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
_MAX_DIMS = 4096
_VERSION_MAX_CHARS = 64

_TRANSIENT_STATUSES = frozenset({408, 425, 429, 500, 502, 503, 504})
_AUTH_STATUSES = frozenset({401, 403})


class EmbeddingsRefused(ValueError):
    """A call the client refused before anything was sent. `code` says why."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class PostBytes(Protocol):
    """Send `data` to `url` and return the answer's body, read up to `max_bytes`: `direct.post_bytes`'s shape."""

    def __call__(self, url: str, data: bytes, *, max_bytes: int, timeout: float, headers: dict[str, str]) -> bytes: ...


# --- what a call gives -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Vector:
    """The vector of one text -- float32 values, as kept -- or why there is none."""

    sha256: str
    status: str
    provider: str
    model: str
    dims: int
    values: tuple[float, ...] | None = None
    model_version: str | None = None
    reason: str | None = None

    @property
    def ok(self) -> bool:
        return self.values is not None

    @property
    def series(self) -> tuple[str, str, int, str]:
        """What this vector may be compared with: one provider, model, length and version (`05` §1.5)."""

        return (self.provider, self.model, self.dims, self.model_version or "")


@dataclass(frozen=True, slots=True)
class Embeddings:
    """The vectors of one call, in the order of its texts, and what the call spent."""

    provider: str
    model: str
    dims: int
    vectors: tuple[Vector, ...]
    requests: int = 0
    tokens: int = 0
    ledger_rows: int = 0

    def counts(self) -> dict[str, int]:
        """How many texts ended how: cached, embedded, failed, deferred."""

        return dict(Counter(vector.status for vector in self.vectors))


@dataclass(frozen=True, slots=True)
class EmbeddingChoice:
    """The embedding model of the platform: one at a time (`05`, «Передать ролям», role 3)."""

    provider: str = PROVIDER_YANDEX
    doc_model: str = DOC_MODEL
    query_model: str = QUERY_MODEL
    dims: int = DIMS

    def model(self, kind: str) -> str:
        return self.query_model if kind == KIND_QUERY else self.doc_model

    def as_dict(self) -> dict[str, object]:
        return {"provider": self.provider, "doc_model": self.doc_model, "query_model": self.query_model, "dims": self.dims}


DEFAULT_CHOICE = EmbeddingChoice()
GIGACHAT_CHOICE = EmbeddingChoice(PROVIDER_GIGACHAT, GIGACHAT_MODEL, GIGACHAT_MODEL, GIGACHAT_DIMS)


# --- what is embedded --------------------------------------------------------------------------


def prepare_text(text: str | None) -> str:
    """A text as it is embedded and hashed: NFC, no control characters, single spaces, `INPUT_MAX_CHARS` at most.

    The same words give the same text, and so the same key of the cache,
    whichever owner's run or feed brought them.
    """

    normalized = unicodedata.normalize("NFC", text or "")
    printable = "".join(character if character.isprintable() else " " for character in normalized)
    return " ".join(printable.split())[:INPUT_MAX_CHARS]


def document_text(title: str | None, lead: str | None) -> str:
    """A candidate's input (`05` §1.5): «Заголовок. Лид» -- the title, then at most 600 characters of the lead.

    No name of the source and no date: they are features of the formula, not
    the meaning of the text, and less room for an injection.
    """

    head = " ".join((title or "").split())[:TITLE_MAX_CHARS]
    body = " ".join((lead or "").split())[:LEAD_MAX_CHARS]
    if head and body:
        return f"{head if head.endswith(('.', '!', '?', '…')) else head + '.'} {body}"
    return head or body


# --- the platform's choice ---------------------------------------------------------------------


def _model_id(name: str, value: object) -> str:
    text = str(value).strip() if isinstance(value, str) else ""
    if not _MODEL_ID.fullmatch(text):
        raise ValueError(f"{name} must be a model id: Latin letters, digits, '.', '_' or '-'")
    return text


def _dims(value: object) -> int:
    text = str(value).strip() if isinstance(value, (int, str)) and not isinstance(value, bool) else ""
    if not text.isascii() or not text.isdigit() or not 1 <= int(text) <= _MAX_DIMS:
        raise ValueError(f"dims must be a whole number from 1 to {_MAX_DIMS}")
    return int(text)


_CHOICE_NAMES = ("provider", "doc_model", "query_model", "dims")


def choice_from(values: Mapping[str, object]) -> EmbeddingChoice:
    """A choice from its stored or typed fields; a field not given is the provider's default. `ValueError` if not one."""

    unknown = sorted(set(values) - set(_CHOICE_NAMES))
    if unknown:
        raise ValueError(f"no embedding setting is called {unknown[0]}")
    provider = str(values.get("provider") or PROVIDER_YANDEX).strip()
    if provider not in PROVIDERS:
        raise ValueError(f"the embedding provider must be one of {', '.join(PROVIDERS)}")
    base = DEFAULT_CHOICE if provider == PROVIDER_YANDEX else GIGACHAT_CHOICE
    return EmbeddingChoice(
        provider=provider,
        doc_model=_model_id("doc_model", values.get("doc_model", base.doc_model)),
        query_model=_model_id("query_model", values.get("query_model", base.query_model)),
        dims=_dims(values.get("dims", base.dims)),
    )


def _stored(raw: str | None) -> dict[str, object]:
    if not raw:
        return {}
    try:
        stored = json.loads(raw)
    except ValueError:
        return {}
    return stored if isinstance(stored, dict) else {}


def load_choice(db: Database) -> EmbeddingChoice:
    """The model in force: the administrator's, else Yandex v2 of 256 values. A stored value that is not one is logged."""

    with db.lock:
        raw = db.read_runtime_setting(EMBEDDING_SETTING_KEY)
    if not raw:
        return DEFAULT_CHOICE
    stored = _stored(raw)
    try:
        if not stored:
            raise ValueError("not a JSON object")
        return choice_from(stored)
    except ValueError as exc:
        logger.warning("discovery embeddings: the stored choice is not one (%s); the default is in force", exc)
        return DEFAULT_CHOICE


def store_choice(db: Database, changes: Mapping[str, object], *, by: str | None) -> EmbeddingChoice:
    """Set the platform's model by name, checked before anything is written. What is in force after.

    Another provider starts from its own defaults: a model of one provider is
    not a model of the other.
    """

    with db.lock:
        stored = _stored(db.read_runtime_setting(EMBEDDING_SETTING_KEY))
        merged = dict(stored)
        if "provider" in changes and str(changes["provider"]).strip() != str(stored.get("provider") or PROVIDER_YANDEX):
            merged = {}
        merged.update(changes)
        choice = choice_from(merged)
        db.write_runtime_setting(EMBEDDING_SETTING_KEY, json.dumps(choice.as_dict(), sort_keys=True), updated_by=by)
    return choice


# --- reading an answer -------------------------------------------------------------------------


def _number(value: object) -> float | None:
    """A double of the proto: a JSON number, or the string the reference prints for it."""

    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str) and len(value) <= 40:
        try:
            number = float(value)
        except ValueError:
            return None
    else:
        return None
    return number if number == number and abs(number) != float("inf") else None


def _float32(values: Sequence[float]) -> tuple[float, ...]:
    """The values as float32 gives them back: a vector made now equals the one read from the cache."""

    return tuple(array("f", values))


def _values(raw: object, dims: int) -> tuple[tuple[float, ...] | None, str | None]:
    if not isinstance(raw, list):
        return None, REASON_UNREADABLE
    numbers = [_number(value) for value in raw]
    if any(number is None for number in numbers):
        return None, REASON_UNREADABLE
    if len(numbers) != dims:
        return None, REASON_DIMS
    return _float32([number for number in numbers if number is not None]), None


def _count(value: object) -> int | None:
    """An int64 count -- a number or the string of one -- or `None`."""

    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 18:
        return int(value)
    return None


def _version(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if text and len(text) <= _VERSION_MAX_CHARS and text.isprintable() else None


def read_text_embedding(raw: bytes, dims: int) -> tuple[tuple[float, ...] | None, int | None, str | None, str | None]:
    """An answer of `textEmbedding`: `(values, tokens, model version, reason)`; no values without a reason."""

    try:
        answer = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None, None, None, REASON_UNREADABLE
    if not isinstance(answer, dict):
        return None, None, None, REASON_UNREADABLE
    values, reason = _values(answer.get("embedding"), dims)
    return values, _count(answer.get("numTokens")), _version(answer.get("modelVersion")), reason


def read_gigachat_embeddings(
    raw: bytes, count: int, dims: int
) -> tuple[list[tuple[tuple[float, ...] | None, int | None, str | None]], str | None]:
    """An answer of GigaChat's `/embeddings` for `count` texts: per text `(values, tokens, reason)`, or the reason of all."""

    try:
        answer = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return [], REASON_UNREADABLE
    data = answer.get("data") if isinstance(answer, dict) else None
    if not isinstance(data, list):
        return [], REASON_UNREADABLE
    found: list[tuple[tuple[float, ...] | None, int | None, str | None]] = [(None, None, REASON_UNREADABLE)] * count
    for item in data:
        if not isinstance(item, dict):
            continue
        index = item.get("index")
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < count:
            continue
        values, reason = _values(item.get("embedding"), dims)
        usage = item.get("usage")
        tokens = _count(usage.get("prompt_tokens")) if isinstance(usage, dict) else None
        found[index] = (values, tokens, reason)
    return found, None


def gigachat_embeddings_url(chat_url: str) -> str | None:
    """`/v1/embeddings` beside v1's `/v1/chat/completions`, on whichever host `GIGACHAT_BASE_URL` names."""

    text = (chat_url or "").strip()
    if not text.endswith(_CHAT_PATH):
        return None
    return text[: -len(_CHAT_PATH)] + "/embeddings"


def _failure_code(exc: BaseException) -> str:
    """`HTTP 503`, or the class of the failure: a provider's body may echo the text, a code never does."""

    if isinstance(exc, HTTPError):
        return f"HTTP {exc.code}"
    return type(exc).__name__


def _transient(exc: BaseException) -> bool:
    """A failure worth another try: a rate limit, a server's error, a connection that dropped or never opened."""

    if isinstance(exc, HTTPError):
        return exc.code in _TRANSIENT_STATUSES
    if isinstance(exc, (InsecureAddress, ResponseTooLarge)):
        return False
    return isinstance(exc, (URLError, TimeoutError, ConnectionError, HTTPException))


# --- the client --------------------------------------------------------------------------------


@dataclass(slots=True)
class _Answer:
    """One text's outcome: its vector, or why not; `deferred` -- never sent."""

    sha256: str
    values: tuple[float, ...] | None = None
    model_version: str | None = None
    reason: str | None = None
    deferred: bool = False


@dataclass(slots=True)
class _Exchange:
    """The requests of one exchange -- a text of AI Studio, a handful of GigaChat's -- and what they gave."""

    answers: list[_Answer] = field(default_factory=list)
    requests: int = 0  # every request sent, the retries among them
    failed: int = 0  # of them, the ones without an answer of 200
    tokens: int = 0  # as the provider counted them in its answers of 200
    missing: int = 0  # answers of 200 that did not say their tokens
    error: str | None = None  # the code of the last failure


class _Batch:
    """The ledger row being filled, and the vectors it paid for (R-D28, ADR-D04 item 6).

    At most `BATCH_REQUESTS` requests, retries counted: a row is written before
    an exchange would take it past them, after the fiftieth, and at the end of
    the call. The row first, then the vectors into the cache.
    """

    def __init__(self, write: Callable[[_Batch], None], keep: Callable[[list[_Answer]], None]) -> None:
        self._write = write
        self._keep = keep
        self.rows = 0
        self.requests_total = 0
        self.tokens_total = 0
        self._reset()

    def _reset(self) -> None:
        self.requests = 0
        self.failed = 0
        self.tokens = 0
        self.missing = 0
        self.error: str | None = None
        self.answers: list[_Answer] = []

    def add(self, exchange: _Exchange) -> None:
        if exchange.requests == 0:
            return
        if self.requests and self.requests + exchange.requests > BATCH_REQUESTS:
            self.flush()
        self.requests += exchange.requests
        self.failed += exchange.failed
        self.tokens += exchange.tokens
        self.missing += exchange.missing
        self.error = exchange.error or self.error
        self.answers.extend(answer for answer in exchange.answers if answer.values is not None)
        if self.requests >= BATCH_REQUESTS:
            self.flush()

    def flush(self) -> None:
        if not self.requests:
            return
        self._write(self)
        self._keep(self.answers)
        self.rows += 1
        self.requests_total += self.requests
        self.tokens_total += self.tokens
        self._reset()


class EmbeddingClient:
    """The vectors of one process: its limiter, breaker and pool, the cache of the search file, the owners' facets.

    One per service (`AINewsService.embeddings`): the quota is the cloud's, so
    the limiter is the process's. A test hands its own transport and clocks.
    """

    def __init__(
        self,
        service: AINewsService,
        *,
        post_bytes: PostBytes | None = None,
        clock: Callable[[], datetime] = utc_now_naive,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        record_usage: Callable[[UsageRecord], None] | None = None,
        workers: int = WORKERS,
    ) -> None:
        if workers < 1:
            raise ValueError("the vectors take at least one thread")
        self.service = service
        # Named for the transports of `app/http_client.py`, so the AST test of
        # the paid modules sees `self.post_bytes(...)` for what it is.
        self.post_bytes: PostBytes = post_bytes or direct.post_bytes
        self.clock = clock
        self._monotonic = monotonic
        self._sleep = sleep
        self._sink = record_usage or service._store_usage
        self.workers = workers
        self.rate = RateLimiter(REQUESTS_PER_SECOND, monotonic=monotonic, sleep=sleep)
        self.breaker = CircuitBreaker(monotonic=monotonic)
        self._pool: ThreadPoolExecutor | None = None
        self._pool_lock = threading.Lock()
        # The version the provider answers now, by (provider, model, dims).
        self._versions: dict[tuple[str, str, int], str] = {}
        self._versions_lock = threading.Lock()
        # The owners' facets: (owner, provider, model, dims, sha256) -> (values, version).
        self._queries: OrderedDict[tuple[str, str, str, int, str], tuple[tuple[float, ...], str | None]] = OrderedDict()
        self._queries_lock = threading.Lock()
        self._token: tuple[str, int] | None = None
        self._token_lock = threading.Lock()

    # --- settings ---------------------------------------------------------------------------

    @property
    def settings(self):
        return self.service.settings

    def choice(self) -> EmbeddingChoice:
        return load_choice(self.service.db)

    def configured(self, provider: str) -> bool:
        if provider == PROVIDER_GIGACHAT:
            return bool(self.settings.gigachat_api_key) and gigachat_embeddings_url(self.settings.gigachat_base_url) is not None
        return bool(self.settings.discovery_yandex_api_key) and bool(self.settings.discovery_yandex_folder_id)

    def close(self) -> None:
        with self._pool_lock:
            pool, self._pool = self._pool, None
        if pool is not None:
            pool.shutdown(wait=True)

    # --- the calls --------------------------------------------------------------------------

    def embed_documents(
        self, texts: Sequence[str], *, owner: str, until: float | None = None, restricted: bool = False
    ) -> Embeddings:
        """The vectors of candidates' texts (`document_text`), from the shared cache or the provider.

        `owner` -- whose run asks: nothing is sent for an owner whose
        effective mode is `off`. `until` -- the moment of the monotonic clock
        after which no request starts (the turn's time); what is left is
        `deferred`. `restricted` -- the topic is restricted: no GigaChat.
        """

        return self._embed(KIND_DOC, texts, owner=owner, until=until, restricted=restricted)

    def embed_queries(
        self, texts: Sequence[str], *, owner: str, until: float | None = None, restricted: bool = False
    ) -> Embeddings:
        """The vectors of a brief's facets, by the `-query` model; kept in this owner's memory, never in the shared file."""

        return self._embed(KIND_QUERY, texts, owner=owner, until=until, restricted=restricted)

    def embed_private_documents(
        self, texts: Sequence[str], *, owner: str, until: float | None = None, restricted: bool = False
    ) -> Embeddings:
        """The vectors of the owner's own texts by the `-doc` model -- the plan's `hyde_texts`: in this owner's memory, never shared."""

        return self._embed(KIND_PRIVATE_DOC, texts, owner=owner, until=until, restricted=restricted)

    def keep_selected(self, vectors: Iterable[Vector]) -> int:
        """The vectors of the selected candidates are kept thirty days (plan §2.3). How many rows moved."""

        store = self.service.discovery_store
        if store is None:
            return 0
        by_series: dict[tuple[str, str, int], list[str]] = {}
        for vector in vectors:
            if vector.ok:
                by_series.setdefault((vector.provider, vector.model, vector.dims), []).append(vector.sha256)
        now = self.clock()
        return sum(
            store.keep_vectors(provider, model, dims, digests, now=now, days=SELECTED_VECTOR_DAYS)
            for (provider, model, dims), digests in by_series.items()
        )

    def _embed(self, kind: str, texts: Sequence[str], *, owner: str, until: float | None, restricted: bool) -> Embeddings:
        choice = self.choice()
        provider, model, dims = choice.provider, choice.model(kind), choice.dims
        # On the calling thread first: a call that may not spend -- no paid
        # context, a lock held, no rate for the pair -- queues nothing.
        require_billing(self.service, provider=provider, model=model)
        if modes.mode_for(self.service, owner) == modes.MODE_OFF:
            raise modes.DiscoveryOff()
        if restricted and provider == PROVIDER_GIGACHAT:
            raise EmbeddingsRefused(CODE_RESTRICTED_TOPIC)
        series = (provider, model, dims)
        prepared = [prepare_text(text) for text in texts]
        digests = [text_digest(text) if text else "" for text in prepared]
        todo: dict[str, str] = {}
        for digest, text in zip(digests, prepared, strict=True):
            if text:
                todo.setdefault(digest, text)
        now = self.clock()
        hits = self._lookup(kind, owner, series, list(todo), now)
        known = self._known_version(series)
        if known is not None:
            hits = {digest: hit for digest, hit in hits.items() if hit[1] == known}
        batch = _Batch(
            lambda filled: self._write_row(provider, model, filled),
            lambda answers: self._keep(kind, owner, series, answers),
        )
        answers: dict[str, _Answer] = {}
        try:
            misses = {digest: text for digest, text in todo.items() if digest not in hits}
            if misses:
                answers.update(self._send(provider, model, dims, misses, until, batch))
                fresh = _most_common_version(answers.values())
                if fresh is not None:
                    self._remember_version(series, fresh)
                    stale = {digest: todo[digest] for digest, hit in hits.items() if hit[1] != fresh}
                    if stale:
                        # The vectors of another version are not handed out with
                        # the new ones (`05` §1.5); one that cannot be made again
                        # now is handed out as it was kept.
                        for digest, answer in self._send(provider, model, dims, stale, until, batch).items():
                            if answer.values is not None:
                                hits.pop(digest)
                                answers[digest] = answer
        finally:
            batch.flush()
        if hits:
            self._touch(kind, series, list(hits), now)
        vectors = tuple(
            self._vector(series, digest, text, hits.get(digest), answers.get(digest))
            for digest, text in zip(digests, prepared, strict=True)
        )
        failed = Counter(vector.reason for vector in vectors if vector.status == FAILED)
        if failed:
            logger.warning(
                "discovery embeddings: %s of %s texts without a vector (%s)",
                sum(failed.values()),
                len(vectors),
                ", ".join(f"{reason} {count}" for reason, count in sorted(failed.items(), key=lambda item: str(item[0]))),
            )
        return Embeddings(
            provider=provider,
            model=model,
            dims=dims,
            vectors=vectors,
            requests=batch.requests_total,
            tokens=batch.tokens_total,
            ledger_rows=batch.rows,
        )

    @staticmethod
    def _vector(
        series: tuple[str, str, int],
        digest: str,
        text: str,
        hit: tuple[tuple[float, ...], str | None] | None,
        answer: _Answer | None,
    ) -> Vector:
        provider, model, dims = series
        if not text:
            return Vector("", FAILED, provider, model, dims, reason=REASON_EMPTY)
        if hit is not None:
            return Vector(digest, CACHED, provider, model, dims, values=hit[0], model_version=hit[1])
        if answer is not None and answer.values is not None:
            return Vector(digest, EMBEDDED, provider, model, dims, values=answer.values, model_version=answer.model_version)
        if answer is not None and answer.deferred:
            return Vector(digest, DEFERRED, provider, model, dims, reason=answer.reason)
        return Vector(digest, FAILED, provider, model, dims, reason=answer.reason if answer is not None else REASON_REFUSED)

    # --- the cache ------------------------------------------------------------------------

    def _lookup(
        self, kind: str, owner: str, series: tuple[str, str, int], digests: list[str], now: datetime
    ) -> dict[str, tuple[tuple[float, ...], str | None]]:
        provider, model, dims = series
        if kind in _OWNER_KINDS:
            hits = {}
            with self._queries_lock:
                for digest in digests:
                    key = (owner, provider, model, dims, digest)
                    if key in self._queries:
                        self._queries.move_to_end(key)
                        hits[digest] = self._queries[key]
            return hits
        store = self.service.discovery_store
        if store is None or not digests:
            return {}
        return {digest: (kept.values, kept.model_version) for digest, kept in store.vectors(provider, model, dims, digests, now=now).items()}

    def _keep(self, kind: str, owner: str, series: tuple[str, str, int], answers: list[_Answer]) -> None:
        provider, model, dims = series
        made = [(answer.sha256, answer.values, answer.model_version) for answer in answers if answer.values is not None]
        if not made:
            return
        if kind in _OWNER_KINDS:
            with self._queries_lock:
                for digest, values, version in made:
                    key = (owner, provider, model, dims, digest)
                    self._queries[key] = (values, version)
                    self._queries.move_to_end(key)
                while len(self._queries) > QUERY_CACHE_SIZE:
                    self._queries.popitem(last=False)
            return
        store = self.service.discovery_store
        if store is not None:
            store.put_vectors(provider, model, dims, made, now=self.clock(), days=VECTOR_DAYS)

    def _touch(self, kind: str, series: tuple[str, str, int], digests: list[str], now: datetime) -> None:
        """A vector used again lives three days more from now."""

        store = self.service.discovery_store
        if kind == KIND_DOC and store is not None:
            store.keep_vectors(*series, digests, now=now, days=VECTOR_DAYS)

    def _known_version(self, series: tuple[str, str, int]) -> str | None:
        with self._versions_lock:
            return self._versions.get(series)

    def _remember_version(self, series: tuple[str, str, int], version: str) -> None:
        with self._versions_lock:
            before = self._versions.get(series)
            self._versions[series] = version
        if before is not None and before != version:
            logger.warning("discovery embeddings: the model answers a new version; the kept vectors are made again")

    # --- the ledger -----------------------------------------------------------------------

    def _write_row(self, provider: str, model: str, batch: _Batch) -> None:
        """One row of the batch, on the calling thread: the open paid context's payer (`stamp_scope`)."""

        billed = batch.requests - batch.failed
        raw_usage: dict[str, Any] = {"requests": batch.requests, "failed": batch.failed}
        if batch.missing:
            raw_usage["tokens_missing"] = batch.missing
        record = UsageRecord(
            call_id=new_call_id(),
            kind=KIND_EMBEDDING,
            provider=provider,
            model=model,
            status=STATUS_OK if billed else STATUS_FAILED,
            input_tokens=batch.tokens if billed else None,
            raw_usage=raw_usage,
            error=None if billed else batch.error,
            created_at=self.clock().isoformat(),
        )
        try:
            self._sink(stamp_scope(record))
        except Exception:  # noqa: BLE001 - the ledger is an observer, as in the generator
            logger.exception("usage record dropped: provider=%s kind=%s", provider, KIND_EMBEDDING)

    # --- the requests ---------------------------------------------------------------------

    def _send(
        self, provider: str, model: str, dims: int, todo: Mapping[str, str], until: float | None, batch: _Batch
    ) -> dict[str, _Answer]:
        if not self.configured(provider):
            return {digest: _Answer(digest, reason=REASON_NOT_CONFIGURED) for digest in todo}
        if provider == PROVIDER_GIGACHAT:
            return self._send_gigachat(model, dims, todo, until, batch)
        return self._send_yandex(model, dims, todo, until, batch)

    def _paid_pool(self) -> ThreadPoolExecutor:
        with self._pool_lock:
            if self._pool is None:
                self._pool = paid.paid_pool(self.workers, name="discovery-embed")
            return self._pool

    def _send_yandex(
        self, model: str, dims: int, todo: Mapping[str, str], until: float | None, batch: _Batch
    ) -> dict[str, _Answer]:
        """Every text a task of the pool, `workers` at a time; the row of the batch written here, as each one ends."""

        queue = list(todo.items())
        answers: dict[str, _Answer] = {}
        running: dict[Future[_Exchange], str] = {}
        position = 0
        stopped: str | None = None
        defect: BaseException | None = None
        pool = self._paid_pool()
        while True:
            while stopped is None and defect is None and position < len(queue) and len(running) < self.workers:
                if until is not None and self._monotonic() >= until:
                    stopped = REASON_OUT_OF_TIME
                    break
                if not self.breaker.allow():
                    stopped = REASON_BREAKER
                    break
                digest, text = queue[position]
                try:
                    future = paid.submit_in_context(pool, self._request_yandex, model, dims, digest, text, until)
                except BaseException:
                    self.breaker.cancel()
                    raise
                running[future] = digest
                position += 1
            if not running:
                break
            done, _ = wait(tuple(running), return_when=FIRST_COMPLETED)
            for future in done:
                digest = running.pop(future)
                error = future.exception()
                if error is not None:
                    # The guard refusing on the pool thread, or a defect: the
                    # tasks still running are waited for and booked first. No
                    # request was sent by it, so a half-open breaker may try another.
                    self.breaker.cancel()
                    defect = defect or error
                    answers[digest] = _Answer(digest, reason=REASON_REFUSED)
                    continue
                exchange = future.result()
                batch.add(exchange)
                for answer in exchange.answers:
                    answers[answer.sha256] = answer
        if defect is not None:
            raise defect
        for digest, _ in queue[position:]:
            answers[digest] = _Answer(digest, reason=stopped or REASON_OUT_OF_TIME, deferred=True)
        return answers

    def _may_retry(self, until: float | None) -> bool:
        return (until is None or self._monotonic() < until) and self.breaker.state() != BREAKER_OPEN

    def _failed_request(self, exc: BaseException) -> None:
        """What a failure tells the breaker: our own request refused is no sign of the provider failing."""

        if isinstance(exc, HTTPError) and not _transient(exc) and exc.code not in _AUTH_STATUSES:
            self.breaker.cancel()
        else:
            self.breaker.record(False)

    def _request_yandex(self, model: str, dims: int, digest: str, text: str, until: float | None) -> _Exchange:
        """One text, on a thread of the pool: a request, and at most two more on 429, 5xx or a dropped connection."""

        require_billing(provider=PROVIDER_YANDEX, model=model)
        settings = self.service.settings
        body: dict[str, Any] = {"modelUri": f"emb://{settings.discovery_yandex_folder_id}/{model}/latest", "text": text}
        if model.startswith(DIM_MODEL_PREFIXES):
            body["dim"] = str(dims)
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {
            "Authorization": f"Api-Key {settings.discovery_yandex_api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        answer = _Answer(digest)
        exchange = _Exchange(answers=[answer])
        for attempt in range(MAX_RETRIES + 1):
            self.rate.wait()
            exchange.requests += 1
            try:
                raw = self.post_bytes(EMBEDDING_URL, data, headers=headers, timeout=TIMEOUT_SECONDS, max_bytes=ANSWER_MAX_BYTES)
            except Exception as exc:  # noqa: BLE001 - a text without a vector is an answer of its own
                exchange.failed += 1
                exchange.error = answer.reason = _failure_code(exc)
                self._failed_request(exc)
                if attempt < MAX_RETRIES and _transient(exc) and self._may_retry(until):
                    self._sleep(RETRY_PAUSES[attempt])
                    continue
                return exchange
            self.breaker.record(True)
            values, tokens, version, reason = read_text_embedding(raw, dims)
            if tokens is None:
                exchange.missing += 1
            else:
                exchange.tokens += tokens
            answer.values, answer.model_version, answer.reason = values, version, reason
            return exchange
        return exchange

    def _send_gigachat(
        self, model: str, dims: int, todo: Mapping[str, str], until: float | None, batch: _Batch
    ) -> dict[str, _Answer]:
        """Up to `GIGACHAT_TEXTS_PER_REQUEST` texts a request, one request at a time, on the calling thread."""

        queue = list(todo.items())
        answers: dict[str, _Answer] = {}
        position = 0
        stopped: str | None = None
        while position < len(queue):
            if until is not None and self._monotonic() >= until:
                stopped = REASON_OUT_OF_TIME
                break
            if not self.breaker.allow():
                stopped = REASON_BREAKER
                break
            chunk = queue[position : position + GIGACHAT_TEXTS_PER_REQUEST]
            exchange = self._request_gigachat(model, dims, chunk, until)
            batch.add(exchange)
            for answer in exchange.answers:
                answers[answer.sha256] = answer
            position += len(chunk)
        for digest, _ in queue[position:]:
            answers[digest] = _Answer(digest, reason=stopped or REASON_OUT_OF_TIME, deferred=True)
        return answers

    def _now_ms(self) -> int:
        return int(self.clock().replace(tzinfo=UTC).timestamp() * 1000)

    def _gigachat_token(self, model: str) -> str:
        """A bearer of GigaChat API: the key itself when it is one, else v1's OAuth exchange, kept until its last minute."""

        require_billing(provider=PROVIDER_GIGACHAT, model=model)
        now = self._now_ms()
        with self._token_lock:
            if self._token is not None and now < self._token[1] - GIGACHAT_TOKEN_MARGIN_MS:
                return self._token[0]
        key = self.settings.gigachat_api_key
        if "." in key and ":" not in key:
            # A key that already looks like a bearer is used as one (v1, `_gigachat_access_token`).
            token, expires = key, now + GIGACHAT_TOKEN_LIFE_MS
        else:
            raw = self.post_bytes(
                self.settings.gigachat_oauth_url,
                f"scope={self.settings.gigachat_scope}".encode(),
                headers={
                    "Authorization": f"Basic {key}",
                    "RqUID": str(uuid.uuid4()),
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "application/json",
                },
                timeout=GIGACHAT_OAUTH_TIMEOUT_SECONDS,
                max_bytes=GIGACHAT_OAUTH_MAX_BYTES,
            )
            answer = json.loads(raw.decode("utf-8"))
            token = answer.get("access_token") if isinstance(answer, dict) else None
            if not isinstance(token, str) or not token:
                raise ValueError("the OAuth answer of GigaChat has no access token")
            expires = _count(answer.get("expires_at")) or now + GIGACHAT_TOKEN_LIFE_MS
        with self._token_lock:
            self._token = (token, expires)
        return token

    def _forget_token(self) -> None:
        with self._token_lock:
            self._token = None

    def _request_gigachat(self, model: str, dims: int, chunk: Sequence[tuple[str, str]], until: float | None) -> _Exchange:
        """One request of up to 16 texts -- and at most two more on 429, 5xx or a dropped connection."""

        require_billing(provider=PROVIDER_GIGACHAT, model=model)
        exchange = _Exchange(answers=[_Answer(digest) for digest, _ in chunk])
        try:
            token = self._gigachat_token(model)
        except Exception as exc:  # noqa: BLE001 - no text was sent, nothing was billed
            code = _failure_code(exc)
            self._failed_request(exc)
            exchange.error = code
            for answer in exchange.answers:
                answer.reason = code
            return exchange
        url = gigachat_embeddings_url(self.settings.gigachat_base_url) or ""
        data = json.dumps({"model": model, "input": [text for _, text in chunk]}, ensure_ascii=False).encode("utf-8")
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json", "Accept": "application/json"}
        for attempt in range(MAX_RETRIES + 1):
            exchange.requests += 1
            try:
                raw = self.post_bytes(url, data, headers=headers, timeout=GIGACHAT_TIMEOUT_SECONDS, max_bytes=GIGACHAT_ANSWER_MAX_BYTES)
            except Exception as exc:  # noqa: BLE001 - texts without vectors are an answer of their own
                exchange.failed += 1
                exchange.error = _failure_code(exc)
                for answer in exchange.answers:
                    answer.reason = exchange.error
                if isinstance(exc, HTTPError) and exc.code == 401:
                    self._forget_token()
                self._failed_request(exc)
                if attempt < MAX_RETRIES and _transient(exc) and self._may_retry(until):
                    self._sleep(RETRY_PAUSES[attempt])
                    continue
                return exchange
            self.breaker.record(True)
            found, reason = read_gigachat_embeddings(raw, len(chunk), dims)
            if reason is not None:
                exchange.missing += 1
                for answer in exchange.answers:
                    answer.reason = reason
                return exchange
            if any(tokens is None for _, tokens, _ in found):
                exchange.missing += 1
            exchange.tokens += sum(tokens or 0 for _, tokens, _ in found)
            for answer, (values, _, why) in zip(exchange.answers, found, strict=True):
                answer.values, answer.reason = values, why
            return exchange
        return exchange


def _most_common_version(answers: Iterable[_Answer]) -> str | None:
    versions = Counter(answer.model_version for answer in answers if answer.values is not None and answer.model_version)
    return versions.most_common(1)[0][0] if versions else None


# --- the operator's command ----------------------------------------------------------------


def _database(path: str | None) -> Database:
    from app.config import Settings
    from app.db import Database

    target = path or Settings().sqlite_path
    if target == ":memory:" or not Path(target).is_file():
        raise SystemExit(f"database not found: {target} (this command never creates one)")
    return Database(target)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The embedding model of Discovery v2: one for the platform at a time.")
    parser.add_argument("--database", default=None, help="the SQLite file; SQLITE_PATH by default")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("show", help="print the model in force")
    setter = commands.add_parser("set", help="set the model, NAME=VALUE ...: provider, doc_model, query_model, dims")
    setter.add_argument("values", nargs="+", metavar="NAME=VALUE")
    args = parser.parse_args(argv)

    db = _database(args.database)
    if args.command == "set":
        changes: dict[str, str] = {}
        for item in args.values:
            name, sep, value = item.partition("=")
            if not sep:
                raise SystemExit(f"not NAME=VALUE: {item}")
            changes[name.strip()] = value.strip()
        try:
            store_choice(db, changes, by="operator")
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
    for name, value in load_choice(db).as_dict().items():
        print(f"{name}: {value}")
    return 0


if __name__ == "__main__":  # pragma: no cover - entry point
    sys.exit(main())
