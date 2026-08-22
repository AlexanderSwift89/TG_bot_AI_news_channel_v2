from __future__ import annotations

from app.models import DraftState

# Moderator-driven lifecycle: states are reversible work statuses, not irreversible finals.
# `superseded` normally marks an older version, but it can be restored when generation
# of its replacement failed or a moderator deliberately returns to that version.
ALLOWED_TRANSITIONS: dict[DraftState, set[DraftState]] = {
    "draft_created": {"awaiting_moderation"},
    "awaiting_moderation": {"approved", "rejected", "expired_sla", "superseded"},
    "superseded": {"awaiting_moderation"},
    "approved": {"published", "awaiting_moderation", "rejected", "superseded"},
    "rejected": {"awaiting_moderation", "superseded"},
    "expired_sla": {"awaiting_moderation", "approved", "rejected", "superseded"},
    "published": {"awaiting_moderation", "approved", "superseded"},
    "skipped": {"awaiting_moderation", "superseded"},
}

FINAL_STATES: set[DraftState] = set()

ALLOWED_ACTIONS: dict[DraftState, tuple[str, ...]] = {
    "draft_created": (),
    "awaiting_moderation": ("approve", "reject", "regenerate"),
    "approved": ("publish", "reopen", "reject", "regenerate"),
    "rejected": ("reopen", "regenerate"),
    "expired_sla": ("approve", "reopen", "reject", "regenerate"),
    "superseded": ("reopen", "regenerate"),
    "published": ("unpublish", "hide", "regenerate"),
    "skipped": ("reopen", "regenerate"),
}


def can_transition(from_state: DraftState, to_state: DraftState) -> bool:
    return to_state in ALLOWED_TRANSITIONS.get(from_state, set())


def ensure_transition(from_state: DraftState, to_state: DraftState) -> None:
    if not can_transition(from_state, to_state):
        raise ValueError(f"invalid transition: {from_state} -> {to_state}")


def is_final_state(state: DraftState) -> bool:
    return state in FINAL_STATES


def allowed_actions(state: DraftState) -> tuple[str, ...]:
    return ALLOWED_ACTIONS.get(state, ())
