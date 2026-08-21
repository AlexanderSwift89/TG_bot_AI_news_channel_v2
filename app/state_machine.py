from __future__ import annotations

from app.models import DraftState

# Moderator-driven lifecycle: states are reversible work statuses, not irreversible finals.
# Only `superseded` ends a specific draft version (replaced by a regenerated child).
ALLOWED_TRANSITIONS: dict[DraftState, set[DraftState]] = {
    "draft_created": {"awaiting_moderation"},
    "awaiting_moderation": {"approved", "rejected", "expired_sla", "superseded"},
    "superseded": set(),
    "approved": {"published", "awaiting_moderation", "rejected", "superseded"},
    "rejected": {"awaiting_moderation", "superseded"},
    "expired_sla": {"awaiting_moderation", "approved", "rejected", "superseded"},
    "published": {"awaiting_moderation", "approved"},
    "skipped": {"awaiting_moderation", "superseded"},
}

FINAL_STATES: set[DraftState] = {"superseded"}


def can_transition(from_state: DraftState, to_state: DraftState) -> bool:
    return to_state in ALLOWED_TRANSITIONS.get(from_state, set())


def ensure_transition(from_state: DraftState, to_state: DraftState) -> None:
    if not can_transition(from_state, to_state):
        raise ValueError(f"invalid transition: {from_state} -> {to_state}")


def is_final_state(state: DraftState) -> bool:
    return state in FINAL_STATES
