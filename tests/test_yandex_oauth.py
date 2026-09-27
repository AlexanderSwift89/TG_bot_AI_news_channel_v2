from __future__ import annotations

import base64
import hashlib
import json
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.config import Settings
from app.moderation_api import build_app
from app.security_audit import EVENT_IDENTITY_LINKED, EVENT_OAUTH_DENIED
from app.yandex_oauth import (
    YandexOAuthError,
    authorize_url,
    challenge_from,
    exchange_code,
    fetch_identity,
    new_verifier,
)

SUBJECT = "1234567890"
FRONTEND = "https://ainewsdesk.example"


@pytest.fixture()
def oauth_settings(settings) -> Settings:
    settings.yandex_oauth_enabled = True
    settings.yandex_oauth_client_id = "client-id"
    settings.yandex_oauth_client_secret = "client-secret"
    settings.yandex_oauth_redirect_uri = "https://api.ainewsdesk.example/api/auth/yandex/callback"
    settings.frontend_base_url = FRONTEND
    settings.cors_allow_origins = [FRONTEND]
    return settings


@pytest.fixture()
def yandex(monkeypatch):
    """Stub the two outbound calls at the transport seam. No network."""

    state = {"token_calls": [], "identity": {"id": SUBJECT, "login": "ivan", "default_email": "ivan@ya.ru"}}

    def fake_post_bytes(url, data, headers=None, timeout=30, allow_insecure_retry=True):
        state["token_calls"].append(
            {"url": url, "body": data.decode("utf-8"), "insecure": allow_insecure_retry}
        )
        return json.dumps({"access_token": "an-access-token"}).encode("utf-8")

    def fake_get_json(url, headers=None, timeout=20, allow_insecure_retry=True):
        state["identity_headers"] = headers
        state["identity_insecure"] = allow_insecure_retry
        return state["identity"]

    monkeypatch.setattr("app.yandex_oauth.post_bytes", fake_post_bytes)
    monkeypatch.setattr("app.yandex_oauth.get_json", fake_get_json)
    return state


def _client(oauth_settings, service) -> TestClient:
    # `follow_redirects=False` so the 303 back to the console can be inspected.
    return TestClient(build_app(settings=oauth_settings, service=service), follow_redirects=False)


def _start(client: TestClient, mode: str = "login") -> str:
    response = client.get(
        "/api/auth/yandex/start", params={"mode": mode, "redirect_to": FRONTEND}
    )
    assert response.status_code == 200
    return parse_qs(urlsplit(response.json()["authorize_url"]).query)["state"][0]


def _sign_in_with_password(client: TestClient, settings, sign_in) -> None:
    sign_in(client, settings.moderator_login, settings.moderator_password)


# --- the module on its own ---------------------------------------------------


def test_the_authorize_url_carries_pkce_and_scope(oauth_settings) -> None:
    verifier = new_verifier()
    url = authorize_url(oauth_settings, "a-state", challenge_from(verifier))
    query = parse_qs(urlsplit(url).query)

    assert query["response_type"] == ["code"]
    assert query["client_id"] == ["client-id"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["scope"] == ["login:info login:email"]
    assert query["state"] == ["a-state"]
    # The challenge is the SHA-256 of the verifier, base64url without padding.
    expected = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("ascii")).digest()
    ).decode("ascii").rstrip("=")
    assert query["code_challenge"] == [expected]
    assert "=" not in query["code_challenge"][0]


def test_the_token_exchange_is_form_encoded_and_tls_strict(oauth_settings, yandex) -> None:
    token = exchange_code(oauth_settings, "the-code", "the-verifier")

    assert token == "an-access-token"
    call = yandex["token_calls"][0]
    # The endpoint takes form encoding, not JSON, so `post_json` cannot be used.
    assert "grant_type=authorization_code" in call["body"]
    assert "code_verifier=the-verifier" in call["body"]
    # An MITM against this call would hand over the authorization code and the
    # client secret, so the insecure-certificate retry must be refused.
    assert call["insecure"] is False


def test_the_identity_lookup_is_also_tls_strict(oauth_settings, yandex) -> None:
    identity = fetch_identity(oauth_settings, "an-access-token")

    assert identity.subject == SUBJECT
    assert identity.login == "ivan"
    assert yandex["identity_headers"]["Authorization"] == "OAuth an-access-token"
    assert yandex["identity_insecure"] is False


def test_a_provider_error_never_carries_its_body(oauth_settings, monkeypatch) -> None:
    def explode(*_args, **_kwargs):
        raise RuntimeError("500 body quoting client_secret=client-secret")

    monkeypatch.setattr("app.yandex_oauth.post_bytes", explode)

    with pytest.raises(YandexOAuthError) as raised:
        exchange_code(oauth_settings, "code", "verifier")

    assert str(raised.value) == "token_exchange_failed"
    assert "client-secret" not in str(raised.value)


def test_a_response_without_a_subject_is_refused(oauth_settings, yandex) -> None:
    yandex["identity"] = {"login": "ivan"}

    with pytest.raises(YandexOAuthError, match="subject_missing"):
        fetch_identity(oauth_settings, "an-access-token")


# --- the flow through the API ------------------------------------------------


def test_the_start_endpoint_returns_a_url_rather_than_redirecting(
    oauth_settings, service
) -> None:
    client = _client(oauth_settings, service)

    response = client.get("/api/auth/yandex/start", params={"redirect_to": FRONTEND})

    # A 302 would be swallowed by `fetch` into an opaque response the console
    # cannot navigate from.
    assert response.status_code == 200
    assert response.json()["authorize_url"].startswith("https://oauth.yandex.ru/authorize?")


def test_an_unregistered_redirect_target_is_refused(oauth_settings, service) -> None:
    client = _client(oauth_settings, service)

    response = client.get(
        "/api/auth/yandex/start", params={"redirect_to": "https://attacker.example"}
    )

    # Validated at the start of the handshake, so the callback never reads a
    # destination out of its own query string.
    assert response.status_code == 422


def test_sign_in_is_refused_when_the_provider_is_off(settings, service) -> None:
    client = TestClient(build_app(settings=settings, service=service))

    assert client.get("/api/auth/yandex/start").status_code == 503
    assert client.get("/api/auth/yandex/callback", params={"code": "c", "state": "s"}).status_code == 503


def test_an_unlinked_yandex_account_is_never_provisioned(
    oauth_settings, service, yandex
) -> None:
    client = _client(oauth_settings, service)
    state = _start(client)
    accounts_before = len(service.db.list_accounts())

    response = client.get("/api/auth/yandex/callback", params={"code": "the-code", "state": state})

    assert response.status_code == 303
    # The outcome travels in the fragment, which never reaches a server log.
    assert response.headers["location"] == f"{FRONTEND}#auth=yandex_not_linked"
    assert "set-cookie" not in response.headers
    assert len(service.db.list_accounts()) == accounts_before

    rows, total = service.db.list_security_events(limit=5, event_type=EVENT_OAUTH_DENIED)
    assert total == 1
    assert rows[0]["reason"] == "identity_not_linked"
    assert json.loads(rows[0]["payload_json"])["yandex_subject"] == SUBJECT


def test_a_linked_account_signs_in(oauth_settings, service, yandex) -> None:
    account_id = service.db.list_accounts()[0]["account_id"]
    service.db.insert_identity(account_id, "yandex", SUBJECT, login_hint="ivan")
    client = _client(oauth_settings, service)
    state = _start(client)

    response = client.get("/api/auth/yandex/callback", params={"code": "the-code", "state": state})

    assert response.status_code == 303
    assert response.headers["location"] == f"{FRONTEND}#auth=ok"
    assert "set-cookie" in response.headers

    session = client.get("/api/auth/session").json()
    assert session["authenticated"] is True
    assert session["auth_method"] == "yandex"


def test_a_state_cannot_be_replayed(oauth_settings, service, yandex) -> None:
    account_id = service.db.list_accounts()[0]["account_id"]
    service.db.insert_identity(account_id, "yandex", SUBJECT)
    client = _client(oauth_settings, service)
    state = _start(client)

    first = client.get("/api/auth/yandex/callback", params={"code": "the-code", "state": state})
    second = client.get("/api/auth/yandex/callback", params={"code": "the-code", "state": state})

    assert first.status_code == 303
    # Read and deleted in one step, so a replayed callback finds nothing.
    assert second.status_code == 400


def test_an_unknown_state_is_refused(oauth_settings, service, yandex) -> None:
    client = _client(oauth_settings, service)

    response = client.get("/api/auth/yandex/callback", params={"code": "c", "state": "invented"})

    assert response.status_code == 400


def test_a_refusal_at_yandex_comes_back_as_denied(oauth_settings, service, yandex) -> None:
    client = _client(oauth_settings, service)
    state = _start(client)

    response = client.get(
        "/api/auth/yandex/callback", params={"error": "access_denied", "state": state}
    )

    assert response.headers["location"] == f"{FRONTEND}#auth=denied"


def test_a_disabled_account_cannot_sign_in_through_yandex(
    oauth_settings, service, yandex
) -> None:
    account_id = service.db.list_accounts()[0]["account_id"]
    service.db.insert_identity(account_id, "yandex", SUBJECT)
    service.db.update_account(account_id, status="disabled")
    client = _client(oauth_settings, service)
    state = _start(client)

    response = client.get("/api/auth/yandex/callback", params={"code": "the-code", "state": state})

    assert response.headers["location"] == f"{FRONTEND}#auth=yandex_not_linked"
    assert "set-cookie" not in response.headers


# --- linking and unlinking ---------------------------------------------------


def test_linking_requires_a_session(oauth_settings, service) -> None:
    client = _client(oauth_settings, service)

    assert client.get("/api/auth/yandex/start", params={"mode": "link"}).status_code == 401


def test_an_authenticated_moderator_links_their_identity(oauth_settings, service, yandex, sign_in) -> None:
    client = _client(oauth_settings, service)
    _sign_in_with_password(client, oauth_settings, sign_in)
    state = _start(client, mode="link")

    response = client.get("/api/auth/yandex/callback", params={"code": "the-code", "state": state})

    assert response.headers["location"] == f"{FRONTEND}#auth=linked"
    account_id = service.db.list_accounts()[0]["account_id"]
    identities = service.db.list_identities(account_id)
    assert len(identities) == 1
    assert identities[0]["subject"] == SUBJECT
    # The login is a display snapshot only; matching goes by the immutable id.
    assert identities[0]["login_hint"] == "ivan"

    rows, total = service.db.list_security_events(limit=5, event_type=EVENT_IDENTITY_LINKED)
    assert total == 1


def test_a_link_started_before_the_password_changed_is_refused(
    oauth_settings, service, yandex, sign_in
) -> None:
    # A handshake started under the old password belongs to whoever held it,
    # possibly the reason for the change. A reset deletes the parked handshakes
    # as well; this guard covers any handshake that outlives a change anyway.
    from app.time_utils import utc_now_naive

    client = _client(oauth_settings, service)
    _sign_in_with_password(client, oauth_settings, sign_in)
    state = _start(client, mode="link")
    account_id = service.db.list_accounts()[0]["account_id"]
    service.db.update_account(account_id, password_changed_at=utc_now_naive().isoformat())

    response = client.get("/api/auth/yandex/callback", params={"code": "the-code", "state": state})

    assert response.headers["location"] == f"{FRONTEND}#auth=error"
    assert service.db.list_identities(account_id) == []
    rows, _total = service.db.list_security_events(limit=5, event_type=EVENT_OAUTH_DENIED)
    assert [row["reason"] for row in rows] == ["state_predates_password_change"]


def test_one_yandex_account_cannot_serve_two_moderators(oauth_settings, service, yandex, sign_in) -> None:
    other_id = new_account_id()
    service.db.insert_account(
        account_id=other_id,
        login="editor.one",
        role=ROLE_MODERATOR,
        password_hash=hash_password("another-good-password"),
    )
    service.db.insert_identity(other_id, "yandex", SUBJECT)

    client = _client(oauth_settings, service)
    _sign_in_with_password(client, oauth_settings, sign_in)
    state = _start(client, mode="link")

    response = client.get("/api/auth/yandex/callback", params={"code": "the-code", "state": state})

    assert response.headers["location"] == f"{FRONTEND}#auth=yandex_taken"
    assert len(service.db.list_identities(service.db.list_accounts()[0]["account_id"])) == 0


def test_unlinking_asks_for_the_password(oauth_settings, service, sign_in) -> None:
    account_id = service.db.list_accounts()[0]["account_id"]
    service.db.insert_identity(account_id, "yandex", SUBJECT)
    client = _client(oauth_settings, service)
    _sign_in_with_password(client, oauth_settings, sign_in)

    refused = client.post(
        "/api/security/yandex/unlink", json={"current_password": "not-the-password"}
    )
    assert refused.status_code == 401
    assert len(service.db.list_identities(account_id)) == 1

    accepted = client.post(
        "/api/security/yandex/unlink",
        json={"current_password": oauth_settings.moderator_password},
    )
    assert accepted.status_code == 200
    assert service.db.list_identities(account_id) == []


def test_unlinking_without_a_link_is_a_404(oauth_settings, service, sign_in) -> None:
    client = _client(oauth_settings, service)
    _sign_in_with_password(client, oauth_settings, sign_in)

    response = client.post(
        "/api/security/yandex/unlink",
        json={"current_password": oauth_settings.moderator_password},
    )

    assert response.status_code == 404


def test_the_account_card_lists_linked_identities(oauth_settings, service, sign_in) -> None:
    account_id = service.db.list_accounts()[0]["account_id"]
    service.db.insert_identity(account_id, "yandex", SUBJECT, login_hint="ivan")
    client = _client(oauth_settings, service)
    _sign_in_with_password(client, oauth_settings, sign_in)

    payload = client.get("/api/security/account").json()

    assert payload["identities"] == [
        {
            "provider": "yandex",
            "login_hint": "ivan",
            "linked_at": payload["identities"][0]["linked_at"],
            "last_login_at": None,
        }
    ]


def test_the_console_learns_whether_yandex_is_available(oauth_settings, service) -> None:
    client = _client(oauth_settings, service)

    body = client.get("/runtime-config.js").text

    # Without this the sign-in button never renders on the REG.RU artifact.
    assert '"yandexLoginEnabled": true' in body


def test_expired_handshakes_are_swept_up(oauth_settings, service) -> None:
    from datetime import timedelta

    from app.security_audit import purge_if_due
    from app.time_utils import utc_now_naive

    service.db.insert_oauth_state(
        state="stale",
        provider="yandex",
        mode="login",
        code_verifier="a-live-secret-until-it-expires",
        redirect_to=FRONTEND,
        expires_at=(utc_now_naive() - timedelta(hours=1)).isoformat(),
    )

    result = purge_if_due(service.db, oauth_settings)

    assert result is not None
    assert result["oauth_states"] == 1
