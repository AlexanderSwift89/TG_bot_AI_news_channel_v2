""".env.lab: parsed without leaking a value into repr, str, errors or logs; production files refused."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from scripts.discovery_lab import PACKAGE_DIR
from scripts.discovery_lab.env import (
    LAB_SETTINGS,
    LAB_VARIABLES,
    SECRET_VARIABLES,
    load_lab_env,
    parse_env_text,
)
from scripts.discovery_lab.errors import LabConfigError, MissingLabCredentials

YC_KEY = "AQVN-lab-key-0123456789"
DEEPSEEK_KEY = "sk-lab-deepseek-abcdef012345"
GIGACHAT_KEY = "Z2lnYS1sYWI6c2VjcmV0K2tleS8xMjM0NTY="


def write_env(directory: Path, text: str, name: str = ".env.lab") -> Path:
    path = directory / name
    path.write_bytes(text.encode("utf-8"))
    return path


@pytest.fixture()
def full_env(tmp_path: Path):
    path = write_env(
        tmp_path,
        "# lab keys\n"
        "YC_LAB_FOLDER_ID=b1g-lab-folder\n"
        f"YC_LAB_API_KEY={YC_KEY}\n"
        f"export DEEPSEEK_LAB_API_KEY='{DEEPSEEK_KEY}'\n"
        f'GIGACHAT_LAB_AUTH_KEY="{GIGACHAT_KEY}"\n'
        "GIGACHAT_LAB_SCOPE=GIGACHAT_API_PERS  # personal\n"
        "\n"
        "GNEWS_LAB_API_KEY=\n",
    )
    return load_lab_env(path, environ={})


def test_parsing_tolerates_comments_quotes_and_export() -> None:
    values = parse_env_text("# c\n\nexport A='x y'\nB=\"q\"\nC=plain # tail\nD=\n")
    assert values == {"A": "x y", "B": "q", "C": "plain", "D": ""}


def test_a_malformed_line_is_named_by_number_not_by_content() -> None:
    with pytest.raises(LabConfigError) as error:
        parse_env_text(f"YC_LAB_FOLDER_ID=x\nDEEPSEEK_LAB_API_KEY {DEEPSEEK_KEY}\n")
    assert "line 2" in str(error.value)
    assert DEEPSEEK_KEY not in str(error.value)


def test_values_never_appear_in_repr_str_or_logs(full_env, caplog: pytest.LogCaptureFixture) -> None:
    secret = full_env.secret("DEEPSEEK_LAB_API_KEY")
    assert secret is not None and secret.reveal() == DEEPSEEK_KEY
    rendered = [repr(full_env), str(full_env), repr(secret), str(secret), f"{secret}", f"{full_env!r}"]
    with caplog.at_level(logging.INFO):
        logging.getLogger("discovery_lab.test").info("env %s, secret %s, %r", full_env, secret, secret)
    rendered.append(caplog.text)
    for text in rendered:
        for value in (YC_KEY, DEEPSEEK_KEY, GIGACHAT_KEY):
            assert value not in text
    assert "DEEPSEEK_LAB_API_KEY" in repr(full_env) and "***" in repr(secret)


def test_require_names_what_is_missing_and_nothing_else(full_env) -> None:
    full_env.require(["YC_LAB_FOLDER_ID", "YC_LAB_API_KEY"], "channel search_deferred")
    with pytest.raises(MissingLabCredentials) as error:
        full_env.require(["YC_LAB_API_KEY", "GNEWS_LAB_API_KEY"], "channel gnews")
    assert error.value.names == ["GNEWS_LAB_API_KEY"]
    assert "GNEWS_LAB_API_KEY" in str(error.value) and YC_KEY not in str(error.value)


def test_secrets_are_read_through_secret_only(full_env) -> None:
    assert full_env.value("YC_LAB_FOLDER_ID") == "b1g-lab-folder"
    assert full_env.value("GIGACHAT_LAB_SCOPE") == "GIGACHAT_API_PERS"
    for name in SECRET_VARIABLES:
        with pytest.raises(LabConfigError):
            full_env.value(name)


@pytest.mark.parametrize("name", [".env", ".env.production", ".env.example", "prod.env"])
def test_production_env_files_are_refused(tmp_path: Path, name: str) -> None:
    path = write_env(tmp_path, f"DEEPSEEK_API_KEY={DEEPSEEK_KEY}\n", name=name)
    with pytest.raises(LabConfigError) as error:
        load_lab_env(path, environ={})
    assert DEEPSEEK_KEY not in str(error.value)


def test_process_variables_override_lab_names_only(tmp_path: Path) -> None:
    env = load_lab_env(
        tmp_path / ".env.lab",
        environ={"DEEPSEEK_LAB_API_KEY": DEEPSEEK_KEY, "DEEPSEEK_API_KEY": "production-key-must-not-load"},
    )
    assert env.is_set("DEEPSEEK_LAB_API_KEY")
    assert not env.is_set("DEEPSEEK_API_KEY")
    assert "production-key-must-not-load" not in env.secret_values()
    assert "process environment" in env.source


def test_the_leak_scan_list_has_encoded_forms_and_skips_short_values(full_env, tmp_path: Path) -> None:
    values = full_env.secret_values()
    assert GIGACHAT_KEY in values
    assert GIGACHAT_KEY.replace("+", "%2B").replace("/", "%2F").replace("=", "%3D") in values
    assert "b1g-lab-folder" not in values  # the folder id is an identifier, not a secret
    short = load_lab_env(write_env(tmp_path, "GNEWS_LAB_API_KEY=abc\n"), environ={})
    assert short.secret_values() == ()


def test_a_missing_file_is_an_empty_environment(tmp_path: Path) -> None:
    env = load_lab_env(tmp_path / ".env.lab", environ={})
    assert {state for _, state in env.describe()} == {"missing"}
    assert env.secret_values() == ()


def test_the_example_lists_every_variable_with_no_value() -> None:
    example = PACKAGE_DIR / "env.lab.example"
    values = parse_env_text(example.read_text(encoding="utf-8"))
    assert set(LAB_VARIABLES) | set(LAB_SETTINGS) <= set(values)
    assert all(values[name] == "" for name in SECRET_VARIABLES)
    assert values["GIGACHAT_LAB_SCOPE"] == "GIGACHAT_API_PERS"
    load_lab_env(example, environ={})  # the example name is a lab file
