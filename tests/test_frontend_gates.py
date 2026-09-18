"""Gates that only go one way: a number that may fall and must not rise.

Three classes of front-end defect kept reappearing between reviews because
nothing measured them: the English document shipping Russian markup, English
strings shown to a Russian moderator outside the dictionary, and the static
asset list drifting between the four places that hold it. Each gate fixes the
current count as its ceiling; a fix lowers the ceiling, a regression fails.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from tests import _frontend as fe

ROOT = fe.ROOT
sys.path.insert(0, str(ROOT / "scripts"))
from build_frontend import EN_DIR, STATIC_ASSETS, build_frontend  # noqa: E402

from app.api.web import BRAND_ASSETS  # noqa: E402

# --- ceilings: lower them when the fix lands, never raise them --------------
EN_BODY_CYRILLIC_NODES_MAX = 224
LITERAL_TOASTS_MAX = 13
CONFIG_MESSAGE_LITERALS_MAX = 2


def _put_targets() -> list[str]:
    workflow = (ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
    return [
        line.strip().split()[1].removeprefix("dist/frontend/")
        for line in workflow.splitlines()
        if line.strip().startswith("put dist/frontend/")
    ]


def test_the_four_static_asset_lists_agree() -> None:
    """build_frontend writes a set of files; deploy.yml uploads a list; web.py
    serves a table; smoke-test.sh probes a few. A file added to one and not the
    others is a 404 on the site or an asset the API refuses to serve."""

    built = set(STATIC_ASSETS) | {"runtime-config.js", f"{EN_DIR}/index.html", f"{EN_DIR}/site.webmanifest"}
    uploaded = set(_put_targets())
    assert uploaded == built, {"only uploaded": uploaded - built, "only built": built - uploaded}
    served = set(BRAND_ASSETS)
    assert served <= set(STATIC_ASSETS), served - set(STATIC_ASSETS)
    smoke = (ROOT / "deploy" / "smoke-test.sh").read_text(encoding="utf-8")
    for probed in re.findall(r'"\$FRONTEND_URL/([a-z0-9./-]+\.[a-z]+)"', smoke):
        assert probed in built, probed


def test_the_english_document_body_does_not_grow_more_russian(tmp_path: Path) -> None:
    """`build_english_document` translates `<head>` only; the body of
    `en/index.html` is the Russian markup until the script runs. The count is
    what a crawler of /en/ sees. It goes down when the body is translated."""

    build_frontend("https://api.example.test", tmp_path)
    html = (tmp_path / EN_DIR / "index.html").read_text(encoding="utf-8")
    count = fe.cyrillic_i18n_nodes(fe.body_before_script(html))
    assert count <= EN_BODY_CYRILLIC_NODES_MAX, (
        f"{count} Cyrillic data-i18n nodes in the English body; ceiling is {EN_BODY_CYRILLIC_NODES_MAX}"
    )


def _after_dictionary(js: str) -> str:
    start = js.index("const I18N = {")
    return js[js.index("\n    };", start):]


def test_no_new_english_strings_reach_the_moderator_outside_the_dictionary() -> None:
    """A toast or a config message written as a literal is shown in English
    to a Russian moderator. Every string a person reads goes through `t()`."""

    after = _after_dictionary(fe.script())
    toasts = re.findall(r'showToast\(\s*(["`])((?:(?!\1).){8,})\1', after)
    assert len(toasts) <= LITERAL_TOASTS_MAX, [t[1] for t in toasts]
    messages = re.findall(r'\w+Message\s*:\s*"[A-Za-z][^"]+"', after)
    assert len(messages) <= CONFIG_MESSAGE_LITERALS_MAX, messages
