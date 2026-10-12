"""Paid calls outside the shared generator: the billing core and the way into it.

Discovery v2 calls models and the Search API from a thread of its own through
clients of its own -- no shared generator, no `generation_lock` (decision R-D10,
ADR-D02). The rule every paid call has lived by stays: the month of whoever
pays is checked before anything is spent, and every ledger row names that
account. This file states the rule for the new way in, before the code (step
DS-0.4a of `docs/discovery/stage2/plan.md`, invariants I-D2 and I-D3):

- `AINewsService.owner_billing` -- the core under both paid contexts: the
  payer's budget and account; no generator lock, no owner settings;
- `discovery_billing` -- the only way into a paid call from `app/discovery/*`,
  refused under `db.lock` or `generation_lock`, whichever way the lock was taken;
- `require_billing` -- the first line of a paid client: no open context, a
  closed one, an account on the bill other than the context's payer, a lock
  held, no pair named or no price for it, and nothing is sent;
- `submit_in_context` -- a task in a thread pool still bills the payer, and is
  never queued from under a lock;
- the inventories: every transport call of a paid module checks its billing
  first, no free module imports a paid one, every module of `app/discovery`
  that reaches the network is on one of the two lists, and no task leaves its
  thread there past `submit_in_context`.

The control case is v1: `owner_generation` is entered under `generation_lock`
and must keep working exactly as it does.

The expectations were committed as `xfail(strict=True)` before the code
(DS-0.4a) and lost the marker with it (DS-0.4b). So were the findings of the
review of wave 0, part 2 -- a pool past the guard, the payer of a nested block,
a task that outlives its block, a call without a pair: written down first,
then fixed in one commit.
"""

from __future__ import annotations

import ast
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import TypeVar
from zoneinfo import ZoneInfo

import pytest

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.budget import BUDGET_FX_SETTING_KEY, BudgetExhausted
from app.db import generating, synchronized
from app.discovery import paid
from app.editorial_settings import EditorialSettings
from app.service import AINewsService
from app.usage_pricing import MICRO, Rate
from app.usage_tracking import STATUS_OK, UsageRecord, current_account, usage_account

T = TypeVar("T")

REPO = Path(__file__).resolve().parents[1]

# How a thread comes to hold a service lock. The decorators count their depth
# in `app.db.lock_state`; a plain `with` counts nothing -- and the surface
# adaptation takes the generator lock exactly that way (`_adapt_call` in
# `app/surface_service.py`). A guard has to see all four.
DB_LOCK_WAYS = ("db.lock by @synchronized", "db.lock by with")
GENERATOR_LOCK_WAYS = ("generation_lock by @generating", "generation_lock by with")

# A pair the built-in price list prices.
PRICED = {"provider": "deepseek", "model": "deepseek-v4-flash"}


@pytest.fixture()
def moderator_id(service: AINewsService) -> str:
    account_id = new_account_id()
    service.db.insert_account(
        account_id=account_id,
        login="editor.two",
        role=ROLE_MODERATOR,
        password_hash=None,
        email="editor.two@ainewsdesk.ru",
    )
    return account_id


def _admin(service: AINewsService) -> str:
    return str(service.admin_account_id)


def _platform_rate(service: AINewsService) -> None:
    """A step the platform pays for starts only with the administrator's dollar
    rate stored (clarification U-2, `app/discovery/limits.py`)."""

    service.db.write_runtime_setting(BUDGET_FX_SETTING_KEY, "90", updated_by="test")


def _spent_month(service: AINewsService, account_id: str) -> None:
    """A ceiling of 10 roubles and a ledger line of 12, in the month the service clock is in."""

    service.db.update_account(account_id, monthly_budget_rub_micros=10 * MICRO)
    today = datetime.now(tz=ZoneInfo(service.settings.timezone)).date().isoformat()
    service.db.conn.execute(
        """
        INSERT INTO generation_usage(
          call_id, attempt, created_at, local_day, actor, trigger, owner_kind, owner_id,
          account_id, kind, category, round, provider, model, status, units,
          input_tokens, output_tokens, currency, cost_micros, rate_ids_json, raw_usage_json
        )
        VALUES(?, 1, ?, ?, 'scheduler', 'scheduled', 'none', '', ?, 'post_summary',
               'text', 0, 'gigachat', 'GigaChat-2-Max', 'ok', 0, 1000, 100, 'RUB', ?, '[]', '{}')
        """,
        (f"spent-{account_id}", f"{today}T09:00:00", today, account_id, 12 * MICRO),
    )
    service.db.conn.commit()


def _paid_call(service: AINewsService, call_id: str) -> None:
    """One priced request, booked the way every paid request is: the scope names the account."""

    service.generator._record_usage(
        UsageRecord(
            call_id=call_id, kind="post_summary", status=STATUS_OK,
            input_tokens=1000, output_tokens=100, **PRICED,
        )
    )


def _billed(service: AINewsService, call_id: str) -> str | None:
    row = service.db.conn.execute(
        "SELECT account_id FROM generation_usage WHERE call_id = ?", (call_id,)
    ).fetchone()
    assert row is not None, f"no ledger row for {call_id}"
    return row["account_id"]


def _ledger_lines(service: AINewsService, call_id: str | None = None) -> int:
    if call_id is None:
        return service.db.conn.execute("SELECT COUNT(*) FROM generation_usage").fetchone()[0]
    return service.db.conn.execute(
        "SELECT COUNT(*) FROM generation_usage WHERE call_id = ?", (call_id,)
    ).fetchone()[0]


def _run_holding(service: AINewsService, how: str, work: Callable[[], T]) -> T:
    """Run `work` on this thread while it holds the lock `how` names, taken the way it names."""

    if how == "db.lock by @synchronized":
        @synchronized
        def held(self: AINewsService) -> T:
            return work()

        return held(service)
    if how == "generation_lock by @generating":
        @generating
        def held(self: AINewsService) -> T:
            return work()

        return held(service)
    lock = service.db.lock if how == "db.lock by with" else service.generation_lock
    with lock:
        return work()


def _lock_named(how: str) -> str:
    return how.split(" ")[0]


# --- The core: budget and account, nothing else -----------------------------------


def test_owner_billing_takes_no_generator_lock_and_applies_no_settings(
    service: AINewsService, moderator_id: str, monkeypatch
) -> None:
    """The core bills and does nothing else. The generator lock is held by
    another thread the whole time: a core that took it, even for a moment,
    would wait here. And the owner's settings are a trap: they belong to the
    shared generator, which a discovery client never touches."""

    def trap(self, generator=None):
        raise AssertionError("owner_billing pushed an owner's settings into the shared generator")

    monkeypatch.setattr(EditorialSettings, "apply_to", trap)
    holding, release = threading.Event(), threading.Event()

    def hold() -> None:
        with service.generation_lock:
            holding.set()
            release.wait(timeout=10)

    seen: list[object] = []

    def bill() -> None:
        try:
            with service.owner_billing(moderator_id) as payer:
                seen.append((payer, current_account()))
        except BaseException as exc:  # noqa: BLE001 -- asserted on in the main thread
            seen.append(exc)

    holder = threading.Thread(target=hold, daemon=True)
    holder.start()
    assert holding.wait(timeout=10)
    worker = threading.Thread(target=bill, daemon=True)
    worker.start()
    worker.join(timeout=5)
    finished = not worker.is_alive()
    release.set()
    holder.join(timeout=10)
    worker.join(timeout=10)

    assert finished, "owner_billing waited for generation_lock held by another thread"
    assert seen == [(moderator_id, moderator_id)]


def test_the_payer_not_the_owner_is_on_the_ledger_row(service: AINewsService, moderator_id: str) -> None:
    """The platform pays for a shadow run of a moderator's topic
    (`docs/discovery/stage2/plan.md` §2.6): the material is the moderator's,
    the ledger row the administrator's. Without a payer the owner pays."""

    admin = _admin(service)
    _platform_rate(service)

    with paid.discovery_billing(service, moderator_id, payer=admin) as payer:
        assert payer == admin
        _paid_call(service, "shadow")
    with paid.discovery_billing(service, moderator_id) as payer:
        assert payer == moderator_id
        _paid_call(service, "live")
    with service.owner_billing(moderator_id, payer=admin):
        _paid_call(service, "core")
    with service.owner_billing(None):
        _paid_call(service, "nobody's")

    assert _billed(service, "shadow") == admin
    assert _billed(service, "live") == moderator_id
    assert _billed(service, "core") == admin
    assert _billed(service, "nobody's") == admin
    assert current_account() is None


def test_a_spent_month_of_the_payer_is_refused_before_the_block(
    service: AINewsService, moderator_id: str
) -> None:
    """ADR-003 §3 for the new way in: the refusal comes before the first
    request, so it costs nothing and writes no line."""

    _spent_month(service, moderator_id)
    lines = _ledger_lines(service)
    entered: list[str] = []

    with pytest.raises(BudgetExhausted, match="budget exhausted"):
        with paid.discovery_billing(service, moderator_id):
            entered.append("their own month")
    with pytest.raises(BudgetExhausted, match="budget exhausted"):
        with paid.discovery_billing(service, _admin(service), payer=moderator_id):
            entered.append("billed to a spent month")
    with pytest.raises(BudgetExhausted, match="budget exhausted"):
        with service.owner_billing(_admin(service), payer=moderator_id):
            entered.append("the core")

    assert entered == []
    assert _ledger_lines(service) == lines


def test_the_payers_month_decides_and_a_step_of_a_claimed_run_skips_it(
    service: AINewsService, moderator_id: str
) -> None:
    """A shadow run of a moderator whose month is spent is the platform's bill,
    so the platform's month is the one checked. A step of a run already
    claimed goes with `budget=False`: the month was checked at the claim and
    the run's own caps take it from there (I-D3, ADR-003 §5)."""

    _spent_month(service, moderator_id)
    _platform_rate(service)
    entered: list[str] = []

    with paid.discovery_billing(service, moderator_id, payer=_admin(service)):
        entered.append("shadow")
    with paid.discovery_billing(service, moderator_id, budget=False):
        entered.append("a step of a claimed run")

    assert entered == ["shadow", "a step of a claimed run"]


# --- The way in from app/discovery: never under a service lock ---------------------


@pytest.mark.parametrize("how", DB_LOCK_WAYS + GENERATOR_LOCK_WAYS)
def test_discovery_billing_is_refused_under_either_lock(
    service: AINewsService, moderator_id: str, how: str
) -> None:
    """I-D2: the network of `app/discovery/*` goes outside both locks. The
    way into a paid call is where that is checked -- before the budget is
    read, before the account is set."""

    entered: list[str] = []

    def enter() -> None:
        with paid.discovery_billing(service, moderator_id):
            entered.append("body")

    with pytest.raises(RuntimeError, match=_lock_named(how)):
        _run_holding(service, how, enter)
    assert entered == []
    assert current_account() is None


@pytest.mark.parametrize("how", GENERATOR_LOCK_WAYS)
def test_owner_generation_under_generation_lock_works_as_it_does_today(
    service: AINewsService, moderator_id: str, how: str
) -> None:
    """The control case. v1 enters its context under the generator lock --
    lock first, context second (`generating_for`) -- and nothing of the new
    way in may stand in its way: a guard in the shared core would have
    stopped every generation (ADR-D02, alternatives)."""

    service.editorial_for(moderator_id).update_provider_settings(content_provider="local", image_provider="local")
    # The previous owner's selection, left on the shared generator.
    service.generator.set_provider_overrides(content_provider="deepseek", image_provider="yandexart")
    seen: dict[str, object] = {}

    def generate() -> None:
        with service.owner_generation(moderator_id):
            seen["account"] = current_account()
            seen["provider"] = service.generator.content_provider_override
            _paid_call(service, "v1 under the lock")

    _run_holding(service, how, generate)

    assert seen == {"account": moderator_id, "provider": "local"}
    assert _billed(service, "v1 under the lock") == moderator_id
    assert current_account() is None


# --- The first line of a paid client ------------------------------------------------


def test_require_billing_without_an_open_context_is_refused(
    service: AINewsService, moderator_id: str
) -> None:
    """A paid client of `app/discovery/*` runs inside `discovery_billing` and
    nowhere else. The core alone is not that: the lock guard lives in the
    way in, and a client reached from v1's context would skip it."""

    with pytest.raises(RuntimeError, match="billing"):
        paid.require_billing()
    with pytest.raises(RuntimeError, match="billing"):
        paid.require_billing(service, **PRICED)
    with service.owner_billing(moderator_id):
        with pytest.raises(RuntimeError, match="billing"):
            paid.require_billing(**PRICED)
    with service.owner_generation(moderator_id):
        with pytest.raises(RuntimeError, match="billing"):
            paid.require_billing(**PRICED)


def test_require_billing_inside_the_context_passes(service: AINewsService, moderator_id: str) -> None:
    with paid.discovery_billing(service, moderator_id):
        paid.require_billing(**PRICED)
        paid.require_billing(service, provider="gigachat", model="GigaChat-2-Max")
        # A provider's `*` row prices the model it adds tomorrow, as the ledger does.
        paid.require_billing(provider="yandexart", model="aliceai-image-art-9.0")


def test_the_discovery_model_and_the_id_it_moves_to_are_priced(service: AINewsService, moderator_id: str) -> None:
    """The Discovery tasks call `DISCOVERY_LLM_MODEL` (step DS-0.8, R-D36):
    `deepseek-v4-flash` until the switch, `deepseek-flash` after it. A paid
    client opens with `require_billing`, so an id without a rate in force would
    refuse every call of those tasks before the network. The built-in price
    list carries both."""

    with paid.discovery_billing(service, moderator_id):
        paid.require_billing(provider="deepseek", model=service.settings.discovery_llm_model)
        paid.require_billing(provider="deepseek", model="deepseek-flash")


def test_require_billing_refuses_a_pair_without_a_rate(service: AINewsService, moderator_id: str) -> None:
    """A row without a price is spend the budget does not see (I-D8): the
    month looks cheaper than it is. So a pair the ledger could not price is
    refused before the request, not discovered on the ledger afterwards --
    and a rate for the input alone does not price a call that answers with
    output: half a price is a wrong price, and the row would carry none. The
    price list is read as it stands: what the administrator types in counts
    at once."""

    def rate(unit: str) -> None:
        with service.db.lock:
            service.db.insert_usage_rate(
                Rate("nosuchprovider", "m-1", unit, "RUB", MICRO, "2026-01-01T00:00:00"),
                source="manual",
                created_by="admin:alexa",
            )

    with paid.discovery_billing(service, moderator_id):
        # The model that died on 2026-07-24 has no rate row (`app/generation_models.py`).
        with pytest.raises(RuntimeError, match="rate"):
            paid.require_billing(provider="deepseek", model="deepseek-chat")
        with pytest.raises(RuntimeError, match="rate"):
            paid.require_billing(provider="nosuchprovider", model="m-1")

        rate("input")
        with pytest.raises(RuntimeError, match="rate"):
            paid.require_billing(provider="nosuchprovider", model="m-1")
        rate("output")
        paid.require_billing(provider="nosuchprovider", model="m-1")


@pytest.mark.parametrize("how", DB_LOCK_WAYS + GENERATOR_LOCK_WAYS)
def test_require_billing_is_refused_under_either_lock(
    service: AINewsService, moderator_id: str, how: str
) -> None:
    """The context is open first and a lock is taken afterwards: the guard is
    asked again at every paid call, so opening the context early is no way
    round it (I-D2)."""

    with paid.discovery_billing(service, moderator_id):
        with pytest.raises(RuntimeError, match=_lock_named(how)):
            _run_holding(service, how, lambda: paid.require_billing(**PRICED))
        # Released again, the same call passes.
        paid.require_billing(**PRICED)


def test_a_paid_call_inside_the_context_names_its_pair(service: AINewsService, moderator_id: str) -> None:
    """The rate is checked for the pair a call names, so a call that names
    none skips the one check that stops a request the ledger could not price
    (I-D8). The inventory below holds the paid modules to naming one; the
    call itself refuses an empty one, whatever spelling left it empty."""

    with paid.discovery_billing(service, moderator_id):
        for pair in (
            {},
            {"provider": "deepseek"},
            {"model": "deepseek-v4-flash"},
            {"provider": "", "model": "deepseek-v4-flash"},
            # A provider whose `*` row prices any model would price this one too.
            {"provider": "yandexart", "model": ""},
        ):
            with pytest.raises(RuntimeError, match="pair"):
                paid.require_billing(**pair)
        paid.require_billing(**PRICED)


def test_a_block_inside_the_context_does_not_change_who_pays(service: AINewsService, moderator_id: str) -> None:
    """The platform pays for a shadow run of a moderator's topic: the context
    is opened with the administrator as the payer (plan §2.6). A billing block
    opened inside it -- the core for the material's owner, v1's context, a
    bare account scope -- would put the next request on another account, and
    the run's spend would leave the bill it was claimed on (I-D8). The context
    remembers its payer, and a paid call checks the account against it."""

    admin = _admin(service)
    lines = _ledger_lines(service)

    with paid.discovery_billing(service, moderator_id, payer=admin, budget=False):
        with service.owner_billing(moderator_id, budget=False):
            with pytest.raises(RuntimeError, match="payer"):
                paid.require_billing(**PRICED)
        with service.owner_generation(moderator_id, budget=False):
            with pytest.raises(RuntimeError, match="payer"):
                paid.require_billing(**PRICED)
        with usage_account(None):
            with pytest.raises(RuntimeError, match="payer"):
                paid.require_billing(**PRICED)
        # The context's own payer named again changes nothing; and with the
        # inner blocks gone, the call passes.
        with usage_account(admin):
            paid.require_billing(**PRICED)
        paid.require_billing(**PRICED)
        # A context opened inside is a context of its own, with its own payer.
        with paid.discovery_billing(service, moderator_id, budget=False):
            paid.require_billing(**PRICED)
        paid.require_billing(**PRICED)

    assert _ledger_lines(service) == lines
    assert current_account() is None


# --- The budget read and the thread pool ------------------------------------------


@pytest.mark.parametrize("entry", ["owner_generation", "owner_billing"])
def test_the_budget_is_read_under_db_lock(
    service: AINewsService, moderator_id: str, monkeypatch, entry: str
) -> None:
    """The check on the way into a paid call runs from HTTP threads, the tick
    and the discovery job at once, on the one shared connection
    (`tests/test_session_concurrency.py` shows what two readers of one
    statement do to each other). It reads the month's sums, the calls with no
    price and the account's limit; until now only the limit was read under
    `db.lock`, by `find_account` itself.

    Another thread holds `db.lock`; the check has to wait for it. Each of the
    three reads says whether it did: made while the other thread still held
    the lock, or made without holding it -- either is the defect.
    """

    holding, release, read_seen = threading.Event(), threading.Event(), threading.Event()
    # (what was read, the other thread held db.lock, this thread held it)
    reads: list[tuple[str, bool, bool]] = []

    def spying(name: str):
        read = getattr(service.db, name)

        def spy(*args, **kwargs):
            reads.append((name, holding.is_set(), service.db.lock._is_owned()))
            read_seen.set()
            return read(*args, **kwargs)

        return spy

    for name in ("usage_totals", "usage_unpriced_count", "find_account"):
        monkeypatch.setattr(service.db, name, spying(name))

    def hold() -> None:
        with service.db.lock:
            holding.set()
            release.wait(timeout=10)
            # Cleared before the lock is let go: a read after this point is
            # one the lock let through.
            holding.clear()

    failure: list[BaseException] = []

    def check() -> None:
        try:
            with getattr(service, entry)(moderator_id):
                pass
        except BaseException as exc:  # noqa: BLE001 -- asserted on in the main thread
            failure.append(exc)

    holder = threading.Thread(target=hold, daemon=True)
    holder.start()
    assert holding.wait(timeout=10)
    worker = threading.Thread(target=check, daemon=True)
    worker.start()
    # Time for a read that does not wait; one that waits cannot happen yet.
    read_seen.wait(timeout=0.5)
    release.set()
    holder.join(timeout=10)
    worker.join(timeout=10)

    assert not worker.is_alive()
    assert not failure, failure
    assert [name for name, _, _ in reads] == ["usage_totals", "usage_unpriced_count", "find_account"]
    assert [name for name, other, _ in reads if other] == [], "read while another thread held db.lock"
    assert [name for name, _, own in reads if not own] == [], "read without db.lock"


def test_a_ledger_row_from_a_pool_thread_carries_the_payer(service: AINewsService, moderator_id: str) -> None:
    """Embeddings and page extraction run in a thread pool (plan, steps 2.4
    and 3.1), and a pool thread does not inherit the context of the thread
    that queued the task. A row written there has no account, and the next
    start gives it to the administrator (`_adopt_ownerless_material`) --
    spend that walks past the payer's budget (risk R2). `submit_in_context`
    carries the payer and the open context over.

    The plain `submit` beside it is the trap itself, and the proof that the
    tasks really ran on another thread rather than on this one."""

    caller = threading.get_ident()

    def checked_call(call_id: str) -> int:
        paid.require_billing(**PRICED)
        _paid_call(service, call_id)
        return threading.get_ident()

    def unchecked_call(call_id: str) -> int:
        _paid_call(service, call_id)
        return threading.get_ident()

    with ThreadPoolExecutor(max_workers=2) as pool:
        with paid.discovery_billing(service, moderator_id):
            carried = paid.submit_in_context(pool, checked_call, call_id="carried").result(timeout=10)
            refused = pool.submit(checked_call, "refused")
            lost = pool.submit(unchecked_call, "lost").result(timeout=10)
            with pytest.raises(RuntimeError, match="billing"):
                refused.result(timeout=10)

    assert caller not in (carried, lost)
    assert _billed(service, "carried") == moderator_id
    assert _billed(service, "lost") is None
    assert _ledger_lines(service, "refused") == 0

    # The next start: the row that kept its payer stays theirs, the lost one
    # goes to the administrator.
    service._adopt_ownerless_material()
    assert _billed(service, "carried") == moderator_id
    assert _billed(service, "lost") == _admin(service)


@pytest.mark.parametrize("how", DB_LOCK_WAYS + GENERATOR_LOCK_WAYS)
def test_a_task_is_never_queued_from_under_either_lock(
    service: AINewsService, moderator_id: str, how: str
) -> None:
    """A pool thread holds no lock of its own, so the guard of a paid call
    passes there while the thread that queued the task holds one and waits
    for the result. Under `generation_lock` the request goes out under that
    thread's lock -- the one I-D2 keeps the network of app/discovery out of;
    under `db.lock` the task waits for the price list, and its submitter for
    the task, for ever. The guard is asked where the task is queued, before
    anything runs."""

    ran: list[str] = []

    with ThreadPoolExecutor(max_workers=1) as pool:
        with paid.discovery_billing(service, moderator_id):
            with pytest.raises(RuntimeError, match=_lock_named(how)):
                _run_holding(service, how, lambda: paid.submit_in_context(pool, ran.append, "ran"))

    assert ran == []


@pytest.mark.parametrize("how", ("db.lock by @synchronized", "generation_lock by @generating"))
def test_a_service_method_under_a_lock_cannot_hand_a_discovery_step_to_a_pool(
    service: AINewsService, moderator_id: str, how: str
) -> None:
    """The same way round, before any context is open: a method of the
    service, under one of its locks, hands a step of app/discovery to a pool
    and waits. The step opens `discovery_billing` on the pool thread, which
    holds nothing, so the way in lets it through and its network runs under
    the lock. No service is known yet to ask its locks; the decorators count
    their depth on the thread that holds them, and that thread queues."""

    entered: list[str | None] = []

    def step() -> None:
        with paid.discovery_billing(service, moderator_id, budget=False):
            entered.append(current_account())

    with ThreadPoolExecutor(max_workers=1) as pool:
        with pytest.raises(RuntimeError, match=_lock_named(how)):
            _run_holding(service, how, lambda: paid.submit_in_context(pool, step).result(timeout=10))

    assert entered == []


def test_the_price_list_is_not_waited_for_forever(
    service: AINewsService, moderator_id: str, monkeypatch
) -> None:
    """What no guard at the queue can see: the lock taken after the task was
    queued, and the wait for the task under it. The paid call reads the price
    list under `db.lock`; its submitter holds the lock and waits for the call.
    The read gives up after a while and refuses -- the deadlock becomes an
    error the step reports, and the service gets its lock back."""

    # A short wait for the test. Created if missing: the expectation was
    # written before the setting, and fails on the wait itself, not on a name.
    monkeypatch.setattr(paid, "PRICE_LIST_WAIT_SECONDS", 0.2, raising=False)
    queued = threading.Event()

    def task() -> str:
        queued.wait(timeout=10)
        paid.require_billing(**PRICED)
        return "sent"

    with ThreadPoolExecutor(max_workers=1) as pool:
        with paid.discovery_billing(service, moderator_id):
            future = paid.submit_in_context(pool, task)
            with service.db.lock:
                queued.set()
                with pytest.raises(RuntimeError, match="db.lock"):
                    future.result(timeout=3)
            # The lock is free again, and so is the price list.
            paid.require_billing(**PRICED)


def test_a_task_that_outlives_its_block_is_refused(service: AINewsService, moderator_id: str) -> None:
    """The copy of the context is taken when the task is queued, so a task
    still waiting when its block ends carries the open context -- and the
    payer -- past the end of the block: the step of a run that was finished,
    cancelled or stopped at its cap goes on spending. The context is one
    object every copy shares, and it is closed when the block ends."""

    gate = threading.Event()

    def late() -> None:
        gate.wait(timeout=10)
        paid.require_billing(**PRICED)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with paid.discovery_billing(service, moderator_id):
            future = paid.submit_in_context(pool, late)
        gate.set()
        with pytest.raises(RuntimeError, match="closed"):
            future.result(timeout=10)


# --- The inventories of paid and free modules ---------------------------------------
#
# Every paid module is missing until wave 1, so the two inventories pass on
# nothing for now. The planted tree below runs the same code over modules that
# do exist, so neither can pass by construction.

# What a client calls to reach the network: `app/http_client.py` and urllib. A
# transport injected for the tests keeps one of these names
# (`self.post_bytes(...)`), or the check cannot see it.
TRANSPORTS = frozenset(
    {"get_bytes", "post_bytes", "delete_bytes", "get_json", "post_json", "delete_json", "urlopen", "_urlopen"}
)
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
SCOPES = (*FUNCTIONS, ast.ClassDef)


def _name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _own_calls(node: ast.AST, skip: tuple[type, ...]) -> Iterator[ast.Call]:
    """The calls `node` makes itself: not those of the scopes nested in it."""

    pending = list(ast.iter_child_nodes(node))
    while pending:
        child = pending.pop()
        if isinstance(child, skip):
            continue
        if isinstance(child, ast.Call):
            yield child
        pending.extend(ast.iter_child_nodes(child))


def _reaches_transport(node: ast.AST, skip: tuple[type, ...]) -> bool:
    return any(_name(call.func) in TRANSPORTS for call in _own_calls(node, skip))


def _checks_billing_first(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """The first statement after the docstring is `require_billing(provider=..., model=...)`.

    The pair is part of the rule: without it there is no rate to check, and a
    request the ledger cannot price is spend the budget does not see. A pair
    spelled `None` or `""` is no pair; a variable is read at run time, where
    `require_billing` refuses an empty one.
    """

    body = function.body
    docstring = body[0].value if body and isinstance(body[0], ast.Expr) else None
    if isinstance(docstring, ast.Constant) and isinstance(docstring.value, str):
        body = body[1:]
    if not body or not isinstance(body[0], ast.Expr) or not isinstance(body[0].value, ast.Call):
        return False
    call = body[0].value
    named = {keyword.arg: keyword.value for keyword in call.keywords}
    return _name(call.func) == "require_billing" and all(
        key in named and not (isinstance(named[key], ast.Constant) and named[key].value in (None, ""))
        for key in ("provider", "model")
    )


def unbilled_transport_calls(source: str) -> list[str]:
    """Where a paid module reaches a transport without checking its billing first.

    Every function that calls a transport is checked on its own, a nested one
    included; a transport called at import time is `<module>`.
    """

    tree = ast.parse(source)
    found = ["<module>"] if _reaches_transport(tree, FUNCTIONS) else []

    def visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, FUNCTIONS):
                name = f"{prefix}{child.name}"
                if _reaches_transport(child, SCOPES) and not _checks_billing_first(child):
                    found.append(name)
                visit(child, f"{name}.")
            elif isinstance(child, ast.ClassDef):
                visit(child, f"{prefix}{child.name}.")
            else:
                visit(child, prefix)

    visit(tree, "")
    return found


def paid_imports(source: str, package: str, paid_modules: tuple[str, ...]) -> list[str]:
    """The paid modules a source imports, in any spelling of an import.

    `package` is the package the source belongs to, for its relative imports.
    """

    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            origin = node.module or ""
            if node.level:
                parts = package.split(".")
                base = parts[: len(parts) - (node.level - 1)]
                origin = ".".join([*base, node.module] if node.module else base)
            names = [origin, *(f"{origin}.{alias.name}" for alias in node.names)]
        else:
            continue
        found.update(
            target for target in paid_modules for name in names if name == target or name.startswith(f"{target}.")
        )
    return sorted(found)


def _module_files(root: Path, module: str) -> list[tuple[str, Path]]:
    """`(dotted name, path)` of every file of `module` under `root`; none while it does not exist."""

    base = root.joinpath(*module.split("."))
    if base.with_suffix(".py").is_file():
        return [(module, base.with_suffix(".py"))]
    files = []
    for path in sorted(base.rglob("*.py")) if base.is_dir() else []:
        parts = path.relative_to(root).with_suffix("").parts
        files.append((".".join(parts[:-1] if parts[-1] == "__init__" else parts), path))
    return files


def _package_of(name: str, path: Path) -> str:
    return name if path.name == "__init__.py" else name.rpartition(".")[0]


def _unbilled(root: Path, paid_modules: tuple[str, ...]) -> dict[str, list[str]]:
    return {
        name: problems
        for module in paid_modules
        for name, path in _module_files(root, module)
        if (problems := unbilled_transport_calls(path.read_bytes().decode("utf-8")))
    }


def _importing_paid(
    root: Path, free_modules: tuple[str, ...], paid_modules: tuple[str, ...]
) -> dict[str, list[str]]:
    return {
        name: imported
        for module in free_modules
        for name, path in _module_files(root, module)
        if (imported := paid_imports(path.read_bytes().decode("utf-8"), _package_of(name, path), paid_modules))
    }


# The lists of the plan (§2.2, I-D3), repeated so that the planted tree does not
# need the module under test, and pinned against it below.
PLAN_PAID = ("app.discovery.llm_client", "app.discovery.search_client", "app.discovery.embeddings")
PLAN_FREE = ("app.discovery.fetcher", "app.discovery.feeds", "app.discovery.registries", "app.discovery.extract")


def test_the_paid_and_free_lists_are_the_plans() -> None:
    """A module moves from one list to the other in a commit that says so."""

    assert paid.PAID_MODULES == PLAN_PAID
    assert paid.FREE_MODULES == PLAN_FREE


def test_every_transport_call_of_a_paid_module_checks_its_billing_first() -> None:
    """I-D3: the runtime check refuses a request that may not be paid for, and
    this makes sure it is asked -- first, before anything that could fail
    half-way through a paid request."""

    assert _unbilled(REPO, paid.PAID_MODULES) == {}


def test_no_free_module_imports_a_paid_client() -> None:
    """The fetcher, the feeds, the registries and the extractor spend nothing,
    and a paid client imported there would be a paid call outside every run
    cap (I-D3)."""

    assert _importing_paid(REPO, paid.FREE_MODULES, paid.PAID_MODULES) == {}


PLANTED_CLIENT = '''
from app.discovery.paid import require_billing
from app.http_client import get_bytes, post_json


def submit(url, payload):
    """Send one request."""
    require_billing(provider="yandexsearch", model="web-async")
    return post_json(url, payload)


def unchecked(url):
    return get_bytes(url)


def checked_second(url):
    url = url.strip()
    require_billing(provider="yandexsearch", model="web-async")
    return get_bytes(url)


def without_the_pair(url):
    require_billing()
    return get_bytes(url)


def an_empty_pair(url):
    require_billing(provider=None, model="")
    return get_bytes(url)


def no_network(text):
    return text.strip()


class Client:
    def embed(self, texts):
        require_billing(provider="yandexai", model="text-embedding")
        return self.post_bytes("https://x.test", b"")

    def poll(self, operation):
        return self.get_json(f"https://x.test/{operation}")

    def batch(self, texts):
        def one(text):
            return post_json("https://x.test", {"text": text})

        return [one(text) for text in texts]

    async def stream(self):
        return urlopen("https://x.test")


ON_IMPORT = get_bytes("https://x.test")
'''


def test_the_inventories_are_not_empty_by_construction(tmp_path: Path) -> None:
    """The same inventories over a planted tree: a paid module as a file and
    one as a package, a free module as a file and one as a package."""

    discovery = tmp_path / "app" / "discovery"
    (discovery / "search_client").mkdir(parents=True)
    (discovery / "feeds").mkdir()
    (discovery / "llm_client.py").write_text(PLANTED_CLIENT, encoding="utf-8")
    (discovery / "search_client" / "__init__.py").write_text("", encoding="utf-8")
    (discovery / "search_client" / "deferred.py").write_text(
        "from app.http_client import get_json\n\n\ndef fetch(operation):\n    return get_json(operation)\n",
        encoding="utf-8",
    )
    (discovery / "fetcher.py").write_text("from .llm_client import Client\n", encoding="utf-8")
    (discovery / "feeds" / "__init__.py").write_text("from ..search_client import deferred\n", encoding="utf-8")
    (discovery / "extract.py").write_text("from app.discovery.paid import submit_in_context\n", encoding="utf-8")

    assert _unbilled(tmp_path, PLAN_PAID) == {
        "app.discovery.llm_client": [
            "<module>", "unchecked", "checked_second", "without_the_pair", "an_empty_pair",
            "Client.poll", "Client.batch.one", "Client.stream",
        ],
        "app.discovery.search_client.deferred": ["fetch"],
    }
    assert _importing_paid(tmp_path, PLAN_FREE, PLAN_PAID) == {
        "app.discovery.fetcher": ["app.discovery.llm_client"],
        "app.discovery.feeds": ["app.discovery.search_client"],
    }


@pytest.mark.parametrize(
    ("line", "imported"),
    [
        ("import app.discovery.llm_client", ["app.discovery.llm_client"]),
        ("import app.discovery.embeddings as vectors", ["app.discovery.embeddings"]),
        ("from app.discovery import search_client", ["app.discovery.search_client"]),
        ("from app.discovery.llm_client import LlmClient", ["app.discovery.llm_client"]),
        ("from . import embeddings", ["app.discovery.embeddings"]),
        ("from .search_client import SearchClient", ["app.discovery.search_client"]),
        ("from ..discovery.llm_client import LlmClient", ["app.discovery.llm_client"]),
        ("from app.discovery.paid import submit_in_context", []),
        ("from app.http_client import get_bytes", []),
        ("from . import fetcher", []),
    ],
)
def test_the_free_module_check_reads_every_spelling_of_an_import(line: str, imported: list[str]) -> None:
    assert paid_imports(line, "app.discovery", PLAN_PAID) == imported


# --- Every module that reaches the network is listed; no task past the guard ------
#
# The two inventories above read the modules the lists name. These read all of
# `app/discovery` -- the one of the queue all of `app` -- and pass on what is
# there today; their planted trees show that neither passes by construction.

# Beside a transport call, what makes a module one that reaches the network:
# importing a network client at all. An alias (`get_bytes as fetch`) hides a
# call from the transport check; it does not hide the import.
NETWORK_MODULES = ("app.http_client", "urllib.request", "http.client", "socket", "httpx", "requests")


def _unlisted(root: Path, paid_modules: tuple[str, ...], free_modules: tuple[str, ...]) -> list[str]:
    """The modules of `app/discovery` that reach the network and are on neither list."""

    listed = (*paid_modules, *free_modules)
    found = []
    for name, path in _module_files(root, "app.discovery"):
        source = path.read_bytes().decode("utf-8")
        reaches = _reaches_transport(ast.parse(source), ()) or paid_imports(
            source, _package_of(name, path), NETWORK_MODULES
        )
        if reaches and not any(name == module or name.startswith(f"{module}.") for module in listed):
            found.append(name)
    return sorted(found)


def test_every_module_of_app_discovery_that_reaches_the_network_is_listed() -> None:
    """A client written under another name -- a `planner.py` that asks the
    model itself -- is on neither list, so neither inventory above reads it:
    its transport needs no `require_billing`, and a free module may import it.
    A module of app/discovery that calls a transport or imports a network
    client is paid or free, and the lists say which (I-D3)."""

    assert _unlisted(REPO, paid.PAID_MODULES, paid.FREE_MODULES) == []


def test_a_module_off_both_lists_that_reaches_the_network_fails_the_inventory(tmp_path: Path) -> None:
    discovery = tmp_path / "app" / "discovery"
    (discovery / "search_client").mkdir(parents=True)
    (discovery / "feeds").mkdir()
    # Listed: a module of a paid package, and a free package calling through an alias.
    (discovery / "search_client" / "deferred.py").write_text(
        "from app.http_client import get_json\n\n\ndef fetch(operation):\n    return get_json(operation)\n",
        encoding="utf-8",
    )
    (discovery / "feeds" / "__init__.py").write_text(
        "from app.http_client import get_bytes as fetch\n\n\ndef poll(url):\n    return fetch(url)\n",
        encoding="utf-8",
    )
    # Off both lists: the model asked through an alias of a relative import, a
    # bare socket, an injected transport called by its name.
    (discovery / "planner.py").write_text(
        "from ..http_client import post_json as ask\n\n\ndef plan(brief):\n    return ask('https://x.test', brief)\n",
        encoding="utf-8",
    )
    (discovery / "stories.py").write_text("import socket\n", encoding="utf-8")
    (discovery / "ranking.py").write_text("def score(item, urlopen):\n    return urlopen(item)\n", encoding="utf-8")
    # Off both lists and no network at all.
    (discovery / "brief.py").write_text("def parse(text):\n    return text.strip()\n", encoding="utf-8")

    assert _unlisted(tmp_path, PLAN_PAID, PLAN_FREE) == [
        "app.discovery.planner", "app.discovery.ranking", "app.discovery.stories",
    ]


# How a task leaves the thread that queues it: an executor's `submit` or `map`
# (which queues through `submit`), a pool of its own, a thread. A pool task or a
# thread inherits none of the caller's context, and a task queued from under a
# service lock and waited for there runs its network under that lock or never
# runs at all -- whoever queues it: a service method under `generation_lock`
# handing a step of app/discovery to a pool is the same hole as a client doing
# it. `submit_in_context` asks the guard first and carries the context over, so
# in all of `app` queueing and pools belong to the module of the guard. A thread
# of app/discovery is nobody's; the scheduler's jobs and the adaptation keep
# theirs, which are v1's. The builtin `map` is a name, not an attribute, and
# passes.
GUARD_MODULE = "app.discovery.paid"
QUEUE_CALLS = frozenset({"submit", "map"})
POOLS = frozenset({"ThreadPoolExecutor", "ProcessPoolExecutor"})
THREADS = frozenset({"Thread", "Timer"})


def unguarded_tasks(source: str, *, guard: bool = False, threads: bool = True) -> list[str]:
    """Where a source queues a task, makes a pool or starts a thread past `submit_in_context`, as `line: call`.

    `guard` is the module of the guard itself, which queues and may pool;
    `threads` says whether a thread counts, as it does in app/discovery.
    """

    found: list[tuple[int, str]] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        name = _name(node.func)
        queues = isinstance(node.func, ast.Attribute) and name in QUEUE_CALLS
        if (threads and name in THREADS) or (not guard and (queues or name in POOLS)):
            found.append((node.lineno, ast.unparse(node.func)))
    return [f"{line}: {call}" for line, call in sorted(found)]


def _in_discovery(name: str) -> bool:
    return name == "app.discovery" or name.startswith("app.discovery.")


def _unguarded(root: Path) -> dict[str, list[str]]:
    return {
        name: problems
        for name, path in _module_files(root, "app")
        if (
            problems := unguarded_tasks(
                path.read_bytes().decode("utf-8"), guard=name == GUARD_MODULE, threads=_in_discovery(name)
            )
        )
    }


def test_no_task_leaves_its_thread_past_the_guard() -> None:
    """The guard at the queue is only a guard if nothing queues past it: a
    bare `submit` hands a pool thread no payer and no context, and asks no
    lock (`test_a_task_is_never_queued_from_under_either_lock`). Read over
    all of `app`: today the only queue is the guard's own, and the only
    threads -- the scheduler's jobs, the adaptation -- are v1's, outside
    app/discovery."""

    assert _unguarded(REPO) == {}


PLANTED_POOLS = '''
import threading
from concurrent import futures
from concurrent.futures import ThreadPoolExecutor
from threading import Thread

from app.discovery.paid import submit_in_context


def embed_all(texts, embed):
    with ThreadPoolExecutor(max_workers=4) as pool:
        queued = [submit_in_context(pool, embed, text) for text in texts]
        bare = pool.submit(embed, texts[0])
        mapped = list(pool.map(embed, texts))
    return queued, bare, mapped, list(map(str, texts))


def in_the_background(work):
    Thread(target=work).start()
    threading.Timer(1.0, work).start()
    return futures.ProcessPoolExecutor()
'''

PLANTED_GUARD = '''
import contextvars
import threading
from concurrent.futures import ThreadPoolExecutor


def submit_in_context(executor, fn, *args):
    return executor.submit(contextvars.copy_context().run, fn, *args)


def thread_pool(workers):
    return ThreadPoolExecutor(max_workers=workers)


def watchdog(work):
    return threading.Thread(target=work)
'''

# A service method that hands a step to a pool of its own and waits -- under
# whatever lock its caller holds -- and a v1 thread beside it.
PLANTED_SERVICE = '''
import threading
from concurrent.futures import ThreadPoolExecutor


class Service:
    def hand_over(self, step):
        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(step).result()

    def start(self, loop):
        threading.Thread(target=loop, daemon=True).start()
'''


def test_a_pool_or_a_thread_past_the_guard_fails_the_inventory(tmp_path: Path) -> None:
    """A planted tree: a module of app/discovery that pools, queues and
    starts threads every way there is, a package that starts one, the module
    of the guard, which may queue and pool but may not start a thread either,
    and a v1 module, whose pool counts and whose thread does not."""

    discovery = tmp_path / "app" / "discovery"
    (discovery / "feeds").mkdir(parents=True)
    (discovery / "embeddings.py").write_text(PLANTED_POOLS, encoding="utf-8")
    (discovery / "paid.py").write_text(PLANTED_GUARD, encoding="utf-8")
    (discovery / "feeds" / "__init__.py").write_text(
        "from threading import Thread\n\n\ndef poll(work):\n    Thread(target=work).start()\n", encoding="utf-8"
    )
    (tmp_path / "app" / "service.py").write_text(PLANTED_SERVICE, encoding="utf-8")

    assert _unguarded(tmp_path) == {
        "app.discovery.embeddings": [
            "11: ThreadPoolExecutor", "13: pool.submit", "14: pool.map",
            "19: Thread", "20: threading.Timer", "21: futures.ProcessPoolExecutor",
        ],
        "app.discovery.feeds": ["5: Thread"],
        "app.discovery.paid": ["16: threading.Thread"],
        "app.service": ["8: ThreadPoolExecutor", "9: pool.submit"],
    }
