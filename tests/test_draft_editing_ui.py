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
    "edit.coverUsePrompt",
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


def test_an_untouched_body_is_omitted_while_an_emptied_note_is_sent() -> None:
    """The two "empty" meanings the API distinguishes must survive the client."""

    html = _index_html()
    start = html.index("function bodyFieldForSave")
    body = html[start : html.index("async function saveDraftEdits", start)]

    assert "if (!next || next === stored.trim()) return null;" in body
    assert "return next === stored.trim() ? null : next;" in body
