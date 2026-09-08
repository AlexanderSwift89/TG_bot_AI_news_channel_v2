"""What a production configuration with surfaces switched on must refuse.

The split this file lives by is the one `tests/test_production_config.py` sets
out: a rule that *refuses* costs an outage, so it has to be reserved for
configurations that are unsafe rather than merely unhelpful. Both kinds appear
below, on the correct side of that line.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.surface_secrets import generate_key
from test_production_config import production_settings


def _with_surfaces(**overrides):
    values = {
        "surfaces_enabled": True,
        "surface_secret_key": generate_key(),
        "public_api_base_url": "https://api.ainewsdesk.example",
        "public_site_base_url": "https://ainewsdesk.example",
    }
    values.update(overrides)
    return production_settings(**values)


def test_a_complete_surface_configuration_is_accepted() -> None:
    settings = _with_surfaces()

    assert settings.surfaces_enabled is True
    assert settings.production_warnings() == []


def test_surfaces_stay_off_by_default() -> None:
    """An installation that configured nothing must behave as it always did."""

    assert production_settings().surfaces_enabled is False
    # And the absent key is not a problem while nothing uses it.
    assert production_settings().production_warnings() == []


def test_production_refuses_to_start_without_a_key() -> None:
    """There is nowhere safe to put a bot token without one.

    Refused at startup rather than at the moment a moderator saves the form:
    this is the only point where failing costs nothing that has been written
    down yet.
    """

    with pytest.raises(ValidationError, match="surface_secret_key is required"):
        _with_surfaces(surface_secret_key="")


@pytest.mark.parametrize(
    "key, expected",
    [
        ("!!! not base64 !!!", "valid base64"),
        ("c2hvcnQ=", "32 bytes"),
    ],
)
def test_production_refuses_a_malformed_key(key: str, expected: str) -> None:
    with pytest.raises(ValidationError, match=expected):
        _with_surfaces(surface_secret_key=key)


def test_production_requires_an_https_api_origin() -> None:
    """Telegram fetches the cover by URL and Dzen fetches the enclosure."""

    with pytest.raises(ValidationError, match="public_api_base_url must be an https origin"):
        _with_surfaces(public_api_base_url="http://api.ainewsdesk.example")


def test_a_missing_public_site_is_reported_rather_than_refused() -> None:
    """Degraded, not dangerous -- so it warns.

    Publication still works without it; the posts simply carry no link back and
    the Dzen feed cannot be built. `app/preflight.py` turns this into a failed
    deployment before the running container is replaced, which is where failing
    is free.
    """

    settings = _with_surfaces(public_site_base_url="")

    problems = settings.production_warnings()
    assert any("public_site_base_url" in problem for problem in problems)


def test_the_key_is_not_the_session_secret(monkeypatch) -> None:
    """Two secrets whose rotation costs are opposite must not share a value.

    Rotating `session_secret` signs everyone out and is routine. Rotating this
    one destroys every stored credential. Nothing in the code couples them, and
    this asserts that stays true.
    """

    settings = _with_surfaces()

    assert settings.surface_secret_key != settings.session_secret
