"""The footnotes in the console's edit forms (`policy-notes-editable-v1`).

Owner's remark of 2026-10-22 (OR-14): every line the feed shows must be
correctable, and the footnote on an organisation from the registers stood in
no field. Both edit forms -- the post's and the digest's -- now carry one
field per edition, a line that says whose footnote it is, and «Вернуть
автоматическую». Read against the shipped document, as the other form tests
are (`tests/test_draft_editing_ui.py`).
"""

from __future__ import annotations

import json
import re

import pytest

from tests import _frontend as fe

FORMS = {
    "edit": ("editBodyRu", "editBodyEn"),
    "digestEdit": ("digestEditBodyRu", "digestEditBodyEn"),
}

KEYS = (
    "edit.policyNotesRu",
    "edit.policyNotesEn",
    "edit.policyNotesPlaceholder",
    "edit.policyNotesReset",
    "edit.policyNotesAuto",
    "edit.policyNotesNone",
    "edit.policyNotesManual",
    "edit.policyNotesMissing",
    "edit.policyNotesResetPending",
)


def _field_markup(html: str, element_id: str) -> str:
    match = re.search(rf"<textarea[^>]*\bid=\"{element_id}\"[^>]*>", html)
    assert match, f"{element_id} missing from the console"
    return match.group(0)


@pytest.mark.parametrize("prefix", sorted(FORMS))
def test_each_edition_has_its_footnote_field_right_under_its_text(prefix: str) -> None:
    html = fe.index()
    for language, body_id in zip(("Ru", "En"), FORMS[prefix]):
        field_id = f"{prefix}PolicyNotes{language}"
        field = _field_markup(html, field_id)
        assert 'maxlength="600"' in field
        assert f'aria-describedby="{field_id}State"' in field
        assert f'<label class="label" for="{field_id}" data-i18n="edit.policyNotes{language}">' in html
        assert f'id="{field_id}State"' in html
        assert f'id="{field_id}Reset"' in html
        # Under the edition it closes, before the next text field.
        assert html.index(f'id="{body_id}"') < html.index(f'id="{field_id}"')
    assert html.index(f'id="{prefix}PolicyNotesRu"') < html.index(f'id="{FORMS[prefix][1]}"')


def test_both_dictionaries_word_the_footnote_field() -> None:
    i18n = fe.i18n()
    ru = i18n[i18n.index("ru: {"):i18n.index("en: {")]
    en = i18n[i18n.index("en: {"):]
    for key in KEYS:
        assert f'"{key}"' in ru, f"{key} missing from the Russian dictionary"
        assert f'"{key}"' in en, f"{key} missing from the English dictionary"
    assert "{notes}" in ru[ru.index('"edit.policyNotesMissing"'):].split("\n", 1)[0]
    assert "{notes}" in en[en.index('"edit.policyNotesMissing"'):].split("\n", 1)[0]


def _run(script: str) -> object:
    body = fe.function_body(fe.app_js(), "function policyNotesForSave", "function createCorrectionEditor")
    return json.loads(fe.run_node(body + "\n" + script))


def test_the_save_sends_a_footnote_only_when_it_changed_or_goes_back_to_the_service() -> None:
    cases = _run(
        "console.log(JSON.stringify(["
        " policyNotesForSave('Meta — X', 'Meta — X', false),"
        " policyNotesForSave(' Meta — X \\n', 'Meta — X', false),"
        " policyNotesForSave('', 'Meta — X', false),"
        " policyNotesForSave('Своя', '', false),"
        " policyNotesForSave('Meta — X', 'Своя', true),"
        "]));"
    )
    assert cases == [
        {"notes": None, "auto": False},
        {"notes": None, "auto": False},
        # Emptied: the moderator removes the footnote, so "" travels.
        {"notes": "", "auto": False},
        {"notes": "Своя", "auto": False},
        {"notes": None, "auto": True},
    ]


def test_the_preview_closes_the_edition_with_its_footnotes_as_the_site_does() -> None:
    cases = _run(
        "let currentLanguage = 'ru';\n"
        "const item = { policy_notes: { ru: { text: 'Сноска A\\nСноска B' }, en: { text: 'Note' } } };\n"
        "const out = [\n"
        " editionWithPolicyNotes(item, { text: 'Текст', fallback: null }),\n"
        " editionWithPolicyNotes(item, { text: 'Текст\\n\\nСноска A', fallback: null }),\n"
        " editionWithPolicyNotes({}, { text: 'Текст', fallback: null }),\n"
        " editionWithPolicyNotes(item, { text: '', fallback: null }),\n"
        "];\n"
        "currentLanguage = 'en';\n"
        "out.push(editionWithPolicyNotes(item, { text: 'Text', fallback: null }));\n"
        # The English page of a Russian-only record shows the Russian edition and its footnotes.
        "out.push(editionWithPolicyNotes(item, { text: 'Текст', fallback: 'common.onlyRussian' }));\n"
        "console.log(JSON.stringify(out));"
    )
    assert cases == [
        "Текст\n\nСноска A\n\nСноска B",
        "Текст\n\nСноска A\n\nСноска B",
        "Текст",
        "",
        "Text\n\nNote",
        "Текст\n\nСноска A\n\nСноска B",
    ]


def test_the_save_payload_carries_both_editions_footnotes() -> None:
    body = fe.function_body(fe.app_js(), "async function saveDraftEdits", "function revertDraftEdits")
    for language in ("ru", "en"):
        assert f"policy_notes_{language}: " in body
        assert f"policy_notes_{language}_auto: " in body
    assert "payload.policy_notes_ru_auto" in body
    assert "data.policy_notes_changed" in body


def test_the_footnote_fields_follow_the_form_when_it_is_disabled() -> None:
    app = fe.app_js()
    desk = fe.function_body(app, "function updateActionButtons", "function scheduledMomentAsDate")
    for element in ("editPolicyNotesRu", "editPolicyNotesEn", "editPolicyNotesRuReset", "editPolicyNotesEnReset"):
        assert element in desk
    digest = fe.function_body(app, "  function disableForm", "  function bind()")
    for field in ("fields.notesRu", "fields.notesEn", "fields.notesRuReset", "fields.notesEnReset"):
        assert field in digest


def test_the_desk_and_digest_previews_show_the_footnotes() -> None:
    app = fe.app_js()
    draft = fe.function_body(app, "function renderDraftDetails", "async function loadDecisionEvents")
    assert "editionWithPolicyNotes(draft, draftEdition)" in draft
    start = app.index("function renderDigestDetails")
    digest = app[start:app.index("\nfunction ", start)]
    assert "editionWithPolicyNotes(digest, digestEdition)" in digest


def test_a_missing_footnote_is_a_warning_not_an_error() -> None:
    """Red is for what broke (`docs/design/material-guide.ru.md` §2.4): a
    footnote the moderator removed is their decision, so the line is in the
    warning colours."""

    styles = fe.styles()
    rule = re.search(r"\.edit-notes-state\.is-warning\s*\{([^}]*)\}", styles)
    assert rule, "the warning state of the footnote line has no rule"
    assert "warning" in rule.group(1)
    assert "error" not in rule.group(1)
