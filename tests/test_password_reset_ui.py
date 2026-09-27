"""Password recovery in the console (`moderator-password-recovery-v1`, OR-8).

A reset link is a single-secret capability: `/#reset=<id>.<secret>`. The
fragment never reaches a server log or a Referer, but the Metrika counter in
`<head>` reports `location.href`, fragment included, to mc.yandex.ru. So a
small script in `<head>`, before the counter, moves the secret into a variable
of the window and takes it off the address -- and does the same with the
`?invite=` id, the half of an invitation that rides in the query string.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from scripts.build_frontend import EN_DIR, build_frontend
from tests import _frontend as fe

COUNTER_COMMENT = "<!-- Yandex.Metrika counter -->"
COUNTER_INIT = "ym(112013823, 'init'"
# A 32-hex challenge id and a `token_urlsafe(32)` secret, mixed case on purpose:
# the secret is case-sensitive and must arrive exactly as mailed.
CHALLENGE_ID = "0123456789abcdef0123456789abcdef"
SECRET = "AbCdEf-_GhIjKlMnOpQrStUvWxYz0123456789aBcDe"


def _scrubber(html: str) -> str:
    """The body of the `<script>` that carries the reset secret away."""

    marker = html.index("window.__passwordResetFragment")
    start = html.rindex("<script", 0, marker)
    body = html.index(">", start) + 1
    return html[body : html.index("</script>", marker)]


def _run_scrubber(*, pathname: str = "/", search: str = "", hash_: str = "") -> dict:
    script = (
        "const calls = [];\n"
        "globalThis.window = {\n"
        f"  location: {{ pathname: {json.dumps(pathname)}, search: {json.dumps(search)}, hash: {json.dumps(hash_)} }},\n"
        "  history: { replaceState(state, title, url) { calls.push(url); } },\n"
        "};\n"
        + _scrubber(fe.index())
        + "\nconsole.log(JSON.stringify({\n"
        "  calls,\n"
        "  reset: window.__passwordResetFragment === undefined ? null : window.__passwordResetFragment,\n"
        "  invite: window.__inviteChallengeId === undefined ? null : window.__inviteChallengeId,\n"
        "}));\n"
    )
    return json.loads(fe.run_node(script))


def _order_in(html: str) -> tuple[int, int, int]:
    scrubber = html.index("window.__passwordResetFragment")
    return scrubber, html.index(COUNTER_COMMENT), html.index(COUNTER_INIT)


# --- the scrubber in <head> (AUTH 5) --------------------------------------------


def test_the_reset_secret_leaves_the_address_before_the_counter_reads_it() -> None:
    html = fe.index()
    head = html[: html.index("</head>")]
    scrubber, comment, init = _order_in(html)
    assert scrubber < comment < init < len(head)
    body = _scrubber(html)
    assert "history.replaceState" in body
    # It moves the secret into memory and nowhere else.
    for leak in ("localStorage", "sessionStorage", "document.cookie", "fetch(", "XMLHttpRequest", "sendBeacon"):
        assert leak not in body, leak


def test_the_secret_is_kept_exactly_and_the_address_keeps_the_rest() -> None:
    seen = _run_scrubber(
        search="?week=2026-09-14&invite=4f2a",
        hash_=f"#reset={CHALLENGE_ID}.{SECRET}",
    )
    assert seen["reset"] == f"{CHALLENGE_ID}.{SECRET}"
    assert seen["invite"] == "4f2a"
    # One rewrite: the invitation id and the fragment are gone, the week stays.
    assert seen["calls"] == ["/?week=2026-09-14"]


def test_the_prefix_is_read_without_case_but_the_secret_is_not_folded() -> None:
    seen = _run_scrubber(hash_=f"#RESET={CHALLENGE_ID}.{SECRET}")
    assert seen["reset"] == f"{CHALLENGE_ID}.{SECRET}"
    assert seen["calls"] == ["/"]


def test_an_invitation_alone_leaves_the_address_too() -> None:
    seen = _run_scrubber(pathname="/en/", search="?invite=9c1d")
    assert seen == {"calls": ["/en/"], "reset": None, "invite": "9c1d"}


def test_an_ordinary_address_is_left_alone() -> None:
    seen = _run_scrubber(search="?week=2026-09-14", hash_="#post-42")
    assert seen == {"calls": [], "reset": None, "invite": None}


def test_the_built_documents_keep_the_scrubber_first(tmp_path: Path) -> None:
    build_frontend("https://api.example.test", tmp_path)
    for document in (tmp_path / "index.html", tmp_path / EN_DIR / "index.html"):
        html = document.read_text(encoding="utf-8")
        scrubber, comment, init = _order_in(html)
        assert scrubber < comment < init, document


def test_the_counter_never_records_sessions() -> None:
    """A session recording would capture the new password as it is typed."""

    init = re.search(r"ym\(112013823, 'init', \{([^}]*)\}\);", fe.index())
    assert init, "the counter's init call moved"
    assert "webvisor:false" in init.group(1)


def test_the_console_takes_the_invitation_the_scrubber_kept() -> None:
    body = fe.function_body(fe.app_js(), "function consumeInviteParam(", "function resetLoginCodeStep(")
    assert "window.__inviteChallengeId" in body
    # An address the scrubber never saw (a browser without `history`) still works.
    assert 'get("invite")' in body
