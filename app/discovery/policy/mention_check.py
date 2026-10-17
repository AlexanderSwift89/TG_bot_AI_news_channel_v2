"""Level P of a material in the database: its texts, the administrator's decisions, the queue (step DS-4.4b).

`post_level.py` is pure: one snapshot of the registers, texts in, an answer
out. Here a material's texts and decisions are read from the database -- by
the desks before «Одобрить», the serializers of a card and of a public copy,
the dispatcher before a channel, the routes of the administrator's check --
and a decision is written.

**A material's texts.** Its own: the text and the English edition, the
headlines of its sources in both languages, as stored and as the site
resolves a link stored bare (`app.material.resolve_source_links_json`); and
the texts of its adapted versions on the surfaces (`surface_content`). Every
copy shows a part of these, so a doubtful match no copy can show unchecked is
one this module has seen. A decision's sentences are taken from the own texts
alone: a version is rewritten from them, and its rewording outdates nothing.

**A decision** is written into the material's `metadata_json`
(`post_level.DECISIONS_METADATA_KEY`) under `db.lock`, read and written in
one pass: a moderator's save in between cannot lose it, nor it the save. A
long generation that read the metadata before and writes it back after -- a
review, a translation -- can still overwrite it, as it overwrites any key
written meanwhile; the decision is then gone, never invented, and the match
waits for the administrator again: «Одобрить» and a channel refuse, the queue
lists it.

**The queue.** Every material whose doubtful match still matters -- awaiting
moderation, approved, published -- with the entry of the register, where and
how the material names it, an excerpt of at most 300 characters and whose it
is; beside it, the approved and published materials a register has since
excluded a source of (the owner's decision 5 of the review: nothing is taken
down by itself, the administrator is told).
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from app.discovery.policy.mentions import excerpt
from app.discovery.policy.post_level import (
    DECISIONS,
    DISMISS,
    MARK,
    MaterialLevel,
    MentionDecision,
    PostLevel,
    read_decisions,
    write_decision,
)
from app.material import ENTITY_DIGEST, ENTITY_POST, load_material, normalize_source_links, resolve_source_links_json
from app.policy_marks import RegisterFootnotes
from app.time_utils import utc_now_naive

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.db import Database

WHERE_TEXT_RU = "text_ru"
WHERE_TEXT_EN = "text_en"
WHERE_SOURCE = "source"
WHERE_VERSION = "version"

MATERIAL_NOT_FOUND = "material not found"
MENTION_NOT_FOUND = "mention not found"
DECISION_INVALID = "decision must be mark or dismiss"

# A material whose doubtful match still matters: it may yet be approved, or it is out.
OPEN_STATES = ("awaiting_moderation", "expired_sla", "approved", "published")
# A material whose excluded source the administrator is told of after the fact.
OUT_STATES = ("approved", "published")
# The places of one entry the administrator reads: enough to tell the person.
MAX_PLACES = 6
MAX_TITLE_CHARS = 140

_TABLES = {ENTITY_POST: ("post_drafts", "draft_id"), ENTITY_DIGEST: ("weekly_summaries", "digest_id")}


def _metadata(row: Any) -> dict[str, Any]:
    try:
        value = json.loads(row["metadata_json"] or "{}")
    except (json.JSONDecodeError, TypeError, IndexError, KeyError):
        return {}
    return value if isinstance(value, dict) else {}


def _links(db: Database, value: str | None) -> list[Mapping[str, object]]:
    try:
        raw = json.loads(value or "[]")
    except json.JSONDecodeError:
        raw = []
    with db.lock:
        resolved = resolve_source_links_json(db, value)
    return [*normalize_source_links(raw), *resolved]


def own_texts(db: Database, row: Any) -> list[tuple[str, str]]:
    """The material's own texts, each with where it stands: the two editions and the sources' headlines."""

    texts: list[tuple[str, object]] = [(WHERE_TEXT_RU, row["body_ru"]), (WHERE_TEXT_EN, row["body_en"])]
    seen: set[str] = set()
    for link in _links(db, row["source_links_json"]):
        for title in (link.get("title"), link.get("title_en")):
            if title and str(title) not in seen:
                seen.add(str(title))
                texts.append((WHERE_SOURCE, title))
    return [(where, str(text)) for where, text in texts if text]


def version_texts(db: Database, kind: str, key: str) -> list[tuple[str, str]]:
    """The texts of the material's adapted versions on the surfaces."""

    with db.lock:
        rows = db.conn.execute(
            "SELECT title_override, body_override FROM surface_content WHERE entity_kind = ? AND entity_key = ? ORDER BY id",
            (kind, key),
        ).fetchall()
    return [(WHERE_VERSION, str(value)) for row in rows for value in (row["title_override"], row["body_override"]) if value]


def _row(db: Database, kind: str, key: str) -> Any:
    if kind not in _TABLES:
        raise ValueError(MATERIAL_NOT_FOUND)
    with db.lock:
        row = load_material(db.conn, kind, key)
    if row is None:
        raise ValueError(MATERIAL_NOT_FOUND)
    return row


def _level_of(
    level: PostLevel, own: Sequence[tuple[str, str]], versions: Sequence[tuple[str, str]], row: Any
) -> MaterialLevel:
    return level.material(
        [text for _where, text in own],
        versions=[text for _where, text in versions],
        decisions=read_decisions(_metadata(row)),
        source_links=row["source_links_json"],
    )


def material_level(db: Database, level: PostLevel, kind: str, key: str, *, row: Any = None) -> MaterialLevel:
    """Level P of one material by the registers in force: `ValueError` for a material that does not exist."""

    row = row if row is not None else _row(db, kind, key)
    return _level_of(level, own_texts(db, row), version_texts(db, kind, key), row)


def ensure_approvable(db: Database, level: PostLevel, kind: str, key: str) -> None:
    """Refuse «Одобрить» of a material level P does not let through -- an excluded source, a match nobody decided."""

    material_level(db, level, kind, key).ensure_approvable()


def copy_marking(
    db: Database, level: PostLevel, kind: str, key: str, texts: Sequence[str | None], *, row: Any = None
) -> RegisterFootnotes:
    """Level P's footnotes for one copy of a material (`app.policy_marks.RegisterFootnotes`).

    `texts` -- what the copy shows; `row` -- the material, when the caller has
    read it already. A copy that names nobody doubtfully needs nothing of its
    material; one that does reads its material's decisions.
    """

    if not any(not mention.certain for mention in level.mentions(texts)):
        return level
    try:
        return level.marking(material_level(db, level, kind, key, row=row).marked)
    except ValueError:
        return level


def decide(
    db: Database, level: PostLevel, kind: str, key: str, entry: str, decision: str, *, actor: str
) -> tuple[str | None, MaterialLevel]:
    """The administrator's answer to a doubtful match: written into the material, the previous one returned.

    `entry` must be a doubtful match of the material now -- of its own texts or
    of an adapted version -- else `ValueError(MENTION_NOT_FOUND)`.
    """

    if decision not in DECISIONS:
        raise ValueError(DECISION_INVALID)
    table, column = _TABLES.get(kind, (None, None))
    with db.lock:
        row = _row(db, kind, key)
        own = own_texts(db, row)
        versions = version_texts(db, kind, key)
        if entry not in _level_of(level, own, versions, row).doubtful:
            raise ValueError(MENTION_NOT_FOUND)
        metadata = _metadata(row)
        previous = read_decisions(metadata).get(entry)
        write_decision(
            metadata,
            MentionDecision(
                entry=entry,
                decision=decision,
                contexts=level.contexts([text for _where, text in own], entry),
                by=actor,
                at=utc_now_naive().isoformat(),
            ),
        )
        try:
            db.conn.execute(
                f"UPDATE {table} SET metadata_json = ? WHERE {column} = ?",
                (json.dumps(metadata, ensure_ascii=False), key),
            )
            db.conn.commit()
        except Exception:
            db.conn.rollback()
            raise
        after = material_level(db, level, kind, key)
    return (previous.decision if previous is not None else None), after


# --- what the administrator reads ----------------------------------------------------------------


def _title(body: object) -> str:
    for line in str(body or "").splitlines():
        line = line.replace("**", "").replace("__", "").replace("`", "").lstrip("# ").strip()
        if line:
            return line[:MAX_TITLE_CHARS]
    return ""


def _date(kind: str, row: Any, published: object = None) -> str:
    """The day a material is filed under: its week, its publication's day, the day it was planned for, or written."""

    if kind == ENTITY_DIGEST:
        return str(row["week_key"] or "")
    keys = set(row.keys())
    if published is None and "publication_post_date" in keys:
        published = row["publication_post_date"]
    for value in (published, row["scheduled_post_date"] if "scheduled_post_date" in keys else None):
        if value:
            return str(value)
    return str(row["created_at"] or "")[:10]


class _Owners:
    """Who owns a material, read once per account for a listing."""

    def __init__(self, db: Database, admin_account_id: str | None) -> None:
        self._db = db
        self._admin = admin_account_id
        self._seen: dict[str, dict[str, object]] = {}

    def __call__(self, row: Any) -> dict[str, object]:
        account_id = (row["owner_account_id"] if "owner_account_id" in set(row.keys()) else None) or self._admin
        if not account_id:
            return {"account_id": None, "login": None, "display_name": None}
        if account_id not in self._seen:
            account = self._db.find_account(account_id)
            self._seen[account_id] = {
                "account_id": account_id,
                "login": str(account["login"]) if account is not None else None,
                "display_name": account["display_name"] if account is not None else None,
            }
        return self._seen[account_id]


def _places(level: PostLevel, texts: Iterable[tuple[str, str]], doubtful: Sequence[str]) -> dict[str, list[dict[str, str]]]:
    places: dict[str, list[dict[str, str]]] = {}
    for where, text in texts:
        for mention in level.mentions([text]):
            if mention.certain or mention.label not in doubtful:
                continue
            found, passage = excerpt(text, mention.segment, mention.start, mention.end)
            entry_places = places.setdefault(mention.label, [])
            place = {"where": where, "found": found, "excerpt": passage}
            if place not in entry_places and len(entry_places) < MAX_PLACES:
                entry_places.append(place)
    return places


def _describe(
    level: PostLevel,
    kind: str,
    key: str,
    row: Any,
    own: Sequence[tuple[str, str]],
    versions: Sequence[tuple[str, str]],
    material: MaterialLevel,
    owner: dict[str, object],
    date: str,
) -> dict[str, object]:
    decisions = read_decisions(_metadata(row))
    places = _places(level, (*own, *versions), material.doubtful)
    mentions = []
    for label in material.doubtful:
        entry = level.entry(label)
        if entry is None:
            continue
        in_force = MARK if label in material.marked else DISMISS if label in material.dismissed else None
        stored = decisions.get(label)
        mentions.append(
            {
                "entry": label,
                "register": entry.register,
                "kind": entry.kind,
                "name": entry.name,
                "decision": in_force,
                "decided_by": stored.by if in_force and stored is not None else None,
                "decided_at": stored.at if in_force and stored is not None else None,
                "pending": label in material.pending,
                "places": places.get(label, []),
            }
        )
    return {
        "kind": kind,
        "key": key,
        "state": str(row["state"] or ""),
        "date": date,
        "title": _title(row["body_ru"]),
        "owner": owner,
        "pending": len(material.pending),
        "mentions": mentions,
    }


def describe(db: Database, level: PostLevel, kind: str, key: str, *, admin_account_id: str | None) -> dict[str, object]:
    """One material's doubtful matches, decided or waiting, for the administrator."""

    row = _row(db, kind, key)
    published = None
    if kind == ENTITY_POST:
        with db.lock:
            publication = db.conn.execute("SELECT post_date FROM published_posts WHERE draft_id = ?", (key,)).fetchone()
        published = publication["post_date"] if publication is not None else None
    own = own_texts(db, row)
    versions = version_texts(db, kind, key)
    material = _level_of(level, own, versions, row)
    owner = _Owners(db, admin_account_id)(row)
    return _describe(level, kind, key, row, own, versions, material, owner, _date(kind, row, published))


def queue(db: Database, level: PostLevel, *, admin_account_id: str | None) -> dict[str, list[dict[str, object]]]:
    """The administrator's queue: materials with a doubtful match nobody decided, and those out with an excluded source."""

    states = ", ".join("?" for _ in OPEN_STATES)
    with db.lock:
        posts = db.conn.execute(
            f"""
            SELECT d.*, p.post_date AS publication_post_date, p.visibility AS publication_visibility
            FROM post_drafts d LEFT JOIN published_posts p ON p.draft_id = d.draft_id
            WHERE d.state IN ({states})
            ORDER BY d.created_at DESC
            """,
            OPEN_STATES,
        ).fetchall()
        digests = db.conn.execute(
            f"SELECT * FROM weekly_summaries WHERE state IN ({states}) ORDER BY week_key DESC, id DESC", OPEN_STATES
        ).fetchall()
        version_rows = db.conn.execute(
            "SELECT entity_kind, entity_key, title_override, body_override FROM surface_content ORDER BY id"
        ).fetchall()
    versions: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for version in version_rows:
        for value in (version["title_override"], version["body_override"]):
            if value:
                versions.setdefault((str(version["entity_kind"]), str(version["entity_key"])), []).append((WHERE_VERSION, str(value)))
    owners = _Owners(db, admin_account_id)
    items: list[dict[str, object]] = []
    excluded: list[dict[str, object]] = []
    for kind, rows in ((ENTITY_POST, posts), (ENTITY_DIGEST, digests)):
        for row in rows:
            key = str(row["draft_id"] if kind == ENTITY_POST else row["digest_id"])
            own = own_texts(db, row)
            material_versions = versions.get((kind, key), [])
            material = _level_of(level, own, material_versions, row)
            if material.pending:
                items.append(
                    _describe(level, kind, key, row, own, material_versions, material, owners(row), _date(kind, row))
                )
            if material.excluded and str(row["state"]) in OUT_STATES:
                visibility = row["publication_visibility"] if kind == ENTITY_POST else row["visibility"]
                excluded.append(
                    {
                        "kind": kind,
                        "key": key,
                        "state": str(row["state"]),
                        "visibility": visibility,
                        "date": _date(kind, row),
                        "title": _title(row["body_ru"]),
                        "owner": owners(row),
                        "sources": [source.as_dict() for source in material.excluded],
                    }
                )
    return {"items": items, "excluded": excluded}


def owner_of(db: Database, kind: str, key: str) -> str | None:
    """The owner of a material, `None` for one written before the owner model; `ValueError` if it does not exist."""

    row = _row(db, kind, key)
    return row["owner_account_id"] if "owner_account_id" in set(row.keys()) else None
