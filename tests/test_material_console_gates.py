"""What the Material rework of the console must not lose.

The thirteen `test_*_ui.py` files read `index.html` as text: they look for an
element by its `id`, for a line by its `data-i18n` key, for a function by its
name. Re-arranging the markup into expansion panels, menus and tooltips moves
every one of those lines, and a test that fails because an `id` moved into a
`<details>` is noise; a test that fails because the `id` is gone is the
signal. These gates separate the two: every `id` and every `data-i18n*` key
the document carried before the rework is still there afterwards. New ones
are welcome; a removal needs the snapshot edited on purpose, in the same
commit, with the reason in its message.
"""

from __future__ import annotations

import re
from pathlib import Path

from tests import _frontend as fe

SNAPSHOTS = Path(__file__).parent / "snapshots"


def _lines(name: str) -> set[str]:
    return {
        line.strip()
        for line in (SNAPSHOTS / name).read_text(encoding="utf-8").splitlines()
        if line.strip()
    }


def _document_ids(html: str) -> set[str]:
    return set(re.findall(r'\bid="([^"]+)"', html))


def _document_i18n_keys(html: str) -> set[str]:
    return set(re.findall(r'\bdata-i18n(?:-[a-z]+)?="([^"]+)"', html))


def test_no_element_id_disappears_from_the_document() -> None:
    missing = _lines("console_document_ids.txt") - _document_ids(fe.index())
    assert not missing, sorted(missing)


def test_no_dictionary_key_disappears_from_the_document() -> None:
    missing = _lines("console_document_i18n_keys.txt") - _document_i18n_keys(fe.index())
    assert not missing, sorted(missing)


def test_every_document_key_is_in_both_dictionaries() -> None:
    """A `data-i18n` key without a dictionary line shows its Russian default on
    `/en/` -- exactly what a moved section would do if its key were mistyped."""

    i18n = fe.i18n()
    ru = i18n[i18n.index("ru: {"):i18n.index("en: {")]
    en = i18n[i18n.index("en: {"):]
    missing = [
        key for key in sorted(_document_i18n_keys(fe.index()))
        if f'"{key}"' not in ru or f'"{key}"' not in en
    ]
    assert not missing, missing


def test_the_public_feed_markup_is_unchanged() -> None:
    """The public feed keeps its structure: the rework touches the console
    tabs. Its node sequence is compared as tag names, so a class or a token
    change passes and a moved or removed element does not."""

    html = fe.index()
    start = html.index('<section id="public-feed"')
    end = html.index("</section>", start)
    tags = re.findall(r"<([a-z][a-z0-9]*)\b", html[start:end])
    assert tags == PUBLIC_FEED_TAGS


PUBLIC_FEED_TAGS = [
    "section", "article", "div", "button", "span", "svg", "path", "span", "div", "p", "h1",
    "p", "button", "span", "span", "svg", "path", "div", "div", "aside", "div", "div", "div",
    "div", "div", "div", "div", "div", "div", "div", "div", "div", "div", "div",
]
