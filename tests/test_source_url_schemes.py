from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import UTC, datetime

import pytest

from app.http_client import redact_url
from app.ingestion import canonicalize_url, normalize_items
from app.models import RawNewsItem
from app.sources import _item_url
from app.surfaces.dzen import sources_to_html


def _raw(url: str) -> RawNewsItem:
    return RawNewsItem(
        source_name="feed",
        title="A headline",
        url=url,
        language="en",
        published_at=datetime(2026, 9, 18, 8, 0, tzinfo=UTC),
        summary="",
    )


def test_a_javascript_link_never_becomes_a_source() -> None:
    """The scheme is the only thing that makes a link a link.

    `html.escape` on the `href` attribute is applied everywhere a source is
    rendered, and it does nothing against `javascript:` -- escaping quotes
    leaves the scheme intact. So the check has to be on the scheme, and it has
    to happen before the item is stored.
    """

    assert canonicalize_url("javascript:alert(document.domain)") == ""
    assert canonicalize_url("data:text/html,<script>1</script>") == ""
    assert canonicalize_url("HTTPS://News.Site/path/?utm_source=x") == "https://news.site/path"

    kept = normalize_items([_raw("javascript:alert(1)"), _raw("https://news.site/a")])
    assert [item.canonical_url for item in kept] == ["https://news.site/a"]


def test_the_feed_parser_skips_links_with_a_foreign_scheme() -> None:
    entry = ET.fromstring(
        "<entry xmlns='http://www.w3.org/2005/Atom'>"
        "<link rel='alternate' href='javascript:alert(1)'/>"
        "<link rel='alternate' href='https://news.site/real'/>"
        "</entry>"
    )
    assert _item_url(entry) == "https://news.site/real"

    guid_only = ET.fromstring("<item><guid>javascript:alert(1)</guid></item>")
    assert _item_url(guid_only) == ""


def test_dzen_source_list_drops_stored_links_with_a_foreign_scheme() -> None:
    html = sources_to_html(
        [
            {"url": "javascript:alert(1)", "title": "bad"},
            {"url": "https://news.site/ok", "title": "ok"},
        ]
    )
    assert "javascript:" not in html
    assert 'href="https://news.site/ok"' in html


def test_redact_url_hides_the_telegram_bot_token_in_the_path() -> None:
    """Bot API tokens travel in the path, and `_urlopen` logs the URL on TLS failure."""

    token = "123456789:AAEabcdefGHIjklMNOpqrSTUvwxYZ"
    url = f"https://api.telegram.org/bot{token}/sendMessage?chat_id=1"
    redacted = redact_url(url)
    assert token not in redacted
    assert redacted == "https://api.telegram.org/bot***/sendMessage?chat_id=1"
    # Query secrets are still redacted, and a URL without secrets is untouched.
    assert redact_url("https://x.test/a?apikey=s3cret") == "https://x.test/a?apikey=***"
    assert redact_url("https://x.test/robots.txt") == "https://x.test/robots.txt"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://reader:s3cret@feeds.example.test/rss", "https://***@feeds.example.test/rss"),
        ("https://ghp_t0ken@example.test/repo.atom", "https://***@example.test/repo.atom"),
        ("https://reader:p%40ss@[2001:db8::1]:8443/rss", "https://***@[2001:db8::1]:8443/rss"),
        ("https://reader:s3cret@x.test/a?apikey=k&sig=s", "https://***@x.test/a?apikey=***&sig=s"),
        ("https://u:p@api.telegram.org/bot123:ABC/getMe", "https://***@api.telegram.org/bot***/getMe"),
    ],
)
def test_redact_url_hides_credentials_in_the_authority(url: str, expected: str) -> None:
    """`user:password@` is a credential as surely as `?token=`, and it stayed in
    the log whenever no query key matched. A username alone goes too: a token
    passed as one (`https://<token>@host`) is a token all the same."""

    assert redact_url(url) == expected


def test_an_at_sign_outside_the_authority_is_not_a_credential() -> None:
    url = "https://x.test/people/@alice?mention=@bob#@carol"
    assert redact_url(url) == url
