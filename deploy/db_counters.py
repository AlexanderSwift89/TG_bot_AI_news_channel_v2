"""Count what a database holds, so a migration can be proved to have lost nothing.

The restore drill of 2026-09-22 closed without its step 6 -- the counts were
never compared against the baseline -- and the way not to repeat that is to
make the comparison a command rather than a checklist item
(`docs/deployment/deployment-guide.ru.md` §11.1).

Read-only by construction: the database is opened with `mode=ro`, so this can
be pointed at the live file on the VM while the service is serving.

    python3 deploy/db_counters.py data/service.sqlite3 --against-backup
    python3 deploy/db_counters.py data/service.sqlite3 --against-backup YYYYmmddTHH
    python3 deploy/db_counters.py data/service.sqlite3 > before.json
    python3 deploy/db_counters.py data/service.sqlite3 --compare before.json

`--against-backup` is the act after a deploy in one command: the baseline is the
pre-deploy backup `deploy-backend.sh` took, picked by the leading part of the
UTC stamp in its name. The prefix is checked before any file is read, because
a placeholder pasted into bash broke the act twice: `<name>` is a redirection
there, the variable meant to hold the backup came out empty, and the empty
snapshot it produced failed the comparison with a traceback instead of a
reason. The prefix must name exactly one backup. Without one, with an empty
one, or with one that several backups match, nothing is compared: the backups
are listed and the exit is 2. A re-deploy after the release (a hotfix, a
re-run workflow) takes a newer backup that is already after the migration, so
"the newest" is precisely the baseline that proves nothing.

Every move of a *preserved* count -- rows a migration must carry over
untouched -- is labelled:

* "grew": a number or an ISO moment increased. A serving database does this
  between the backup and the act (the security journal, a daily post), so
  growth alone is not a loss;
* "activity": `moderator_sessions_live`, which sign-ins and sign-outs move
  either way;
* "lowered": a decrease of a counter the service lowers itself (LOWERED_BY_USE:
  a hidden post, a deleted application, a retracted publication, the journal
  purge). Not a loss by itself, not proof of none: the journal explains it;
* "introduced": `None -> 0`, a table the release creates, absent on the older
  side and still empty after the first start. That lets a new table enter
  PRESERVED in the release that brings it, instead of waiting a release in
  CHANGING with nobody guarding its rows;
* "shrank", "changed": anything else -- fewer rows where nothing in the
  application removes any, rows appearing in a table the older side did not
  have, a table that disappeared. This is a loss.

Counts that are expected to change -- how many rows still have no owner, how
many settings the new table holds -- are printed as "changed as expected" and
never decide the verdict, because that is what the migration is for.

Exit codes of a comparison: 0 -- every preserved counter matches (introduced
tables aside); 3 -- the only moves are growth and activity, i.e. the service
worked since the baseline, NOT a loss; 4 -- besides those, counters the service
lowers itself went down: explain each from the journal, and one it does not
explain is a loss; 1 -- a counter shrank or changed, or the live file fails
`integrity_check`: the loss path; 2 -- the command itself was wrong (a missing
or empty file, a baseline that is not a snapshot, a prefix that is not one,
that is missing or that names more than one backup), with the reason on stderr
and nothing on stdout.

Standard library only, and nothing from `app`: it is uploaded to the VM with
the other operations scripts and run by the host's `python3`, against a file
the container owns and the current code may not be able to open yet.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

# The mark the service writes on the first start of the release that gave the
# moderators without a topic plan the configured one
# (`moderator-empty-topic-plan-v1`). Repeated here rather than imported: this
# script must not import `app`. `tests/test_db_counters.py` keeps the two equal.
TOPIC_PLAN_SEED_MARKER = "topic_plan_moderators_seeded"

# Rows a migration carries over untouched. A difference here is a loss.
PRESERVED: tuple[tuple[str, str], ...] = (
    ("post_drafts", "SELECT COUNT(*) FROM post_drafts"),
    ("published_posts", "SELECT COUNT(*) FROM published_posts"),
    ("published_posts_public", "SELECT COUNT(*) FROM published_posts WHERE visibility = 'public'"),
    ("weekly_summaries", "SELECT COUNT(*) FROM weekly_summaries"),
    ("weekly_summaries_public", "SELECT COUNT(*) FROM weekly_summaries WHERE visibility = 'public'"),
    # Migration v4 rewrites `weekly_summaries` to drop a constraint, and a rewrite
    # is where row ids get renumbered. Covers and surface publications address a
    # digest by its key, the autoincrement counter follows the highest id, and
    # both break silently if the copy does not keep them.
    ("weekly_summaries_max_id", "SELECT MAX(id) FROM weekly_summaries"),
    ("surface_accounts", "SELECT COUNT(*) FROM surface_accounts"),
    ("surface_publications", "SELECT COUNT(*) FROM surface_publications"),
    ("surface_publications_published", "SELECT COUNT(*) FROM surface_publications WHERE state = 'published'"),
    ("surface_content", "SELECT COUNT(*) FROM surface_content"),
    ("post_images", "SELECT COUNT(*) FROM post_images"),
    ("post_image_links", "SELECT COUNT(*) FROM post_image_links"),
    ("moderation_events", "SELECT COUNT(*) FROM moderation_events"),
    ("moderator_accounts", "SELECT COUNT(*) FROM moderator_accounts"),
    ("moderator_sessions_live", "SELECT COUNT(*) FROM moderator_sessions WHERE revoked_at IS NULL"),
    ("generation_usage", "SELECT COUNT(*) FROM generation_usage"),
    ("generation_usage_cost_micros", "SELECT COALESCE(SUM(cost_micros), 0) FROM generation_usage"),
    # The seed mark is a row the release adds on purpose, so it is left out
    # here and reported under CHANGING instead; every other setting is kept.
    (
        "runtime_settings",
        f"SELECT COUNT(*) FROM runtime_settings WHERE key != '{TOPIC_PLAN_SEED_MARKER}'",
    ),
    ("security_events", "SELECT COUNT(*) FROM security_events"),
    ("usage_rates", "SELECT COUNT(*) FROM usage_rates"),
    # Applications from the landing page (presale-landing-leads-v1): the only
    # place their personal data lives, so a moved count is a lost application.
    # The release that created the table counted it in CHANGING; it is preserved
    # from the next one on, as that release promised.
    ("leads", "SELECT COUNT(*) FROM leads"),
    # The channel showcases (channel-showcase-v1): their tokens are printed in
    # messages already sent to MAX, which nobody can edit, so a lost row is a
    # dead link in every one of them. The release that created the table
    # counted it in CHANGING -- rows appeared before its act could be taken --
    # and it is preserved from the next one on, as that release promised.
    # Nothing in the application deletes a row (a deleted channel leaves its
    # row behind, `app/db.py`), so it is not in LOWERED_BY_USE: fewer rows is
    # a loss, and a new showcase between the backup and the act is growth.
    ("surface_showcases", "SELECT COUNT(*) FROM surface_showcases"),
    # Schema S1 of Discovery v2 (`docs/discovery/stage2/plan.md` §4), preserved
    # from the release of schema S2 on (step DS-2.1a), as the release that
    # brought the tables promised. A version of a brief is never deleted, so
    # fewer rows is a loss.
    ("topic_briefs", "SELECT COUNT(*) FROM topic_briefs"),
    # The journals with a retention. Their purge lowers the count (see
    # LOWERED_BY_USE); what nothing in the application lowers is the highest
    # id each has handed out, `sqlite_sequence` of an AUTOINCREMENT table -- an
    # older copy put back, or a table rebuilt, does. Not `MAX(id)`: a journal
    # the purge emptied has none, and `N -> None` reads as a loss. COALESCE,
    # because a journal that never had a row has no line there yet, and its
    # first row between the backup and the act is growth, not `None -> 1`.
    ("policy_sync_runs", "SELECT COUNT(*) FROM policy_sync_runs"),
    (
        "policy_sync_runs_sequence",
        "SELECT COALESCE(MAX(seq), 0) FROM sqlite_sequence WHERE name = 'policy_sync_runs'",
    ),
    ("policy_decisions", "SELECT COUNT(*) FROM policy_decisions"),
    (
        "policy_decisions_sequence",
        "SELECT COALESCE(MAX(seq), 0) FROM sqlite_sequence WHERE name = 'policy_decisions'",
    ),
    ("discovery_queries", "SELECT COUNT(*) FROM discovery_queries"),
    (
        "discovery_queries_sequence",
        "SELECT COALESCE(MAX(seq), 0) FROM sqlite_sequence WHERE name = 'discovery_queries'",
    ),
    # Schema S2's catalogue and journals, preserved from schema S3a (step
    # DS-3.8a), as that release promised. An owner removes a source; the
    # retention drops a run and an operation after 90 days -- the counts are
    # in LOWERED_BY_USE. The sequences are not: nothing lowers the highest id.
    ("owner_sources", "SELECT COUNT(*) FROM owner_sources"),
    (
        "owner_sources_sequence",
        "SELECT COALESCE(MAX(seq), 0) FROM sqlite_sequence WHERE name = 'owner_sources'",
    ),
    ("discovery_runs", "SELECT COUNT(*) FROM discovery_runs"),
    (
        "discovery_runs_sequence",
        "SELECT COALESCE(MAX(seq), 0) FROM sqlite_sequence WHERE name = 'discovery_runs'",
    ),
    ("discovery_operations", "SELECT COUNT(*) FROM discovery_operations"),
    (
        "discovery_operations_sequence",
        "SELECT COALESCE(MAX(seq), 0) FROM sqlite_sequence WHERE name = 'discovery_operations'",
    ),
    # Schema S3a's comparisons of the shadow and the sources of their lists,
    # preserved from schema S3 (step DS-4.1), as their release promised
    # (clarification U-20). They are the acceptance metric of gate G-S3 and
    # nothing in the application deletes a row of either, so the counts are
    # not in LOWERED_BY_USE: fewer rows is a loss, a day rated between the
    # backup and the act is growth.
    ("discovery_shadow_comparisons", "SELECT COUNT(*) FROM discovery_shadow_comparisons"),
    ("discovery_shadow_ratings", "SELECT COUNT(*) FROM discovery_shadow_ratings"),
    ("latest_post_date", "SELECT MAX(post_date) FROM published_posts"),
    ("latest_publication_at", "SELECT MAX(created_at) FROM published_posts"),
)

# Preserved counters that ordinary use moves in both directions. The live
# sessions are counted so the act shows a migration that signed everyone out,
# but between a backup and the act every sign-in and sign-out moves the number
# (in the act of 2026-09-25 `16 -> 14` was people signing out), so their move is
# printed as activity and never decides a loss.
ACTIVITY: frozenset[str] = frozenset({"moderator_sessions_live"})

# Preserved counters that the service's own actions lower: an ordinary click or
# the scheduled purge, each leaving a trace in the journal that explains it. A
# decrease here is "lowered" and asks for that explanation (exit 4); treated as
# a loss, it sent the operator to restore the pre-deploy backup, which erases
# everything written since the deploy -- for a hidden post or a deleted spam
# application. The counters outside this set and ACTIVITY are lowered by
# nothing in the application, and a decrease there stays a loss.
LOWERED_BY_USE: frozenset[str] = frozenset(
    {
        # unpublish and hide (`site_publisher.py`), moderation_events "unpublish"/"hide"
        "published_posts_public",
        # hide and return to moderation (`digest_desk.py`), moderation_events
        "weekly_summaries_public",
        # a channel deleted with its rows (`surface_service.delete_account`), "surface_deleted"
        "surface_accounts",
        "surface_publications",
        "surface_content",
        # retracted, or re-scheduled for another send (`surface_service.py`), "surface_retracted"
        "surface_publications_published",
        # a setting reset to its default (`owner_settings.py`)
        "runtime_settings",
        # the retention purge (`security_audit.purge_if_due`, SECURITY_AUDIT_RETENTION_DAYS)
        "security_events",
        # deleted by the administrator ("lead_deleted") or by the purge (LEADS_RETENTION_DAYS)
        "leads",
        # repricing by the administrator ("usage_repriced")
        "generation_usage_cost_micros",
        # the retention of the `discovery` job (Discovery v2, step DS-2.1b):
        # synchronisations after 90 days, decisions and queries after twelve
        # months; the purge logs what it dropped
        "policy_sync_runs",
        "policy_decisions",
        "discovery_queries",
        # an owner removes a source; a run and an operation leave after 90 days
        "owner_sources",
        "discovery_runs",
        "discovery_operations",
    }
)

# What the migration is expected to move. Reported, never asserted.
CHANGING: tuple[tuple[str, str], ...] = (
    ("user_version", "PRAGMA user_version"),
    ("account_settings", "SELECT COUNT(*) FROM account_settings"),
    ("post_drafts_ownerless", "SELECT COUNT(*) FROM post_drafts WHERE owner_account_id IS NULL"),
    ("weekly_summaries_ownerless", "SELECT COUNT(*) FROM weekly_summaries WHERE owner_account_id IS NULL"),
    ("weekly_summaries_unkeyed", "SELECT COUNT(*) FROM weekly_summaries WHERE digest_id IS NULL"),
    # 1 before migration v4 and 0 after: the single-column `UNIQUE(week_key)` that
    # allowed one digest per week, whatever its owner.
    (
        "weekly_summaries_week_autoindex",
        "SELECT COUNT(*) FROM pragma_index_list('weekly_summaries') "
        "WHERE name LIKE 'sqlite_autoindex%'",
    ),
    ("surface_accounts_ownerless", "SELECT COUNT(*) FROM surface_accounts WHERE owner_account_id IS NULL"),
    ("generation_usage_ownerless", "SELECT COUNT(*) FROM generation_usage WHERE account_id IS NULL"),
    # The release that seeds the moderators' topic plans: the mark goes from
    # absent to the number of plans written, and so many `topic_plan` rows
    # appear. Both stay put on every later start.
    (
        "topic_plan_moderators_seeded",
        f"SELECT value FROM runtime_settings WHERE key = '{TOPIC_PLAN_SEED_MARKER}'",
    ),
    ("account_settings_topic_plan", "SELECT COUNT(*) FROM account_settings WHERE key = 'topic_plan'"),
    # Schema S1 of Discovery v2 (`docs/discovery/stage2/plan.md` §4, step
    # DS-1.1): the two register tables stay here for good -- every
    # synchronisation rewrites them both ways. The other four moved to
    # PRESERVED with schema S2 (step DS-2.1a).
    ("policy_denylist", "SELECT COUNT(*) FROM policy_denylist"),
    ("policy_names", "SELECT COUNT(*) FROM policy_names"),
    # Schema S2 of Discovery v2 (plan §4, step DS-2.1a). The release that
    # brings these four tables brings what writes them, and `None -> N` in
    # PRESERVED is a loss (exit 1), not a table introduced; so they are counted
    # here in that release. The schema commit of the next wave (S3a, step
    # 3.8a) moves `owner_sources` to the counters the service lowers itself
    # (an owner removes their sources), the two journals' COUNT likewise with
    # their growth read from `sqlite_sequence`, as S1's journals above; the day
    # counters stay here for good: a new day is a new row, and old ones go.
    # `owner_sources`, `discovery_runs` and `discovery_operations` moved to
    # PRESERVED in schema S3a (step DS-3.8a).
    ("discovery_quota_days", "SELECT COUNT(*) FROM discovery_quota_days"),
    # Schema S3a's two tables moved to PRESERVED with schema S3 (step DS-4.1).
    # Schema S3 (step DS-4.1): the owner's marks on the sources of a draft
    # arrive with what writes them, so `None -> N` in PRESERVED would be a
    # loss. No mark is ever deleted -- «Отменить» writes `withdrawn_at` -- so
    # the count moves to PRESERVED in a release after the one that brings the
    # table (plan §4, step 5.2): not with wave 5 while it may ship with wave 4.
    ("discovery_feedback", "SELECT COUNT(*) FROM discovery_feedback"),
)

LOSS_LABELS: frozenset[str] = frozenset({"shrank", "changed"})
ACTIVITY_LABELS: frozenset[str] = frozenset({"grew", "activity"})
LOWERED_LABELS: frozenset[str] = frozenset({"lowered"})

# The name `deploy/backup-backend.sh` gives a pre-deploy backup; the stamp is UTC.
_PRE_DEPLOY_BACKUP = re.compile(r"service-(\d{8}T\d{6}Z)-pre-deploy\.sqlite3")
# What the operator passes to pick one: the leading part of that stamp. Nothing
# else is accepted -- in particular no `<...>` and no spaces -- so a placeholder
# pasted from a document is refused before any file is looked at.
_UTC_PREFIX = re.compile(r"\d{8}(T\d{2,6})?Z?")
_ISO_MOMENT = re.compile(r"\d{4}-\d{2}-\d{2}")
_SHOWN_BACKUPS = 5


class Refusal(Exception):
    """A mistake in the command rather than in the data: a message, exit 2."""


def _value(conn: sqlite3.Connection, sql: str) -> object:
    """The first column of the first row, or `None` when the shape is not there yet.

    A table or column that does not exist is the expected answer on the older
    side of a migration, not an error to stop on.
    """

    try:
        row = conn.execute(sql).fetchone()
    except sqlite3.OperationalError:
        return None
    return row[0] if row is not None else None


def _require_database_file(path: Path) -> None:
    """Refuse what sqlite would "open" anyway.

    An empty path, a directory or a zero-byte file all connect without an
    error; every query then fails, `_value` reads each failure as "not there
    yet", and the result looks like a snapshot of a database with no tables.
    """

    if not path.is_file():
        raise Refusal(f"no such database: {str(path)!r}")
    if path.stat().st_size == 0:
        raise Refusal(f"{path} is an empty file, not a SQLite database")


def counters(path: Path) -> dict[str, object]:
    _require_database_file(path)
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        raise Refusal(f"{path} is not a readable SQLite database: {exc}") from exc
    try:
        try:
            conn.execute("PRAGMA schema_version").fetchone()
        except sqlite3.Error as exc:
            raise Refusal(f"{path} is not a readable SQLite database: {exc}") from exc
        return {
            "database": str(path),
            "integrity_check": _value(conn, "PRAGMA integrity_check"),
            "preserved": {name: _value(conn, sql) for name, sql in PRESERVED},
            "changing": {name: _value(conn, sql) for name, sql in CHANGING},
        }
    finally:
        conn.close()


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_moment(value: object) -> bool:
    return isinstance(value, str) and _ISO_MOMENT.match(value) is not None


def classify(name: str, was: object, now: object) -> str:
    """How a preserved counter moved: grew, shrank, lowered, introduced, activity or changed."""

    if was == now:
        return "unchanged"
    if was is None and now == 0:
        return "introduced"
    if name in ACTIVITY:
        return "activity"
    if (_is_number(was) and _is_number(now)) or (_is_moment(was) and _is_moment(now)):
        if now > was:  # type: ignore[operator]
            return "grew"
        return "lowered" if name in LOWERED_BY_USE else "shrank"
    return "changed"


def _preserved_moves(before: dict[str, object], after: dict[str, object]) -> list[tuple[str, object, object, str]]:
    before_preserved = dict(before.get("preserved", {}))  # type: ignore[arg-type]
    after_preserved = dict(after.get("preserved", {}))  # type: ignore[arg-type]
    moves = []
    for name in sorted(set(before_preserved) | set(after_preserved)):
        was, now = before_preserved.get(name), after_preserved.get(name)
        if was != now:
            moves.append((name, was, now, classify(name, was, now)))
    return moves


def _lines(before: dict[str, object], after: dict[str, object], labels: frozenset[str]) -> list[str]:
    return [
        f"{name}: {was} -> {now} ({label})"
        for name, was, now, label in _preserved_moves(before, after)
        if label in labels
    ]


def compare(before: dict[str, object], after: dict[str, object]) -> list[str]:
    """Lines naming every preserved counter that shrank or changed. Empty means nothing lost."""

    return _lines(before, after, LOSS_LABELS)


def activity(before: dict[str, object], after: dict[str, object]) -> list[str]:
    """Lines naming every preserved counter the service moved since the baseline."""

    return _lines(before, after, ACTIVITY_LABELS)


def lowered(before: dict[str, object], after: dict[str, object]) -> list[str]:
    """Lines naming every preserved counter that went down where the service itself lowers it."""

    return _lines(before, after, LOWERED_LABELS)


def introduced(before: dict[str, object], after: dict[str, object]) -> list[str]:
    """Lines naming every preserved counter whose table this release introduced."""

    return _lines(before, after, frozenset({"introduced"}))


def _load_snapshot(raw: str) -> dict[str, object]:
    path = Path(raw)
    if not raw.strip() or not path.is_file():
        raise Refusal(f"no such baseline: {raw!r}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise Refusal(f"{path} is not a snapshot of this script (empty or not JSON: {exc}); take the baseline again") from exc
    if not isinstance(data, dict) or not isinstance(data.get("preserved"), dict):
        raise Refusal(f"{path} is not a snapshot of this script: it has no preserved counters; take the baseline again")
    return data


def _moment(stamp: str) -> str:
    return datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").strftime("%Y-%m-%d %H:%M:%S UTC")


def _pre_deploy_backups(directory: Path) -> list[tuple[str, Path]]:
    """Every pre-deploy backup in `directory`, newest first by the UTC stamp in its name."""

    if not directory.is_dir():
        return []
    found = []
    for item in directory.iterdir():
        match = _PRE_DEPLOY_BACKUP.fullmatch(item.name)
        if match is not None and item.is_file():
            found.append((match.group(1), item))
    return sorted(found, reverse=True)


def _listing(backups: list[tuple[str, Path]]) -> str:
    return "\n".join(f"  {path.name}  {_moment(stamp)}" for stamp, path in backups)


# How the advice names the prefix. A form, not a stamp: an example stamp pasted
# back at the next release would match a past release's backup -- still on the
# VM for a month -- and compare against it without a word.
_PREFIX_FORM = (
    "YYYYmmddTHH -- the date and the hour of that deploy's backup, with more digits of the time\n"
    "if two backups share the hour"
)


def choose_baseline(directory: Path, prefix: str) -> Path:
    """The one pre-deploy backup the prefix names, announced on stderr.

    It never guesses. The backup a release took is the baseline of its act,
    and the newest one is not it once anything was deployed after the release
    (a hotfix, a re-run of the workflow): that backup is already after the
    migration, and a comparison against it hides a loss behind exit 0. So no
    prefix, an empty one (a shell variable that was never set) and one that
    matches several backups all end with the list and exit 2.
    """

    backups = _pre_deploy_backups(directory)
    if not backups:
        raise Refusal(f"no pre-deploy backup in {directory} (service-YYYYmmddTHHMMSSZ-pre-deploy.sqlite3)")
    if not prefix:
        raise Refusal(
            "no UTC prefix was given (a bare --against-backup, or a shell variable that was never set),\n"
            "so nothing was compared. The baseline is the backup the release you check took, and the\n"
            "newest one is not it after a re-deploy (a hotfix, a re-run of the workflow): its backup is\n"
            f"already after the migration. The newest pre-deploy backups:\n{_listing(backups[:_SHOWN_BACKUPS])}\n"
            f"Run the command again with --against-backup and the prefix of the release's backup:\n{_PREFIX_FORM}."
        )
    matching = [entry for entry in backups if entry[0].startswith(prefix)]
    if not matching:
        raise Refusal(
            f"no pre-deploy backup in {directory} matches the UTC prefix {prefix}; "
            f"the newest pre-deploy backups are:\n{_listing(backups[:_SHOWN_BACKUPS])}"
        )
    if len(matching) > 1:
        raise Refusal(
            f"{len(matching)} pre-deploy backups match {prefix}, so nothing was compared: after a re-deploy\n"
            "the newer of them is already after the migration, and which one the release took is not\n"
            f"for the script to guess. All of them:\n{_listing(matching)}\n"
            "Run the command again with a longer prefix that matches only the release's backup."
        )
    stamp, path = matching[0]
    print(f"baseline: {path} (pre-deploy backup taken {_moment(stamp)})", file=sys.stderr)
    return path


def report(before: dict[str, object], now: dict[str, object]) -> int:
    """Print the verdict of a comparison on stderr and return its exit code."""

    before_changing = dict(before.get("changing", {}))  # type: ignore[arg-type]
    changed = {
        name: (before_changing.get(name), value)
        for name, value in dict(now.get("changing", {})).items()  # type: ignore[arg-type]
        if before_changing.get(name) != value
    }
    if changed:
        print("\nchanged as expected:", file=sys.stderr)
        for name, (was, value) in sorted(changed.items()):
            print(f"  {name}: {was} -> {value}", file=sys.stderr)
    grown, down, lost = activity(before, now), lowered(before, now), compare(before, now)
    blocks = (
        ("introduced:", introduced(before, now)),
        ("activity since the baseline (not a loss):", grown),
        ("LOWERED where the service lowers them itself (explain each from the journal):", down),
        ("LOST OR REWRITTEN:", lost),
    )
    for title, lines in blocks:
        if lines:
            print(f"\n{title}", file=sys.stderr)
            for line in lines:
                print(f"  {line}", file=sys.stderr)
    if lost:
        print("\na preserved counter shrank or changed: this is the loss path (exit 1)", file=sys.stderr)
        return 1
    if now["integrity_check"] != "ok":
        print(f"\nintegrity_check: {now['integrity_check']} (exit 1)", file=sys.stderr)
        return 1
    if down:
        print(
            "\nnothing that only a loss lowers shrank or changed, but the counters under LOWERED went down,\n"
            "and the service lowers them itself: a post or digest hidden or unpublished, an application or\n"
            "a channel deleted, a publication retracted, a setting reset, usage repriced, the retention\n"
            "purge. Explain each decrease from the journal since the baseline (moderation_events,\n"
            "security_events); a decrease the journal does not explain is a loss (exit 4).",
            file=sys.stderr,
        )
        return 4
    if grown:
        print(
            "\nno preserved counter shrank or changed: the moves above are service activity since the\n"
            "baseline, not a loss (exit 3). Growth can hide a loss of the same size, so this answer is\n"
            "as strong as the baseline is recent.",
            file=sys.stderr,
        )
        return 3
    print("\nevery preserved counter matches", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("database", help="path to the SQLite file; opened read-only")
    baseline = parser.add_mutually_exclusive_group()
    baseline.add_argument(
        "--compare",
        default=None,
        metavar="BEFORE.json",
        help="an earlier run of this script; exit 0 matches, 3 activity only, 4 lowered by the service "
        "(explain from the journal), 1 loss, 2 bad command",
    )
    baseline.add_argument(
        "--against-backup",
        nargs="?",
        const="",
        default=None,
        metavar="UTC_PREFIX",
        help="compare against the one pre-deploy backup whose UTC stamp starts with UTC_PREFIX "
        "(YYYYmmddTHH...); without it, or when several match, list the backups and compare nothing",
    )
    parser.add_argument(
        "--backups",
        type=Path,
        default=None,
        metavar="DIR",
        help="where the backups are; default: 'backups' next to the database",
    )
    args = parser.parse_args(argv)

    prefix = args.against_backup
    if prefix and _UTC_PREFIX.fullmatch(prefix) is None:
        print(
            f"refused: {prefix!r} is not a UTC prefix of a backup stamp. Pass the leading digits of the\n"
            "stamp in the backup's name, service-YYYYmmddTHHMMSSZ-pre-deploy.sqlite3: eight digits of the\n"
            "date, then optionally T and two to six digits of the time, as many as make it match that\n"
            f"backup only:\n{_PREFIX_FORM}.\n"
            "Never paste <...> into bash: it is read as a redirection. Nothing was read.",
            file=sys.stderr,
        )
        return 2
    if args.backups is not None and prefix is None:
        parser.error("--backups goes with --against-backup")

    if not args.database.strip():
        # `Path("")` is the current directory, so this is told apart before it.
        print("no such database: the path is empty (a shell variable that was never set?)", file=sys.stderr)
        return 2
    database = Path(args.database)
    try:
        _require_database_file(database)
        before = None
        if args.compare is not None:
            before = _load_snapshot(args.compare)
        elif prefix is not None:
            directory = args.backups if args.backups is not None else database.parent / "backups"
            before = counters(choose_baseline(directory, prefix))
        now = counters(database)
    except Refusal as refusal:
        print(refusal, file=sys.stderr)
        return 2
    print(json.dumps(now, ensure_ascii=False, indent=2, sort_keys=True))

    if before is None:
        return 0
    return report(before, now)


if __name__ == "__main__":  # pragma: no cover - entry point
    raise SystemExit(main())
