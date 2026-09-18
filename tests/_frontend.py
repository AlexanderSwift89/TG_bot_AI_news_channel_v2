"""Shared helpers for the tests that read or execute `app/static/index.html`.

Until now every UI test file carried its own copy of these four functions.
One module means one place to change when the frontend is split into
`styles.css`, `i18n.js` and `app.js` -- the tests keep working through
`document()` and `script()` whatever file the text happens to live in.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = ROOT / "app" / "static"
INDEX_HTML = STATIC_DIR / "index.html"
STYLES_CSS = STATIC_DIR / "styles.css"

_CYRILLIC = re.compile(r"[А-Яа-яЁё]")


def sha256_prefix(data: bytes, length: int = 10) -> str:
    """The cache stamp of a document asset, as `build_frontend` computes it."""

    return hashlib.sha256(data).hexdigest()[:length]


I18N_JS = STATIC_DIR / "i18n.js"


def index() -> str:
    """`index.html` exactly as shipped, without the files it links."""

    return INDEX_HTML.read_text(encoding="utf-8")


def i18n() -> str:
    """The interface dictionary, which left the document in F3 (`app/static/i18n.js`)."""

    return I18N_JS.read_text(encoding="utf-8")


def document() -> str:
    """The document as the browser sees it: `index.html` with the scripts it links spliced in.

    `i18n.js` (and later `app.js`) are loaded by `<script src>` tags; here they
    are put back where the tag stands, re-indented by the four spaces a script
    block carries, so the text reads exactly as it did when everything lived
    in one file. The tests are text-level: they look for a key in the
    dictionary, a function body, a line of markup -- what the browser
    executes, not which file it came from.
    """

    html = index()
    newline = "\r\n" if "\r\n" in html else "\n"
    tag = '  <script src="/i18n.js"></script>' + newline + "  <script>" + newline
    if tag in html:
        script = i18n().replace("\r\n", "\n")
        indented = newline.join(("    " + line) if line else line for line in script.split("\n"))
        html = html.replace(tag, "  <script>" + newline + indented.rstrip() + newline, 1)
    return html


def styles() -> str:
    """The stylesheet, which left the document in F2 (`app/static/styles.css`)."""

    return STYLES_CSS.read_text(encoding="utf-8")


def script() -> str:
    """The application script: the last `<script>` block of the document."""

    html = document()
    start = html.rindex("<script>") + len("<script>")
    end = html.rindex("</script>")
    return html[start:end]


def function_body(html: str, start_needle: str, end_needle: str) -> str:
    """The slice of `html` between two needles -- one function, one dictionary."""

    start = html.index(start_needle)
    end = html.index(end_needle, start)
    return html[start:end]


def require_node() -> str:
    """The node binary, or a skip outside CI.

    In CI the skip is a failure: the workflow declares node, so its absence is a
    broken runner, not an environment without a front-end toolchain.
    """

    node = shutil.which("node")
    if node is None:
        import os

        if os.environ.get("CI"):
            pytest.fail("node is required in CI for the front-end tests")
        pytest.skip("node is not available")
    return node


def run_node(script_text: str) -> str:
    """Run `script_text` from a file rather than through `node -e`.

    The script carries whole slices of `index.html`, translation dictionaries
    included, and a command line has a hard length ceiling -- 32 KiB on Windows.
    """

    with tempfile.TemporaryDirectory() as workdir:
        entry = Path(workdir) / "case.mjs"
        entry.write_text(script_text, encoding="utf-8")
        completed = subprocess.run(
            [require_node(), str(entry)],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
    return completed.stdout


def body_before_script(html: str) -> str:
    """Markup of `<body>` up to the application script: what a reader sees
    before any JavaScript runs -- and what a crawler indexes."""

    start = html.index("<body")
    end = html.rindex("<script>")
    return html[start:end]


def cyrillic_i18n_nodes(html: str) -> int:
    """Number of `data-i18n*` attributes whose element text is Cyrillic.

    Counted on the markup, not the rendered DOM: a `data-i18n` element whose
    default text is Russian is what `/en/` shows until the script replaces it,
    and what a crawler sees.
    """

    count = 0
    for match in re.finditer(r"<[a-z][^>]*\bdata-i18n(?:-[a-z]+)?=\"[^\"]+\"[^>]*>([^<]*)<", html):
        if _CYRILLIC.search(match.group(1)):
            count += 1
    return count
