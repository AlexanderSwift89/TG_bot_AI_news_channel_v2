"""The way into a paid call from `app/discovery/*`, and the check before each one.

Discovery v2 calls models and the Search API from a thread of its own through
clients of its own: no shared generator, so no `generation_lock` (decision
R-D10, ADR-D02). The budget and the ledger account come from the core every
paid call stands on, `AINewsService.owner_billing`. What this module adds is
what that core must not have -- a guard against the service locks: v1 enters
the core *under* `generation_lock` (`generating_for`: lock first, context
second), so the guard belongs to this way in alone.

- `discovery_billing` is the only way in. It refuses to open under `db.lock`
  or `generation_lock`, then bills through `owner_billing`, then -- when it
  checks the budget and the platform pays -- asks the platform's ceiling of
  the day (`app/discovery/limits.py`), then opens the context: one object
  naming the service and the payer, closed when the block ends. A refusal of
  a bill that is not the asker's own -- the platform's month or its day --
  names no sum: the sums go to the log. The administrator's own `live` is
  billed to the platform's account and is not asked the ceiling: it is not
  the platform paying for somebody, and the administrator has no limit
  (clarification U-15).
- `require_billing` is the first statement of every function of
  `PAID_MODULES` that reaches a transport, naming the pair it is about to
  bill. It refuses before the request when the calling thread holds either
  lock, when no context is open or the one the call was queued from has
  closed, when the account on the bill is not the context's payer, when no
  pair is named, or when the rates in force would leave a request of the
  pair unpriced: a row without a price, or on another bill, is spend the
  payer's budget does not see (I-D8).
- `submit_in_context` queues a task with the context of the thread that
  queues it, and never from under either lock. A pool thread inherits
  nothing: without the copy a ledger row has no payer, and the next start
  hands it to the administrator (risk R2). And a pool thread holds no lock
  of its own, so its guard would pass while the thread that queued the task
  holds one and waits for the result: the network would go out under that
  lock, or wait for `db.lock` for ever. Its pools are made by `paid_pool` --
  the requests of the vectors, step DS-3.1.
- `free_pool` and `submit_free` are the same queue for the free work of
  `app/discovery` -- the extraction of pages, step DS-2.4, at most four
  threads (decision R-D38). A free task spends nothing, so it carries no
  context at all: it runs in an empty one, where a paid call finds no context
  to bill and `require_billing` refuses it. The guard is the same, asked on
  the thread that queues.

The guard reads a lock two ways. The decorators count their depth in
`app.db.lock_state`, and so do the locks of the two database files, however
they are taken (`app.db.DatabaseLock`, `StoreLock`, ADR-D03); a plain `with`
of the generator's lock counts nothing -- the surface adaptation takes it
exactly that way (`_adapt_call`) -- so the lock objects are asked too. Both
service locks are re-entrant, and an `RLock` knows which thread holds it.
Asking the objects takes the service; before any context is open,
`submit_in_context` and `submit_free` have none and read the counts alone: a
plain `with generation_lock` is the one hold they cannot see then.

What no guard at the queue can see is a lock taken after the task was queued,
and the wait for the task under it. For `db.lock` the price list ends it: a
paid call waits `PRICE_LIST_WAIT_SECONDS` for the lock and then refuses.

`tests/test_owner_billing.py` holds the paid modules to the first statement,
the free ones to importing no paid client, every module of `app/discovery`
that reaches the network to one of the two lists, and every task there to
this module's queue.
"""

from __future__ import annotations

import contextvars
import logging
from collections.abc import Callable, Iterator
from concurrent.futures import Executor, Future, ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypeVar

from app.budget import BudgetExhausted
from app.db import lock_state
from app.discovery.limits import administrators_own_live, ensure_platform_cap
from app.time_utils import utc_now_naive
from app.usage_pricing import cost_for, select_rates
from app.usage_tracking import STATUS_OK, UsageRecord, current_account

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.service import AINewsService

T = TypeVar("T")

logger = logging.getLogger(__name__)

# What a spent month says when the bill is not the asker's own. The platform
# pays for a moderator's shadow and briefs, and its month is the
# administrator's -- v1 included: the sums of it are nobody else's to read
# (G-S2, finding I-3). They go to the log; an owner who pays for their own
# step is told their own month, as v1 tells them (`app/budget.py`).
PAYER_BUDGET_DETAIL = "budget exhausted: the monthly limit of the account that pays for this step is spent"

# The clients that spend money, and the ones that must not reach them
# (docs/discovery/stage2/plan.md §2.2, I-D3). Lists rather than a naming rule: a
# module moves from one to the other in a commit that says so.
PAID_MODULES = ("app.discovery.llm_client", "app.discovery.search_client", "app.discovery.embeddings")
FREE_MODULES = ("app.discovery.fetcher", "app.discovery.feeds", "app.discovery.registries", "app.discovery.extract")

# How long a paid call waits for `db.lock` to read the price list. The lock is
# held for a statement and its commit -- milliseconds; the longest hold there
# is, a rate typed in with a date long past repricing the ledger since, takes
# seconds. A wait past this is a thread that holds the lock and waits for this
# one -- a task queued before the lock was taken and waited for under it --
# and refusing is what ends the wait for both: otherwise neither runs again,
# and nor does anything else that needs the database.
PRICE_LIST_WAIT_SECONDS = 10.0


class BillingRefused(RuntimeError):
    """A paid request `require_billing` stopped before it was built: nothing of it left.

    Every refusal of the check is one -- under a service lock, without an
    open context or with a closed one, on another bill, without a pair or a
    price for it, the price list not readable in time. A `RuntimeError`, as
    before, so whatever stops on a defect stops on it; its own class, so the
    clients read it as a request that certainly never reached the provider
    (G-S2 A-2): its unit of the day goes back, its journal row says
    `not_sent`, the breaker counts no failure of the provider -- not as a
    failure of the outside that may have been paid for.
    """


@dataclass(eq=False)
class _Context:
    """An open paid context: the service it was opened on, which also knows the
    prices, and the account it bills.

    One mutable object, shared by every copy of the context taken while the
    block is open (`submit_in_context`): closed when the block ends, it is
    closed for a pool task that outlives the block, too.
    """

    service: AINewsService
    payer: str | None
    closed: bool = False


# The open paid context. A context variable, so it follows `submit_in_context`.
_open: contextvars.ContextVar[_Context | None] = contextvars.ContextVar("discovery_billing", default=None)


def _held_by_this_thread(lock: object) -> bool:
    """Whether the calling thread holds `lock`; `False` for a lock that cannot say.

    `_is_owned` is what `threading.Condition` itself asks an `RLock`, the C one
    and the Python one alike.
    """

    is_owned = getattr(lock, "_is_owned", None)
    return bool(is_owned()) if callable(is_owned) else False


def _held_locks(service: AINewsService | None) -> list[str]:
    """The service locks the calling thread holds, by name.

    The locks of the two files (`app.db.DatabaseLock`, the search file's
    `StoreLock`, ADR-D03) count their own holds per thread, a plain `with`
    included: no service is needed to see them.
    """

    db_lock = getattr(getattr(service, "db", None), "lock", None)
    generator_lock = getattr(service, "generation_lock", None)
    held = []
    db_counted = getattr(lock_state, "db_depth", 0) > 0 or getattr(lock_state, "db_holds", 0) > 0
    if db_counted or _held_by_this_thread(db_lock):
        held.append("db.lock")
    if getattr(lock_state, "gen_depth", 0) > 0 or _held_by_this_thread(generator_lock):
        held.append("generation_lock")
    if getattr(lock_state, "store_holds", 0) > 0:
        held.append("the search file's lock")
    return held


def _refuse_under_locks(what: str, service: AINewsService | None, refusal: type[RuntimeError] = RuntimeError) -> None:
    held = _held_locks(service)
    if held:
        raise refusal(
            f"{what}: refused under {' or '.join(held)}; "
            "the network of app/discovery goes outside every lock of the service"
        )


@contextmanager
def discovery_billing(
    service: AINewsService, owner: str | None, *, payer: str | None = None, budget: bool = True
) -> Iterator[str | None]:
    """Open a paid context for `app/discovery/*`: guard, budget, account. Yields the payer.

    `owner` is whose material the calls are for, `payer` whose bill -- the
    platform pays for a shadow run of somebody's topic (plan §2.6); without a
    payer the owner pays. `budget=False` is for the steps of a run whose
    month was checked when it was claimed (I-D3), and for the poll of what
    was paid for already. With the budget checked and the platform paying,
    the platform's ceiling of the day is checked too (`app/discovery/limits.py`)
    -- unless the step is the administrator's own in the administrator's
    `live` (U-15). The context closes with the block, for every copy of it a
    pool task carries.
    """

    _refuse_under_locks("discovery_billing", service)
    billed = payer or owner or service.admin_account_id
    with ExitStack() as stack:
        try:
            account = stack.enter_context(service.owner_billing(owner, payer=payer, budget=budget))
        except BudgetExhausted as exc:
            if billed == owner:
                raise
            # Somebody else's month: its sums to the log, a fixed answer to the asker (I-3).
            logger.warning("discovery: a step billed to another account did not start: %s", exc)
            raise BudgetExhausted(PAYER_BUDGET_DETAIL) from None
        if budget and account is not None and account == service.admin_account_id and not administrators_own_live(service, owner):
            # The platform pays (plan §2.6) -- the shadow, a brief of an
            # existing topic: its ceiling of the day before the first request,
            # as the month's just above (R-D26, U-2). The administrator's own
            # `live` is billed to the same account and has no limit (U-15).
            ensure_platform_cap(service, asker=owner)
        context = _Context(service, account)
        token = _open.set(context)
        try:
            yield account
        finally:
            context.closed = True
            _open.reset(token)


def require_billing(
    service: AINewsService | None = None, *, provider: str | None = None, model: str | None = None
) -> None:
    """Refuse a paid request before it is sent, unless it may be paid for.

    The first statement of every function of `PAID_MODULES` that reaches a
    transport, naming the pair it is about to bill
    (`tests/test_owner_billing.py`); `service` defaults to the open context's.
    Refused with `BillingRefused`, in this order: under a service lock; with
    no context open, or with the one the call was queued from closed; when the
    account on the bill is not the context's payer -- a billing block opened
    inside it, `owner_billing`, `owner_generation` or a bare `usage_account`,
    would put the spend on another bill; without a pair; without a price for
    it, or with the price list not readable in time.
    """

    context = _open.get()
    if service is None and context is not None:
        service = context.service
    _refuse_under_locks("require_billing", service, BillingRefused)
    if context is None:
        raise BillingRefused(
            "require_billing: no paid context is open; a paid call of app/discovery runs inside discovery_billing"
        )
    if context.closed:
        raise BillingRefused(
            "require_billing: the paid context this call was queued from has closed; "
            "a task queued with submit_in_context is waited for inside its block"
        )
    if current_account() != context.payer:
        raise BillingRefused(
            "require_billing: the account on the bill is not the payer of the open paid context; "
            "a billing block opened inside discovery_billing must not move its spend to another bill"
        )
    if not provider or not model:
        raise BillingRefused(
            "require_billing: a paid call names the pair it bills, a provider and a model; "
            "without the pair there is no rate to check"
        )
    if not _priced_now(service, provider, model):
        raise BillingRefused(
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
    hold, and the lock is waited for `PRICE_LIST_WAIT_SECONDS` at most.
    """

    lock = service.db.lock
    if not lock.acquire(timeout=PRICE_LIST_WAIT_SECONDS):
        raise BillingRefused(
            f"require_billing: db.lock was not free for {PRICE_LIST_WAIT_SECONDS:g} s to read the price list; "
            "a thread that holds it may be waiting for this call"
        )
    try:
        listed = service.db.list_usage_rates(provider)
    finally:
        lock.release()
    rates = select_rates(listed, provider, model, utc_now_naive().isoformat())
    return any(
        cost_for(UsageRecord(call_id="", kind="", provider=provider, model=model, status=STATUS_OK, **probe), rates)[0]
        is not None
        for probe in _PROBES
    )


def submit_in_context(executor: Executor, fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> Future[T]:
    """`executor.submit(fn, ...)` in a copy of the calling thread's context, never from under a lock.

    The account on the bill, the open paid context and the job's progress are
    context variables, and a pool thread does not inherit them. The copy is
    taken when the task is queued, and the paid context in it closes with its
    block: a task that outlives the block is refused at its next paid call, so
    wait for it inside. The guard is asked first, on this thread: the pool
    thread holds no lock of its own, and its guard would pass while this one
    holds a lock and waits for the task.
    """

    _refuse_under_locks("submit_in_context", getattr(_open.get(), "service", None))
    return executor.submit(contextvars.copy_context().run, fn, *args, **kwargs)


def free_pool(workers: int, *, name: str) -> ThreadPoolExecutor:
    """A pool of at most `workers` threads for the free work of `app/discovery`: queue to it with `submit_free`.

    Made here because a pool is made nowhere else in `app` (the inventory of
    `tests/test_owner_billing.py`): a pool of a module of its own would be a
    queue past the guard.
    """

    return _pool(workers, name)


def paid_pool(workers: int, *, name: str) -> ThreadPoolExecutor:
    """A pool of at most `workers` threads for the paid work of `app/discovery`: queue to it with `submit_in_context`.

    The vectors of a run (step DS-3.1): hundreds of short requests the cloud
    takes ten a second, a few at a time. Made here for the reason `free_pool`
    is. A task queued with `submit_free` instead would carry no context, and
    `require_billing` would refuse it before its request.
    """

    return _pool(workers, name)


def _pool(workers: int, name: str) -> ThreadPoolExecutor:
    if workers < 1:
        raise ValueError(f"a pool has at least one thread, got {workers}")
    return ThreadPoolExecutor(max_workers=workers, thread_name_prefix=name)


def submit_free(executor: Executor, fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> Future[T]:
    """`executor.submit(fn, ...)` for a task that spends nothing: never from under a lock, and in an empty context.

    The guard of `submit_in_context`, on this thread, for the same reason: the
    pool thread holds no lock of its own while this one may hold one and wait.
    No context goes with the task -- not the paid one, not the account on the
    bill: a free task that reached a paid client by mistake would find no
    context open, and `require_billing` refuses it before the request.
    """

    _refuse_under_locks("submit_free", getattr(_open.get(), "service", None))
    return executor.submit(contextvars.Context().run, fn, *args, **kwargs)
