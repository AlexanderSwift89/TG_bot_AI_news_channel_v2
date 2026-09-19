from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.config import Settings

ROOT = Path(__file__).resolve().parents[1]
KEY = re.compile(r"^#?\s*([A-Z][A-Z0-9_]+)=", re.M)


def _keys(name: str) -> set[str]:
    return set(KEY.findall((ROOT / name).read_text(encoding="utf-8")))


@pytest.mark.parametrize("example", [".env.example", ".env.production.example"])
def test_every_setting_has_a_line_in_the_example_and_nothing_else_does(example: str) -> None:
    """The examples are the only registry of settings an operator sees.

    A field missing from them is undocumented; a key present in them but
    absent from `Settings` is dead (DEMO_LOGIN_ENABLED survived in three files
    for weeks after the code that read it was removed). Both directions are
    asserted so the next field added to `Settings` has to be written down.
    """

    fields = {name.upper() for name in Settings.model_fields}
    keys = _keys(example)
    assert sorted(fields - keys) == [], f"settings missing from {example}"
    assert sorted(keys - fields) == [], f"keys in {example} that are not settings"
