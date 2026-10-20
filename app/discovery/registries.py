"""The registers the topic policy reads, fetched from their official sources (step DS-1.3b).

A free module (`app.discovery.paid.FREE_MODULES`): no paid client, no database,
no lock. It knows where each register lives and how to read it, and hands back
a `RegisterSnapshot`. What a snapshot does to the policy's tables is
`app.discovery.policy.registers`; when a register is due, and what happens when
it cannot be read, is the job's (`app.discovery.job`).

**Where.** The addresses are fixed here, in the client: a page that moves
changes no policy, so they are not in the catalogue
(`app/discovery/policy/content/sources.py` names the registers and what they
feed; `docs/discovery/07-topic-policy.md` §7.1 and appendix В, where they come
from). Two sources publish their list as a file whose name only their page
carries -- the federal list of extremist materials and the Bank of Russia's
warning list. For those the client reads the page and follows a link to a file
of the expected kind on the same host over https, one step and no further: an
address found anywhere else is never opened.

**How.** Every request goes through `app.http_client.direct`: no proxy, a
verified certificate (`TLS_CA_BUNDLE` carries the root of НУЦ Минцифры), no
retry without verification, a body limit and a timeout per source. XLSX and
DOCX are ZIP archives of XML: an archive is opened with a ceiling on its
members, on each part's inflated size and on its compression ratio, and its
XML is parsed by `defusedxml`, which refuses a DTD and any entity -- a billion
laughs in a shared-strings part is a refusal, never a parse.

**What is kept** (`07` §7.2): a name and its quoted forms, the kind of an entry,
the dates of its inclusion and exclusion, its domains and URL prefixes. Never a
TIN, a SNILS, a date of birth or bank details: the register of foreign agents
carries them in columns of their own, and the client reads the columns it names
and no other; a name is also stripped of anything shaped like one of them.

**Platforms.** A domain column often holds a page on a platform -- `t.me/...`,
`youtube.com/@...`, `vk.com/...`, `habr.com/...`. That is a URL prefix, never
the platform's whole domain (`07` §7.2), and a bare platform host is skipped.

**Formats** are read from `07` §7.1 and appendix В, not from the files: no real
register file is in git. Where a format is known only roughly, the parser is
defensive -- a column found by the words of its header, a field by its title, a
link by its kind -- and refuses rather than guesses. The first synchronisation
on the VM checks the numbers (gate G-S1): on 24.09.2026 the list of extremist
organisations had 155 positions; on 02.10.2026 the register of foreign agents
had 1 274 rows and the list of undesirable organisations 419, excluded ones
included.
"""

from __future__ import annotations

import csv
import hashlib
import http.client
import io
import json
import re
import ssl
import zipfile
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from html.parser import HTMLParser
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from xml.etree.ElementTree import Element, ParseError

from defusedxml import DefusedXmlException
from defusedxml import ElementTree as SafeElementTree

from app.discovery.policy.catalogue import CATALOGUE
from app.discovery.policy.index import (
    DOMAIN,
    ENTITY_ORGANISATION,
    ENTITY_PERSON,
    ENTITY_RESOURCE,
    ENTITY_TITLE,
    URL_PREFIX,
    address_key,
)
from app.http_client import InsecureAddress, ResponseTooLarge, direct

MIB = 2**20

READER_NUMBERED_HTML = "numbered_html"
READER_MATERIALS = "materials_export"
READER_REGISTRY_API = "registry_api"
READER_WARNING_LIST = "warning_list"

# Why a register could not be read: the code goes to `policy_sync_runs.error`
# and to the log; the text of the exception stays in the log alone.
CODE_DISABLED = "disabled"
CODE_INSECURE_ADDRESS = "insecure_address"
CODE_TLS = "tls_failed"
CODE_HTTP = "http_error"
CODE_FETCH = "fetch_failed"
CODE_TOO_LARGE = "too_large"
CODE_ARCHIVE = "bad_archive"
CODE_XML = "xml_refused"
CODE_PARSE = "parse_failed"
CODE_FORMAT = "format_unknown"
CODE_NO_LINK = "no_export_link"

# ZIP ceilings for XLSX and DOCX. A workbook or a document of a register is a
# dozen or two parts of a few MiB; ten times that is a mistake or a bomb.
ZIP_MAX_MEMBERS = 256
ZIP_MAX_PART_BYTES = 64 * MIB
ZIP_MAX_TOTAL_BYTES = 256 * MIB
# XML packs about ten to one; a part that claims a hundred is a bomb.
ZIP_MAX_RATIO = 100

# More rows than any register has had, by an order of magnitude.
MAX_ROWS = 200_000
API_PAGE_SIZE = 500
API_MAX_PAGES = 100

# A name or a title longer than this is a paragraph that was not cut where it
# should have been, not a name.
MAX_NAME_CHARS = 300
# A quoted title shorter than this is a word ("«Обращение»"), and as a ban it
# would stop every query that says it (gate Q3(b)).
MIN_TITLE_WORDS = 2
MIN_TITLE_LETTERS = 10


class RegistryError(Exception):
    """A register that could not be read. `code` says why; the message is for the log only."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True, slots=True)
class Address:
    """A domain (`DOMAIN`) or a URL prefix (`URL_PREFIX`) in the form `index.address_key` compares."""

    kind: str
    address: str


@dataclass(frozen=True, slots=True)
class RegisterEntry:
    """One position of a register, reduced to what the policy keeps.

    `names` -- the name as the register writes it first, then its other forms;
    for the federal list of materials, the quoted titles of the material.
    `in_force` is false for a position the register shows as excluded: it is
    read and counted, and never applied.
    """

    entry_ref: str
    entity_kind: str = ENTITY_ORGANISATION
    names: tuple[str, ...] = ()
    addresses: tuple[Address, ...] = ()
    mark_kind: str | None = None
    included_on: str | None = None
    excluded_on: str | None = None
    in_force: bool = True


@dataclass(frozen=True, slots=True)
class RegisterSnapshot:
    """A register as read at one moment: every position, and what was left out and why."""

    register: str
    source_url: str
    entries: tuple[RegisterEntry, ...]
    entries_read: int
    content_sha256: str
    source_updated_at: str | None = None
    notes: tuple[tuple[str, int], ...] = ()

    @property
    def in_force(self) -> tuple[RegisterEntry, ...]:
        return tuple(entry for entry in self.entries if entry.in_force)


@dataclass(frozen=True, slots=True)
class RegistrySource:
    """Where a register is read and how."""

    register: str
    url: str
    reader: str
    enabled: bool = True
    timeout: float = 30.0
    page_max_bytes: int = 8 * MIB
    file_max_bytes: int = 32 * MIB
    link_kinds: tuple[str, ...] = ()
    # The registry API of reestrs.minjust.gov.ru: the columns appendix В
    # names, before any title is consulted.
    name_field: str | None = None
    domain_field: str | None = None
    mark_kind: str | None = None


SOURCES: tuple[RegistrySource, ...] = (
    RegistrySource(
        register="extremist_orgs",
        url="https://minjust.gov.ru/ru/documents/7822/",
        reader=READER_NUMBERED_HTML,
        mark_kind="extremist",
    ),
    RegistrySource(
        register="extremist_materials",
        url="https://minjust.gov.ru/ru/extremist-materials/",
        reader=READER_MATERIALS,
        # CSV first: no archive, no XML. The DOCX is the same list.
        link_kinds=(".csv", ".docx"),
    ),
    RegistrySource(
        register="undesirable",
        url="https://reestrs.minjust.gov.ru/rest/registry/c2d1692e-a9f6-5a79-13ee-5da5b42980df",
        reader=READER_REGISTRY_API,
        name_field="field_5_s",
        mark_kind="undesirable",
    ),
    RegistrySource(
        register="foreign_agents",
        url="https://reestrs.minjust.gov.ru/rest/registry/39b95df9-9a68-6b6d-e1e3-e6388507067e",
        reader=READER_REGISTRY_API,
        name_field="field_2_s",
        domain_field="field_6_s",
        mark_kind="foreign_agent",
    ),
    RegistrySource(
        register="cbr_warning",
        url="https://www.cbr.ru/inside/warning-list/",
        reader=READER_WARNING_LIST,
        link_kinds=(".xlsx",),
        file_max_bytes=16 * MIB,
    ),
    # The FSB's unified list of terrorist organisations: its page did not open
    # in stage 1 (a TLS error locally, a reset from outside, `07` §6), and
    # whether it becomes a mandatory register is role 12's decision at gate
    # G-S3. Off in code until then; the reader is the one of the extremist
    # organisations, a numbered list.
    RegistrySource(
        register="terrorist_orgs",
        url="https://www.fsb.ru/fsb/npd/terror.htm",
        reader=READER_NUMBERED_HTML,
        enabled=False,
        mark_kind="terrorist",
    ),
)


def source_of(register: str) -> RegistrySource:
    for source in SOURCES:
        if source.register == register:
            return source
    raise KeyError(f"no source for the register {register!r}")


# --- text --------------------------------------------------------------------------------------

# A second belt behind "read only the named columns": what a TIN, an OGRN, a
# SNILS, a passport, a bank account or a date of birth looks like, removed from
# a name before it is kept.
_PERSONAL = (
    re.compile(r"(?i)\b(?:инн|огрн|огрнип|кпп|окпо|снилс|бик|паспорт\w*)\b\s*[:№#]?\s*\d[\d\s-]{3,}\d"),
    re.compile(r"(?i)(?:\bр/с|\bк/с|\bсч[её]т\w*)\s*[:№#]?\s*\d[\d\s]{8,}\d"),
    re.compile(r"\b\d{3}-\d{3}-\d{3}[\s-]\d{2}\b"),
    re.compile(r"(?i)\b(?:дата рождения|д\.\s*р\.)\s*:?\s*\d{1,2}\.\d{1,2}\.\d{2,4}(?:\s*г\.?)?"),
    re.compile(r"(?i)\b\d{1,2}\.\d{1,2}\.\d{2,4}\s*(?:г\.?\s*р\.?|года рождения)"),
    re.compile(r"(?i)\b\d{4}\s*(?:г\.?\s*р\.?|года рождения)"),
    re.compile(r"\b\d{1,2}\.\d{1,2}\.\d{4}\b"),
)
# A run of nine digits or more, spaces and dashes allowed between them: a TIN,
# an account, a phone. Shorter runs -- a year, a range of years -- stay.
_DIGIT_RUN = re.compile(r"\b\d[\d\s-]{7,}\d\b")


def _drop_long_numbers(text: str) -> str:
    return _DIGIT_RUN.sub(lambda match: " " if sum(char.isdigit() for char in match.group(0)) >= 9 else match.group(0), text)
_QUOTED = re.compile(r"«([^«»]{2,300})»|“([^“”]{2,300})”|„([^„“”]{2,300})[“”]|\"([^\"]{2,300})\"")
_SPACES = re.compile(r"\s+")
_LETTER = re.compile(r"[^\W\d_]")


def _plain(text: str) -> str:
    return _SPACES.sub(" ", str(text or "")).strip()


def clean_name(text: str) -> str:
    """A name without identifiers, dates or stray punctuation; empty if nothing is left."""

    value = _plain(text)
    for pattern in _PERSONAL:
        value = pattern.sub(" ", value)
    value = _plain(_drop_long_numbers(value))
    value = _plain(re.sub(r"\(\s*[,;:.]?\s*\)", " ", value))
    value = re.sub(r"\s+([,;:.])", r"\1", value)
    value = re.sub(r"([,;:])(?:\s*[,;:])+", r"\1", value)
    value = value.strip(" ,;:.-–—")
    if not _LETTER.search(value):
        return ""
    return value[:MAX_NAME_CHARS].rstrip()


def quoted(text: str) -> tuple[str, ...]:
    """The quoted segments of a text, innermost first, each cleaned, without repeats."""

    found = []
    for match in _QUOTED.finditer(text or ""):
        segment = clean_name(next(group for group in match.groups() if group is not None))
        if segment:
            found.append(segment)
    return tuple(dict.fromkeys(found))


def _title_ok(title: str) -> bool:
    return len(title.split()) >= MIN_TITLE_WORDS and len(_LETTER.findall(title)) >= MIN_TITLE_LETTERS


def parse_date(value: Any) -> str | None:
    """`DD.MM.YYYY` or an ISO date or moment as an ISO date; anything else is `None`, never kept as text."""

    text = _plain(value)
    if not text:
        return None
    match = re.match(r"^(\d{1,2})\.(\d{1,2})\.(\d{4})", text)
    try:
        if match:
            return date(int(match.group(3)), int(match.group(2)), int(match.group(1))).isoformat()
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return None


def _decode(payload: bytes) -> str:
    try:
        return payload.decode("utf-8-sig")
    except UnicodeDecodeError:
        return payload.decode("cp1251", errors="replace")


# --- addresses ---------------------------------------------------------------------------------

# Hosts on which an address is somebody's page, not the publisher's site: a
# bare host of these is never excluded whole (`07` §7.2). The catalogue's
# excluded platforms are among them -- level S drops those whole anyway, as
# sources -- and so are the services a register names pages on.
PLATFORM_HOSTS = frozenset(CATALOGUE.excluded_platforms) | frozenset(
    {
        "habr.com",
        "medium.com",
        "substack.com",
        "blogspot.com",
        "wordpress.com",
        "tumblr.com",
        "github.com",
        "gitlab.com",
        "telegra.ph",
        "zen.yandex.ru",
        "tiktok.com",
        "twitch.tv",
        "patreon.com",
        "boosty.to",
        "soundcloud.com",
        "vimeo.com",
        "rumble.com",
        "odysee.com",
        "linkedin.com",
        "reddit.com",
        "pinterest.com",
        "threads.net",
        "discord.com",
        "discord.gg",
        "change.org",
        "google.com",
        "docs.google.com",
        "drive.google.com",
        "sites.google.com",
        "yandex.ru",
        "disk.yandex.ru",
        "ya.ru",
        "mail.ru",
        "my.mail.ru",
        "apple.com",
        "podcasts.apple.com",
        "spotify.com",
        "open.spotify.com",
    }
)

# The Cyrillic top-level domains a register names; a city's name is not one --
# "г.Москва" in a court's decision is not an address.
_TLD = r"(?:[a-z]{2,24}|xn--[a-z0-9-]{2,30}|рф|рус|бел|укр|срб)"
_LABEL = r"[a-z0-9а-яё](?:[a-z0-9а-яё-]{0,61}[a-z0-9а-яё])?"
_ADDRESS = re.compile(
    rf"(?i)(?<![@\w.-])((?:https?://)?(?:{_LABEL}\.)+{_TLD}(?::\d{{1,5}})?(?:/[^\s,;«»\"'<>()\[\]{{}}|]*)?)(?![\w-])"
)


def to_address(raw: str) -> Address | None:
    """The address `raw` names, or `None`: a bare platform host, or not an address at all."""

    key = address_key(raw.rstrip(".,;:!?)»\"'"))
    if key is None:
        return None
    host, path = key
    if not path:
        return None if host in PLATFORM_HOSTS else Address(DOMAIN, host)
    return Address(URL_PREFIX, host + path)


def addresses_in(text: str) -> tuple[tuple[Address, ...], int]:
    """The addresses a text names, in order, and how many bare platform hosts were skipped."""

    found: list[Address] = []
    skipped = 0
    for match in _ADDRESS.finditer(text or ""):
        address = to_address(match.group(1))
        if address is None:
            key = address_key(match.group(1))
            if key is not None and not key[1] and key[0] in PLATFORM_HOSTS:
                skipped += 1
            continue
        found.append(address)
    return tuple(dict.fromkeys(found)), skipped


# --- HTML --------------------------------------------------------------------------------------


class _Page(HTMLParser):
    """The text of a page in blocks, its table rows and its links.

    A block is a paragraph, an item, a cell or a heading; an item of an `<ol>`
    carries its number and its list. Scripts and styles are not text.
    """

    _BLOCKS = frozenset(
        {
            "address", "article", "aside", "blockquote", "br", "dd", "div", "dl", "dt", "footer", "h1", "h2",
            "h3", "h4", "h5", "h6", "header", "hr", "li", "main", "nav", "ol", "p", "pre", "section", "table",
            "tbody", "td", "tfoot", "th", "thead", "tr", "ul",
        }
    )
    _SKIP = frozenset({"script", "style", "noscript", "template", "svg"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple[int | None, int | None, str]] = []  # (list, number, text)
        self.rows: list[list[str]] = []
        self.links: list[str] = []
        self._parts: list[str] = []
        self._skip = 0
        self._lists: list[tuple[int, list[int]] | None] = []
        self._lists_seen = 0
        self._item: tuple[int, int] | None = None
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._SKIP:
            self._skip += 1
            return
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)
        if tag in self._BLOCKS:
            self._flush()
        if tag == "ol":
            start = dict(attrs).get("start") or ""
            self._lists_seen += 1
            self._lists.append((self._lists_seen, [int(start) - 1 if start.isdigit() else 0]))
        elif tag == "ul":
            self._lists.append(None)
        elif tag == "li":
            current = self._lists[-1] if self._lists else None
            if current is not None:
                current[1][0] += 1
                self._item = (current[0], current[1][0])
            else:
                self._item = None
        elif tag == "tr":
            self._row = []
        elif tag in ("td", "th"):
            self._cell = []

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in self._BLOCKS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP:
            self._skip = max(0, self._skip - 1)
            return
        if tag in self._BLOCKS:
            self._flush()
        if tag in ("ol", "ul") and self._lists:
            self._lists.pop()
        elif tag == "li":
            self._item = None
        elif tag in ("td", "th") and self._cell is not None:
            if self._row is not None:
                self._row.append(_plain(" ".join(self._cell)))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if any(self._row):
                self.rows.append(self._row)
            self._row = None

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        self._parts.append(data)
        if self._cell is not None:
            self._cell.append(data)

    def _flush(self) -> None:
        text = _plain("".join(self._parts))
        self._parts = []
        if text:
            listed, number = self._item if self._item is not None else (None, None)
            self.blocks.append((listed, number, text))


def read_page(payload: bytes) -> _Page:
    page = _Page()
    page.feed(_decode(payload))
    page.close()
    return page


_NUMBERED = re.compile(r"^(\d{1,4})\s*[.)]\s*(\S.*)$", re.S)


_NUMBER_CELL = re.compile(r"^(\d{1,4})\s*[.)]?$")


def numbered_items(page: _Page) -> list[tuple[str, str]]:
    """`(number, text)` of the positions of a numbered list, in order.

    Three ways a page numbers its list: a paragraph that starts "N. ", an
    item of an `<ol>`, a table row whose first cell is the number. The way
    that yields the most positions wins -- menus and footers are short lists,
    so they do not compete -- and within it a number counts once.
    """

    candidates: list[dict[str, str]] = []
    explicit: dict[str, str] = {}
    for _listed, _number, text in page.blocks:
        match = _NUMBERED.match(text)
        if match:
            explicit.setdefault(str(int(match.group(1))), match.group(2))
    candidates.append(explicit)
    by_list: dict[int, dict[str, str]] = {}
    for listed, number, text in page.blocks:
        if listed is not None and number is not None:
            by_list.setdefault(listed, {}).setdefault(str(number), text)
    candidates.extend(by_list.values())
    tabled: dict[str, str] = {}
    for row in page.rows:
        cells = [cell for cell in row if cell]
        match = _NUMBER_CELL.match(cells[0]) if len(cells) > 1 else None
        if match:
            tabled.setdefault(str(int(match.group(1))), max(cells[1:], key=len))
    candidates.append(tabled)
    return list(max(candidates, key=len).items())


def export_link(page: _Page, page_url: str, kinds: Sequence[str]) -> str | None:
    """The first link to a file of one of `kinds`, by preference, on the page's own host over https."""

    origin = urlsplit(page_url).hostname
    candidates = []
    for href in page.links:
        absolute = urljoin(page_url, href.strip())
        parts = urlsplit(absolute)
        if parts.scheme != "https" or parts.hostname != origin:
            continue
        candidates.append((absolute, parts.path.lower()))
    for kind in kinds:
        for absolute, path in candidates:
            if path.endswith(kind) or (kind == ".xlsx" and "excel" in path):
                return absolute
    return None


# --- ZIP and XML -------------------------------------------------------------------------------


def _open_archive(payload: bytes) -> zipfile.ZipFile:
    archive = zipfile.ZipFile(io.BytesIO(payload))
    members = archive.infolist()
    if len(members) > ZIP_MAX_MEMBERS:
        raise RegistryError(CODE_ARCHIVE, f"{len(members)} parts, more than {ZIP_MAX_MEMBERS}")
    total = sum(member.file_size for member in members)
    if total > ZIP_MAX_TOTAL_BYTES:
        raise RegistryError(CODE_ARCHIVE, f"parts of {total} bytes in all, more than {ZIP_MAX_TOTAL_BYTES}")
    return archive


def read_part(archive: zipfile.ZipFile, name: str) -> bytes:
    """One part of an archive, refused past its ceilings before and while it inflates.

    `ZipExtFile` stops at the size the directory declares and checks the CRC
    there, so a part cannot inflate past the size it declared; the ratio
    catches the declaration of a bomb, the read catches a lie.
    """

    try:
        info = archive.getinfo(name)
    except KeyError:
        raise RegistryError(CODE_PARSE, f"no part {name}") from None
    if info.file_size > ZIP_MAX_PART_BYTES:
        raise RegistryError(CODE_ARCHIVE, f"{name} declares {info.file_size} bytes")
    if info.compress_size and info.file_size > ZIP_MAX_RATIO * info.compress_size:
        raise RegistryError(CODE_ARCHIVE, f"{name} inflates more than {ZIP_MAX_RATIO} times")
    out = bytearray()
    try:
        with archive.open(info) as stream:
            while True:
                chunk = stream.read(1 << 16)
                if not chunk:
                    break
                out += chunk
                if len(out) > ZIP_MAX_PART_BYTES:
                    raise RegistryError(CODE_ARCHIVE, f"{name} inflates past {ZIP_MAX_PART_BYTES} bytes")
    except (RuntimeError, NotImplementedError) as exc:
        # An encrypted part, or a compression `zipfile` does not read.
        raise RegistryError(CODE_ARCHIVE, f"{name}: {type(exc).__name__}") from exc
    return bytes(out)


def _events(data: bytes, events: tuple[str, ...] = ("end",)) -> Iterator[tuple[str, Element]]:
    # A DOCTYPE is refused as well as entities: no part of an OOXML package has one.
    return SafeElementTree.iterparse(io.BytesIO(data), events=events, forbid_dtd=True)


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"


def docx_rows(payload: bytes) -> list[list[str]]:
    """The rows of a document: a table row as its cells, a paragraph outside a table as one cell."""

    with _open_archive(payload) as archive:
        data = read_part(archive, "word/document.xml")
    rows: list[list[str]] = []
    tables = 0
    paragraph: list[str] = []
    cell: list[str] = []
    row: list[str] = []
    for event, element in _events(data, ("start", "end")):
        tag = element.tag
        if event == "start":
            if tag == _W + "tbl":
                tables += 1
            continue
        if tag == _W + "t":
            paragraph.append(element.text or "")
        elif tag == _W + "tab":
            paragraph.append(" ")
        elif tag in (_W + "br", _W + "cr"):
            paragraph.append("\n")
        elif tag == _W + "p":
            text = "".join(paragraph)
            paragraph = []
            if tables:
                cell.append(text)
            elif text.strip():
                rows.append([text])
            element.clear()
        elif tag == _W + "tc":
            row.append("\n".join(part for part in cell if part.strip()))
            cell = []
            element.clear()
        elif tag == _W + "tr":
            if any(part.strip() for part in row):
                rows.append(row)
            row = []
            element.clear()
        elif tag == _W + "tbl":
            tables -= 1
            element.clear()
        if len(rows) > MAX_ROWS:
            raise RegistryError(CODE_PARSE, f"more than {MAX_ROWS} rows")
    return rows


def _first_sheet(archive: zipfile.ZipFile) -> str:
    workbook = read_part(archive, "xl/workbook.xml")
    relation = None
    for _event, element in _events(workbook):
        if element.tag == _S + "sheet":
            relation = element.get(_R + "id")
            break
    if relation:
        targets = read_part(archive, "xl/_rels/workbook.xml.rels")
        for _event, element in _events(targets):
            if element.tag == _REL + "Relationship" and element.get("Id") == relation:
                target = (element.get("Target") or "").lstrip("/")
                return target if target.startswith("xl/") else f"xl/{target}"
    return "xl/worksheets/sheet1.xml"


def _shared_strings(archive: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in archive.namelist():
        return []
    strings: list[str] = []
    for _event, element in _events(read_part(archive, "xl/sharedStrings.xml")):
        if element.tag != _S + "si":
            continue
        parts = []
        for child in element:
            if child.tag == _S + "t":
                parts.append(child.text or "")
            elif child.tag == _S + "r":
                parts.extend(text.text or "" for text in child.iter(_S + "t"))
        strings.append("".join(parts))
        element.clear()
    return strings


def _column(reference: str) -> int:
    letters = re.match(r"[A-Z]+", reference or "")
    if not letters:
        return -1
    index = 0
    for letter in letters.group(0):
        index = index * 26 + (ord(letter) - 64)
    return index - 1


def xlsx_rows(payload: bytes) -> list[list[str]]:
    """The rows of the first sheet of a workbook, as text."""

    with _open_archive(payload) as archive:
        sheet = _first_sheet(archive)
        strings = _shared_strings(archive)
        data = read_part(archive, sheet)
    rows: list[list[str]] = []
    cells: dict[int, str] = {}
    for _event, element in _events(data):
        if element.tag == _S + "c":
            kind = element.get("t")
            if kind == "inlineStr":
                value = "".join(text.text or "" for text in element.iter(_S + "t"))
            else:
                found = element.find(_S + "v")
                value = found.text or "" if found is not None else ""
                if kind == "s" and value.strip().isdigit():
                    index = int(value)
                    value = strings[index] if index < len(strings) else ""
            column = _column(element.get("r") or "")
            cells[column if column >= 0 else len(cells)] = value
        elif element.tag == _S + "row":
            if cells:
                width = max(cells) + 1
                rows.append([cells.get(index, "") for index in range(width)])
            cells = {}
            element.clear()
            if len(rows) > MAX_ROWS:
                raise RegistryError(CODE_PARSE, f"more than {MAX_ROWS} rows")
    return rows


def csv_rows(payload: bytes) -> list[list[str]]:
    """The rows of a CSV export, its delimiter guessed from `;`, `,` and a tab."""

    text = _decode(payload)
    sample = text[:20000]
    delimiter = max((";", ",", "\t"), key=sample.count)
    rows = []
    for row in csv.reader(io.StringIO(text), delimiter=delimiter):
        rows.append(row)
        if len(rows) > MAX_ROWS:
            raise RegistryError(CODE_PARSE, f"more than {MAX_ROWS} rows")
    return rows


# --- the registers -----------------------------------------------------------------------------

# A court's decision in brackets after a name: what is cut off it.
_DECISION = re.compile(
    r"\((?=[^()]*(?:решени|приговор|определени|постановлени|суд|\d{1,2}\.\d{1,2}\.\d{2,4}))[^()]*\)", re.I
)
_EXCLUDED = re.compile(r"(?i)^\W*(?:исключ|утратил)")
# ... or after a dash or a comma, without brackets.
_DECISION_TAIL = re.compile(r"(?i)\s*[-–—,;]\s*(?:решени|приговор|определени|постановлени)")


def _organisation(number: str, text: str, mark_kind: str | None) -> RegisterEntry:
    """A position of a list of organisations: its name without the court's decision, and its quoted forms."""

    stripped = text
    while True:
        cut = _DECISION.sub(" ", stripped)
        if cut == stripped:
            break
        stripped = cut
    stripped = _DECISION_TAIL.split(stripped, maxsplit=1)[0]
    head = stripped.split("(", 1)[0]
    name = clean_name(head) or clean_name(stripped)
    names = tuple(dict.fromkeys(form for form in (name, *quoted(stripped)) if form))
    kind = mark_kind
    lowered = text.lower()
    # The list holds both what a court banned and what it liquidated
    # (`07` §6): the footnote says which. Both in one decision -- banned.
    if mark_kind == "extremist" and "ликвидац" in lowered and "запрет" not in lowered:
        kind = "liquidated"
    return RegisterEntry(
        entry_ref=number,
        entity_kind=ENTITY_ORGANISATION,
        names=names,
        mark_kind=kind,
        in_force=_EXCLUDED.match(text) is None,
    )


def _numbered_entries(page: _Page, source: RegistrySource) -> list[RegisterEntry]:
    entries = [_organisation(number, text, source.mark_kind) for number, text in numbered_items(page)]
    return [entry for entry in entries if entry.names]


_ROW_NUMBER = re.compile(r"^\s*(\d{1,6})\s*[.)]?\s*$")
_LEADING_NUMBER = re.compile(r"^\s*(\d{1,6})\s*[.)]\s*(\S.*)$", re.S)


def material_entries(rows: Iterable[Sequence[str]]) -> tuple[list[RegisterEntry], dict[str, int]]:
    """The positions of the federal list of extremist materials, from the rows of its export.

    A position is a number and a description; what the policy keeps of it are
    the quoted titles (a ban for gate Q3(b), never a query) and the addresses it
    names (level S). A description without either is still a position: it
    counts towards the size of the list, which guards the synchronisation.
    """

    described: dict[str, str] = {}
    for row in rows:
        cells = [_plain(cell) for cell in row if cell and _plain(cell)]
        if not cells:
            continue
        number = body = None
        match = _ROW_NUMBER.match(cells[0])
        if match and len(cells) > 1:
            number, body = match.group(1), max(cells[1:], key=len)
        else:
            leading = _LEADING_NUMBER.match(cells[0])
            if leading:
                number, body = leading.group(1), leading.group(2)
        if number is None or not body or len(body) < 5:
            continue
        described.setdefault(str(int(number)), body)
    notes = {"short_titles": 0, "platform_hosts": 0}
    entries = []
    for number, body in described.items():
        titles = []
        for title in quoted(body):
            if _title_ok(title):
                titles.append(title)
            else:
                notes["short_titles"] += 1
        addresses, skipped = addresses_in(body)
        notes["platform_hosts"] += skipped
        entries.append(
            RegisterEntry(
                entry_ref=number,
                entity_kind=ENTITY_TITLE,
                names=tuple(titles),
                addresses=addresses,
                in_force=_EXCLUDED.match(body) is None,
            )
        )
    return entries, notes


def warning_entries(rows: Sequence[Sequence[str]]) -> tuple[list[RegisterEntry], dict[str, int]]:
    """The companies of the Bank of Russia's warning list and their sites, from a table.

    The header is found by its words -- a column of sites or domains, a column
    of names, a column of numbers -- among the first thirty rows; a table
    without a column of sites is not this list.
    """

    header = None
    for index, row in enumerate(rows[:30]):
        lowered = [_plain(cell).lower() for cell in row]
        sites = [column for column, cell in enumerate(lowered) if re.search(r"сайт|домен|интернет", cell)]
        if sites:
            header = (index, sites, lowered)
            break
    if header is None:
        raise RegistryError(CODE_FORMAT, "no column of sites in the warning list")
    index, sites, lowered = header
    names = [column for column, cell in enumerate(lowered) if "наименован" in cell]
    numbers = [column for column, cell in enumerate(lowered) if cell in ("№", "n", "№ п/п", "п/п") or cell.startswith("№")]
    notes = {"platform_hosts": 0, "rows_without_site": 0}
    entries = []
    for offset, row in enumerate(rows[index + 1 :], start=1):
        cells = list(row)

        def cell(column: int, cells: list[str] = cells) -> str:
            return _plain(cells[column]) if column < len(cells) else ""

        found: list[Address] = []
        for column in sites:
            addresses, skipped = addresses_in(cell(column))
            found.extend(addresses)
            notes["platform_hosts"] += skipped
        name = clean_name(cell(names[0])) if names else ""
        if not found and not name:
            continue
        if not found:
            notes["rows_without_site"] += 1
        reference = cell(numbers[0]) if numbers else ""
        entries.append(
            RegisterEntry(
                entry_ref=reference if reference.isdigit() else str(offset),
                entity_kind=ENTITY_ORGANISATION,
                names=(name,) if name else (),
                addresses=tuple(dict.fromkeys(found)),
            )
        )
    return entries, notes


# --- the registry API of reestrs.minjust.gov.ru -----------------------------------------------

_FIELD_ID = re.compile(r"^field_\d+_[a-z]+$")
_ROW_KEYS = ("values", "content", "items", "data", "rows", "records", "result")
_TOTAL_KEYS = ("total", "totalElements", "totalCount", "count", "recordsTotal")
_ID_KEYS = ("id", "uid", "uuid", "guid", "number", "num")


def _walk(value: Any, depth: int = 0) -> Iterator[dict[str, Any]]:
    if depth > 6:
        return
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from _walk(item, depth + 1)
    elif isinstance(value, list):
        for item in value[:500]:
            yield from _walk(item, depth + 1)


def field_titles(info: Any) -> dict[str, str]:
    """The registry's columns, by field id: in the description, a mapping that holds an id and a title."""

    titles: dict[str, str] = {}
    for mapping in _walk(info):
        # `{"field_2_s": "Полное наименование"}` -- the ids as keys...
        for key, value in mapping.items():
            if isinstance(key, str) and _FIELD_ID.match(key) and isinstance(value, str) and _LETTER.search(value):
                titles.setdefault(key, value)
        # ... or `{"name": "field_2_s", "title": "Полное наименование"}`.
        ids = [value for value in mapping.values() if isinstance(value, str) and _FIELD_ID.match(value)]
        if not ids:
            continue
        texts = [
            value for value in mapping.values()
            if isinstance(value, str) and not _FIELD_ID.match(value) and _LETTER.search(value)
        ]
        if texts:
            titles.setdefault(ids[0], max(texts, key=len))
    return titles


def _updated_at(info: Any) -> str | None:
    for mapping in _walk(info):
        for key, value in mapping.items():
            if isinstance(value, str) and re.search(r"(?i)updat|modif|date|дат", str(key)):
                parsed = parse_date(value)
                if parsed:
                    return parsed
    return None


def api_page(payload: Any) -> tuple[list[dict[str, Any]], int | None]:
    """The rows of one page of the registry API and the total it announces, whatever wraps them."""

    if isinstance(payload, list):
        rows, total = payload, None
    elif isinstance(payload, dict):
        rows = None
        for key in _ROW_KEYS:
            if isinstance(payload.get(key), list):
                rows = payload[key]
                break
        if rows is None:
            rows = next((value for value in payload.values() if isinstance(value, list)), [])
        total = next(
            (payload[key] for key in _TOTAL_KEYS if isinstance(payload.get(key), int) and not isinstance(payload[key], bool)),
            None,
        )
    else:
        raise RegistryError(CODE_PARSE, "the registry answered neither an object nor a list")
    if not all(isinstance(row, dict) for row in rows):
        raise RegistryError(CODE_PARSE, "a row of the registry is not an object")
    return list(rows), total


def _role(titles: Mapping[str, str], keys: set[str], *patterns: str) -> str | None:
    for pattern in patterns:
        for field, title in titles.items():
            if field in keys and re.search(pattern, title, re.I):
                return field
    return None


def _json(payload: bytes) -> Any:
    return json.loads(_decode(payload))


def api_entries(
    rows: Sequence[Mapping[str, Any]], titles: Mapping[str, str], source: RegistrySource
) -> tuple[list[RegisterEntry], dict[str, int]]:
    """Entries of the registry API, reading the named columns and no other.

    The name and the domain are the columns appendix В names; the dates of
    inclusion and exclusion and the kind of an entry are found by the titles
    of the description. Whatever else a row carries -- a TIN, a SNILS, a date
    of birth, an address -- is never read.
    """

    keys = {key for row in rows[:200] for key in row}
    name_field = source.name_field if source.name_field in keys else _role(titles, keys, r"полное наименование", r"наименование", r"ф\.?и\.?о", r"\bимя\b")
    if name_field is None:
        raise RegistryError(CODE_FORMAT, "no column of names in the registry")
    domain_field = source.domain_field if source.domain_field in keys else _role(titles, keys, r"домен", r"сайт", r"информационн\w* ресурс")
    included_field = _role(titles, keys, r"дат\w*.*включ", r"включ")
    excluded_field = _role(titles, keys, r"дат\w*.*исключ", r"исключ")
    kind_field = _role(titles, keys, r"^\s*вид\b", r"^\s*тип\b", r"категори")
    notes = {"rows_without_name": 0, "platform_hosts": 0}
    entries = []
    for row in rows:
        name = clean_name(str(row.get(name_field) or ""))
        if not name:
            notes["rows_without_name"] += 1
            continue
        kind_text = str(row.get(kind_field) or "").lower() if kind_field else ""
        if "физическ" in kind_text:
            entity = ENTITY_PERSON
        elif "ресурс" in kind_text or "сми" in kind_text.split():
            entity = ENTITY_RESOURCE
        else:
            entity = ENTITY_ORGANISATION
        names = [name, *quoted(name)]
        words = name.split()
        if entity == ENTITY_PERSON and len(words) == 3 and all(_LETTER.match(word) for word in words):
            # «Фамилия Имя Отчество» as the register writes it; news says «Имя Фамилия».
            names.append(f"{words[1]} {words[0]}")
        addresses: tuple[Address, ...] = ()
        if domain_field:
            addresses, skipped = addresses_in(str(row.get(domain_field) or ""))
            notes["platform_hosts"] += skipped
        excluded_raw = _plain(row.get(excluded_field)) if excluded_field else ""
        reference = next((str(row[key]) for key in _ID_KEYS if row.get(key) not in (None, "")), None)
        if reference is None:
            reference = hashlib.sha256(f"{name}|{_plain(row.get(included_field)) if included_field else ''}".encode()).hexdigest()[:16]
        entries.append(
            RegisterEntry(
                entry_ref=reference,
                entity_kind=entity,
                names=tuple(dict.fromkeys(form for form in names if form)),
                addresses=addresses,
                mark_kind=source.mark_kind,
                included_on=parse_date(row.get(included_field)) if included_field else None,
                excluded_on=parse_date(excluded_raw) if excluded_raw else None,
                in_force=not excluded_raw,
            )
        )
    return entries, notes


# --- reading a source --------------------------------------------------------------------------

Get = Callable[..., bytes]
Post = Callable[..., bytes]
_JSON_HEADERS = {"Accept": "application/json"}


def _digest(payloads: Sequence[bytes]) -> str:
    """sha256 of what was read, in order: the record of which bytes a run applied."""

    digest = hashlib.sha256()
    for payload in payloads:
        digest.update(hashlib.sha256(payload).digest())
    return digest.hexdigest()


def _notes(notes: Mapping[str, int] | None) -> tuple[tuple[str, int], ...]:
    return tuple(sorted((key, value) for key, value in (notes or {}).items() if value))


def _snapshot(
    source: RegistrySource,
    entries: Sequence[RegisterEntry],
    payloads: Sequence[bytes],
    *,
    source_url: str,
    notes: Mapping[str, int] | None = None,
) -> RegisterSnapshot:
    return RegisterSnapshot(
        register=source.register,
        source_url=source_url,
        entries=tuple(entries),
        entries_read=len(entries),
        content_sha256=_digest(payloads),
        notes=_notes(notes),
    )


def _read_numbered(source: RegistrySource, get: Get, post: Post) -> RegisterSnapshot:
    payload = get(source.url, max_bytes=source.page_max_bytes, timeout=source.timeout)
    entries = _numbered_entries(read_page(payload), source)
    return _snapshot(source, entries, [payload], source_url=source.url)


def _read_materials(source: RegistrySource, get: Get, post: Post) -> RegisterSnapshot:
    page = get(source.url, max_bytes=source.page_max_bytes, timeout=source.timeout)
    link = export_link(read_page(page), source.url, source.link_kinds)
    if link is None:
        raise RegistryError(CODE_NO_LINK, "no export of the list on its page")
    payload = get(link, max_bytes=source.file_max_bytes, timeout=source.timeout)
    rows = docx_rows(payload) if urlsplit(link).path.lower().endswith(".docx") else csv_rows(payload)
    entries, notes = material_entries(rows)
    return _snapshot(source, entries, [payload], source_url=link, notes=notes)


def _read_registry_api(source: RegistrySource, get: Get, post: Post) -> RegisterSnapshot:
    described = get(f"{source.url}/info", max_bytes=source.page_max_bytes, timeout=source.timeout, headers=_JSON_HEADERS)
    info = _json(described)
    payloads = [described]
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    total: int | None = None
    for _page in range(API_MAX_PAGES):
        body = json.dumps({"offset": len(rows), "limit": API_PAGE_SIZE, "search": ""}).encode("utf-8")
        payload = post(
            f"{source.url}/values",
            body,
            max_bytes=source.page_max_bytes,
            timeout=source.timeout,
            headers={"Content-Type": "application/json;charset=utf-8", **_JSON_HEADERS},
        )
        payloads.append(payload)
        page, announced = api_page(_json(payload))
        if total is None:
            total = announced
        if not page:
            break
        # A registry that ignores the offset answers its first page again:
        # without this the list would grow by repeats until the total.
        keys = [json.dumps(row, sort_keys=True, ensure_ascii=False) for row in page]
        if seen.issuperset(keys):
            raise RegistryError(CODE_PARSE, "the registry repeats a page")
        seen.update(keys)
        rows.extend(page)
        if total is not None and len(rows) >= total:
            break
        if len(rows) > MAX_ROWS:
            raise RegistryError(CODE_PARSE, f"more than {MAX_ROWS} rows")
    else:
        raise RegistryError(CODE_PARSE, f"the registry did not end within {API_MAX_PAGES} pages")
    if total is not None and len(rows) < total:
        raise RegistryError(CODE_PARSE, f"{len(rows)} rows of the {total} announced")
    entries, notes = api_entries(rows, field_titles(info), source)
    return RegisterSnapshot(
        register=source.register,
        source_url=source.url,
        entries=tuple(entries),
        entries_read=len(rows),
        content_sha256=_digest(payloads),
        source_updated_at=_updated_at(info),
        notes=_notes(notes),
    )


def _read_warning_list(source: RegistrySource, get: Get, post: Post) -> RegisterSnapshot:
    page_payload = get(source.url, max_bytes=source.page_max_bytes, timeout=source.timeout)
    page = read_page(page_payload)
    link = export_link(page, source.url, source.link_kinds)
    if link is None:
        # No file on the page: the list as the page shows it, if it is a table.
        entries, notes = warning_entries(page.rows)
        return _snapshot(source, entries, [page_payload], source_url=source.url, notes=notes)
    payload = get(link, max_bytes=source.file_max_bytes, timeout=source.timeout)
    entries, notes = warning_entries(xlsx_rows(payload))
    return _snapshot(source, entries, [payload], source_url=link, notes=notes)


_READERS: dict[str, Callable[[RegistrySource, Get, Post], RegisterSnapshot]] = {
    READER_NUMBERED_HTML: _read_numbered,
    READER_MATERIALS: _read_materials,
    READER_REGISTRY_API: _read_registry_api,
    READER_WARNING_LIST: _read_warning_list,
}


def _tls(exc: BaseException) -> bool:
    reason = getattr(exc, "reason", None)
    return isinstance(exc, ssl.SSLError) or isinstance(reason, ssl.SSLError) or "CERTIFICATE_VERIFY_FAILED" in str(exc)


def fetch_register(source: RegistrySource, *, get: Get | None = None, post: Post | None = None) -> RegisterSnapshot:
    """Read one register from its source. `RegistryError` with a code for every failure of the outside.

    `get` and `post` are `app.http_client.direct`'s unless a test passes its
    own. Anything else that escapes is a defect of this module, not of the
    source, and is left to propagate.
    """

    if not source.enabled:
        raise RegistryError(CODE_DISABLED, f"the source of {source.register} is off in code")
    reader = _READERS[source.reader]
    try:
        return reader(source, get or direct.get_bytes, post or direct.post_bytes)
    except RegistryError:
        raise
    except ResponseTooLarge as exc:
        raise RegistryError(CODE_TOO_LARGE, str(exc)) from exc
    except InsecureAddress as exc:
        raise RegistryError(CODE_INSECURE_ADDRESS, str(exc)) from exc
    except DefusedXmlException as exc:
        raise RegistryError(CODE_XML, type(exc).__name__) from exc
    except HTTPError as exc:
        raise RegistryError(CODE_HTTP, f"HTTP {exc.code}") from exc
    except URLError as exc:
        raise RegistryError(CODE_TLS if _tls(exc) else CODE_FETCH, type(exc.reason).__name__) from exc
    except ssl.SSLError as exc:
        raise RegistryError(CODE_TLS, type(exc).__name__) from exc
    except (TimeoutError, http.client.HTTPException, ConnectionError) as exc:
        raise RegistryError(CODE_FETCH, type(exc).__name__) from exc
    except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError) as exc:
        raise RegistryError(CODE_ARCHIVE, type(exc).__name__) from exc
    except (ParseError, csv.Error, UnicodeError, ValueError) as exc:
        raise RegistryError(CODE_PARSE, type(exc).__name__) from exc
    except OSError as exc:
        raise RegistryError(CODE_FETCH, type(exc).__name__) from exc
