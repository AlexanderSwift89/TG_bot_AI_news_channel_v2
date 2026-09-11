"""The fine-tuning dialog, asserted against the document the console ships.

There is no JS test runner in this repo, so the console is pinned the way the
rest of it is: by reading `index.html` and asserting the shape. The tests that
matter most here are the two that keep the bounds in one place and the presets
reachable from the desk.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest


INDEX_HTML = Path(__file__).resolve().parents[1] / "app" / "static" / "index.html"


@pytest.fixture(scope="module")
def html() -> str:
    return INDEX_HTML.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def dialog(html: str) -> str:
    start = html.index('<dialog class="auth-dialog auth-dialog-wide" id="tuningDialog"')
    return html[start : html.index("</dialog>", start)]


def test_the_desk_carries_the_fine_tuning_entry_point(html: str) -> None:
    """Choosing the model belongs beside choosing the network, above Generate."""
    panel_start = html.index('<section id="moderation"')
    panel = html[panel_start : html.index('<section id="digest"', panel_start)]

    assert 'id="openTuningBtn"' in panel
    assert 'id="presetSelect"' in panel
    assert panel.index('id="presetSelect"') < panel.index('id="generateDraftBtn"')


def test_the_dialog_is_built_like_the_sign_in_dialog(dialog: str) -> None:
    """Same layout classes as `authDialog` and `surfaceAccountDialog`.

    A dialog built on classes of its own is how a previous change shipped an
    unstyled form, so the layout vocabulary is asserted rather than assumed.
    """
    assert 'class="auth-box"' in dialog
    assert 'class="auth-dialog-head"' in dialog
    assert 'class="auth-dialog-title"' in dialog
    assert 'class="auth-close"' in dialog
    assert 'class="auth-actions"' in dialog


def test_the_generated_parameter_fields_are_wrapped_in_auth_field(html: str) -> None:
    start = html.index("function buildTuningParamField(")
    body = html[start : html.index("function buildTuningModelField(", start)]

    assert 'field.className = "auth-field"' in body
    assert 'input.className = "auth-input"' in body


def test_the_bounds_come_from_the_specs_and_never_from_the_markup(html: str) -> None:
    """The single most important rule in this dialog.

    The console renders `min`/`max`/`step` out of `parameter_specs`, so the range
    it enforces and the range `validate_profile_payload()` enforces are the same
    table read twice. A literal bound typed into the markup would be a second
    source of truth that drifts the first time a range changes.
    """
    start = html.index("function buildTuningParamField(")
    body = html[start : html.index("function buildTuningModelField(", start)]

    assert "input.min = String(effectiveMin)" in body
    assert "input.max = String(spec.maximum)" in body
    assert "input.step = String(spec.step)" in body

    dialog_start = html.index('id="tuningDialog"')
    dialog_markup = html[dialog_start : html.index("</dialog>", dialog_start)]
    assert not re.search(r'\smin="[\d.]', dialog_markup)
    assert not re.search(r'\smax="[\d.]', dialog_markup)


def test_the_shown_and_enforced_floor_matches_the_network_actually_selected(html: str) -> None:
    """GigaChat refuses a temperature of exactly 0 that DeepSeek accepts.

    `spec.minimum` alone is the loosest floor across every provider a parameter
    can apply to. Showing and enforcing only that would let the console accept a
    value the network the preset actually names would reject -- a mismatch that
    would only surface later, as a failed generation. `tuningEffectiveMinimum`
    is what closes that gap, and it has to be read by the field renderer, the
    range hint, and the live validator alike -- three separate places a fix
    could be applied to only one of.
    """
    assert "function tuningEffectiveMinimum(spec, provider)" in html
    assert "spec.minimum_by_provider" in html

    for anchor in (
        "function buildTuningParamField(",
        "function tuningRangeText(",
        "function validateTuningDraft(",
    ):
        start = html.index(anchor)
        end = html.index("\n    function ", start + 1)
        body = html[start:end]
        assert "tuningEffectiveMinimum(spec, provider)" in body, (
            f"{anchor} does not consult the per-provider floor"
        )


def test_the_console_talks_to_every_profile_endpoint(html: str) -> None:
    for path in (
        '"/api/moderation/generation/profile"',
        '"/api/moderation/generation/profile/activate"',
        '"/api/moderation/generation/profile/reset"',
        '"/api/moderation/generation/models/refresh"',
    ):
        assert path in html


def test_a_model_id_can_always_be_typed_in(html: str) -> None:
    """A model the provider ships after this release must not need a deploy."""
    start = html.index("function buildTuningModelField(")
    body = html[start : html.index("function buildTuningProviderField(", start)]

    assert '"__custom__"' in body
    assert 'manual.type = "text"' in body
    assert 't("tuning.modelInherit")' not in body
    assert "if (!manual.value.trim())" in body
    assert "manual.value = resolved || current || \"\"" in body
    assert "function hydrateTuningDraft(" in html
    assert "tuningProfile.editor_preset" in html
    assert "function tuningStoredIsSparse(" in html

    save = html[html.index("async function saveTuningPreset(") : html.index("async function deleteTuningPreset(")]
    assert "hydrateTuningDraft(tuningDraft)" in save


def test_the_standard_preset_cannot_be_overwritten_or_deleted(html: str) -> None:
    """Delete and overwrite are refused; the fields themselves stay live.

    Disabling the inputs as well looked safer and was a dead end: the only route
    to a first preset is tuning the standard one and saving it under a name, and
    with the name field disabled that route did not exist. The draft is a clone,
    so editing it cannot reach the computed standard preset anyway.
    """
    start = html.index("function renderTuningDialog(")
    body = html[start : html.index("function selectTuningPreset(", start)]

    assert "tuningDeleteBtn.disabled = !tuningEditable() || tuningDraft.is_default;" in body
    assert 'tuningNameInput.value = tuningDraft.is_default ? "" : tuningDraft.name;' in body

    validate_start = html.index("function validateTuningDraft(")
    validate = html[validate_start : html.index("function renderTuningDialog(", validate_start)]
    assert (
        "tuningSaveBtn.disabled = !tuningEditable() || tuningDraft.is_default || !ok || !named;"
        in validate
    )


def test_the_profile_is_reloaded_on_every_authentication_transition(html: str) -> None:
    """A sign-in, a sign-out and a session restore must not leave a stale preset
    named beside a provider selection that has already been reloaded."""
    assert html.count("await loadProviderSettings();") == html.count(
        "await loadGenerationProfile();"
    )


def test_the_dialog_carries_independent_engine_locks(html: str) -> None:
    """Each engine can stay on the standard preset without a second dialog."""
    start = html.index("function buildTuningLockToggle(")
    body = html[start : html.index("function renderTuningSections(", start)]

    assert '"tuningLockText"' in body
    assert '"tuningLockImage"' in body
    assert "tuningDraft.apply_text = !input.checked" in body
    assert "tuningDraft.apply_image = !input.checked" in body
    assert "tuningDraft.is_default" in body

    hint = html[html.index("function activePresetSideHint(") : html.index("function renderTuningDialog(")]
    assert 't("tuning.hintTextOnly"' in hint
    assert 't("tuning.hintImageOnly"' in hint
    assert 't("tuning.bothLockedHint"' in hint

    save = html[html.index("async function submitTuningDocument(") : html.index("async function saveTuningPreset(")]
    assert "writeProviderHint()" in save


def test_the_console_warns_when_thinking_budget_is_tight(html: str) -> None:
    start = html.index("function writeTuningHint(")
    body = html[start : html.index("function activePresetSideHint(", start)]

    assert "function tuningThinkingBudgetNote(" in body
    assert "function tuningThinkingDefaultNote(" in body
    assert "thinking_safe_max_tokens" in body
    assert 't("tuning.thinkingBudgetHint"' in body
    assert 't("tuning.thinkingDefaultOn"' in body
    assert "16384" not in body


def test_the_form_fills_editor_defaults_and_has_no_blank_rest_state(html: str) -> None:
    """Empty used to mean 'omit'. The form now always shows an effective value."""
    start = html.index("function buildTuningParamField(")
    body = html[start : html.index("function buildTuningModelField(", start)]
    range_start = html.index("function tuningRangeText(")
    range_body = html[range_start : html.index("function assignTuningParam(", range_start)]

    assert "function hydrateTuningDraft(" in html
    assert "function tuningEditorDefault(" in html
    assert "input.addEventListener(\"blur\"" in body
    assert "delete params[spec.name]" not in body
    assert "allowed.indexOf(String(stored))" in body
    assert 't("tuning.thinkingUnset")' not in body
    assert 't("tuning.rangeUnset")' not in range_body
    assert 't("tuning.rangeDefault"' in range_body

    render_start = html.index("function renderTuningSections(")
    render = html[render_start : html.index("function validateTuningDraft(", render_start)]
    assert "spec.providers.indexOf(textKnob)" in render
    assert 't("tuning.localNoParams")' in render


def test_every_tuning_label_is_translated(html: str) -> None:
    """Both dictionaries carry every `tuning.` key the document uses.

    Parity across the whole dictionary is already pinned elsewhere; this fails
    with a message naming the feature when a key is added to only one of them.
    """
    used = set(re.findall(r't\("(tuning\.[a-zA-Z]+)"', html))
    used |= set(re.findall(r'data-i18n(?:-aria)?="(tuning\.[a-zA-Z]+)"', html))
    defined = {
        key: html.count(f'"{key}":') for key in used
    }

    missing = sorted(key for key, count in defined.items() if count < 2)
    assert not missing, f"keys missing a translation in one dictionary: {missing}"
