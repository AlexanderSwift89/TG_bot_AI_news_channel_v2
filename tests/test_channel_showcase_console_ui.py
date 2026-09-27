"""The console's dialog «Витрина канала» (`channel-showcase-v1`, OR-7, step 7).

A moderator's MAX or Telegram channel has a public page read by a link that
carries a token. The dialog, opened from the channel's row, shows the link,
copies it, changes the name in the address, closes the showcase and issues a
new link. The token is the key and the name is decoration: a new name keeps
every link sent so far, a new token and a closed showcase do not -- so those
two ask first, naming the channel, and so does deleting a channel that has a
showcase. The dialog closes when the administrator switches owner, and under
«Все владельцы (обзор)» it changes nothing.

Markup and dictionary are read as text; the behaviour runs the shipped
functions under node over a small fake DOM, as the other console tests do.
"""

from __future__ import annotations

import json
import re

from app.channel_showcase import SLUG_MAX_CHARS, SLUG_PATTERN
from tests import _frontend as fe
from tests.test_form_limits import field_limits

NODE_TIMEOUT = 30

DIALOG_IDS = (
    "channelShowcaseDialog",
    "channelShowcaseForm",
    "channelShowcaseTitle",
    "channelShowcaseCloseBtn",
    "channelShowcaseChannel",
    "channelShowcaseUrlLabel",
    "channelShowcaseUrl",
    "channelShowcaseCopyBtn",
    "channelShowcaseOpenLink",
    "channelShowcaseSlug",
    "channelShowcaseSlugSupport",
    "channelShowcaseEnabled",
    "channelShowcaseHint",
    "channelShowcaseCancelBtn",
    "channelShowcaseRotateBtn",
    "channelShowcaseSaveBtn",
)

KEYS = (
    "channelShowcase.open",
    "channelShowcase.title",
    "channelShowcase.lede",
    "channelShowcase.link",
    "channelShowcase.copy",
    "channelShowcase.view",
    "channelShowcase.slug",
    "channelShowcase.slugSupport",
    "channelShowcase.enabled",
    "channelShowcase.close",
    "channelShowcase.rotate",
    "channelShowcase.save",
    "channelShowcase.loading",
    "channelShowcase.loadFailed",
    "channelShowcase.saving",
    "channelShowcase.saved",
    "channelShowcase.savedClosed",
    "channelShowcase.closedNote",
    "channelShowcase.rotating",
    "channelShowcase.rotated",
    "channelShowcase.copied",
    "channelShowcase.copyFailed",
    "channelShowcase.noOrigin",
    "channelShowcase.saveFirst",
    "channelShowcase.sending",
    "channelShowcase.confirmRotate",
    "channelShowcase.confirmDisable",
    "surfaces.confirmDeleteShowcase",
)


def _dialog() -> str:
    html = fe.index()
    start = html.index('<dialog class="auth-dialog" id="channelShowcaseDialog"')
    return html[start : html.index("</dialog>", start)]


def _dictionary(language: str) -> dict[str, str]:
    text = fe.i18n()
    start = text.index(f"\n  {language}: {{\n")
    end = text.index("\n  },", start)
    return dict(re.findall(r'^\s+"([^"]+)": "((?:[^"\\]|\\.)*)",?$', text[start:end], re.M))


# --- markup and dictionary ------------------------------------------------------


def test_the_dialog_is_built_like_the_other_console_dialogs() -> None:
    dialog = _dialog()
    for element_id in DIALOG_IDS[1:]:
        assert f'id="{element_id}"' in dialog, element_id
    assert '<form class="auth-box" method="dialog" id="channelShowcaseForm">' in dialog
    assert 'class="auth-dialog-head"' in dialog and 'class="auth-dialog-title"' in dialog
    assert 'aria-labelledby="channelShowcaseTitle"' in fe.index()
    # One filled action, and it is the last of the row (guide §7.8).
    row = re.search(r'<div class="auth-actions">(.*?)</div>', dialog, re.S).group(1)
    buttons = re.findall(r"<button\b[^>]*>", row)
    assert [re.search(r'id="([^"]+)"', b).group(1) for b in buttons] == [
        "channelShowcaseCancelBtn", "channelShowcaseRotateBtn", "channelShowcaseSaveBtn",
    ]
    assert dialog.count("approve") == 1 and "approve" in buttons[-1]
    # A new link retires every link sent so far: an accent action, not a plain one.
    assert 'class="btn reject"' in buttons[1]
    # The outcome of an action is said in the dialog (guide §7.8).
    assert re.search(r'<p class="provider-hint" id="channelShowcaseHint" role="status">', dialog)
    # The opened page gets neither the console's window nor its address.
    link = re.search(r'<a\b[^>]*id="channelShowcaseOpenLink"[^>]*>', dialog).group(0)
    assert 'target="_blank"' in link and 'rel="noopener noreferrer"' in link


def test_the_name_field_is_bounded_like_the_service_and_refused_under_itself() -> None:
    """`maxlength` is `FIELD_LIMITS.channelShowcaseSlug`, the desk's own bound.
    The field sits in a `div.auth-field` with `<label for>`, so a refusal from
    `setFieldError` lands under it and not inside its name."""

    limits = field_limits()
    assert limits["channelShowcaseSlug"] == SLUG_MAX_CHARS == 40
    dialog = _dialog()
    tag = re.search(r'<input\b[^>]*id="channelShowcaseSlug"[^>]*>', dialog).group(0)
    assert f'maxlength="{limits["channelShowcaseSlug"]}"' in tag
    assert 'aria-describedby="channelShowcaseSlugSupport"' in tag
    assert '<label for="channelShowcaseSlug"' in dialog
    wrapper = dialog[dialog.rindex('<div class="auth-field">', 0, dialog.index('id="channelShowcaseSlug"')) :]
    assert wrapper.index('id="channelShowcaseSlugSupport"') < wrapper.index("</div>")


def test_every_key_is_in_both_dictionaries_and_the_confirmations_name_the_channel() -> None:
    ru, en = _dictionary("ru"), _dictionary("en")
    for key in KEYS:
        assert key in ru, key
        assert key in en, key
    for key in ("channelShowcase.confirmRotate", "channelShowcase.confirmDisable", "surfaces.confirmDeleteShowcase"):
        assert "{title}" in ru[key] and "{title}" in en[key], key
    # The consequence, in the words of the plan: links in posts already sent.
    for key in ("channelShowcase.confirmRotate", "channelShowcase.confirmDisable", "surfaces.confirmDeleteShowcase"):
        assert "уже отправленных постах" in ru[key], key
        assert "already sent" in en[key], key


def test_the_snapshots_carry_the_new_ids_and_keys() -> None:
    ids = set((fe.ROOT / "tests" / "snapshots" / "console_document_ids.txt").read_text(encoding="utf-8").split())
    keys = set((fe.ROOT / "tests" / "snapshots" / "console_document_i18n_keys.txt").read_text(encoding="utf-8").split())
    assert set(DIALOG_IDS) <= ids, sorted(set(DIALOG_IDS) - ids)
    for key in re.findall(r'data-i18n(?:-[a-z]+)?="(channelShowcase\.[A-Za-z]+)"', _dialog()):
        assert key in keys, key


def test_the_name_pattern_mirrors_the_desk() -> None:
    """The console refuses what the desk refuses and nothing more, before the
    round trip; the desk stays the authority."""

    samples = [
        "novosti-ii", "abc", "a1b", "1-2", "a--b", "ab", "a", "", "-abc", "abc-", "ab_c",
        "Novosti", "новости", "abc def", "abc\n", "a" * 40, "a" * 41, "k" + "-" * 38 + "z",
    ]
    script = fe.script()
    pattern = fe.function_body(script, "const CHANNEL_SHOWCASE_SLUG_PATTERN", "\n").strip()
    seen = json.loads(fe.run_node(
        pattern + f"\nconsole.log(JSON.stringify({json.dumps(samples)}.map((s) => CHANNEL_SHOWCASE_SLUG_PATTERN.test(s))));\n",
        timeout=NODE_TIMEOUT,
    ))
    assert seen == [bool(SLUG_PATTERN.fullmatch(sample)) for sample in samples]


def test_requests_go_through_apifetch_and_the_owner_switch_closes_the_dialog() -> None:
    script = fe.script()
    block = fe.function_body(script, "// --- The showcase of a channel", "async function loadSurfaceAccounts(")
    assert re.search(r"(?<![A-Za-z])fetch\(", block) is None, "requests go through apiFetch (?owner=, errors)"
    assert "copyText(" in block
    reload = fe.function_body(script, "async function reloadOwnedViews(", "bootstrap();")
    body = reload[reload.index("{") + 1 :]
    statements = [line.strip() for line in body.splitlines() if line.strip() and not line.strip().startswith("//")]
    # First, before anything is awaited: a Save in a dialog of the previous
    # owner would go out with the new owner's `?owner=`.
    assert statements[0] == "closeChannelShowcaseDialog();"


def test_deleting_a_channel_with_a_showcase_names_the_consequence() -> None:
    bind = fe.function_body(fe.script(), "function bindSurfaceControls(", "async function checkAuth(")
    delete = bind[bind.index('const accountDelete = document.getElementById("surfaceAccountDeleteBtn");') :]
    assert 'account.showcase_eligible ? "surfaces.confirmDeleteShowcase" : "surfaces.confirmDelete"' in delete


# --- behaviour under node -------------------------------------------------------

FAKE_DOM = r"""
const registry = {};
function el(tag, id) {
  const node = {
    tagName: String(tag).toUpperCase(), children: [], parent: null, attrs: {}, classes: new Set(),
    listeners: {}, textContent: '', value: '', checked: false, disabled: false, href: '', open: false,
    focused: 0,
    append(...nodes) { nodes.forEach((child) => { child.parent = this; this.children.push(child); }); },
    appendChild(child) { this.append(child); return child; },
    replaceChildren(...nodes) { this.children = []; this.append(...nodes); },
    after(child) { const list = this.parent.children; child.parent = this.parent; list.splice(list.indexOf(this) + 1, 0, child); },
    setAttribute(name, value) { this.attrs[name] = String(value); if (name === 'href') this.href = String(value); },
    getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; },
    removeAttribute(name) { delete this.attrs[name]; },
    addEventListener(type, handler) { (this.listeners[type] = this.listeners[type] || []).push(handler); },
    fire(type, event = {}) { (this.listeners[type] || []).forEach((handler) => handler({ target: this, preventDefault() { event.prevented = true; }, ...event })); return event; },
    focus() { this.focused += 1; },
    showModal() { this.open = true; },
    close() { if (!this.open) return; this.open = false; this.fire('close'); },
    closest(selectors) {
      const wanted = selectors.split(',').map((s) => s.trim());
      for (let node = this; node; node = node.parent) {
        if (wanted.some((s) => (s.startsWith('.') ? node.classes.has(s.slice(1)) : node.tagName === s.toUpperCase()))) return node;
      }
      return null;
    },
  };
  Object.defineProperty(node, 'id', {
    get() { return this._id || ''; },
    set(value) { this._id = value; if (value) registry[value] = this; },
  });
  Object.defineProperty(node, 'className', {
    get() { return [...this.classes].join(' '); },
    set(value) { this.classes = new Set(String(value).split(/\s+/).filter(Boolean)); },
  });
  node.classList = {
    add: (name) => node.classes.add(name), remove: (name) => node.classes.delete(name),
    contains: (name) => node.classes.has(name),
    toggle: (name, on) => { const next = on === undefined ? !node.classes.has(name) : Boolean(on); if (next) node.classes.add(name); else node.classes.delete(name); return next; },
  };
  if (id) node.id = id;
  return node;
}
globalThis.document = { createElement: (tag) => el(tag), getElementById: (id) => registry[id] || null };
function build(tag, id, className, children = []) { const node = el(tag, id); if (className) node.className = className; node.append(...children); return node; }
const dialog = build('dialog', 'channelShowcaseDialog', 'auth-dialog', [
  build('form', 'channelShowcaseForm', 'auth-box', [
    build('p', 'channelShowcaseChannel', 'provider-hint'),
    build('div', '', 'auth-field', [
      build('span', 'channelShowcaseUrlLabel', 'label'),
      build('p', 'channelShowcaseUrl', 'channel-showcase-url'),
      build('div', '', 'channel-showcase-link-actions', [
        build('button', 'channelShowcaseCopyBtn', 'auth-link'),
        build('a', 'channelShowcaseOpenLink', 'auth-link hidden'),
      ]),
    ]),
    build('div', '', 'auth-field', [
      build('label', ''),
      build('input', 'channelShowcaseSlug', 'auth-input'),
      build('p', 'channelShowcaseSlugSupport', 'md-field__support'),
    ]),
    build('label', '', 'surface-toggle', [build('input', 'channelShowcaseEnabled')]),
    build('p', 'channelShowcaseHint', 'provider-hint'),
    build('div', '', 'auth-actions', [
      build('button', 'channelShowcaseCancelBtn', 'btn'),
      build('button', 'channelShowcaseRotateBtn', 'btn reject'),
      build('button', 'channelShowcaseSaveBtn', 'btn approve'),
    ]),
  ]),
  build('button', 'channelShowcaseCloseBtn', 'auth-close'),
]);
registry.channelShowcaseSlug.setAttribute('aria-describedby', 'channelShowcaseSlugSupport');
build('div', 'surfaceAccounts');
"""

CHANNEL = {"surface_id": "s-max", "kind": "max", "title": "Новости ИИ", "enabled": True, "status": "ok", "showcase_eligible": True}
SHOWCASE = {
    "surface_id": "s-max", "slug": "novosti-ii", "enabled": True,
    "url": "https://site.test/c/#novosti-ii/AAAAAAAAAAAAAAAAAAAAAA", "addressing": "fragment",
    "created_at": "2026-09-27T10:00:00", "updated_at": "2026-09-27T10:00:00", "token_rotated_at": "",
}


def _harness(body: str, *, scope: str = "acc-42") -> str:
    """The shipped showcase block, the field-error helpers and the owner scope
    over the fake DOM. `apiFetch` answers from `answers` (a function of the
    request) and records every request; `window.confirm` answers
    `confirmAnswer` and records its questions; `copyText` records what it was
    given."""

    script = fe.script()
    return (
        FAKE_DOM
        + "let isAdmin = true, isModeratorAuthorized = true;\n"
        f"let ownerScope = {json.dumps(scope)};\n"
        "const OWNER_SCOPE_ALL = 'all';\n"
        "let currentLanguage = 'ru';\n"
        "let surfaceKinds = [{ kind: 'max', title_ru: 'MAX', title_en: 'MAX' }];\n"
        "const t = (key, params) => (params ? `${key} ${JSON.stringify(params)}` : key);\n"
        "const requests = [], questions = [], copied = [];\n"
        "let confirmAnswer = true;\n"
        "globalThis.window = { confirm(text) { questions.push(text); return confirmAnswer; } };\n"
        "let answers = (request) => ({ ...SHOWCASE });\n"
        f"const SHOWCASE = {json.dumps(SHOWCASE)};\n"
        f"const CHANNEL = {json.dumps(CHANNEL, ensure_ascii=False)};\n"
        "async function apiFetch(url, options = {}) {\n"
        "  const request = { url, method: options.method || 'GET', body: options.body ? JSON.parse(options.body) : null };\n"
        "  requests.push(request);\n"
        "  const answer = await answers(request);\n"
        "  if (answer instanceof Error) throw answer;\n"
        "  return answer;\n"
        "}\n"
        "function refusal(status, code, message) { const error = new Error(message); error.status = status; error.code = code; return error; }\n"
        "async function copyText(value) { copied.push(value); }\n"
        "const tick = () => new Promise((resolve) => setTimeout(resolve, 0));\n"
        "const $ = (id) => document.getElementById(id);\n"
        + fe.function_body(script, "const FIELD_LIMITS", "const CONSOLE_LOGIN_PATTERN")
        + fe.function_body(script, "const FIELD_ERROR_WRAPPERS", "function clearFieldErrors(")
        + fe.function_body(script, "function ownerScopeIsAll(", "function withOwnerScope(")
        + fe.function_body(script, "function renderSurfaceAccounts(", "function surfaceStorageMessage(")
        + fe.function_body(script, "// --- The showcase of a channel", "async function loadSurfaceAccounts(")
        + "bindChannelShowcaseControls();\n"
        + "(async () => {\n"
        + body
        + "\n})().catch((error) => { console.log(JSON.stringify({ crashed: String(error && error.stack || error) })); });\n"
    )


def _run(body: str, **kwargs) -> dict:
    seen = json.loads(fe.run_node(_harness(body, **kwargs), timeout=NODE_TIMEOUT))
    assert "crashed" not in seen, seen.get("crashed")
    return seen


VIEW = """
function view() {
  return {
    open: $('channelShowcaseDialog').open,
    channel: $('channelShowcaseChannel').textContent,
    url: $('channelShowcaseUrl').textContent,
    openHref: $('channelShowcaseOpenLink').href,
    openHidden: $('channelShowcaseOpenLink').classes.has('hidden'),
    slug: $('channelShowcaseSlug').value,
    enabled: $('channelShowcaseEnabled').checked,
    hint: $('channelShowcaseHint').textContent,
    save: $('channelShowcaseSaveBtn').disabled,
    rotate: $('channelShowcaseRotateBtn').disabled,
    copy: $('channelShowcaseCopyBtn').disabled,
    slugLocked: $('channelShowcaseSlug').disabled,
    invalid: $('channelShowcaseSlug').getAttribute('aria-invalid'),
    describedBy: $('channelShowcaseSlug').getAttribute('aria-describedby'),
    error: ($('channelShowcaseSlugError') || {}).textContent || '',
    errorInField: Boolean($('channelShowcaseSlugError')) && $('channelShowcaseSlugError').parent === $('channelShowcaseSlug').parent,
    requests: requests.map((r) => [r.method, r.url, r.body]),
    questions: [...questions],
  };
}
"""


def test_only_a_channel_with_a_showcase_offers_the_button() -> None:
    # `surfaceAccounts` is a global of the real script.
    seen = _run(
        "globalThis.surfaceAccounts = [CHANNEL, { ...CHANNEL, surface_id: 's-dzen', kind: 'dzen', title: 'Дзен', showcase_eligible: false }];\n"
        "renderSurfaceAccounts();\n"
        "const rows = $('surfaceAccounts').children;\n"
        "const actions = rows.map((row) => row.children[row.children.length - 1]);\n"
        "const labels = actions.map((box) => box.children.map((b) => b.textContent));\n"
        "actions[0].children[1].fire('click');\n"
        "await tick();\n"
        "console.log(JSON.stringify({ labels, requests: requests.map((r) => [r.method, r.url]), open: $('channelShowcaseDialog').open }));\n"
    )
    assert seen["labels"] == [["surfaces.configure", "channelShowcase.open"], ["surfaces.configure"]]
    assert seen["requests"] == [["GET", "/api/surfaces/s-max/showcase"]]
    assert seen["open"] is True


def test_opening_reads_the_showcase_and_shows_its_link() -> None:
    seen = _run(
        VIEW
        + "const pending = openChannelShowcaseDialog(CHANNEL);\n"
        "const loading = view();\n"
        "await pending;\n"
        "console.log(JSON.stringify({ loading, loaded: view() }));\n"
    )
    loading, loaded = seen["loading"], seen["loaded"]
    assert loading["open"] is True
    assert loading["hint"] == "channelShowcase.loading"
    assert loading["save"] and loading["rotate"] and loading["slugLocked"]
    assert loaded["channel"] == "MAX · Новости ИИ"
    assert loaded["url"] == SHOWCASE["url"] and loaded["openHref"] == SHOWCASE["url"]
    assert loaded["openHidden"] is False
    assert loaded["slug"] == "novosti-ii" and loaded["enabled"] is True
    assert loaded["hint"] == ""
    # Nothing changed yet: nothing to save; a new link and the copy are there.
    assert loaded["save"] is True and loaded["rotate"] is False and loaded["copy"] is False
    assert loaded["requests"] == [["GET", "/api/surfaces/s-max/showcase", None]]


def test_a_closed_showcase_and_a_missing_site_address_say_so() -> None:
    seen = _run(
        VIEW
        + "answers = () => ({ ...SHOWCASE, enabled: false });\n"
        "await openChannelShowcaseDialog(CHANNEL);\n"
        "const closed = view();\n"
        "answers = () => ({ ...SHOWCASE, url: '' });\n"
        "await openChannelShowcaseDialog(CHANNEL);\n"
        "console.log(JSON.stringify({ closed, noOrigin: view() }));\n"
    )
    assert seen["closed"]["enabled"] is False
    assert seen["closed"]["hint"] == "channelShowcase.closedNote"
    assert seen["noOrigin"]["hint"] == "channelShowcase.noOrigin"
    assert seen["noOrigin"]["copy"] is True and seen["noOrigin"]["openHidden"] is True


def test_a_new_name_is_saved_without_asking() -> None:
    seen = _run(
        VIEW
        + "answers = (r) => (r.method === 'PATCH' ? { ...SHOWCASE, slug: r.body.slug } : { ...SHOWCASE });\n"
        "await openChannelShowcaseDialog(CHANNEL);\n"
        "$('channelShowcaseSlug').value = '  Kanal-Pilota ';\n"
        "$('channelShowcaseSlug').fire('input');\n"
        "const dirty = view();\n"
        "$('channelShowcaseSaveBtn').fire('click');\n"
        "await tick(); await tick();\n"
        "console.log(JSON.stringify({ dirty, saved: view() }));\n"
    )
    # An unsaved edit: Save comes on, a new link waits for it.
    assert seen["dirty"]["save"] is False and seen["dirty"]["rotate"] is True
    saved = seen["saved"]
    assert saved["questions"] == []
    assert saved["requests"][-1] == ["PATCH", "/api/surfaces/s-max/showcase", {"slug": "kanal-pilota", "enabled": True}]
    assert saved["slug"] == "kanal-pilota"
    assert saved["hint"] == "channelShowcase.saved"


def test_a_bad_name_is_refused_under_the_field_before_and_after_the_round_trip() -> None:
    seen = _run(
        VIEW
        + "await openChannelShowcaseDialog(CHANNEL);\n"
        "$('channelShowcaseSlug').value = 'a_b';\n"
        "$('channelShowcaseSlug').fire('input');\n"
        "$('channelShowcaseSaveBtn').fire('click');\n"
        "await tick();\n"
        "const local = view();\n"
        "$('channelShowcaseSlug').value = 'kanal';\n"
        "$('channelShowcaseSlug').fire('input');\n"
        "const cleared = view();\n"
        "answers = (r) => (r.method === 'PATCH' ? refusal(422, 'showcase_slug_invalid', 'server says no') : { ...SHOWCASE });\n"
        "$('channelShowcaseSaveBtn').fire('click');\n"
        "await tick(); await tick();\n"
        "console.log(JSON.stringify({ local, cleared, server: view() }));\n"
    )
    local = seen["local"]
    assert [r for r in local["requests"] if r[0] == "PATCH"] == [], "the console refuses before the round trip"
    assert local["invalid"] == "true"
    assert local["error"] == "error.showcase_slug_invalid" and local["errorInField"] is True
    assert local["describedBy"] == "channelShowcaseSlugSupport channelShowcaseSlugError"
    assert local["save"] is True, "Save stays off while the field shows a refusal"
    cleared = seen["cleared"]
    assert cleared["invalid"] is None and cleared["describedBy"] == "channelShowcaseSlugSupport"
    assert cleared["save"] is False
    server = seen["server"]
    assert server["requests"][-1][0] == "PATCH"
    assert server["error"] == "server says no" and server["invalid"] == "true"


def test_closing_the_showcase_asks_first_naming_the_channel() -> None:
    seen = _run(
        VIEW
        + "answers = (r) => (r.method === 'PATCH' ? { ...SHOWCASE, enabled: r.body.enabled } : { ...SHOWCASE });\n"
        "await openChannelShowcaseDialog(CHANNEL);\n"
        "$('channelShowcaseEnabled').checked = false;\n"
        "$('channelShowcaseEnabled').fire('change');\n"
        "confirmAnswer = false;\n"
        "$('channelShowcaseSaveBtn').fire('click');\n"
        "await tick();\n"
        "const declined = view();\n"
        "confirmAnswer = true;\n"
        "$('channelShowcaseSaveBtn').fire('click');\n"
        "await tick(); await tick();\n"
        "console.log(JSON.stringify({ declined, accepted: view() }));\n"
    )
    question = 'channelShowcase.confirmDisable {"title":"Новости ИИ"}'
    assert seen["declined"]["questions"] == [question]
    assert [r for r in seen["declined"]["requests"] if r[0] == "PATCH"] == []
    accepted = seen["accepted"]
    assert accepted["questions"] == [question, question]
    assert accepted["requests"][-1] == ["PATCH", "/api/surfaces/s-max/showcase", {"slug": "novosti-ii", "enabled": False}]
    assert accepted["enabled"] is False
    assert accepted["hint"] == "channelShowcase.savedClosed"


def test_a_new_link_asks_first_and_replaces_the_link_on_screen() -> None:
    new_url = "https://site.test/c/#novosti-ii/BBBBBBBBBBBBBBBBBBBBBB"
    seen = _run(
        VIEW
        + f"answers = (r) => (r.method === 'POST' ? {{ ...SHOWCASE, url: {json.dumps(new_url)} }} : {{ ...SHOWCASE }});\n"
        "await openChannelShowcaseDialog(CHANNEL);\n"
        "confirmAnswer = false;\n"
        "$('channelShowcaseRotateBtn').fire('click');\n"
        "await tick();\n"
        "const declined = view();\n"
        "confirmAnswer = true;\n"
        "$('channelShowcaseRotateBtn').fire('click');\n"
        "await tick(); await tick();\n"
        "console.log(JSON.stringify({ declined, accepted: view() }));\n"
    )
    question = 'channelShowcase.confirmRotate {"title":"Новости ИИ"}'
    assert seen["declined"]["questions"] == [question]
    assert [r for r in seen["declined"]["requests"] if r[0] == "POST"] == []
    accepted = seen["accepted"]
    assert accepted["requests"][-1] == ["POST", "/api/surfaces/s-max/showcase/rotate", None]
    assert accepted["url"] == new_url and accepted["openHref"] == new_url
    assert accepted["hint"] == "channelShowcase.rotated"


def test_a_message_in_flight_is_named_in_the_dialog() -> None:
    seen = _run(
        VIEW
        + "answers = (r) => (r.method === 'POST' ? refusal(409, 'publication_claimed', 'claimed') : { ...SHOWCASE });\n"
        "await openChannelShowcaseDialog(CHANNEL);\n"
        "$('channelShowcaseRotateBtn').fire('click');\n"
        "await tick(); await tick();\n"
        "console.log(JSON.stringify(view()));\n"
    )
    assert seen["hint"] == "channelShowcase.sending"
    assert seen["url"] == SHOWCASE["url"]
    assert seen["rotate"] is False, "the button comes back once the answer is in"


def test_the_link_is_copied_and_the_outcome_said_in_the_dialog() -> None:
    seen = _run(
        VIEW
        + "await openChannelShowcaseDialog(CHANNEL);\n"
        "$('channelShowcaseCopyBtn').fire('click');\n"
        "await tick();\n"
        "const ok = view();\n"
        "copyText = async () => { throw new Error('denied'); };\n"
        "$('channelShowcaseCopyBtn').fire('click');\n"
        "await tick();\n"
        "console.log(JSON.stringify({ ok, copied, failed: view() }));\n"
    )
    assert seen["copied"] == [SHOWCASE["url"]]
    assert seen["ok"]["hint"] == "channelShowcase.copied"
    assert seen["failed"]["hint"] == "channelShowcase.copyFailed"


def test_an_owner_switch_closes_the_dialog_and_a_late_answer_is_dropped() -> None:
    seen = _run(
        VIEW
        + "let release;\n"
        "answers = () => new Promise((resolve) => { release = () => resolve({ ...SHOWCASE }); });\n"
        "const pending = openChannelShowcaseDialog(CHANNEL);\n"
        "closeChannelShowcaseDialog();\n"
        "release();\n"
        "await pending;\n"
        "console.log(JSON.stringify(view()));\n"
    )
    assert seen["open"] is False
    assert seen["slug"] == "" and seen["url"] == ""


def test_the_overview_changes_nothing() -> None:
    seen = _run(
        VIEW
        + "await openChannelShowcaseDialog(CHANNEL);\n"
        "const refused = view();\n"
        "ownerScope = 'acc-42';\n"
        "await openChannelShowcaseDialog(CHANNEL);\n"
        "ownerScope = 'all';\n"
        "$('channelShowcaseSlug').value = 'another';\n"
        "confirmAnswer = true;\n"
        "await saveChannelShowcase();\n"
        "await rotateChannelShowcase();\n"
        "console.log(JSON.stringify({ refused, after: view() }));\n",
        scope="all",
    )
    assert seen["refused"]["open"] is False and seen["refused"]["requests"] == []
    after = seen["after"]
    assert after["requests"] == [["GET", "/api/surfaces/s-max/showcase", None]]
    assert after["questions"] == []


def test_enter_in_the_name_field_saves_instead_of_closing() -> None:
    """A `method="dialog"` form with one text field submits on Enter, and that
    closes the dialog without saving."""

    seen = _run(
        VIEW
        + "answers = (r) => (r.method === 'PATCH' ? { ...SHOWCASE, slug: r.body.slug } : { ...SHOWCASE });\n"
        "await openChannelShowcaseDialog(CHANNEL);\n"
        "$('channelShowcaseSlug').value = 'kanal';\n"
        "$('channelShowcaseSlug').fire('input');\n"
        "const event = $('channelShowcaseForm').fire('submit', {});\n"
        "await tick(); await tick();\n"
        "console.log(JSON.stringify({ prevented: Boolean(event.prevented), after: view() }));\n"
    )
    assert seen["prevented"] is True
    assert seen["after"]["requests"][-1][0] == "PATCH"
    assert seen["after"]["open"] is True
