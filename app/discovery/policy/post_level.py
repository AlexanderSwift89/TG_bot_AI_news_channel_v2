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
its name the synchronisation keeps (`policy_names`), read by
`app.discovery.policy.mentions`, the one reading of a name that level M uses
too. A match is certain or doubtful there (§6: «по имени в тексте — с ручной
проверкой спорных совпадений администратором»):

- a **certain** one -- the name of an organisation or an outlet in two words or
  more -- gets the footnote of its kind (`app.policy_marks.register_mark`: the
  name as the register writes it, a dash and the status) at once;
- a **doubtful** one -- a name of one word, and every form of a person's name --
  waits for the administrator. «Это он/она — поставить пометку» marks the
  entry in every copy of the material (`MARK`); «Совпадение имён — без
  пометки» leaves it unmarked (`DISMISS`). A false footnote is a statement
  that someone is a foreign agent; nothing is footnoted on a guess.

A decision belongs to the material, not to a text: it is kept in the
material's `metadata_json` (`DECISIONS_METADATA_KEY`) and applies to every copy
-- the site in both languages, the showcase, the pages, Dzen, the messages
and their adapted versions. «Без пометки» holds for the sentences of the
material it was taken on (`MentionDecision.contexts`, `mentions.context_key`):
a moderator who rewrites such a sentence -- or writes the name into a new one
-- sends the entry back to the administrator, so an edit cannot turn a
namesake's decision into a cover for the real person. «Поставить пометку»
holds for as long as the material names the entry: an edit cannot take a
footnote off (POL-10).

One footnote per entry, in the order the copy first names them. An entry the
hand list already marks -- the register's own Meta and LGBT movement -- is the
hand list's, so a copy never carries a footnote twice; it is the hand list's
only within the hand list's register, so a foreign agent whose name holds
«ЛГБТ» keeps its own beside the movement's. The footnotes are put in where a
copy is assembled and never stored (`app/policy_marks.py`): a post published
before an entry was listed is marked the next time it is shown, one whose
entry left the register is not, and a moderator has no footnote to delete.

**«МП-2», the sources** (§7.3). A source on an address a register excludes --
a foreign agent's site or page, an undesirable organisation's, a material of
the federal list, the Bank of Russia's warning list, the administrator's
pirate and manual lists (`policy_denylist`, §7.2) -- may not be linked or
retold. Such a material is not approved: «Одобрить» leaves its card by the rule
of `app.state_machine.POLICY_ACTIONS` and the desks refuse it on the server
with `SOURCE_EXCLUDED_DETAIL` (`material_source_excluded`). A platform of the
catalogue as such (§7.4, social networks) is level S's rule for the sources of
v2, which never opens one; a post of v1 that cites one is not blocked here --
only a register's page on a platform is.

**«Одобрить»** is refused while a source is excluded, and while a doubtful
match of the material -- its text, its English edition, the headlines of its
sources, its adapted versions -- waits for the administrator
(`MENTIONS_PENDING_DETAIL`, `mentions_pending`).

**Before a channel.** `SurfaceService._prepare_dispatch` checks the payload
that becomes the message against the registers as they are at that moment:
its sources, a doubtful match of its text nobody has decided, and that it
carries every footnote its text calls for. Any of the three broken, the
message is not sent (`DISPATCH_*`, the Russian of a refusal of a surface) and
the publication fails without a retry.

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
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.discovery.policy.catalogue import CATALOGUE, Catalogue
from app.discovery.policy.fold import fold
from app.discovery.policy.index import ENTITY_TITLE, PLATFORM, IndexedName, PolicyIndex, load_index
from app.discovery.policy.mentions import Mention, MentionIndex, segment_key
from app.discovery.policy.registers import FORM_REGISTER
from app.policy_marks import REGISTER_MARK_KINDS, named_organisations, register_mark

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.db import Database

# «Одобрить» refused on the server: the transport answers 409 with the code
# (`app/api/errors.py`), the console says it in the reader's language.
SOURCE_EXCLUDED_DETAIL = "level P: a source of the material is on the list of excluded addresses"
MENTIONS_PENDING_DETAIL = "level P: a mention in the material awaits the administrator's check"

# A message refused before a channel: `surface_publications.last_error`, which
# the console shows as it is, in Russian like every refusal of a surface.
DISPATCH_SOURCE_EXCLUDED = (
    "уровень P: среди источников материала есть адрес из списка исключённых (правило МП-2) — отправка отменена"
)
DISPATCH_MARK_MISSING = (
    "уровень P: в сообщении нет пометки об организации из реестров (правило МП-1) — отправка отменена"
)
DISPATCH_MENTION_PENDING = (
    "уровень P: упоминание в сообщении ждёт проверки администратором (правило МП-1) — отправка отменена"
)

# The administrator's two answers to a doubtful match.
MARK = "mark"
DISMISS = "dismiss"
DECISIONS = (MARK, DISMISS)

# `metadata_json` of a material (`post_drafts`, `weekly_summaries`): the
# decisions on its doubtful matches, a JSON object by entry
# (`register:entry_ref`). A flat dict of strings, like every key of that
# column (`app/material.py`).
DECISIONS_METADATA_KEY = "policy_mentions_json"


@dataclass(frozen=True, slots=True)
class ExcludedSource:
    """A source of a material on an address a register excludes, and the register."""

    url: str
    register: str

    def as_dict(self) -> dict[str, str]:
        return {"url": self.url, "register": self.register}


@dataclass(frozen=True, slots=True)
class RegisterEntry:
    """An entry of a register that calls for a footnote: its register, its kind and the name it is printed with."""

    label: str
    register: str
    kind: str
    name: str
    # The catalogue's order of its register: two entries named by one word
    # are footnoted in this order.
    rank: int


@dataclass(frozen=True, slots=True)
class MentionDecision:
    """The administrator's answer to a doubtful match of one entry in one material."""

    entry: str
    decision: str
    # The sentences of the material that named the entry when it was decided
    # (`mentions.segment_key`): «без пометки» holds for these alone,
    # «поставить пометку» whatever the sentence.
    contexts: frozenset[str]
    by: str
    at: str

    def as_dict(self) -> dict[str, object]:
        return {"decision": self.decision, "contexts": sorted(self.contexts), "by": self.by, "at": self.at}


def read_decisions(metadata: Mapping[str, object] | None) -> dict[str, MentionDecision]:
    """The decisions a material's metadata keeps; anything unreadable is no decision."""

    raw = (metadata or {}).get(DECISIONS_METADATA_KEY)
    try:
        stored = json.loads(str(raw)) if raw else {}
    except json.JSONDecodeError:
        return {}
    if not isinstance(stored, dict):
        return {}
    decisions: dict[str, MentionDecision] = {}
    for entry, value in stored.items():
        if not isinstance(value, dict) or value.get("decision") not in DECISIONS:
            continue
        contexts = value.get("contexts")
        decisions[str(entry)] = MentionDecision(
            entry=str(entry),
            decision=str(value["decision"]),
            contexts=frozenset(str(item) for item in contexts) if isinstance(contexts, list) else frozenset(),
            by=str(value.get("by") or ""),
            at=str(value.get("at") or ""),
        )
    return decisions


def write_decision(metadata: dict[str, str], decision: MentionDecision) -> None:
    """Put one decision into a material's metadata, beside the others it keeps."""

    stored = {entry: item.as_dict() for entry, item in read_decisions(metadata).items()}
    stored[decision.entry] = decision.as_dict()
    metadata[DECISIONS_METADATA_KEY] = json.dumps(stored, ensure_ascii=False, sort_keys=True)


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


@dataclass(frozen=True, slots=True)
class MaterialLevel:
    """Level P of one material over one snapshot: what it may not be approved for, and what its copies footnote.

    `marked` -- the entries every copy footnotes where it names them: those the
    material names certainly anywhere, and those the administrator marked.
    `dismissed` -- the doubtful ones decided «без пометки», for the sentences
    the material has now. `pending` -- the doubtful ones nobody has decided, or
    whose «без пометки» an edit outdated, in the order the material names them.
    """

    excluded: tuple[ExcludedSource, ...] = ()
    marked: frozenset[str] = frozenset()
    dismissed: frozenset[str] = frozenset()
    pending: tuple[str, ...] = ()
    doubtful: tuple[str, ...] = ()

    @property
    def approvable(self) -> bool:
        return not self.excluded and not self.pending

    def ensure_approvable(self) -> None:
        """Refuse «Одобрить» of a material level P does not let through: `ValueError` with the reason."""

        if self.excluded:
            raise ValueError(SOURCE_EXCLUDED_DETAIL)
        if self.pending:
            raise ValueError(MENTIONS_PENDING_DETAIL)


def _contexts(folded: Sequence[Sequence[object]], mentions: Iterable[Mention]) -> dict[str, frozenset[str]]:
    """By entry: the keys of the sentences that name it doubtfully (`mentions.segment_key`)."""

    keys: dict[str, set[str]] = {}
    for mention in mentions:
        if not mention.certain:
            keys.setdefault(mention.label, set()).add(segment_key(folded[mention.text][mention.segment]))
    return {label: frozenset(found) for label, found in keys.items()}


class _Marking:
    """Level P's footnotes for the copies of one material: the certain entries and those the administrator marked."""

    def __init__(self, level: PostLevel, marked: Collection[str]) -> None:
        self._level = level
        self._marked = frozenset(marked)

    def footnotes(self, texts: Sequence[str | None], *, language: str) -> tuple[str, ...]:
        return self._level.footnotes(texts, language=language, marked=self._marked)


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
        self._entries: dict[str, RegisterEntry] = {}
        names: list[IndexedName] = []
        for (register, entry_ref), entry_names in forms.items():
            if _hand_listed(register, entry_names):
                continue
            label = f"{register}:{entry_ref}"
            printed = next((name.name for name in entry_names if name.form == FORM_REGISTER), entry_names[0].name)
            self._entries[label] = RegisterEntry(
                label=label,
                register=register,
                kind=str(entry_names[0].mark_kind),
                name=printed,
                rank=rank.get(register, len(rank)),
            )
            names.extend(entry_names)
        self._mentions = MentionIndex(names)

    @property
    def marked_entries(self) -> int:
        """How many entries of the registers this snapshot footnotes."""

        return len(self._entries)

    def entry(self, label: str) -> RegisterEntry | None:
        """The entry behind a label of a mention (`register:entry_ref`), or `None` if it left the registers."""

        return self._entries.get(label)

    def mentions(self, texts: Sequence[str | None]) -> tuple[Mention, ...]:
        """Every mention of an entry that calls for a footnote, certain or doubtful, in reading order."""

        return self._mentions.mentions(texts)

    def footnotes(
        self, texts: Sequence[str | None], *, language: str, marked: Collection[str] = frozenset()
    ) -> tuple[str, ...]:
        """The footnotes of the entries the texts name, in the order the texts first name them.

        `texts` in the order a copy shows them -- the headline, the text, the
        sources' headlines. An entry named certainly is footnoted; one named
        only doubtfully is footnoted when it is among `marked`, the entries the
        material names certainly elsewhere or the administrator marked
        (`material`). Worded for `language` by `register_mark`.
        """

        if not self._entries:
            return ()
        first: dict[str, tuple[int, int, int, int]] = {}
        for mention in self.mentions(texts):
            if not mention.certain and mention.label not in marked:
                continue
            where = (*mention.where, self._entries[mention.label].rank)
            if mention.label not in first or where < first[mention.label]:
                first[mention.label] = where
        ordered = sorted(first, key=lambda label: (first[label], label))
        return tuple(
            register_mark(self._entries[label].name, self._entries[label].kind, language=language) for label in ordered
        )

    def marking(self, marked: Collection[str]) -> _Marking:
        """The footnotes of the copies of one material (`app.policy_marks.RegisterFootnotes`)."""

        return _Marking(self, marked)

    def contexts(self, texts: Sequence[str | None], label: str) -> frozenset[str]:
        """The sentences of the texts that name an entry doubtfully: what «без пометки» is decided for."""

        folded = [fold(text) if text else () for text in texts]
        return _contexts(folded, self._mentions.mentions_folded(folded)).get(label, frozenset())

    def material(
        self,
        texts: Sequence[str | None],
        *,
        versions: Sequence[str | None] = (),
        decisions: Mapping[str, MentionDecision] | None = None,
        source_links: Iterable[object] | str | None = None,
    ) -> MaterialLevel:
        """Level P of one material.

        `texts` -- its own: the text, the English edition, the headlines of its
        sources (`app.discovery.policy.mention_check.own_texts`);
        `versions` -- the texts of its adapted versions on the surfaces, which
        it is answerable for too but which never outdate a decision: they are
        rewritten from its text. `decisions` -- the administrator's, from its
        metadata (`read_decisions`).
        """

        folded = [fold(text) if text else () for text in texts]
        own = self._mentions.mentions_folded(folded)
        sentences = _contexts(folded, own)
        adapted = self.mentions(versions) if versions else ()
        certain = {mention.label for mention in (*own, *adapted) if mention.certain}
        doubtful = tuple(
            dict.fromkeys(mention.label for mention in (*own, *adapted) if not mention.certain and mention.label not in certain)
        )
        marked = set(certain)
        dismissed = set()
        for label, decision in (decisions or {}).items():
            if label not in self._entries:
                continue
            if decision.decision == MARK:
                marked.add(label)
            elif decision.decision == DISMISS and sentences.get(label, frozenset()) <= decision.contexts:
                dismissed.add(label)
        dismissed -= marked
        return MaterialLevel(
            excluded=self.excluded_sources(source_links) if source_links is not None else (),
            marked=frozenset(marked),
            dismissed=frozenset(dismissed),
            pending=tuple(label for label in doubtful if label not in marked and label not in dismissed),
            doubtful=doubtful,
        )

    def pending_in(self, texts: Sequence[str | None], material: MaterialLevel) -> tuple[str, ...]:
        """The doubtful matches of a copy that its material has no decision for: a message that may not go out."""

        decided = material.marked | material.dismissed
        return tuple(
            dict.fromkeys(
                mention.label for mention in self.mentions(texts) if not mention.certain and mention.label not in decided
            )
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
        """Refuse «Одобрить» while a source is excluded («МП-2»): `ValueError` with the reason.

        The sources alone; a material's doubtful matches are `material(...)`'s.
        """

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
