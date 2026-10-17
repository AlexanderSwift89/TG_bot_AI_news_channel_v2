"""The extraction of Discovery v2: the text, the date and the lead of a fetched page (step DS-2.4).

`docs/discovery/04-retrieval.md` §3 and C5, `08-threat-model.md` T2-HTML, plan
step 2.4, decisions R-D7, R-D29 and R-D38. A free module
(`app.discovery.paid.FREE_MODULES`): it reaches no network and spends nothing.

**A string, never bytes.** `trafilatura.extract` and `htmldate.find_date` are
given a `str` this module decoded, never the bytes of the answer: handed
bytes, trafilatura inflates whatever starts like gzip, zstd or brotli by its
signature, and both guess the encoding their own way. The bytes are read here
in the order of the HTML standard: a byte order mark, then the charset of
`Content-Type`, then `<meta charset>` or the XML declaration in the first
4 KiB, then UTF-8 -- and windows-1251 for a page that is not UTF-8 and says
nothing, the encoding a Russian site falls back to. A label outside the
encodings of the web (`WEB_ENCODINGS`) is not obeyed: `zlib_codec` or
`unicode_escape` in a header is an attack, not a charset. A string that
begins like an address and has no space is not a page either: htmldate reads
such a string as a URL and downloads it with a client of its own -- past
every gate of the fetcher.

**Bounds** (T2-HTML). The page is at most 2 MiB (the fetcher's limit, plan
step 2.3a); a page that opens more than `MAX_TREE_SIZE` elements is not parsed
at all, and trafilatura's own `MAX_TREE_SIZE` bounds the tree it extracts. The
work runs on at most four threads of the process (R-D38), each page within
`PAGE_DEADLINE_SECONDS`. A thread cannot be stopped, so a page past its
deadline is *abandoned*: the run goes on without it, the thread finishes on
its own and keeps its place among the four until it does -- they are never
more. Every abandoned thread is counted (`ExtractionThreads`) and logged as a
`WARNING` for the operator's check (step 3.9). A process of its own, killed on
the deadline, is the decision of a measurement and an ADR (R-D38).

**The date** comes from the first link of the chain that has one (`04` §3.2):
the page's markup (JSON-LD `datePublished`, microdata, `<time pubdate>`), its
`<meta>` (`article:published_time` and the like), its address
(`/2026/10/12/`), htmldate, and last the feed the address came from. A date
without its time zone is a day, not a moment. When the page's date and the
feed's are more than 24 hours apart, the earlier one is taken and the
candidate is flagged `date_conflict`. No date is `None`, never «now». htmldate
runs in its fast mode: the extensive one reads a bare year in the text -- «к
2026 году», «© 2003-2026» -- as the first of January of it, and, asked for the
earliest date, made a copyright line the date of the news (htmldate 1.11).

**The lead** (R-D29) is whole sentences from the start of the text: at most
600 characters for the pool, kept 14 days as the input of the vector; 600 to
1 200 for the author, cut from the full text while it is kept
(`author_lead`). A text shorter than 500 characters is no text -- a stub, a
paywall, a script: the candidate keeps its title and snippet. Where
trafilatura finds less, the page's JSON-LD `articleBody` is the fallback.

**What is kept** (R-D7). The full text, compressed, in `texts` of the search
file under the hash of the address and the day (`DiscoveryStore.put_text`),
until the decision on the last draft that refers to it plus 72 hours and
seven days at most. A page whose publisher refused AI processing (`noai`) or
that stands behind a paywall (`FetchResult.text_allowed` false) is not read
at all -- the candidate keeps the title and the snippet of its search result
or feed entry -- and the texts of its address kept before are dropped. A
material with the signs of «З-01»..«З-03» (gate Q8,
`app.discovery.policy.material_level`) is dropped at once: no text, no
candidate, no address in the log; the journal row of its page load keeps the
hash and the category (`07` §5.3). So is a page level M finds the forbidden
thing by its titles and lead (step DS-3.4, `MaterialGate.level_m`); what
level M finds short of that -- the categories the page touches, a name that
calls for a mark, read in the full text too -- goes with the extraction to
the candidate's flags, and its decision to the same journal row. Nothing of
a text reaches the main database (I-D7).

**Locks and threads.** The threads come from `app.discovery.paid.free_pool`
and the tasks go through `submit_free`: the pool's guard, an empty context.
A task holds no lock and touches no database; what is kept and journaled is
written by the calling thread after the task, one file's lock at a time, and
the calling thread refuses to start under any lock (I-D2). No address, text
or brief goes into a log line or an exception (I-D12).
"""

from __future__ import annotations

import codecs
import json
import logging
import re
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, wait
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from functools import cache
from typing import TYPE_CHECKING, Any
from urllib.parse import urljoin, urlsplit

from app.db import lock_state
from app.discovery import paid
from app.discovery.fetcher import MAX_URL_CHARS, PAGE_BYTES, FetchResult, FetchScope
from app.discovery.policy.gates import GateDecision
from app.discovery.policy.index import PolicyIndex, load_index
from app.discovery.policy.material_level import MaterialCheck, MaterialGate, journal_entry
from app.discovery.store import LEAD_MAX_CHARS, TEXT_MAX_CHARS, TextRef, url_digest
from app.time_utils import utc_now_naive

if TYPE_CHECKING:  # pragma: no cover - typing only
    from configparser import ConfigParser

    from app.db import Database
    from app.discovery.store import DiscoveryStore
    from app.service import AINewsService

logger = logging.getLogger(__name__)

# --- the numbers -----------------------------------------------------------------------------

# The elements a page may open to be parsed at all (`08` T2-HTML, «DOM > M
# узлов»), and the size of the tree trafilatura may extract (its own
# `MAX_TREE_SIZE`). A news page has a few thousand.
MAX_TREE_SIZE = 50_000
# Less than this is no text (`04-retrieval.md`, «Параметры»: `extract.min_text_chars`).
MIN_TEXT_CHARS = 500
# The leads of R-D29: the pool's, and the author's while the full text is kept.
POOL_LEAD_CHARS = LEAD_MAX_CHARS
AUTHOR_LEAD_MIN = 600
AUTHOR_LEAD_MAX = 1200
# R-D38: at most four threads of extraction in the process, each page within
# its deadline (`04-retrieval.md`, «Параметры»: `extract.deadline_s`).
MAX_WORKERS = 4
PAGE_DEADLINE_SECONDS = 5.0
# How much of the page is read for a declared charset: the standard's 1024
# bytes, and room for the comments and scripts some heads begin with.
_PRESCAN_BYTES = 4096
# A date later than this is a typo or a lie; one before 1995 is not news.
_FUTURE_SLACK = timedelta(days=1)
_EARLIEST_YEAR = 1995
# A page's date and a feed's further apart than this disagree (`04` §3.2).
DATE_CONFLICT = timedelta(hours=24)
# How much of a JSON-LD block is read, and how many of its nodes are walked.
_JSON_CHARS = 1 << 20
_JSON_NODES = 50_000
# A title is a title.
_TITLE_CHARS = 400

# --- what an extraction ends with ------------------------------------------------------------

STATUS_TEXT = "text"  # the text is kept, the lead is from it
STATUS_NO_TEXT = "no_text"  # nothing usable: the title and the snippet
STATUS_TITLE_ONLY = "title_only"  # the publisher's refusal: the title and the snippet, the page not read
STATUS_DROPPED = "dropped"  # gate Q8 or level M: nothing of it is kept, the candidate included
STATUS_DEFERRED = "deferred"  # not started: no thread free, or no time left

REASON_NOT_OK = "not_ok"
REASON_NOT_HTML = "not_html"
REASON_TREE = "tree_too_large"
REASON_SHORT = "short"
REASON_FAILED = "extract_failed"
REASON_TIMEOUT = "timeout"
REASON_BUSY = "threads_busy"
REASON_OUT_OF_TIME = "out_of_time"
REASON_Q8 = "q8"
REASON_M = "m"

FLAG_DATE_CONFLICT = "date_conflict"

# Where a date came from: the column `date_source` of a candidate.
DATE_MARKUP = "markup"
DATE_META = "meta"
DATE_URL = "url"
DATE_HTMLDATE = "htmldate"
DATE_FEED = "feed"

# --- decoding --------------------------------------------------------------------------------

_BOMS = ((b"\xef\xbb\xbf", "utf-8"), (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be"))
# The encodings of the WHATWG Encoding Standard, by Python's name. UTF-16 is
# honoured from a byte order mark only, as the standard says.
_WEB_LABELS = (
    "utf-8", "ibm866", "iso-8859-2", "iso-8859-3", "iso-8859-4", "iso-8859-5", "iso-8859-6", "iso-8859-7",
    "iso-8859-8", "iso-8859-10", "iso-8859-13", "iso-8859-14", "iso-8859-15", "iso-8859-16", "koi8-r", "koi8-u",
    "mac-roman", "cp874", "cp1250", "cp1251", "cp1252", "cp1253", "cp1254", "cp1255", "cp1256", "cp1257", "cp1258",
    "mac-cyrillic", "gbk", "gb18030", "big5", "euc-jp", "iso-2022-jp", "shift_jis", "euc-kr",
)
WEB_ENCODINGS = frozenset(codecs.lookup(label).name for label in _WEB_LABELS)
# Labels the standard reads as another encoding than Python does.
_WHATWG_ALIASES = {
    "ascii": "cp1252",
    "us-ascii": "cp1252",
    "latin1": "cp1252",
    "latin-1": "cp1252",
    "iso-8859-1": "cp1252",
    "iso8859-1": "cp1252",
    "x-user-defined": "cp1252",
    "gb2312": "gbk",
    "x-cp1251": "cp1251",
}
_META_CHARSET = re.compile(rb"""<meta\b[^>]{0,512}?charset\s*=\s*["']?\s*([A-Za-z0-9._:-]{1,40})""", re.IGNORECASE)
_XML_ENCODING = re.compile(rb"""^\s*<\?xml\b[^>]{0,200}?encoding\s*=\s*["']([A-Za-z0-9._:-]{1,40})["']""", re.IGNORECASE)
# lxml refuses a string that declares its encoding, and its fallback hands the
# parser bytes again; the declaration says nothing once the text is decoded.
_XML_DECLARATION = re.compile(r"^\s*<\?xml\b[^>]{0,200}\?>")
# NUL and the other controls but tab and the line ends: libxml2 stops at a NUL.
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_START_TAG = re.compile(r"<[A-Za-z]")


def web_encoding(label: str | None) -> str | None:
    """Python's name of an encoding of the web a header or a page names, or `None` for anything else."""

    if not label:
        return None
    key = label.strip().strip("'\"").lower()
    key = _WHATWG_ALIASES.get(key, key)
    try:
        name = codecs.lookup(key).name
    except LookupError:
        return None
    return name if name in WEB_ENCODINGS else None


def _declared(head: bytes) -> str | None:
    found = _META_CHARSET.search(head) or _XML_ENCODING.search(head)
    return found.group(1).decode("ascii") if found else None


def decode_page(body: bytes, charset: str | None = None) -> tuple[str, str]:
    """The page as text, and the encoding it was read in: a BOM, the header, the page's own word, UTF-8, windows-1251."""

    for bom, encoding in _BOMS:
        if body.startswith(bom):
            return body[len(bom) :].decode(encoding, errors="replace"), encoding
    for label in (charset, _declared(body[:_PRESCAN_BYTES])):
        encoding = web_encoding(label)
        if encoding is not None:
            return body.decode(encoding, errors="replace"), encoding
    try:
        return body.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return body.decode("cp1251", errors="replace"), "cp1251"


def _document(text: str) -> str | None:
    """The decoded page as the parsers may get it, or `None` for what is no page."""

    text = _XML_DECLARATION.sub("", _CONTROL.sub("", text), count=1).lstrip()
    if "<" not in text:
        return None
    if text.startswith("http") and " " not in text:
        # htmldate's `load_html` downloads such a string.
        return None
    return text


def _within_tree(text: str, limit: int = MAX_TREE_SIZE) -> bool:
    """Whether the page opens at most `limit` elements -- counted on the text, before anything is parsed."""

    count = 0
    for _ in _START_TAG.finditer(text):
        count += 1
        if count > limit:
            return False
    return True


# --- dates -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PageDate:
    """When a material was published: a moment in UTC, or a day when its zone was not said; and where it was read."""

    at: datetime
    precise: bool
    source: str

    def iso(self) -> str:
        """`2026-10-12T05:30:00` for a moment, `2026-10-12` for a day: the column `published_at`."""

        return self.at.isoformat() if self.precise else self.at.date().isoformat()


_URL_DATE = re.compile(r"(?<!\d)(20\d\d)([/-])(0[1-9]|1[0-2])\2(0[1-9]|[12]\d|3[01])(?!\d)")
_HAS_TIME = re.compile(r"\d[T\s]\d{1,2}:\d\d")


def parse_date(value: object, source: str, *, now: datetime) -> PageDate | None:
    """A date as a page, a feed or an address writes it -- ISO 8601 or RFC 822 -- or `None`.

    With a zone it is a moment, converted to UTC; without one it is the day
    it names (`04` §3.2). A date in the future past a day, or before 1995, is
    no date.
    """

    if not isinstance(value, str):
        return None
    text = value.strip()[:64]
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        try:
            parsed = parsedate_to_datetime(text)
        except (TypeError, ValueError, IndexError):
            return None
    if parsed.tzinfo is not None and _HAS_TIME.search(text):
        at, precise = parsed.astimezone(UTC).replace(tzinfo=None), True
    else:
        at, precise = datetime(parsed.year, parsed.month, parsed.day), False
    if at.year < _EARLIEST_YEAR or at > now + _FUTURE_SLACK:
        return None
    return PageDate(at, precise, source)


def url_date(url: str, *, now: datetime) -> PageDate | None:
    """The day an address names in its path -- `/2026/10/12/`, `/2026-10-12-...` -- or `None`."""

    try:
        path = urlsplit(url).path
    except ValueError:
        return None
    found = _URL_DATE.search(path)
    if found is None:
        return None
    try:
        at = datetime(int(found.group(1)), int(found.group(3)), int(found.group(4)))
    except ValueError:
        return None
    if at > now + _FUTURE_SLACK:
        return None
    return PageDate(at, False, DATE_URL)


def _apart(first: PageDate, second: PageDate) -> bool:
    if first.precise and second.precise:
        return abs(first.at - second.at) > DATE_CONFLICT
    return abs((first.at.date() - second.at.date()).days) > 1


def choose_date(
    *,
    markup: PageDate | None = None,
    meta: PageDate | None = None,
    address: PageDate | None = None,
    htmldate: Callable[[], PageDate | None] | None = None,
    feed: PageDate | None = None,
) -> tuple[PageDate | None, tuple[str, ...]]:
    """The chain of `04` §3.2: the first link with a date -- the earlier one, flagged, when the page and the feed disagree.

    htmldate is asked only when the page's markup, `<meta>` and address said
    nothing: it is the slowest link and the least sure.
    """

    chosen = markup or meta or address or (htmldate() if htmldate is not None else None) or feed
    if chosen is not None and feed is not None and chosen is not feed and _apart(chosen, feed):
        return min(chosen, feed, key=lambda date: date.at), (FLAG_DATE_CONFLICT,)
    return chosen, ()


# --- the page's own metadata -----------------------------------------------------------------

# `<meta>` names and properties that carry the publication, in their order of trust.
_META_DATES = (
    "article:published_time",
    "og:article:published_time",
    "article.published",
    "published_time",
    "datepublished",
    "pubdate",
    "publishdate",
    "publish-date",
    "publish_date",
    "parsely-pub-date",
    "sailthru.date",
    "dc.date.issued",
    "dcterms.issued",
    "dcterms.created",
    "dc.date",
    "date",
)
_ARTICLE_TYPES = frozenset(
    {
        "newsarticle", "article", "blogposting", "reportagenewsarticle", "analysisnewsarticle",
        "opinionnewsarticle", "backgroundnewsarticle", "reviewnewsarticle", "liveblogposting", "report",
    }
)


@dataclass
class _Metadata:
    titles: list[str] = field(default_factory=list)
    site_name: str | None = None
    canonical: str | None = None
    markup: PageDate | None = None
    meta: PageDate | None = None
    article_body: str | None = None


def _clip(value: object, limit: int = _TITLE_CHARS) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(_CONTROL.sub("", value).split())[:limit]
    return text or None


def _add_title(found: _Metadata, value: object) -> None:
    title = _clip(value)
    if title and title not in found.titles:
        found.titles.append(title)


def _types(node: Mapping[str, Any]) -> set[str]:
    kind = node.get("@type")
    kinds = kind if isinstance(kind, list) else [kind]
    return {item.lower() for item in kinds if isinstance(item, str)}


def _json_nodes(document: Any) -> Iterator[Mapping[str, Any]]:
    """The objects of a JSON-LD document, `@graph` included, in order; at most `_JSON_NODES` walked."""

    pending = [document]
    seen = 0
    while pending and seen < _JSON_NODES:
        node = pending.pop()
        seen += 1
        if isinstance(node, Mapping):
            yield node
            pending.extend(reversed([value for value in node.values() if isinstance(value, (Mapping, list))]))
        elif isinstance(node, list):
            pending.extend(reversed([item for item in node if isinstance(item, (Mapping, list))]))


def _read_json_ld(found: _Metadata, scripts: Iterable[str], *, now: datetime) -> None:
    """JSON-LD: an article's `datePublished` before any other node's, its headline, its body, its publisher."""

    other_date: PageDate | None = None
    for script in scripts:
        if len(script) > _JSON_CHARS:
            continue
        try:
            document = json.loads(script)
        except (ValueError, RecursionError):
            continue
        for node in _json_nodes(document):
            published = parse_date(node.get("datePublished"), DATE_MARKUP, now=now)
            if not _types(node) & _ARTICLE_TYPES:
                other_date = other_date or published
                continue
            found.markup = found.markup or published
            _add_title(found, node.get("headline"))
            body = node.get("articleBody")
            if found.article_body is None and isinstance(body, str) and body.strip():
                found.article_body = body
            publisher = node.get("publisher")
            if found.site_name is None and isinstance(publisher, Mapping):
                found.site_name = _clip(publisher.get("name"))
    found.markup = found.markup or other_date


def _metadata(tree: Any, base_url: str, *, now: datetime) -> _Metadata:
    """What the page says of itself: its titles, its publisher, its canonical address, its dates."""

    found = _Metadata()
    metas: dict[str, str] = {}
    microdata: str | None = None
    for meta in tree.iter("meta"):
        content = meta.get("content")
        if content is None:
            continue
        if (meta.get("itemprop") or "").strip() == "datePublished":
            microdata = microdata or content
            continue
        key = (meta.get("property") or meta.get("name") or "").strip().lower()
        if key:
            metas.setdefault(key, content)
    _add_title(found, metas.get("og:title"))
    for tag in ("title", "h1"):
        for element in tree.iter(tag):
            _add_title(found, element.text_content())
            break
    found.site_name = _clip(metas.get("og:site_name"))
    _read_json_ld(
        found,
        (
            script.text or ""
            for script in tree.iter("script")
            if (script.get("type") or "").strip().lower() == "application/ld+json"
        ),
        now=now,
    )
    if found.markup is None:
        found.markup = parse_date(microdata, DATE_MARKUP, now=now)
    if found.markup is None:
        for element in tree.iter():
            if not isinstance(element.tag, str):
                continue
            if element.get("itemprop") == "datePublished" or (element.tag == "time" and element.get("pubdate") is not None):
                found.markup = parse_date(element.get("datetime") or element.text_content(), DATE_MARKUP, now=now)
                if found.markup is not None:
                    break
    for key in _META_DATES:
        if key in metas:
            found.meta = parse_date(metas[key], DATE_META, now=now)
            if found.meta is not None:
                break
    for link in tree.iter("link"):
        if "canonical" in (link.get("rel") or "").lower().split():
            href = (link.get("href") or "").strip()
            address = urljoin(base_url, href) if href else ""
            if address.lower().startswith(("http://", "https://")) and len(address) <= MAX_URL_CHARS:
                found.canonical = address
            break
    return found


def _parse_tree(text: str) -> Any:
    """The page as lxml reads it, for its metadata; `None` when it does not parse."""

    from lxml import etree
    from lxml import html as lxml_html

    # A parser of this call: lxml serialises the parses of one parser object,
    # and the four threads would wait for each other.
    parser = lxml_html.HTMLParser(remove_comments=True, remove_pis=True, no_network=True, collect_ids=False)
    try:
        return lxml_html.document_fromstring(text, parser=parser)
    except (etree.ParserError, ValueError):
        return None


# --- text, lead, language --------------------------------------------------------------------

_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")
_CYRILLIC = re.compile("[А-Яа-яЁё]")
_LATIN = re.compile("[A-Za-z]")


def clean_text(raw: str) -> str:
    """Lines of single spaces, no empty ones, at most `TEXT_MAX_CHARS` characters."""

    lines = (" ".join(line.split()) for line in _CONTROL.sub("", raw).splitlines())
    return "\n".join(line for line in lines if line)[:TEXT_MAX_CHARS]


def _sentences(text: str) -> Iterator[str]:
    for paragraph in text.split("\n"):
        for sentence in _SENTENCE_END.split(paragraph):
            sentence = sentence.strip()
            if sentence:
                yield sentence


def _cut(sentence: str, room: int) -> str:
    """The sentence cut at a word, with an ellipsis, in `room` characters; empty when nothing fits."""

    if room < 2:
        return ""
    piece = sentence[: room - 1]
    space = piece.rfind(" ")
    if space > room // 2:
        piece = piece[:space]
    return piece.rstrip(" ,;:-–—") + "…"


def lead(text: str, *, at_most: int, at_least: int | None = None) -> str:
    """Whole sentences from the start of the text, never more than `at_most` characters.

    With `at_least`, it stops as soon as it has that many; without, it takes
    as many as fit. A sentence that does not fit while the lead is still
    short -- under `at_least`, or under half of `at_most` -- is cut at a word,
    with an ellipsis.
    """

    floor = at_least if at_least is not None else at_most // 2
    taken: list[str] = []
    size = 0
    for sentence in _sentences(text):
        gap = 1 if taken else 0
        if size + gap + len(sentence) > at_most:
            if size < floor:
                piece = _cut(sentence, at_most - size - gap)
                if piece:
                    taken.append(piece)
            break
        taken.append(sentence)
        size += gap + len(sentence)
        if at_least is not None and size >= at_least:
            break
    return " ".join(taken)


def _past_heading(text: str, titles: Iterable[str | None]) -> str:
    """The text without its first line when that line is the title: the extractor keeps the heading, a lead does not."""

    first, _, rest = text.partition("\n")
    folded = first.strip().casefold()
    if rest and any(title and title.strip().casefold() == folded for title in titles):
        return rest
    return text


def pool_lead(text: str | None, *titles: str | None) -> str | None:
    """The lead a candidate keeps 14 days: at most 600 characters (R-D29), the title not repeated."""

    if not text:
        return None
    return lead(_past_heading(text, titles), at_most=POOL_LEAD_CHARS) or None


def author_lead(text: str, *titles: str | None) -> str:
    """The lead the author and the fact check get while the full text is kept: 600 to 1 200 characters (R-D29)."""

    return lead(_past_heading(text, titles), at_least=AUTHOR_LEAD_MIN, at_most=AUTHOR_LEAD_MAX)


def text_language(text: str | None) -> str | None:
    """`ru` when Cyrillic letters are no fewer than Latin ones in the first 2 000 characters, `en` for Latin, else `None`."""

    sample = (text or "")[:2000]
    cyrillic, latin = len(_CYRILLIC.findall(sample)), len(_LATIN.findall(sample))
    if not cyrillic and not latin:
        return None
    return "ru" if cyrillic >= latin else "en"


# --- one page --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PageJob:
    """A fetched page to extract, with what was known of it before the fetch.

    `title` and `snippet` -- of the search result or the feed entry: what a
    candidate keeps when the page gives nothing; `feed_date` -- the entry's
    date, the last link of the chain; `scope` -- whose fetch it was, for the
    journal row of the page load that gate Q8 is written into.
    """

    result: FetchResult
    scope: FetchScope
    title: str | None = None
    snippet: str | None = None
    feed_date: PageDate | None = None


@dataclass(frozen=True, slots=True)
class Extraction:
    """What a page gave: its status and why, title, lead, text, language and date, and gate Q8.

    `text` is the full text in memory, for the steps of the same run;
    `text_ref` is where it is kept, once kept. `canonical` -- the page's
    `rel=canonical`, for gluing stories (step 3.2), never the address a post
    links to. `material` -- gate Q8's decision; `level` -- level M's, when the
    page got that far, and `checked` what level M found (step DS-3.4): its
    flags are among `flags` already.
    """

    url: str
    status: str
    reason: str | None = None
    title: str | None = None
    lead: str | None = None
    text: str | None = None
    language: str | None = None
    published: PageDate | None = None
    canonical: str | None = None
    site_name: str | None = None
    flags: tuple[str, ...] = ()
    material: GateDecision | None = None
    level: GateDecision | None = None
    checked: MaterialCheck | None = None
    text_ref: TextRef | None = None

    def decisions(self) -> tuple[GateDecision, ...]:
        """Gate Q8's and level M's decisions, as far as the page got: what its journal row keeps."""
        return tuple(decision for decision in (self.material, self.level) if decision is not None)

    @property
    def published_at(self) -> str | None:
        return self.published.iso() if self.published is not None else None

    @property
    def date_source(self) -> str | None:
        return self.published.source if self.published is not None else None


@cache
def _trafilatura_config() -> ConfigParser:
    """trafilatura's settings with our bounds: the tree it extracts, the input it would take, no timer of its own."""

    from trafilatura.settings import use_config

    config = use_config()
    config.set("DEFAULT", "MAX_TREE_SIZE", str(MAX_TREE_SIZE))
    config.set("DEFAULT", "MAX_FILE_SIZE", str(PAGE_BYTES))
    config.set("DEFAULT", "EXTRACTION_TIMEOUT", "0")
    return config


def _main_text(document: str) -> str:
    """trafilatura's main text of the page: the string, no address (it would log it), no readers' comments."""

    import trafilatura

    extracted = trafilatura.extract(
        document,
        url=None,
        include_comments=False,
        include_tables=True,
        include_images=False,
        include_links=False,
        with_metadata=False,
        deduplicate=False,
        output_format="txt",
        config=_trafilatura_config(),
    )
    return clean_text(extracted or "")


def _htmldate(document: str, *, now: datetime) -> PageDate | None:
    """htmldate's date of the page, in its fast mode: the string, no address. A failure of it is no date."""

    import htmldate

    try:
        found = htmldate.find_date(
            document,
            extensive_search=False,
            original_date=True,
            outputformat="%Y-%m-%d",
            url=None,
            min_date=f"{_EARLIEST_YEAR}-01-01",
            max_date=(now + _FUTURE_SLACK).date().isoformat(),
        )
    except Exception as error:
        # The least sure link of the chain: the text the page gave stays.
        logger.warning("discovery extract: htmldate failed on a page (%s)", type(error).__name__)
        return None
    return parse_date(found, DATE_HTMLDATE, now=now)


def _bare(job: PageJob, status: str, reason: str | None, **values: Any) -> Extraction:
    """An extraction with no text: the title and the snippet the candidate came with."""

    values.setdefault("title", _clip(job.title))
    values.setdefault("lead", pool_lead(clean_text(job.snippet)) if job.snippet else None)
    return Extraction(url=job.result.url, status=status, reason=reason, **values)


def _dropped(job: PageJob, material: GateDecision, level: GateDecision | None = None) -> Extraction:
    reason = REASON_M if level is not None and level.blocks else REASON_Q8
    return Extraction(url=job.result.url, status=STATUS_DROPPED, reason=reason, material=material, level=level)


def without_text(job: PageJob, status: str, reason: str | None, gate: MaterialGate, *, now: datetime) -> Extraction:
    """A page that gives no text: gate Q8 and level M on the title and snippet it came with, the date of its address or feed."""

    material = gate.q8(titles=(job.title,))
    if material.blocks:
        return _dropped(job, material)
    result = job.result
    lead = pool_lead(clean_text(job.snippet)) if job.snippet else None
    checked = gate.level_m(titles=(job.title,), lead=lead, urls=(result.final_url or result.url,))
    if checked.forbidden is not None:
        return _dropped(job, material, checked.decision())
    published, flags = choose_date(address=url_date(result.final_url or result.url, now=now), feed=job.feed_date)
    return _bare(
        job, status, reason, published=published, flags=(*flags, *checked.flags), material=material,
        level=checked.decision(), checked=checked,
    )


def extract_page(job: PageJob, gate: MaterialGate, now: datetime) -> Extraction:
    """One page, on a thread of the pool: decode, check, extract, date, lead, gate Q8. Writes nothing.

    The page is not read when its publisher refused it or the answer is not
    a success; its title and snippet stay the candidate's.
    """

    result = job.result
    if not result.text_allowed:
        return without_text(job, STATUS_TITLE_ONLY, ",".join(sorted(result.restrictions)), gate, now=now)
    if not result.ok:
        return without_text(job, STATUS_NO_TEXT, REASON_NOT_OK, gate, now=now)
    document = _document(decode_page(result.body, result.charset)[0])
    if document is None:
        return without_text(job, STATUS_NO_TEXT, REASON_NOT_HTML, gate, now=now)
    if not _within_tree(document):
        return without_text(job, STATUS_NO_TEXT, REASON_TREE, gate, now=now)
    page_url = result.final_url or result.url
    tree = _parse_tree(document)
    found = _metadata(tree, page_url, now=now) if tree is not None else _Metadata()
    del tree
    material = gate.q8(titles=(*found.titles, job.title), publisher=found.site_name)
    if material.blocks:
        return _dropped(job, material)
    text = _main_text(document)
    if len(text) < MIN_TEXT_CHARS and found.article_body:
        body = clean_text(found.article_body)
        if len(body) > len(text):
            text = body
    # Level M (step DS-3.4): the dictionaries on the titles and the lead the
    # candidate will keep, the names on the full text as well.
    has_text = len(text) >= MIN_TEXT_CHARS
    lead = pool_lead(text, *found.titles) if has_text else (pool_lead(clean_text(job.snippet)) if job.snippet else None)
    checked = gate.level_m(titles=(*found.titles, job.title), lead=lead, text=text if has_text else None, urls=(page_url,))
    if checked.forbidden is not None:
        return _dropped(job, material, checked.decision())
    published, flags = choose_date(
        markup=found.markup,
        meta=found.meta,
        address=url_date(page_url, now=now),
        htmldate=lambda: _htmldate(document, now=now),
        feed=job.feed_date,
    )
    values: dict[str, Any] = {
        "title": found.titles[0] if found.titles else _clip(job.title),
        "language": text_language(text),
        "published": published,
        "flags": (*flags, *checked.flags),
        "canonical": found.canonical,
        "site_name": found.site_name,
        "material": material,
        "level": checked.decision(),
        "checked": checked,
    }
    if not has_text:
        return _bare(job, STATUS_NO_TEXT, REASON_SHORT, **values)
    return Extraction(url=result.url, status=STATUS_TEXT, lead=lead, text=text, **values)


# --- the threads -----------------------------------------------------------------------------


class ExtractionThreads:
    """The process's threads of extraction: at most `workers`, the abandoned ones among them (R-D38).

    A page is queued only to a thread that is free -- `idle()` counts the
    pages not finished, the abandoned ones among them -- so it starts when it
    is queued and its deadline is counted from then. A thread past its
    deadline cannot be stopped: it is marked abandoned, counted, and gives its
    place back when it finishes on its own.

    A page counts by its future's state, not by a callback: a future says it
    is done -- and `wait` returns -- before its callbacks run, and a count a
    callback lowers would still hold the place of a finished page.
    """

    def __init__(self, workers: int = MAX_WORKERS, *, name: str = "discovery-extract") -> None:
        if not 1 <= workers <= MAX_WORKERS:
            raise ValueError(f"the threads of extraction are 1..{MAX_WORKERS}, got {workers}")
        self.workers = workers
        self.name = name
        self._executor: Any = None
        self._lock = threading.Lock()
        self._live: set[Future[Any]] = set()
        self._queueing = 0
        self._abandoned: set[Future[Any]] = set()
        self.abandoned_total = 0

    def _taken(self) -> int:
        """Places taken: the pages not finished and those being queued. Under the lock."""

        self._live = {future for future in self._live if not future.done()}
        self._abandoned &= self._live
        return len(self._live) + self._queueing

    def idle(self) -> int:
        with self._lock:
            return self.workers - self._taken()

    def start(self, fn: Callable[..., Extraction], *args: Any) -> Future[Extraction] | None:
        """Queue a page to a free thread, through the pool's guard (`paid.submit_free`); `None` when none is free.

        Two runs may share the threads -- the job's and a request's -- so a
        thread `idle()` promised may be taken by the time the page is queued.
        """

        with self._lock:
            if self._taken() >= self.workers:
                return None
            if self._executor is None:
                self._executor = paid.free_pool(self.workers, name=self.name)
            self._queueing += 1
            executor = self._executor
        try:
            future = paid.submit_free(executor, fn, *args)
        except BaseException:
            with self._lock:
                self._queueing -= 1
            raise
        with self._lock:
            self._queueing -= 1
            self._live.add(future)
        return future

    def abandon(self, future: Future[Any], deadline: float) -> bool:
        """Leave a page past its deadline to finish on its own thread; `False` when it has finished meanwhile."""

        with self._lock:
            if future.done():
                return False
            self._abandoned.add(future)
            self.abandoned_total += 1
            self._taken()
            total, running = self.abandoned_total, len(self._abandoned)
        logger.warning(
            "discovery extract: abandoned a thread past its deadline of %.1f s (%s abandoned since start, %s still running)",
            deadline,
            total,
            running,
        )
        return True

    def stats(self) -> dict[str, int]:
        """The numbers of the threads, for the operator's check (step 3.9): counts only."""

        with self._lock:
            busy = self._taken()
            return {
                "workers": self.workers,
                "busy": busy,
                "abandoned_running": len(self._abandoned),
                "abandoned_total": self.abandoned_total,
            }


# The threads of the process: one set, so the four are four across every run.
THREADS = ExtractionThreads()

Engine = Callable[[PageJob, MaterialGate, datetime], Extraction]


def _held_locks(locks: Sequence[object]) -> list[str]:
    held = []
    if getattr(lock_state, "db_holds", 0) > 0 or getattr(lock_state, "db_depth", 0) > 0:
        held.append("db.lock")
    if getattr(lock_state, "gen_depth", 0) > 0:
        held.append("generation_lock")
    if getattr(lock_state, "store_holds", 0) > 0:
        held.append("the search file's lock")
    for lock in locks:
        is_owned = getattr(lock, "_is_owned", None)
        if callable(is_owned) and is_owned():
            held.append(type(lock).__name__)
    return sorted(set(held))


class Extractor:
    """Extracts fetched pages on the process's threads and keeps what R-D7 and gate Q8 allow of them.

    One extractor a pass of the job, like the fetcher: its index of the
    registers -- gate Q8's -- is the snapshot it was made with (`for_service`).
    The engine and the threads are seams for the tests.
    """

    def __init__(
        self,
        *,
        index: PolicyIndex,
        db: Database | None = None,
        store: DiscoveryStore | None = None,
        threads: ExtractionThreads | None = None,
        deadline: float = PAGE_DEADLINE_SECONDS,
        engine: Engine = extract_page,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = utc_now_naive,
        locks: Sequence[object] = (),
    ) -> None:
        if not 0 < deadline <= PAGE_DEADLINE_SECONDS:
            raise ValueError(f"a page's deadline is above 0 and at most {PAGE_DEADLINE_SECONDS} s, got {deadline}")
        self.gate = MaterialGate(index)
        self.db = db
        self.store = store
        self.threads = threads if threads is not None else THREADS
        self.deadline = deadline
        self.engine = engine
        self.clock = clock
        self.now = now
        self.locks = tuple(locks)

    @classmethod
    def for_service(cls, service: AINewsService, **overrides: Any) -> Extractor:
        """An extractor over the service's registers, journal and search file, with its index read now."""

        options: dict[str, Any] = {
            "index": load_index(service.db),
            "db": service.db,
            "store": service.discovery_store,
            "locks": (service.db.lock, service.generation_lock),
        }
        options.update(overrides)
        return cls(**options)

    def extract(self, jobs: Sequence[PageJob], *, until: float | None = None) -> list[Extraction]:
        """Every page, in the order given: extracted, kept and journaled -- or deferred, abandoned, dropped.

        `until` -- the moment of `clock` after which no page is started (the
        turn's budget); a page started runs to its own deadline.
        """

        held = _held_locks(self.locks)
        if held:
            raise RuntimeError(
                f"extract: refused under {' and '.join(held)}; the work of app/discovery goes outside every lock"
            )
        results: list[Extraction | None] = [None] * len(jobs)
        pending = list(reversed(range(len(jobs))))
        running: dict[Future[Extraction], tuple[int, float]] = {}
        moment = self.now()
        while pending or running:
            while pending and self.threads.idle() > 0 and (until is None or self.clock() < until):
                future = self.threads.start(self.engine, jobs[pending[-1]], self.gate, moment)
                if future is None:
                    break
                running[future] = (pending.pop(), self.clock())
            if not running:
                break
            soonest = min(started for _, started in running.values()) + self.deadline
            done, _ = wait(tuple(running), timeout=max(0.0, soonest - self.clock()), return_when=FIRST_COMPLETED)
            for future in done:
                position, _ = running.pop(future)
                results[position] = self._settle(jobs[position], self._outcome(jobs[position], future, moment))
            now = self.clock()
            for future, (position, started) in list(running.items()):
                if now - started < self.deadline:
                    continue
                del running[future]
                if self.threads.abandon(future, self.deadline):
                    outcome = without_text(jobs[position], STATUS_NO_TEXT, REASON_TIMEOUT, self.gate, now=moment)
                else:
                    outcome = self._outcome(jobs[position], future, moment)
                results[position] = self._settle(jobs[position], outcome)
        for position in pending:
            reason = REASON_OUT_OF_TIME if until is not None and self.clock() >= until else REASON_BUSY
            results[position] = _bare(jobs[position], STATUS_DEFERRED, reason)
        return [result for result in results if result is not None]

    def _outcome(self, job: PageJob, future: Future[Extraction], moment: datetime) -> Extraction:
        error = future.exception()
        if error is None:
            return future.result()
        # A defect of a parser on one page: that page has no text, the rest go on.
        logger.warning("discovery extract: a page failed to extract (%s)", type(error).__name__)
        return without_text(job, STATUS_NO_TEXT, REASON_FAILED, self.gate, now=moment)

    def _settle(self, job: PageJob, extraction: Extraction) -> Extraction:
        """What R-D7 and gate Q8 keep of a page, written on the calling thread: the search file, then the journal."""

        digest = url_digest(job.result.url)
        if extraction.status == STATUS_DROPPED:
            if self.store is not None:
                self.store.drop_material(digest)
        elif extraction.status == STATUS_TITLE_ONLY:
            if self.store is not None:
                self.store.drop_texts(digest)
        elif extraction.status == STATUS_TEXT and self.store is not None and extraction.text:
            extraction = replace(extraction, text_ref=self.store.put_text(digest, extraction.text, fetched_at=self.now()))
        if extraction.status != STATUS_DROPPED and self.store is not None:
            # The text is kept under the address asked; where the fetch ended and
            # the page's canonical go beside it in the log, so a publisher's
            # refusal finds a page reached by a redirect (G-S2, finding I-2).
            landed = job.result.final_url if job.result.final_url and job.result.final_url != job.result.url else None
            self.store.note_page(digest, job.scope.run_id, final_url=landed, canonical=extraction.canonical)
        decisions = extraction.decisions()
        if decisions and self.db is not None:
            journal_material(self.db, account_id=job.scope.account_id, run_id=job.scope.run_id, url_sha256=digest, decisions=decisions)
        return extraction


def journal_material(
    db: Database, *, account_id: str, run_id: str | None, url_sha256: str, decisions: Sequence[GateDecision]
) -> bool:
    """Gate Q8 and level M into the row of a page load the fetcher wrote: each decision, the category of a drop.

    Codes only -- the gate, its outcome, its reason and its codes (`07` §5.4:
    «решение уровня M»); the category of the first blocking decision goes to
    `material`. Level M's later word -- the model's «З» on a graded page
    (`app/discovery/scoring.py`) -- comes here too. Whether a row was found:
    an address the run never loaded has none.
    """

    category = next((decision.refs[0] for decision in decisions if decision.blocks and decision.refs), None)
    with db.lock:
        try:
            row = db.conn.execute(
                "SELECT id, gates_json FROM discovery_queries WHERE kind = 'page' AND url_sha256 = ? "
                "AND account_id = ? AND run_id IS ? ORDER BY id DESC LIMIT 1",
                (url_sha256, account_id, run_id),
            ).fetchone()
            if row is None:
                return False
            try:
                gates = json.loads(row["gates_json"] or "{}")
            except ValueError:
                gates = {}
            gates = gates if isinstance(gates, dict) else {}
            for decision in decisions:
                gates[decision.gate] = journal_entry(decision)
            db.conn.execute(
                "UPDATE discovery_queries SET gates_json = ?, material = COALESCE(?, material) WHERE id = ?",
                (json.dumps(gates, ensure_ascii=False, sort_keys=True), category, row["id"]),
            )
            db.conn.commit()
        except Exception:
            db.conn.rollback()
            raise
    return True
