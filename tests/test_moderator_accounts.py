from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import (
    ROLE_ADMIN,
    AccountError,
    bootstrap_account,
    has_permission,
    mask_email,
    normalize_email,
    normalize_login,
    validate_new_password,
)
from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.moderation_api import build_app
from app.service import AINewsService


def _service_from(settings: Settings) -> AINewsService:
    return AINewsService(
        settings=settings,
        db=Database(settings.sqlite_path),
        generator=ContentGenerator(settings=settings),
    )


def test_bootstrap_creates_a_single_admin_from_environment(settings, service) -> None:
    accounts = service.db.list_accounts()

    assert len(accounts) == 1
    assert accounts[0]["login"] == settings.moderator_login
    assert accounts[0]["role"] == ROLE_ADMIN
    assert accounts[0]["status"] == "active"
    assert accounts[0]["password_hash"]


def test_bootstrap_is_idempotent_across_restarts(settings, service) -> None:
    original = service.db.list_accounts()[0]
    service.db.update_account(original["account_id"], password_hash="pbkdf2_sha256$240000$s$" + "a" * 64)

    # A restart re-runs the constructor against the same database.
    AINewsService(
        settings=settings,
        db=service.db,
        generator=ContentGenerator(settings=settings),
    )

    accounts = service.db.list_accounts()
    assert len(accounts) == 1
    # The changed credential survives: `.env` seeds the first account and then
    # stops being the source of truth.
    assert accounts[0]["password_hash"].endswith("a" * 64)


def test_database_outranks_env_once_the_account_exists(settings, service, sign_in) -> None:
    client = TestClient(build_app(settings=settings, service=service))
    account_id = service.db.list_accounts()[0]["account_id"]

    from app.auth_passwords import hash_password

    service.db.update_account(account_id, password_hash=hash_password("a-new-console-password"))

    stale = sign_in(
        client, settings.moderator_login, settings.moderator_password, expect_success=False
    )
    current = sign_in(client, settings.moderator_login, "a-new-console-password")

    assert stale.status_code == 401
    assert current.status_code == 200


def test_disabled_account_cannot_sign_in(settings, service, sign_in) -> None:
    client = TestClient(build_app(settings=settings, service=service))
    account_id = service.db.list_accounts()[0]["account_id"]
    service.db.update_account(account_id, status="disabled")

    response = sign_in(
        client, settings.moderator_login, settings.moderator_password, expect_success=False
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "invalid credentials"


def test_login_is_matched_case_insensitively(settings, service, sign_in) -> None:
    client = TestClient(build_app(settings=settings, service=service))

    response = sign_in(client, settings.moderator_login.upper(), settings.moderator_password)

    assert response.status_code == 200


def test_bootstrap_reset_reseeds_credentials_and_ends_sessions(settings, service, sign_in) -> None:
    client = TestClient(build_app(settings=settings, service=service))
    account_id = service.db.list_accounts()[0]["account_id"]
    sign_in(client, settings.moderator_login, settings.moderator_password)
    assert len(service.db.list_account_sessions(account_id, "2000-01-01T00:00:00")) == 1

    settings.moderator_bootstrap_reset = True
    AINewsService(settings=settings, db=service.db, generator=ContentGenerator(settings=settings))

    assert service.db.list_account_sessions(account_id, "2000-01-01T00:00:00") == []
    # The cookie the client still holds no longer resolves to a live session.
    assert client.get("/api/auth/session").json()["authenticated"] is False


def test_a_malformed_configured_login_does_not_stop_the_service() -> None:
    settings = Settings(
        sqlite_path=":memory:",
        moderator_token="test-token",
        content_provider="local",
        image_provider="local",
        source_provider="local",
        moderator_login="not a valid login",
    )
    db = Database(settings.sqlite_path)
    db.init_schema()

    result = bootstrap_account(db, settings)

    # The scheduler and the public feed do not depend on anyone being able to
    # sign in, so a bad value is refused rather than fatal.
    assert result.created is False
    assert db.count_accounts() == 0


def test_role_grants_make_admin_a_superset() -> None:
    assert has_permission("admin", "admin") is True
    assert has_permission("admin", "moderator") is True
    assert has_permission("moderator", "moderator") is True
    assert has_permission("moderator", "admin") is False
    assert has_permission("", "moderator") is False


@pytest.mark.parametrize("value", ["ab", "with space", "CAPS!", "x" * 65, ""])
def test_invalid_logins_are_rejected(value: str) -> None:
    with pytest.raises(AccountError):
        normalize_login(value)


def test_logins_are_folded_to_lower_case() -> None:
    assert normalize_login("  Editor.One  ") == "editor.one"


@pytest.mark.parametrize(
    "value",
    [
        "short",
        "           ",
        " has-leading-space-and-more",
        # Long enough, and still refused (`moderator-password-policy-v1`).
        "passwordpassword",
        "123456789012",
        "qwertyuiopas",
        "aaaaaaaaaaaa",
    ],
)
def test_weak_passwords_are_rejected(value: str) -> None:
    with pytest.raises(AccountError):
        validate_new_password(value)


def test_email_masking_never_reveals_the_local_part() -> None:
    assert mask_email("moderator@ainewsdesk.ru") == "m***@ainewsdesk.ru"
    assert mask_email("a@ya.ru") == "a***@ya.ru"
    assert mask_email(None) == ""
    assert mask_email("not-an-address") == ""


@pytest.mark.parametrize("value", ["no-at-sign", "two@@at.ru", "trailing@dot.", "@ya.ru"])
def test_invalid_emails_are_rejected(value: str) -> None:
    with pytest.raises(AccountError):
        normalize_email(value)


def test_an_account_keeps_the_consent_it_was_created_with() -> None:
    # `registration-consent-v1`: the edition of the policy and the moment arrive
    # in the same INSERT as the account, and a later consent replaces them.
    database = Database(":memory:")
    database.init_schema()
    database.insert_account(
        account_id="a1",
        login="consenting.person",
        role="guest",
        password_hash=None,
        privacy_consent_version="2026-10-01",
        privacy_consent_at="2026-10-11T09:00:00",
    )
    account = database.find_account("a1")
    assert (account["privacy_consent_version"], account["privacy_consent_at"]) == ("2026-10-01", "2026-10-11T09:00:00")

    database.update_account("a1", privacy_consent_version="2026-10-11", privacy_consent_at="2026-10-12T09:00:00")
    assert database.find_account("a1")["privacy_consent_version"] == "2026-10-11"

    # An account made before the console asked keeps NULL: no proof, said honestly.
    database.insert_account(account_id="a2", login="older.person", role="guest", password_hash=None)
    assert database.find_account("a2")["privacy_consent_version"] is None
