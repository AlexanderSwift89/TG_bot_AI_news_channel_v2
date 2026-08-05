from __future__ import annotations

from app.models import DraftState

ALLOWED_TRANSITIONS: dict[DraftState, set[DraftState]] = {
    "draft_created": {"awaiting_moderation"},
    "awaiting_moderation": {"approved", "rejected", "expired_sla", "superseded"},
    "superseded": {"awaiting_moderation"},
    "approved": {"published", "skipped"},
    "rejected": {"skipped"},
    "expired_sla": {"skipped"},
    "published": set(),
    "skipped": set(),
}

FINAL_STATES: set[DraftState] = {"published", "skipped"}


def can_transition(from_state: DraftState, to_state: DraftState) -> bool:
    return to_state in ALLOWED_TRANSITIONS.get(from_state, set())


def ensure_transition(from_state: DraftState, to_state: DraftState) -> None:
    if not can_transition(from_state, to_state):
        raise ValueError(f"invalid transition: {from_state} -> {to_state}")


def is_final_state(state: DraftState) -> bool:
    return state in FINAL_STATES
