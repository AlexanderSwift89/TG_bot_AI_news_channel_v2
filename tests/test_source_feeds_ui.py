"""«Источники дня»: the administrator lists the feeds of the owner on the selector.

Step DS-0b.1 of the Discovery v2 stage 2 plan. The card stands with the other
settings of one owner in «Контроль выпуска», is the administrator's alone, and
asks nothing under «Все владельцы (обзор)» or in a moderator's console. The
behavioural cases run the real block of `app.js` under node.
"""

from __future__ import annotations

import json

from app.source_feeds import MAX_FEED_URL_CHARS, MAX_SOURCE_FEEDS
from tests import _frontend as fe

BLOCK_START = "// --- the feeds of an owner's day (step DS-0b.1)"
BLOCK_END = "async function loadProviderSettings("


def _tag(markup: str, element_id: str) -> str:
    start = markup.rindex("<", 0, markup.index(f'id="{element_id}"'))
    return markup[start : markup.index(">", start) + 1]


# --- the markup and the dictionary -----------------------------------------------------


def test_the_card_is_the_administrators_and_belongs_to_one_owner() -> None:
    markup = fe.index()
    panel = _tag(markup, "opsSourceFeedsPanel")

    for token in ("md-expansion", "admin-only", "hidden", "data-owner-single"):
        assert token in panel, token
    # With the other settings of one owner in «Контроль выпуска», after the quota.
    ops = markup[markup.index('<section id="ops"') : markup.index('<section id="usage"')]
    assert ops.index('id="opsQuotaPanel"') < ops.index('id="opsSourceFeedsPanel"') < ops.index('id="opsSurfacesPanel"')
    body = markup[markup.index('id="opsSourceFeedsPanel"') : markup.index('id="opsSurfacesPanel"')]
    field = _tag(body, "sourceFeedsInput")
    assert field.startswith("<textarea") and 'aria-describedby="sourceFeedsHint"' in field
    assert 'spellcheck="false"' in field
    # Room for the longest list the service takes, one address a line.
    assert f'maxlength="{MAX_SOURCE_FEEDS * (MAX_FEED_URL_CHARS + 1)}"' in field
    assert 'class="btn approve" id="saveSourceFeedsBtn"' in body
    assert 'class="btn" id="resetSourceFeedsBtn"' in body
    hint = _tag(body, "sourceFeedsHint")
    assert 'role="status"' in hint and 'data-i18n="sourceFeeds.loading"' in hint
    # The overview says why in the card's own status line, not in a static note.
    assert "owner-scope-note" not in body
    # The top-up of a short day (step DS-0b.2) is the same card's switch.
    switch = _tag(body, "sourceFeedsAiTopUp")
    assert switch.startswith("<input") and 'type="checkbox"' in switch
    assert '<label class="edit-toggle" for="sourceFeedsAiTopUp">' in body
    assert 'data-i18n="sourceFeeds.aiTopUp"' in body


def test_the_card_keys_exist_in_both_languages() -> None:
    dictionary = fe.i18n()

    for key in (
        "sourceFeeds.title", "sourceFeeds.about", "sourceFeeds.field", "sourceFeeds.save",
        "sourceFeeds.reset", "sourceFeeds.loading", "sourceFeeds.loadFailed", "sourceFeeds.hintShared",
        "sourceFeeds.hintCustom", "sourceFeeds.storedError", "sourceFeeds.saved", "sourceFeeds.resetDone",
        "sourceFeeds.saveFailed", "error.source_feeds_invalid", "sourceFeeds.aiTopUp", "sourceFeeds.aiTopUpOn",
        "sourceFeeds.aiTopUpOff", "sourceFeeds.aiTopUpSaved", "sourceFeeds.aiTopUpCleared",
    ):
        assert dictionary.count(f'"{key}"') == 2, key


def test_the_card_is_wired_into_the_console() -> None:
    script = fe.script()

    reload_views = fe.function_body(script, "async function reloadOwnedViews(", "bootstrap();")
    assert "await loadSourceFeeds();" in reload_views
    rerender = fe.function_body(script, "function rerenderForLanguage(", "function bindCoverFallback(")
    assert "renderSourceFeeds(sourceFeeds);" in rerender
    assert "bindSourceFeedsControls();" in fe.function_body(script, "async function bootstrap(", "async function reloadOwnedViews(")
    assert 'setExpansionState("opsSourceFeedsState", firstSentence("sourceFeedsHint"));' in script


# --- the behaviour ----------------------------------------------------------------------


def _harness(*, is_admin: bool, scope: str, fetch: str, body: str) -> str:
    script = fe.script()
    return (
        "function stub(name) {\n"
        "  return { name, value: '', disabled: false, textContent: '', attrs: {},\n"
        "    listeners: {},\n"
        "    setAttribute(key, value) { this.attrs[key] = String(value); },\n"
        "    removeAttribute(key) { delete this.attrs[key]; },\n"
        "    addEventListener(kind, handler) { this.listeners[kind] = handler; } };\n"
        "}\n"
        "const nodes = {};\n"
        "globalThis.document = { activeElement: null, getElementById: (id) => (nodes[id] = nodes[id] || stub(id)) };\n"
        f"let isAdmin = {'true' if is_admin else 'false'};\n"
        "let isModeratorAuthorized = true;\n"
        f"let ownerScope = {json.dumps(scope)};\n"
        "const OWNER_SCOPE_ALL = 'all';\n"
        "const seen = { requests: [], toasts: [], failures: 0 };\n"
        "function t(key, params) { return params ? `${key}:${JSON.stringify(params)}` : key; }\n"
        "function formatPlanStamp(value) { return value || ''; }\n"
        "function showToast(message, kind) { seen.toasts.push([kind, message]); }\n"
        "function reportLoadFailure() { seen.failures += 1; }\n"
        "function markFieldInvalid(input, invalid) {"
        " if (invalid) input.setAttribute('aria-invalid', 'true'); else input.removeAttribute('aria-invalid'); }\n"
        "async function apiFetch(url, options = {}) {\n"
        "  seen.requests.push({ url, method: options.method || 'GET', body: options.body ? JSON.parse(options.body) : null });\n"
        f"  {fetch}\n"
        "}\n"
        + fe.function_body(script, "function ownerScopeIsAll(", "function withOwnerScope(")
        + fe.function_body(script, BLOCK_START, BLOCK_END)
        + "(async () => {\n"
        + body
        + "\n  console.log(JSON.stringify({ ...seen, field: nodes.sourceFeedsInput.value,"
        " invalid: nodes.sourceFeedsInput.attrs['aria-invalid'] || null, hint: nodes.sourceFeedsHint.textContent,"
        " saveDisabled: nodes.saveSourceFeedsBtn.disabled, resetDisabled: nodes.resetSourceFeedsBtn.disabled,"
        " topUpChecked: Boolean(nodes.sourceFeedsAiTopUp.checked), topUpDisabled: nodes.sourceFeedsAiTopUp.disabled }));\n"
        "})();\n"
    )


CARD = {
    "feeds": ["https://mortgage-news.example/rss"],
    "is_custom": True,
    "shared_feeds_count": 9,
    "updated_at": "2026-10-12T06:00:00",
    "updated_by": "admin:alexa",
    "max_feeds": 20,
    "max_url_chars": 500,
    "feeds_error": None,
    "ai_top_up": False,
    "ai_top_up_is_custom": False,
}


def test_one_owner_gets_the_card_and_its_list() -> None:
    seen = json.loads(
        fe.run_node(_harness(is_admin=True, scope="acc-42", fetch=f"return {json.dumps(CARD)};", body="await loadSourceFeeds();"))
    )

    assert [request["url"] for request in seen["requests"]] == ["/api/moderation/source-feeds"]
    assert seen["field"] == "https://mortgage-news.example/rss"
    assert seen["hint"].startswith("sourceFeeds.hintCustom:")
    assert seen["hint"].endswith(" sourceFeeds.aiTopUpOff")
    assert seen["saveDisabled"] is False and seen["resetDisabled"] is False
    assert seen["topUpChecked"] is False and seen["topUpDisabled"] is False


def test_the_switch_saves_on_change_and_keeps_the_list_being_typed() -> None:
    switched = dict(CARD, ai_top_up=True, ai_top_up_is_custom=True)
    seen = json.loads(
        fe.run_node(
            _harness(
                is_admin=True,
                scope="acc-42",
                fetch=f"return options.method === 'POST' ? {json.dumps(switched)} : {json.dumps(CARD)};",
                body=(
                    "await loadSourceFeeds();\n"
                    "bindSourceFeedsControls();\n"
                    "nodes.sourceFeedsInput.value = 'https://typed.example/rss';\n"
                    "nodes.sourceFeedsAiTopUp.checked = true;\n"
                    "await nodes.sourceFeedsAiTopUp.listeners.change();"
                ),
            )
        )
    )

    (post,) = [request for request in seen["requests"] if request["method"] == "POST"]
    assert post == {"url": "/api/moderation/source-feeds/ai-top-up", "method": "POST", "body": {"enabled": True}}
    assert seen["topUpChecked"] is True
    assert seen["hint"].endswith(" sourceFeeds.aiTopUpOn")
    assert seen["field"] == "https://typed.example/rss"
    assert seen["toasts"] == [["success", "sourceFeeds.aiTopUpSaved"]]


def test_a_refused_switch_goes_back_to_the_stored_state() -> None:
    seen = json.loads(
        fe.run_node(
            _harness(
                is_admin=True,
                scope="acc-42",
                fetch=f"if (options.method === 'POST') throw new Error('offline'); return {json.dumps(CARD)};",
                body=(
                    "await loadSourceFeeds();\n"
                    "nodes.sourceFeedsAiTopUp.checked = true;\n"
                    "await saveAiTopUp(true);"
                ),
            )
        )
    )

    assert seen["topUpChecked"] is False
    assert [kind for kind, _ in seen["toasts"]] == ["error"]


def test_the_overview_and_a_moderator_ask_for_nothing() -> None:
    overview = json.loads(
        fe.run_node(_harness(is_admin=True, scope="all", fetch=f"return {json.dumps(CARD)};", body="await loadSourceFeeds();"))
    )
    moderator = json.loads(
        fe.run_node(_harness(is_admin=False, scope="own", fetch=f"return {json.dumps(CARD)};", body="await loadSourceFeeds();"))
    )

    assert overview["requests"] == [] and moderator["requests"] == []
    assert overview["hint"] == "owner.singleOnly"
    assert overview["saveDisabled"] is True and moderator["saveDisabled"] is True
    assert overview["topUpDisabled"] is True and overview["topUpChecked"] is False
    assert overview["field"] == "" and moderator["hint"] == ""


def test_a_save_sends_one_address_a_line_and_the_reset_an_empty_list() -> None:
    saved = dict(CARD, feeds=["https://a.example/rss", "https://b.example/rss"])
    seen = json.loads(
        fe.run_node(
            _harness(
                is_admin=True,
                scope="acc-42",
                fetch=f"return options.method === 'POST' ? {json.dumps(saved)} : {json.dumps(CARD)};",
                body=(
                    "await loadSourceFeeds();\n"
                    "bindSourceFeedsControls();\n"
                    "nodes.sourceFeedsInput.value = '  https://a.example/rss \\r\\n\\n https://b.example/rss\\n';\n"
                    "await nodes.saveSourceFeedsBtn.listeners.click();\n"
                    "await nodes.resetSourceFeedsBtn.listeners.click();"
                ),
            )
        )
    )

    posts = [request for request in seen["requests"] if request["method"] == "POST"]
    assert [post["url"] for post in posts] == ["/api/moderation/source-feeds"] * 2
    assert posts[0]["body"] == {"feeds": ["https://a.example/rss", "https://b.example/rss"]}
    assert posts[1]["body"] == {"feeds": []}
    assert [kind for kind, _ in seen["toasts"]] == ["success", "success"]


def test_a_refused_list_stays_as_typed_with_the_reason_under_it() -> None:
    refusal = (
        "const error = new Error('error.source_feeds_invalid:line 2');"
        " error.code = 'source_feeds_invalid'; throw error;"
    )
    seen = json.loads(
        fe.run_node(
            _harness(
                is_admin=True,
                scope="acc-42",
                fetch=f"if (options.method === 'POST') {{ {refusal} }} return {json.dumps(CARD)};",
                body=(
                    "await loadSourceFeeds();\n"
                    "nodes.sourceFeedsInput.value = 'https://fine.example/rss\\nftp://not.example/rss';\n"
                    "await saveSourceFeeds(sourceFeedsLines(nodes.sourceFeedsInput.value));"
                ),
            )
        )
    )

    assert seen["field"] == "https://fine.example/rss\nftp://not.example/rss"
    assert seen["invalid"] == "true"
    assert seen["hint"] == "error.source_feeds_invalid:line 2"
    assert seen["toasts"] == []
    assert seen["saveDisabled"] is False
