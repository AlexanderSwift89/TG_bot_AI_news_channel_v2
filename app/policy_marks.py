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

Where. `07` §6 puts a mark after the first mention in the text. Step DS-0.11b
takes a footnote instead: one paragraph per organisation right after the
text, in every copy. Nothing inside the editor's text moves, and in a
messenger the footnote is the service's line, like the AI disclosure, outside
the editor's 700 characters.

When. Where a copy is assembled, never in the stored text (POL-07). A
post stored before this module -- the one of 2026-09-09 names Meta -- is
marked the next time it is shown. A message already in a MAX channel stays as
it went out (Ju-10).

What counts. The copy's own text: its headline and its body. The headline or
the address of a source does not -- the post of 2026-10-22 named nobody, one
of its sources' headlines named Meta, and the site printed the footnote under
a text without Meta in it (owner's remark OR-14, decision 21 of
`openspec/specs/product-decisions.md`). Whether a source's headline needs a
footnote of its own is a question to the lawyer, next to Ju-3.

Who words it. The service, until a moderator saves their own: every line a
copy shows must be correctable (decision 21), so the edit form carries the
footnotes of each edition, and what the moderator saves -- reworded, removed,
added -- is what the copies carry, under `NOTES_METADATA_KEYS`. It is their
decision; the console says when the text names an organisation their version
leaves out (`policy_notes_view`), and nothing overrules them. A channel's
message is a text of its own (`copy_marks`).

How a name is found. The names of `07` §6 with their aliases, Russian cases
and transliteration ("Meta", "Мета", "Мэта", "компании Meta", "Фейсбук",
"Инста") and the words made of a network's name ("инстаграмный",
"фейсбучный"). The rule is the worst case (`07` §1.2, principle 1): a footnote
too many costs a line, a missing one is the offence. So "ЛГБТ" and "LGBT"
count in any spelling, inside a word too ("антиЛГБТ"); "Мета" counts in any
case, and with a capital even before a hyphen, as "Meta" does -- "Мета-анализ"
opening a sentence gets a footnote too many, which the moderator can now
remove. Only the lower-case prefix of "мета-анализ" and "meta-learning" and
the words that merely begin with the name ("метаданные", "метавселенная",
"Metaculus") do not. The spellings of the review of part 3 of wave 0 --
"МЕТА", "Мэта", "MetaAI", "инстаграмный", "Инсте", "антиЛГБТ" -- are in
`tests/test_policy_marks.py`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

# Moves with any change of `MARKED_ORGANISATIONS`: a wording, a name. Version 3
# dropped the sources' domains (decision 21).
POLICY_MARKS_VERSION = 3

LANGUAGES = ("ru", "en")

# `metadata_json` keys of a moderator's own footnotes, one per edition of a
# material, one footnote per line. Absent -- the service words them from the
# text; present, even empty -- the copies carry exactly these lines.
NOTES_METADATA_KEYS = {"ru": "moderator_policy_notes_ru", "en": "moderator_policy_notes_en"}

# Ceiling of one edition's footnotes. The two of `07` §6 take about 230
# characters; a messenger carries them outside the editor's 700, and a
# Telegram caption has 1024 for everything (`app/surfaces/messenger.py`).
MAX_POLICY_NOTES_CHARS = 600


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
            r"мет(?:а|ы|е|у|ой|ою)(?![-‐‑]\w)",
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


def _joined(texts: Iterable[str | None]) -> str:
    return "\n".join(text for text in texts if text)


def _named(joined: str) -> tuple[MarkedOrganisation, ...]:
    return tuple(
        organisation
        for organisation, cased, uncased in _MATCHERS
        if any(pattern is not None and pattern.search(joined) for pattern in (cased, uncased))
    )


def _due(joined: str, language: str) -> tuple[tuple[MarkedOrganisation, str], ...]:
    """The organisations the text names, each with its footnote in `language`.

    A footnote the text already carries word for word -- typed in by hand, as
    the post of 2026-09-09 may be fixed -- is not due a second time.
    """

    if language not in LANGUAGES:
        raise ValueError(f"unknown language of a copy: {language!r}")
    due = (
        (organisation, organisation.mark_en if language == "en" else organisation.mark_ru)
        for organisation in _named(joined)
    )
    return tuple((organisation, mark) for organisation, mark in due if mark not in joined)


def policy_marks(texts: Iterable[str | None], *, language: str) -> tuple[str, ...]:
    """The footnotes the texts of a copy are due: one per organisation they name.

    In the order of `MARKED_ORGANISATIONS`, worded for `language`, `"ru"` or
    `"en"`.
    """

    return tuple(mark for _organisation, mark in _due(_joined(texts), language))


def material_marks(body: str | None, *, language: str, title: str | None = None) -> tuple[str, ...]:
    """The footnotes the service words for a copy that shows `title` and `body`."""

    return policy_marks((title, body), language=language)


def clean_policy_notes(value: str | None, *, field: str = "policy_notes") -> str | None:
    """A moderator's footnotes as stored: one per line, blank lines and edge spaces dropped.

    `None` -- nothing was sent -- stays `None`; an empty result is a decision
    (no footnotes), not an absence.
    """

    if value is None:
        return None
    cleaned = "\n".join(line.strip() for line in value.splitlines() if line.strip())
    if len(cleaned) > MAX_POLICY_NOTES_CHARS:
        raise ValueError(f"{field} must be at most {MAX_POLICY_NOTES_CHARS} characters")
    return cleaned


def clean_policy_notes_edits(edits: Mapping[str, str | None] | None) -> dict[str, str | None]:
    """The footnote edits of one save, each cleaned (`clean_policy_notes`).

    Keyed by edition: lines to store, or `None` to hand the edition's
    footnotes back to the service. An edition that does not exist is refused.
    """

    cleaned: dict[str, str | None] = {}
    for language, value in (edits or {}).items():
        if language not in NOTES_METADATA_KEYS:
            raise ValueError(f"unknown language of a copy: {language!r}")
        cleaned[language] = clean_policy_notes(value, field=f"policy_notes_{language}")
    return cleaned


def notes_lines(notes: str) -> tuple[str, ...]:
    """The footnotes of a stored version, each a paragraph of its own."""

    return tuple(line.strip() for line in notes.splitlines() if line.strip())


def stored_notes(metadata: Mapping[str, object] | None, language: str) -> str | None:
    """The moderator's footnotes of one edition, or `None` while the service words them."""

    value = (metadata or {}).get(NOTES_METADATA_KEYS[language])
    return None if value is None else str(value)


def edition_marks(
    text: str | None, *, language: str, metadata: Mapping[str, object] | None, title: str | None = None
) -> tuple[str, ...]:
    """The footnotes of a copy of the article itself: the site, the showcase, its pages.

    The moderator's version when there is one -- wholly, an empty one too --
    the service's otherwise. A line the text already carries is not repeated.
    """

    notes = stored_notes(metadata, language)
    if notes is None:
        return material_marks(text, language=language, title=title)
    joined = _joined((title, text))
    return tuple(line for line in notes_lines(notes) if line not in joined)


def copy_marks(
    text: str | None,
    *,
    language: str,
    metadata: Mapping[str, object] | None,
    article: str | None,
    title: str | None = None,
) -> tuple[str, ...]:
    """The footnotes of a channel's copy, whose text may not be the article's.

    A copy whose text names nobody carries none, whatever the article has. One
    that names only organisations the article names carries the moderator's
    version, written for them; one that names somebody else -- a version
    adapted or typed in for the channel -- the service's footnotes of its own
    text, since the moderator's version was not written for it.
    """

    own = material_marks(text, language=language, title=title)
    notes = stored_notes(metadata, language)
    if not own or notes is None:
        return own
    if not set(own) <= set(material_marks(article, language=language)):
        return own
    return edition_marks(text, language=language, metadata=metadata, title=title)


def apply_policy_notes(
    metadata: dict[str, str], edits: Mapping[str, str | None], texts: Mapping[str, str | None]
) -> bool:
    """Save a moderator's footnotes into `metadata`; whether anything changed.

    `edits` holds the editions the moderator touched: their cleaned lines, or
    `None` to hand the footnotes back to the service. Lines equal to what the
    service words for the edition's text in `texts` are the service's, not a
    decision, so they stay automatic and keep following the text.
    """

    changed = False
    for language, value in edits.items():
        key = NOTES_METADATA_KEYS[language]
        before = metadata.get(key)
        if value is None or value == "\n".join(material_marks(texts.get(language), language=language)):
            metadata.pop(key, None)
        else:
            metadata[key] = value
        changed = changed or metadata.get(key) != before
    return changed


def notes_view(text: str | None, *, language: str, metadata: Mapping[str, object] | None) -> dict[str, object]:
    """One edition's footnotes as the edit form shows them.

    `text` -- the lines the field holds, one per footnote; `automatic` -- the
    service's for the stored text; `manual` -- whether the moderator's version
    is in force; `missing` -- the service's footnotes on organisations the text
    names and the moderator's version does not.
    """

    joined = text or ""
    automatic = material_marks(joined, language=language)
    notes = stored_notes(metadata, language)
    if notes is None:
        return {"text": "\n".join(automatic), "automatic": "\n".join(automatic), "manual": False, "missing": []}
    covered = set(_named(notes))
    missing = [mark for organisation, mark in _due(joined, language) if organisation not in covered]
    return {"text": "\n".join(notes_lines(notes)), "automatic": "\n".join(automatic), "manual": True, "missing": missing}


def policy_notes_view(
    body_ru: str | None, body_en: str | None, metadata: Mapping[str, object] | None
) -> dict[str, dict[str, object]]:
    """Both editions' footnotes, for the edit form (`notes_view`)."""

    return {
        "ru": notes_view(body_ru, language="ru", metadata=metadata),
        "en": notes_view(body_en, language="en", metadata=metadata),
    }


def with_marks(text: str | None, marks: Sequence[str]) -> str | None:
    """`text` with the footnotes as its closing paragraphs; `text` itself when there are none.

    An empty edition stays empty: the page falls back to the other language,
    which carries its own footnotes.
    """

    if not marks or not text or not text.strip():
        return text
    return text.rstrip() + "\n\n" + "\n\n".join(marks)
