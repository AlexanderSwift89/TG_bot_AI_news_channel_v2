"""«Каталог собирается…» only while a build is under way (step DS-2.8/2.10; G-S2 P-6).

Finding P-6 of the red team of gate G-S2 (role 2). `CatalogDesk.state` answered
`building` while the build was not finished OR any source of the topic was
`candidate`/`probing`. Neither is a build in itself:

- a source whose site did not answer stays `candidate` for its retries -- an
  hour, then six (`RETRY_AFTER`) -- before it is `unreachable`;
- a feed silent for 14 days, after three looks a day apart, sends its source
  back to `candidate` to look for a new feed -- days after the build;
- a build whose search waits -- for money, a limit, the topic, the registers,
  a key the service does not have -- waits for hours or for good.

For all that time the window showed the bar «Каталог собирается…» and read the
catalogue every half minute. Now `building` is a build about to start, its
search about to go or out, or a source it brought not checked even once;
`waiting` is a build whose search waits (the note says why, no bar); a retry, a
feed looked for anew and the owner's own addition are their rows' business --
the row says when the site is tried again.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

from app.discovery import catalog as cat
from app.discovery.fetcher import REASON_TIMEOUT, FetchError
from tests.discovery.test_catalog import BUILDER, NOW, RSS_TYPE, SLUG, _quiet, answer, rss, world  # noqa: F401
from tests.test_catalog_console_ui import OPEN, build, catalogue, source
from tests.test_catalog_console_ui import _run as run_window
from tests.test_catalog_console_ui import answer as window_answer

FOUND = "found.example.test"


def _found(world, host: str = FOUND):  # noqa: F811 - the fixture's name
    """A source a build brought from its search, never checked yet."""

    outcome = world.desk._add_found(
        world.owner, SLUG, f"https://{host}/", host, origin=cat.ORIGIN_SEARCH, why={"code": cat.ORIGIN_SEARCH}, now=NOW
    )
    assert outcome == "added"
    return world.by_host(host)


def _record(world, **changes) -> None:  # noqa: F811
    values = {
        "build": 1, "reason": cat.BUILD_INITIAL, "brief_version": 1, "requested_at": NOW.isoformat(), "requested_by": "test",
        "search": cat.SEARCH_DUE,
    }
    values.update(changes)
    assert world.desk._store_record(world.owner, SLUG, cat.BuildRecord(**values), actor="test", expected=None)


def _state(world) -> str:  # noqa: F811
    return world.desk.view(world.owner, SLUG).state


# --- the service ----------------------------------------------------------------------------------


def test_a_built_catalogue_with_a_site_waiting_for_its_retry_reads_as_built(world) -> None:  # noqa: F811
    _quiet(world)  # the first build is done
    world.add(BUILDER)
    world.fetcher.serve(f"https://{BUILDER}/", FetchError(REASON_TIMEOUT, gate="network"))
    assert world.step(world.by_host(BUILDER)) == "retry"
    waiting = world.by_host(BUILDER)
    assert (waiting.state, waiting.next_check_at) == (cat.STATE_CANDIDATE, (NOW + timedelta(hours=1)).isoformat())
    world.later(hours=1)
    world.step(world.by_host(BUILDER))
    assert world.by_host(BUILDER).next_check_at == (NOW + timedelta(hours=7)).isoformat()

    # The build is done, one site waits for a retry six hours from now.
    assert _state(world) == cat.CATALOG_READY


def test_a_source_a_build_brought_keeps_the_build_until_its_first_check_and_not_through_its_retries(world) -> None:  # noqa: F811
    _quiet(world)
    _found(world)
    assert _state(world) == cat.CATALOG_BUILDING

    world.fetcher.serve(f"https://{FOUND}/", FetchError(REASON_TIMEOUT, gate="network"))
    assert world.step(world.by_host(FOUND)) == "retry"

    # Checked once: its retry in an hour is its row's, the catalogue is built.
    assert _state(world) == cat.CATALOG_READY


def test_a_source_a_build_brought_settles_and_the_catalogue_is_built(world) -> None:  # noqa: F811
    _quiet(world)
    _found(world)

    for _ in range(12):
        row = world.by_host(FOUND)
        if row.state not in cat.PENDING_STATES:
            break
        assert _state(world) == cat.CATALOG_BUILDING
        world.step(row)

    assert world.by_host(FOUND).state == cat.STATE_NO_FEED
    assert _state(world) == cat.CATALOG_READY


def test_a_feed_looked_for_anew_does_not_turn_a_built_catalogue_back_into_a_build(world) -> None:  # noqa: F811
    _quiet(world)
    source = _found(world, BUILDER)
    feed = f"https://{BUILDER}/rss"
    with world.service.db.lock:
        world.service.db.conn.execute(
            "UPDATE owner_sources SET state = 'active', feed_url = ?, feed_kind = 'path', feed_status = 'ok', checked_at = ? "
            "WHERE id = ?",
            (feed, NOW.isoformat(), source.id),
        )
        world.service.db.conn.commit()
    assert _state(world) == cat.CATALOG_READY
    world.fetcher.serve(feed, answer(feed, rss(timedelta(days=15)), media=RSS_TYPE))

    outcomes = [world.step(world.by_host(BUILDER)) for _ in range(3)]
    assert outcomes == [cat.STATE_FAILING, cat.STATE_FAILING, "rediscover"]
    assert _state(world) == cat.CATALOG_READY
    # Its guesses go on, one fetch a step -- still no build.
    assert world.step(world.by_host(BUILDER)) == cat.STATE_PROBING
    assert _state(world) == cat.CATALOG_READY


def test_an_owners_addition_to_a_built_catalogue_is_its_rows_business(world) -> None:  # noqa: F811
    _quiet(world)

    world.add(BUILDER)

    view = world.desk.view(world.owner, SLUG)
    assert view.state == cat.CATALOG_READY
    assert [(row.host, row.state, row.checked_at) for row in view.sources] == [(BUILDER, cat.STATE_CANDIDATE, None)]


def test_a_build_whose_search_waits_is_waiting_and_one_about_to_search_is_a_build(world) -> None:  # noqa: F811
    _record(world, note="not_configured", retry_at=(NOW + timedelta(hours=1)).isoformat())
    assert _state(world) == cat.CATALOG_WAITING

    def rewrite(**changes) -> None:
        record = world.desk.build_record(world.owner, SLUG)
        assert world.desk._store_record(world.owner, SLUG, replace(record, **changes), actor="test", expected=1)

    rewrite(note=None, retry_at=None)
    assert _state(world) == cat.CATALOG_BUILDING
    rewrite(search=cat.SEARCH_SENT, searched_at=NOW.isoformat())
    assert _state(world) == cat.CATALOG_BUILDING
    rewrite(search=cat.SEARCH_DUE, note="build_limit")
    assert _state(world) == cat.CATALOG_WAITING
    # A waiting build with a source it brought on its first check is a build again.
    _found(world)
    assert _state(world) == cat.CATALOG_BUILDING


def test_a_topic_with_no_build_yet_is_about_to_be_built(world) -> None:  # noqa: F811
    assert world.desk.build_record(world.owner, SLUG) is None
    assert _state(world) == cat.CATALOG_BUILDING


# --- the window -----------------------------------------------------------------------------------


def test_a_waiting_build_shows_its_wait_without_the_bar_and_is_not_read_every_half_minute() -> None:
    data = catalogue(state=cat.CATALOG_WAITING, record=build(cat.SEARCH_DUE, note="not_configured", found=None))
    out = run_window(
        'answers["GET " + PATH] = @@ANSWER@@;\n' + OPEN
        + """
console.log(JSON.stringify({
  progress: !catalogProgress.classList.contains("hidden"), label: catalogProgressLabel.textContent,
  summary: texts(catalogSummary), timers: timers.length,
}));
""",
        ANSWER=window_answer(data),
    )
    assert out["progress"] is False and out["label"] == ""
    assert out["summary"][:2] == ["sourceCatalog.testMode", 'sourceCatalog.wait.not_configured {"limit":2}']
    assert out["timers"] == 0


def test_a_built_catalogue_with_a_new_source_is_read_again_until_its_first_check() -> None:
    fresh = replace(source(4, cat.STATE_CANDIDATE, host="own.example.test", origin=cat.ORIGIN_OWNER), checked_at=None)
    data = catalogue(sources=(fresh,))
    out = run_window(
        'answers["GET " + PATH] = @@ANSWER@@;\n' + OPEN
        + """
console.log(JSON.stringify({
  progress: !catalogProgress.classList.contains("hidden"), summary: texts(catalogSummary), timers: timers.map((timer) => timer.ms),
}));
""",
        ANSWER=window_answer(data),
    )
    assert out["progress"] is False
    assert out["summary"][1].startswith("sourceCatalog.ready")
    assert out["timers"] == [30000]


def test_a_retry_is_said_on_the_row_with_its_moment_the_catalogue_built() -> None:
    later = "2026-10-12T14:00:00"
    retrying = source(5, cat.STATE_CANDIDATE, host="slow.example.test", error="timeout", next_check_at=later)
    guessing = source(6, cat.STATE_PROBING, host="guess.example.test", error="http_503", next_check_at=later)
    out = run_window(
        'answers["GET " + PATH] = @@ANSWER@@;\n' + OPEN
        + """
console.log(JSON.stringify({ rows: rows(catalogSources).map(texts), summary: texts(catalogSummary), timers: timers.length }));
""",
        ANSWER=window_answer(catalogue(sources=(retrying, guessing))),
    )
    assert [row[3] for row in out["rows"]] == [f'sourceCatalog.feedRetry {{"date":"stamp({later})"}}'] * 2
    assert not any(line.startswith("sourceCatalog.stageChecking") for line in out["summary"])
    assert out["timers"] == 0
