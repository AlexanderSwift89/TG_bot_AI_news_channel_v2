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


def test_an_empty_reader_domain_does_not_block_a_deployment() -> None:
    """Publishing from the API origin is a supported setup, not a misconfiguration.

    This was a warning, and `app/preflight.py` refuses a deployment on any
    warning -- so it blocked releases of a working configuration, with a message
    claiming the Dzen feed could not be built. Both halves were false: the
    origin falls back to the API domain, whose `/feeds/*` and `/news/*` are
    exempt from `noindex` in `deploy/Caddyfile` for exactly this reason.
    """

    settings = _with_surfaces(public_site_base_url="")

    assert settings.production_warnings() == []
    assert settings.public_base_url == "https://api.ainewsdesk.example"


def test_publications_stay_addressable_without_a_reader_domain() -> None:
    """The claim the old warning made, checked rather than asserted in prose."""

    from app.content_generation import ContentGenerator
    from app.db import Database
    from app.service import AINewsService

    settings = _with_surfaces(
        public_site_base_url="",
        content_provider="local", image_provider="local", source_provider="local",
    )
    service = AINewsService(
        settings, Database(":memory:"), ContentGenerator(settings=settings)
    )

    link = service.surfaces.public_post_url("2026-09-08", "abcdef1234")
    assert link.startswith("https://api.ainewsdesk.example/news/")


def test_a_messenger_reader_url_prefers_the_frontend_origin() -> None:
    """Dzen may live on the API domain; the channel still points at the SPA."""

    from app.content_generation import ContentGenerator
    from app.db import Database
    from app.service import AINewsService

    settings = _with_surfaces(
        public_site_base_url="",
        frontend_base_url="https://ainewsdesk.example",
        content_provider="local",
        image_provider="local",
        source_provider="local",
    )
    service = AINewsService(
        settings, Database(":memory:"), ContentGenerator(settings=settings)
    )

    dzen_link = service.surfaces.public_post_url("2026-09-08", "abcdef1234")
    reader = service.surfaces.reader_post_url("2026-09-08", 42)

    assert dzen_link.startswith("https://api.ainewsdesk.example/news/")
    assert reader == "https://ainewsdesk.example/?week=2026-09-13#post-42"
    assert service.surfaces.site_host() == "ainewsdesk.example"
    assert service.surfaces.reader_digest_url("2026-08-09") == (
        "https://ainewsdesk.example/?week=2026-08-09#digest"
    )


def test_production_refuses_only_when_no_origin_exists_at_all() -> None:
    """The condition the warning should have carried.

    Unreachable in practice -- hardening already demands an https
    `public_api_base_url` when surfaces are on -- but it is the honest form of
    the rule, and it is what makes the fallback and the warning agree.
    """

    settings = _with_surfaces()
    bare = settings.model_copy(
        update={"public_site_base_url": "", "public_api_base_url": ""}
    )

    problems = bare.production_warnings()
    assert any("no public origin" in problem for problem in problems)


def test_the_reader_domain_wins_when_both_are_set() -> None:
    settings = _with_surfaces(
        public_site_base_url="https://ainewsdesk.example",
        public_api_base_url="https://api.ainewsdesk.example",
    )

    assert settings.public_base_url == "https://ainewsdesk.example"


def test_the_key_is_not_the_session_secret(monkeypatch) -> None:
    """Two secrets whose rotation costs are opposite must not share a value.

    Rotating `session_secret` signs everyone out and is routine. Rotating this
    one destroys every stored credential. Nothing in the code couples them, and
    this asserts that stays true.
    """

    settings = _with_surfaces()

    assert settings.surface_secret_key != settings.session_secret
