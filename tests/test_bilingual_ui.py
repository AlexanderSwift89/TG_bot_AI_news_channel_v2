from __future__ import annotations

import json
import re
from pathlib import Path

from scripts.build_frontend import build_english_document, build_frontend


ROOT = Path(__file__).resolve().parents[1]
INDEX_HTML = ROOT / "app" / "static" / "index.html"

KEY_PATTERN = re.compile(r'"([a-zA-Z][\w.]*)":')


def _index_html() -> str:
    return INDEX_HTML.read_text(encoding="utf-8")


def _dictionaries() -> tuple[set[str], set[str]]:
    html = _index_html()
    block = html[html.index("const I18N = {"):html.index("const LANGUAGE_STORAGE_KEY")]
    russian = block[block.index("ru: {"):block.index("en: {")]
    english = block[block.index("en: {"):]
    return set(KEY_PATTERN.findall(russian)), set(KEY_PATTERN.findall(english))


def test_both_dictionaries_carry_the_same_keys() -> None:
    russian, english = _dictionaries()

    assert russian, "the Russian dictionary is empty"
    assert russian == english, {
        "only_ru": sorted(russian - english),
        "only_en": sorted(english - russian),
    }


def test_every_markup_key_exists_in_the_dictionary() -> None:
    html = _index_html()
    russian, _ = _dictionaries()
    used = set(re.findall(r'data-i18n(?:-aria|-alt|-placeholder)?="([\w.]+)"', html))

    assert used, "no data-i18n attributes were found"
    assert used <= russian, sorted(used - russian)


def test_language_choice_is_detected_and_persisted() -> None:
    html = _index_html()

    assert 'const LANGUAGE_STORAGE_KEY = "ainewsdesk.language";' in html
    assert 'new URLSearchParams(window.location.search).get("lang")' in html
    assert "window.localStorage.setItem(LANGUAGE_STORAGE_KEY, next)" in html
    assert "document.documentElement.lang = next" in html
    # Switching the language redraws from memory instead of refetching.
    assert "function rerenderForLanguage()" in html
    assert "renderPublicWeek(lastWeekData)" in html


def test_public_card_prefers_the_reader_language_and_marks_the_fallback() -> None:
    html = _index_html()
    helper = html[html.index("function localizedBody("):html.index("function localizedTitle(")]

    assert 'currentLanguage === "en" ? en : ru' in helper
    assert '"common.onlyRussian"' in helper
    card = html[html.index("function createArchiveItem("):html.index("function weekArchiveEntries(")]
    assert "localizedBody(item)" in card
    assert 'note.className = "lang-note"' in card


def test_moderator_console_offers_the_translation_controls() -> None:
    html = _index_html()

    assert 'id="regenerateTranslationBtn"' in html
    assert 'id="digestRegenerateTranslationBtn"' in html
    assert 'regenerate_translation: "regenerate-translation"' in html
    assert 'id="draftTranslationWarning"' in html
    assert "function renderTranslationNotice(" in html


def test_runtime_config_is_loaded_from_an_absolute_path() -> None:
    # A relative path would resolve to /en/runtime-config.js in the English build.
    html = _index_html()

    assert '<script src="/runtime-config.js"></script>' in html
    assert '<script src="runtime-config.js"></script>' not in html


def test_source_document_declares_the_hreflang_pair() -> None:
    html = _index_html()

    assert '<link rel="alternate" hreflang="ru" href="https://ainewsdesk.ru/" />' in html
    assert '<link rel="alternate" hreflang="en" href="https://ainewsdesk.ru/en/" />' in html
    assert '<link rel="alternate" hreflang="x-default" href="https://ainewsdesk.ru/" />' in html


def test_english_document_is_derived_from_the_russian_one() -> None:
    english = build_english_document(_index_html())

    assert '<html lang="en">' in english
    assert '<meta property="og:locale" content="en_US" />' in english
    assert '<link rel="canonical" href="https://ainewsdesk.ru/en/" />' in english
    assert '"inLanguage": "en-GB"' in english
    assert '<link rel="manifest" href="/en/site.webmanifest" />' in english
    # The body is the same single-page app, not a second copy of the markup.
    assert 'id="authDialog"' in english
    assert "const I18N = {" in english


def test_builder_ships_the_english_edition(tmp_path: Path) -> None:
    output = tmp_path / "frontend"

    build_frontend("https://api.example.test", output, site_url="https://news.example.test")

    english = (output / "en" / "index.html").read_text(encoding="utf-8")
    russian = (output / "index.html").read_text(encoding="utf-8")
    sitemap = (output / "sitemap.xml").read_text(encoding="utf-8")
    manifest = json.loads((output / "en" / "site.webmanifest").read_text(encoding="utf-8"))

    assert '<link rel="canonical" href="https://news.example.test/en/" />' in english
    assert '<link rel="alternate" hreflang="en" href="https://news.example.test/en/" />' in russian
    assert '<link rel="alternate" hreflang="ru" href="https://news.example.test/" />' in english
    assert "<loc>https://news.example.test/en/</loc>" in sitemap
    assert manifest["lang"] == "en"
    assert manifest["start_url"] == "/en/"
    assert "https://ainewsdesk.ru" not in english + russian + sitemap
