from __future__ import annotations

from tests import _frontend as fe


def test_weekly_digest_ui_exposes_full_daily_lifecycle() -> None:
    html = fe.document()
    controls = {
        "digestApproveBtn": "Approve",
        "digestPublishBtn": "Publish",
        "digestRejectBtn": "Reject",
        "digestUnpublishBtn": "Unpublish",
        "digestHideBtn": "Hide from site",
        "digestRestoreBtn": "Restore",
        "digestReopenBtn": "Reopen",
        "digestRegenerateBtn": "Regenerate",
        "digestRegenerateImageBtn": "Regenerate cover",
    }
    for control_id, label in controls.items():
        assert f'id="{control_id}"' in html
        assert f">{label}</button>" in html

    function_start = html.index("function updateDigestButtons(")
    function_end = html.index("function setDigestBusy(", function_start)
    function_body = html[function_start:function_end]
    for action in (
        "approve",
        "publish",
        "reject",
        "unpublish",
        "hide",
        "restore",
        "reopen",
        "regenerate",
        "regenerate_image",
        "edit",
    ):
        assert f'"{action}"' in function_body


def test_weekly_digest_actions_use_allowed_actions_and_canonical_endpoints() -> None:
    html = fe.document()
    submit_start = html.index("async function submitDigestAction(")
    submit_end = html.index("function activateTab(", submit_start)
    submit_body = html[submit_start:submit_end]

    assert "digest.allowed_actions" in html
    assert "actionPaths[action] || action" in submit_body
    assert "/api/moderation/digests/${encodeURIComponent(selectedDigestKey)}/${path}" in submit_body
    assert "comment_text: digestComment.value || null" in submit_body
    # By the digest's identity: the week alone named the administrator's
    # digest, whose history then showed under another owner's digest.
    assert "loadDigestEvents(selectedDigestId)" in html
    assert 'id="digestEditBodyRu"' in html
    assert 'id="digestCoverHistory"' in html
    assert "digestEditor.flushPendingCoverForDecision" in submit_body
    assert 'actions.has("edit")' in html[html.index("function updateDigestButtons") : html.index("function setDigestBusy")]
