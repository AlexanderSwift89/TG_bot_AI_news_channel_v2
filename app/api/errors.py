"""HTTP status for a service-layer refusal, decided from its text.

The service raises `ValueError` with a message; the transport turns the message
into a status. The mapping used to live inside `build_app()`; it is a pure
function of the text and every router needs it, so it lives here.

The `detail` strings themselves are the console's contract as well (registry
N-34 proposes a `code` next to them); until then this table is the one place
that knows which text means "conflict" and which means "bad input".
"""

from __future__ import annotations

from fastapi import status


def moderation_error_status(detail: str) -> int:
    if detail.startswith("publication is already in status"):
        return status.HTTP_409_CONFLICT
    if detail.startswith("publication is already in visibility"):
        return status.HTTP_409_CONFLICT
    if detail.startswith("action ") and " is unavailable for status " in detail:
        return status.HTTP_409_CONFLICT
    if detail.startswith("daily post is not scheduled"):
        return status.HTTP_409_CONFLICT
    if detail.startswith("material is not approved") or detail.startswith(
        "surface publication is claimed"
    ):
        return status.HTTP_409_CONFLICT
    if detail.startswith("week_key must"):
        return status.HTTP_422_UNPROCESSABLE_CONTENT
    if detail.startswith("publish time must"):
        return status.HTTP_422_UNPROCESSABLE_CONTENT
    if detail == "publication has no scheduled publish time":
        return status.HTTP_409_CONFLICT
    if detail.startswith("unsupported content provider") or detail.startswith(
        "unsupported image provider"
    ):
        return status.HTTP_422_UNPROCESSABLE_CONTENT
    if detail.endswith("has no API key configured"):
        return status.HTTP_409_CONFLICT
    if detail.startswith("review rounds must be"):
        return status.HTTP_422_UNPROCESSABLE_CONTENT
    # Oversized field of the edit form. Pydantic rejects one that arrives over
    # the wire, so this is the same limit reached from an internal caller --
    # and it is a malformed request either way, not a state conflict.
    if " must be at most " in detail and detail.endswith(" characters"):
        return status.HTTP_422_UNPROCESSABLE_CONTENT
    if detail.startswith("publish time must") or detail.startswith("publish time has"):
        return status.HTTP_422_UNPROCESSABLE_CONTENT
    if detail.startswith("language quota must"):
        return status.HTTP_422_UNPROCESSABLE_CONTENT
    if detail.startswith("editorial review is disabled") or detail.startswith(
        "editorial review needs a"
    ):
        return status.HTTP_409_CONFLICT
    if detail in {
        "draft has no Russian text to review",
        "digest has no Russian text to review",
        "surface version has no text to review",
    }:
        return status.HTTP_409_CONFLICT
    if detail.endswith("no public posts to build a digest from"):
        return status.HTTP_409_CONFLICT
    if detail in {"draft not found", "digest not found", "publication not found"}:
        return status.HTTP_404_NOT_FOUND
    # The post exists and the image may exist too, but this post has no claim
    # on it. 404 is the honest answer *and* the discreet one: a 403 would
    # confirm that the id belongs to somebody else's material.
    if detail in {
        "image is not in this post's cover history",
        "image is not in this digest's cover history",
    }:
        return status.HTTP_404_NOT_FOUND
    return status.HTTP_400_BAD_REQUEST

