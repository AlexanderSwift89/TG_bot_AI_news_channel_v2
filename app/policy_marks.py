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
and transliteration ("Meta", "Мета", "компании Meta", "Фейсбук"), and a source
link by its domain, a subdomain included. The rule is the worst case (`07`
§1.2, principle 1): a footnote too many costs a line, a missing one is the
offence. So "ЛГБТ" and "LGBT" in any spelling count as the movement, and
"Meta" counts even before a hyphen; only the lower-case "meta-" of
"meta-analysis" and the words that merely begin with it do not.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

# Moves with any change of `MARKED_ORGANISATIONS`: a wording, a name, a domain.
POLICY_MARKS_VERSION = 1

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
        names=(r"Meta", r"META", r"Мет(?:а|ы|е|у|ой|ою)"),
        names_any_case=(
            r"facebook",
            r"ф[еэ]йсбук(?:а|у|ом|е)?",
            r"instagram",
            r"инстаграмм?(?:а|у|ом|е)?",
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
        # The abbreviation in any spelling -- "ЛГБТ-сообщество", "LGBTQ+" --
        # and with it the full name of the movement.
        names_any_case=(r"ЛГБТ\w*", r"LGBT\w*"),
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


def _host(url: object) -> str:
    try:
        host = urlsplit(str(url or "").strip()).hostname or ""
    except ValueError:
        return ""
    return host.lower().rstrip(".")


def _on_domain(host: str, domains: tuple[str, ...]) -> bool:
    return any(host == domain or host.endswith(f".{domain}") for domain in domains)


def policy_marks(
    texts: Iterable[str | None], *, language: str, urls: Iterable[object] = ()
) -> tuple[str, ...]:
    """The footnotes of a copy: one per organisation its texts or links name.

    In the order of `MARKED_ORGANISATIONS`, worded for `language`, `"ru"` or
    `"en"`. `urls` are the addresses the copy links to. A footnote the texts
    already carry word for word -- typed in by hand, as the post of 2026-09-09
    may be fixed -- is not added a second time.
    """

    if language not in LANGUAGES:
        raise ValueError(f"unknown language of a copy: {language!r}")
    joined = "\n".join(text for text in texts if text)
    hosts = [host for host in map(_host, urls) if host]
    marks: list[str] = []
    for organisation, cased, uncased in _MATCHERS:
        mark = organisation.mark_en if language == "en" else organisation.mark_ru
        if mark in joined:
            continue
        named = any(pattern is not None and pattern.search(joined) for pattern in (cased, uncased))
        if named or any(_on_domain(host, organisation.domains) for host in hosts):
            marks.append(mark)
    return tuple(marks)


def material_marks(
    body: str | None,
    source_links: Sequence[object] = (),
    *,
    language: str,
    title: str | None = None,
) -> tuple[str, ...]:
    """The footnotes of a copy that shows `title`, `body` and `source_links`.

    A source counts by its headlines -- the original and the English one, as
    either edition may show them -- and by its address. A link stored as a
    bare URL is its own headline.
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
    return policy_marks(texts, language=language, urls=urls)


def with_marks(text: str | None, marks: Sequence[str]) -> str | None:
    """`text` with the footnotes as its closing paragraphs; `text` itself when there are none.

    An empty edition stays empty: the page falls back to the other language,
    which carries its own footnotes.
    """

    if not marks or not text or not text.strip():
        return text
    return text.rstrip() + "\n\n" + "\n\n".join(marks)
