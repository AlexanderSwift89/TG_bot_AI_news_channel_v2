"""The moderator sidebar scrolls independently of the page.

A sticky column taller than the viewport stops moving once it sticks, so anything
below the fold -- on the editorial desk that is the review queue itself -- cannot be
reached by scrolling the page. These tests pin the CSS contract that keeps the whole
widget reachable: the column is bounded by the viewport, carries its own scrollbar,
and does not hand the gesture back to the page at either end.
"""

from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
INDEX_HTML = ROOT / "app" / "static" / "index.html"


def _index_html() -> str:
    return INDEX_HTML.read_text(encoding="utf-8")


def _rule(html: str, selector: str) -> str:
    """The declaration block of the first `selector { ... }` rule in the stylesheet."""
    start = html.index(f"{selector} {{")
    return html[start : html.index("}", start)]


def _breakpoint_block(html: str, query: str) -> str:
    start = html.index(query)
    return html[start : html.index("\n    }", start)]


# --------------------------------------------------------------------------- the column


def test_the_sidebar_is_bounded_by_the_viewport() -> None:
    rule = _rule(_index_html(), "aside.card")

    assert "position: sticky" in rule
    assert "max-height: calc(100vh - 40px)" in rule
    assert "max-height: calc(100dvh - 40px)" in rule
    # `top: 20px` plus the same breathing room below is where the 40px comes from.
    assert "top: 20px" in rule


def test_the_viewport_unit_fallback_comes_before_the_dynamic_one() -> None:
    rule = _rule(_index_html(), "aside.card")

    # An engine that does not know `dvh` drops that line and keeps the `vh` one, so
    # the order is what makes the fallback work.
    assert rule.index("calc(100vh - 40px)") < rule.index("calc(100dvh - 40px)")


def test_the_sidebar_carries_its_own_scrollbar() -> None:
    rule = _rule(_index_html(), "aside.card")

    assert "overflow-y: auto" in rule
    # Without a reserved gutter the column shifts sideways when a shorter day
    # removes the scrollbar.
    assert "scrollbar-gutter: stable" in rule


def test_the_sidebar_does_not_hand_its_scroll_back_to_the_page() -> None:
    rule = _rule(_index_html(), "aside.card")

    assert "overscroll-behavior: contain" in rule


# --------------------------------------------------------------------------- the date list


def test_the_date_list_stays_capped_so_the_queue_is_never_pushed_away() -> None:
    rule = _rule(_index_html(), ".queue-date-list")

    # The index can hold hundreds of days; an uncapped list would bury the queue.
    assert "max-height: min(210px, 28vh)" in rule
    assert "overflow-y: auto" in rule


def test_the_date_list_contains_its_own_overscroll() -> None:
    rule = _rule(_index_html(), ".queue-date-list")

    # It is nested inside the sidebar's scroll: reaching its end must not carry the
    # gesture into the column behind it.
    assert "overscroll-behavior: contain" in rule


# --------------------------------------------------------------------------- one column


def test_the_single_column_layout_releases_the_sidebar() -> None:
    html = _index_html()
    block = _breakpoint_block(html, "@media (max-width: 1100px)")

    # Stacked under the main card, the sidebar must grow with the page instead of
    # trapping its content in a viewport-tall box.
    assert re.search(r"aside\.card\s*\{[^}]*position:\s*static", block)
    assert re.search(r"aside\.card\s*\{[^}]*max-height:\s*none", block)
    assert re.search(r"aside\.card\s*\{[^}]*overflow:\s*visible", block)


def test_the_release_lives_in_the_same_breakpoint_that_unsticks_the_column() -> None:
    html = _index_html()

    # A reset in a different query than the one dropping to one column would leave a
    # width range with a static, viewport-capped sidebar.
    unstick = html.index("aside.card { position: static")
    query = html.rindex("@media (max-width: 1100px)", 0, unstick)
    single_column = html.index("grid-template-columns: 1fr", query)
    assert single_column < unstick
