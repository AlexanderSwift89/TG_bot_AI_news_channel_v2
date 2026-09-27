"""The «Заявки» card of the Access tab (`presale-landing-leads-v1`, C11).

Administrator-only like the accounts card next to it, rendered through the
same row helper, every visitor-typed string through `textContent`, deletion
behind a confirmation, and every label in both dictionaries.
"""

from __future__ import annotations

import re

from tests import _frontend as fe


def _card(html: str) -> str:
    start = html.index('id="adminLeadsCard"')
    return html[start : html.index("</article>", start)]


def test_the_card_sits_with_the_administrator_cards() -> None:
    html = fe.index()
    assert '<article class="card admin-only hidden" id="adminLeadsCard">' in html
    assert html.index('id="adminLeadsCard"') < html.index('id="securitySessionsAdminCard"')
    card = _card(html)
    for element_id in ("adminLeads", "adminLeadsHint", "adminLeadsFilter", "adminLeadsCount", "adminLeadsLedeTip"):
        assert f'id="{element_id}"' in card, element_id
    assert 'value="all"' in card and 'value="closed"' in card


def test_the_status_filter_lines_up_with_the_session_filters() -> None:
    """The filter sits in the same `.publish-time-unit` wrapper as the session
    history filters below it, so the label stays above its select and the row
    lines up (`responsive-forms-v1`, OR-3); the count stays beside it."""

    card = _card(fe.index())
    filters = card[card.index('<div class="security-filters">') : card.index('id="adminLeadsCount"')]
    unit = filters[filters.index('<div class="publish-time-unit">') :]
    assert 'for="adminLeadsFilter"' in unit and 'id="adminLeadsFilter"' in unit
    assert unit.index('for="adminLeadsFilter"') < unit.index('id="adminLeadsFilter"')
    # The count is the unit's sibling, not a third cell inside it.
    assert filters.rstrip().endswith('<span class="provider-hint"')
    assert filters.count("</div>") == 1


def test_the_desk_loads_renders_and_acts_through_the_shared_helpers() -> None:
    script = fe.script()
    assert "async function loadAdminLeads()" in script
    assert "function renderAdminLeads()" in script
    load_security = fe.function_body(script, "async function loadSecurity()", "async function revokeUserSession")
    assert "await loadAdminLeads();" in load_security
    render = fe.function_body(script, "function renderAdminLeads()", "async function loadAdminLeads()")
    assert "securityRow(" in render and "securityNotice(" in render
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML"):
        assert forbidden not in render, forbidden
    delete = fe.function_body(script, "async function deleteLead(item)", "adminLeadsFilter.addEventListener")
    assert "window.confirm(" in delete
    assert 'method: "DELETE"' in delete
    update = fe.function_body(script, "async function updateLeadStatus(item, value)", "async function deleteLead(item)")
    assert 'method: "PATCH"' in update and "closed_reason" in update


def test_every_label_of_the_card_is_in_both_dictionaries() -> None:
    html = fe.index()
    script = fe.script()
    i18n = fe.i18n()
    ru = i18n[i18n.index("  ru: {") : i18n.index("  en: {")]
    en = i18n[i18n.index("  en: {") :]
    keys = set(re.findall(r'data-i18n(?:-[a-z]+)?="([^"]+)"', _card(html)))
    keys |= set(re.findall(r't\("(adminLeads\.[a-zA-Z]+)"', script))
    for status in ("new", "contacted", "closed"):
        keys.add(f"leadStatus.{status}")
    for reason in ("pilot_started", "declined", "no_response", "spam"):
        keys.add(f"leadReason.{reason}")
    for interest in ("pilot", "editorial", "agency", "other"):
        keys.add(f"leadInterest.{interest}")
    assert "adminLeads.title" in keys and "adminLeads.confirmDelete" in keys
    missing = [key for key in sorted(keys) if f'"{key}"' not in ru or f'"{key}"' not in en]
    assert not missing, missing
