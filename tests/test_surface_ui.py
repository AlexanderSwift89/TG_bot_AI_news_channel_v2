"""What the console must carry for publication surfaces.

The frontend is one hand-written document with no build step and no JS test
runner, so these are string assertions against it -- the same method
`tests/test_security_ui.py` uses. They are coarse by nature; what they are good
at is catching a control that was added in one language and not the other, or a
key referenced by the script and never defined.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

INDEX = Path(__file__).resolve().parents[1] / "app" / "static" / "index.html"


@pytest.fixture(scope="module")
def document() -> str:
    return INDEX.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def dictionaries(document: str) -> tuple[set[str], set[str]]:
    block = re.search(r"const I18N = \{(.*?)\n    \};", document, re.DOTALL).group(1)
    russian, english = block.split("\n      en: {", 1)
    keys = lambda text: {m.group(1) for m in re.finditer(r'^\s+"([^"]+)":', text, re.M)}
    return keys(russian), keys(english)


def test_the_desk_carries_the_surface_controls(document: str) -> None:
    for marker in (
        'id="surfaceList"',
        'id="surfacePublishAllBtn"',
        'id="surfaceScheduleAllBtn"',
        'id="surfaceBulkAt"',
        'id="surfaceEditDialog"',
        'id="surfaceAccountDialog"',
    ):
        assert marker in document, marker


def test_the_credentials_panel_is_administrator_only(document: str) -> None:
    """Reuses the existing `.admin-only` gate rather than a second mechanism."""

    panel = re.search(r'<div class="([^"]*)" id="surfaceAdminBox">', document).group(1)
    assert "admin-only" in panel


def test_every_surface_key_exists_in_both_languages(dictionaries) -> None:
    russian, english = dictionaries
    surface_ru = {key for key in russian if key.startswith("surfaces.")}
    surface_en = {key for key in english if key.startswith("surfaces.")}

    assert surface_ru, "the Russian dictionary has no surface keys at all"
    assert surface_ru == surface_en, (
        f"only in ru: {sorted(surface_ru - surface_en)}; "
        f"only in en: {sorted(surface_en - surface_ru)}"
    )


def test_the_whole_dictionary_stays_in_parity(dictionaries) -> None:
    russian, english = dictionaries
    assert russian == english, sorted(russian ^ english)


def test_every_referenced_key_is_defined(document: str, dictionaries) -> None:
    """A key used by the script but never defined renders as its own name."""

    russian, _ = dictionaries
    used = set(re.findall(r't\("(surfaces\.[A-Za-z]+)"', document))
    used |= set(re.findall(r'data-i18n[a-z-]*="(surfaces\.[A-Za-z]+)"', document))

    assert used <= russian, sorted(used - russian)


def test_a_static_label_never_carries_an_unfilled_placeholder(
    document: str, dictionaries
) -> None:
    """`applyStaticTranslations` calls `t(key)` with no vars.

    A `data-i18n` key whose text contains `{...}` therefore reaches the reader
    with the braces showing. The schedule group solves this with a plain key in
    the markup and the parameterised one in the script; surfaces must do the same.
    """

    russian, _ = dictionaries
    values = dict(re.findall(r'^\s+"([^"]+)": "([^"]*)",$', document, re.M))
    for key in set(re.findall(r'data-i18n="([^"]+)"', document)):
        text = values.get(key, "")
        assert "{" not in text, f"static label {key} carries a placeholder: {text}"


def test_publishing_and_retracting_ask_before_acting(document: str) -> None:
    """Both reach an audience; the UX review flagged that nothing else here does."""

    assert 'window.confirm(t("surfaces.confirmPublish"' in document
    assert 'window.confirm(t("surfaces.confirmRetract"' in document
    assert "surfaces.confirmPublishAll" in document


def test_the_pull_surface_caveat_is_shown_rather_than_assumed(document: str) -> None:
    """Dzen collects on its own schedule, and a moderator has to be told."""

    assert "surfaces.pullNote" in document
    assert 'entry.delivery === "pull"' in document
