"""The rule for a password a person chooses (`moderator-password-policy-v1`, OR-9).

One rule for every place a new password is set: 12 to 256 characters with no
edge whitespace, as before, plus a refusal for common and predictable
passwords and for one that contains the login or the mailbox name. Each
refusal carries a stable code, so the console can say it in the reader's
language instead of showing an English sentence (the N-34 way).
"""

from __future__ import annotations

import re
import tomllib
from importlib import resources
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.errors import moderation_error_code, moderation_error_status
from app.auth_accounts import (
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    ROLE_MODERATOR,
    AccountError,
    validate_new_password,
)
from app.moderation_api import build_app

ROOT = Path(__file__).resolve().parents[1]

# 28 characters, no edge space, no run, no short unit: repeated to the limits.
PHRASE_UNIT = "plum-lantern-quietly-orbits-"


# Registration and an accepted invitation carry the consent of the privacy
# policy (`registration-consent-v1`); `tests/test_registration_consent.py` covers it.
CONSENT = {"consent": True, "consent_version": "2026-10-01"}


def _code_of(message: str) -> str:
    return moderation_error_code(message)


def _refusal(password: str, identity=()) -> str:
    with pytest.raises(AccountError) as caught:
        validate_new_password(password, identity=identity)
    return str(caught.value)


# --- the rule ------------------------------------------------------------------


@pytest.mark.parametrize(
    "password",
    [
        "orange tram sings at dusk",
        "синий трамвай поёт вечером",
        "x7#kQ2mP9!zL",
        (PHRASE_UNIT * 10)[:MAX_PASSWORD_LENGTH - 1] + "x",
        "a-password-the-admin-never-sees",
    ],
)
def test_ordinary_passwords_and_passphrases_are_accepted(password: str) -> None:
    assert validate_new_password(password) == password


def test_no_composition_is_required() -> None:
    """Lower-case words with spaces are a good password (NIST SP 800-63B)."""

    assert validate_new_password("plum lantern quietly orbits")


@pytest.mark.parametrize(
    ("password", "code"),
    [
        ("x7#kQ2mP9!z", "password_too_short"),
        ("x" * 7 + "🙂" * 4, "password_too_short"),
        ((PHRASE_UNIT * 10)[:MAX_PASSWORD_LENGTH] + "x", "password_too_long"),
        (" leading-space-password", "password_whitespace"),
        ("trailing-space-password ", "password_whitespace"),
        ("PASSWORD1234", "password_common"),
        ("PassWordPassWord", "password_common"),
        ("aaaaaaaaaaaa", "password_common"),
        ("abababababab", "password_common"),
        ("abc123abc123", "password_common"),
        ("qwertyuiopas", "password_common"),
        ("123456789012", "password_common"),
        ("098765432109", "password_common"),
        ("йцукенгшщзхъ", "password_common"),
        ("абвгдежзийкл", "password_common"),
        ("qwerty123456", "password_common"),
        ("zyxwvutsrqpo", "password_common"),
    ],
)
def test_each_refusal_has_its_code(password: str, code: str) -> None:
    message = _refusal(password)

    assert _code_of(message) == code
    assert moderation_error_status(message) == 422


def test_length_is_counted_in_code_points() -> None:
    # Eleven letters and an emoji: twelve code points, although UTF-16 counts
    # thirteen units. The console counts the same way (`[...value].length`).
    assert validate_new_password("plumlantern🙂")


@pytest.mark.parametrize(
    ("password", "identity"),
    [
        ("ivan.petrov-rocks-on", ("ivan.petrov", "ivan.petrov@example.com")),
        ("Smirnova-in-the-garden", ("anna.s", "anna.smirnova@example.com")),
        ("my-EDITOR-lantern", ("editor.one", None)),
        ("anna12345678", ("anna", "someone@example.com")),
    ],
)
def test_a_password_with_the_login_or_the_mailbox_name_is_refused(password, identity) -> None:
    message = _refusal(password, identity=identity)

    assert _code_of(message) == "password_contains_identity"


def test_a_short_login_does_not_forbid_ordinary_phrases() -> None:
    """A 3-4 character login refuses only a password that is little else.

    Otherwise `news` or `anna` would forbid a sentence that happens to hold the
    word; what protects the password is the length of the rest.
    """

    assert validate_new_password("the good news of today", identity=("news", "n@example.com"))
    assert validate_new_password("Joanna's garden is quiet", identity=("anna", None))


def test_tokens_shorter_than_three_characters_are_ignored() -> None:
    assert validate_new_password("cabbage lantern orbit", identity=("abc", "ab@example.com"))


# --- the blocklist -----------------------------------------------------------


def _blocklist_entries() -> list[str]:
    text = resources.files("app").joinpath("password_blocklist.txt").read_text(encoding="utf-8")
    return [line for line in text.splitlines() if line.strip() and not line.startswith("#")]


def test_the_blocklist_ships_with_the_package() -> None:
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    assert "password_blocklist.txt" in config["tool"]["setuptools"]["package-data"]["app"]
    assert (ROOT / "app" / "password_blocklist.txt").is_file()


def test_the_blocklist_holds_only_long_lower_case_unique_entries() -> None:
    entries = _blocklist_entries()

    assert len(entries) >= 100
    assert all(len(entry) >= MIN_PASSWORD_LENGTH for entry in entries), "shorter ones fail on length"
    assert all(entry == entry.strip() for entry in entries)
    assert all(entry == entry.casefold() for entry in entries), "compared after casefold"
    assert len(entries) == len(set(entries))
    assert entries == sorted(entries)


def test_every_blocklist_entry_is_refused() -> None:
    for entry in _blocklist_entries():
        assert _code_of(_refusal(entry)) == "password_common", entry


# --- the routes ----------------------------------------------------------------


@pytest.fixture()
def app(settings, service, email_outbox):
    return build_app(settings=settings, service=service)


def _mail_code(outbox) -> str:
    return re.search(r"\b(\d{6})\b", outbox.sent[-1].body).group(1)


def test_registration_refuses_the_login_inside_the_password(app, service) -> None:
    response = TestClient(app).post(
        "/api/auth/register",
        json={**CONSENT, "login": "lantern.keeper", "email": "keeper@example.com", "password": "lantern.keeper-2026"},
    )

    assert response.status_code == 422
    assert response.json()["code"] == "password_contains_identity"
    assert service.db.find_account_by_login("lantern.keeper") is None


def test_a_long_password_gets_its_code_and_not_a_form_refusal(app) -> None:
    response = TestClient(app).post(
        "/api/auth/register",
        json={**CONSENT, "login": "long.one", "email": "long@example.com", "password": "x" + "y" * 298 + "z"},
    )

    assert response.status_code == 422
    assert response.json()["code"] == "password_too_long"


def test_the_credential_change_refuses_a_common_password(app, settings, sign_in) -> None:
    client = TestClient(app)
    sign_in(client, settings.moderator_login, settings.moderator_password)

    response = client.post(
        "/api/security/credentials/start",
        json={"current_password": settings.moderator_password, "new_password": "Password1234"},
    )

    assert response.status_code == 422
    assert response.json() == {
        "detail": "password is too common or predictable",
        "code": "password_common",
    }


def test_the_credential_change_checks_the_new_login_too(app, settings, sign_in) -> None:
    client = TestClient(app)
    sign_in(client, settings.moderator_login, settings.moderator_password)

    response = client.post(
        "/api/security/credentials/start",
        json={
            "current_password": settings.moderator_password,
            "new_login": "harbour.light",
            "new_password": "harbour.light-at-night",
        },
    )

    assert response.status_code == 422
    assert response.json()["code"] == "password_contains_identity"


def _invite(app, settings, sign_in) -> dict:
    admin = TestClient(app)
    sign_in(admin, settings.moderator_login, settings.moderator_password)
    created = admin.post(
        "/api/admin/accounts",
        json={"login": "lantern.keeper", "email": "keeper@ainewsdesk.ru", "role": ROLE_MODERATOR},
    )
    assert created.status_code == 201, created.text
    return created.json()


def test_an_invitation_survives_a_password_with_the_login(app, settings, sign_in, email_outbox) -> None:
    created = _invite(app, settings, sign_in)
    code = _mail_code(email_outbox)
    invitee = TestClient(app)

    refused = invitee.post(
        "/api/auth/invite/accept",
        json={**CONSENT, "challenge_id": created["challenge_id"], "code": code, "password": "Lantern.Keeper!2026"},
    )
    accepted = invitee.post(
        "/api/auth/invite/accept",
        json={**CONSENT, "challenge_id": created["challenge_id"], "code": code, "password": "violet tram rides on friday"},
    )

    assert refused.status_code == 422
    assert refused.json()["code"] == "password_contains_identity"
    assert accepted.status_code == 200, "the invitation stayed live"


def test_a_generic_refusal_spends_no_attempt(app, settings, sign_in, service, email_outbox) -> None:
    created = _invite(app, settings, sign_in)

    refused = TestClient(app).post(
        "/api/auth/invite/accept",
        json={**CONSENT, "challenge_id": created["challenge_id"], "code": _mail_code(email_outbox), "password": "short"},
    )

    assert refused.status_code == 422
    assert refused.json()["code"] == "password_too_short"
    assert service.db.find_challenge(created["challenge_id"])["attempts"] == 0


def test_the_login_rule_answers_nothing_to_a_bare_code_id(app, settings, sign_in) -> None:
    """Checked before the secret, the identity rule would say whose code it is."""

    created = _invite(app, settings, sign_in)

    response = TestClient(app).post(
        "/api/auth/invite/accept",
        json={**CONSENT, "challenge_id": created["challenge_id"], "code": "000000", "password": "Lantern.Keeper!2026"},
    )

    assert response.status_code == 401
