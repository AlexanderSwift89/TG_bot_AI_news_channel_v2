"""A paid call on the `discovery` thread ends at its deadline, and a turn starts no paid step past its budget (G-S2 F-1).

`CHAT_COMPLETION_TIMEOUT_SECONDS` (40 s) was the socket's timeout of one read, not of the call. DeepSeek
answers a request it cannot serve yet with empty lines and keeps the connection up to ten minutes
(`docs/discovery/11-cost-and-ops.md` O4.4 and appendix A), and every line started the 40 seconds again.
The planner asks twice, on the one thread that also cuts every owner's run (`app/discovery/job.py`). Now
the chat client's transport is `DirectTransport(whole_call=True)`: the timeout is the deadline of the
whole call. A turn starts no batch past its budget -- not even the first --, and U-1 is asked once more
right before the requests: a plan that took long leaves what would go now unread at the cutoff.

Red team G-S2, role 9, finding F-1 (the tests were `tests/test_rt_f_job_deadline.py`): the first over a
loopback server that sends what DeepSeek documents, the others on the test clock of
`tests/discovery/test_runs.py`, with a transport that keeps the contract of the real one -- a call ends
at its timeout. No network past loopback.
"""

from __future__ import annotations

import http.server
import json
import threading
import time
from datetime import datetime, timedelta

import pytest

from app.config import Settings
from app.discovery import llm_client
from app.discovery import runs as rn
from app.discovery.llm_client import DiscoveryChat, owner_user_id
from app.discovery.paid import discovery_billing
from app.discovery.planner import QueryPlanner
from tests._topic_policy import chat_bytes, discovery_service
from tests.discovery import test_runs as rt
from tests.discovery.test_planner import GOOD, GOOD_QUERIES, answering, plan_answer

# What the test's transport waits between two empty lines, and how many it sends.
GAP_SECONDS = 0.1
LINES = 30
TIMEOUT_SECONDS = 0.5


class _KeepAlive(http.server.BaseHTTPRequestHandler):
    """DeepSeek under load: the status and the headers at once, then an empty line now and then, then the answer."""

    protocol_version = "HTTP/1.0"  # the body ends when the connection does, as a stream of lines would
    body = chat_bytes(plan_answer(*GOOD_QUERIES))

    def do_POST(self) -> None:  # noqa: N802 - the name http.server calls
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        try:
            for _ in range(LINES):
                self.wfile.write(b"\n")
                self.wfile.flush()
                time.sleep(GAP_SECONDS)
            self.wfile.write(self.body)
            self.wfile.flush()
        except OSError:
            pass  # the client hung up at its deadline

    def log_message(self, *args: object) -> None:  # quiet
        return


def test_a_model_call_held_open_by_empty_lines_ends_within_its_timeout(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _KeepAlive)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/v1/chat/completions"
        service = discovery_service(settings, deepseek_base_url=url)
        monkeypatch.setattr(llm_client, "CHAT_COMPLETION_TIMEOUT_SECONDS", TIMEOUT_SECONDS)
        chat = DiscoveryChat(service.settings, record_usage=service._store_usage)
        started = time.monotonic()
        with discovery_billing(service, service.admin_account_id, budget=False):
            answer = chat.ask_deepseek(kind="query_plan", system="system", user="user", max_tokens=100, owner=None)
        elapsed = time.monotonic() - started
    finally:
        server.shutdown()
        server.server_close()
    # Without the deadline the call lasted LINES * GAP_SECONDS = 3 s, six times its timeout, and returned
    # the answer: nothing but the server's patience ended it (ten minutes at DeepSeek).
    assert elapsed < 4 * TIMEOUT_SECONDS, f"a call with a timeout of {TIMEOUT_SECONDS} s took {elapsed:.1f} s (answered: {answer.ok})"
    assert answer.error == llm_client.ERROR_TRANSPORT


class _BusyFor:
    """DeepSeek for the runs of `tests/discovery/test_runs.py`, busy for one owner -- each of its calls held open
    9.5 minutes -- and quick for everybody else. A call ends as the real transport ends it: at its timeout,
    the deadline of the whole call (`DirectTransport(whole_call=True)`)."""

    HELD = 570.0

    def __init__(self) -> None:
        self.clock: rt.Clock | None = None
        self.slow_user: str | None = None
        self.slow_calls = 0
        self.timeouts: list[float] = []

    def __call__(self, url: str, data: bytes, *, headers: dict[str, str], timeout: float, max_bytes: int) -> bytes:
        body = json.loads(data.decode("utf-8"))
        if body.get("user_id") == self.slow_user:
            assert self.clock is not None
            self.slow_calls += 1
            self.timeouts.append(timeout)
            self.clock.advance(min(self.HELD, timeout))
            if self.HELD > timeout:
                raise TimeoutError("the deadline of the call has passed")
        return chat_bytes(plan_answer(*GOOD_QUERIES))


def test_one_owners_slow_plan_does_not_move_another_owners_cutoff_past_its_draft(settings: Settings) -> None:
    """Owner A (09:00) plans its `site:` batch at 03:00 MSK; owner B (06:11) is cut at 03:01 and drafts at 03:11.
    A's call is held open by a busy DeepSeek: it ends at its deadline, and the job's next turn cuts B in time."""

    deepseek = _BusyFor()
    world = rt._world(settings, deepseek_api_key="test-deepseek-key-0000", planner_transport=deepseek)
    deepseek.clock = world.clock
    deepseek.slow_user = owner_user_id(world.owner)
    # The transport of the service's planner -- the one a run asks -- keeps that contract.
    assert QueryPlanner(world.service).chat().post_bytes == llm_client.TRANSPORT.post_bytes and llm_client.TRANSPORT.whole_call
    early = rt._owner(world.service, "editor.early", publish_time="06:11")
    world.turn()  # 00:05 MSK: both runs claimed
    run_b = world.run(early)
    g_b = run_b.generate_at
    assert (run_b.cutoff_at, g_b) == (datetime(2026, 10, 13, 0, 1), datetime(2026, 10, 13, 0, 11))
    world.at(datetime(2026, 10, 12, 21, 11))  # B's `site:` batch, a quick plan
    world.turn()
    world.at(datetime(2026, 10, 12, 23, 11))  # B's search at its S
    world.turn()

    world.at(rt.SITE_AT)  # 03:00 MSK: A's `site:` batch, its plan asked of a busy DeepSeek
    world.turn()
    assert deepseek.timeouts == [llm_client.CHAT_COMPLETION_TIMEOUT_SECONDS]
    assert world.clock() <= rt.SITE_AT + timedelta(seconds=2 * llm_client.CHAT_COMPLETION_TIMEOUT_SECONDS)
    world.clock.advance(30)  # `PeriodicJob`: the job's next turn
    world.at(max(world.clock(), run_b.cutoff_at))
    world.turn()  # the cutoffs first

    cut = world.run(early)
    assert cut.state in ("ready", "partial")
    with world.service.db.lock:
        finished = world.service.db.conn.execute(
            "SELECT finished_at FROM discovery_runs WHERE run_id = ?", (cut.run_id,)
        ).fetchone()[0]
    assert datetime.fromisoformat(finished) <= g_b, f"B was cut at {finished}, after its draft window at {g_b.isoformat()}"


def test_a_turn_already_spent_starts_no_batch(settings: Settings) -> None:
    world = rt._world(settings)
    world.turn()  # claimed
    world.at(rt.SITE_AT)

    report = world.runs.submissions(world.clock.monotonic())  # the turn's budget is spent already

    assert world.api.sent("async") == [] and world.run().batch("site") == "due"
    assert report == {}
    world.runs.submissions(world.clock.monotonic() + 60)
    assert world.run().batch("site") == "sent"


def test_a_plan_that_took_long_leaves_no_request_unread_at_the_cutoff(settings: Settings) -> None:
    """U-1 asked once more right before the requests: the plan ended 25 minutes before the cutoff."""

    slow = answering(GOOD)
    world = rt._world(settings, deepseek_api_key="test-deepseek-key-0000", planner_transport=slow)

    def plan_for_twenty_minutes(url: str, data: bytes, **options) -> bytes:
        world.clock.advance(20 * 60)
        return slow(url, data, **options)

    world.planner._transport = plan_for_twenty_minutes
    world.at(rt.SITE_AT)
    world.turn()
    world.planner._cache.clear()  # the plan of the day's search is asked of the model again
    sent = len(world.api.sent("async"))
    world.at(rt.S + timedelta(minutes=5))  # 45 minutes to the cutoff when its plan begins
    world.turn()

    run = world.run()
    assert len(world.api.sent("async")) == sent, "a request that would be read after the cutoff left"
    assert (run.batch("search"), run.counters["batch_codes"]["search"]) == ("none", rn.CODE_EARLY_WINDOW)
