from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INDEX_HTML = ROOT / "app" / "static" / "index.html"
MOCKUP_HTML = (
    ROOT
    / "openspec"
    / "specs"
    / "stage_1"
    / "service-architecture"
    / "web-mockup-stage1"
    / "index.html"
)
DOC_PATHS = [
    ROOT / "openspec" / "specs" / "service-spec-v1.md",
    ROOT / "openspec" / "changes" / "ai-news-web-service-v1" / "specs" / "service-v1" / "spec.md",
    ROOT / "openspec" / "changes" / "ai-news-web-service-v1" / "design.md",
    ROOT / "openspec" / "specs" / "stage_1" / "service-architecture" / "01-app-ai-news-web-service.md",
    ROOT / "openspec" / "specs" / "stage_1" / "service-architecture" / "03-mod-moderator-user.md",
    ROOT / "openspec" / "specs" / "stage_1" / "service-architecture" / "04-external-scenarios-and-api-contracts.md",
    ROOT / "openspec" / "specs" / "stage_1" / "service-architecture" / "service-architecture-stage1.md",
    ROOT / "openspec" / "specs" / "stage_1" / "service-architecture" / "web-mockup-stage1" / "WEB-SITE-DETAILED-DESCRIPTION.md",
    ROOT / "openspec" / "specs" / "stage_1" / "service-architecture" / "web-mockup-stage1" / "README.md",
    ROOT / "docs" / "runbook-local.md",
    ROOT / "docs" / "runbook-local.ru.md",
    ROOT / "docs" / "manual-scenarios-checklist.md",
    ROOT / "docs" / "deployment" / "05-acceptance-ui.ru.md",
]


def _index_html() -> str:
    return INDEX_HTML.read_text(encoding="utf-8")


def _function_body(html: str, start_needle: str, end_needle: str) -> str:
    start = html.index(start_needle)
    end = html.index(end_needle, start)
    return html[start:end]


def _require_node() -> str:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not available")
    return node


def _run_node(script: str) -> str:
    """Run `script` from a file rather than through `node -e`.

    The script carries whole slices of `index.html`, translation dictionaries
    included, and a command line has a hard length ceiling -- 32 KiB on Windows.
    Passing it inline made the suite fail with `WinError 206` the moment a
    dictionary grew, which is a property of the harness, not of the code it tests.
    """

    with tempfile.TemporaryDirectory() as workdir:
        entry = Path(workdir) / "case.mjs"
        entry.write_text(script, encoding="utf-8")
        completed = subprocess.run(
            [_require_node(), str(entry)],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
    return completed.stdout


_DOM_SHIM = r"""
class El {
  constructor(tag) {
    this.tagName = String(tag).toLowerCase();
    this.children = [];
    this.className = "";
    this._text = "";
    this.href = "";
    this.target = "";
    this.rel = "";
    this.start = undefined;
    const self = this;
    this.classList = {
      add(name) { self.className = [self.className, name].filter(Boolean).join(" "); },
    };
  }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() {
    if (this.children.length) return this.children.map((child) => child.textContent).join("");
    return this._text;
  }
  appendChild(child) { this.children.push(child); return child; }
  append(...nodes) { nodes.forEach((node) => this.appendChild(node)); }
  replaceChildren() { this.children = []; this._text = ""; }
  setAttribute(name, value) { this[name] = value; }
}
globalThis.document = { createElement: (tag) => new El(tag) };
"""

_WINDOW_SHIM = """
globalThis.window = {
  location: { search: "", pathname: "/" },
  localStorage: { getItem() { return null; }, setItem() {} },
};
"""


def _i18n_runtime() -> str:
    """Dictionary plus `t()`/`dateLocale()`, the primitives every label needs."""
    return _WINDOW_SHIM + _function_body(
        _index_html(),
        "const I18N = {",
        "function applyStaticTranslations(",
    )


def test_visible_source_limit_is_three() -> None:
    match = re.search(r"const VISIBLE_SOURCE_LIMIT = (\d+);", _index_html())
    assert match is not None
    assert int(match.group(1)) == 3


def test_render_source_links_collapses_overflow_into_details() -> None:
    html = _index_html()
    body = _function_body(html, "function renderSourceLinks(", "function updateActionButtons(")
    assert "safeLinks.slice(0, VISIBLE_SOURCE_LIMIT)" in body
    assert "safeLinks.slice(VISIBLE_SOURCE_LIMIT)" in body
    assert 'document.createElement("details")' in body
    assert 'details.className = "sources-more"' in body
    assert "formatMoreSourcesLabel(hidden.length)" in body
    assert "renderSourceList(hidden, VISIBLE_SOURCE_LIMIT)" in body
    assert "if (!hidden.length) return" in body


def test_hidden_source_list_continues_numbering() -> None:
    html = _index_html()
    body = _function_body(html, "function renderSourceList(", "function renderSourceLinks(")
    assert "if (startIndex > 0) list.start = startIndex + 1" in body


def test_source_link_containers_are_wrappers_not_bare_lists() -> None:
    html = _index_html()
    assert re.search(r'<div class="sources-block" id="draftSources">', html)
    assert re.search(r'<div class="sources-block" id="digestSources">', html)
    assert not re.search(r'<ol class="sources" id="(draft|digest)Sources">', html)
    helper = _function_body(html, "function createArchiveItem(", "function weekArchiveEntries(")
    assert 'sources.className = "sources-block"' in helper
    assert 'document.createElement("div")' in helper


def test_mockup_demonstrates_three_visible_sources_and_overflow() -> None:
    html = MOCKUP_HTML.read_text(encoding="utf-8")
    assert '<details class="sources-more">' in html
    assert "<summary>Ещё 2 источника</summary>" in html
    assert '<ol class="sources" start="4">' in html
    visible = html.split('<details class="sources-more">', 1)[0]
    assert visible.count("aria-label=\"Источник") == 3


@pytest.mark.parametrize("path", DOC_PATHS, ids=lambda path: str(path.relative_to(ROOT)))
def test_docs_describe_three_visible_sources_with_overflow(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    asserts_limit = any(
        marker in text
        for marker in (
            "первые три",
            "не более трёх",
            "сразу видны 3",
            "сразу видны первые три",
            "first three",
            "more than three",
            "VISIBLE_SOURCE_LIMIT",
        )
    )
    asserts_overflow = any(
        marker in text
        for marker in (
            "Ещё N источников",
            "выпадающ",
            "<details",
            "`details`",
            "collapsed",
        )
    )
    assert asserts_limit, f"{path.name} does not mention the 3-source visible limit"
    assert asserts_overflow, f"{path.name} does not mention the overflow control"


def _more_sources_labels(language: str) -> dict[str, str]:
    fn = _function_body(
        _index_html(),
        "function formatMoreSourcesLabel(",
        "function appendSourceListItem(",
    )
    script = (
        _i18n_runtime()
        + fn
        + f"currentLanguage = {json.dumps(language)};"
        + "const counts = [1, 2, 3, 4, 5, 11, 21, 22];"
        + "console.log(JSON.stringify(Object.fromEntries("
        + "counts.map((n) => [String(n), formatMoreSourcesLabel(n)]))));"
    )
    return json.loads(_run_node(script))


def test_format_more_sources_label_russian_pluralization() -> None:
    labels = _more_sources_labels("ru")
    assert labels["1"] == "Ещё 1 источник"
    assert labels["2"] == "Ещё 2 источника"
    assert labels["3"] == "Ещё 3 источника"
    assert labels["4"] == "Ещё 4 источника"
    assert labels["5"] == "Ещё 5 источников"
    assert labels["11"] == "Ещё 11 источников"
    assert labels["21"] == "Ещё 21 источник"
    assert labels["22"] == "Ещё 22 источника"


def test_format_more_sources_label_english_pluralization() -> None:
    labels = _more_sources_labels("en")
    assert labels["1"] == "1 more source"
    assert labels["2"] == "2 more sources"
    assert labels["5"] == "5 more sources"
    assert labels["21"] == "21 more sources"


def test_render_source_links_runtime_shows_three_and_hides_the_rest() -> None:
    helpers = _function_body(
        _index_html(),
        "function uniqueSourceLinks(",
        "function updateActionButtons(",
    )
    script = (
        _DOM_SHIM
        + _i18n_runtime()
        + helpers
        + r"""
const links = Array.from({length: 5}, (_, idx) => ({
  title: `Статья ${idx + 1}`,
  url: `https://example.com/news/${idx + 1}`,
}));
function snapshot(container) {
  const visible = container.children[0];
  const extra = container.children[1];
  return {
    wrapperClass: container.className,
    childTags: container.children.map((child) => child.tagName),
    visibleCount: visible ? visible.children.length : 0,
    hasOverflow: Boolean(extra),
    overflowTag: extra ? extra.tagName : null,
    overflowClass: extra ? extra.className : null,
    overflowOpen: extra ? Boolean(extra.open) : null,
    summary: extra ? extra.children[0].textContent : null,
    hiddenCount: extra ? extra.children[1].children.length : 0,
    hiddenStart: extra ? extra.children[1].start : null,
  };
}
const many = document.createElement("div");
renderSourceLinks(many, links, "empty");
const few = document.createElement("div");
renderSourceLinks(few, links.slice(0, 3), "empty");
const empty = document.createElement("div");
renderSourceLinks(empty, [], "Источники не указаны.");
console.log(JSON.stringify({
  many: snapshot(many),
  few: snapshot(few),
  emptyText: empty.children[0].children[0].textContent,
}));
"""
    )
    result = json.loads(_run_node(script))
    assert result["many"]["wrapperClass"] == "sources-block"
    assert result["many"]["childTags"] == ["ol", "details"]
    assert result["many"]["visibleCount"] == 3
    assert result["many"]["overflowTag"] == "details"
    assert result["many"]["overflowClass"] == "sources-more"
    assert result["many"]["overflowOpen"] is not True
    assert result["many"]["summary"] == "Ещё 2 источника"
    assert result["many"]["hiddenCount"] == 2
    assert result["many"]["hiddenStart"] == 4
    assert result["few"]["childTags"] == ["ol"]
    assert result["few"]["visibleCount"] == 3
    assert result["few"]["hasOverflow"] is False
    assert result["emptyText"] == "Источники не указаны."


def test_english_edition_shows_translated_source_titles() -> None:
    html = _index_html()
    helper = _function_body(html, "function localizedSourceLink(", "function appendSourceListItem(")

    assert 'currentLanguage === "en" && Boolean(translated)' in helper
    assert "useEnglish ? translated : original" in helper
    # The note reports the language of the linked article, not of the headline.
    assert 'language === "ru" ? "sources.russianOriginal" : null' in helper
    item = _function_body(html, "function appendSourceListItem(", "function renderSourceList(")
    assert 'badge.className = "source-note"' in item
    assert 't("sources.russianOriginalHint")' in item


def test_source_dedup_still_keys_on_the_original_title() -> None:
    # Two Russian headlines may share one English rendering; deduplicating on
    # `title_en` would silently drop a source.
    helper = _function_body(_index_html(), "function uniqueSourceLinks(", "const VISIBLE_SOURCE_LIMIT")

    assert "title_en" not in helper


def _render_sources(language: str, links: list[dict[str, str]]) -> dict:
    script = (
        _DOM_SHIM
        + _i18n_runtime()
        + _function_body(_index_html(), "function uniqueSourceLinks(", "function updateActionButtons(")
        + f"currentLanguage = {json.dumps(language)};"
        + f"const links = {json.dumps(links, ensure_ascii=False)};"
        + """
const container = document.createElement("div");
renderSourceLinks(container, links, "empty");
const list = container.children[0];
console.log(JSON.stringify(list.children.map((li) => ({
  text: li.textContent,
  childTags: li.children.map((c) => c.tagName),
  noteClass: li.children[1] ? li.children[1].className : null,
  noteText: li.children[1] ? li.children[1].textContent : null,
}))));
"""
    )
    return json.loads(_run_node(script))


_MIXED_LINKS = [
    {
        "title": "Нейросети меняют отрасль",
        "url": "https://example.ru/a",
        "title_en": "Neural networks reshape the industry",
        "language": "ru",
    },
    {"title": "OpenAI ships a model", "url": "https://example.com/b", "language": "en"},
    {"title": "Роботы на складах", "url": "https://example.ru/c", "language": "ru"},
]


def test_russian_edition_keeps_original_titles_and_adds_no_note() -> None:
    rendered = _render_sources("ru", _MIXED_LINKS)

    assert rendered[0]["text"] == "Нейросети меняют отрасль"
    assert rendered[1]["text"] == "OpenAI ships a model"
    assert rendered[2]["text"] == "Роботы на складах"
    assert all(item["noteText"] is None for item in rendered)


def test_english_edition_translates_and_marks_russian_sources() -> None:
    rendered = _render_sources("en", _MIXED_LINKS)

    assert rendered[0]["childTags"] == ["a", "span"]
    assert rendered[0]["noteClass"] == "source-note"
    assert rendered[0]["noteText"] == "Russian original"
    assert rendered[0]["text"].startswith("Neural networks reshape the industry")
    # An English source needs neither a translation nor the note.
    assert rendered[1]["childTags"] == ["a"]
    assert rendered[1]["noteText"] is None
    # A Russian source without a translation keeps its headline but is still marked.
    assert rendered[2]["text"].startswith("Роботы на складах")
    assert rendered[2]["noteText"] == "Russian original"
