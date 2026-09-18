"""What a production configuration must refuse, and what it must only report.

`app/main.py` builds `Settings` at import, so every rule in this file decides
whether a container starts at all. A rule that refuses is therefore not free:
it is the difference between a service that is degraded and a service that is
gone, and the second one is also much harder to diagnose -- the process dies
before uvicorn binds, so the deployment sees only an unhealthy container.

That happened. `scheduler_enabled` was enforced as a refusal and the release
never came up; the log said `container signal-desk-api-1 is unhealthy` and
nothing else. The split asserted here is the fix: safety refuses, policy
reports, and `app.preflight` turns the reports back into a hard failure at the
one moment where failing is free -- before the running container is replaced.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.preflight import check, main


def production_settings(**overrides) -> Settings:
    """A production configuration that is complete and acceptable."""

    values = dict(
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
    values.update(overrides)
    return Settings(**values)


def test_a_complete_production_configuration_is_accepted() -> None:
    assert production_settings().app_env == "production"
    assert production_settings().production_warnings() == []


# --- Safety: these must refuse, because starting is worse than not starting ---


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"moderator_password_hash": ""}, "moderator_password_hash must be configured"),
        ({"moderator_token": "change-me-token"}, "moderator_token must be changed"),
        ({"moderator_password": "stage1-demo"}, "moderator_password must be changed"),
        ({"moderator_bootstrap_reset": True}, "moderator_bootstrap_reset must be false"),
        ({"admin_email": "admin@example.com"}, "admin_email must be set"),
        ({"trusted_proxy_ips": []}, "trusted_proxy_ips must list the reverse proxy"),
        ({"smtp_host": "", "smtp_from": ""}, "an SMTP transport must be configured"),
        ({"frontend_base_url": "http://ainewsdesk.example"}, "must be an https origin"),
        ({"session_cookie_secure": False}, "session_cookie_secure must be true"),
        ({"cors_allow_origins": []}, "cors_allow_origins must contain"),
        ({"cors_allow_origins": ["*"]}, "cannot contain '\\*'"),
        ({"cors_allow_origins": ["http://ainewsdesk.example"]}, "must use HTTPS"),
    ],
)
def test_an_unsafe_production_setting_refuses_to_start(overrides, message) -> None:
    with pytest.raises(ValidationError, match=message):
        production_settings(**overrides)


def test_a_short_session_secret_is_refused() -> None:
    with pytest.raises(ValidationError, match="at least 32 characters"):
        production_settings(session_secret="too-short-for-production")


# --- Policy: this must report, because refusing costs an outage ---


def test_the_scheduler_being_off_does_not_stop_production_starting() -> None:
    """The regression this file exists for.

    An instance with the scheduler off is idle, which is bad. An instance that
    refuses to boot is absent, which is worse, and it takes the automatic
    rollback with it: the deployment cannot tell the two apart from outside.
    """

    settings = production_settings(scheduler_enabled=False)

    assert settings.app_env == "production"
    warnings = settings.production_warnings()
    assert len(warnings) == 1
    assert "scheduler_enabled is false in production" in warnings[0]


def test_the_scheduler_being_off_outside_production_is_not_even_reported() -> None:
    assert Settings(sqlite_path=":memory:", scheduler_enabled=False).production_warnings() == []


# --- Preflight: the deployment's own gate ---


def test_preflight_accepts_a_good_configuration(monkeypatch) -> None:
    monkeypatch.setattr("app.preflight.Settings", lambda: production_settings())

    assert check() == []
    assert main() == 0


def test_preflight_rejects_a_configuration_the_image_would_die_on(monkeypatch) -> None:
    """A missing required setting must be a deployment failure, not an outage.

    This is the case that produced an unhealthy container with no message: the
    image required something the deployed `.env` did not have, and found out
    after it had already replaced the release that worked.
    """

    def _raise() -> Settings:
        return production_settings(trusted_proxy_ips=[])

    monkeypatch.setattr("app.preflight.Settings", _raise)

    problems = check()

    assert problems, "a configuration that cannot build Settings must be reported"
    assert any("trusted_proxy_ips" in problem for problem in problems)
    assert main() == 1


def test_preflight_rejects_a_release_whose_scheduler_would_be_off(monkeypatch) -> None:
    """Reported at runtime, refused at deploy time -- the same condition.

    Nothing is lost by being strict here: the previous release is still serving,
    so the operator gets the message and production keeps running.
    """

    monkeypatch.setattr(
        "app.preflight.Settings", lambda: production_settings(scheduler_enabled=False)
    )

    assert any("scheduler_enabled" in problem for problem in check())
    assert main() == 1


def test_preflight_reports_a_production_rule_without_pydantic_scaffolding(monkeypatch) -> None:
    """The operator reads this on a deploy log; it has to say what to fix.

    Production rules live in a `model_validator`, so pydantic gives them an
    empty `loc` and a `Value error, ` prefix. Rendered naively that becomes
    `: Value error, ...` -- a leading colon and a phrase that says nothing.
    """

    monkeypatch.setattr(
        "app.preflight.Settings", lambda: production_settings(moderator_password_hash="")
    )

    problems = check()

    assert problems == ["moderator_password_hash must be configured in production"]


def test_preflight_names_the_field_of_a_field_level_error(monkeypatch) -> None:
    """A constraint on one field does not repeat its own name in the message."""

    monkeypatch.setattr(
        "app.preflight.Settings", lambda: production_settings(yandex_art_prompt_max_chars=50)
    )

    problems = check()

    assert problems
    assert problems[0].startswith("yandex_art_prompt_max_chars: ")
