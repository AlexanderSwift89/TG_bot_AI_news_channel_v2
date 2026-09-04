"""Yandex ID sign-in: Authorization Code with PKCE.

The only OAuth in the service so far is outbound client-credentials to GigaChat,
which has no callback. This is the first inbound flow, so it carries the risks a
callback brings: a forged callback, a replayed one, and an open redirect.

Three decisions handle those, and none of them live in this module by accident:

- **`state` is single-use and stored server-side**, so a replayed callback finds
  nothing. It also carries the redirect target, which is validated when the
  handshake *starts*; the callback therefore never reads a destination out of its
  own query string, which is what makes an open redirect structurally impossible.
- **PKCE** means an intercepted authorization code cannot be exchanged without
  the verifier, which never leaves the service.
- **TLS verification is mandatory here.** `app.http_client` retries an untrusted
  certificate without verification, which is a reasonable trade for a news feed
  and an unacceptable one for a request carrying a client secret -- so every call
  below passes `allow_insecure_retry=False`.

Matching an account is deliberately not this module's job: it only turns a code
into an identity. Deciding whether that identity may sign in is an allowlist
question, and it is answered against the database by the caller.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
from dataclasses import dataclass
from urllib.parse import urlencode

from app.config import Settings
from app.http_client import get_json, post_bytes, short_error

PROVIDER_YANDEX = "yandex"

MODE_LOGIN = "login"
MODE_LINK = "link"
MODES: tuple[str, ...] = (MODE_LOGIN, MODE_LINK)

_VERIFIER_BYTES = 64
_STATE_BYTES = 32


class YandexOAuthError(RuntimeError):
    """The handshake failed. Carries a short reason, never a provider body."""


@dataclass(slots=True)
class YandexIdentity:
    subject: str
    login: str
    email: str
    display_name: str


def new_verifier() -> str:
    return secrets.token_urlsafe(_VERIFIER_BYTES)


def new_state() -> str:
    return secrets.token_urlsafe(_STATE_BYTES)


def challenge_from(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def authorize_url(settings: Settings, state: str, code_challenge: str) -> str:
    query = urlencode(
        {
            "response_type": "code",
            "client_id": settings.yandex_oauth_client_id,
            "redirect_uri": settings.yandex_oauth_redirect_uri,
            "scope": settings.yandex_oauth_scope,
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
    )
    return f"{settings.yandex_oauth_authorize_url}?{query}"


def exchange_code(settings: Settings, code: str, code_verifier: str) -> str:
    """Trade an authorization code for an access token.

    The token endpoint takes form encoding, not JSON, so this cannot go through
    `http_client.post_json`.
    """

    body = urlencode(
        {
            "grant_type": "authorization_code",
            "code": code,
            "client_id": settings.yandex_oauth_client_id,
            "client_secret": settings.yandex_oauth_client_secret,
            "redirect_uri": settings.yandex_oauth_redirect_uri,
            "code_verifier": code_verifier,
        }
    ).encode("utf-8")

    try:
        raw = post_bytes(
            settings.yandex_oauth_token_url,
            body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
            timeout=20,
            allow_insecure_retry=False,
        )
        payload = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        # `short_error` embeds up to 180 characters of the response body, which
        # for this endpoint can quote the client secret back. It is deliberately
        # not propagated: the caller writes this reason into the audit journal.
        del exc
        raise YandexOAuthError("token_exchange_failed") from None

    token = payload.get("access_token") if isinstance(payload, dict) else None
    if not token or not isinstance(token, str):
        raise YandexOAuthError("token_missing")
    return token


def fetch_identity(settings: Settings, access_token: str) -> YandexIdentity:
    """Read the account behind a token.

    Only `id` is used for matching. `login` and `default_email` are snapshots for
    display: a Yandex login can be released and re-registered by someone else, so
    treating it as an identifier would eventually admit the wrong person.
    """

    try:
        payload = get_json(
            settings.yandex_oauth_userinfo_url,
            headers={"Authorization": f"OAuth {access_token}", "Accept": "application/json"},
            timeout=20,
            allow_insecure_retry=False,
        )
    except Exception:
        raise YandexOAuthError("userinfo_failed") from None

    subject = str(payload.get("id") or "").strip()
    if not subject:
        raise YandexOAuthError("subject_missing")
    return YandexIdentity(
        subject=subject,
        login=str(payload.get("login") or ""),
        email=str(payload.get("default_email") or ""),
        display_name=str(payload.get("real_name") or payload.get("display_name") or ""),
    )


def describe_transport_error(exc: BaseException) -> str:
    """A one-line, secret-free summary for the journal."""

    return short_error(exc).split("|", 1)[0].strip()[:120]
