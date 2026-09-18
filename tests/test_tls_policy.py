from __future__ import annotations

import ssl
from pathlib import Path
from urllib.error import URLError

import pytest

from app import http_client
from app.config import Settings

ROOT = Path(__file__).resolve().parents[1]
CERTS = ROOT / "app" / "certs"


@pytest.fixture(autouse=True)
def restore_policy():
    yield
    http_client.configure_tls(ca_bundle="", credential_insecure_retry=True)


def test_the_credential_retry_is_off_when_the_policy_says_so(monkeypatch) -> None:
    """MAX and GigaChat consult the process policy; with the root installed the
    operator turns the unverified fallback off and those calls fail closed."""

    calls: list[bool] = []

    def fake_urlopen(req, timeout=None, context=None):
        calls.append(context.check_hostname)
        raise URLError(ssl.SSLCertVerificationError("CERTIFICATE_VERIFY_FAILED"))

    monkeypatch.setattr(http_client, "urlopen", fake_urlopen)
    http_client.configure_tls(credential_insecure_retry=False)
    assert http_client.credential_insecure_retry_allowed() is False
    with pytest.raises(URLError):
        http_client.get_json(
            "https://platform-api2.max.ru/me",
            allow_insecure_retry=http_client.credential_insecure_retry_allowed(),
        )
    assert calls == [True], "one verified attempt, no unverified retry"


def test_an_extra_ca_bundle_is_loaded_next_to_the_system_store(monkeypatch, tmp_path) -> None:
    loaded: list[str] = []

    class FakeContext:
        check_hostname = True

        def load_verify_locations(self, cafile=None, capath=None, cadata=None):
            loaded.append(cafile)

    monkeypatch.setattr(ssl, "create_default_context", lambda: FakeContext())
    bundle = tmp_path / "root.crt"
    bundle.write_text("-- not read here --", encoding="utf-8")
    http_client.configure_tls(ca_bundle=str(bundle))
    context = http_client._default_context()
    assert isinstance(context, FakeContext)
    assert loaded == [str(bundle)]


def test_the_unverified_fallback_is_a_notice_not_a_deployment_blocker() -> None:
    """Preflight refuses a release on `production_warnings`; the TLS compromise
    is logged instead, because every current release runs with it."""
    settings = Settings(
        app_env="production",
        sqlite_path=":memory:",
        cors_allow_origins=["https://ainewsdesk.example"],
        moderator_password_hash=f"pbkdf2_sha256$390000$salt${'0' * 64}",
        moderator_token="production-operations-token",
        moderator_password="a-real-production-password",
        session_secret="a-production-session-secret-over-32-characters",
        session_cookie_secure=True,
        trusted_proxy_ips=["10.0.0.0/8"],
        smtp_host="postbox.cloud.yandex.net",
        smtp_from="desk@ainewsdesk.example",
        frontend_base_url="https://ainewsdesk.example",
        scheduler_enabled=True,
        admin_email="desk-admin@ainewsdesk.example",
    )
    assert settings.tls_notice() and "tls_insecure_retry" in settings.tls_notice()
    assert settings.production_warnings() == []
    quiet = settings.model_copy(update={"tls_insecure_retry": False})
    assert quiet.tls_notice() is None


def test_every_certificate_in_app_certs_is_a_self_signed_ca() -> None:
    """The Dockerfile copies app/certs/*.crt into the OS trust store. Anything
    that is not a self-signed CA there would either fail update-ca-certificates
    or, worse, quietly trust a leaf. There may be none yet; the check is on what
    is present."""

    from cryptography import x509
    from cryptography.x509.oid import ExtensionOID

    for pem in sorted(CERTS.glob("*.crt")):
        cert = x509.load_pem_x509_certificate(pem.read_bytes())
        assert cert.issuer == cert.subject, pem.name
        basic = cert.extensions.get_extension_for_oid(ExtensionOID.BASIC_CONSTRAINTS).value
        assert basic.ca is True, pem.name
