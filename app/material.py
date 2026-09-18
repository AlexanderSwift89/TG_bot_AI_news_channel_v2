"""What the desk, the digest and the surfaces all read from a material.

A material is a daily draft (`post_drafts`) or a Sunday digest
(`weekly_summaries`). Its `metadata_json` is a text column holding a flat
dict of strings -- provider names, the prompt audit, the editorial review
protocol, moderator guidance -- and until now the codec for that column was
written three times: in `service.py`, in `surface_service.py` and inside
`build_app()`. They had already drifted (one set of review keys was a superset
of the other). This module is the one copy; every reader imports it.

Deliberately not a "publishable entity" abstraction over the two lifecycles:
their state machines differ structurally and a configuration layer would smear
the differences rather than hide them. Only the *reading* is shared here.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

ENTITY_POST = "post"
ENTITY_DIGEST = "digest"
ENTITY_KINDS = (ENTITY_POST, ENTITY_DIGEST)

# The verdict of the last review: what a manual edit of the *text* invalidates.
EDITORIAL_REVIEW_VERDICT_KEYS = (
    "editorial_review_json",
    "editorial_review_verdict",
    "editorial_review_rounds",
    "editorial_review_ready",
    "editorial_review_error",
)
# Everything the review left on a material, including the manual-cycle
# bookkeeping; what a manual save of a *surface version* clears.
EDITORIAL_REVIEW_METADATA_KEYS = EDITORIAL_REVIEW_VERDICT_KEYS + (
    "editorial_review_manual_cycles",
    "editorial_review_request_id",
)


@dataclass(frozen=True)
class MaterialRef:
    kind: str
    key: str

    @property
    def table(self) -> str:
        return table_for(self.kind)


def table_for(kind: str) -> str:
    if kind == ENTITY_DIGEST:
        return "weekly_summaries"
    if kind == ENTITY_POST:
        return "post_drafts"
    raise ValueError(f"unknown material kind: {kind}")


def load_material(conn: Any, kind: str, key: str) -> Any:
    """The material row, or None. One SQL for every reader of a material."""

    if kind == ENTITY_DIGEST:
        return conn.execute("SELECT * FROM weekly_summaries WHERE week_key = ?", (key,)).fetchone()
    if kind == ENTITY_POST:
        return conn.execute("SELECT * FROM post_drafts WHERE draft_id = ?", (key,)).fetchone()
    raise ValueError(f"unknown material kind: {kind}")


def parse_metadata(value: str | None) -> dict[str, str]:
    """`metadata_json` as a dict of strings; anything unreadable is empty.

    Values are coerced to `str` because the column has always been written that
    way and readers index it by name without checking types.
    """

    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {str(key): str(item) for key, item in parsed.items()}


def row_metadata(row: Any) -> dict[str, str]:
    """`parse_metadata` of a row's `metadata_json`, with `None` rows allowed."""

    if row is None:
        return {}
    try:
        return parse_metadata(row["metadata_json"])
    except (KeyError, IndexError):
        return {}


def merge_prompt_logs(metadata: dict[str, str], new_logs: list[object]) -> None:
    """Append `new_logs` to the prompt audit already stored in `metadata`.

    The stored value is JSON in a text column, so it can be missing, malformed or
    the wrong shape. Every one of those degrades to "start a fresh list" rather
    than dropping the entries we are adding right now -- the audit is worth more
    than the history when the two conflict.
    """

    try:
        previous = json.loads(str(metadata.get("prompt_logs_json") or "[]"))
    except json.JSONDecodeError:
        previous = []
    if not isinstance(previous, list):
        previous = []
    metadata["prompt_logs_json"] = json.dumps([*previous, *new_logs], ensure_ascii=False)


def parse_prompt_logs(metadata: dict[str, str]) -> list[dict[str, str]]:
    raw = metadata.get("prompt_logs_json")
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(parsed, list):
        return []
    logs: list[dict[str, str]] = []
    for item in parsed:
        if not isinstance(item, dict):
            continue
        logs.append(
            {
                "kind": str(item.get("kind") or "unknown"),
                "provider": str(item.get("provider") or "unknown"),
                "system_prompt": str(item.get("system_prompt") or ""),
                "user_prompt": str(item.get("user_prompt") or ""),
                # Present since the editorial review: an agent dialogue is
                # unreadable without the answers. Older drafts have neither.
                "response": str(item.get("response") or ""),
                "round": str(item.get("round") or ""),
                "created_at": str(item.get("created_at") or ""),
            }
        )
    return logs


def editorial_review_metadata(review: dict[str, object] | None) -> dict[str, str]:
    """Review protocol as `metadata_json` entries.

    The full protocol goes in as JSON next to `prompt_logs_json`; the flat keys
    beside it exist so a verdict can be read off a draft without parsing the
    whole record. A review that never ran contributes nothing at all, keeping
    the metadata of a local-provider draft byte-identical to before.
    """

    if not review or not review.get("enabled"):
        return {}
    return {
        "editorial_review_json": json.dumps(review, ensure_ascii=False),
        "editorial_review_verdict": str(review.get("verdict") or ""),
        "editorial_review_rounds": str(review.get("rounds") or 0),
        "editorial_review_ready": "true" if review.get("ready") else "false",
        "editorial_review_error": str(review.get("error") or ""),
    }


def parse_editorial_review(metadata: dict[str, str]) -> dict[str, object] | None:
    """Review protocol of a material, or `None` when no review ever ran."""

    raw = metadata.get("editorial_review_json")
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None
