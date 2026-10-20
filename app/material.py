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
from typing import Any, cast

from app.dedup import unique_source_links
from app.models import Language, SourceLink
from app.time_utils import utc_now_naive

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


def digest_material_key(
    week_key: str,
    owner_account_id: str | None = None,
    admin_account_id: str | None = None,
) -> str:
    """The key a week's digest is filed under outside its own table.

    Covers (`post_image_links.owner_id`), audit (`moderation_events.draft_id`
    as `digest:<key>`) and surface publications (`surface_publications.entity_key`)
    all address the digest by this value, and so does `weekly_summaries.digest_id`.

    The administrator's digest keeps the bare week, so that every reference
    recorded before the owner model still resolves and nothing has to be
    rewritten (`docs/platform/adr/ADR-001-owner-is-account.md`, point 3). Another
    owner's carries the first eight characters of their account: unique among
    the handful of owners one week can have, and short enough to read in a log.

    A pure function of the pair, so it answers before the row exists -- the first
    build of a week needs the key to file its cover under.
    """

    if not owner_account_id or owner_account_id == admin_account_id:
        return week_key
    return f"{week_key}-{owner_account_id[:8]}"


def load_material(conn: Any, kind: str, key: str) -> Any:
    """The material row, or None. One SQL for every reader of a material."""

    if kind == ENTITY_DIGEST:
        # `key` is `digest_material_key(...)`, which is what `digest_id` holds:
        # the week for the administrator's digest, the week and an owner for
        # anybody else's. `week_key` alone no longer identifies a row.
        return conn.execute("SELECT * FROM weekly_summaries WHERE digest_id = ?", (key,)).fetchone()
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


# Ceiling for one manual request for extra editorial cycles. `editorial_review_max_rounds`
# bounds unattended generation, where nobody is watching the bill; a moderator asking for
# another pass is watching, so the ceiling here is looser -- but it is still a ceiling,
# because every round is two provider calls and a mistyped `50` would stall the console
# for minutes.
MAX_MANUAL_REVIEW_ROUNDS = 5

# Ceiling for a body typed into the console. `post_body_max_chars` bounds what the
# generator writes and is a quality target, not a limit on a human: a moderator
# pasting a longer piece is making an editorial choice, and refusing it would make
# the field useless. This is the safety net above that choice -- a paste accident
# or a scripted client, not an editor.
MAX_MANUAL_BODY_CHARS = 20_000

# `metadata_json` keys holding the moderator's standing instructions for a material.
# They outlive one action on purpose: a recommendation typed once applies to every
# later review of that text, and an image prompt typed once applies to every later
# cover, until the moderator clears it. The two image ones live in `app.covers`.
TEXT_GUIDANCE_METADATA_KEY = "moderator_text_guidance"

# `metadata_json` key of the rubric's vocabulary as it stood when the draft was
# generated: a JSON list of strings, frozen next to `topic`, `topic_label` and
# `topic_label_en`. A renamed topic is a new topic, so a draft can outlive its
# rubric in the plan, and rewriting it still has to select sources by the words
# it was written under (`app.topic_plan.topic_snapshot`).
TOPIC_KEYWORDS_METADATA_KEY = "topic_keywords_json"

# `metadata_json` key of the source lines the author, the editor and the
# fact-checker read when the draft was generated: a JSON list of strings, each
# a title and the excerpt the prompt carried. A stored draft keeps its sources
# as title and URL only, so without these an extra review cycle checks the text
# against headlines, and every figure the author took from an excerpt comes
# back "unsupported" and is cut (`editorial-chain-handoff-v1`). The same lines
# already stand in `prompt_logs_json`; this is their readable copy.
SOURCE_DIGEST_METADATA_KEY = "source_digest_json"


def stored_source_digest(metadata: dict[str, str] | None) -> list[str] | None:
    """The evidence lines a draft was generated with; `None` for an older draft."""

    raw = (metadata or {}).get(SOURCE_DIGEST_METADATA_KEY)
    if not raw:
        return None
    try:
        lines = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(lines, list) or not lines:
        return None
    return [str(line) for line in lines]

# Ceiling for one free-text recommendation and for a hand-written image prompt.
# The recommendation is repeated into every editor and author prompt of a review,
# so an unbounded one multiplies across the whole loop; the image prompt is cut to
# the provider's own limit anyway (`_fit_yandex_prompt`), and storing far more than
# that would only hide the truncation. Shared by the draft and the digest desk.
MAX_MODERATOR_NOTE_CHARS = 4_000


def clean_moderator_note(value: str | None, *, field: str) -> str | None:
    """One free-text field of the edit form, or `None` when it was not sent.

    An empty string is not the same as an absent one and must not be folded
    into it: absent means "leave the stored instruction alone", empty means
    "withdraw it". Without that distinction a moderator could type a
    recommendation but never take it back, and it would keep steering every
    later review of the post.
    """

    if value is None:
        return None
    cleaned = value.strip()
    if len(cleaned) > MAX_MODERATOR_NOTE_CHARS:
        raise ValueError(f"{field} must be at most {MAX_MODERATOR_NOTE_CHARS} characters")
    return cleaned


def apply_note_metadata(metadata: dict[str, str], key: str, value: str | None) -> None:
    """Set, keep or withdraw a standing instruction, by the rule `clean_moderator_note` states."""
    if value is None:
        return
    if value:
        metadata[key] = value
    else:
        metadata.pop(key, None)


def normalize_source_links(raw: object) -> list[SourceLink]:
    """Stored `source_links_json` as a clean list: strings become links, dicts keep their optional keys."""
    if not isinstance(raw, list):
        return []
    links: list[SourceLink] = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            url = item.strip()
            links.append({"title": url, "url": url})
            continue
        if isinstance(item, dict):
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            title = str(item.get("title") or "").strip() or url
            link: SourceLink = {"title": title, "url": url}
            # Optional keys are carried through untouched: dropping them here
            # would strip the English titles from every stored publication on
            # the next read.
            title_en = str(item.get("title_en") or "").strip()
            if title_en:
                link["title_en"] = title_en
            language = str(item.get("language") or "").strip().lower()
            if language in {"ru", "en"}:
                link["language"] = cast(Language, language)
            links.append(link)
    return unique_source_links(links)


def event_for_request(db: Any, request_id: str) -> Any:
    """The moderation event already recorded for `request_id`, if any.

    Every reversible action is idempotent by `request_id`: a repeat must
    return the current state rather than act twice. Eight call sites used to
    inline this lookup with three different column lists for the same
    question, which is how they drifted -- some returned `state`, some
    `visibility`, for what is one contract.
    """

    return db.conn.execute(
        "SELECT draft_id, action FROM moderation_events WHERE request_id = ?",
        (request_id,),
    ).fetchone()


def record_moderation_event(
    db: Any, draft_id: str, request_id: str, action: str, actor: str, comment_text: str | None = None
) -> None:
    """The row `event_for_request` looks for: one per reversible action, keyed by the client's request id."""
    db.conn.execute(
        """
        INSERT INTO moderation_events(draft_id, request_id, action, actor, comment_text, created_at)
        VALUES(?, ?, ?, ?, ?, ?)
        """,
        (draft_id, request_id, action, actor, comment_text, utc_now_naive().isoformat()),
    )


def resolve_source_links_json(db: Any, value: str | None) -> list[SourceLink]:
    """Stored source links with the headline recovered for a link saved as a bare URL."""
    if not value:
        return []
    try:
        raw = json.loads(value)
    except json.JSONDecodeError:
        return []
    links = normalize_source_links(raw)
    resolved: list[SourceLink] = []
    for link in links:
        title = link["title"]
        if title == link["url"]:
            row = db.conn.execute(
                """
                SELECT title
                FROM news_normalized
                WHERE canonical_url = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (link["url"],),
            ).fetchone()
            if row is None:
                row = db.conn.execute(
                    """
                    SELECT title
                    FROM news_raw
                    WHERE url = ? OR rtrim(url, '/') = rtrim(?, '/')
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (link["url"], link["url"]),
                ).fetchone()
            if row is not None and row["title"]:
                title = str(row["title"])
        recovered: SourceLink = {**link, "title": title}
        resolved.append(recovered)
    return unique_source_links(resolved)
