"""The names and the addresses of the registers, as the policy reads them (step DS-1.3b).

`policy_names` and `policy_denylist` are written by the synchronisation of the
registers (`app.discovery.policy.registers`) and by the administrator's manual
list; this module is how the rest of the policy reads them:

- `name_key` -- the matching key of a name, the `normalized` column: the
  dictionaries' normal form (`app.discovery.policy.terms`), its words one space
  apart. A name typed in another case, with «ё», a soft hyphen or a Latin «а»
  inside a Cyrillic word is the same key.
- `host_key` and `address_key` -- a domain and a URL as level S compares them:
  lower case, no `www.`, no port, no `user:pass@`, an internationalised name in
  its ASCII form; a URL prefix is the host and the path, without the query and
  the trailing slash, its dot segments resolved and its empty ones dropped
  (`docs/discovery/07-topic-policy.md` §7.2).
- `PolicyIndex` -- one snapshot of the rows in force: which address is
  excluded, by which register, and which names and titles there are.
  `load_index` reads it under `db.lock`; the gates of step 1.4 and level P of
  step 4.4b take a snapshot as an argument and stay pure functions.

The platforms of the catalogue (`EXCLUDED_PLATFORMS`, `07` §7.4) are excluded
whatever the database holds, a subdomain together with its host. A register's
page on a platform is a URL prefix, and only that page is excluded.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit

from app.discovery.policy.catalogue import CATALOGUE, Catalogue
from app.discovery.policy.terms import normalize

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.db import Database

# The register a platform of the catalogue is excluded under: it is in no table.
PLATFORM = "platform"

DOMAIN = "domain"
URL_PREFIX = "url_prefix"

# Entity kinds of `policy_names`: a title of the federal list of extremist
# materials is a ban only (gates Q3(b) and Q6) and never a mark.
ENTITY_ORGANISATION = "organisation"
ENTITY_PERSON = "person"
ENTITY_RESOURCE = "resource"
ENTITY_TITLE = "title"
ENTITY_KINDS = (ENTITY_ORGANISATION, ENTITY_PERSON, ENTITY_RESOURCE, ENTITY_TITLE)

_LABEL = "[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HOST = re.compile(f"{_LABEL}(?:\\.{_LABEL})+")


def name_key(text: str) -> str:
    """The matching key of a name: its words in the dictionaries' normal form, one space apart."""

    return " ".join(word for segment in normalize(text) for word in segment)


def host_key(host: str) -> str | None:
    """A host name as level S compares it, or `None` for what is not a domain.

    An IP literal is not one: a register lists domains, and a search result on
    an address is level S's business (step 2.3a), not a register's.
    """

    value = (host or "").strip().lower()
    value = value.rpartition("@")[2]
    if not value or value.startswith("["):
        return None
    value = value.partition(":")[0].strip(".")
    if value.startswith("www."):
        value = value[4:]
    try:
        value = value.encode("idna").decode("ascii")
    except UnicodeError:
        return None
    if _HOST.fullmatch(value) is None or value.rpartition(".")[2].isdigit():
        return None
    return value


def address_key(url: str) -> tuple[str, str] | None:
    """`(host, path)` of an address -- a full URL or a bare `host/path` -- or `None`.

    The path loses its query, its fragment and its trailing slash, its
    percent-escapes are decoded -- a register writes a Cyrillic path as it
    reads, a search result escapes it -- and it is compared in lower case: the
    handles of the platforms a register names (`youtube.com/@...`, `vk.com/...`)
    do not depend on case, and a deny list errs on the side of matching. Its
    dot segments are resolved and its empty ones dropped (`normal_path`): the
    path compared is the one a server serves.
    """

    text = (url or "").strip()
    if not text:
        return None
    if "://" not in text:
        text = "https://" + text.lstrip("/")
    try:
        parts = urlsplit(text)
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https"):
        return None
    host = host_key(parts.netloc)
    if host is None:
        return None
    return host, normal_path(unquote(parts.path)).lower()


def normal_path(path: str) -> str:
    """A decoded path as a web server resolves it: `.` and `..` gone, empty segments dropped, no trailing slash.

    `/x/../news/1`, `/./news/1` and `//news/1` are all `/news/1` to the
    server that answers them -- RFC 3986 §5.2.4 resolves the dot segments,
    nginx merges the slashes by default, IIS reads a backslash as one -- so
    a URL prefix of a register or of a publisher's refusal compared with the
    path as written was a prefix any of them walked around (red team G-S2,
    N-4). A `..` above the root stays at the root, as RFC 3986 has it.
    Ordinary paths are unchanged, but for the trailing slash, as before.
    """

    segments: list[str] = []
    for segment in path.replace("\\", "/").split("/"):
        if segment in ("", "."):
            continue
        if segment == "..":
            if segments:
                segments.pop()
            continue
        segments.append(segment)
    return "/" + "/".join(segments) if segments else ""


@dataclass(frozen=True, slots=True)
class IndexedName:
    """One form of a name in force: what it is, whose it is, what mark it calls for."""

    register: str
    entry_ref: str
    entity_kind: str
    name: str
    normalized: str
    form: str
    mark_kind: str | None


@dataclass(frozen=True, slots=True)
class PolicyIndex:
    """The rows of `policy_denylist` and `policy_names` in force at one moment."""

    domains: Mapping[str, str]
    prefixes: tuple[tuple[str, str], ...]
    names: tuple[IndexedName, ...]
    titles: tuple[IndexedName, ...]
    platforms: frozenset[str]

    def excluded(self, url: str) -> str | None:
        """The register that excludes `url` -- its domain, a parent domain, a URL prefix -- or `None`.

        `PLATFORM` for a platform of the catalogue. An address that is not
        one is not excluded here: level S refuses it on its own grounds.
        """

        key = address_key(url)
        if key is None:
            return None
        host, path = key
        # The most precise first: a register's page on a platform names its
        # register, not the platform it happens to live on.
        full = host + path
        for prefix, register in self.prefixes:
            if full == prefix or (full.startswith(prefix) and full[len(prefix)] == "/"):
                return register
        labels = host.split(".")
        for start in range(len(labels) - 1):
            candidate = ".".join(labels[start:])
            register = self.domains.get(candidate)
            if register is not None:
                return register
            if candidate in self.platforms:
                return PLATFORM
        return None


def _index(denylist: list[tuple[str, str, str]], names: list[IndexedName], catalogue: Catalogue) -> PolicyIndex:
    domains: dict[str, str] = {}
    prefixes: set[tuple[str, str]] = set()
    for address, kind, register in denylist:
        if kind == DOMAIN:
            domains.setdefault(address, register)
        elif kind == URL_PREFIX:
            # A row written before the paths were resolved (`normal_path`) is
            # read as it is written now: decoded already, so only resolved.
            host, _slash, path = address.partition("/")
            prefixes.add((host + normal_path("/" + path) if path else address, register))
    return PolicyIndex(
        domains=MappingProxyType(domains),
        prefixes=tuple(sorted(prefixes)),
        names=tuple(name for name in names if name.entity_kind != ENTITY_TITLE),
        titles=tuple(name for name in names if name.entity_kind == ENTITY_TITLE),
        platforms=frozenset(catalogue.excluded_platforms),
    )


EMPTY_INDEX = _index([], [], CATALOGUE)


def load_index(db: Database, catalogue: Catalogue = CATALOGUE) -> PolicyIndex:
    """The rows in force, read in one go under `db.lock` (the caller must not hold it for long)."""

    with db.lock:
        denylist = db.conn.execute(
            "SELECT address, kind, register FROM policy_denylist WHERE status = 'active'"
        ).fetchall()
        rows = db.conn.execute(
            "SELECT register, entry_ref, entity_kind, name, normalized, form, mark_kind "
            "FROM policy_names WHERE status = 'active'"
        ).fetchall()
    names = [
        IndexedName(
            register=row["register"],
            entry_ref=row["entry_ref"],
            entity_kind=row["entity_kind"],
            name=row["name"],
            normalized=row["normalized"],
            form=row["form"],
            mark_kind=row["mark_kind"],
        )
        for row in rows
    ]
    return _index([(row["address"], row["kind"], row["register"]) for row in denylist], names, catalogue)
