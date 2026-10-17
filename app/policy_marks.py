"""The footnote a public copy carries when it names an organisation from the registers.

Part 2 of article 13.15 of the Code of Administrative Offences fines spreading
information about an organisation on the Ministry of Justice's list of
extremist organisations without saying that it is liquidated or banned, and
the duty is anybody's, not the mass media's alone
(`docs/discovery/07-topic-policy.md` §6, level A). An AI news desk meets two
entries of that list: Meta, position 96, whose running of Facebook and
Instagram is banned, and the international LGBT public movement, position 107.
Decision R-D46 (`docs/discovery/stage2/plan.md`, step DS-0.11) marks them in
every public copy now, before stage 2 brings the registers themselves in.

The duty is certain; the wording and the place are not -- question Ju-3 to
the lawyer. So the wording lives here as data, exactly as `07` §6 proposes it;
the English one is built on the equivalent `07` names, "banned in Russia as
extremist". The lawyer's answer changes these strings and nothing else, and
`POLICY_MARKS_VERSION` moves with them (`tests/test_policy_marks.py` pins the
pair).

Every other entry of a register (step DS-4.4b, level P of the topic policy).
The synchronised registers bring the rest: organisations and people whose
entry calls for a mark of one of five kinds -- an extremist organisation, one
liquidated as extremist, a terrorist organisation, a foreign agent, an
undesirable organisation (`07` §6). Their footnote is the name as the
register writes it, a dash and the status of its kind (`REGISTER_MARKS`,
`register_mark`): the drafts of `07` §6, Russian and English («designated a
foreign agent in Russia», «banned in Russia as extremist»), under the same
version and waiting for the same answer to Ju-3. Who is named is level P's
question, asked of the registers in force at the moment a copy is assembled
(`app/discovery/policy/post_level.py`): this module takes its answer through
`register`, an object with `footnotes(texts, language=...)`, and keeps the
hand list's footnotes first.

Where. `07` §6 puts a mark after the first mention in the text and a footnote
under the links when a source's headline names the organisation. Step DS-0.11b
takes the footnote for both: one paragraph per organisation right after the
text, in every copy. Nothing inside the editor's text moves, and in a
messenger the footnote is the service's line, like the AI disclosure, outside
the editor's 700 characters.

When. Where a copy is assembled, never in the stored text (POL-07, POL-10). A
post stored before this module -- the one of 2026-09-09 names Meta -- is
marked the next time it is shown, and a moderator has no mark to delete: it
comes back for as long as the text names the organisation. A message already
in a MAX channel stays as it went out (Ju-10).

How a name is found. The names of `07` §6 with their aliases, Russian cases
and transliteration ("Meta", "Мета", "Мэта", "компании Meta", "Фейсбук",
"Инста"), the words made of a network's name ("инстаграмный", "фейсбучный"),
and a source link by its domain, a subdomain included. The rule is the worst
case (`07` §1.2, principle 1): a footnote too many costs a line, a missing one
is the offence. So "ЛГБТ" and "LGBT" count in any spelling, inside a word too
("антиЛГБТ"); "Мета" counts in any case, and with a capital even before a
hyphen, as "Meta" does -- "Мета-анализ" opening a sentence gets a footnote
too many. Only the lower-case prefix of "мета-анализ" and "meta-learning" and
the words that merely begin with the name ("метаданные", "метавселенная",
"Metaculus") do not. The spellings of the review of part 3 of wave 0 --
"МЕТА", "Мэта", "MetaAI", "инстаграмный", "Инсте", "антиЛГБТ" -- are in
`tests/test_policy_marks.py`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlsplit

# Moves with any change of `MARKED_ORGANISATIONS` or `REGISTER_MARKS`: a
# wording, a name, a domain, a kind.
POLICY_MARKS_VERSION = 3

LANGUAGES = ("ru", "en")


@dataclass(frozen=True, slots=True)
class MarkedOrganisation:
    """One entry of a register, as a public copy marks it."""

    key: str
    # Where the entry comes from: the register, named as in `07` §7.2, and its
    # position there on the day the wording was taken (`07` §6).
    register: str
    entry: str
    mark_ru: str
    mark_en: str
    # Regular expressions of the names, matched as whole words: `names` keep
    # their case ("Meta" is not "meta-analysis"), `names_any_case` do not.
    names: tuple[str, ...]
    names_any_case: tuple[str, ...]
    # Hosts whose pages are the organisation's own; a subdomain counts.
    domains: tuple[str, ...] = ()


MARKED_ORGANISATIONS: tuple[MarkedOrganisation, ...] = (
    MarkedOrganisation(
        key="meta",
        register="extremist_orgs",
        entry="96",
        mark_ru=(
            "Meta — деятельность компании по реализации соцсетей Facebook и Instagram "
            "запрещена в России как экстремистская"
        ),
        mark_en=(
            "Meta — the company's activities in operating the Facebook and Instagram "
            "social networks are banned in Russia as extremist"
        ),
        # «Мета» with a capital, or in capitals, counts even before a hyphen:
        # «Мета-анализ» opening a sentence gets a footnote too many, a line.
        names=(r"Meta", r"META", r"Мет(?:а|ы|е|у|ой|ою)", r"МЕТ(?:А|Ы|Е|У|ОЙ|ОЮ)"),
        names_any_case=(
            # Any other case too, as a word of its own; the lower-case «мета-»
            # before a hyphen is the prefix of «мета-анализ», «мета-обучение».
            r"мет(?:а|ы|е|у|ой|ою)(?![-\u2010\u2011]\w)",
            r"мэт(?:а|ы|е|у|ой|ою)",
            r"meta\s?ai",
            # The networks with every word made of their names: «инстаграмный»,
            # «фейсбучный», «Facebook’а»; and «Инста» in its cases.
            r"facebook\w*",
            r"ф[еэ]йсбу[кч]\w*",
            r"instagram\w*",
            r"инстаграм\w*",
            r"инст(?:[аеуы]|ой)",
        ),
        domains=("meta.com", "meta.ai", "facebook.com", "fb.com", "fb.me", "instagram.com", "instagr.am"),
    ),
    MarkedOrganisation(
        key="lgbt_movement",
        register="extremist_orgs",
        entry="107",
        mark_ru=(
            "Международное общественное движение ЛГБТ — организация признана экстремистской, "
            "её деятельность в России запрещена"
        ),
        mark_en="International LGBT public movement — banned in Russia as extremist",
        names=(),
        # The abbreviation in any spelling and inside a word -- "ЛГБТ-сообщество",
        # "LGBTQ+", "антиЛГБТ" -- and with it the full name of the movement.
        names_any_case=(r"\w*ЛГБТ\w*", r"\w*LGBT\w*"),
    ),
)


@dataclass(frozen=True, slots=True)
class RegisterMark:
    """The status a footnote gives an entry of a register, by the kind its register names (`07` §6)."""

    kind: str
    status_ru: str
    status_en: str


# The kinds of `policy_names.mark_kind` (`app/discovery/registries.py`): the
# list of extremist organisations names a liquidation apart from a ban, so a
# liquidated organisation is not called banned. The Russian is `07` §6 word for
# word but where a status opens with «организация», so that it agrees with any
# name; the English is the equivalent `07` names for an English edition.
REGISTER_MARKS: tuple[RegisterMark, ...] = (
    RegisterMark(
        kind="extremist",
        status_ru="организация признана экстремистской, её деятельность в России запрещена",
        status_en="banned in Russia as extremist",
    ),
    RegisterMark(
        kind="liquidated",
        status_ru="организация ликвидирована по решению суда как экстремистская",
        status_en="liquidated by a Russian court as extremist",
    ),
    RegisterMark(
        kind="terrorist",
        status_ru="организация признана террористической, её деятельность в России запрещена",
        status_en="banned in Russia as terrorist",
    ),
    RegisterMark(
        kind="foreign_agent",
        status_ru="внесён(а) Минюстом в реестр иностранных агентов",
        status_en="designated a foreign agent in Russia",
    ),
    RegisterMark(
        kind="undesirable",
        status_ru="деятельность организации признана нежелательной в России",
        status_en="declared undesirable in Russia",
    ),
)
REGISTER_MARK_KINDS: tuple[str, ...] = tuple(mark.kind for mark in REGISTER_MARKS)
_REGISTER_MARKS = {mark.kind: mark for mark in REGISTER_MARKS}


def _language(language: str) -> str:
    if language not in LANGUAGES:
        raise ValueError(f"unknown language of a copy: {language!r}")
    return language


def register_mark(name: str, kind: str, *, language: str) -> str:
    """The footnote of an entry of a register: its name as the register writes it, a dash, the status of its kind."""

    mark = _REGISTER_MARKS.get(kind)
    if mark is None:
        raise ValueError(f"unknown kind of a footnote: {kind!r}")
    status = mark.status_en if _language(language) == "en" else mark.status_ru
    return f"{name} — {status}"


class RegisterFootnotes(Protocol):
    """What names the entries of the registers a copy's texts name: level P (`app/discovery/policy/post_level.py`)."""

    def footnotes(self, texts: Sequence[str | None], *, language: str) -> tuple[str, ...]: ...


def _whole_words(names: tuple[str, ...], flags: int) -> re.Pattern[str] | None:
    if not names:
        return None
    return re.compile(r"(?<!\w)(?:" + "|".join(names) + r")(?!\w)", flags)


_MATCHERS = tuple(
    (
        organisation,
        _whole_words(organisation.names, 0),
        _whole_words(organisation.names_any_case, re.IGNORECASE),
    )
    for organisation in MARKED_ORGANISATIONS
)


def _host(url: object) -> str:
    try:
        host = urlsplit(str(url or "").strip()).hostname or ""
    except ValueError:
        return ""
    return host.lower().rstrip(".")


def _on_domain(host: str, domains: tuple[str, ...]) -> bool:
    return any(host == domain or host.endswith(f".{domain}") for domain in domains)


def _named(joined: str, cased: re.Pattern[str] | None, uncased: re.Pattern[str] | None) -> bool:
    return any(pattern is not None and pattern.search(joined) for pattern in (cased, uncased))


def named_organisations(texts: Iterable[str | None]) -> tuple[MarkedOrganisation, ...]:
    """The organisations of the hand list the texts name -- by name, not by a link."""

    joined = "\n".join(text for text in texts if text)
    return tuple(organisation for organisation, cased, uncased in _MATCHERS if _named(joined, cased, uncased))


def policy_marks(
    texts: Iterable[str | None],
    *,
    language: str,
    urls: Iterable[object] = (),
    register: RegisterFootnotes | None = None,
) -> tuple[str, ...]:
    """The footnotes of a copy: one per organisation its texts or links name.

    The hand list's first, in the order of `MARKED_ORGANISATIONS`, then those
    `register` -- level P over the registers in force -- finds in the texts;
    worded for `language`, `"ru"` or `"en"`. `urls` are the addresses the copy
    links to. A footnote the texts already carry word for word -- typed in by
    hand, as the post of 2026-09-09 may be fixed -- is not added a second time.
    """

    _language(language)
    present = [text for text in texts if text]
    joined = "\n".join(present)
    hosts = [host for host in map(_host, urls) if host]
    marks: list[str] = []
    for organisation, cased, uncased in _MATCHERS:
        mark = organisation.mark_en if language == "en" else organisation.mark_ru
        if mark in joined:
            continue
        if _named(joined, cased, uncased) or any(_on_domain(host, organisation.domains) for host in hosts):
            marks.append(mark)
    if register is not None:
        marks.extend(
            mark for mark in dict.fromkeys(register.footnotes(present, language=language))
            if mark not in joined and mark not in marks
        )
    return tuple(marks)


def material_texts(
    body: str | None, source_links: Sequence[object] = (), *, title: str | None = None
) -> tuple[list[str | None], list[object]]:
    """What a copy that shows `title`, `body` and `source_links` is read for: its texts, and the addresses it links to.

    A source counts by its headlines -- the original and the English one, as
    either edition may show them -- and by its address. A link stored as a
    bare URL is its own headline. Level P asks the same texts whether a copy
    names someone only doubtfully (`app/discovery/policy/mention_check.py`).
    """

    texts: list[str | None] = [title, body]
    urls: list[object] = []
    for link in source_links or ():
        if isinstance(link, Mapping):
            texts.extend((str(link.get("title") or ""), str(link.get("title_en") or "")))
            urls.append(link.get("url"))
        elif isinstance(link, str):
            texts.append(link)
            urls.append(link)
    return texts, urls


def material_marks(
    body: str | None,
    source_links: Sequence[object] = (),
    *,
    language: str,
    title: str | None = None,
    register: RegisterFootnotes | None = None,
) -> tuple[str, ...]:
    """The footnotes of a copy that shows `title`, `body` and `source_links` (`material_texts`).

    `register` is level P over the registers in force -- for one material, its
    administrator's decisions on the doubtful matches included
    (`PostLevel.marking`); without it, the hand list alone.
    """

    texts, urls = material_texts(body, source_links, title=title)
    return policy_marks(texts, language=language, urls=urls, register=register)


def with_marks(text: str | None, marks: Sequence[str]) -> str | None:
    """`text` with the footnotes as its closing paragraphs; `text` itself when there are none.

    An empty edition stays empty: the page falls back to the other language,
    which carries its own footnotes.
    """

    if not marks or not text or not text.strip():
        return text
    return text.rstrip() + "\n\n" + "\n\n".join(marks)
