"""Moderators who had no plan of their own keep the configured topics, once.

A moderator's empty plan (`moderator-empty-topic-plan-v1`) is the owner's
decision for new accounts; the ones already working -- the pilot among them --
must wake up on the new image with the five topics they had the day before.
The first start writes those topics as their own plan and marks the database,
so the step never runs twice (decision 14, `openspec/specs/product-decisions.md`).
"""

from __future__ import annotations

import logging
from pathlib import Path

from app.auth_accounts import (
    ROLE_GUEST,
    ROLE_MODERATOR,
    STATUS_DISABLED,
    bootstrap_account,
    new_account_id,
)
from app.auth_passwords import hash_password
from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.editorial_settings import (
    TOPIC_PLAN_SEED_ACTOR,
    TOPIC_PLAN_SEED_MARKER,
    TOPIC_PLAN_SETTING_KEY,
)
from app.service import AINewsService
from app.topic_plan import default_plan, serialize_plan


def _database(tmp_path: Path, settings: Settings) -> Database:
    """A database the previous image left: the administrator is already there."""

    db = Database(str(tmp_path / "service.sqlite3"))
    db.init_schema()
    bootstrap_account(db, settings)
    return db


def _account(db: Database, login: str, *, role: str = ROLE_MODERATOR, status: str = "active") -> str:
    account_id = new_account_id()
    db.insert_account(
        account_id=account_id,
        login=login,
        role=role,
        password_hash=hash_password("topic-plan-seed-pass"),
        email=f"{login}@ainewsdesk.ru",
        status=status,
    )
    return account_id


def _start(settings: Settings, tmp_path: Path) -> AINewsService:
    db = Database(str(tmp_path / "service.sqlite3"))
    return AINewsService(settings=settings, db=db, generator=ContentGenerator(settings=settings))


def _plan_row(service: AINewsService, account_id: str):
    return service.db.conn.execute(
        "SELECT value, updated_by FROM account_settings WHERE account_id = ? AND key = ?",
        (account_id, TOPIC_PLAN_SETTING_KEY),
    ).fetchone()


def _marker(service: AINewsService) -> str | None:
    return service.db.read_runtime_setting(TOPIC_PLAN_SEED_MARKER)


def test_a_moderator_without_a_plan_keeps_the_configured_topics_as_their_own(
    settings: Settings, tmp_path: Path
) -> None:
    db = _database(tmp_path, settings)
    pilot = _account(db, "pilot.editor")
    paused = _account(db, "paused.editor", status=STATUS_DISABLED)
    guest = _account(db, "just.a.guest", role=ROLE_GUEST)
    db.conn.close()

    service = _start(settings, tmp_path)

    expected = serialize_plan(default_plan(settings))
    for account_id in (pilot, paused):
        row = _plan_row(service, account_id)
        assert row is not None
        assert row["value"] == expected
        assert row["updated_by"] == TOPIC_PLAN_SEED_ACTOR == "system:configuration"
    # The plan is theirs now: saved, the same five topics as before the release.
    card = service.editorial_for(pilot).topic_plan()
    assert card["is_custom"] is True
    assert card["updated_by"] == "system:configuration"
    assert [topic["slug"] for topic in card["topics"]] == settings.daily_topics
    # A guest has no desk and the administrator keeps following `.env`.
    assert _plan_row(service, guest) is None
    assert _plan_row(service, str(service.admin_account_id)) is None
    assert service.editorial.topic_plan()["is_custom"] is False
    # One mark, counting what was written, in the same hand.
    assert _marker(service) == "2"
    assert service.db.conn.execute(
        "SELECT updated_by FROM runtime_settings WHERE key = ?", (TOPIC_PLAN_SEED_MARKER,)
    ).fetchone()["updated_by"] == "system:configuration"


def test_a_moderator_with_a_saved_plan_is_left_alone(settings: Settings, tmp_path: Path) -> None:
    db = _database(tmp_path, settings)
    editor = _account(db, "own.plan.editor")
    own = '{"version": 1, "topics": [{"slug": "pharma_rules", "label_ru": "Фарма", "label_en": "Pharma", "keywords": []}], "schedule": {"0": "pharma_rules", "1": "pharma_rules", "2": "pharma_rules", "3": "pharma_rules", "4": "pharma_rules"}}'
    db.conn.execute(
        "INSERT INTO account_settings(account_id, key, value, updated_at, updated_by) "
        "VALUES(?, ?, ?, '2026-09-20T10:00:00', 'moderator:own.plan.editor')",
        (editor, TOPIC_PLAN_SETTING_KEY, own),
    )
    db.conn.commit()
    db.conn.close()

    service = _start(settings, tmp_path)

    row = _plan_row(service, editor)
    assert (row["value"], row["updated_by"]) == (own, "moderator:own.plan.editor")
    assert _marker(service) == "0"


def test_the_seed_runs_once(settings: Settings, tmp_path: Path) -> None:
    db = _database(tmp_path, settings)
    pilot = _account(db, "pilot.editor")
    db.conn.close()
    first = _start(settings, tmp_path)
    assert _marker(first) == "1"
    newcomer = _account(first.db, "new.editor")
    first.db.conn.close()

    second = _start(settings, tmp_path)

    # Registered after the seed: starts with no plan of their own.
    assert _plan_row(second, newcomer) is None
    assert _plan_row(second, pilot) is not None
    assert _marker(second) == "1"


def test_a_fresh_install_marks_the_seed_as_done(service: AINewsService) -> None:
    assert _marker(service) == "0"
    assert service.db.conn.execute(
        "SELECT COUNT(*) FROM account_settings WHERE key = ?", (TOPIC_PLAN_SETTING_KEY,)
    ).fetchone()[0] == 0


def test_a_configuration_the_plan_refuses_writes_nothing_and_no_mark(
    settings: Settings, tmp_path: Path, caplog
) -> None:
    """The configuration validator only asks for five topics; the plan's own
    validator is stricter. A seeded row it cannot read would be a plan nobody
    can use, and a mark would stop the next start from trying again."""

    keywords = dict(settings.topic_keywords)
    keywords["AI-News"] = ["ai", "ии"]
    broken = settings.model_copy(
        update={"daily_topics": [*settings.daily_topics[:4], "AI-News"], "topic_keywords": keywords}
    )
    db = _database(tmp_path, broken)
    pilot = _account(db, "pilot.editor")
    db.conn.close()

    with caplog.at_level(logging.ERROR, logger="app.service"):
        service = _start(broken, tmp_path)

    assert _plan_row(service, pilot) is None
    assert _marker(service) is None
    assert any("topic plan" in record.getMessage() for record in caplog.records)
