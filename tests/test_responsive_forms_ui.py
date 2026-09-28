"""The console's forms on touch devices and phones (`responsive-forms-v1`, OR-3).

The stylesheet is read as text, as the other CSS contracts are
(`tests/test_floating_ui.py`): the rules are what the browser applies, and the
order matters as much as the declarations. The "Stage 4" block re-states
buttons and fields at equal specificity late in the file, so a phone or touch
rule placed before it loses without a trace; these tests pin both the rules
and where they stand.
"""

from __future__ import annotations

import re
from pathlib import Path

from tests import _frontend as fe

COARSE_FIELDS = "@media (any-pointer: coarse), (max-width: 680px)"
COARSE_TARGETS = "@media (pointer: coarse)"
FIELD = re.compile(r"(^|[\s>+~(,])(input|select|textarea)\b|\.auth-input\b|\.edit-body\b")


def _parse(css: str) -> list[tuple[str, str, str]]:
    """Every style rule as `(at-rule prelude or "", selector list, body)`.

    Comments are dropped first. Only one level of nesting occurs in the
    console's stylesheet (`@media { rule }`), which is all this reads.
    """

    text = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    rules: list[tuple[str, str, str]] = []
    position = 0
    while True:
        brace = text.find("{", position)
        if brace < 0:
            break
        prelude = text[position:brace].strip()
        if prelude.startswith("@"):
            depth, cursor = 1, brace + 1
            while depth:
                if text[cursor] == "{":
                    depth += 1
                elif text[cursor] == "}":
                    depth -= 1
                cursor += 1
            inner = text[brace + 1 : cursor - 1]
            for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", inner):
                rules.append((prelude, selector.strip(), body))
            position = cursor
        else:
            close = text.index("}", brace)
            rules.append(("", prelude, text[brace + 1 : close]))
            position = close + 1
    return rules


def _selectors(selector_list: str) -> list[str]:
    return [" ".join(part.split()) for part in selector_list.split(",")]


def _typescale_sizes(css: str) -> dict[str, float]:
    sizes = {}
    for name, value in re.findall(r"(--md-sys-typescale-[\w-]+):\s*([^;]+);", css):
        match = re.search(r"([0-9.]+)px", value)
        if match:
            sizes[name] = float(match.group(1))
    return sizes


def _font_size(body: str, tokens: dict[str, float]) -> float | None:
    size = re.search(r"(?<![-\w])font-size:\s*([0-9.]+)px", body)
    if size:
        return float(size.group(1))
    font = re.search(r"(?<![-\w])font:\s*([^;]+);", body)
    if font:
        token = re.search(r"var\((--md-sys-typescale-[\w-]+)\)", font.group(1))
        if token and token.group(1) in tokens:
            return tokens[token.group(1)]
        literal = re.search(r"([0-9.]+)px", font.group(1))
        if literal:
            return float(literal.group(1))
    return None


def _block(rules, prelude: str) -> list[tuple[str, str]]:
    return [(selector, body) for at, selector, body in rules if at == prelude]


def test_every_small_field_font_is_raised_on_touch() -> None:
    """iOS zooms into a focused field whose text is under 16 px, on the
    device, whatever the width: an iPhone held sideways is wider than 680 px,
    an iPad always is. Every field rule under 16 px is repeated, selector for
    selector (the same specificity), in the block that raises it."""

    css = fe.styles()
    rules = _parse(css)
    tokens = _typescale_sizes(css)
    small = set()
    for at, selector, body in rules:
        if at:
            continue
        size = _font_size(body, tokens)
        if size is not None and size < 16:
            small.update(part for part in _selectors(selector) if FIELD.search(part))
    assert small, "the scan found no small field: the pattern above no longer matches the stylesheet"

    raised = set()
    for selector, body in _block(rules, COARSE_FIELDS):
        if re.search(r"font-size:\s*16px", body):
            raised.update(_selectors(selector))
    assert small <= raised, sorted(small - raised)
    # The page selector of the spend tab's journal was 12 px: the case that
    # started the audit.
    assert ".usage-pager-size .auth-input" in raised


def test_the_touch_blocks_stand_after_everything_they_override() -> None:
    css = fe.styles()
    fields = css.index(COARSE_FIELDS)
    targets = css.index(COARSE_TARGETS)
    assert css.rindex("@media (max-width: 680px)") < fields < targets
    assert targets < css.index("@media (prefers-reduced-motion")
    # Each once: a second copy earlier in the file would lose to Stage 4.
    assert css.count(COARSE_FIELDS) == 1
    assert css.count(COARSE_TARGETS) == 1
    # The old phone-only list is gone from the last 680 block, not doubled.
    phone = css[css.rindex("@media (max-width: 680px)") : fields]
    assert "font-size: 16px" not in phone


def test_touch_targets_are_44px() -> None:
    rules = _parse(fe.styles())
    targets = {}
    for selector, body in _block(rules, COARSE_TARGETS):
        for part in _selectors(selector):
            targets[part] = body
    for selector in (
        ".btn",
        ".auth-btn",
        ".usage-chip",
        ".usage-chip.btn",
        ".queue-datebar-row .queue-date-today",
        ".queue-datebar-row .queue-date-step",
    ):
        assert selector in targets, selector
        assert re.search(r"min-height:\s*44px", targets[selector]), selector
    step = targets[".queue-datebar-row .queue-date-step"]
    for declaration in ("min-width: 44px", "width: 44px", "flex-basis: 44px"):
        assert declaration in step, declaration


def _button_classes() -> set[str]:
    """Every class that sits on a `.btn` or `.auth-btn`, in the markup or in a
    class name the script writes."""

    script = fe.app_js()
    literals = re.findall(r'class="([^"]*)"', fe.index())
    literals += re.findall(r'"([^"\n]*)"', script) + re.findall(r"`([^`]*)`", script)
    classes: set[str] = set()
    for literal in literals:
        tokens = re.sub(r"\$\{[^}]*\}", " ", literal).split()
        if "btn" in tokens or "auth-btn" in tokens:
            classes.update(token for token in tokens if re.fullmatch(r"[a-z][\w-]*", token))
    return classes


def _specificity(selector: str) -> tuple[int, int, int]:
    ids = len(re.findall(r"#[\w-]+", selector))
    classes = len(re.findall(r"\.[\w-]+|\[[^\]]+\]|(?<!:):(?!not\b)[\w-]+", selector))
    types = len(re.findall(r"(?:^|[\s>+~(])([a-z][\w-]*)", selector))
    return ids, classes, types


def _min_height_px(body: str) -> float | None:
    match = re.search(r"(?<![-\w])min-height:\s*([0-9.]+)(px)?\s*(?:;|$)", body.strip())
    if not match or (not match.group(2) and float(match.group(1)) != 0):
        return None
    return float(match.group(1))


def test_no_older_rule_keeps_a_button_under_44px_on_touch() -> None:
    """The targets block states `.btn { min-height: 44px }` at 0,1,0.

    An older rule at a higher specificity beats it wherever it stands:
    `.week-nav .usage-current-btn { min-height: 0 }` (0,2,0, ≤680 px) left
    «Текущий» of the spend tab 22 px tall on a phone. Every rule that sets a
    button's minimum height under 44 px at more than 0,1,0 is repeated,
    selector for selector, in the targets block.
    """

    rules = _parse(fe.styles())
    button_classes = _button_classes()
    assert {"btn", "auth-btn", "usage-current-btn", "usage-chip"} <= button_classes
    raised = {
        part
        for selector, body in _block(rules, COARSE_TARGETS)
        if (_min_height_px(body) or 0) >= 44
        for part in _selectors(selector)
    }
    losers = set()
    for at, selector_list, body in rules:
        height = _min_height_px(body)
        if at == COARSE_TARGETS or height is None or height >= 44:
            continue
        for selector in _selectors(selector_list):
            if "::" in selector:
                continue
            target = re.split(r"[\s>+~]+", selector)[-1]
            if not set(re.findall(r"\.([\w-]+)", target)) & button_classes:
                continue
            if _specificity(selector) > (0, 1, 0):
                losers.add(selector)
    assert ".usage-chip.btn" in losers, "the scan no longer finds the known higher-specificity rules"
    assert losers <= raised, sorted(losers - raised)


def test_a_mouse_keeps_the_dense_layout() -> None:
    """44 px is for a finger. The mouse keeps Material's 40 px: the targets
    block asks for a coarse primary pointer, not a narrow window."""

    css = fe.styles()
    assert "@media (pointer: coarse), (max-width" not in css
    rules = _parse(css)
    stage4 = [body for at, selector, body in rules if not at and _selectors(selector) == [".btn", ".auth-btn"]]
    assert any("min-height: 40px" in body for body in stage4)


def test_zoom_is_never_disabled() -> None:
    """16 px fields keep iOS from zooming on focus; the reader may still zoom
    by hand. `user-scalable=no` or `maximum-scale` would take that away."""

    static = Path(fe.STATIC_DIR)
    for page in ("index.html", "business/index.html", "privacy/index.html"):
        html = (static / page).read_text(encoding="utf-8")
        viewport = re.search(r'<meta name="viewport" content="([^"]+)"', html)
        assert viewport, page
        content = viewport.group(1)
        assert "user-scalable" not in content, page
        assert "maximum-scale" not in content, page
        assert "width=device-width" in content, page


# --- dialogs (FORMS 11) ---------------------------------------------------------


def _rules_for(rules, selector: str, *, at: str = "") -> list[str]:
    return [body for prelude, selectors, body in rules if prelude == at and selector in _selectors(selectors)]


def _last_phone_block(css: str) -> str:
    start = css.rindex("@media (max-width: 680px)")
    return css[start : css.index(COARSE_FIELDS, start)]


def test_every_dialog_is_bounded_by_the_visible_viewport() -> None:
    """On iOS and Android `100vh` is taller than what shows while the
    browser's bar is out, and the last action of a tall dialog went under it.
    `100dvh` is the visible height; the `100vh` line before it is what a
    browser without `dvh` keeps. Every dialog, not only the wide ones: the
    credential form grows with its channel's fields."""

    rules = _parse(fe.styles())
    bounded = [body for body in _rules_for(rules, ".auth-dialog") if "max-height" in body]
    assert len(bounded) == 1, bounded
    body = bounded[0]
    vh = body.index("max-height: calc(100vh - 32px);")
    dvh = body.index("max-height: calc(100dvh - 32px);")
    assert vh < dvh
    assert "overflow: auto;" in body
    assert "overscroll-behavior: contain;" in body
    # The wide variant only widens; a `100vh` of its own, written later,
    # would undo the `100dvh` above.
    for wide in _rules_for(rules, ".auth-dialog-wide"):
        assert "max-height" not in wide


def test_a_console_dialog_is_a_full_screen_sheet_on_a_phone() -> None:
    css = fe.styles()
    phone = _last_phone_block(css)
    rules = _parse(phone)
    sheet = _rules_for(rules, ".auth-dialog", at="@media (max-width: 680px)")
    assert len(sheet) == 1, sheet
    for declaration in (
        "width: 100%;",
        "max-width: none;",
        "height: 100vh;",
        "height: 100dvh;",
        "max-height: none;",
        "margin: 0;",
        "border-radius: 0;",
    ):
        assert declaration in sheet[0], declaration
    assert sheet[0].index("height: 100vh;") < sheet[0].index("height: 100dvh;")
    # A closed dialog stays undrawn: the sheet never sets `display`.
    assert "display" not in sheet[0]
    box = _rules_for(rules, ".auth-dialog .auth-box", at="@media (max-width: 680px)")
    assert box and "padding-bottom: calc(24px + env(safe-area-inset-bottom));" in box[0]
    assert "min-height: 100%;" in box[0]
    actions = _rules_for(rules, ".auth-actions", at="@media (max-width: 680px)")
    assert actions and "flex-direction: column;" in actions[0] and "align-items: stretch;" in actions[0]
    for selector in (".auth-actions .btn", ".auth-actions .auth-btn"):
        stretched = _rules_for(rules, selector, at="@media (max-width: 680px)")
        assert stretched and "width: 100%;" in stretched[0], selector


def test_the_main_action_is_last_in_every_console_dialog() -> None:
    """The filled action comes last in the markup, so the focus order is the
    order on screen (WCAG 2.4.3) and, stacked on a phone, it sits at the
    bottom under the thumb. `column-reverse` would have drawn it there while
    the focus still met it first."""

    html = fe.index()
    dialogs = re.findall(r'<dialog class="auth-dialog[^"]*"[^>]*>.*?</dialog>', html, re.S)
    assert len(dialogs) >= 4
    rows = re.findall(r'<div class="auth-actions">(.*?)</div>', html, re.S)
    # 5 with the channel showcase dialog (`channel-showcase-v1`).
    assert len(rows) == 5
    for row in rows:
        buttons = re.findall(r"<button\b[^>]*>", row)
        assert buttons, row
        filled = [button for button in buttons if re.search(r'class="[^"]*\bapprove\b', button)]
        assert len(filled) == 1, row
        assert buttons[-1] == filled[0], buttons[-1]


def test_enter_still_signs_in() -> None:
    """The sign-in button moved to the end of its row; it stays the form's
    only submit button, so Enter in a field still presses it."""

    html = fe.index()
    # `novalidate` since AUTH 11: the console checks the form in the reader's
    # language; the submit button is the same.
    form = html[html.index('<form class="auth-box" id="authForm" novalidate>') : html.index("</form>", html.index('id="authForm"'))]
    submits = re.findall(r'<button\b[^>]*type="submit"[^>]*>', form)
    assert len(submits) == 1 and 'id="signInBtn"' in submits[0]


# --- nothing widens a page at 320 px (FORMS 12) ---------------------------------


def test_long_strings_wrap_inside_their_row() -> None:
    """An IPv6 address in a session row, a long e-mail in a lead row, a long
    login, a channel's name or error: one word with no space, and the row
    grew past a 320 px screen, so the whole Access tab scrolled sideways."""

    rules = _parse(fe.styles())
    for selector, needs_min_width in (
        (".security-row-title > span:first-child", True),
        (".surface-name", True),
        (".surface-meta", False),
        (".surface-error", False),
        (".history", False),
    ):
        bodies = _rules_for(rules, selector)
        assert any("overflow-wrap: anywhere;" in body for body in bodies), selector
        if needs_min_width:
            # A flex item keeps `min-width: auto` and will not shrink below
            # its longest word without this.
            assert any("min-width: 0;" in body for body in bodies), selector


def test_date_fields_take_a_whole_row_on_a_phone() -> None:
    """At 16 px a whole «дд.мм.гггг, чч:мм» needs the row: two date fields
    side by side cut it at 375-430 px."""

    rules = _parse(_last_phone_block(fe.styles()))
    for selector in (".usage-chart-range .usage-chart-field", ".security-filters .publish-time-unit"):
        bodies = _rules_for(rules, selector, at="@media (max-width: 680px)")
        assert bodies and "flex-basis: 100%;" in bodies[0], selector
