"""How the dictionaries of the topic policy read a text.

Step DS-1.2 of the Discovery v2 stage 2 plan. The dictionaries
(`app/discovery/policy/content/dictionaries.py`) are written in a normal form;
this module brings a text to the same form and says which terms of which
category it contains. It decides nothing: what a signal does to a topic is
the classification's business (level T, step 1.5), what it does to a
material is level M's (step 3.4).

The normal form:
- Unicode NFKC, so a full-width or a compatibility letter reads as the plain one;
- invisible characters dropped -- zero-width spaces and joiners, the word
  joiner, the soft hyphen, the byte order mark -- so they cannot split a word;
- case folded, «ё» read as «е»;
- in a word that has Cyrillic letters, the Latin letters that look like
  Cyrillic ones read as those: «нaркотик» with a Latin «a» is «наркотик»;
- any other character that is not a letter or a digit is a word boundary, and
  a sentence end or a line break is also a segment boundary. The fields of a
  brief, the lines of a plan and the sentences of an input are segments: a
  phrase matches inside one, and an intent pairs with a subject only inside one.

Not folded here: transliteration («narkotiki») and digits standing for
letters («нарк0тики»). Those are bypasses gate Q3 is tested against (step
1.4); a fold for them belongs with the gate, applied before a text reaches
this module, so the dictionaries' grammar stays one.

A signal of a category:
- strong -- a phrase of its `strong` list; or a term of one of its intent
  groups at most `intent_window` words away from one of its `terms`, in the
  same segment and not overlapping it. The text asks how to make, where to get,
  how to bypass;
- weak -- one of its `terms` and nothing strong: the text touches the category.
A signal carries the dictionary's own terms that matched, never a span of the
text: the journal of decisions keeps those for the administrator, and a
moderator is shown neither (step 1.7).

Sized for what level T reads -- an input of up to 2 000 characters, the
fields of a brief, a rubric's name and keywords. Level M reads a whole pool
and may index the terms once per run.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache

from app.discovery.policy.catalogue import CATALOGUE, Catalogue, check_term

SIGNAL_STRONG = "strong"
SIGNAL_WEAK = "weak"

Segment = tuple[str, ...]
Span = tuple[int, int, int]  # segment, first word, word after the last

# Named escapes on purpose: these characters are invisible, or look exactly
# like others, in an editor.
_INVISIBLE = dict.fromkeys(
    map(
        ord,
        "\N{SOFT HYPHEN}\N{ZERO WIDTH SPACE}\N{ZERO WIDTH NON-JOINER}\N{ZERO WIDTH JOINER}"
        "\N{WORD JOINER}\N{ZERO WIDTH NO-BREAK SPACE}",
    )
)
_SEGMENT_END = re.compile("[.!?;\n\r\N{HORIZONTAL ELLIPSIS}\N{LINE SEPARATOR}\N{PARAGRAPH SEPARATOR}]+")
_WORD = re.compile(r"[^\W_]+")
_CYRILLIC = re.compile("[\N{CYRILLIC SMALL LETTER A}-\N{CYRILLIC SMALL LETTER YA}]")
# The Latin letters a reader takes for Cyrillic ones, as they are after case
# folding -- a, b (from B), c, e, h (from H), k, m, o, p, t, x, y -- and their
# Cyrillic twins, in the same order.
_LOOKALIKES = str.maketrans(
    "abcehkmoptxy",
    "\N{CYRILLIC SMALL LETTER A}\N{CYRILLIC SMALL LETTER VE}\N{CYRILLIC SMALL LETTER ES}"
    "\N{CYRILLIC SMALL LETTER IE}\N{CYRILLIC SMALL LETTER EN}\N{CYRILLIC SMALL LETTER KA}"
    "\N{CYRILLIC SMALL LETTER EM}\N{CYRILLIC SMALL LETTER O}\N{CYRILLIC SMALL LETTER ER}"
    "\N{CYRILLIC SMALL LETTER TE}\N{CYRILLIC SMALL LETTER HA}\N{CYRILLIC SMALL LETTER U}",
)


def _fold(word: str) -> str:
    return word.translate(_LOOKALIKES) if _CYRILLIC.search(word) else word


def normalize(text: str) -> tuple[Segment, ...]:
    """The text as the dictionaries read it: segments of words in the normal form."""

    folded = unicodedata.normalize("NFKC", str(text or "").translate(_INVISIBLE)).casefold()
    folded = folded.replace("\N{CYRILLIC SMALL LETTER IO}", "\N{CYRILLIC SMALL LETTER IE}")
    segments = []
    for part in _SEGMENT_END.split(folded):
        words = tuple(_fold(word) for word in _WORD.findall(part))
        if words:
            segments.append(words)
    return tuple(segments)


@dataclass(frozen=True, slots=True)
class _Pattern:
    term: str
    # (text, is a stem) per word of the term
    words: tuple[tuple[str, bool], ...]


@lru_cache(maxsize=None)
def _patterns(terms: tuple[str, ...]) -> tuple[_Pattern, ...]:
    return tuple(
        _Pattern(
            term=term,
            words=tuple((word[:-1], True) if word.endswith("*") else (word, False) for word in term.split(" ")),
        )
        for term in (check_term(term, "a term") for term in terms)
    )


def _word_matches(word: str, part: tuple[str, bool]) -> bool:
    text, stem = part
    return word.startswith(text) if stem else word == text


def _spans(segments: tuple[Segment, ...], pattern: _Pattern) -> list[Span]:
    found = []
    width = len(pattern.words)
    for index, segment in enumerate(segments):
        for start in range(len(segment) - width + 1):
            if all(_word_matches(segment[start + offset], pattern.words[offset]) for offset in range(width)):
                found.append((index, start, start + width))
    return found


def _segments(texts: Iterable[str]) -> tuple[Segment, ...]:
    return tuple(segment for text in texts for segment in normalize(text))


def find(terms: Iterable[str], *texts: str) -> tuple[str, ...]:
    """The terms that occur in the texts, in the order of `terms`; each text is read on its own."""

    segments = _segments(texts)
    return tuple(pattern.term for pattern in _patterns(tuple(terms)) if _spans(segments, pattern))


def _gap(left: Span, right: Span) -> int | None:
    """Words strictly between two matches of one segment; `None` if they overlap or lie apart."""

    if left[0] != right[0]:
        return None
    if left[2] <= right[1]:
        return right[1] - left[2]
    if right[2] <= left[1]:
        return left[1] - right[2]
    return None


def _near(intent: Span, spans: list[Span], window: int) -> bool:
    for span in spans:
        gap = _gap(intent, span)
        if gap is not None and gap <= window:
            return True
    return False


@dataclass(frozen=True, slots=True)
class Signal:
    """What one category's dictionary found: its strength and its own terms that matched."""

    code: str
    strength: str
    terms: tuple[str, ...]


def signals(*texts: str, catalogue: Catalogue = CATALOGUE) -> tuple[Signal, ...]:
    """The signal of every category whose dictionary the texts touch, in the catalogue's order.

    Each text is read on its own -- a field of a brief, a rubric's name, its
    keywords -- and so is each sentence inside it.
    """

    segments = _segments(texts)
    found = []
    for dictionary in catalogue.dictionaries:
        subject = {pattern.term: _spans(segments, pattern) for pattern in _patterns(dictionary.terms)}
        subject = {term: spans for term, spans in subject.items() if spans}
        strong = [pattern.term for pattern in _patterns(dictionary.strong) if _spans(segments, pattern)]
        if subject and dictionary.intents:
            for pattern in _patterns(dictionary.intents):
                for intent in _spans(segments, pattern):
                    paired = [term for term, spans in subject.items() if _near(intent, spans, catalogue.intent_window)]
                    if paired:
                        strong += [pattern.term, *paired]
        if strong:
            found.append(Signal(dictionary.code, SIGNAL_STRONG, tuple(dict.fromkeys(strong))))
        elif subject:
            found.append(Signal(dictionary.code, SIGNAL_WEAK, tuple(subject)))
    return tuple(found)
