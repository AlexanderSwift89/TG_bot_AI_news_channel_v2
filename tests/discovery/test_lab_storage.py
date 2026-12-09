"""The raw record store: layout, sequence numbers, idempotence, path safety, no secrets on disk."""

from __future__ import annotations

import base64
import gzip
import json
from pathlib import Path

import pytest

from scripts.discovery_lab.errors import ContractError, LabConfigError, SecretLeakError
from scripts.discovery_lab.storage import (
    RAW_SCHEMA,
    LabStore,
    encode_body,
    redact_secrets,
    response_bytes,
    sanitize_headers,
    sanitize_url,
)

SECRET = "sk-lab-0123456789abcdef"


def record(body: bytes = b"<rss/>", **overrides: object) -> dict[str, object]:
    item: dict[str, object] = {
        "day": "2026-10-05",
        "topic_id": "t1",
        "channel": "fixture",
        "request": {"method": "GET", "url": "https://feeds.example/rss", "params": {}, "headers": {}, "body": None},
        "response": {"status": 200, "headers": {}, "content_type": "application/xml", **encode_body(body)},
        "error": None,
        "started_at": "2026-10-05T03:00:00Z",
        "finished_at": "2026-10-05T03:00:01Z",
        "elapsed_ms": 1000,
        "cost": {"rub": 0.0, "category": "other"},
        "meta": {},
    }
    item.update(overrides)
    return item


def files(root: Path) -> list[str]:
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())


def test_records_land_by_day_topic_channel_with_a_sequence_and_an_index(lab_root: Path) -> None:
    store = LabStore(lab_root)
    first = store.write_record(record(b"one"))
    second = store.write_record(record(b"two"))

    assert (first.path, first.seq, first.written) == ("t1/fixture/001.json.gz", 1, True)
    assert (second.path, second.seq) == ("t1/fixture/002.json.gz", 2)
    stored = json.loads(gzip.decompress((lab_root / "2026-10-05" / first.path).read_bytes()))
    assert stored["schema"] == RAW_SCHEMA and stored["seq"] == 1
    assert response_bytes(stored) == b"one"
    index = store.index_rows("2026-10-05")
    assert [row["path"] for row in index] == [first.path, second.path]
    assert index[0]["record_sha256"] == first.record_sha256
    assert index[0]["body_sha256"] == first.body_sha256 != second.body_sha256
    assert [path for path, _ in store.iter_records("2026-10-05", "t1")] == [first.path, second.path]
    assert store.recorded_days() == ["2026-10-05"] and store.recorded_topics("2026-10-05") == ["t1"]


def test_an_identical_record_is_kept_once(lab_root: Path) -> None:
    store = LabStore(lab_root)
    first = store.write_record(record())
    again = store.write_record(record())
    assert again.written is False and again.path == first.path
    assert files(lab_root / "2026-10-05" / "t1") == ["fixture/001.json.gz"]
    assert len(store.index_rows("2026-10-05")) == 1


def test_the_same_record_has_the_same_digest_in_any_store(tmp_path: Path) -> None:
    one = LabStore(tmp_path / "one").write_record(record())
    two = LabStore(tmp_path / "two").write_record(record())
    assert one.record_sha256 == two.record_sha256
    assert gzip.decompress((tmp_path / "one" / "2026-10-05" / one.path).read_bytes()) == gzip.decompress(
        (tmp_path / "two" / "2026-10-05" / two.path).read_bytes()
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"topic_id": "../escape"},
        {"topic_id": "Upper"},
        {"channel": "telegram"},
        {"day": "2026-13-40"},
        {"day": "../2026-10-05"},
    ],
)
def test_unsafe_names_are_refused_before_anything_is_written(lab_root: Path, overrides: dict[str, object]) -> None:
    with pytest.raises(ContractError):
        LabStore(lab_root).write_record(record(**overrides))
    assert not lab_root.exists() or files(lab_root) == []


def test_a_record_holding_a_secret_value_is_not_written(lab_root: Path) -> None:
    store = LabStore(lab_root)
    leaking_url = record(request={"method": "GET", "url": f"https://api.example/v1?q=x&sig={SECRET}", "headers": {}})
    with pytest.raises(SecretLeakError) as error:
        store.write_record(leaking_url, secrets=[SECRET])
    assert SECRET not in str(error.value)

    echoed = record(response={"status": 200, "body_encoding": "base64", "body": base64.b64encode(f"token={SECRET}".encode()).decode()})
    with pytest.raises(SecretLeakError):
        store.write_record(echoed, secrets=[SECRET])
    assert not lab_root.exists() or files(lab_root) == []


def test_credentials_are_redacted_from_headers_urls_and_messages() -> None:
    headers = sanitize_headers({"Authorization": f"Api-Key {SECRET}", "Accept": "application/json", "x-api-key": SECRET})
    assert headers == {"Authorization": "***", "Accept": "application/json", "x-api-key": "***"}
    url = sanitize_url(f"https://gnews.io/api/v4/search?q=a+OR+b&apikey={SECRET}")
    assert SECRET not in url and "apikey=***" in url
    assert redact_secrets(f"HTTP 401 for key {SECRET}", [SECRET]) == "HTTP 401 for key ***"


def test_records_are_read_from_files_even_when_the_index_is_lost(lab_root: Path) -> None:
    store = LabStore(lab_root)
    ref = store.write_record(record())
    (lab_root / "2026-10-05" / "index.jsonl").unlink()
    assert [path for path, _ in store.iter_records("2026-10-05", "t1")] == [ref.path]


def test_bodies_that_are_not_utf8_round_trip_as_base64() -> None:
    raw = b"\xff\xfe<rss>\x00</rss>"
    encoded = encode_body(raw)
    assert encoded["body_encoding"] == "base64"
    assert response_bytes({"response": encoded}) == raw


def test_run_ids_are_plain_names(lab_root: Path) -> None:
    store = LabStore(lab_root)
    assert store.run_dir("20261005T030000Z-v1").name == "20261005T030000Z-v1"
    with pytest.raises(LabConfigError, match="run id"):
        store.run_dir("../outside")
