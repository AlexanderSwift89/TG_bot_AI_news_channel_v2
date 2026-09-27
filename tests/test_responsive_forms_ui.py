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
