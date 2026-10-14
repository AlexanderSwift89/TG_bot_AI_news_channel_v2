"""Who is spending, on what, and how much of it the provider reported.

One `UsageRecord` per paid HTTP request. The generator writes them at the
moment a response comes back -- not when a draft is saved -- because a draft
that fails validation after the model has answered is still a bill. The
prompt log, which is drained into `metadata_json` at save time, loses those
calls; the ledger must not.

The scope is a pair of context variables set by the service around each entry
point: `usage_scope()` names the actor and the trigger and is outermost-wins,
so a scheduler tick that builds a digest inside a publication is still the
scheduler's; `usage_owner()` names the material and is innermost-wins, so a
cover regenerated for a draft belongs to that draft even when the surrounding
call named nothing. The ledger stores the owner without showing it in the
first version: attributing spend to a post later must not need a migration.
"""

from __future__ import annotations

import inspect
import re
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import wraps
from typing import Any

from app.time_utils import utc_now_naive

ACTOR_SCHEDULER = "scheduler"
ACTOR_UNKNOWN = "unknown"

STATUS_OK = "ok"
STATUS_NO_USAGE = "no_usage"
STATUS_EMPTY = "empty"
STATUS_FAILED = "failed"

CATEGORY_TEXT = "text"
CATEGORY_IMAGE = "image"
CATEGORY_SEARCH = "search"
CATEGORY_EMBEDDING = "embedding"

# The kinds of call Discovery v2 pays for besides language models
# (`docs/discovery/11-cost-and-ops.md` O5-6): a deferred Search API request, a
# synchronous one, a Wordstat request, and a batch of embeddings. Its language
# model tasks -- the brief, the query plan, grading, the policy votes -- are
# text, whoever sells the model.
KIND_SEARCH_SUBMIT = "search_submit"
KIND_SEARCH_SYNC = "search_sync"
KIND_WORDSTAT = "wordstat"
KIND_EMBEDDING = "embedding"

# The art-director call is a text LLM by mechanism and a cover by meaning: the
# owner asked for "the cost of the image", and a cover without its prompt is
# systematically undercounted.
_IMAGE_KINDS = frozenset({"image_prompt", "image_generation"})
_SEARCH_KINDS = frozenset({KIND_SEARCH_SUBMIT, KIND_SEARCH_SYNC, KIND_WORDSTAT})
_EMBEDDING_KINDS = frozenset({KIND_EMBEDDING})


def category_for_kind(kind: str) -> str:
    if kind in _IMAGE_KINDS:
        return CATEGORY_IMAGE
    if kind in _SEARCH_KINDS:
        return CATEGORY_SEARCH
    if kind in _EMBEDDING_KINDS:
        return CATEGORY_EMBEDDING
    return CATEGORY_TEXT


@dataclass(slots=True)
class UsageRecord:
    """One paid request, as the ledger stores it. Tokens as reported, cost later."""

    call_id: str
    kind: str
    provider: str
    model: str
    status: str
    attempt: int = 1
    round: int = 0
    input_tokens: int | None = None
    input_cached_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    # Things counted rather than tokens: images for a cover, requests for
    # Search API. Which of the two is read from the pair (provider, model),
    # `price_form` in `app/usage_pricing.py`, never from the number itself.
    units: int = 0
    raw_usage: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    actor: str = ACTOR_UNKNOWN
    trigger: str = ""
    owner_kind: str = "none"
    owner_id: str = ""
    # The account whose material the request was made for -- the one the
    # spend belongs to. Distinct from `actor` (who clicked, or "scheduler"):
    # a tick generating a moderator's draft is the scheduler acting, but the
    # moderator paying. Not yet stored: the ledger column arrives with the
    # owner dimension of the schema (`owner-schema-v3`), and until then the
    # field is carried so the scope can be set and read on the same code paths.
    account_id: str | None = None
    created_at: str = field(default_factory=lambda: utc_now_naive().isoformat())

    @property
    def category(self) -> str:
        return category_for_kind(self.kind)


# --- Scope --------------------------------------------------------------------

_actor: ContextVar[str | None] = ContextVar("usage_actor", default=None)
_trigger: ContextVar[str | None] = ContextVar("usage_trigger", default=None)
_owner: ContextVar[tuple[str, str] | None] = ContextVar("usage_owner", default=None)
_account: ContextVar[str | None] = ContextVar("usage_account", default=None)


@contextmanager
def usage_scope(actor: str | None = None, trigger: str | None = None) -> Iterator[None]:
    """Name the actor and trigger for every request made inside. Outermost wins.

    A value already set by an enclosing scope is kept, so the public entry
    point -- the one that knows who clicked -- is what the ledger records, not
    a helper three calls down that only knows it is building a digest.
    """

    tokens = []
    if actor and _actor.get() is None:
        tokens.append((_actor, _actor.set(actor)))
    if trigger and _trigger.get() is None:
        tokens.append((_trigger, _trigger.set(trigger)))
    try:
        yield
    finally:
        for var, token in reversed(tokens):
            var.reset(token)


@contextmanager
def usage_owner(owner_kind: str, owner_id: str) -> Iterator[None]:
    """Name the material every request inside is for. Innermost wins."""

    token = _owner.set((owner_kind, owner_id))
    try:
        yield
    finally:
        _owner.reset(token)


@contextmanager
def usage_account(account_id: str | None) -> Iterator[None]:
    """Name the account that pays for every request inside. Innermost wins.

    Innermost, like the owner and unlike the actor: the entry point that
    resolves a material's owner is the one that knows, and it is reached
    after the request-level scope has already named the actor. `None`
    clears the account for the block -- a generation that belongs to no one
    must not inherit an account from an enclosing scope by accident.
    """

    token = _account.set(account_id)
    try:
        yield
    finally:
        _account.reset(token)


def current_actor() -> str:
    return _actor.get() or ACTOR_UNKNOWN


def current_trigger() -> str:
    return _trigger.get() or ""


def current_owner() -> tuple[str, str]:
    return _owner.get() or ("none", "")


def current_account() -> str | None:
    return _account.get()


def stamp_scope(record: UsageRecord) -> UsageRecord:
    record.actor = current_actor()
    record.trigger = current_trigger()
    record.owner_kind, record.owner_id = current_owner()
    record.account_id = current_account()
    return record


def usage_scoped(trigger: str, *, actor: str | None = None) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator form of `usage_scope` for service methods.

    The actor is read from the method's own `actor` argument when it has one,
    so the decorator sits on the public entry points that already take the
    moderator's name for the audit trail; `actor=` is for the scheduler, whose
    entry point has no caller to name.
    """

    def decorate(method: Callable[..., Any]) -> Callable[..., Any]:
        signature = inspect.signature(method)
        takes_actor = "actor" in signature.parameters

        @wraps(method)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            named = actor
            if takes_actor:
                bound = signature.bind_partial(*args, **kwargs)
                value = bound.arguments.get("actor")
                if value:
                    named = str(value)
            with usage_scope(actor=named, trigger=trigger):
                return method(*args, **kwargs)

        return wrapper

    return decorate


def usage_owned(
    owner_kind: str, key: str | Callable[[dict[str, Any]], str]
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator form of `usage_owner`: the owner id is one of the method's arguments.

    `key` is the argument's name, or a function of the bound arguments for an
    owner spelled from several of them (a surface publication).
    """

    def decorate(method: Callable[..., Any]) -> Callable[..., Any]:
        signature = inspect.signature(method)

        @wraps(method)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            bound = signature.bind_partial(*args, **kwargs)
            if callable(key):
                owner_id = key(bound.arguments)
            else:
                owner_id = str(bound.arguments.get(key) or "")
            with usage_owner(owner_kind, owner_id):
                return method(*args, **kwargs)

        return wrapper

    return decorate


# --- Reading `usage` --------------------------------------------------------------


_HTTP_STATUS = re.compile(r"^HTTP (\d{3})")
_ERROR_CLASS = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)(?::|$)")


def error_code(error: str | None) -> str:
    """`HTTP 429 Too Many Requests | {"error": ...}` -> `HTTP 429`; `URLError: ...` -> `URLError`.

    `short_error()` keeps up to 180 characters of the provider's response body
    for the moderator-facing message, and that body can echo the request. The
    ledger stores numbers and codes, so only the status or the exception class
    survives here.
    """

    text = " ".join(str(error or "").split())
    if not text:
        return "request_failed"
    status = _HTTP_STATUS.match(text)
    if status:
        return f"HTTP {status.group(1)}"
    klass = _ERROR_CLASS.match(text)
    if klass and klass.group(1) != text:
        return klass.group(1)
    return "request_failed"


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _nested_int(usage: dict[str, Any], *path: str) -> int | None:
    node: Any = usage
    for key in path:
        if not isinstance(node, dict):
            return None
        node = node.get(key)
    return _as_int(node)


def chat_usage_record(
    *,
    call_id: str,
    kind: str,
    provider: str,
    model: str,
    attempt: int,
    round: int,
    response: dict[str, Any] | None,
    error: str | None,
    has_text: bool,
) -> UsageRecord:
    """Ledger row for one chat completion, whatever the provider handed back.

    DeepSeek: `prompt_tokens = prompt_cache_hit_tokens + prompt_cache_miss_tokens`,
    `completion_tokens` already contains `reasoning_tokens`. GigaChat: `prompt_tokens`
    is what is billed, `precached_prompt_tokens` sits beside it. Both are kept raw
    in `raw_usage` so a misread field can be recomputed rather than re-bought.
    """

    if response is None:
        return UsageRecord(
            call_id=call_id, kind=kind, provider=provider, model=model,
            status=STATUS_FAILED, attempt=attempt, round=round,
            error=error_code(error),
        )
    usage = response.get("usage")
    if not isinstance(usage, dict):
        return UsageRecord(
            call_id=call_id, kind=kind, provider=provider, model=model,
            status=STATUS_NO_USAGE, attempt=attempt, round=round,
        )
    cached = _as_int(usage.get("prompt_cache_hit_tokens"))
    if cached is None:
        cached = _nested_int(usage, "prompt_tokens_details", "cached_tokens")
    if cached is None:
        cached = _as_int(usage.get("precached_prompt_tokens"))
    reasoning = _nested_int(usage, "completion_tokens_details", "reasoning_tokens")
    if reasoning is None:
        reasoning = _as_int(usage.get("reasoning_tokens"))
    return UsageRecord(
        call_id=call_id, kind=kind, provider=provider, model=model,
        status=STATUS_OK if has_text else STATUS_EMPTY,
        attempt=attempt, round=round,
        input_tokens=_as_int(usage.get("prompt_tokens")),
        input_cached_tokens=cached,
        output_tokens=_as_int(usage.get("completion_tokens")),
        reasoning_tokens=reasoning,
        raw_usage={k: v for k, v in usage.items() if isinstance(k, str)},
    )


def image_usage_record(
    *,
    call_id: str,
    model: str,
    attempt: int,
    succeeded: bool | None,
    error: str | None,
    raw_usage: dict[str, Any] | None = None,
) -> UsageRecord:
    """Ledger row for one Images API request.

    The provider bills per image and reports no `usage`; a 200 is one image. A
    200 without a picture in it is still counted (`empty`) -- the generation
    ran -- while a transport failure is not.
    """

    if succeeded is None:
        return UsageRecord(
            call_id=call_id, kind="image_generation", provider="yandexart", model=model,
            status=STATUS_FAILED, attempt=attempt, error=error_code(error),
        )
    return UsageRecord(
        call_id=call_id, kind="image_generation", provider="yandexart", model=model,
        status=STATUS_OK if succeeded else STATUS_EMPTY, attempt=attempt, units=1,
        raw_usage=dict(raw_usage or {}),
    )


def new_call_id() -> str:
    return uuid.uuid4().hex


def normalize_image_model(model: object) -> str:
    """`art://<folder>/<model>` -> `<model>`; the folder is a credential, not a price key."""

    text = str(model or "")
    if text.startswith("art://"):
        return text.rsplit("/", 1)[-1]
    return text
