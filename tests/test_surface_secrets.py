"""What sealing surface credentials must guarantee.

A bot token is written into SQLite, and SQLite is copied to a backup file on the
same disk fourteen times over and pulled off the machine by hand. Every property
asserted here is about what a person holding one of those copies can do with it.
"""

from __future__ import annotations

import pytest

from app.surface_secrets import (
    KEY_BYTES,
    SurfaceSecretError,
    generate_key,
    key_problem,
    seal,
    secret_hint,
    unseal,
)


def test_a_sealed_credential_comes_back_unchanged() -> None:
    key = generate_key()
    secrets = {"bot_token": "123456789:AAF-abcdefghijklmnop", "chat_id": "@channel"}

    blob = seal(secrets, key_material=key, surface_id="s-1", kind="telegram")

    assert unseal(blob, key_material=key, surface_id="s-1", kind="telegram") == secrets


def test_the_token_is_not_readable_in_the_stored_bytes() -> None:
    """The whole point: a copy of the database is not a copy of the token."""

    key = generate_key()
    blob = seal({"bot_token": "123456789:SECRET"}, key_material=key, surface_id="s-1", kind="telegram")

    assert b"SECRET" not in blob
    assert b"bot_token" not in blob


def test_a_ciphertext_cannot_be_moved_to_another_surface() -> None:
    """The associated data is what stops a row swap from being a credential swap.

    Without it, pasting one row's ciphertext into another would decrypt cleanly
    and quietly make a second surface publish with the first one's token.
    """

    key = generate_key()
    blob = seal({"bot_token": "t"}, key_material=key, surface_id="s-1", kind="telegram")

    with pytest.raises(SurfaceSecretError):
        unseal(blob, key_material=key, surface_id="s-2", kind="telegram")
    with pytest.raises(SurfaceSecretError):
        unseal(blob, key_material=key, surface_id="s-1", kind="dzen")


def test_a_rotated_key_reports_itself_instead_of_returning_nonsense() -> None:
    blob = seal({"bot_token": "t"}, key_material=generate_key(), surface_id="s-1", kind="telegram")

    with pytest.raises(SurfaceSecretError, match="SURFACE_SECRET_KEY"):
        unseal(blob, key_material=generate_key(), surface_id="s-1", kind="telegram")


@pytest.mark.parametrize(
    "key, expected",
    [
        ("", "not set"),
        ("!!!not base64!!!", "base64"),
        ("c2hvcnQ=", f"{KEY_BYTES} bytes"),
    ],
)
def test_a_bad_key_says_which_way_it_is_bad(key: str, expected: str) -> None:
    with pytest.raises(SurfaceSecretError, match=expected):
        seal({"a": "b"}, key_material=key, surface_id="s-1", kind="telegram")


def test_a_truncated_row_is_reported_rather_than_decrypted() -> None:
    key = generate_key()
    blob = seal({"bot_token": "t"}, key_material=key, surface_id="s-1", kind="telegram")

    with pytest.raises(SurfaceSecretError):
        unseal(blob[:8], key_material=key, surface_id="s-1", kind="telegram")


def test_the_module_prints_a_usable_key_when_run_as_a_command(capsys) -> None:
    """`python -m app.surface_secrets` is the documented way to produce one.

    A command rather than a `python -c` one-liner in the documentation: a
    one-liner that imports `app` picks up whichever copy is first on the path,
    and a stale one installed in site-packages has no `surface_secrets` at all.
    """

    from app.surface_secrets import _main

    _main()

    printed = capsys.readouterr().out.strip()
    assert key_problem(printed) == "", printed
    # And it is a fresh key each time, not a constant baked into the module.
    _main()
    assert capsys.readouterr().out.strip() != printed


def test_key_problem_names_the_fault_without_raising() -> None:
    """Asked before a credential is typed, so it reports rather than raises."""

    assert key_problem(generate_key()) == ""
    assert "not set" in key_problem("")
    assert "base64" in key_problem("!!!")
    assert f"{KEY_BYTES} bytes" in key_problem("c2hvcnQ=")


def test_the_hint_identifies_a_token_without_being_one() -> None:
    assert secret_hint("123456789:AAF-abcdefgh") == "...efgh"
    # A short value gives up nothing at all rather than most of itself.
    assert secret_hint("short") == "*****"
    assert secret_hint("") == ""
