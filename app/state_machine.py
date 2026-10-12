from __future__ import annotations

from typing import cast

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

# `regenerate_image` and `regenerate_translation` are the narrow counterparts of
# `regenerate`: the first replaces only the cover, the second only the English
# edition, and neither changes the moderated Russian text. Both are therefore
# available wherever a full `regenerate` is.
#
# `review` is the third of that family and the only one that does change the
# Russian text: it sends the stored body back through the author/editor/fact-check
# loop without touching the sources it was written from. It keeps the same
# availability, because a moderator judges a text worth another pass in exactly
# the states where they may ask for a new one.
#
# `select_image` is the cheap counterpart of `regenerate_image`: it puts a cover
# the post already has back in force instead of asking for a new one. Every cover
# a post was ever given is kept in `post_image_links`, so the previous one is
# still there after a regeneration -- switching between them is a pointer move
# that spends no provider call. It is therefore available in exactly the states
# `regenerate_image` is: wherever a moderator may replace a cover, they may also
# choose which of the existing ones to replace it with.
#
# `edit` is the fourth: a moderator's own corrections to the stored material --
# the text itself, a recommendation for the author, a recommendation for the art
# director, or the image prompt outright. It sits beside `review` rather than
# beside `approve` because it is work on the material, not a decision about it,
# and it is available in exactly the states `review` is: wherever a moderator may
# spend provider calls on the text, they may also fix it themselves. A published
# post is included for the same reason it is included for `review` -- the
# publication carries a copy of the text, and every text-changing path here keeps
# that copy in step.
#
# `schedule` arms a moderator-chosen publication moment and therefore belongs to
# `approved` alone: only a material that is already cleared for publication may be
# handed to the scheduler. Its counterpart `unschedule` depends on an armed time
# rather than on the state, so it is added by `allowed_publication_actions()`.
ALLOWED_ACTIONS: dict[DraftState, tuple[str, ...]] = {
    "draft_created": (),
    "awaiting_moderation": (
        "approve", "reject", "regenerate", "regenerate_image", "select_image",
        "regenerate_translation", "review", "edit",
    ),
    "approved": (
        "publish", "schedule", "reopen", "reject", "regenerate", "regenerate_image",
        "select_image", "regenerate_translation", "review", "edit",
    ),
    "rejected": (
        "reopen", "regenerate", "regenerate_image", "select_image", "regenerate_translation",
        "review", "edit",
    ),
    "expired_sla": (
        "approve", "reopen", "reject", "regenerate", "regenerate_image", "select_image",
        "regenerate_translation", "review", "edit",
    ),
    "superseded": (
        "reopen", "regenerate", "regenerate_image", "select_image", "regenerate_translation",
        "review", "edit",
    ),
    "published": (
        "unpublish", "hide", "regenerate", "regenerate_image", "select_image",
        "regenerate_translation", "review", "edit",
    ),
    "skipped": (
        "reopen", "regenerate", "regenerate_image", "select_image", "regenerate_translation",
        "review", "edit",
    ),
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


# The actions that put material on the public site or take it off again.
# They are listed here rather than derived, because the site is one surface
# among several and the only one whose access depends on who owns the
# material: the site is the administrator's showcase, and a moderator's
# material never reaches it (`openspec/specs/product-decisions.md`, decision 7).
# Editorial actions -- regenerate, review, edit, the cover -- are not here: a
# moderator does all of those on their own material.
SITE_ACTIONS: frozenset[str] = frozenset(
    {"publish", "unpublish", "hide", "restore", "schedule", "unschedule"}
)

# The actions level P of the topic policy holds back while the material breaks
# one of its rules (step DS-4.4b, invariant I-D10): «Одобрить», while a source
# is on an address a register excludes (rule «МП-2»,
# `app/discovery/policy/post_level.py`). Listed like `SITE_ACTIONS`, for the
# same reason: the console draws its buttons from this list, and the desks
# refuse the action on the server with the reason.
POLICY_ACTIONS: frozenset[str] = frozenset({"approve"})


def allowed_publication_actions(
    state: DraftState,
    visibility: str | None,
    *,
    scheduled: bool = False,
    site_allowed: bool = True,
    policy_allowed: bool = True,
) -> tuple[str, ...]:
    """Apply the visibility rules shared by daily posts and weekly digests.

    `scheduled` tells whether the publication currently carries a manual publish
    moment. Cancelling it must stay reachable in every visibility, otherwise a
    hidden or republished material could keep an armed timer no one can disarm.

    `site_allowed` says whether the material may go to the public site at all.
    When it may not, `SITE_ACTIONS` are removed after every other rule has been
    applied -- including `unschedule`, because such material is never armed for
    the site in the first place. The console draws its buttons from this list,
    so the rule lives here once instead of in every route and in the browser.

    `policy_allowed` says whether level P of the topic policy lets the
    material through; when it does not, `POLICY_ACTIONS` are removed the same
    way. The material stays where it is -- a draft awaiting moderation stays
    awaiting it.
    """
    actions = set(allowed_actions(state))
    if visibility == "hidden":
        actions = {
            "restore", "regenerate", "regenerate_image", "select_image",
            "regenerate_translation", "review", "edit",
        }
    elif visibility == "public":
        actions.update(
            {
                "hide", "regenerate", "regenerate_image", "select_image",
                "regenerate_translation", "review", "edit", "unpublish",
            }
        )
    elif visibility is not None:
        actions.add("hide")
    if scheduled:
        actions.add("unschedule")
    if not site_allowed:
        actions -= SITE_ACTIONS
    if not policy_allowed:
        actions -= POLICY_ACTIONS
    return tuple(sorted(actions))


def normalize_state(state: str) -> DraftState:
    """A stored state as a member of `DraftState`; the legacy `suspended` reads as `superseded`."""
    normalized = "superseded" if state == "suspended" else state
    return cast(DraftState, normalized)


def actions_for_state(state: str) -> tuple[str, ...]:
    return allowed_actions(normalize_state(state))


def actions_for_publication(
    state: str,
    visibility: str | None,
    *,
    scheduled: bool = False,
    site_allowed: bool = True,
    policy_allowed: bool = True,
) -> tuple[str, ...]:
    return allowed_publication_actions(
        normalize_state(state),
        visibility,
        scheduled=scheduled,
        site_allowed=site_allowed,
        policy_allowed=policy_allowed,
    )


def transition_state(current: DraftState, target: DraftState) -> DraftState:
    """`target`, once the transition from `current` is checked to be allowed."""
    ensure_transition(current, target)
    return target
