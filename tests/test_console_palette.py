"""Red is the colour of a failure, not of an action (owner, 2026-09-26; guide §1, §2.1).

The console painted «Отклонить», «Удалить» and «Скрыть с сайта» in the error role,
and the badges of a disabled account and of a failed sign-in, and the day's
«Отклонён» in the summary: a dozen red marks on screens where nothing had gone
wrong -- one «Удалить» per topic, one per application -- next to which a real
failure (a post that did not reach the channel) was one more red mark. They now
wear the blue accent of the highlighted column of the offer page
(`primary-container` / `on-primary-container`), and red is left to what went
wrong: a field error, the error snackbar, a failed generation, publication,
price check or pipeline stage. The confirmation dialog, not the colour, is what
guards an irreversible action (guide §1, principle 2).
"""

from __future__ import annotations

import re

from tests import _frontend as fe

ERROR_MARKS = ("--md-sys-color-error", "--danger", "#b3263e", "#b3261e", "#e7aeb8", "#fde8ec")
ACCENT_MARKS = (
    "--md-sys-color-primary",
    "--md-sys-color-on-primary-container",
    "--md-sys-color-primary-container",
    "--accent",
)


def _bodies(css: str, selector: str) -> list[str]:
    """Declarations of every rule whose selector list names `selector` exactly."""

    found = []
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        selectors = [part.strip() for part in match.group(1).split(",")]
        if selector in selectors:
            found.append(match.group(2))
    return found


def test_irreversible_actions_and_routine_states_wear_the_blue_accent() -> None:
    css = fe.styles()
    for selector in (
        ".btn.reject",
        ".md-btn--accent",
        ".md-menu__item.is-accent:not(:disabled)",
        ".security-badge.is-failure",
        ".accent",
    ):
        bodies = _bodies(css, selector)
        assert bodies, selector
        for body in bodies:
            assert not any(mark in body for mark in ERROR_MARKS), (selector, body)
        assert any(mark in body for body in bodies for mark in ACCENT_MARKS), selector
    for gone in (".md-menu__item.is-error", ".md-btn--error", ".md-btn--tonal-error"):
        assert not _bodies(css, gone), gone
    # A disabled item greys like its neighbours: the accent must not outrank
    # `:disabled`, as the error colour used to.
    assert not _bodies(css, ".md-menu__item.is-accent")


def test_the_markup_names_the_accent_not_the_error() -> None:
    html = fe.index()
    assert "md-menu__item is-error" not in html
    # «Скрыть с сайта» on the desk and on the digest.
    for button in ("hideBtn", "digestHideBtn"):
        assert f'<button class="md-menu__item is-accent" id="{button}"' in html, button
    for button in ("rejectBtn", "digestRejectBtn", "surfaceAccountDeleteBtn", "tuningDeleteBtn"):
        assert re.search(rf'<button class="btn reject" id="{button}"', html), button


def test_the_day_summary_does_not_paint_an_editorial_decision_red() -> None:
    script = fe.script()
    body = fe.function_body(script, "function applyDaySummary(summary)", "function renderTranslationNotice(")
    assert 'classList.add("danger")' not in body
    assert 'moderation.classList.add("accent")' in body


def test_failures_keep_the_error_colour() -> None:
    css = fe.styles()
    for selector in (
        ".danger",
        ".md-snackbar.is-error",
        ".review-status.is-error",
        ".surface-badge.is-failed",
        ".md-expansion__state.is-error",
        ".md-progress.is-failed .md-progress__meta",
        ".usage-freshness-badge.is-failed",
        ".md-field.is-error .md-field__support",
    ):
        bodies = _bodies(css, selector)
        assert bodies, selector
        assert all(any(mark in body for mark in ERROR_MARKS) for body in bodies), selector
    # A failed stage of the daily pipeline stays red on «Контроль выпуска».
    script = fe.script()
    pipeline = fe.function_body(script, "stages.forEach((stage) => {", "} catch (error) {")
    assert '"danger"' in pipeline
