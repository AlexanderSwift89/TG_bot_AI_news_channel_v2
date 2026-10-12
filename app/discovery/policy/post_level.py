"""Level P of the topic policy: the post, before «Одобрить» and before a channel (step DS-4.4b).

`docs/discovery/07-topic-policy.md` §1.2 and invariant I-D10 of
`docs/discovery/stage2/plan.md`: a mark cannot be taken off, «Одобрить» stays
blocked while a rule of level P is broken, the posts of v1 are checked too
before a message goes to a channel, and level P is the condition of any
`live`. Level P does not ask where a post came from: v1 and v2 are one table,
one desk and one dispatcher. Two rules of the catalogue act here:

**«МП-1», the footnotes, by the registers in force now** (§6, POL-07). The
footnotes of Meta and of the LGBT movement stay the hand list of
`app/policy_marks.py` (step DS-0.11b). Every other organisation and person of
a register whose entry calls for a mark -- extremist, liquidated as
extremist, terrorist, foreign agent, undesirable -- is found by the forms of
its name the synchronisation keeps (`policy_names`: the name as the register
writes it, its quoted forms, a person's «Имя Фамилия»), read the way the
gates read a query (`app.discovery.policy.fold`: case, «ё», look-alike letters,
transliteration, Russian cases), and gets the footnote of its kind --
`app.policy_marks.register_mark`, the name as the register writes it, a dash
and the status. One footnote per entry, in the order the copy first names
them. An entry the hand list already marks -- the register's own Meta and LGBT
movement -- is the hand list's, so a copy never carries a footnote twice; it
is the hand list's only within the hand list's register, so a foreign agent
whose name holds «ЛГБТ» keeps its own beside the movement's. Worst case
first, as for the hand list: a footnote too many costs a line, a missing one
is the offence -- a word that begins like a one-word name declines into it
(«Мемориальный» for «Мемориал»), and the administrator's check of doubtful
matches (`07` §6) is not in code yet. The footnotes are put in where a copy is
assembled and never stored (`app/policy_marks.py`): a post published before
an entry was listed is marked the next time it is shown, one whose entry left
the register is not, and a moderator has no footnote to delete.

**«МП-2», the sources** (§7.3). A source on an address a register excludes --
a foreign agent's site or page, an undesirable organisation's, a material of
the federal list, the Bank of Russia's warning list, the administrator's
pirate and manual lists (`policy_denylist`, §7.2) -- may not be linked or
retold. Such a material is not approved: «Одобрить» leaves its card by the rule
of `app.state_machine.POLICY_ACTIONS` and the desks refuse it on the server
with `SOURCE_EXCLUDED_DETAIL` (`source_excluded`). A platform of the catalogue
as such (§7.4, social networks) is level S's rule for the sources of v2,
which never opens one; a post of v1 that cites one is not blocked here --
only a register's page on a platform is.

**Before a channel.** `SurfaceService._prepare_dispatch` checks the payload
that becomes the message against the registers as they are at that moment:
its sources, and that it carries every footnote its text calls for. Either
broken, the message is not sent (`DISPATCH_*`, the Russian of a refusal of a
surface) and the publication fails without a retry.

**The snapshot.** `PostLevel` is one compiled snapshot of the index, pure and
immutable, shared by every thread. `PostLevelCache.current()` gives the one in
force: it reads three numbers under `db.lock` -- the newest synchronisation,
the newest name, the newest address; every change a synchronisation makes
writes a run, and a new row moves its table's number -- and builds a new
snapshot only when they moved. No network, no lock but `db.lock`, and that one
re-entrant: the serializers of the showcase ask under it.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.discovery.policy.catalogue import CATALOGUE, Catalogue
from app.discovery.policy.fold import PatternSet, fold, name_pattern
from app.discovery.policy.index import ENTITY_TITLE, PLATFORM, IndexedName, PolicyIndex, load_index
from app.discovery.policy.registers import FORM_REGISTER
from app.policy_marks import REGISTER_MARK_KINDS, named_organisations, register_mark

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.db import Database

# «Одобрить» refused on the server: the transport answers `source_excluded`
# (409, `app/api/errors.py`), the console says it in the reader's language.
SOURCE_EXCLUDED_DETAIL = "level P: a source of the material is on the list of excluded addresses"

# A message refused before a channel: `surface_publications.last_error`, which
# the console shows as it is, in Russian like every refusal of a surface.
DISPATCH_SOURCE_EXCLUDED = (
    "уровень P: среди источников материала есть адрес из списка исключённых (правило МП-2) — отправка отменена"
)
DISPATCH_MARK_MISSING = (
    "уровень P: в сообщении нет пометки об организации из реестров (правило МП-1) — отправка отменена"
)


@dataclass(frozen=True, slots=True)
class ExcludedSource:
    """A source of a material on an address a register excludes, and the register."""

    url: str
    register: str

    def as_dict(self) -> dict[str, str]:
        return {"url": self.url, "register": self.register}


@dataclass(frozen=True, slots=True)
class _Entry:
    """An entry of a register that calls for a footnote: its kind and the name it is printed with."""

    kind: str
    name: str
    # The catalogue's order of its register: two entries named by one word
    # are footnoted in this order.
    rank: int


def source_urls(source_links: Iterable[object] | str | None) -> list[str]:
    """The addresses of a material's sources: links as dicts or bare URLs, or their stored JSON."""

    if isinstance(source_links, str):
        try:
            source_links = json.loads(source_links or "[]")
        except json.JSONDecodeError:
            return []
    urls = []
    for link in source_links or ():
        url = link.get("url") if isinstance(link, Mapping) else link
        if isinstance(url, str) and url.strip():
            urls.append(url.strip())
    return urls


def _hand_listed(register: str, names: Sequence[IndexedName]) -> bool:
    """Whether the hand list of `app/policy_marks.py` marks this entry already, in its own register."""

    return any(
        organisation.register == register for organisation in named_organisations([name.name for name in names])
    )


class PostLevel:
    """Level P over one snapshot of the registers' index: pure, built once, read by every thread."""

    def __init__(self, index: PolicyIndex, catalogue: Catalogue = CATALOGUE) -> None:
        self.index = index
        rank = {register.code: position for position, register in enumerate(catalogue.registers)}
        forms: dict[tuple[str, str], list[IndexedName]] = {}
        for name in index.names:
            if name.entity_kind == ENTITY_TITLE or name.mark_kind not in REGISTER_MARK_KINDS or not name.normalized:
                continue
            forms.setdefault((name.register, name.entry_ref), []).append(name)
        self._entries: dict[str, _Entry] = {}
        patterns = []
        for (register, entry_ref), names in forms.items():
            if _hand_listed(register, names):
                continue
            label = f"{register}:{entry_ref}"
            printed = next((name.name for name in names if name.form == FORM_REGISTER), names[0].name)
            self._entries[label] = _Entry(
                kind=str(names[0].mark_kind), name=printed, rank=rank.get(register, len(rank))
            )
            patterns.extend(
                pattern for pattern in (name_pattern(name.normalized, label) for name in names) if pattern is not None
            )
        self._names = PatternSet(patterns)

    @property
    def marked_entries(self) -> int:
        """How many entries of the registers this snapshot footnotes."""

        return len(self._entries)

    def footnotes(self, texts: Sequence[str | None], *, language: str) -> tuple[str, ...]:
        """The footnotes of the entries the texts name, in the order the texts first name them.

        `texts` in the order a copy shows them -- the headline, the text, the
        sources' headlines. Worded for `language` by `register_mark`.
        """

        if not self._entries:
            return ()
        first: dict[str, tuple[int, int, int, int]] = {}
        for position, text in enumerate(texts):
            if not text:
                continue
            for pattern, (segment, start, _end) in self._names.found(fold(text)):
                where = (position, segment, start, self._entries[pattern.label].rank)
                if pattern.label not in first or where < first[pattern.label]:
                    first[pattern.label] = where
        ordered = sorted(first, key=lambda label: (first[label], label))
        return tuple(
            register_mark(self._entries[label].name, self._entries[label].kind, language=language) for label in ordered
        )

    def excluded_sources(self, source_links: Iterable[object] | str | None) -> tuple[ExcludedSource, ...]:
        """The sources on an address a register excludes («МП-2»); a bare platform is not one of them."""

        found = []
        for url in source_urls(source_links):
            register = self.index.excluded(url)
            if register is not None and register != PLATFORM:
                found.append(ExcludedSource(url=url, register=register))
        return tuple(dict.fromkeys(found))

    def ensure_approvable(self, source_links: Iterable[object] | str | None) -> None:
        """Refuse «Одобрить» of a material level P does not let through: `ValueError` with the reason."""

        if self.excluded_sources(source_links):
            raise ValueError(SOURCE_EXCLUDED_DETAIL)


class PostLevelCache:
    """Level P over the registers in force now: one snapshot, built again when a synchronisation changed them."""

    def __init__(self, db: Database, catalogue: Catalogue = CATALOGUE) -> None:
        self._db = db
        self._catalogue = catalogue
        self._cached: tuple[tuple[object, ...], PostLevel] | None = None

    def _stamp(self) -> tuple[object, ...]:
        with self._db.lock:
            row = self._db.conn.execute(
                "SELECT (SELECT MAX(id) FROM policy_sync_runs) AS runs, (SELECT MAX(id) FROM policy_names) AS names, "
                "(SELECT MAX(id) FROM policy_denylist) AS addresses"
            ).fetchone()
        return (row["runs"], row["names"], row["addresses"])

    def current(self) -> PostLevel:
        """The snapshot in force: the cached one, unless the registers moved since it was built."""

        stamp = self._stamp()
        cached = self._cached
        if cached is not None and cached[0] == stamp:
            return cached[1]
        level = PostLevel(load_index(self._db, self._catalogue), self._catalogue)
        self._cached = (stamp, level)
        return level
