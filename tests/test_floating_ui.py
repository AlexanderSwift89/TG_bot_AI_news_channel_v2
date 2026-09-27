"""Floating layers of the console: where a tooltip opens, how it lives, and
that a closed one leaves the controls under it alone.

The defect this file was written for: a closed rich tooltip was only
transparent (`opacity: 0`, `pointer-events: auto`), so its 320 px box stayed
laid out over the controls under the info icon. Hovering "Generate" opened
the explanation on top of the button, and a click on the button landed on
the text -- the queue's main action could not be pressed with a mouse, and
a tap on a phone showed the tooltip instead. The same box sat over twenty
controls across the tabs.

`chooseFloatingPlacement` is pure and runs under node as it ships;
`setupTooltips` and `setupMenu` run against a small fake DOM.
"""

from __future__ import annotations

import json
import re

import pytest

from tests import _frontend as fe

pytestmark = pytest.mark.usefixtures("_node")


@pytest.fixture(scope="module")
def _node() -> None:
    fe.require_node()


def _placement_code() -> str:
    return fe.function_body(fe.script(), "const FLOATING_GAP = 8;", "const FLOATING_OBSTACLES =")


def _place(anchor: dict, size: dict, viewport: dict, obstacles: list[dict], keep: str = "") -> dict:
    script = (
        _placement_code()
        + f"\nconsole.log(JSON.stringify(chooseFloatingPlacement({json.dumps(anchor)}, "
        f"{json.dumps(size)}, {json.dumps(viewport)}, {json.dumps(obstacles)}, {json.dumps(keep)})));\n"
    )
    return json.loads(fe.run_node(script))


def _rect(left: float, top: float, width: float, height: float) -> dict:
    return {"left": left, "top": top, "right": left + width, "bottom": top + height}


def _overlaps(a: dict, b: dict) -> bool:
    return min(a["right"], b["right"]) > max(a["left"], b["left"]) and min(a["bottom"], b["bottom"]) > max(a["top"], b["top"])


def _box(spot: dict, size: dict) -> dict:
    return _rect(spot["left"], spot["top"], size["width"], size["height"])


# The review queue on a 1280 px desk, as measured in the browser: the info icon
# at the end of the heading, "Generate" and the date bar under it, the folded
# model panel above it.
DESK = {"width": 1265, "height": 900}
QUEUE_ICON = _rect(1170, 335, 32, 32)
TIP = {"width": 320, "height": 124}
GENERATE = _rect(980, 390, 207, 40)
DATE_PREV = _rect(972, 424, 40, 40)
DATE_INPUT = _rect(1016, 424, 127, 40)
MODEL_PANEL = _rect(961, 248, 260, 56)


def test_the_queue_explanation_does_not_cover_the_button_it_explains() -> None:
    spot = _place(QUEUE_ICON, TIP, DESK, [GENERATE, DATE_PREV, DATE_INPUT, MODEL_PANEL])
    box = _box(spot, TIP)

    assert spot["placement"].startswith("above")
    for control in (GENERATE, DATE_PREV, DATE_INPUT):
        assert not _overlaps(box, control)
    assert not _overlaps(box, QUEUE_ICON)


def test_with_no_room_above_it_opens_below() -> None:
    icon = _rect(1170, 40, 32, 32)
    spot = _place(icon, TIP, DESK, [])

    assert spot["placement"].startswith("below")
    assert spot["top"] == 40 + 32 + 8


def test_it_prefers_the_side_that_hides_fewer_controls() -> None:
    # Two buttons above the icon, one below: below wins, even though above
    # comes first when nothing is in the way.
    above = [_rect(900, 250, 120, 40), _rect(1040, 250, 120, 40)]
    below = [_rect(1100, 390, 60, 40)]
    spot = _place(QUEUE_ICON, TIP, DESK, above + below)

    assert spot["placement"].startswith("below")


def test_on_a_phone_it_stays_inside_the_screen_and_off_the_icon() -> None:
    phone = {"width": 375, "height": 812}
    size = {"width": 343, "height": 150}
    for icon in (_rect(327, 400, 32, 32), _rect(16, 400, 32, 32), _rect(170, 60, 32, 32), _rect(170, 740, 32, 32)):
        spot = _place(icon, size, phone, [])
        box = _box(spot, size)
        assert box["left"] >= 16 and box["right"] <= 375 - 16, (icon, spot)
        assert box["top"] >= 16 and box["bottom"] <= 812 - 16, (icon, spot)
        assert not _overlaps(box, icon), (icon, spot)


def test_while_the_page_scrolls_it_keeps_its_side() -> None:
    # Below would hide nothing and above would hide a button, but the tooltip
    # already opened above: while that still fits, it stays there.
    spot = _place(QUEUE_ICON, TIP, DESK, [_rect(1000, 250, 150, 40)], keep="above-end")

    assert spot["placement"] == "above-end"


def test_when_nothing_fits_it_takes_the_roomier_side_inside_the_screen() -> None:
    landscape = {"width": 812, "height": 200}
    size = {"width": 320, "height": 180}
    spot = _place(_rect(700, 60, 32, 32), size, landscape, [])
    box = _box(spot, size)

    assert spot["placement"] in {"above-end", "below-end"}
    assert box["top"] >= 16 - 0.5
    assert box["left"] >= 16 and box["right"] <= 812 - 16


# --- the tooltip's life --------------------------------------------------------

_FAKE_DOM = r"""
class ClassList {
  constructor() { this.names = new Set(); }
  add(name) { this.names.add(name); }
  remove(name) { this.names.delete(name); }
  contains(name) { return this.names.has(name); }
  toggle(name, on) { if (on === undefined ? !this.names.has(name) : on) this.names.add(name); else this.names.delete(name); }
}
class El {
  constructor(id, attrs = {}) {
    this.id = id; this.attrs = attrs; this.classList = new ClassList(); this.listeners = {};
    this.dataset = {}; this.style = {}; this.parent = null; this.children = []; this.focusVisible = false;
    this.hidden = false; this.offsetHeight = 0; this.rect = { left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0 };
  }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  fire(type, init = {}) {
    const event = { type, target: this, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; },
      stopPropagation() {}, ...init };
    (this.listeners[type] || []).forEach((fn) => fn(event));
    return event;
  }
  getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  contains(other) { for (let node = other; node; node = node.parent) if (node === this) return true; return false; }
  matches(selector) { return selector === ":focus-visible" ? this.focusVisible : false; }
  append(child) { if (child.parent) child.parent.children = child.parent.children.filter((c) => c !== child); child.parent = this; this.children.push(child); }
  getBoundingClientRect() { return this.rect; }
  focus() { this.focused = true; }
  querySelectorAll() { return this.children; }
}
const body = new El("body");
const byId = {};
const docListeners = {};
globalThis.document = {
  body,
  documentElement: { clientWidth: 1265 },
  getElementById: (id) => byId[id] || null,
  querySelectorAll: (selector) => selector === ".md-tooltip-trigger" ? triggers : [],
  addEventListener(type, fn) { (docListeners[type] = docListeners[type] || []).push(fn); },
};
const fireDocument = (type, init) => (docListeners[type] || []).forEach((fn) => fn({ type, ...init }));
globalThis.window = {
  innerHeight: 900,
  setTimeout: (fn, ms) => setTimeout(fn, ms),
  clearTimeout: (handle) => clearTimeout(handle),
  requestAnimationFrame: () => 0,
  addEventListener() {},
};
function pair(name) {
  const header = new El(name + "Header");
  const trigger = new El(name + "Trigger", { "aria-describedby": name + "Tip" });
  const tip = new El(name + "Tip");
  header.append(trigger);
  header.append(tip);
  byId[name + "Tip"] = tip;
  return { header, trigger, tip };
}
const queue = pair("queue");
const topics = pair("topics");
const triggers = [queue.trigger, topics.trigger];
const placed = [];
function placeTooltip(trigger, tip, keep = "") { placed.push(tip.id); tip.dataset.placement = keep || "above-end"; }
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const isOpen = (tip) => tip.classList.contains("is-open");
const mouse = { pointerType: "mouse" };
"""


def _tooltip_run(scenario: str) -> dict:
    code = fe.function_body(fe.script(), "const TOOLTIP_SHOW_DELAY = 120;", "function refreshExpansionStates(")
    code = code.replace("const TOOLTIP_SHOW_DELAY = 120;", "const TOOLTIP_SHOW_DELAY = 5;")
    code = code.replace("const TOOLTIP_HIDE_DELAY = 160;", "const TOOLTIP_HIDE_DELAY = 5;")
    script = _FAKE_DOM + code + "\nsetupTooltips();\n(async () => {\nconst out = {};\n" + scenario + "\nconsole.log(JSON.stringify(out));\n})();\n"
    return json.loads(fe.run_node(script))


def test_the_delays_are_the_ones_the_harness_shortens() -> None:
    script = fe.script()
    assert "const TOOLTIP_SHOW_DELAY = 120;" in script
    assert "const TOOLTIP_HIDE_DELAY = 160;" in script


def test_tooltips_move_to_the_body_and_start_closed() -> None:
    out = _tooltip_run(
        """
out.parents = [queue.tip.parent.id, topics.tip.parent.id];
out.open = [isOpen(queue.tip), isOpen(topics.tip)];
"""
    )
    assert out["parents"] == ["body", "body"]
    assert out["open"] == [False, False]


def test_hover_opens_after_a_moment_and_leaving_closes_unless_the_pointer_is_on_the_text() -> None:
    out = _tooltip_run(
        """
queue.trigger.fire("pointerenter", mouse);
out.immediately = isOpen(queue.tip);
await sleep(20);
out.afterDelay = isOpen(queue.tip);
queue.trigger.fire("pointerleave", mouse);
queue.tip.fire("pointerenter", mouse);
await sleep(20);
out.onTheText = isOpen(queue.tip);
queue.tip.fire("pointerleave", mouse);
await sleep(20);
out.afterLeavingTheText = isOpen(queue.tip);
"""
    )
    assert out == {"immediately": False, "afterDelay": True, "onTheText": True, "afterLeavingTheText": False}


def test_a_touch_does_not_count_as_hover() -> None:
    out = _tooltip_run(
        """
queue.trigger.fire("pointerenter", { pointerType: "touch" });
await sleep(20);
out.open = isOpen(queue.tip);
"""
    )
    assert out["open"] is False


def test_a_click_pins_it_a_second_click_closes_it_and_a_summary_does_not_fold() -> None:
    out = _tooltip_run(
        """
const first = queue.trigger.fire("click");
out.prevented = first.defaultPrevented;
queue.trigger.fire("pointerleave", mouse);
await sleep(20);
out.pinned = isOpen(queue.tip);
queue.trigger.fire("click");
out.second = isOpen(queue.tip);
"""
    )
    assert out == {"prevented": True, "pinned": True, "second": False}


def test_a_press_on_the_text_closes_it_and_a_press_elsewhere_too() -> None:
    out = _tooltip_run(
        """
queue.trigger.fire("click");
fireDocument("pointerdown", { target: queue.tip });
out.pressOnText = isOpen(queue.tip);
const click = queue.tip.fire("click");
out.clickOnText = isOpen(queue.tip);
out.clickPrevented = click.defaultPrevented;
queue.trigger.fire("click");
fireDocument("pointerdown", { target: new El("generateDraftBtn") });
out.pressElsewhere = isOpen(queue.tip);
"""
    )
    assert out == {"pressOnText": True, "clickOnText": False, "clickPrevented": True, "pressElsewhere": False}


def test_escape_closes_it_and_hover_does_not_reopen_it_until_the_pointer_leaves() -> None:
    out = _tooltip_run(
        """
queue.trigger.fire("pointerenter", mouse);
await sleep(20);
fireDocument("keydown", { key: "Escape" });
out.afterEscape = isOpen(queue.tip);
queue.trigger.fire("pointerenter", mouse);
await sleep(20);
out.stillOver = isOpen(queue.tip);
queue.trigger.fire("pointerleave", mouse);
queue.trigger.fire("pointerenter", mouse);
await sleep(20);
out.afterComingBack = isOpen(queue.tip);
"""
    )
    assert out == {"afterEscape": False, "stillOver": False, "afterComingBack": True}


def test_keyboard_focus_opens_it_a_mouse_focus_does_not_and_blur_closes_it() -> None:
    out = _tooltip_run(
        """
queue.trigger.focusVisible = false;
queue.trigger.fire("focus");
out.mouseFocus = isOpen(queue.tip);
queue.trigger.focusVisible = true;
queue.trigger.fire("focus");
out.keyboardFocus = isOpen(queue.tip);
queue.trigger.fire("blur");
out.afterBlur = isOpen(queue.tip);
"""
    )
    assert out == {"mouseFocus": False, "keyboardFocus": True, "afterBlur": False}


def test_one_tooltip_at_a_time() -> None:
    out = _tooltip_run(
        """
queue.trigger.fire("click");
topics.trigger.fire("click");
out.open = [isOpen(queue.tip), isOpen(topics.tip)];
"""
    )
    assert out["open"] == [False, True]


# --- the overflow menu -----------------------------------------------------------


def _menu_run(button_top: float, viewport_height: float, menu_height: float) -> dict:
    code = fe.function_body(fe.script(), "function setupMenu(", "// Where a floating box opens next to its anchor.")
    script = (
        _FAKE_DOM
        + "const FLOATING_GAP = 8;\n"
        + code
        + f"""
window.innerHeight = {viewport_height};
const button = new El("moreBtn");
const menu = new El("moreMenu");
menu.hidden = true;
menu.offsetHeight = {menu_height};
const item = new El("item", {{ role: "menuitem" }});
menu.append(item);
button.rect = {{ left: 300, top: {button_top}, right: 344, bottom: {button_top} + 44, width: 44, height: 44 }};
byId.moreBtn = button;
byId.moreMenu = menu;
setupMenu("moreBtn", "moreMenu");
button.fire("click");
console.log(JSON.stringify({{ open: !menu.hidden, above: menu.classList.contains("is-above"), focused: Boolean(item.focused) }}));
"""
    )
    return json.loads(fe.run_node(script))


def test_the_menu_opens_below_when_there_is_room() -> None:
    assert _menu_run(button_top=200, viewport_height=812, menu_height=369) == {"open": True, "above": False, "focused": True}


def test_the_menu_opens_upwards_low_on_the_screen() -> None:
    assert _menu_run(button_top=700, viewport_height=812, menu_height=369) == {"open": True, "above": True, "focused": True}


# --- what the stylesheet must keep ------------------------------------------------


def _rule(css: str, selector: str) -> str:
    match = re.search(r"(?m)^" + re.escape(selector) + r" \{(.*?)^\}", css, re.S)
    assert match, f"no rule for {selector}"
    return match.group(1)


def test_a_closed_tooltip_is_not_rendered_at_all() -> None:
    css = fe.styles()
    base = _rule(css, ".md-tooltip")

    assert "display: none;" in base
    assert "position: fixed;" in base
    assert ".md-tooltip.is-open {" in css
    # The CSS-only opening, and the transparent box it needed, are gone: the
    # script alone decides, and a rich tooltip never asks for pointer events
    # while closed.
    assert ".md-tooltip-anchor:hover" not in css
    assert ".md-tooltip-anchor:focus-within" not in css
    assert "opacity: 0;\n  transition: opacity" not in base
    assert "pointer-events: auto" not in _rule(css, ".md-tooltip--rich")


def test_icon_buttons_do_not_clip_their_touch_target() -> None:
    css = fe.styles()

    assert "overflow: hidden" not in _rule(css, ".md-icon-btn")
    assert ".md-icon-btn::after { content: \"\"; position: absolute; inset: -4px; }" in css
    assert ".md-tooltip-trigger::after { inset: -6px; }" in css


def test_the_tab_strip_scrolls_sideways_only() -> None:
    css = fe.styles()
    material = css[css.index("/* Tabs: primary tabs with the 3 px indicator."):]

    assert "overflow-y: hidden;" in material[: material.index("}")]
    assert ".tab.active::after { left: 16px; right: 16px; bottom: 0;" in material
    assert ".tab:focus-visible { outline-offset: -3px; }" in material


def test_sign_out_never_shrinks_below_its_text() -> None:
    css = fe.styles()

    assert ".session-bar > .auth-btn { flex: none; }" in css
    assert ".session-bar > select.auth-input { width: auto;" in css


def test_the_phone_layout_keeps_the_date_whole_and_the_fields_at_sixteen_pixels() -> None:
    css = fe.styles()
    phone = css[css.rindex("@media (max-width: 680px)"):]
    phone = phone[: phone.index("@media (prefers-reduced-motion")]

    assert ".queue-datebar-row input.auth-input { flex: 1 1 136px; min-width: 136px; }" in phone
    assert ".topic-row-head { flex-direction: column; align-items: stretch; }" in phone
    assert ".week-nav .btn:not(.usage-current-btn) { padding: 0; }" in phone
    # The 16 px fields moved to their own block, which a phone width and a
    # touch device of any width both reach (`responsive-forms-v1`, OR-3).
    touch = css[css.index("@media (any-pointer: coarse), (max-width: 680px)"):]
    touch = touch[: touch.index("}\n}")]
    assert ".queue-datebar-row input.auth-input," in touch
    assert "font-size: 16px;" in touch
