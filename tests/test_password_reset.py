"""Self-service password reset (`moderator-password-recovery-v1`, OR-8).

Threat model (the change's `design.md`): enumeration by the answer or its
timing, guessing the secret, the link leaking through logs, a bypassed second
factor, the administrator's two factors collapsing into one mailbox, and an
intruder's sessions, codes or linked Yandex ID outliving the reset. Every case
here is one of those, plus the happy path.
"""

from __future__ import annotations

import json
import re
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import (
    ROLE_GUEST,
    ROLE_MODERATOR,
    STATUS_DISABLED,
    STATUS_INVITED,
    STATUS_PENDING,
    new_account_id,
)
from app.auth_challenges import (
    PURPOSE_CREDENTIALS_CHANGE,
    PURPOSE_LOGIN_2FA,
    PURPOSE_PASSWORD_RESET,
    issue_challenge,
)
from app.auth_passwords import hash_password, verify_password
from app.content_generation import ContentGenerator
from app.db import Database
from app.email_sender import EmailDeliveryError
from app.moderation_api import build_app
from app.security_audit import (
    EVENT_EMAIL_SEND_FAILED,
    EVENT_IDENTITY_UNLINKED,
    EVENT_PASSWORD_RESET_COMPLETED,
    EVENT_PASSWORD_RESET_REQUESTED,
)
from app.service import AINewsService
from app.time_utils import utc_now_naive
from tests.test_production_config import production_settings

OLD_PASSWORD = "the-password-they-forgot"
NEW_PASSWORD = "violet tram rides on friday"
LOGIN = "reader.one"
ADDRESS = "reader.one@example.com"
LINK = re.compile(r"http://testserver/#reset=([0-9a-f]{32})\.([A-Za-z0-9_-]{43})(?![A-Za-z0-9_-])")


# Registration and an accepted invitation carry the consent of the privacy
# policy (`registration-consent-v1`); `tests/test_registration_consent.py` covers it.
CONSENT = {"consent": True, "consent_version": "2026-10-01"}


def _account(
    service,
    login: str = LOGIN,
    email: str | None = ADDRESS,
    *,
    role: str = ROLE_MODERATOR,
    status: str = "active",
    verified: bool = True,
    password: str | None = OLD_PASSWORD,
    two_factor: bool = False,
) -> str:
    account_id = new_account_id()
    service.db.insert_account(
        account_id=account_id,
        login=login,
        role=role,
        password_hash=hash_password(password) if password else None,
        email=email,
        email_verified_at=utc_now_naive().isoformat() if verified else None,
        status=status,
    )
    if two_factor:
        service.db.update_account(account_id, login_2fa_enabled=1)
    return account_id


@pytest.fixture()
def reset_settings(settings):
    # The throttle per address is its own test; everywhere else one client
    # sends more requests than the default five.
    return settings.model_copy(update={"password_reset_enabled": True, "login_attempt_limit": 50})


@pytest.fixture()
def app(reset_settings, service, email_outbox):
    return build_app(settings=reset_settings, service=service)


@pytest.fixture()
def client(app) -> TestClient:
    return TestClient(app)


def _forgot(client: TestClient, identifier: str):
    return client.post("/api/auth/password/forgot", json={"identifier": identifier})


def _link(outbox) -> tuple[str, str]:
    match = LINK.search(outbox.sent[-1].body)
    assert match, outbox.sent[-1].body
    return match.group(1), match.group(2)


def _reset(client: TestClient, challenge_id: str, token: str, password: str = NEW_PASSWORD):
    return client.post(
        "/api/auth/password/reset",
        json={"challenge_id": challenge_id, "token": token, "new_password": password},
    )


def _events(service, event_type: str) -> list:
    rows, _total = service.db.list_security_events(limit=100, event_type=event_type)
    return rows


# --- the switch ------------------------------------------------------------------


def test_the_routes_do_not_exist_while_the_flag_is_off(settings, service, email_outbox) -> None:
    client = TestClient(build_app(settings=settings, service=service))
    _account(service)

    assert settings.password_reset_enabled is False
    assert _forgot(client, LOGIN).status_code == 404
    assert client.post("/api/auth/password/forgot", json={}).status_code == 404, "no 422 announces a form"
    assert client.post("/api/auth/password/reset", json={}).status_code == 404
    assert email_outbox.sent == []
    assert client.get("/api/auth/session").json()["password_reset"] is False


def test_the_session_reports_the_flag(app, reset_settings, sign_in) -> None:
    client = TestClient(app)
    assert client.get("/api/auth/session").json() == {
        "authenticated": False,
        "role": "guest",
        "password_reset": True,
    }

    sign_in(client, reset_settings.moderator_login, reset_settings.moderator_password)
    assert client.get("/api/auth/session").json()["password_reset"] is True


# --- asking for a link -------------------------------------------------------------


def test_an_eligible_account_gets_a_link(client, service, email_outbox) -> None:
    _account(service)

    response = _forgot(client, LOGIN)

    assert response.status_code == 202
    assert response.json() == {"status": "accepted", "expires_in_minutes": 30}
    assert len(email_outbox.sent) == 1
    message = email_outbox.sent[0]
    assert message.to == ADDRESS
    assert LOGIN in message.body
    assert LINK.search(message.body)
    assert "30 мин" in message.body


def test_an_address_works_as_the_identifier(client, service, email_outbox) -> None:
    _account(service)

    assert _forgot(client, ADDRESS.upper()).status_code == 202

    assert [message.to for message in email_outbox.sent] == [ADDRESS]


def test_every_other_case_answers_exactly_the_same(client, service, reset_settings, email_outbox) -> None:
    _account(service)
    _account(service, "pending.one", "pending@example.com", role=ROLE_GUEST, status=STATUS_PENDING, verified=False)
    _account(service, "invited.one", "invited@example.com", status=STATUS_INVITED, verified=False, password=None)
    _account(service, "disabled.one", "disabled@example.com", status=STATUS_DISABLED)
    _account(service, "unverified.one", "unverified@example.com", verified=False)

    identifiers = [
        "nobody.here",
        "nobody@example.com",
        "pending.one",
        "invited.one",
        "disabled.one",
        "unverified.one",
        "unverified@example.com",
        reset_settings.moderator_login,
        reset_settings.admin_email,
        LOGIN,
    ]
    bodies = {_forgot(client, identifier).content for identifier in identifiers}

    assert len(bodies) == 1, "one body for every case"
    assert [message.to for message in email_outbox.sent] == [ADDRESS], "one mail, to the one eligible account"
    for body in bodies:
        assert "challenge" not in body.decode() and "token" not in body.decode()


def test_the_journal_says_why_and_keeps_a_typed_address_out(client, service, reset_settings) -> None:
    _account(service)
    _account(service, "pending.one", "pending@example.com", role=ROLE_GUEST, status=STATUS_PENDING, verified=False)

    for identifier in ("nobody@example.com", "pending.one", reset_settings.moderator_login, LOGIN):
        _forgot(client, identifier)

    rows = list(reversed(_events(service, EVENT_PASSWORD_RESET_REQUESTED)))
    assert [(row["outcome"], row["reason"]) for row in rows] == [
        ("failure", "unknown_identifier"),
        ("denied", "not_eligible"),
        ("denied", "admin_excluded"),
        ("success", "queued"),
    ]
    assert rows[0]["login_attempted"] is None, "a typed address of a possible stranger is not kept"
    assert rows[1]["login_attempted"] == "pending.one"
    assert json.loads(rows[3]["payload_json"]) == {"eligible": 1, "matched": 1}


def test_an_address_shared_by_four_accounts_gets_at_most_three_mails(client, service, email_outbox) -> None:
    for index in range(4):
        _account(service, f"shared.{index}", "shared@example.com")

    assert _forgot(client, "shared@example.com").status_code == 202

    assert len(email_outbox.sent) == 3
    logins = {re.search(r"Логин: (\S+)", message.body).group(1) for message in email_outbox.sent}
    assert len(logins) == 3, "each mail names its own account"
    rows = _events(service, EVENT_PASSWORD_RESET_REQUESTED)
    assert json.loads(rows[0]["payload_json"]) == {"matched": 4, "eligible": 4}, "the journal counts before the cap"


def test_the_cap_of_three_counts_only_accounts_that_may_get_a_link(client, service, email_outbox) -> None:
    # Three older holders of the address that no link may serve -- the stuck
    # self-registrations this series is for among them -- must not crowd out
    # the one account that may.
    _account(service, "stuck.one", "shared@example.com", role=ROLE_GUEST, status=STATUS_PENDING, verified=False)
    _account(service, "stuck.two", "shared@example.com", role=ROLE_GUEST, status=STATUS_PENDING, verified=False)
    _account(service, "gone.one", "shared@example.com", status=STATUS_DISABLED)
    _account(service, "active.one", "shared@example.com")

    assert _forgot(client, "shared@example.com").status_code == 202

    assert [re.search(r"Логин: (\S+)", message.body).group(1) for message in email_outbox.sent] == ["active.one"]
    rows = _events(service, EVENT_PASSWORD_RESET_REQUESTED)
    assert [(row["outcome"], row["reason"]) for row in rows] == [("success", "queued")]
    assert json.loads(rows[0]["payload_json"]) == {"matched": 4, "eligible": 1}


def test_a_repeat_within_the_pause_mails_nothing_and_answers_the_same(client, service, email_outbox) -> None:
    _account(service)

    first = _forgot(client, LOGIN)
    second = _forgot(client, LOGIN)

    assert first.content == second.content
    assert len(email_outbox.sent) == 1


def test_requests_from_one_address_are_throttled(settings, service, email_outbox) -> None:
    app = build_app(settings=settings.model_copy(update={"password_reset_enabled": True}), service=service)
    client = TestClient(app, client=("203.0.113.9", 1))

    for _ in range(settings.login_attempt_limit):
        assert _forgot(client, "nobody.here").status_code == 202
    blocked = _forgot(client, "nobody.here")

    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) > 0


def test_a_cross_site_request_is_refused_in_production(email_outbox) -> None:
    settings = production_settings(password_reset_enabled=True)
    service = AINewsService(settings=settings, db=Database(":memory:"), generator=ContentGenerator(settings=settings))
    client = TestClient(build_app(settings, service))

    assert _forgot(client, "nobody.here").status_code == 403
    assert client.post("/api/auth/password/forgot", json={}).status_code == 403, "the origin is checked before the body"
    assert client.post("/api/auth/password/reset", json={}).status_code == 403
    same_site = client.post(
        "/api/auth/password/forgot",
        json={"identifier": "nobody.here"},
        headers={"Origin": "https://ainewsdesk.example"},
    )
    assert same_site.status_code == 202


def test_a_failing_mailer_still_answers_the_same(client, service, email_outbox) -> None:
    account_id = _account(service)

    def explode(_message):
        raise EmailDeliveryError("SMTPDataError")

    email_outbox.send = explode

    response = _forgot(client, LOGIN)

    assert response.status_code == 202
    failures = _events(service, EVENT_EMAIL_SEND_FAILED)
    assert len(failures) == 1
    assert failures[0]["account_id"] == account_id
    assert json.loads(failures[0]["payload_json"]) == {"purpose": PURPOSE_PASSWORD_RESET}
    row = service.db.conn.execute(
        "SELECT consumed_reason FROM auth_challenges WHERE purpose = ?", (PURPOSE_PASSWORD_RESET,)
    ).fetchone()
    assert row["consumed_reason"] == "delivery_failed", "an unreadable link is not left live"


# --- using the link ----------------------------------------------------------------


def test_a_reset_changes_the_password_and_closes_every_door(app, client, service, email_outbox, settings) -> None:
    account_id = _account(service)
    signed_in = TestClient(app)
    assert signed_in.post("/api/auth/login", json={"login": LOGIN, "password": OLD_PASSWORD}).status_code == 200
    service.db.insert_identity(account_id, "yandex", "yandex-subject-1", login_hint="reader-yandex")
    for purpose in (PURPOSE_LOGIN_2FA, PURPOSE_CREDENTIALS_CHANGE):
        issue_challenge(service.db, settings, email_outbox, account_id=account_id, purpose=purpose, destination=ADDRESS)

    _forgot(client, LOGIN)
    challenge_id, token = _link(email_outbox)
    response = _reset(client, challenge_id, token)

    assert response.status_code == 200
    assert response.json() == {"ok": True, "login": LOGIN}
    assert "set-cookie" not in response.headers, "no session: the second factor stays in force"
    account = service.db.find_account(account_id)
    assert verify_password(NEW_PASSWORD, account["password_hash"])
    assert account["password_changed_at"] is not None
    assert signed_in.get("/api/auth/session").json()["authenticated"] is False, "every session ends"
    live = service.db.conn.execute(
        "SELECT COUNT(*) AS n FROM auth_challenges WHERE account_id = ? AND consumed_at IS NULL", (account_id,)
    ).fetchone()["n"]
    assert live == 0, "every live code is retired"
    assert service.db.list_identities(account_id) == [], "a linked Yandex ID is no way back in"
    unlinked = _events(service, EVENT_IDENTITY_UNLINKED)
    assert [(row["account_id"], row["reason"]) for row in unlinked] == [(account_id, "password_reset")]
    completed = _events(service, EVENT_PASSWORD_RESET_COMPLETED)
    assert len(completed) == 1 and completed[0]["account_id"] == account_id
    assert email_outbox.sent[-1].to == ADDRESS, "the owner is told"
    assert "сеансы завершены" in email_outbox.sent[-1].body

    fresh = TestClient(app)
    assert fresh.post("/api/auth/login", json={"login": LOGIN, "password": OLD_PASSWORD}).status_code == 401
    assert fresh.post("/api/auth/login", json={"login": LOGIN, "password": NEW_PASSWORD}).status_code == 200


@pytest.fixture()
def intruders_yandex(monkeypatch):
    """Yandex answers with the intruder's own account, stubbed at the transport seam."""

    monkeypatch.setattr(
        "app.yandex_oauth.post_bytes",
        lambda *_args, **_kwargs: json.dumps({"access_token": "an-access-token"}).encode("utf-8"),
    )
    monkeypatch.setattr(
        "app.yandex_oauth.get_json",
        lambda *_args, **_kwargs: {"id": "intruder-subject", "login": "intruder", "default_email": "x@ya.ru"},
    )


def test_a_yandex_link_parked_before_the_reset_does_not_survive_it(
    reset_settings, service, email_outbox, intruders_yandex
) -> None:
    # The intruder, holding the stolen password, starts linking their own
    # Yandex account and leaves the handshake parked for the ten minutes it
    # lives. The reset ends their session; the parked handshake must end too,
    # or its callback would link a way back in that needs no password.
    app = build_app(
        settings=reset_settings.model_copy(
            update={
                "yandex_oauth_enabled": True,
                "yandex_oauth_client_id": "client-id",
                "yandex_oauth_client_secret": "client-secret",
                "yandex_oauth_redirect_uri": "https://api.example.test/api/auth/yandex/callback",
            }
        ),
        service=service,
    )
    account_id = _account(service)
    intruder = TestClient(app, follow_redirects=False)
    assert intruder.post("/api/auth/login", json={"login": LOGIN, "password": OLD_PASSWORD}).status_code == 200
    started = intruder.get("/api/auth/yandex/start", params={"mode": "link"})
    state = parse_qs(urlsplit(started.json()["authorize_url"]).query)["state"][0]

    owner = TestClient(app)
    _forgot(owner, LOGIN)
    challenge_id, token = _link(email_outbox)
    assert _reset(owner, challenge_id, token).status_code == 200

    callback = TestClient(app, follow_redirects=False).get(
        "/api/auth/yandex/callback", params={"state": state, "code": "the-intruders-code"}
    )

    assert callback.status_code == 400, "the parked handshake is gone"
    assert service.db.list_identities(account_id) == []
    remaining = service.db.conn.execute(
        "SELECT COUNT(*) AS n FROM oauth_states WHERE account_id = ?", (account_id,)
    ).fetchone()["n"]
    assert remaining == 0


def test_the_second_factor_survives_a_reset(app, client, service, email_outbox) -> None:
    _account(service, two_factor=True)
    _forgot(client, LOGIN)
    challenge_id, token = _link(email_outbox)
    assert _reset(client, challenge_id, token).status_code == 200

    response = TestClient(app).post("/api/auth/login", json={"login": LOGIN, "password": NEW_PASSWORD})

    assert response.status_code == 202
    assert response.json()["status"] == "2fa_required"


def test_a_used_link_is_refused(client, service, email_outbox) -> None:
    _account(service)
    _forgot(client, LOGIN)
    challenge_id, token = _link(email_outbox)
    assert _reset(client, challenge_id, token).status_code == 200

    assert _reset(client, challenge_id, token, "another violet tram at dawn").status_code == 401


def test_an_expired_link_is_gone(client, service, email_outbox) -> None:
    _account(service)
    _forgot(client, LOGIN)
    challenge_id, token = _link(email_outbox)
    service.db.conn.execute(
        "UPDATE auth_challenges SET expires_at = ? WHERE challenge_id = ?",
        ((utc_now_naive() - timedelta(minutes=1)).isoformat(), challenge_id),
    )
    service.db.conn.commit()

    assert _reset(client, challenge_id, token).status_code == 410


def test_a_wrong_token_is_refused_and_counted(client, service, email_outbox) -> None:
    _account(service)
    _forgot(client, LOGIN)
    challenge_id, _token = _link(email_outbox)

    assert _reset(client, challenge_id, "x" * 43).status_code == 401
    assert service.db.find_challenge(challenge_id)["attempts"] == 1


def test_a_refused_password_keeps_the_link(client, service, email_outbox) -> None:
    _account(service)
    _forgot(client, LOGIN)
    challenge_id, token = _link(email_outbox)

    short = _reset(client, challenge_id, token, "short")
    after_short = service.db.find_challenge(challenge_id)["attempts"]
    with_login = _reset(client, challenge_id, token, "Reader.One-and-more")
    after_login = service.db.find_challenge(challenge_id)["attempts"]
    accepted = _reset(client, challenge_id, token)

    assert (short.status_code, short.json()["code"]) == (422, "password_too_short")
    assert after_short == 0, "the general rule answers before the secret and spends no attempt"
    assert (with_login.status_code, with_login.json()["code"]) == (422, "password_contains_identity")
    assert after_login == 1, "the identity rule answers after the secret is proven and counts one"
    assert accepted.status_code == 200, "the link stayed live"


def test_codes_of_other_purposes_are_not_reset_links(app, client, service, settings, email_outbox, sign_in) -> None:
    account_id = _account(service)
    sign_in_code = issue_challenge(
        service.db, settings, email_outbox, account_id=account_id, purpose=PURPOSE_LOGIN_2FA, destination=ADDRESS
    )
    sign_in_digits = re.search(r"\b(\d{6})\b", email_outbox.sent[-1].body).group(1)
    assert _reset(client, sign_in_code.challenge_id, sign_in_digits).status_code == 401

    admin = TestClient(app)
    sign_in(admin, settings.moderator_login, settings.moderator_password)
    invited = admin.post(
        "/api/admin/accounts", json={"login": "invited.two", "email": "invited.two@example.com", "role": ROLE_MODERATOR}
    ).json()
    invite_digits = re.search(r"\b(\d{6})\b", email_outbox.sent[-1].body).group(1)
    assert _reset(client, invited["challenge_id"], invite_digits).status_code == 401

    registered = client.post(
        "/api/auth/register", json={**CONSENT, "login": "new.person", "email": "new@example.com", "password": NEW_PASSWORD}
    ).json()
    register_digits = re.search(r"\b(\d{6})\b", email_outbox.sent[-1].body).group(1)
    assert _reset(client, registered["challenge_id"], register_digits).status_code == 401

    assert verify_password(OLD_PASSWORD, service.db.find_account(account_id)["password_hash"])


def test_a_reset_link_opens_no_other_door(client, service, email_outbox) -> None:
    account_id = _account(service)
    _forgot(client, LOGIN)
    challenge_id, token = _link(email_outbox)

    for path, body in (
        ("/api/auth/login/verify", {"challenge_id": challenge_id, "code": token}),
        ("/api/auth/register/verify", {"challenge_id": challenge_id, "code": token}),
        ("/api/auth/invite/accept", {**CONSENT, "challenge_id": challenge_id, "code": token, "password": NEW_PASSWORD}),
    ):
        response = client.post(path, json=body)
        assert response.status_code in {401, 422}, path
        assert "set-cookie" not in response.headers, path

    assert verify_password(OLD_PASSWORD, service.db.find_account(account_id)["password_hash"])
    assert _reset(client, challenge_id, token).status_code == 200, "and the link itself still works"


def test_a_link_to_the_previous_address_is_refused(app, client, service, email_outbox) -> None:
    account_id = _account(service)
    _forgot(client, LOGIN)
    challenge_id, token = _link(email_outbox)

    owner = TestClient(app)
    owner.post("/api/auth/login", json={"login": LOGIN, "password": OLD_PASSWORD})
    started = owner.post("/api/security/email/start", json={"email": "moved@example.com"})
    code = re.search(r"\b(\d{6})\b", email_outbox.sent[-1].body).group(1)
    assert owner.post(
        "/api/security/email/verify", json={"challenge_id": started.json()["challenge_id"], "code": code}
    ).status_code == 200

    assert _reset(client, challenge_id, token).status_code == 401
    assert verify_password(OLD_PASSWORD, service.db.find_account(account_id)["password_hash"])
    assert service.db.find_challenge(challenge_id)["consumed_at"] is not None, "the stale link is retired"


def test_the_administrator_is_never_reset_by_link(client, service, settings, email_outbox) -> None:
    admin = service.db.find_account_by_login(settings.moderator_login)
    before = admin["password_hash"]
    forced = issue_challenge(
        service.db,
        settings,
        email_outbox,
        account_id=str(admin["account_id"]),
        purpose=PURPOSE_PASSWORD_RESET,
        destination=str(admin["email"]),
        payload={"login": settings.moderator_login},
        link_base="http://testserver/",
    )
    _challenge_id, token = _link(email_outbox)

    assert _reset(client, forced.challenge_id, token).status_code == 401
    assert service.db.find_account_by_login(settings.moderator_login)["password_hash"] == before
    assert service.db.find_challenge(forced.challenge_id)["consumed_at"] is not None


def test_the_secret_never_reaches_the_journal(client, service, email_outbox) -> None:
    _account(service)
    _forgot(client, LOGIN)
    challenge_id, token = _link(email_outbox)
    _reset(client, challenge_id, "y" * 43)
    _reset(client, challenge_id, token)

    rows = service.db.conn.execute("SELECT * FROM security_events").fetchall()
    assert rows
    for row in rows:
        assert all(token not in str(row[column]) for column in row.keys())
