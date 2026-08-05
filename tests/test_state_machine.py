from __future__ import annotations

import pytest

from app.state_machine import can_transition, ensure_transition


def test_nominal_transition_chain() -> None:
    assert can_transition("draft_created", "awaiting_moderation")
    assert can_transition("awaiting_moderation", "approved")
    assert can_transition("approved", "published")


def test_invalid_transition_raises() -> None:
    with pytest.raises(ValueError):
        ensure_transition("draft_created", "published")
