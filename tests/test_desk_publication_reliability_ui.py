"""The console side of `test_desk_publication_reliability.py`, pinned on `index.html`.

Four things the same week's review asked for on the desk:

* a progress bar while an adaptation runs -- automatic or pressed by hand;
* a preset is switched by an explicit button after a confirmation, and the
  card always says which preset is in force;
* the LLM field names the model id the active preset will send;
* a day opens on the post that is on the site, or cleared for it, and not
  on the newest version.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest


INDEX_HTML = Path(__file__).resolve().parents[1] / "app" / "static" / "index.html"


@pytest.fixture(scope="module")
def html() -> str:
    return INDEX_HTML.read_text(encoding="utf-8")


def _i18n_block(html: str, language: str) -> str:
    start = html.index(f"{language}: {{", html.index("const I18N"))
    end = html.index("\n      },", start)
    return html[start:end]


# ------------------------------------------------------------------ progress bar


def test_every_surface_panel_and_the_version_dialog_carry_a_progress_bar(html: str) -> None:
    for block, label, bar in (
        ("surfaceProgress", "surfaceProgressLabel", "surfaceProgressBar"),
        ("digestSurfaceProgress", "digestSurfaceProgressLabel", "digestSurfaceProgressBar"),
        ("surfaceEditProgress", "surfaceEditProgressLabel", "surfaceEditProgressBar"),
    ):
        assert f'class="surface-progress" id="{block}" hidden' in html
        assert f'id="{label}" role="status" aria-live="polite"' in html
        assert f'<progress class="surface-progress-bar" id="{bar}"' in html


def test_the_panels_are_wired_to_their_own_progress_blocks(html: str) -> None:
    post = html[html.index('createSurfacePanel("post"') : html.index('createSurfacePanel("digest"')]
    digest = html[html.index('createSurfacePanel("digest"') : html.index("const surfacePanels = [")]
    assert 'progress: "surfaceProgress"' in post
    assert 'progress: "digestSurfaceProgress"' in digest


def test_the_automatic_job_drives_a_determinate_bar_and_polls_while_it_runs(html: str) -> None:
    start = html.index("function renderAdaptation()")
    body = html[start : html.index("function render()", start)]
    assert 'job.status === "pending"' in body
    assert 'job.status === "running"' in body
    assert "job.done" in body and "job.total" in body
    assert "setTimeout(" in body and "SURFACE_ADAPT_POLL_MS" in body
    # The reload that the poll triggers reads the same endpoint the panel
    # loads from, which is where `adaptation` is reported.
    assert "panel.adaptation = payload.adaptation || null;" in html


def test_a_manual_adapt_shows_an_indeterminate_bar_then_how_it_ended(html: str) -> None:
    start = html.index("async function run(entry, action)")
    body = html[start : html.index("async function publishAll(", start)]
    assert 'panel.progress.show(t("surfaces.adaptingFor", { surface: surfaceLabel(holder) }), null);' in body
    assert '"surfaces.adaptDone"' in body
    assert '"surfaces.adaptFailed"' in body
    # `null` removes the `value` attribute, which is what makes `<progress>` indeterminate.
    helper = html[html.index("function createSurfaceProgress(") : html.index("function createSurfacePanel(")]
    assert 'bar.removeAttribute("value")' in helper


def test_the_version_dialog_repeats_the_outcome_where_the_moderator_looks(html: str) -> None:
    start = html.index('const adaptBtn = document.getElementById("surfaceEditAdaptBtn")')
    body = html[start : html.index("if (surfaceReviewAgainBtn)", start)]
    assert "surfaceEditProgress.show(" in body
    assert "context.panel.progress.outcome()" in body
    assert "adaptBtn.disabled = true;" in body


def test_a_failed_automatic_adaptation_is_written_on_the_row(html: str) -> None:
    assert "if (entry.adapt_error) {" in html
    assert 't("surfaces.adaptError", { detail: entry.adapt_error })' in html


# ------------------------------------------------------------------ preset switching


def test_the_preset_is_applied_by_a_button_not_by_the_list(html: str) -> None:
    assert 'id="applyPresetBtn"' in html
    assert 'presetSelect.addEventListener("change", () => renderPresetChoice());' in html
    assert 'applyPresetBtn.addEventListener("click", () => applyChosenPreset());' in html
    # The old wiring, which activated on the change event, is gone.
    assert 'presetSelect.addEventListener("change", () => activateTuningPreset' not in html


def test_switching_asks_first_and_names_the_preset(html: str) -> None:
    start = html.index("async function applyChosenPreset()")
    body = html[start : html.index("async function loadGenerationProfile()", start)]
    assert 'window.confirm(t("tuning.confirmActivate", { name: presetDisplayName(chosen) }))' in body
    # The dialog's "Make active" asks the same question.
    dialog = html[html.index("async function activateTuningDraft()") : html.index("async function resetTuningProfile()")]
    assert 'window.confirm(t("tuning.confirmActivate"' in dialog
    assert 'tuningActivateBtn.addEventListener("click", () => activateTuningDraft());' in html


def test_the_card_always_names_the_active_preset(html: str) -> None:
    assert 'id="presetActive" role="status"' in html
    start = html.index("function renderPresetChoice()")
    body = html[start : html.index("function renderPresetSelect()", start)]
    assert 't("tuning.activeLine"' in body
    assert 't("tuning.pendingChoice"' in body
    assert "applyPresetBtn.disabled = !editable || !pending;" in body


def test_switching_from_the_card_no_longer_depends_on_the_dialog_having_been_opened(html: str) -> None:
    """The regression behind "the chosen preset is not saved".

    `renderTuningDialog()` reads `tuningDraft`, which exists only after the
    dialog has been opened once; switching from the card before that threw
    and the request never left the browser.
    """
    start = html.index("async function activateTuningPreset(presetId)")
    body = html[start : html.index("async function activateTuningDraft()", start)]
    assert "if (!tuningDraft) selectTuningPreset(tuningProfile.active_preset_id);" in body
    assert body.index("if (!tuningDraft)") < body.index("renderTuningDialog();")


def test_the_llm_field_names_the_model_the_preset_will_send(html: str) -> None:
    start = html.index("function providerOptionLabel(option)")
    body = html[start : html.index("function renderProviderSettings(data)", start)]
    assert 'option.label + " · " + option.model' in body
    assert "providerOptionLabel(option)" in body
    # After a switch the providers card is re-read, so the labels change with it.
    activate = html[html.index("async function activateTuningPreset(presetId)") : html.index("async function activateTuningDraft()")]
    assert "await loadProviderSettings();" in activate


# ------------------------------------------------------------------ which post a day opens on


def test_a_day_opens_on_the_public_post_then_the_approved_one(html: str) -> None:
    start = html.index("function defaultDraftForDay(drafts)")
    body = html[start : html.index("function renderQueue()", start)]
    assert 'draft.publication_visibility === "public"' in body
    assert 'DESK_OPEN_RANK = ["published", "approved", "awaiting_moderation", "expired_sla"]' in html
    assert "selectedDraftId = defaultDraftForDay(pendingDrafts).draft_id;" in html
    assert "selectedDraftId = pendingDrafts[0].draft_id;" not in html


# ------------------------------------------------------------------ digest cover


def test_the_digest_says_when_its_cover_is_borrowed(html: str) -> None:
    assert 'digest.image_fallback === "inherited_post_cover"' in html
    assert 't("digest.coverInherited", { detail })' in html


# ------------------------------------------------------------------ dictionaries


@pytest.mark.parametrize(
    "key",
    [
        "surfaces.adaptDone",
        "surfaces.adaptFailed",
        "surfaces.autoAdaptPending",
        "surfaces.autoAdaptRunning",
        "surfaces.autoAdaptDone",
        "surfaces.autoAdaptFailed",
        "surfaces.adaptError",
        "tuning.apply",
        "tuning.activeUnknown",
        "tuning.activeLine",
        "tuning.activeStandard",
        "tuning.pendingChoice",
        "tuning.confirmActivate",
        "digest.coverInherited",
        "digest.coverInheritedReason",
    ],
)
def test_both_editions_carry_the_new_strings(html: str, key: str) -> None:
    for language in ("ru", "en"):
        assert f'"{key}":' in _i18n_block(html, language), (language, key)


def test_the_placeholders_match_between_editions(html: str) -> None:
    ru = _i18n_block(html, "ru")
    en = _i18n_block(html, "en")
    for key in ("surfaces.autoAdaptRunning", "surfaces.autoAdaptFailed", "tuning.activeLine"):
        ru_line = re.search(rf'"{re.escape(key)}": "(.*)",', ru).group(1)
        en_line = re.search(rf'"{re.escape(key)}": "(.*)",', en).group(1)
        assert set(re.findall(r"\{(\w+)\}", ru_line)) == set(re.findall(r"\{(\w+)\}", en_line)), key
