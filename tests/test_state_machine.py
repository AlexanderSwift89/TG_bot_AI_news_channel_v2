from __future__ import annotations

import pytest

from app.state_machine import (
    POLICY_ACTIONS,
    SITE_ACTIONS,
    actions_for_publication,
    allowed_publication_actions,
    can_transition,
    ensure_transition,
)


def test_nominal_transition_chain() -> None:
    assert can_transition("draft_created", "awaiting_moderation")
    assert can_transition("awaiting_moderation", "approved")
    assert can_transition("approved", "published")


def test_invalid_transition_raises() -> None:
    with pytest.raises(ValueError):
        ensure_transition("draft_created", "published")


@pytest.mark.parametrize(
    ("state", "visibility", "scheduled"),
    [
        ("approved", None, False),
        ("approved", None, True),
        ("published", "public", False),
        ("published", "hidden", True),
        ("published", "unpublished", False),
        ("awaiting_moderation", None, False),
        ("rejected", None, False),
    ],
)
def test_site_actions_are_removed_only_when_the_site_is_not_allowed(state, visibility, scheduled) -> None:
    """Material that may not reach the site keeps every editorial action and
    loses exactly the site ones -- the same list in every state and visibility."""

    with_site = set(allowed_publication_actions(state, visibility, scheduled=scheduled))
    without_site = set(allowed_publication_actions(state, visibility, scheduled=scheduled, site_allowed=False))
    assert without_site == with_site - SITE_ACTIONS
    assert not (without_site & SITE_ACTIONS)
    assert without_site >= with_site - SITE_ACTIONS


def test_the_default_keeps_the_site_actions() -> None:
    assert "publish" in allowed_publication_actions("approved", None)
    assert "hide" in allowed_publication_actions("published", "public")
    assert "restore" in allowed_publication_actions("published", "hidden")
    assert "unschedule" in allowed_publication_actions("approved", None, scheduled=True)


def test_the_string_entry_point_forwards_site_allowed() -> None:
    assert "publish" not in actions_for_publication("approved", None, site_allowed=False)
    assert "approve" in actions_for_publication("awaiting_moderation", None, site_allowed=False)
    assert "edit" in actions_for_publication("published", "hidden", site_allowed=False)


@pytest.mark.parametrize(
    ("state", "visibility"),
    [("awaiting_moderation", None), ("expired_sla", None), ("approved", None), ("published", "public")],
)
def test_level_p_takes_approve_alone_off_the_card(state, visibility) -> None:
    """Level P of the topic policy (step DS-4.4b): a material with a source a
    register excludes keeps every other action -- reject, regenerate, edit --
    and loses «Одобрить», after the pattern of `site_allowed`."""

    allowed = set(allowed_publication_actions(state, visibility))
    held = set(actions_for_publication(state, visibility, policy_allowed=False))
    assert POLICY_ACTIONS == frozenset({"approve"})
    assert held == allowed - POLICY_ACTIONS
    assert "approve" in actions_for_publication("awaiting_moderation", None)
