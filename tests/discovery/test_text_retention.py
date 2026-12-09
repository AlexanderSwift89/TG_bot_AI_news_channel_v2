"""The term of a kept text (decision R-D7, step DS-2.4): whatever the switches of v2 say.

A full text lives until the decision on the last draft that refers to it
plus 72 hours, and seven days after its fetch at most. The retention is a duty
of the `discovery` job that does not depend on any switch of v2 (plan §2.4,
ADR-D01 item 3): a search file left by an earlier day of v2 loses its texts by
their term with `DISCOVERY_ENABLED=false`, the administrator's switch off and
every owner in `off` -- and what is dropped stays neither in the tables nor in
the bytes of the file. A material of gate Q8 and a text its publisher
refused go at once, the same way.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta
from pathlib import Path

from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.discovery import modes
from app.discovery.store import TEXT_MAX_DAYS, DiscoveryStore, TextRef
from app.service import AINewsService

NOW = datetime(2026, 10, 20, 3, 0, 0)


def _text() -> str:
    """A text of its own: random enough that its compressed bytes are found nowhere else."""

    return " ".join(secrets.token_hex(8) for _ in range(250))


def _blob(store: DiscoveryStore, ref: TextRef) -> bytes:
    with store.lock:
        row = store.conn.execute(
            "SELECT body FROM texts WHERE url_sha256 = ? AND fetched_on = ?", (ref.url_sha256, ref.fetched_on)
        ).fetchone()
    return bytes(row["body"])


def _keys(store: DiscoveryStore) -> set[str]:
    with store.lock:
        return {row[0] for row in store.conn.execute("SELECT url_sha256 FROM texts")}


def _file_bytes(path: Path) -> bytes:
    return b"".join(file.read_bytes() for file in (path, Path(f"{path}-wal")) if file.exists())


def _gone(blob: bytes, data: bytes) -> bool:
    middle = len(blob) // 2
    return blob[middle - 32 : middle + 32] not in data


def test_the_job_drops_texts_past_their_term_with_every_switch_of_v2_off(settings: Settings, tmp_path: Path) -> None:
    path = tmp_path / "discovery.sqlite3"
    store = DiscoveryStore.open(str(path), create=True)
    assert store is not None
    old = store.put_text("a" * 64, _text(), fetched_at=NOW - timedelta(days=8))
    decided = store.put_text("b" * 64, _text(), fetched_at=NOW - timedelta(days=4))
    store.hold_texts([decided], decided_at=NOW - timedelta(hours=73))
    held = store.put_text("c" * 64, _text(), fetched_at=NOW - timedelta(days=2))
    store.hold_texts([held], decided_at=NOW - timedelta(days=1))
    fresh = store.put_text("d" * 64, _text(), fetched_at=NOW - timedelta(days=1))
    capped = store.put_text("e" * 64, _text(), fetched_at=NOW - timedelta(days=TEXT_MAX_DAYS, minutes=1))
    store.hold_texts([capped], decided_at=NOW - timedelta(hours=1))
    blobs = {ref.url_sha256: _blob(store, ref) for ref in (old, decided, held, fresh, capped)}
    store.close()

    service = AINewsService(
        settings.model_copy(update={"discovery_sqlite_path": str(path)}), Database(settings.sqlite_path), ContentGenerator(settings)
    )
    # Every switch of v2 is off: the setting, the administrator's switch, the
    # owners' modes, the registers' synchronisation, `live`.
    assert not service.settings.discovery_enabled and not service.settings.discovery_live_enabled
    assert not service.settings.policy_sync_enabled
    assert not modes.switch_is_on(service) and modes.mode_for(service, None) == modes.MODE_OFF
    assert service.discovery_store is not None
    job = service.discovery_job
    job.clock = lambda: NOW

    report = job.run_turn()

    assert report["retention"]["store.texts"] == 3
    assert _keys(service.discovery_store) == {held.url_sha256, fresh.url_sha256}
    data = _file_bytes(path)
    assert all(_gone(blobs[ref.url_sha256], data) for ref in (old, decided, capped))
    assert not any(_gone(blobs[ref.url_sha256], data) for ref in (held, fresh))
    assert service.discovery_store.read_text(held.url_sha256, held.fetched_on, text_sha256=held.text_sha256)


def test_a_decision_never_shortens_a_texts_term_and_seven_days_end_it(tmp_path: Path) -> None:
    store = DiscoveryStore.open(str(tmp_path / "discovery.sqlite3"), create=True)
    assert store is not None
    ref = store.put_text("f" * 64, _text(), fetched_at=NOW - timedelta(days=3))

    assert store.hold_texts([ref], decided_at=NOW) == 1
    # An earlier decision on another draft that refers to it moves nothing.
    assert store.hold_texts([(ref.url_sha256, ref.fetched_on)], decided_at=NOW - timedelta(days=2)) == 0
    assert store.purge(NOW + timedelta(hours=71))["texts"] == 0
    assert store.purge(NOW + timedelta(hours=73))["texts"] == 1

    late = store.put_text("g" * 64, _text(), fetched_at=NOW)
    store.hold_texts([late], decided_at=NOW + timedelta(days=6, hours=23))
    # The decision would keep it for ten days; seven from the fetch end it.
    assert store.purge(NOW + timedelta(days=TEXT_MAX_DAYS, minutes=1))["texts"] == 1
    store.close()


def test_the_same_text_again_keeps_its_first_fetch(tmp_path: Path) -> None:
    """Fetched again the same day, the same text does not restart its seven days."""

    store = DiscoveryStore.open(str(tmp_path / "discovery.sqlite3"), create=True)
    assert store is not None
    text = _text()
    first = store.put_text("h" * 64, text, fetched_at=NOW - timedelta(hours=2))
    again = store.put_text("h" * 64, text, fetched_at=NOW)

    assert again == first
    with store.lock:
        fetched_at = store.conn.execute("SELECT fetched_at FROM texts").fetchone()[0]
    assert fetched_at == (NOW - timedelta(hours=2)).isoformat()
    store.close()


def test_a_material_of_q8_and_a_refused_text_leave_nothing_in_the_file(tmp_path: Path) -> None:
    """`07` §5.3 and R-D7: at once, not at the next pass of the retention --
    the rows, the free pages and the log."""

    path = tmp_path / "discovery.sqlite3"
    store = DiscoveryStore.open(str(path), create=True)
    assert store is not None
    material = store.put_text("q" * 64, _text(), fetched_at=NOW)
    refused = store.put_text("r" * 64, _text(), fetched_at=NOW - timedelta(days=1))
    store.put_text("r" * 64, _text(), fetched_at=NOW)
    kept = store.put_text("s" * 64, _text(), fetched_at=NOW)
    blobs = {ref.url_sha256: _blob(store, ref) for ref in (material, refused, kept)}
    store.log_fetch(kind="page", url_sha256="q" * 64, url="https://material.example/page", outcome="fetched")

    assert store.drop_material("q" * 64) == {"texts": 1, "candidates": 0, "fetch_log": 1}
    assert store.drop_texts("r" * 64) == 2

    data = _file_bytes(path)
    assert _gone(blobs[material.url_sha256], data) and _gone(blobs[refused.url_sha256], data)
    assert not _gone(blobs[kept.url_sha256], data)
    assert b"material.example" not in data
    with store.lock:
        assert [tuple(row) for row in store.conn.execute("SELECT url_sha256, url FROM fetch_log")] == [("q" * 64, None)]
    store.close()


def test_another_owners_later_text_of_the_same_address_takes_nothing_away(tmp_path: Path) -> None:
    """G-S2, finding I-6: `texts` is shared by the hash of an address and the day, and another text of the
    address that day took the row -- one owner's fetch three hours later (a view counter, an «обновлено» line)
    left another owner's candidate without its text. A text is a row of its own now, each read as referred to."""

    store = DiscoveryStore.open(str(tmp_path / "discovery.sqlite3"), create=True)
    assert store is not None
    article = " ".join(f"Предложение {number} статьи о рынке жилья." for number in range(60))
    digest = "u" * 64

    # Owner A's run at 06:00: the text kept, the candidate refers to it.
    first = store.put_text(digest, article + " Просмотров: 120.", fetched_at=NOW.replace(hour=6))
    # Owner B's run at 09:00 meets the same address; the page counts its views.
    second = store.put_text(digest, article + " Просмотров: 485.", fetched_at=NOW.replace(hour=9))

    assert second.text_sha256 != first.text_sha256 and (second.url_sha256, second.fetched_on) == (first.url_sha256, first.fetched_on)
    assert store.read_text(first.url_sha256, first.fetched_on, text_sha256=first.text_sha256) == article + " Просмотров: 120."
    assert store.read_text(second.url_sha256, second.fetched_on, text_sha256=second.text_sha256) == article + " Просмотров: 485."
    # Without a hash, the latest of the day.
    assert store.read_text(digest, first.fetched_on) == article + " Просмотров: 485."
    # The same text again is the same row, its first fetch kept.
    assert store.put_text(digest, article + " Просмотров: 120.", fetched_at=NOW.replace(hour=11)) == first
    with store.lock:
        assert store.conn.execute("SELECT COUNT(*) FROM texts").fetchone()[0] == 2

    # A draft's decision holds the text its reference names, and the other goes by its own term.
    assert store.hold_texts([first], decided_at=NOW.replace(hour=12)) == 1
    with store.lock:
        held = {row[0]: row[1] for row in store.conn.execute("SELECT text_sha256, keep_until FROM texts")}
    assert held == {first.text_sha256: (NOW.replace(hour=12) + timedelta(hours=72)).isoformat(), second.text_sha256: None}
    # An address and a day without a hash hold every text of them.
    assert store.hold_texts([(digest, first.fetched_on)], decided_at=NOW.replace(hour=13)) == 2
    # A publisher's refusal or gate Q8 takes every text of the address.
    assert store.drop_texts(digest) == 2
    store.close()
