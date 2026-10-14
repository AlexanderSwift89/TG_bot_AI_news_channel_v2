"""The way into a paid call from `app/discovery/*`, and the check before each one.

Discovery v2 calls models and the Search API from a thread of its own through
clients of its own: no shared generator, so no `generation_lock` (decision
R-D10, ADR-D02). The budget and the ledger account come from the core every
paid call stands on, `AINewsService.owner_billing`. What this module adds is
what that core must not have -- a guard against the service locks: v1 enters
the core *under* `generation_lock` (`generating_for`: lock first, context
second), so the guard belongs to this way in alone.

- `discovery_billing` is the only way in. It refuses to open under `db.lock`
  or `generation_lock`, then bills through `owner_billing`, then marks the
  context open.
- `require_billing` is the first statement of every function of
  `PAID_MODULES` that reaches a transport. It refuses before the request when
  no context is open, when the calling thread holds either lock, or when the
  rates in force would leave a request of the (provider, model) pair
  unpriced: a row without a price is spend no budget sees (I-D8).
- `submit_in_context` queues a task with the context of the thread that
  queues it. A pool thread inherits nothing: without it a ledger row has no
  payer, and the next start hands it to the administrator (risk R2).

The guard reads a lock two ways. The decorators count their depth in
`app.db.lock_state`; a plain `with` counts nothing -- the surface adaptation
takes the generator lock exactly that way (`_adapt_call`) -- so the lock
objects are asked too. Both are re-entrant locks, and an `RLock` knows which
thread holds it.

`tests/test_owner_billing.py` holds the paid modules to the first statement
and the free ones to importing no paid client.
"""

from __future__ import annotations

import contextvars
from collections.abc import Callable, Iterator
from concurrent.futures import Executor, Future
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, TypeVar

from app.db import lock_state
from app.time_utils import utc_now_naive
from app.usage_pricing import cost_for, select_rates
from app.usage_tracking import STATUS_OK, UsageRecord

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.service import AINewsService

T = TypeVar("T")

# The clients that spend money, and the ones that must not reach them
# (docs/discovery/stage2/plan.md §2.2, I-D3). Lists rather than a naming rule: a
# module moves from one to the other in a commit that says so.
PAID_MODULES = ("app.discovery.llm_client", "app.discovery.search_client", "app.discovery.embeddings")
FREE_MODULES = ("app.discovery.fetcher", "app.discovery.feeds", "app.discovery.registries", "app.discovery.extract")


# The mark of an open paid context: the service it was opened on, which also
# knows the prices. A context variable, so it follows `submit_in_context`.
_open: contextvars.ContextVar[AINewsService | None] = contextvars.ContextVar("discovery_billing", default=None)


def _held_by_this_thread(lock: object) -> bool:
    """Whether the calling thread holds `lock`; `False` for a lock that cannot say.

    `_is_owned` is what `threading.Condition` itself asks an `RLock`, the C one
    and the Python one alike.
    """

    is_owned = getattr(lock, "_is_owned", None)
    return bool(is_owned()) if callable(is_owned) else False


def _held_locks(service: AINewsService | None) -> list[str]:
    """The service locks the calling thread holds, by name."""

    db_lock = getattr(getattr(service, "db", None), "lock", None)
    generator_lock = getattr(service, "generation_lock", None)
    held = []
    if getattr(lock_state, "db_depth", 0) > 0 or _held_by_this_thread(db_lock):
        held.append("db.lock")
    if getattr(lock_state, "gen_depth", 0) > 0 or _held_by_this_thread(generator_lock):
        held.append("generation_lock")
    return held


def _refuse_under_locks(what: str, service: AINewsService | None) -> None:
    held = _held_locks(service)
    if held:
        raise RuntimeError(
            f"{what}: a paid call of app/discovery must not run under {' or '.join(held)}; "
            "its network goes outside both locks"
        )


@contextmanager
def discovery_billing(
    service: AINewsService, owner: str | None, *, payer: str | None = None, budget: bool = True
) -> Iterator[str | None]:
    """Open a paid context for `app/discovery/*`: guard, budget, account. Yields the payer.

    `owner` is whose material the calls are for, `payer` whose bill -- the
    platform pays for a shadow run of somebody's topic (plan §2.6); without a
    payer the owner pays. `budget=False` is for the steps of a run whose
    month was checked when it was claimed (I-D3).
    """

    _refuse_under_locks("discovery_billing", service)
    with service.owner_billing(owner, payer=payer, budget=budget) as account:
        token = _open.set(service)
        try:
            yield account
        finally:
            _open.reset(token)


def require_billing(
    service: AINewsService | None = None, *, provider: str | None = None, model: str | None = None
) -> None:
    """Refuse a paid request before it is sent, unless it may be paid for.

    The first statement of every function of `PAID_MODULES` that reaches a
    transport, naming the pair it is about to bill
    (`tests/test_owner_billing.py`). The rate is checked only for a named
    pair; `service` defaults to the open context's.
    """

    opened = _open.get()
    if service is None:
        service = opened
    _refuse_under_locks("require_billing", service)
    if opened is None:
        raise RuntimeError(
            "require_billing: no paid context is open; a paid call of app/discovery runs inside discovery_billing"
        )
    if provider is not None and not _priced_now(service, provider, model or ""):
        raise RuntimeError(
            f"require_billing: the rates in force do not price {provider}/{model}; "
            "a ledger row without a price is spend the budget does not see"
        )


# The shapes a paid request takes on the ledger: tokens in and out, or a count
# of things billed by the piece. Zero tokens priced is a price; none is not.
_PROBES = ({"input_tokens": 0, "output_tokens": 0}, {"units": 1})


def _priced_now(service: AINewsService, provider: str, model: str) -> bool:
    """Whether the ledger would price a request of `provider`/`model` made now.

    The ledger's own arithmetic -- `select_rates` for the rates in force,
    `cost_for` for the price -- over the price list as it stands in the
    database, so a rate the administrator types in counts at once. A rate for
    the input alone is not enough for a call that reports output: half a price
    is a wrong price, and that row would be unpriced as a whole. The list is
    read under `db.lock`, which the guard has just shown this thread does not
    hold.
    """

    with service.db.lock:
        listed = service.db.list_usage_rates(provider)
    rates = select_rates(listed, provider, model, utc_now_naive().isoformat())
    return any(
        cost_for(UsageRecord(call_id="", kind="", provider=provider, model=model, status=STATUS_OK, **probe), rates)[0]
        is not None
        for probe in _PROBES
    )


def submit_in_context(executor: Executor, fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> Future[T]:
    """`executor.submit(fn, ...)` in a copy of the calling thread's context.

    The account on the bill, the open paid context and the job's progress are
    context variables, and a pool thread does not inherit them. The copy is
    taken when the task is queued: a task that outlives the block it was
    queued from still bills that block's payer, so wait for it inside.
    """

    return executor.submit(contextvars.copy_context().run, fn, *args, **kwargs)
