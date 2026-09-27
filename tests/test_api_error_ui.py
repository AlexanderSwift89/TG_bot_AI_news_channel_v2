"""What the console does with a failed request.

`apiFetch` used to throw `Error(detail)` and lose the status code, so a 401 of
an expired session (revoked in another tab, timed out) was indistinguishable
from a validation message: eight loaders swallowed it into an empty desk,
"Approve" showed "Action failed: unauthorized", and the console kept drawing a
signed-in view of a session the service had already forgotten. A network
failure reached the moderator as the browser's English `Failed to fetch`.

These run the real `apiFetch` under node with `fetch` replaced.
"""

from __future__ import annotations

import json
import re

from tests import _frontend as fe


def _api_fetch_slice() -> str:
    return fe.function_body(fe.script(), "class ApiError", "function formatDate(")


def _harness(responses: str, *, signed_in: bool = True) -> str:
    return (
        "const calls = { toasts: [], refreshed: 0, dialogs: 0 };\n"
        "const apiBaseUrl = 'https://api.example.test';\n"
        f"let hasAccount = {'true' if signed_in else 'false'};\n"
        f"let isModeratorAuthorized = {'true' if signed_in else 'false'};\n"
        "let isAdmin = false;\n"
        "function t(key, params) { return params ? `${key}:${JSON.stringify(params)}` : key; }\n"
        "function showToast(message, tone) { calls.toasts.push([message, tone]); }\n"
        "function refreshAuthUi() { calls.refreshed += 1; }\n"
        "function openAuthDialog() { calls.dialogs += 1; }\n"
        # `apiFetch` asks the owner-scope block which owner a request is about.
        # That block binds the selector and needs a document, which this harness
        # has none of; the scope itself is covered by `test_owner_console_ui.py`.
        "function withOwnerScope(url) { return url; }\n"
        f"{responses}\n"
        + _api_fetch_slice()
    )


def _fetch_returning(status: int, body: str) -> str:
    return (
        "globalThis.fetch = async (url, options) => ({\n"
        f"  ok: {str(200 <= status < 300).lower()}, status: {status},\n"
        f"  text: async () => {json.dumps(body)},\n"
        "});\n"
    )


def test_a_failed_request_keeps_its_status_and_detail() -> None:
    script = (
        _harness(_fetch_returning(409, '{"detail": "material is not approved"}'))
        + """
apiFetch("/api/moderation/x/publish", { method: "POST" }).then(
  () => console.log(JSON.stringify({ thrown: false })),
  (error) => console.log(JSON.stringify({
    thrown: true, isApiError: error instanceof ApiError, name: error.name,
    status: error.status, detail: error.detail, message: error.message,
    toasts: calls.toasts, refreshed: calls.refreshed,
  })),
);
"""
    )
    payload = json.loads(fe.run_node(script))

    assert payload["thrown"] and payload["isApiError"] and payload["name"] == "ApiError"
    assert payload["status"] == 409
    assert payload["detail"] == "material is not approved"
    # Callers read `error.message`, as before.
    assert payload["message"] == "material is not approved"
    # A 409 is the caller's business: nothing about the session moves.
    assert payload["toasts"] == [] and payload["refreshed"] == 0


def test_a_401_while_signed_in_resets_the_session_once() -> None:
    """Several loaders fire together after a tab switch, so several 401s
    arrive: one reset, one toast, one login dialog -- then every error still
    propagates to its caller."""

    script = (
        _harness(_fetch_returning(401, '{"detail": "unauthorized"}'))
        + """
Promise.allSettled([
  apiFetch("/api/moderation/dates"),
  apiFetch("/api/moderation/pending?date=2026-09-18"),
  apiFetch("/api/moderation/digests"),
]).then((results) => console.log(JSON.stringify({
  statuses: results.map((r) => r.status === "rejected" ? r.reason.status : "ok"),
  signedIn: hasAccount || isModeratorAuthorized || isAdmin,
  toasts: calls.toasts, refreshed: calls.refreshed, dialogs: calls.dialogs,
})));
"""
    )
    payload = json.loads(fe.run_node(script))

    assert payload["statuses"] == [401, 401, 401]
    assert payload["signedIn"] is False
    assert payload["toasts"] == [["auth.sessionExpired", "error"]]
    assert payload["refreshed"] == 1 and payload["dialogs"] == 1


def test_a_401_from_the_auth_routes_is_the_callers_business() -> None:
    """A wrong password or a wrong code is a 401 too. The login form shows
    its own message; the session reset must not fire on top of it."""

    script = (
        _harness(_fetch_returning(401, '{"detail": "invalid credentials"}'), signed_in=False)
        + """
apiFetch("/api/auth/login", { method: "POST" }).catch((error) => console.log(JSON.stringify({
  status: error.status, toasts: calls.toasts, refreshed: calls.refreshed, dialogs: calls.dialogs,
})));
"""
    )
    payload = json.loads(fe.run_node(script))

    assert payload["status"] == 401
    assert payload["toasts"] == [] and payload["refreshed"] == 0 and payload["dialogs"] == 0


def test_a_network_failure_is_named_in_the_moderators_language() -> None:
    script = (
        _harness("globalThis.fetch = async () => { throw new TypeError('Failed to fetch'); };")
        + """
apiFetch("/api/moderation/pending").catch((error) => console.log(JSON.stringify({
  isApiError: error instanceof ApiError, status: error.status, message: error.message,
  cause: error.payload.cause,
})));
"""
    )
    payload = json.loads(fe.run_node(script))

    assert payload["isApiError"] and payload["status"] == 0
    assert payload["message"] == "common.networkFailed"
    assert "Failed to fetch" in payload["cause"]


def test_a_non_json_error_body_is_the_detail() -> None:
    script = (
        _harness(_fetch_returning(502, "<html>Bad Gateway</html>"))
        + """
apiFetch("/api/moderation/pending").catch((error) => console.log(JSON.stringify({
  status: error.status, message: error.message,
})));
"""
    )
    payload = json.loads(fe.run_node(script))

    assert payload["status"] == 502
    assert payload["message"] == "<html>Bad Gateway</html>"


def _validation_refusal(detail: list, *, i18n: str = "") -> dict:
    script = (
        i18n
        + _harness(_fetch_returning(422, json.dumps({"detail": detail})))
        + """
apiFetch("/api/admin/accounts", { method: "POST" }).catch((error) => console.log(JSON.stringify({
  isApiError: error instanceof ApiError, status: error.status, message: error.message,
  fields: error.fields, detail: error.detail, code: error.code, toasts: calls.toasts,
})));
"""
    )
    return json.loads(fe.run_node(script))


def test_a_validation_refusal_reads_as_a_sentence_not_an_object() -> None:
    """A pydantic 422 carries a list in `detail`. `Error(list)` made its
    message "[object Object]", which is what an administrator read after
    inviting the login `ab` (form-input-contracts-v1)."""

    detail = [
        {"loc": ["body", "login"], "msg": "String should have at least 3 characters", "type": "string_too_short"},
        {"loc": ["body", "email"], "msg": "String should have at least 3 characters", "type": "string_too_short"},
        {"loc": ["body", "login"], "msg": "again", "type": "value_error"},
    ]
    out = _validation_refusal(
        detail,
        i18n="const I18N = { ru: { 'field.login': 'Login', 'field.email': 'E-mail' } };\n",
    )

    assert out["isApiError"] and out["status"] == 422
    assert "[object Object]" not in out["message"]
    # Two fields take the plural line: «проверьте поля: …», not «поле: A, B».
    assert out["message"] == 'error.validationMany:{"fields":"field.login, field.email"}'
    assert out["fields"] == ["login", "email"]
    # `detail` stays the service's list: the landing page reads it the same way.
    assert out["detail"] == detail
    assert out["code"] == ""
    assert out["toasts"] == []


def test_one_refused_field_takes_the_singular_line() -> None:
    out = _validation_refusal(
        [{"loc": ["body", "login"], "msg": "too short", "type": "string_too_short"}],
        i18n="const I18N = { ru: { 'field.login': 'Login' } };\n",
    )
    assert out["message"] == 'error.validation:{"fields":"field.login"}'


def test_the_validation_lines_read_for_one_field_and_for_several() -> None:
    i18n = fe.i18n()
    russian = i18n[i18n.index("ru: {") : i18n.index("en: {")]
    english = i18n[i18n.index("en: {") :]

    def entry(dictionary: str, key: str) -> str:
        match = re.search(rf'"{re.escape(key)}":\s*"([^"]*)"', dictionary)
        assert match, key
        return match.group(1)

    assert "проверьте поле: {fields}" in entry(russian, "error.validation")
    assert "проверьте поля: {fields}" in entry(russian, "error.validationMany")
    assert "check the field: {fields}" in entry(english, "error.validation")
    assert "check the fields: {fields}" in entry(english, "error.validationMany")


def test_a_refusal_naming_no_known_field_reads_as_the_generic_line() -> None:
    """The API's identifiers are not the reader's words: a field without a
    dictionary label is not named, and a malformed body names none at all."""

    unknown = _validation_refusal([{"loc": ["body", "request_id"], "msg": "too long", "type": "string_too_long"}])
    assert unknown["message"] == "error.validationGeneric"
    assert unknown["fields"] == ["request_id"]

    malformed = _validation_refusal([{"loc": ["body", 12], "msg": "JSON decode error", "type": "json_invalid"}])
    assert malformed["message"] == "error.validationGeneric"
    assert malformed["fields"] == []

    whole_body = _validation_refusal([{"loc": ["body"], "msg": "closing a lead needs a reason", "type": "value_error"}])
    assert whole_body["fields"] == []


def test_the_field_is_the_name_after_the_source_even_for_a_key_or_a_query() -> None:
    out = _validation_refusal([
        {"loc": ["body", "config", "chat_id", "[key]"], "msg": "too long", "type": "string_too_long"},
        {"loc": ["query", "date_from"], "msg": "too long", "type": "string_too_long"},
        {"loc": ["body", "surface_ids", 0], "msg": "too long", "type": "string_too_long"},
    ])
    assert out["fields"] == ["config", "date_from", "surface_ids"]


def test_a_coded_refusal_has_no_fields() -> None:
    script = (
        _harness(_fetch_returning(422, json.dumps({"detail": "monthly budget must be a number", "code": "budget_invalid"})))
        + """
apiFetch("/x", { method: "PUT" }).catch((error) => console.log(JSON.stringify({ fields: error.fields })));
"""
    )
    assert json.loads(fe.run_node(script)) == {"fields": []}


def test_the_two_new_keys_exist_in_both_dictionaries() -> None:
    html = fe.document()
    russian = html[html.index("ru: {"):html.index("en: {")]
    english = html[html.index("en: {"):html.index("const LANGUAGE_STORAGE_KEY")]
    for key in ('"auth.sessionExpired"', '"common.networkFailed"'):
        assert key in russian, key
        assert key in english, key


def test_a_failed_loader_is_announced_once_per_burst() -> None:
    """Eight panels load together after a tab switch; an outage is one toast,
    not eight, and a dead session (401) is `apiFetch`'s to announce."""

    helper = fe.function_body(fe.script(), "let loadFailureAnnouncedAt = 0;", "async function apiFetch(")
    script = (
        "const calls = { toasts: [] };\n"
        "function t(key, params) { return params ? `${key}:${JSON.stringify(params)}` : key; }\n"
        "function showToast(message, tone) { calls.toasts.push([message, tone]); }\n"
        "let now = 1_000_000; Date.now = () => now;\n"
        + helper
        + """
reportLoadFailure({ status: 401, message: "unauthorized" });
reportLoadFailure({ status: 0, message: "common.networkFailed" });
reportLoadFailure({ status: 502, message: "Bad Gateway" });
now += 2000;
reportLoadFailure({ status: 500, message: "internal server error" });
console.log(JSON.stringify(calls.toasts));
"""
    )
    toasts = json.loads(fe.run_node(script))

    assert toasts == [
        ["common.loadFailed:{\"detail\":\"common.networkFailed\"}", "error"],
        ["common.loadFailed:{\"detail\":\"internal server error\"}", "error"],
    ]


def test_every_loader_reports_its_failure() -> None:
    js = fe.script()
    for loader in ("loadDeskDates", "loadPublishTime", "loadLanguageQuota", "loadProviderSettings",
                   "loadGenerationProfile", "loadTopicPlan", "loadDigests", "loadSecurityAccount"):
        start = js.index(f"async function {loader}(")
        body = js[start:start + 900]
        assert "reportLoadFailure(error)" in body, loader


def _report_harness(calls: str) -> str:
    helper = fe.function_body(fe.script(), "let loadFailureAnnouncedAt = 0;", "async function apiFetch(")
    return (
        "const calls = { toasts: [] };\n"
        "function t(key, params) { return params ? `${key}:${JSON.stringify(params)}` : key; }\n"
        "function showToast(message, tone) { calls.toasts.push([message, tone]); }\n"
        "let now = 1_000_000; Date.now = () => now;\n"
        + helper
        + calls
        + "console.log(JSON.stringify(calls.toasts));\n"
    )


def test_an_owner_refusal_is_not_a_load_failure() -> None:
    """«Все владельцы (обзор)» names nobody, and a card of one owner refuses it
    by design (422 owner_required); «Обновите страницу» would not cure that.
    Nor may the refusal use up the burst window: a real failure right after it
    is still news (`admin-rights-owner-overview-v1`)."""

    toasts = json.loads(fe.run_node(_report_harness("""
reportLoadFailure({ status: 422, code: "owner_required", message: "Выберите одного владельца." });
reportLoadFailure({ status: 500, message: "internal server error" });
""")))

    assert toasts == [["common.loadFailed:{\"detail\":\"internal server error\"}", "error"]]


def test_the_load_failure_toast_has_one_period() -> None:
    """The dictionary line is «{detail}. Обновите…»; a detail that ends with its
    own period read «…по одному.. Обновите»."""

    toasts = json.loads(fe.run_node(_report_harness("""
reportLoadFailure({ status: 409, message: "Материал не найден.  " });
""")))

    assert toasts == [["common.loadFailed:{\"detail\":\"Материал не найден\"}", "error"]]
    dictionary = fe.i18n()
    assert dictionary.count('"common.loadFailed": "') == 2
    for line in dictionary.splitlines():
        if '"common.loadFailed"' in line:
            assert "{detail}. " in line
