"""The editorial desk groups material by calendar day and pages one day at a time."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.config import Settings
from app.moderation_api import build_app
from app.service import DESK_DATE_SQL, AINewsService, desk_date_sql
from app.time_utils import local_date_from_utc, utc_now_naive
from tests import _frontend as fe

ROOT = Path(__file__).resolve().parents[1]
INDEX_HTML = ROOT / "app" / "static" / "index.html"


def _index_html() -> str:
    return INDEX_HTML.read_text(encoding="utf-8")


def _i18n_block(html: str, language: str) -> str:
    start = html.index(f"{language}: {{", html.index("const I18N"))
    end = html.index("\n      },", start)
    return html[start:end]


def _client(settings: Settings, service: AINewsService) -> TestClient:
    return TestClient(build_app(settings=settings, service=service))


def _auth(settings: Settings) -> dict[str, str]:
    return {"X-Moderator-Token": settings.moderator_token}


def _local(service: AINewsService, *args: int) -> datetime:
    """A moment on the simulated timeline, in the service timezone."""
    return datetime(*args, tzinfo=ZoneInfo(service.settings.timezone))


def _seed_days(service: AINewsService, *days: tuple[int, int, int]) -> dict[str, str]:
    """One draft per given local day; returns {date: draft_id}."""
    created: dict[str, str] = {}
    for year, month, day in days:
        moment = _local(service, year, month, day, 10, 0)
        draft_id = service.generate_daily_draft_now(now=moment)["draft_id"]
        created[f"{year:04d}-{month:02d}-{day:02d}"] = draft_id
    return created


# --------------------------------------------------------------------------- local date


def test_a_late_evening_draft_belongs_to_the_local_day_not_the_utc_one() -> None:
    # 22:30 UTC on the 1st is 01:30 of the 2nd in Moscow.
    assert local_date_from_utc("2026-08-01T22:30:00", "Europe/Moscow") == "2026-08-02"
    assert local_date_from_utc("2026-08-01T22:30:00", "UTC") == "2026-08-01"


def test_local_date_falls_through_on_values_a_coalesce_must_skip() -> None:
    assert local_date_from_utc(None, "Europe/Moscow") is None
    assert local_date_from_utc("", "Europe/Moscow") is None
    assert local_date_from_utc("not-a-timestamp", "Europe/Moscow") is None


def test_the_service_registers_local_date_on_its_connection(service: AINewsService) -> None:
    row = service.db.conn.execute(
        "SELECT local_date(?) AS day", ("2026-08-01T22:30:00",)
    ).fetchone()
    assert row["day"] == "2026-08-02"


# --------------------------------------------------------------------------- date index


def test_the_date_index_lists_every_day_that_carries_material(
    settings: Settings, service: AINewsService
) -> None:
    _seed_days(service, (2026, 8, 26), (2026, 8, 27), (2026, 8, 28))
    client = _client(settings, service)

    payload = client.get("/api/moderation/dates", headers=_auth(settings)).json()

    assert payload["timezone"] == settings.timezone
    assert [item["date"] for item in payload["items"]] == [
        "2026-08-28",
        "2026-08-27",
        "2026-08-26",
    ]
    assert all(item["total"] == 1 for item in payload["items"])
    assert all(item["awaiting_moderation"] == 1 for item in payload["items"])


def test_the_date_index_counts_the_states_of_a_day(
    settings: Settings, service: AINewsService
) -> None:
    # A second run of the same day leaves the first version behind as `superseded`.
    _seed_days(service, (2026, 8, 27))
    _seed_days(service, (2026, 8, 27))
    # A third state without a counter of its own, on the same day.
    service.db.conn.execute(
        """
        INSERT INTO post_drafts(draft_id, state, body_ru, body_en, image_url,
                                source_links_json, created_at, moderation_deadline_at,
                                regenerate_attempts, metadata_json, scheduled_post_date)
        VALUES('expired-1', 'expired_sla', 'text', NULL, NULL, '[]', ?, ?, 0, '{}', '2026-08-27')
        """,
        (datetime(2026, 8, 27, 7, 0).isoformat(), datetime(2026, 8, 27, 7, 30).isoformat()),
    )
    service.db.conn.commit()
    client = _client(settings, service)

    day = client.get("/api/moderation/dates", headers=_auth(settings)).json()["items"][0]

    assert day["date"] == "2026-08-27"
    assert day["total"] == 3
    assert day["awaiting_moderation"] == 1
    # `superseded` and `expired_sla` have no column of their own: both land in `other`.
    assert day["other"] == 2


def test_the_date_index_reports_the_service_today_not_the_browsers(
    settings: Settings, service: AINewsService
) -> None:
    client = _client(settings, service)

    payload = client.get("/api/moderation/dates", headers=_auth(settings)).json()

    assert payload["today"] == local_date_from_utc(
        utc_now_naive().isoformat(), settings.timezone
    )


def test_the_date_index_requires_a_moderator(
    settings: Settings, service: AINewsService
) -> None:
    assert _client(settings, service).get("/api/moderation/dates").status_code == 401


# --------------------------------------------------------------------------- one day at a time


def test_a_dated_request_returns_only_that_day(
    settings: Settings, service: AINewsService
) -> None:
    created = _seed_days(service, (2026, 8, 26), (2026, 8, 27))
    client = _client(settings, service)

    payload = client.get(
        "/api/moderation/pending?date=2026-08-27", headers=_auth(settings)
    ).json()

    assert payload["date"] == "2026-08-27"
    assert payload["timezone"] == settings.timezone
    assert [item["draft_id"] for item in payload["items"]] == [created["2026-08-27"]]


def test_a_day_without_material_answers_with_an_empty_group(
    settings: Settings, service: AINewsService
) -> None:
    _seed_days(service, (2026, 8, 27))
    client = _client(settings, service)

    response = client.get("/api/moderation/pending?date=2026-01-05", headers=_auth(settings))

    assert response.status_code == 200
    assert response.json()["items"] == []
    dates = client.get("/api/moderation/dates", headers=_auth(settings)).json()
    assert "2026-01-05" not in [item["date"] for item in dates["items"]]


def test_an_unparsable_date_is_rejected(settings: Settings, service: AINewsService) -> None:
    client = _client(settings, service)

    response = client.get("/api/moderation/pending?date=2026-13-40", headers=_auth(settings))

    assert response.status_code == 422
    assert response.json()["detail"] == "date must be in YYYY-MM-DD format"


def test_a_request_without_a_date_keeps_the_original_whole_list_contract(
    settings: Settings, service: AINewsService
) -> None:
    _seed_days(service, (2026, 8, 26), (2026, 8, 27), (2026, 8, 28))
    client = _client(settings, service)

    payload = client.get("/api/moderation/pending", headers=_auth(settings)).json()

    assert payload["date"] is None
    assert len(payload["items"]) == 3


def test_a_legacy_draft_without_a_planned_day_falls_back_to_its_local_creation_day(
    settings: Settings, service: AINewsService
) -> None:
    # Rows written before `scheduled_post_date` existed carry NULL there.
    service.db.conn.execute(
        """
        INSERT INTO post_drafts(draft_id, state, body_ru, body_en, image_url,
                                source_links_json, created_at, moderation_deadline_at,
                                regenerate_attempts, metadata_json, scheduled_post_date)
        VALUES('legacy-1', 'awaiting_moderation', 'text', NULL, NULL, '[]', ?, ?, 0, '{}', NULL)
        """,
        (
            datetime(2026, 8, 20, 22, 30).isoformat(),
            datetime(2026, 8, 21, 4, 0).isoformat(),
        ),
    )
    service.db.conn.commit()
    client = _client(settings, service)

    payload = client.get(
        "/api/moderation/pending?date=2026-08-21", headers=_auth(settings)
    ).json()

    assert [item["draft_id"] for item in payload["items"]] == ["legacy-1"]


def test_a_published_post_stays_in_the_day_it_is_filed_under(
    settings: Settings, service: AINewsService
) -> None:
    """A manual publish moment moves *when* a post goes out, not *which day it counts for*.

    This is the rule `manual-publish-schedule-v1` fixed for the weekly archive; the desk
    groups by the same day, so a Friday post released on Monday stays under Friday.
    """
    created = _seed_days(service, (2026, 8, 28))
    draft_id = created["2026-08-28"]
    service.moderate(
        draft_id=draft_id, request_id="approve-1", action="approve", actor="moderator"
    )
    service.publish_if_approved(draft_id=draft_id, post_date="2026-08-28")
    # The publication row records a much later moment of release.
    service.db.conn.execute(
        "UPDATE published_posts SET created_at = ? WHERE draft_id = ?",
        (datetime(2026, 8, 31, 6, 0).isoformat(), draft_id),
    )
    service.db.conn.commit()
    client = _client(settings, service)

    friday = client.get(
        "/api/moderation/pending?date=2026-08-28", headers=_auth(settings)
    ).json()
    monday = client.get(
        "/api/moderation/pending?date=2026-08-31", headers=_auth(settings)
    ).json()

    assert [item["draft_id"] for item in friday["items"]] == [draft_id]
    assert monday["items"] == []


def test_the_publication_archive_takes_the_same_date_filter(
    settings: Settings, service: AINewsService
) -> None:
    created = _seed_days(service, (2026, 8, 27), (2026, 8, 28))
    for date_value, draft_id in created.items():
        service.moderate(
            draft_id=draft_id,
            request_id=f"approve-{date_value}",
            action="approve",
            actor="moderator",
        )
        service.publish_if_approved(draft_id=draft_id, post_date=date_value)
    client = _client(settings, service)

    payload = client.get(
        "/api/moderation/publications?date=2026-08-28", headers=_auth(settings)
    ).json()

    assert [item["draft_id"] for item in payload["items"]] == [created["2026-08-28"]]
    assert len(
        client.get("/api/moderation/publications", headers=_auth(settings)).json()["items"]
    ) == 2


def test_the_group_expression_names_the_aliases_the_desk_queries_use() -> None:
    # Every query embedding the expression joins `post_drafts d` to `published_posts p`.
    assert "p.post_date" in DESK_DATE_SQL
    assert "d.scheduled_post_date" in DESK_DATE_SQL
    assert "local_date(d.created_at)" in DESK_DATE_SQL


def test_the_group_expression_takes_the_aliases_it_needs() -> None:
    """The alias contract is a signature, not a comment.

    A caller joining `published_posts pub` used to get `no such column: p.post_date`
    at runtime, because the aliases were baked into a constant and only stated in
    a comment above it.
    """

    assert desk_date_sql("pub", "dr") == (
        "COALESCE(pub.post_date, dr.scheduled_post_date, local_date(dr.created_at))"
    )
    assert desk_date_sql() == DESK_DATE_SQL


def test_the_group_expression_prefers_the_publication_date(service: AINewsService) -> None:
    """COALESCE order is the actual rule: publication, then schedule, then creation.

    Asserted through SQLite so that the precedence is exercised rather than the
    text of the expression matched.
    """

    conn = service.db.conn
    conn.execute("CREATE TEMP TABLE d_rows (scheduled_post_date TEXT, created_at TEXT)")
    conn.execute("CREATE TEMP TABLE p_rows (post_date TEXT)")

    def resolve(post_date, scheduled, created):
        conn.execute("DELETE FROM d_rows")
        conn.execute("DELETE FROM p_rows")
        conn.execute("INSERT INTO d_rows VALUES (?, ?)", (scheduled, created))
        conn.execute("INSERT INTO p_rows VALUES (?)", (post_date,))
        sql = f"SELECT {desk_date_sql('p', 'd')} AS v FROM d_rows d, p_rows p"
        return conn.execute(sql).fetchone()["v"]

    created_at = "2026-08-26T21:00:00"
    assert resolve("2026-08-24", "2026-08-25", created_at) == "2026-08-24"
    assert resolve(None, "2026-08-25", created_at) == "2026-08-25"
    assert resolve(None, None, created_at) == "2026-08-27"  # local_date shifts to MSK


# --------------------------------------------------------------------------- console


def test_the_console_ships_a_date_navigator_above_the_queue() -> None:
    html = _index_html()

    for marker in (
        'id="deskDateInput"',
        'id="deskDateList"',
        'id="deskDatePrevBtn"',
        'id="deskDateNextBtn"',
        'id="deskDateTodayBtn"',
        'type="date"',
    ):
        assert marker in html, f"{marker} is missing from the desk sidebar"
    # The navigator sits above the queue it drives.
    assert html.index('id="deskDateInput"') < html.index('id="queueList"')


def test_the_queue_loads_exactly_one_day() -> None:
    html = _index_html()
    start = html.index("async function loadPendingDrafts()")
    body = html[start : html.index("async function loadPipeline()", start)]

    assert "?date=${encodeURIComponent(deskSelectedDate)}" in body
    assert "/api/moderation/pending${query}" in body


def test_the_date_index_is_refreshed_alongside_the_queue() -> None:
    html = _index_html()

    assert 'apiFetch("/api/moderation/dates")' in html
    # Sign-in, sign-out, bootstrap, a decision, a generation and a publish.
    assert html.count("loadDeskDates();") >= 6
    # Switching the language must relabel the days without refetching.
    rerender = html[html.index("function rerenderForLanguage()") :][:900]
    assert "renderDeskDateNav();" in rerender


def test_the_queue_carries_a_day_header_and_a_per_day_empty_state() -> None:
    html = _index_html()

    assert "queue-group-header" in html
    assert 'function deskGroupHeader()' in html
    assert 't("desk.dayEmpty", { date: formatDeskDay(deskSelectedDate) })' in html
    # The desk-wide empty state stays for the case where no day carries anything.
    assert 't("desk.queueEmpty")' in html


def test_the_day_label_is_read_at_noon_utc_so_no_reader_shifts_it_a_day() -> None:
    html = _index_html()
    start = html.index("function formatDeskDay(")
    body = html[start : html.index("function formatWeekRange(", start)]

    assert "T12:00:00Z" in body
    assert 'timeZone: "UTC"' in body
    assert "dateLocale()" in body


def test_both_editions_ship_the_date_navigation_dictionary() -> None:
    html = _index_html()
    keys = (
        "desk.dateToday",
        "desk.datePrev",
        "desk.dateNext",
        "desk.datePick",
        "desk.dateListAria",
        "desk.dateLoading",
        "desk.dateNone",
        "desk.dayCount",
        "desk.dayEmpty",
    )

    for language in ("ru", "en"):
        block = _i18n_block(html, language)
        for key in keys:
            assert f'"{key}"' in block, f"{key} missing from the {language} dictionary"


def test_the_weekly_digest_list_styling_is_left_alone() -> None:
    html = fe.styles()

    # The digest tab renders its own list with `.queue-item`; the date navigation
    # must not restyle it, so every new rule carries its own class.
    for selector in (
        ".queue-datebar",
        ".queue-date-item",
        ".queue-date-count",
        ".queue-group-header",
    ):
        assert selector in html, f"{selector} has no styling"


def test_picking_a_day_commits_on_the_press_not_on_the_click() -> None:
    html = _index_html()

    # A row clipped by an edge of the date list scrolls itself into view when the
    # press focuses it, leaving the pointer over a different row; the browser then
    # fires no click at all and the day silently refuses to open. Committing on
    # `pointerdown` happens before that scroll and cannot be stolen.
    assert 'deskDateList.addEventListener("pointerdown"' in html


def test_picking_a_day_still_works_without_a_pointer_press() -> None:
    html = _index_html()

    # Keyboard Enter, assistive technology and scripted clicks arrive as a click
    # with no press in front of them, so the click path has to stay wired.
    assert 'deskDateList.addEventListener("click"' in html
    assert "function pickDeskDate(chip, fromPointer)" in html


def test_one_press_does_not_load_the_day_twice() -> None:
    html = _index_html()
    start = html.index("function pickDeskDate(chip, fromPointer)")
    body = html[start : html.index("deskDatePrevBtn.addEventListener", start)]

    # A mouse press delivers pointerdown *and* click; the second one must be dropped.
    assert "deskDatePressedDate" in body
    assert "deskDatePressedAt" in body
    assert "!fromPointer" in body


def test_the_date_rows_are_wired_through_the_list_not_one_by_one() -> None:
    html = _index_html()
    start = html.index("function renderDeskDateNav()")
    body = html[start : html.index("async function selectDeskDate", start)]

    # The rows are thrown away and rebuilt on every render, so the handler lives on
    # the container that survives them.
    assert "item.addEventListener" not in body


def test_repicking_the_open_day_reloads_it_instead_of_doing_nothing() -> None:
    html = _index_html()
    start = html.index("async function selectDeskDate")
    body = html[start : html.index("async function loadDeskDates", start)]

    # A silent no-op reads as a broken control, and it strands the moderator when the
    # previous load of that same day failed.
    assert "next === deskSelectedDate) return" not in body
    assert "const sameDay = next === deskSelectedDate;" in body
    assert "loadPendingDrafts()" in body


def test_switching_day_refreshes_the_counters_with_the_queue() -> None:
    html = _index_html()
    start = html.index("async function selectDeskDate")
    body = html[start : html.index("async function loadDeskDates", start)]

    # Reloading only the queue left the sidebar quoting a count from whenever the
    # index was last fetched, so a change made anywhere else showed up in the list of
    # posts while the chip still claimed the old number.
    assert "loadDeskDates()" in body
    assert "loadPendingDrafts()" in body


def test_a_day_that_could_not_be_read_is_not_drawn_as_an_empty_one() -> None:
    html = _index_html()
    loader = html[html.index("async function loadPendingDrafts") : html.index("async function loadPipeline")]
    queue = html[html.index("function renderQueue()") : html.index("async function loadPendingDrafts")]

    # An empty day and an unreadable one report different counts against the same
    # chip, so they must not share a message.
    assert "deskDayError = error.message" in loader
    assert 'deskDayError = "";' in loader
    assert "desk.dayLoadFailed" in queue


def test_the_day_header_quotes_no_count_when_the_day_failed_to_load() -> None:
    html = _index_html()
    body = html[html.index("function deskGroupHeader()") : html.index("function renderQueue()")]

    assert "pendingDrafts.length && !deskDayError" in body


def test_both_editions_carry_the_failed_day_message() -> None:
    html = _index_html()

    for language in ("ru", "en"):
        assert '"desk.dayLoadFailed"' in _i18n_block(html, language)


def test_the_date_list_scrolls_by_whole_rows() -> None:
    html = fe.styles()
    list_rule = html[html.index(".queue-date-list {") : html.index("}", html.index(".queue-date-list {"))]
    item_rule = html[html.index(".queue-date-item {") : html.index("}", html.index(".queue-date-item {"))]

    # Snapping keeps the list from resting with a day clipped to a few pixels, which
    # is the state that made the press unreliable in the first place.
    assert "scroll-snap-type: y mandatory" in list_rule
    assert "scroll-snap-align: start" in item_rule


def test_the_timezone_label_is_set_from_script_not_from_a_static_attribute() -> None:
    html = _index_html()

    # `applyStaticTranslations()` calls t() without variables, so a `{timezone}`
    # placeholder in a data-i18n-aria attribute would reach the reader verbatim.
    assert 'data-i18n-aria="desk.datePick"' not in html
    assert 't("desk.datePick", { timezone: deskTimezone })' in html
