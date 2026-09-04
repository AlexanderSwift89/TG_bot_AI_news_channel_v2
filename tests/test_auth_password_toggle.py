"""The editorial sign-in dialog can reveal the typed password.

A person checking a long password on a phone should not have to delete and
retype it. The control lives inside the field, speaks its state, and forgets
the reveal the moment the dialog closes or a submit clears the value.
"""

from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
INDEX_HTML = ROOT / "app" / "static" / "index.html"

TOGGLE_IDS = ("passwordToggleBtn", "invitePasswordToggleBtn")
FIELD_IDS = ("passwordInput", "authInvitePassword")


def _index_html() -> str:
    return INDEX_HTML.read_text(encoding="utf-8")


def _rule(html: str, selector: str) -> str:
    start = html.index(f"{selector} {{")
    return html[start : html.index("}", start)]


def _i18n_blocks(html: str) -> tuple[str, str]:
    russian = html[html.index("      ru: {") : html.index("      en: {")]
    english = html[html.index("      en: {") :]
    english = english[: english.index("\n      },")]
    return russian, english


def test_both_password_fields_carry_a_reveal_button() -> None:
    html = _index_html()

    for field_id, toggle_id in zip(FIELD_IDS, TOGGLE_IDS):
        assert f'id="{field_id}"' in html
        assert f'id="{toggle_id}"' in html
        assert f'aria-controls="{field_id}"' in html


def test_the_reveal_button_does_not_submit_the_form() -> None:
    html = _index_html()

    for toggle_id in TOGGLE_IDS:
        marker = f'id="{toggle_id}"'
        start = html.index(marker)
        snippet = html[start : start + 80]
        assert 'type="button"' in snippet, toggle_id


def test_the_reveal_starts_pressed_off() -> None:
    html = _index_html()

    assert html.count('aria-pressed="false"') >= 2
    assert 'data-i18n-aria="auth.showPassword"' in html


def test_the_toggle_sits_inside_the_field() -> None:
    html = _index_html()
    wrap = html[html.index('id="passwordInput"') - 80 : html.index('id="passwordInput"') + 200]

    assert "auth-password-wrap" in wrap
    assert 'id="passwordToggleBtn"' in html[html.index('id="passwordInput"') : html.index('id="authRegisterEmailField"')]


def test_the_tap_target_is_at_least_44px() -> None:
    rule = _rule(_index_html(), ".auth-password-toggle")

    assert "min-width: 44px" in rule
    assert "min-height: 44px" in rule
    assert "width: 44px" in rule
    assert "height: 44px" in rule


def test_typed_text_does_not_run_under_the_button() -> None:
    rule = _rule(_index_html(), ".auth-password-wrap .auth-input")

    assert "padding-right: 48px" in rule


def test_edge_native_reveal_is_suppressed_only_on_wrapped_fields() -> None:
    html = _index_html()

    assert ".auth-password-wrap .auth-input::-ms-reveal" in html
    # Security-tab passwords have no custom toggle; hiding the native control
    # there would leave those fields with no way to inspect the value.
    assert re.search(r"(?m)^\s+\.auth-input::-ms-reveal", html) is None


def test_icons_swap_with_pressed_state() -> None:
    html = _index_html()

    assert '.auth-password-toggle[aria-pressed="true"] .icon-show { display: none; }' in html
    assert '.auth-password-toggle[aria-pressed="true"] .icon-hide { display: block; }' in html


def test_show_and_hide_labels_exist_in_both_dictionaries() -> None:
    russian, english = _i18n_blocks(_index_html())

    for key, ru_text, en_text in (
        ('"auth.showPassword"', "Показать пароль", "Show password"),
        ('"auth.hidePassword"', "Скрыть пароль", "Hide password"),
    ):
        assert key in russian
        assert key in english
        assert ru_text in russian
        assert en_text in english


def test_the_toggle_switches_input_type_and_announces_it() -> None:
    html = _index_html()
    body = html[html.index("function bindPasswordVisibilityToggle(") : html.index("function resetAuthPasswordVisibility(")]

    assert 'input.type = visible ? "text" : "password"' in body
    assert 'button.setAttribute("aria-pressed", String(visible))' in body
    assert '"auth.hidePassword"' in body
    assert '"auth.showPassword"' in body
    assert "data-i18n-aria" in body


def test_a_closed_dialog_and_a_submit_forget_the_reveal() -> None:
    html = _index_html()

    assert "function resetAuthPasswordVisibility(" in html
    assert "hidePasswordInput()" in html
    assert "hideInvitePassword()" in html
    assert 'authDialog.addEventListener("close"' in html
    assert "resetAuthPasswordVisibility();" in html
    # The submit `finally` is the path that still runs when 2FA keeps the
    # dialog open after the password field has been cleared.
    finally_block = html[html.index("signInBtn.setAttribute(\"aria-busy\", \"false\")") :]
    finally_block = finally_block[: finally_block.index("    });")]
    assert "resetAuthPasswordVisibility();" in finally_block
