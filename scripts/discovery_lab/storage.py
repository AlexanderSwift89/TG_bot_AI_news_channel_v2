"""Raw records on disk: `<root>/<day>/<topic_id>/<channel>/<NNN>.json.gz`.

One file per exchange (a channel request and its response, or one model
call), gzip-compressed JSON without secrets, plus a line in the day's
`index.jsonl`. The data root is git-ignored (`data/`): responses carry article
text, which stays out of git (brief §4, rule 6).

Three properties the replay relies on:
* a record is written whole or not at all, under a name nobody else holds
  (exclusive create), and the index line follows the file;
* an identical record is not written twice (same content without `seq`), so a
  repeated dry run or a re-run of a day that changed nothing adds no files;
* nothing is written while it still contains the value of a lab secret.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from scripts.discovery_lab import LAB_VERSION, ensure_repo_app
from scripts.discovery_lab.contract import (
    DAY_PATTERN,
    EXCHANGE_DIR,
    LAB_CHANNELS,
    MODEL_DIR,
    TOPIC_ID_PATTERN,
    append_jsonl,
    parse_day,
    read_jsonl,
)
from scripts.discovery_lab.errors import ContractError, LabConfigError, SecretLeakError

RAW_SCHEMA = "discovery-lab/raw-record/v1"
RECORD_SUFFIX = ".json.gz"
REDACTED = "***"
# Request headers that carry credentials in the APIs of the stack (`Api-Key` and
# `Authorization: Bearer|Basic` for Yandex, DeepSeek, GigaChat) and in general.
SENSITIVE_HEADERS = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "api-key",
        "x-api-key",
        "x-client-secret",
        "cookie",
        "set-cookie",
    }
)
RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")
_SEQ_NAME = re.compile(r"^(\d{3,})\.json\.gz$")


def sanitize_headers(headers: Mapping[str, object] | None) -> dict[str, str]:
    cleaned: dict[str, str] = {}
    for name, value in (headers or {}).items():
        cleaned[str(name)] = REDACTED if str(name).lower() in SENSITIVE_HEADERS else str(value)
    return cleaned


def sanitize_url(url: str) -> str:
    """The product's `redact_url`: `apikey`, `key`, `token`... in the query become `***`."""
    ensure_repo_app()
    from app.http_client import redact_url

    return redact_url(url) if url else url


def redact_secrets(text: str | None, secrets: Sequence[str]) -> str | None:
    """`text` with every secret value replaced by `***` (error messages, notes)."""
    if not text:
        return text
    for secret in sorted(secrets, key=len, reverse=True):
        if secret:
            text = text.replace(secret, REDACTED)
    return text


def encode_body(body: bytes) -> dict[str, str]:
    """A response body for JSON: text when it is UTF-8, base64 otherwise."""
    try:
        return {"body_encoding": "utf-8", "body": body.decode("utf-8")}
    except UnicodeDecodeError:
        return {"body_encoding": "base64", "body": base64.b64encode(body).decode("ascii")}


def response_bytes(record: Mapping[str, Any]) -> bytes:
    """The bytes a channel received, or the text a model answered."""
    response = record.get("response") or {}
    if "text" in response:
        return str(response.get("text") or "").encode("utf-8")
    body = response.get("body")
    if body is None:
        return b""
    if response.get("body_encoding") == "base64":
        return base64.b64decode(body)
    return str(body).encode("utf-8")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _record_digest(record: Mapping[str, Any]) -> str:
    """Content identity of a record: everything except the sequence number."""
    content = {key: value for key, value in record.items() if key != "seq"}
    return _sha256(json.dumps(content, ensure_ascii=False, sort_keys=True).encode("utf-8"))


def scan_for_secrets(record: Mapping[str, Any], secrets: Sequence[str]) -> bool:
    """Whether any secret value occurs in the record, including a base64 body."""
    if not secrets:
        return False
    text = json.dumps(record, ensure_ascii=False)
    body = response_bytes(record)
    for secret in secrets:
        if secret and (secret in text or secret.encode("utf-8") in body):
            return True
    return False


@dataclass(frozen=True)
class RecordRef:
    day: str
    path: str  # posix, relative to the day directory: `<topic_id>/<channel>/<NNN>.json.gz`
    seq: int
    record_sha256: str
    body_sha256: str
    written: bool  # false: an identical record was already stored


class LabStore:
    """The data root of the lab."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    # --- paths --------------------------------------------------------------

    def day_dir(self, day: str) -> Path:
        parse_day(day)
        return self.root / day

    def channel_dir(self, day: str, topic_id: str, channel: str) -> Path:
        if not isinstance(topic_id, str) or not TOPIC_ID_PATTERN.match(topic_id):
            raise ContractError("record", [f"topic_id {topic_id!r} is not [a-z0-9_]{{2,40}}"])
        if channel not in LAB_CHANNELS and channel not in (MODEL_DIR, EXCHANGE_DIR):
            raise ContractError("record", [f"channel {channel!r} is not a lab channel"])
        return self.day_dir(day) / topic_id / channel

    def run_dir(self, run_id: str) -> Path:
        if not RUN_ID_PATTERN.match(run_id or ""):
            raise LabConfigError(f"run id {run_id!r}: letters, digits, '_', '.', '-' only")
        return self.root / "runs" / run_id

    # --- writing ------------------------------------------------------------

    def write_record(self, record: dict[str, Any], *, secrets: Sequence[str] = ()) -> RecordRef:
        """Store one exchange; returns where it lives. `record` gets its `seq`."""
        day, topic_id, channel = record.get("day"), record.get("topic_id"), record.get("channel")
        directory = self.channel_dir(str(day), str(topic_id), str(channel))
        record = dict(record)
        record.setdefault("schema", RAW_SCHEMA)
        record.setdefault("lab_version", LAB_VERSION)
        record.pop("seq", None)
        if scan_for_secrets(record, secrets):
            raise SecretLeakError(
                f"{day}/{topic_id}/{channel}: the record contains the value of a lab secret and was not written; "
                "the channel must put credentials in headers (redacted) and never in the URL path or body"
            )
        digest = _record_digest(record)
        body_digest = _sha256(response_bytes(record))
        existing = self._find_in_index(str(day), str(topic_id), str(channel), digest)
        if existing is not None:
            return RecordRef(str(day), existing["path"], int(existing["seq"]), digest, body_digest, written=False)
        directory.mkdir(parents=True, exist_ok=True)
        while True:
            seq = self._next_seq(directory)
            record["seq"] = seq
            data = gzip.compress(
                json.dumps(record, ensure_ascii=False, indent=1).encode("utf-8"), compresslevel=6, mtime=0
            )
            path = directory / f"{seq:03d}{RECORD_SUFFIX}"
            try:
                with path.open("xb") as handle:
                    handle.write(data)
            except FileExistsError:
                continue  # another writer took the number; take the next one
            break
        rel = path.relative_to(self.day_dir(str(day))).as_posix()
        response = record.get("response") or {}
        append_jsonl(
            self.day_dir(str(day)) / "index.jsonl",
            {
                "path": rel,
                "topic_id": topic_id,
                "channel": channel,
                "seq": seq,
                "record_sha256": digest,
                "body_sha256": body_digest,
                "status": response.get("status"),
                "error": record.get("error"),
                "started_at": record.get("started_at"),
                "bytes": len(data),
            },
        )
        return RecordRef(str(day), rel, seq, digest, body_digest, written=True)

    def append_error(self, day: str, entry: Mapping[str, Any]) -> None:
        append_jsonl(self.day_dir(day) / "errors.jsonl", dict(entry))

    @staticmethod
    def _next_seq(directory: Path) -> int:
        numbers = [int(match.group(1)) for path in directory.iterdir() if (match := _SEQ_NAME.match(path.name))]
        return max(numbers, default=0) + 1

    def _find_in_index(self, day: str, topic_id: str, channel: str, digest: str) -> dict[str, Any] | None:
        for row in self.index_rows(day):
            if (
                row.get("record_sha256") == digest
                and row.get("topic_id") == topic_id
                and row.get("channel") == channel
                and (self.day_dir(day) / str(row.get("path"))).is_file()
            ):
                return row
        return None

    # --- reading ------------------------------------------------------------

    def index_rows(self, day: str) -> list[dict[str, Any]]:
        path = self.day_dir(day) / "index.jsonl"
        return read_jsonl(path) if path.is_file() else []

    def read_record(self, day: str, rel_path: str) -> dict[str, Any]:
        path = self.day_dir(day) / rel_path
        try:
            record = json.loads(gzip.decompress(path.read_bytes()).decode("utf-8"))
        except (OSError, EOFError, json.JSONDecodeError) as exc:
            raise ContractError(str(path), [f"unreadable raw record: {exc}"]) from exc
        if not isinstance(record, dict) or record.get("schema") != RAW_SCHEMA:
            raise ContractError(str(path), [f"not a {RAW_SCHEMA} record"])
        return record

    def iter_records(
        self,
        day: str,
        topic_id: str,
        *,
        channels: Iterable[str] | None = None,
    ) -> list[tuple[str, dict[str, Any]]]:
        """`(path, record)` of a topic-day, by channel then sequence number.

        Reads the files rather than the index: a record whose index line was lost
        to a crash is still a record.
        """
        wanted = set(channels) if channels is not None else None
        topic_dir = self.day_dir(day) / topic_id
        if not topic_dir.is_dir():
            return []
        found: list[tuple[str, int, str]] = []
        for channel_dir in sorted(path for path in topic_dir.iterdir() if path.is_dir()):
            if wanted is not None and channel_dir.name not in wanted:
                continue
            for path in channel_dir.iterdir():
                match = _SEQ_NAME.match(path.name)
                if match:
                    found.append((channel_dir.name, int(match.group(1)), path.relative_to(self.day_dir(day)).as_posix()))
        found.sort()
        return [(rel, self.read_record(day, rel)) for _, _, rel in found]

    def recorded_days(self) -> list[str]:
        if not self.root.is_dir():
            return []
        return sorted(path.name for path in self.root.iterdir() if path.is_dir() and DAY_PATTERN.match(path.name))

    def recorded_topics(self, day: str) -> list[str]:
        directory = self.day_dir(day)
        if not directory.is_dir():
            return []
        return sorted(path.name for path in directory.iterdir() if path.is_dir() and TOPIC_ID_PATTERN.match(path.name))
