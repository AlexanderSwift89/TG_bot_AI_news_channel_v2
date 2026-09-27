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

import pytest

from tests import _frontend as fe

ROOT = fe.ROOT
sys.path.insert(0, str(ROOT / "scripts"))
from build_frontend import (  # noqa: E402
    DOCUMENT_ASSETS,
    EN_DIR,
    GENERATED_FILES,
    PAGES,
    STATIC_ASSETS,
    build_frontend,
    stamp_document_assets,
)

from app.api import web  # noqa: E402
from app.api.web import BRAND_ASSETS  # noqa: E402

# --- ceilings: lower them when the fix lands, never raise them --------------
# 1: `topics.catalogueLede` quotes Russian stems as examples in its English text.
EN_BODY_CYRILLIC_NODES_MAX = 1
LITERAL_TOASTS_MAX = 0
CONFIG_MESSAGE_LITERALS_MAX = 0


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

    # GENERATED_FILES: what the build writes from its own arguments -- the
    # runtime config and the redirects of /news/ and /digest/ to the API.
    built = set(STATIC_ASSETS) | set(GENERATED_FILES) | {f"{EN_DIR}/site.webmanifest"}
    built |= {page.english for page in PAGES if page.english is not None}
    uploaded = set(_put_targets())
    assert uploaded == built, {"only uploaded": uploaded - built, "only built": built - uploaded}
    served = set(BRAND_ASSETS) | set(web.DOCUMENT_ASSETS)
    assert served <= set(STATIC_ASSETS), served - set(STATIC_ASSETS)
    # The files the document links to: the build stamps them, the API serves
    # them `no-store`, and the two lists must be the same list.
    assert set(DOCUMENT_ASSETS) == set(web.DOCUMENT_ASSETS)
    assert set(DOCUMENT_ASSETS) <= set(STATIC_ASSETS)
    smoke = (ROOT / "deploy" / "smoke-test.sh").read_text(encoding="utf-8")
    for probed in re.findall(r'"\$FRONTEND_URL/([a-z0-9./-]+\.[a-z]+)"', smoke):
        assert probed in built, probed


def test_the_english_document_body_does_not_grow_more_russian(tmp_path: Path) -> None:
    """`build_english_document` used to translate `<head>` only, and the body
    of `en/index.html` was the Russian markup until the script ran -- 224
    Cyrillic nodes for a crawler of /en/. The body is now translated from the
    dictionary at build time; the count is what is left."""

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


def test_document_assets_are_stamped_with_their_content_hash(tmp_path: Path) -> None:
    """A split-out stylesheet or script sits under `max-age=86400` on the API
    origin and under the browser's heuristic cache on the static host; a new
    `index.html` (served `no-store`) would load the old file. The document
    therefore names each such file with a `?v=<hash>` of its bytes, so a
    changed file is a new URL and an unchanged one stays cached."""

    (tmp_path / "styles.css").write_bytes(b"body { color: red }")
    html = '<link rel="stylesheet" href="/styles.css" /><script src="/app.js"></script>'
    (tmp_path / "app.js").write_bytes(b"console.log(1)")

    stamped = stamp_document_assets(html, tmp_path, ("styles.css", "app.js"))

    css_hash = fe.sha256_prefix(b"body { color: red }")
    js_hash = fe.sha256_prefix(b"console.log(1)")
    assert f'href="/styles.css?v={css_hash}"' in stamped
    assert f'src="/app.js?v={js_hash}"' in stamped
    assert len(css_hash) == 10
    # The reference must be there to stamp: a silently unstamped file is the
    # cache bug this exists to prevent.
    (tmp_path / "i18n.js").write_bytes(b"const I18N = {};")
    with pytest.raises(ValueError, match="i18n.js"):
        stamp_document_assets(html, tmp_path, ("i18n.js",))


def test_the_built_documents_carry_stamped_references(tmp_path: Path) -> None:
    build_frontend("https://api.example.test", tmp_path)
    for page in PAGES:
        for document in (page.source, page.english):
            if document is None:
                continue
            html = (tmp_path / document).read_text(encoding="utf-8")
            for asset in page.assets:
                digest = fe.sha256_prefix((tmp_path / asset).read_bytes())
                assert f"/{asset}?v={digest}" in html, (document, asset)
                assert f'"/{asset}"' not in html, (document, asset)


def test_the_english_body_is_translated_from_the_dictionary(tmp_path: Path) -> None:
    """Text, `aria-label`, `alt` and `placeholder` follow `applyStaticTranslations`;
    the Russian document keeps its defaults."""

    build_frontend("https://api.example.test", tmp_path)
    english = (tmp_path / EN_DIR / "index.html").read_text(encoding="utf-8")
    russian = (tmp_path / "index.html").read_text(encoding="utf-8")

    assert 'data-i18n="auth.title">Editorial sign-in<' in english
    assert 'data-i18n="auth.title">Вход для редакции<' in russian
    assert 'data-i18n-aria="nav.tabsAria" aria-label="Console navigation"' in english
    assert 'data-i18n-aria="nav.tabsAria" aria-label="Навигация кабинета"' in russian
    assert 'data-i18n-alt="desk.coverAlt" alt="Draft cover preview"' in english
    # The marker attributes survive: the script re-applies the dictionary on a
    # language switch and needs them.
    assert english.count("data-i18n=") == russian.count("data-i18n=")
    assert english.count("data-i18n-placeholder=") == russian.count("data-i18n-placeholder=")


def test_translate_markup_escapes_and_leaves_unknown_keys_alone() -> None:
    from build_frontend import translate_markup

    html = (
        '<p data-i18n="a">Текст</p><input data-i18n-placeholder="b" placeholder="Имя" />'
        '<img data-i18n-alt="c" alt="x" /><span data-i18n="missing">Оставить</span>'
    )
    out = translate_markup(html, {"a": "Tom & Jerry <3", "b": 'Say "hi"', "c": "Cover"})

    assert '<p data-i18n="a">Tom &amp; Jerry &lt;3</p>' in out
    assert 'placeholder="Say &quot;hi&quot;"' in out and 'data-i18n-placeholder="b"' in out
    assert 'data-i18n-alt="c" alt="Cover"' in out
    assert '<span data-i18n="missing">Оставить</span>' in out
