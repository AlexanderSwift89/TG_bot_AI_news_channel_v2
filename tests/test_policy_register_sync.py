"""The registers in the database: applied, refused, fresh or stale, read back by the policy.

Step DS-1.3b of `docs/discovery/stage2/plan.md`: a synchronisation writes
`policy_names`, `policy_denylist` and a row of `policy_sync_runs` in one pass
under `db.lock`, refuses an empty or sharply shrunk list (`07` §7.2), keeps no
personal data beyond a name, and feeds I-D11: a mandatory register without a
success for 72 hours is stale. Every register here is synthetic.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

from app.db import Database
from app.discovery import registries as reg
from app.discovery.policy import CATALOGUE
from app.discovery.policy import registers as store
from app.discovery.policy.freshness import FRESH, STALE, RegisterFreshness, freshness, stale_registers
from app.discovery.policy.index import DOMAIN, ENTITY_PERSON, ENTITY_TITLE, PLATFORM, URL_PREFIX, load_index, name_key
from app.service import AINewsService
from app.time_utils import utc_now_naive

NOW = datetime(2026, 10, 12, 3, 0, 0)


def _entry(ref: str, name: str | None = None, *addresses: str, kind: str = "organisation", in_force: bool = True, mark: str | None = "extremist"):
    found = []
    for address in addresses:
        made = reg.to_address(address)
        assert made is not None, address
        found.append(made)
    return reg.RegisterEntry(
        entry_ref=ref,
        entity_kind=kind,
        names=(name, *reg.quoted(name)) if name else (),
        addresses=tuple(found),
        mark_kind=mark,
        in_force=in_force,
    )


def _snapshot(register: str, *entries: reg.RegisterEntry) -> reg.RegisterSnapshot:
    return reg.RegisterSnapshot(
        register=register,
        source_url=f"https://source.example/{register}",
        entries=tuple(entries),
        entries_read=len(entries),
        content_sha256="0" * 64,
    )


def _apply(db: Database, snapshot: reg.RegisterSnapshot, at: datetime = NOW) -> store.SyncResult:
    return store.apply_snapshot(db, snapshot, started_at=at, finished_at=at + timedelta(seconds=2))


def _rows(db: Database, table: str, register: str) -> list[dict]:
    with db.lock:
        return [dict(row) for row in db.conn.execute(f"SELECT * FROM {table} WHERE register = ? ORDER BY id", (register,)).fetchall()]


def _active(db: Database, table: str, register: str, column: str) -> set[str]:
    return {row[column] for row in _rows(db, table, register) if row["status"] == "active"}


@pytest.fixture()
def db() -> Database:
    database = Database(":memory:")
    database.init_schema()
    return database


ORGS = (
    _entry("1", "Объединение «Вымышленный союз»", "union.example.invalid"),
    _entry("2", "Движение «Пример-2»", "t.me/primer2_example"),
    _entry("3", "Организация «Третий пример»"),
    _entry("4", "Исключена", in_force=False),
)


def test_a_first_synchronisation_writes_every_form_and_address_in_force(db: Database) -> None:
    result = _apply(db, _snapshot("extremist_orgs", *ORGS))

    assert result.status == store.STATUS_OK
    assert result.entries_in_force == 3 and result.previous_in_force is None
    names = _rows(db, "policy_names", "extremist_orgs")
    assert {(row["entry_ref"], row["normalized"], row["form"]) for row in names} == {
        ("1", name_key("Объединение «Вымышленный союз»"), "register"),
        ("1", "вымышленный союз", "alias"),
        ("2", name_key("Движение «Пример-2»"), "register"),
        ("2", "пример 2", "alias"),
        ("3", name_key("Организация «Третий пример»"), "register"),
        ("3", "третий пример", "alias"),
    }
    assert all(row["status"] == "active" and row["added_by"] == "sync" and row["mark_kind"] == "extremist" for row in names)
    addresses = _rows(db, "policy_denylist", "extremist_orgs")
    assert {(row["address"], row["kind"], row["entry_ref"]) for row in addresses} == {
        ("union.example.invalid", DOMAIN, "1"),
        ("t.me/primer2_example", URL_PREFIX, "2"),
    }
    [run] = _rows(db, "policy_sync_runs", "extremist_orgs")
    assert run["status"] == "ok" and run["entries_read"] == 4 and run["entries_in_force"] == 3
    diff = json.loads(run["diff_json"])
    assert diff["names_added"] == 3 and diff["addresses_added"] == 2
    # Aggregates only: no name, no address in the run's record.
    assert "Вымышленный" not in run["diff_json"] and "union.example" not in run["diff_json"]


def test_what_a_register_feeds_decides_what_is_kept(db: Database) -> None:
    """The federal list feeds titles and addresses: its names are titles, a
    ban without a mark. The warning list feeds domains alone."""

    _apply(db, _snapshot("extremist_materials", _entry("7", "Книга «Вымышленная книга о примерах»", "bad.example.invalid/book", kind=ENTITY_TITLE)))
    _apply(db, _snapshot("cbr_warning", _entry("17", "ООО «Вымышленная пирамида»", "pyramid.example.invalid", mark=None)))

    titles = _rows(db, "policy_names", "extremist_materials")
    assert titles and all(row["entity_kind"] == ENTITY_TITLE and row["mark_kind"] is None for row in titles)
    assert _active(db, "policy_denylist", "extremist_materials", "address") == {"bad.example.invalid/book"}
    assert _rows(db, "policy_names", "cbr_warning") == []
    assert _active(db, "policy_denylist", "cbr_warning", "address") == {"pyramid.example.invalid"}


def test_the_same_list_again_is_unchanged_and_writes_nothing_but_its_run(db: Database) -> None:
    _apply(db, _snapshot("extremist_orgs", *ORGS))
    before = (_rows(db, "policy_names", "extremist_orgs"), _rows(db, "policy_denylist", "extremist_orgs"))

    result = _apply(db, _snapshot("extremist_orgs", *ORGS), NOW + timedelta(days=1))

    assert result.status == store.STATUS_UNCHANGED and result.notify is False
    assert (_rows(db, "policy_names", "extremist_orgs"), _rows(db, "policy_denylist", "extremist_orgs")) == before
    assert [run["status"] for run in _rows(db, "policy_sync_runs", "extremist_orgs")] == ["ok", "unchanged"]


def test_a_position_that_left_is_removed_with_its_moment_and_comes_back_active(db: Database) -> None:
    _apply(db, _snapshot("extremist_orgs", *ORGS))
    smaller = (ORGS[0], ORGS[1], _entry("5", "Объединение «Новое вымышленное»", "new.example.invalid"))
    result = _apply(db, _snapshot("extremist_orgs", *smaller), NOW + timedelta(days=1))

    assert result.status == store.STATUS_OK
    assert result.names_added == ("Объединение «Новое вымышленное»",)
    assert result.names_removed == ("Организация «Третий пример»",)
    gone = [row for row in _rows(db, "policy_names", "extremist_orgs") if row["entry_ref"] == "3"]
    assert gone and all(row["status"] == "removed" and row["removed_at"] for row in gone)
    assert "new.example.invalid" in _active(db, "policy_denylist", "extremist_orgs", "address")

    _apply(db, _snapshot("extremist_orgs", *ORGS, smaller[2]), NOW + timedelta(days=2))

    back = [row for row in _rows(db, "policy_names", "extremist_orgs") if row["entry_ref"] == "3"]
    assert back and all(row["status"] == "active" and row["removed_at"] is None for row in back)


def test_the_diff_is_by_name_so_a_renumbered_list_changes_nothing_a_reader_sees(db: Database) -> None:
    _apply(db, _snapshot("extremist_orgs", *ORGS))
    renumbered = tuple(
        reg.RegisterEntry(entry_ref=str(int(entry.entry_ref) + 100), names=entry.names, addresses=entry.addresses, mark_kind=entry.mark_kind, in_force=entry.in_force)
        for entry in ORGS
    )
    result = _apply(db, _snapshot("extremist_orgs", *renumbered), NOW + timedelta(days=1))

    assert result.counts["names_added"] == 0 and result.counts["names_removed"] == 0
    assert _active(db, "policy_names", "extremist_orgs", "entry_ref") == {"101", "102", "103"}


@pytest.mark.parametrize(
    ("entries", "refusal"),
    [
        ((), store.REFUSED_EMPTY),
        ((_entry("9", "Исключена", in_force=False),), store.REFUSED_EMPTY),
    ],
)
def test_an_empty_list_is_refused_and_the_previous_one_stays(db: Database, entries, refusal: str) -> None:
    _apply(db, _snapshot("extremist_orgs", *ORGS))
    before = _active(db, "policy_names", "extremist_orgs", "normalized")

    result = _apply(db, _snapshot("extremist_orgs", *entries), NOW + timedelta(days=1))

    assert (result.status, result.error) == (store.STATUS_REFUSED, refusal)
    assert result.notify is True
    assert _active(db, "policy_names", "extremist_orgs", "normalized") == before
    run = _rows(db, "policy_sync_runs", "extremist_orgs")[-1]
    assert (run["status"], run["error"]) == ("refused", refusal)


def test_a_list_that_lost_more_than_a_fifth_is_refused_and_a_fifth_is_not(db: Database) -> None:
    """A parser that lost its page, a truncated download, one page of three:
    most of a list gone at once. A register's own weekly changes are a
    position or two."""

    ten = tuple(_entry(str(n), f"Объединение «Вымышленное {n}»", f"site{n}.example.invalid") for n in range(1, 11))
    _apply(db, _snapshot("extremist_orgs", *ten))

    seven = _apply(db, _snapshot("extremist_orgs", *ten[:7]), NOW + timedelta(days=1))
    assert (seven.status, seven.error) == (store.STATUS_REFUSED, store.REFUSED_SHRUNK)
    assert len(_active(db, "policy_names", "extremist_orgs", "entry_ref")) == 10

    eight = _apply(db, _snapshot("extremist_orgs", *ten[:8]), NOW + timedelta(days=2))
    assert eight.status == store.STATUS_OK
    assert len(_active(db, "policy_names", "extremist_orgs", "entry_ref")) == 8


def test_a_list_whose_addresses_collapsed_is_refused(db: Database) -> None:
    ten = tuple(_entry(str(n), f"Объединение «Вымышленное {n}»", f"site{n}.example.invalid") for n in range(1, 11))
    _apply(db, _snapshot("foreign_agents", *ten))
    bare = tuple(_entry(entry.entry_ref, entry.names[0]) for entry in ten)

    result = _apply(db, _snapshot("foreign_agents", *bare), NOW + timedelta(days=1))

    assert (result.status, result.error) == (store.STATUS_REFUSED, store.REFUSED_ADDRESSES_SHRUNK)
    assert len(_active(db, "policy_denylist", "foreign_agents", "address")) == 10


def test_a_synchronisation_never_touches_the_administrators_rows(db: Database) -> None:
    with db.lock:
        db.conn.execute(
            "INSERT INTO policy_denylist(address, kind, register, status, added_at, added_by) VALUES('union.example.invalid', 'domain', 'manual', 'active', '2026-10-01', 'admin')"
        )
        db.conn.commit()
    _apply(db, _snapshot("extremist_orgs", *ORGS))
    _apply(db, _snapshot("extremist_orgs", ORGS[1], ORGS[2], _entry("5", "Объединение «Пятое»")), NOW + timedelta(days=1))

    assert _active(db, "policy_denylist", "manual", "address") == {"union.example.invalid"}


def test_no_personal_data_reaches_any_table(service: AINewsService) -> None:
    """07 §7.2: the TIN, the SNILS, the date of birth, the bank details and
    the address of a foreign agent are read by nobody and written nowhere."""

    from tests.test_policy_registries import (
        AGENT_ROWS,
        AGENTS_INFO,
        SECRET_ACCOUNT,
        SECRET_ADDRESS,
        SECRET_BIRTH,
        SECRET_SNILS,
        SECRET_TIN,
        _api,
    )

    source, (get, post, _) = _api(AGENT_ROWS, AGENTS_INFO)
    snapshot = reg.fetch_register(source, get=get, post=post)
    _apply(service.db, snapshot)

    with service.db.lock:
        tables = [row[0] for row in service.db.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()]
        dump = []
        for table in tables:
            for row in service.db.conn.execute(f"SELECT * FROM {table}").fetchall():
                dump.extend(str(value) for value in tuple(row) if value is not None)
    text = "\n".join(dump)
    assert "Вымышленный Пётр Петрович" in text
    for secret in (SECRET_TIN, SECRET_SNILS, SECRET_BIRTH, SECRET_ACCOUNT, SECRET_ADDRESS, "7700000000"):
        assert secret not in text, secret


# --- I-D11 ------------------------------------------------------------------------------------


def test_a_register_is_fresh_for_72_hours_after_a_success_and_stale_after() -> None:
    synced = NOW.isoformat()
    assert freshness(synced, NOW + timedelta(hours=72)) == FRESH
    assert freshness(synced, NOW + timedelta(hours=72, seconds=1)) == STALE
    assert freshness(None, NOW) == STALE
    assert freshness("not a moment", NOW) == STALE
    assert stale_registers({"extremist_orgs": synced}, NOW, ("extremist_orgs", "cbr_warning")) == ("cbr_warning",)


def test_freshness_is_read_from_the_runs_and_kept_by_each_success(db: Database) -> None:
    _apply(db, _snapshot("extremist_orgs", *ORGS), NOW - timedelta(hours=80))
    _apply(db, _snapshot("undesirable", *ORGS), NOW - timedelta(hours=1))
    store.record_failure(db, "cbr_warning", started_at=NOW, finished_at=NOW, code="http_error", source_url=None)

    tracked = RegisterFreshness(db, clock=lambda: NOW)

    assert tracked.snapshot() == {
        "extremist_orgs": STALE,
        "extremist_materials": STALE,
        "undesirable": FRESH,
        "foreign_agents": STALE,
        "cbr_warning": STALE,
    }
    tracked.record("extremist_orgs", NOW.isoformat())
    tracked.record("extremist_orgs", (NOW - timedelta(days=9)).isoformat())
    assert "extremist_orgs" not in tracked.stale()
    assert tracked.report(sync_enabled=False) == {"sync": "off", "freshness": tracked.snapshot()}
    assert tracked.fresh() is False


def test_readiness_shows_the_registers_as_codes(service: AINewsService) -> None:
    """I-D12: `/readyz` is public; it says whether the synchronisation is on
    and `ok` or `stale` per mandatory register, and nothing of a list."""

    from fastapi.testclient import TestClient

    from app.moderation_api import build_app

    hour_ago = utc_now_naive() - timedelta(hours=1)
    _apply(service.db, _snapshot("extremist_orgs", *ORGS), hour_ago)
    service.register_freshness.record("extremist_orgs", hour_ago.isoformat())

    response = TestClient(build_app(settings=service.settings, service=service)).get("/readyz")

    registers = response.json()["registers"]
    assert registers["sync"] == "off"
    assert list(registers["freshness"]) == list(CATALOGUE.mandatory_registers)
    assert registers["freshness"]["extremist_orgs"] == FRESH
    assert set(registers["freshness"].values()) == {FRESH, STALE}
    for fragment in ("Вымышленный", "union.example", "source.example"):
        assert fragment not in response.text
    discovery = response.json()["discovery"]
    assert set(discovery) == {"search", "extraction", "runs"}
    assert set(discovery["search"]) >= {"breakers", "hour", "canary", "open_s"}
    assert discovery["extraction"]["abandoned_running"] == 0
    assert isinstance(discovery["extraction"]["abandoned_total"], int)


# --- the index the gates read -----------------------------------------------------------------


def test_the_index_excludes_a_domain_its_subdomains_a_prefix_and_the_platforms(db: Database) -> None:
    _apply(db, _snapshot("extremist_orgs", *ORGS))
    _apply(db, _snapshot("extremist_materials", _entry("7", "Книга «Вымышленная книга о примерах»", "bad.example.invalid/book", kind=ENTITY_TITLE)))

    index = load_index(db)

    assert index.excluded("https://union.example.invalid/news/1") == "extremist_orgs"
    assert index.excluded("https://www.news.union.example.invalid/") == "extremist_orgs"
    assert index.excluded("https://t.me/primer2_example/15") == "extremist_orgs"
    assert index.excluded("https://t.me/primer2_example_other") == PLATFORM
    assert index.excluded("https://bad.example.invalid/book?page=2") == "extremist_materials"
    assert index.excluded("https://bad.example.invalid/bookshelf") is None
    assert index.excluded("https://m.vk.com/somebody") == PLATFORM
    assert index.excluded("https://news.example.org/story") is None
    assert index.excluded("not an address") is None
    assert {name.normalized for name in index.titles} == {name_key("Книга «Вымышленная книга о примерах»"), "вымышленная книга о примерах"}
    assert all(name.entity_kind != ENTITY_TITLE for name in index.names)
    assert {name.register for name in index.names} == {"extremist_orgs"}


def test_a_removed_row_leaves_the_index(db: Database) -> None:
    _apply(db, _snapshot("extremist_orgs", *ORGS))
    _apply(db, _snapshot("extremist_orgs", ORGS[1], ORGS[2], _entry("5", "Объединение «Пятое»")), NOW + timedelta(days=1))

    assert load_index(db).excluded("https://union.example.invalid/") is None


# --- the administrator's letter ---------------------------------------------------------------


def test_the_letter_names_organisations_and_addresses_and_counts_people_and_titles(db: Database) -> None:
    person = _entry("p1", "Вымышленный Пётр Петрович", "petrov-example.invalid", kind=ENTITY_PERSON, mark="foreign_agent")
    media = _entry("m1", "Вымышленное СМИ «Пример»", "primer-media.invalid", kind="resource", mark="foreign_agent")
    result = _apply(db, _snapshot("foreign_agents", person, media))

    message = store.letter(result, to="admin@example.test")

    assert message.to == "admin@example.test"
    assert message.subject == store.LETTER_SUBJECT_CHANGED
    assert "Вымышленное СМИ «Пример»" in message.body
    assert "primer-media.invalid" in message.body and "petrov-example.invalid" in message.body
    assert "Вымышленный Пётр Петрович" not in message.body
    assert "Физические лица: +1 / −0" in message.body


def test_the_letter_about_undesirable_organisations_asks_for_their_domains(db: Database) -> None:
    result = _apply(db, _snapshot("undesirable", _entry("u1", "Вымышленный фонд «Пример»", mark="undesirable")))
    assert "сопоставьте новые позиции с их сайтами вручную" in store.letter(result, to="a@example.test").body


def test_a_long_list_is_cut_in_the_letter(db: Database) -> None:
    many = tuple(_entry(str(n), f"Объединение «Вымышленное {n:02d}»") for n in range(1, store.LETTER_LIST_LIMIT + 6))
    body = store.letter(_apply(db, _snapshot("extremist_orgs", *many)), to="a@example.test").body
    assert body.count("\n- Объединение") == store.LETTER_LIST_LIMIT
    assert "и ещё" in body


def test_the_letter_of_a_refusal_says_the_previous_list_stays(db: Database) -> None:
    _apply(db, _snapshot("extremist_orgs", *ORGS))
    result = _apply(db, _snapshot("extremist_orgs"), NOW + timedelta(days=1))

    message = store.letter(result, to="a@example.test")

    assert message.subject == store.LETTER_SUBJECT_REFUSED
    assert "НЕ применён" in message.body and "Действует прежний список" in message.body
    assert "через 1 ч" in message.body


def test_a_second_refusal_in_a_row_sends_no_letter(db: Database) -> None:
    _apply(db, _snapshot("extremist_orgs", *ORGS))
    first = _apply(db, _snapshot("extremist_orgs"), NOW + timedelta(days=1))
    second = _apply(db, _snapshot("extremist_orgs"), NOW + timedelta(days=1, hours=1))

    assert (first.notify, second.notify) == (True, False)
    assert second.failures_before == 1
