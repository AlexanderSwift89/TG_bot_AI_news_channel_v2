"""The weekly-digest correction form and cover gallery, as the console ships them.

The console is one static document, so these are read against the markup rather
than a rendered page: what the file does not contain, no browser can draw.
"""

from __future__ import annotations

from pathlib import Path

from tests import _frontend as fe

ROOT = Path(__file__).resolve().parents[1]


def _index_html() -> str:
    return fe.document()


def test_digest_tab_carries_a_correction_form_with_all_four_kinds_of_edit() -> None:
    html = _index_html()

    for element_id in (
        "digestEditBodyRu",
        "digestEditBodyEn",
        "digestEditTextGuidance",
        "digestEditImageGuidance",
        "digestEditImagePrompt",
        "digestEditRunReview",
        "digestEditRegenerateImage",
        "digestEditSaveBtn",
        "digestEditRevertBtn",
        "digestEditStatus",
        "digestCoverHistory",
        "digestCoverHistoryStatus",
    ):
        assert f'id="{element_id}"' in html, f"{element_id} missing from the digest tab"


def test_digest_save_and_revert_start_disabled_in_markup() -> None:
    html = _index_html()
    start = html.index('id="digestEditSaveBtn"')
    save_markup = html[start : html.index("</button>", start)]
    revert_start = html.index('id="digestEditRevertBtn"')
    revert_markup = html[revert_start : html.index("</button>", revert_start)]

    assert "disabled" in save_markup
    assert 'aria-disabled="true"' in save_markup
    assert "disabled" in revert_markup
    assert 'aria-disabled="true"' in revert_markup


def test_digest_form_uses_digest_labels_not_the_desk_draft_wording() -> None:
    html = _index_html()
    # The title sits in the panel's summary now, a chevron and a state line
    # above the first field, so the window reaches further back.
    form = html[html.index('id="digestEditBodyRu"') - 1200 : html.index('id="digestReviewAgainBtn"')]
    assert 'data-i18n="digest.editTitle"' in form
    assert 'data-i18n="digest.bodyRu"' in form
    assert 'data-i18n="digest.coverHistory"' in form
    assert 'data-i18n="edit.title"' not in form
    for language in ("ru", "en"):
        start = html.index(f"{language}: {{", html.index("const I18N"))
        block = html[start : html.index("\n      },", start)]
        for key in (
            "digest.editTitle",
            "digest.bodyRu",
            "digest.bodyEn",
            "digest.editHint",
            "digest.coverHistory",
            "digest.coverHistoryEmpty",
        ):
            assert f'"{key}"' in block, f"{key} missing from the {language} dictionary"


def test_digest_form_sits_between_generation_and_extra_cycles() -> None:
    html = _index_html()
    generation = html.index('id="digestRegenerateTranslationBtn"')
    form = html.index('id="digestEditBodyRu"')
    extra = html.index('id="digestReviewAgainBtn"')
    assert generation < form < extra


def test_digest_and_desk_share_the_correction_editor_factory() -> None:
    html = _index_html()
    assert "function createCorrectionEditor" in html
    assert "applyHero: applyDraftCover" in html
    assert "applyHero: applyDigestCover" in html
    assert 'apiRoot: "/api/moderation"' in html
    assert 'apiRoot: "/api/moderation/digests"' in html
    assert "digestEditor = createCorrectionEditor" in html
    assert "draftEditor = createCorrectionEditor" in html


def test_digest_form_follows_the_edit_action() -> None:
    html = _index_html()
    start = html.index("function updateDigestButtons")
    body = html[start : html.index("function setDigestBusy", start)]

    assert 'actions.has("edit")' in body
    assert "digestEditor.syncSaveState" in body
    assert "digestEditor.disableForm" in body


def test_digest_gallery_uses_the_week_key_not_the_desk_draft() -> None:
    """A late images answer must not paint the digest gallery from the desk selection."""

    html = _index_html()
    factory = html[
        html.index("function createCorrectionEditor") : html.index(
            "async function submitModeration"
        )
    ]
    load = factory[
        factory.index("async function loadCoverHistory") : factory.index(
            "function bodyFieldForSave"
        )
    ]
    assert "config.getSelectedId()" in load
    assert "draftId !== selectedDraftId" in load
    assert "getSelectedId: () => selectedDigestKey" in html
    assert "getSelectedId: () => selectedDraftId" in html


def test_digest_cover_preview_does_not_post_select_image() -> None:
    html = _index_html()
    start = html.index("function previewCover")
    body = html[start : html.index("async function persistPendingCover", start)]

    assert "config.applyHero" in body
    assert "select-image" not in body
    assert "loadDigests()" not in body
    assert "loadPendingDrafts()" not in body


def test_digest_save_persists_select_image_on_the_digest_route() -> None:
    html = _index_html()
    persist = html[
        html.index("async function persistPendingCover") : html.index(
            "async function loadCoverHistory"
        )
    ]
    save = html[
        html.index("async function saveDraftEdits") : html.index("function revertDraftEdits")
    ]
    wiring = html[html.index("digestEditor = createCorrectionEditor") :]

    assert "/select-image" in persist
    assert "config.apiRoot" in persist
    assert 'apiRoot: "/api/moderation/digests"' in wiring
    assert "persistPendingCover()" in save
    assert "if (needsEdit)" in save
    assert "loadDigests()" not in persist
    assert "loadPendingDrafts()" not in persist


def test_digest_decisions_flush_a_pending_cover() -> None:
    html = _index_html()
    submit = html[
        html.index("async function submitDigestAction") : html.index(
            "function activateTab"
        )
    ]
    assert "digestEditor.flushPendingCoverForDecision" in submit
    for action in (
        '"approve"',
        '"publish"',
        '"regenerate"',
        '"regenerate_image"',
        '"review"',
    ):
        assert action in submit


def test_digest_hero_uses_pending_cover_before_the_saved_one() -> None:
    html = _index_html()
    start = html.index("function renderDigestDetails")
    body = html[start : html.index("function renderDigestList", start)]

    assert "digestEditor.heroCoverUrl" in body
    assert "applyDigestCover" in body
    assert "digestEditor.render" in body
    assert "digestEditor.ownerChanged" in body


def test_switching_week_resets_pending_without_a_confirm_dialog() -> None:
    html = _index_html()
    start = html.index("function renderDigestDetails")
    body = html[start : html.index("function renderDigestList", start)]
    listing = html[
        html.index("function renderDigestList") : html.index("async function loadDigests")
    ]

    assert "window.confirm" not in body
    assert "window.confirm" not in listing
    assert "digestEditor.ownerChanged" in body
