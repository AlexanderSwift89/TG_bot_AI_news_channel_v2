from __future__ import annotations

import re
from pathlib import Path

from tests import _frontend as fe

ROOT = Path(__file__).resolve().parents[1]

PROMPT_KEYS = (
    "prompts.system",
    "prompts.user",
    "prompts.response",
    "prompts.empty",
    "prompts.round",
)
REVIEW_KEYS = (
    "review.title",
    "review.empty",
    "review.failed",
    "review.ready",
    "review.needsAttention",
    "review.rounds",
    "review.revisions",
    "review.factCheck",
    "review.scores",
    "review.issues",
    "review.advisory",
    "review.error",
    "review.droppedRevision",
    "review.skippedLocal",
    "review.skippedNetwork",
)


def _index_html() -> str:
    return fe.document()


def _i18n_block(html: str, language: str) -> str:
    start = html.index(f'{language}: {{', html.index("const I18N"))
    end = html.index("\n      },", start)
    return html[start:end]


def test_both_editions_ship_the_prompt_and_review_dictionaries() -> None:
    html = _index_html()

    for language in ("ru", "en"):
        block = _i18n_block(html, language)
        for key in PROMPT_KEYS + REVIEW_KEYS:
            assert f'"{key}"' in block, f"{key} missing from the {language} dictionary"


def test_the_prompt_card_labels_are_translated_instead_of_hardcoded() -> None:
    html = _index_html()
    start = html.index("function renderPromptLogs")
    body = html[start : html.index("function renderEditorialReview", start)]

    assert 't("prompts.system")' not in body  # rendered through the block table
    assert '"prompts.system"' in body
    assert '"prompts.response"' in body
    assert 't("prompts.empty")' in body
    # The old hardcoded English literals must be gone.
    assert '= "system"' not in body
    assert '= "user"' not in body
    assert '"(empty)"' not in body


def test_the_prompt_card_shows_the_round_number_and_the_agent_answer() -> None:
    html = _index_html()
    start = html.index("function renderPromptLogs")
    body = html[start : html.index("function renderEditorialReview", start)]

    assert "log.round" in body
    assert 't("prompts.round"' in body
    assert "log.response" in body


def test_a_draft_without_recorded_responses_renders_no_empty_response_block() -> None:
    html = _index_html()
    start = html.index("function renderPromptLogs")
    body = html[start : html.index("function renderEditorialReview", start)]

    assert 'if (key === "prompts.response" && !value) return;' in body


def test_the_editorial_desk_and_the_digest_both_carry_a_quality_panel() -> None:
    html = _index_html()

    assert 'id="editorialReviewBox"' in html
    assert 'id="digestEditorialReview"' in html
    # The panel sits above the raw prompt dialogue in both places.
    assert html.index('id="editorialReviewBox"') < html.index('id="promptLogsBox"')
    assert html.index('id="digestEditorialReview"') < html.index('id="digestPromptLogs"')


def test_the_quality_panel_renders_the_verdict_scores_and_unresolved_issues() -> None:
    html = _index_html()
    start = html.index("function renderEditorialReview")
    body = html[start : html.index("function uniqueSourceLinks", start)]

    assert "review.ready" in body
    assert "review.needsAttention" in body
    assert "review.failed" in body
    assert "unresolved_issues" in body
    assert "review.scores" in body
    assert "advisory_notes" in body
    assert "fact_check_ran" in body
    assert "unreviewed_revision_dropped" in body


def test_an_empty_review_explains_local_and_network_skips() -> None:
    html = _index_html()
    start = html.index("function renderEditorialReview")
    body = html[start : html.index("function uniqueSourceLinks", start)]

    assert 't("review.skippedNetwork"' in body
    assert 't("review.skippedLocal")' in body
    assert "extras.content_generation_error" in body
    assert 'extras.content_provider === "local"' in body


def test_decision_history_empty_states_are_translated() -> None:
    html = _index_html()
    start = html.index("async function loadDecisionEvents")
    body = html[start : html.index("async function loadDraftEvents", start)]

    assert 't("common.historyEmpty")' in body
    assert 't("common.historyNone")' in body
    assert "Decision history: no moderation events yet." not in body
    assert "Decision history: awaiting moderator action." not in body


def test_the_quality_panel_is_wired_into_the_draft_and_the_digest_views() -> None:
    html = _index_html()

    assert "renderEditorialReview(editorialReviewBox, draft.editorial_review," in html
    assert "renderEditorialReview(digestEditorialReview, digest.editorial_review," in html
    assert "content_generation_error: draft.content_generation_error" in html


CHAIN_KEYS = (
    "review.factCheckEvery",
    "review.chain.title",
    "review.chain.round",
    "review.chain.author.post_summary",
    "review.chain.author.editorial_revision",
    "review.chain.author.moderator_revision",
    "review.chain.author.stored_text",
    "review.chain.editorApprove",
    "review.chain.editorRevise",
    "review.chain.factCheck",
    "review.chain.factCheckFailed",
    "review.chain.factCheckOff",
    "review.chain.published",
    "review.chain.incomplete",
    "review.chain.postTrimmed",
    "review.chain.postPadded",
    "review.claims.title",
    "review.claims.status.unsupported",
)


def test_the_quality_panel_shows_the_chain_round_by_round() -> None:
    """`openspec/changes/editorial-chain-handoff-v1`: who read which version, and what is published."""

    html = _index_html()
    for language in ("ru", "en"):
        block = _i18n_block(html, language)
        for key in CHAIN_KEYS:
            assert f'"{key}"' in block, f"{key} missing from the {language} dictionary"

    start = html.index("function renderReviewChain")
    body = html[start : html.index("function uniqueSourceLinks", start)]
    for field in ("review.chain", "published_round", "fact_check_complete", "post_loop", "review.claims"):
        assert field in body, field
    # Claims are the model's quotes: text nodes only, never markup.
    assert "innerHTML" not in body
    panel = html[html.index("function renderEditorialReview") : start]
    assert "renderReviewChain(panel, review, extras);" in panel
    assert "content_generation_error: digest.content_generation_error" in html
    # Clearing the selection must clear the panel too.
    assert html.count("renderEditorialReview(editorialReviewBox, null)") == 1
    assert html.count("renderEditorialReview(digestEditorialReview, null)") == 1


def test_the_panel_styles_cover_every_verdict_state() -> None:
    html = fe.styles()

    # A loop that read no verdict is a failure and uses `is-attention` (`structured-answers-v1`).
    for selector in (".review-panel", ".review-badge.is-ready", ".review-badge.is-attention",
                     ".review-score.is-low", ".review-list"):
        assert selector in html, f"{selector} has no styling"


def test_the_remaining_prompt_empty_states_are_localised() -> None:
    html = _index_html()

    # These were passed to renderPromptLogs as bare English literals, so the
    # Russian edition showed them untranslated.
    for literal in (
        '"No prompt logs are available for this draft."',
        '"No prompt logs are available for this digest."',
        '          "Select a week to inspect the prompts used to generate its digest.",',
    ):
        assert literal not in html, f"{literal} should go through t()"


def test_every_review_placeholder_has_a_matching_translation_variable() -> None:
    html = _index_html()
    ru = _i18n_block(html, "ru")
    en = _i18n_block(html, "en")

    for key in (
        "review.rounds",
        "review.revisions",
        "review.error",
        "review.skippedNetwork",
        "prompts.round",
    ):
        ru_value = re.search(rf'"{re.escape(key)}": "([^"]*)"', ru)
        en_value = re.search(rf'"{re.escape(key)}": "([^"]*)"', en)
        assert ru_value and en_value
        assert set(re.findall(r"\{(\w+)\}", ru_value.group(1))) == set(
            re.findall(r"\{(\w+)\}", en_value.group(1))
        )
