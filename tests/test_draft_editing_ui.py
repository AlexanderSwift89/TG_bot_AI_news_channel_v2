"""The correction form and the cover gallery, as the console ships them.

The console is one static document, so these are read against the markup rather
than a rendered page: what the file does not contain, no browser can draw.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEX_HTML = ROOT / "app" / "static" / "index.html"

EDIT_KEYS = (
    "edit.title",
    "edit.bodyRu",
    "edit.bodyEn",
    "edit.textGuidance",
    "edit.imageGuidance",
    "edit.imagePrompt",
    "edit.runReview",
    "edit.regenerateImage",
    "edit.save",
    "edit.revert",
    "edit.hint",
    "edit.saving",
    "edit.savingWithReview",
    "edit.saved",
    "edit.savedNoChange",
    "edit.failed",
    "edit.nothingToSave",
    "edit.reverted",
    "edit.coverHistory",
    "edit.coverHistoryEmpty",
    "edit.coverHistoryCount",
    "edit.coverHistoryFailed",
    "edit.coverCurrent",
    "edit.coverUse",
    "edit.coverUsePrompt",
    "edit.coverSwitching",
    "edit.coverSwitched",
    "edit.coverSwitchFailed",
    "edit.coverHistoryCountNoCurrent",
    "edit.coverPromptUnknown",
    # Every value `prompt_source` can carry needs a label, or the gallery falls
    # back to printing the raw key at the reader.
    "edit.promptSource.llm",
    "edit.promptSource.moderator",
    "edit.promptSource.local",
    "edit.promptSource.inherited",
)


def _index_html() -> str:
    return INDEX_HTML.read_text(encoding="utf-8")


def _i18n_block(html: str, language: str) -> str:
    start = html.index(f"{language}: {{", html.index("const I18N"))
    end = html.index("\n      },", start)
    return html[start:end]


def test_the_desk_carries_a_correction_form_with_all_four_kinds_of_edit() -> None:
    html = _index_html()

    for element_id in (
        "editBodyRu",
        "editBodyEn",
        "editTextGuidance",
        "editImageGuidance",
        "editImagePrompt",
        "editRunReview",
        "editRegenerateImage",
        "editSaveBtn",
        "editRevertBtn",
        "editStatus",
        "coverHistory",
        "coverHistoryStatus",
    ):
        assert f'id="{element_id}"' in html, f"{element_id} missing from the console"


def test_both_editions_ship_the_correction_dictionary() -> None:
    html = _index_html()

    for language in ("ru", "en"):
        block = _i18n_block(html, language)
        for key in EDIT_KEYS:
            assert f'"{key}"' in block, f"{key} missing from the {language} dictionary"


def test_the_form_follows_the_edit_action_rather_than_being_always_on() -> None:
    """A read-only draft must not offer a save button that answers 409."""

    html = _index_html()
    start = html.index("function updateActionButtons")
    body = html[start : html.index("function scheduledMomentAsDate", start)]

    assert 'actions.has("edit")' in body
    assert "editSaveBtn" in body
    assert "editBodyRu" in body


def test_a_redraw_does_not_overwrite_a_half_written_correction() -> None:
    """The queue refreshes after every action; the form must survive that."""

    html = _index_html()
    start = html.index("function renderDraftEditor")
    body = html[start : html.index("function promptSourceLabel", start)]

    assert "editFormIsDirty()" in body
    assert "editFormDraftId" in body


def test_the_prompt_field_shows_the_moderator_override_not_the_model_prompt() -> None:
    """Prefilling from the model's prompt would silently pin every later cover.

    The field is an override: whatever is in it when the form is saved becomes the
    prompt the provider is given verbatim from then on. Seeding it with the
    art director's own prompt would turn one save into a permanent freeze.
    """

    html = _index_html()
    start = html.index("function editSnapshotOf")
    body = html[start : html.index("function currentEditForm", start)]

    assert "image_prompt_override" in body
    assert "draft.image_prompt)" not in body


def test_a_late_cover_history_answer_does_not_repaint_another_draft() -> None:
    html = _index_html()
    start = html.index("async function loadCoverHistory")
    body = html[start : html.index("function bodyFieldForSave", start)]

    assert "draftId !== selectedDraftId" in body


def test_the_gallery_offers_a_switch_on_every_cover_but_the_current_one() -> None:
    """The card the post already wears gets a badge, not a disabled button.

    A greyed-out control reads as something temporarily unavailable; the current
    cover is not unavailable, it is simply already in force.
    """

    html = _index_html()
    start = html.index("function renderCoverHistory")
    body = html[start : html.index("async function selectCover", start)]

    assert 'actions.has("select_image")' in body
    assert "cover-history-badge" in body
    assert 't("edit.coverUse")' in body
    assert "selectCover(item.image_id)" in body


def test_which_cover_is_current_is_decided_by_the_server() -> None:
    """Comparing URLs in the console would break the day the API base changes.

    Rows store `/api/images/<id>`; the console is handed that absolutised with
    `PUBLIC_API_BASE_URL`. A string comparison across that boundary silently
    stops matching, and every card would then claim not to be the current one.
    """

    html = _index_html()
    start = html.index("function renderCoverHistory")
    body = html[start : html.index("async function selectCover", start)]

    assert "item.is_current" in body
    assert "currentUrl" not in body


def test_switching_a_cover_does_not_refetch_a_list_that_cannot_have_changed() -> None:
    """Nothing is generated, so only which entry is current moves."""

    html = _index_html()
    start = html.index("async function selectCover")
    body = html[start : html.index("function revertDraftEdits", start)]

    assert "coverHistoryItems" in body
    assert "is_current: item.image_id === imageId" in body
    assert "loadPendingDrafts()" in body


def test_an_untouched_body_is_omitted_while_an_emptied_note_is_sent() -> None:
    """The two "empty" meanings the API distinguishes must survive the client."""

    html = _index_html()
    start = html.index("function bodyFieldForSave")
    body = html[start : html.index("async function saveDraftEdits", start)]

    assert "if (!next || next === stored.trim()) return null;" in body
    assert "return next === stored.trim() ? null : next;" in body
