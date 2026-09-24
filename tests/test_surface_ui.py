"""What the console must carry for publication surfaces.

The frontend is one hand-written document with no build step and no JS test
runner, so these are string assertions against it -- the same method
`tests/test_security_ui.py` uses. They are coarse by nature; what they are good
at is catching a control that was added in one language and not the other, or a
key referenced by the script and never defined.
"""

from __future__ import annotations

import re

import pytest

from tests import _frontend as fe


@pytest.fixture(scope="module")
def document() -> str:
    return fe.document()


@pytest.fixture(scope="module")
def dictionaries(document: str) -> tuple[set[str], set[str]]:
    block = re.search(r"const I18N = \{(.*?)\n    \};", document, re.DOTALL).group(1)
    russian, english = block.split("\n      en: {", 1)

    def keys(text: str) -> set[str]:
        return {m.group(1) for m in re.finditer(r'^\s+"([^"]+)":', text, re.M)}

    return keys(russian), keys(english)


def test_the_desk_carries_the_surface_controls(document: str) -> None:
    for marker in (
        'id="surfaceList"',
        'id="surfacePublishAllBtn"',
        'id="surfaceScheduleAllBtn"',
        'id="surfaceBulkAt"',
        'id="surfaceEditDialog"',
        'id="surfaceEditReview"',
        'id="surfaceReviewAgainBtn"',
        'id="surfaceAccountDialog"',
    ):
        assert marker in document, marker


def test_the_credentials_panel_belongs_to_whoever_keeps_channels(document: str) -> None:
    """A channel belongs to whoever attached it (`owner-surfaces-v1`), so the
    credentials panel is open to any moderator -- they see their own and nobody
    else's. `.moderator-only` is the same kind of gate `.admin-only` is, one
    level down, and `refreshAuthUi` toggles both."""

    panel = re.search(r'<div class="([^"]*)" id="surfaceAdminBox">', document).group(1)
    assert "moderator-only" in panel
    assert "admin-only" not in panel
    assert 'moderatorOnlyNodes.forEach((node) => node.classList.toggle("hidden", !isModeratorAuthorized))' in document


def test_every_surface_key_exists_in_both_languages(dictionaries) -> None:
    russian, english = dictionaries
    surface_ru = {key for key in russian if key.startswith("surfaces.")}
    surface_en = {key for key in english if key.startswith("surfaces.")}

    assert surface_ru, "the Russian dictionary has no surface keys at all"
    assert surface_ru == surface_en, (
        f"only in ru: {sorted(surface_ru - surface_en)}; "
        f"only in en: {sorted(surface_en - surface_ru)}"
    )


def test_the_whole_dictionary_stays_in_parity(dictionaries) -> None:
    russian, english = dictionaries
    assert russian == english, sorted(russian ^ english)


def test_every_referenced_key_is_defined(document: str, dictionaries) -> None:
    """A key used by the script but never defined renders as its own name."""

    russian, _ = dictionaries
    used = set(re.findall(r't\("(surfaces\.[A-Za-z]+)"', document))
    used |= set(re.findall(r'data-i18n[a-z-]*="(surfaces\.[A-Za-z]+)"', document))

    assert used <= russian, sorted(used - russian)


def test_a_static_label_never_carries_an_unfilled_placeholder(
    document: str, dictionaries
) -> None:
    """`applyStaticTranslations` calls `t(key)` with no vars.

    A `data-i18n` key whose text contains `{...}` therefore reaches the reader
    with the braces showing. The schedule group solves this with a plain key in
    the markup and the parameterised one in the script; surfaces must do the same.
    """

    russian, _ = dictionaries
    values = dict(re.findall(r'^\s+"([^"]+)": "([^"]*)",$', document, re.M))
    for key in set(re.findall(r'data-i18n="([^"]+)"', document)):
        text = values.get(key, "")
        assert "{" not in text, f"static label {key} carries a placeholder: {text}"


def test_the_surface_dialogs_are_built_like_the_sign_in_dialog(document: str) -> None:
    """A dialog's layout *is* these classes; inventing new ones produces none of it.

    Both surface dialogs first shipped with `class="auth-form"` -- a class that
    exists nowhere in the stylesheet -- and a `.title` heading borrowed from the
    cards. The result rendered with no padding, no grid and no gap: the heading
    overflowed the 420px dialog and the fields wrapped into each other.

    `.auth-box` supplies the padding and the row gap, `.auth-dialog-title` the
    24px heading, and `.auth-field` is what stacks each label above its input.
    """

    for dialog_id in ("surfaceEditDialog", "surfaceAccountDialog"):
        block = re.search(
            rf'<dialog[^>]*id="{dialog_id}".*?</dialog>', document, re.DOTALL
        )
        assert block, dialog_id
        markup = block.group(0)
        assert 'class="auth-box"' in markup, f"{dialog_id} must use the dialog grid"
        assert "auth-dialog-title" in markup, f"{dialog_id} must use the dialog heading"
        assert "auth-form" not in markup, f"{dialog_id} uses a class that does not exist"
        assert 'class="auth-field"' in markup, f"{dialog_id} must stack its labels"


def test_generated_credential_fields_are_wrapped_in_auth_field(document: str) -> None:
    """The fields the form builds at runtime need the same wrapper as the static ones.

    Appending a label and an input as flat siblings leaves them inline, and they
    wrap into each other as soon as a label is wider than the space beside its
    input -- which is every label in the Telegram form.
    """

    builder = re.search(
        r"spec\.config_fields\.concat\(spec\.secret_fields\)\.forEach\(.*?\n      \}\);",
        document,
        re.DOTALL,
    )
    assert builder, "the credential field builder moved; update this test"
    body = builder.group(0)
    assert 'className = "auth-field"' in body
    assert "wrapper.append(label, input)" in body


def test_every_styled_class_the_document_uses_actually_exists(document: str) -> None:
    """The general form of the bug above: a class name with no rule behind it.

    Cheap to check and it fails loudly, which is what the frontend needs most --
    there is no build step, no bundler and no linter to notice that a class was
    misspelled or invented.
    """

    defined = set(re.findall(r"\.([A-Za-z][\w-]*)", fe.styles()))

    markup = document.split("<script>")[0]
    used: set[str] = set()
    for attr in re.findall(r'class="([^"]+)"', markup):
        used.update(attr.split())
    script = re.search(r"<script>(.*)</script>", document, re.DOTALL).group(1)
    for value in re.findall(r'className = "([^"]+)"', script):
        used.update(value.split())

    # Behavioural hooks: queried by selector to show, hide or find a node, and
    # deliberately carrying no styling of their own.
    js_only = {"account-tab", "admin-only", "moderator-only", "guest-only", "restricted"}
    # A trailing hyphen is a concatenation prefix (`"surface-badge is-" + state`),
    # not a class name.
    candidates = {c for c in used if not c.endswith("-")} - js_only

    assert candidates <= defined, f"classes used with no CSS rule: {sorted(candidates - defined)}"


def test_the_credential_form_stays_shut_until_storage_is_known_to_work(
    document: str,
) -> None:
    """Three ways in, and all three have to be closed.

    An administrator reached the form on an install with no
    `SURFACE_SECRET_KEY`, typed a bot token into it and lost the lot. The button
    was disabled -- but only after the first load returned, and only if it
    returned at all, and a disabled button does not stop the dialog being opened
    by anything else.
    """

    # 1. The state before anything is known must not read as "fine".
    assert 'let surfaceStorageProblem = "unloaded";' in document

    # 2. A failed load must not leave the previous, permissive state behind.
    loader = re.search(
        r"async function loadSurfaceAccounts\(\).*?\n    \}", document, re.DOTALL
    ).group(0)
    assert "renderSurfaceStorageState();" in loader.split("catch")[-1], (
        "a failed load must re-render the blocked state, not fail silently"
    )

    # 3. The dialog refuses on its own, independent of the button.
    opener = re.search(
        r"function openSurfaceAccountDialog\(kind, account\) \{(.*?)\n      spec\.config_fields",
        document,
        re.DOTALL,
    ).group(1)
    assert "if (surfaceStorageProblem)" in opener
    assert "return;" in opener


def test_the_blocked_message_is_localized_and_says_what_to_do(document: str) -> None:
    """The server names the setting; the console has to name the remedy.

    The operator saw the raw English detail inside a Russian dialog, with no
    hint that the fix is a line in `.env` on the server.
    """

    for key in ("surfaces.storageBlocked", "surfaces.storageUnknown"):
        assert f'"{key}"' in document, key
    assert "SURFACE_SECRET_KEY" in document
    assert "surfaceStorageMessage()" in document
    # The save dialog wraps the same failure rather than echoing the raw detail.
    assert 'String(error.detail || error.message).includes("SURFACE_SECRET_KEY")' in document


def test_publishing_and_retracting_ask_before_acting(document: str) -> None:
    """Both reach an audience; the UX review flagged that nothing else here does."""

    assert 'entry.state === "published" ? "surfaces.confirmRepublish" : "surfaces.confirmPublish"' in document
    assert 'window.confirm(t("surfaces.confirmRetract"' in document
    assert "surfaces.confirmPublishAll" in document


def test_a_published_row_still_offers_adapt_edit_and_a_republish(document: str) -> None:
    """A mistake seen after the post went out is fixed on the same card.

    The republish button says what it does ("Опубликовать заново"), and on a
    card that carries another surface's version the adapt/edit buttons stay
    where the moderator is looking while acting on the shared version.
    """

    assert '"surfaces.republish"' in document
    assert '"surfaces.confirmRepublish"' in document
    assert "function versionHolder(entry)" in document
    assert "openSurfaceEditor(panel, versionHolder(entry));" in document
    assert '"surfaces.actionForShared"' in document


def test_the_pull_surface_caveat_is_shown_rather_than_assumed(document: str) -> None:
    """Dzen collects on its own schedule, and a moderator has to be told."""

    assert "surfaces.pullNote" in document
    assert 'entry.delivery === "pull"' in document


def test_every_action_names_the_surface_it_acts_on(document: str) -> None:
    """Two rows named alike by an administrator were told apart by nothing.

    The kind chip in front of the name, the tooltip on every button, the status
    line and the dialog title all carry "Telegram · <channel>" so a moderator
    never has to guess which surface "Адаптировать" is about to adapt.
    """

    assert 'kind.className = "surface-kind";' in document
    assert "function surfaceLabel(entry)" in document
    assert 'button.setAttribute("aria-label", bound);' in document
    assert 't("surfaces.editTitleFor", { surface })' in document
    for key in ("surfaces.adaptingFor", "surfaces.workingFor", "surfaces.savedFor"):
        assert f'"{key}"' in document, key


def test_the_editor_opens_on_the_text_that_will_go_out(document: str) -> None:
    """An empty box read as "my version was lost"; the effective text does not."""

    assert "entry.override_body || entry.effective_body" in document


def test_a_refused_save_is_visible_beyond_the_counter(document: str) -> None:
    assert 'surfaceEditCounter.classList.add("is-error");' in document
    assert "surface-counter.is-error" in fe.styles()


def test_the_digest_tab_carries_its_own_surface_panel(document: str) -> None:
    """The Sunday digest goes to the same messengers, from its own tab."""

    for marker in (
        'id="digestSurfaceList"',
        'id="digestSurfacePublishAllBtn"',
        'id="digestSurfaceScheduleAllBtn"',
        'id="digestSurfaceBulkAt"',
        'id="digestSurfaceStatus"',
    ):
        assert marker in document, marker
    assert 'createSurfacePanel("digest"' in document
    # By the digest's own key: a week has one per owner, and the surfaces speak
    # that key (`owner-digest-v1`).
    assert "loadDigestSurfaces(digest.body_ru ? digestEntityKey(digest) : null, digest.state)" in document


def test_the_panel_mirrors_the_moderation_gate_and_serialises_requests(document: str) -> None:
    """Two client-side guards for the surface panel.

    A draft still awaiting moderation gets no "Publish" button and a hint
    instead (the server refuses as well; the mirror keeps the button from
    being drawn as a live primary action), and a panel serves one request at a
    time so a second click during the first does not send a second message.
    """

    assert 'if (action === "publish" && !publishable) return;' in document
    assert 'panel.materialState === "approved" || panel.materialState === "published"' in document
    assert "loadSurfaces(draft ? draft.draft_id : null, draft ? draft.state : null)" in document
    assert '"surfaces.needsApproval"' in document
    assert "if (busy) return;" in document
    assert 'panel.list.setAttribute("aria-busy"' in document


def test_a_shared_version_says_where_it_is_edited(document: str) -> None:
    assert "entry.shared_from" in document
    assert '"surfaces.sharedWith"' in document
    assert '"surfaces.editLedeShared"' in document


def test_the_version_dialog_offers_extra_cycles_and_does_not_promise_sources(
    document: str,
) -> None:
    assert "function renderEditorialReview" in document
    assert "surfaceReviewAgainBtn" in document
    assert '"surfaces.reviewTitle"' in document
    assert "entry.has_override" in document
    assert 'setAttribute("aria-busy", "true")' in document
    assert "сервис добавит источники" not in document
    assert "Ссылку на сайт сервис добавит сам" in document


def test_extra_cycles_save_what_is_in_the_field_first(document: str) -> None:
    """The cycles run over the saved version; an unsaved edit must not be lost to them."""

    handler = document.split('surfaceReviewAgainBtn.addEventListener("click"', 1)[1].split("finally")[0]
    assert "typed !== (context.entry.override_body || \"\")" in handler
    assert 'method: "PUT"' in handler


def test_irreversible_panel_actions_ask_first_and_the_row_counts_characters(document: str) -> None:
    """Restoring the shared text, deleting a preset and dropping every preset
    each destroy something that does not come back; the row shows the length
    against the budget before a publication is scheduled, not when it fails."""

    assert '"surfaces.confirmClear"' in document
    assert '"tuning.confirmDelete"' in document
    assert '"tuning.confirmReset"' in document
    assert 'counter.className = "surface-counter" + (length > limit ? " is-over" : "")' in document
