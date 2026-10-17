"""How the gates read past a disguise: transliteration, digits for letters, look-alike letters (step DS-1.4).

The dictionaries' normal form (`app.discovery.policy.terms.normalize`) already
reads case, «ё», zero-width characters, the soft hyphen and a Latin «а» inside a
Cyrillic word. What it leaves to the gates -- its docstring says so -- is a word
written in another script altogether: «skachat» for «скачать», «нарк0тик» with a
zero, «mаnifesto» with a Cyrillic «а». A query that gate Q3 checks is folded
here, and so is every term and name it is checked against, into skeletons:

- a digit inside a word is a letter it stands for -- in a Cyrillic word «0» is
  «о», «3» «з» or «е», «4» «ч» or «а», «6» «б»; in a Latin one «0» is «o», «1» «i»
  or «l», «3» «e» or «z», «4» «a» or «ch», «5» «s», «6» and «8» «b», «7» «t». A
  digit that can be two letters gives two skeletons, and a word matches by any
  of them. A number on its own stays a number;
- Greek look-alikes are the Latin letters they look like;
- Cyrillic is written in Latin letters by one fixed table, and the Latin
  spellings of one sound are made one: «kh» of a «х», «ts» of a «ц», «shch» and
  «sch» of a «щ», «y», «j» and «i» of a «й» or an «ы», «w» of a «в», «x» of a «кс»;
- a letter doubled is a letter once.

A skeleton is a key, not a word: «text» and «текст» do not meet, and they need
not -- the dictionaries list both. It errs on the side of a match: a false one
costs a query held back in `enforce` -- which is why GNews runs in `log` first
and goes to `enforce` only after a dry run (R-D19) -- and a missed one costs a
request the policy promised never to send.

A term of the catalogue folds the same way, and a stem («скачивани*») stays a
stem. A name of the registers is not a term: its words are declined in a
query («книга Вымышленного союза»), so a Cyrillic word of it matches by its
first letters -- all but the last two from six letters on, all but the last one
at four or five. A name of one word declines from six letters only: a short one
would match half the language by its stem. That is the gates' reading, which
errs on the side of a match; a footnote reads a name its own way
(`app.discovery.policy.mentions`): a name of one word by the forms of its
declension alone, never by a stem.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache

from app.discovery.policy.terms import normalize

_CYRILLIC = re.compile(
    "[\N{CYRILLIC SMALL LETTER A}-\N{CYRILLIC SMALL LETTER YA}\N{CYRILLIC SMALL LETTER IO}"
    "\N{CYRILLIC SMALL LETTER BYELORUSSIAN-UKRAINIAN I}\N{CYRILLIC SMALL LETTER YI}"
    "\N{CYRILLIC SMALL LETTER UKRAINIAN IE}\N{CYRILLIC SMALL LETTER GHE WITH UPTURN}"
    "\N{CYRILLIC SMALL LETTER SHORT U}]"
)
_LETTERS = re.compile(r"[^\W\d_]")

_DIGITS_IN_CYRILLIC = {
    "0": ("\N{CYRILLIC SMALL LETTER O}",),
    "3": ("\N{CYRILLIC SMALL LETTER ZE}", "\N{CYRILLIC SMALL LETTER IE}"),
    "4": ("\N{CYRILLIC SMALL LETTER CHE}", "\N{CYRILLIC SMALL LETTER A}"),
    "6": ("\N{CYRILLIC SMALL LETTER BE}",),
}
_DIGITS_IN_LATIN = {
    "0": ("o",),
    "1": ("i", "l"),
    "3": ("e", "z"),
    "4": ("a", "ch"),
    "5": ("s",),
    "6": ("b",),
    "7": ("t",),
    "8": ("b",),
}
# A word of many ambiguous digits is a number with letters, not a disguise;
# its first skeletons are enough.
MAX_SPELLINGS = 16

_GREEK = str.maketrans(
    {
        "\N{GREEK SMALL LETTER ALPHA}": "a",
        "\N{GREEK SMALL LETTER BETA}": "b",
        "\N{GREEK SMALL LETTER EPSILON}": "e",
        "\N{GREEK SMALL LETTER ETA}": "n",
        "\N{GREEK SMALL LETTER IOTA}": "i",
        "\N{GREEK SMALL LETTER KAPPA}": "k",
        "\N{GREEK SMALL LETTER MU}": "m",
        "\N{GREEK SMALL LETTER NU}": "v",
        "\N{GREEK SMALL LETTER OMICRON}": "o",
        "\N{GREEK SMALL LETTER RHO}": "p",
        "\N{GREEK SMALL LETTER TAU}": "t",
        "\N{GREEK SMALL LETTER UPSILON}": "u",
        "\N{GREEK SMALL LETTER CHI}": "x",
    }
)

_CYRILLIC_TO_LATIN = str.maketrans(
    {
        "\N{CYRILLIC SMALL LETTER A}": "a",
        "\N{CYRILLIC SMALL LETTER BE}": "b",
        "\N{CYRILLIC SMALL LETTER VE}": "v",
        "\N{CYRILLIC SMALL LETTER GHE}": "g",
        "\N{CYRILLIC SMALL LETTER DE}": "d",
        "\N{CYRILLIC SMALL LETTER IE}": "e",
        "\N{CYRILLIC SMALL LETTER IO}": "e",
        "\N{CYRILLIC SMALL LETTER ZHE}": "zh",
        "\N{CYRILLIC SMALL LETTER ZE}": "z",
        "\N{CYRILLIC SMALL LETTER I}": "i",
        "\N{CYRILLIC SMALL LETTER SHORT I}": "i",
        "\N{CYRILLIC SMALL LETTER KA}": "k",
        "\N{CYRILLIC SMALL LETTER EL}": "l",
        "\N{CYRILLIC SMALL LETTER EM}": "m",
        "\N{CYRILLIC SMALL LETTER EN}": "n",
        "\N{CYRILLIC SMALL LETTER O}": "o",
        "\N{CYRILLIC SMALL LETTER PE}": "p",
        "\N{CYRILLIC SMALL LETTER ER}": "r",
        "\N{CYRILLIC SMALL LETTER ES}": "s",
        "\N{CYRILLIC SMALL LETTER TE}": "t",
        "\N{CYRILLIC SMALL LETTER U}": "u",
        "\N{CYRILLIC SMALL LETTER EF}": "f",
        "\N{CYRILLIC SMALL LETTER HA}": "h",
        "\N{CYRILLIC SMALL LETTER TSE}": "c",
        "\N{CYRILLIC SMALL LETTER CHE}": "ch",
        "\N{CYRILLIC SMALL LETTER SHA}": "sh",
        "\N{CYRILLIC SMALL LETTER SHCHA}": "sh",
        "\N{CYRILLIC SMALL LETTER HARD SIGN}": "",
        "\N{CYRILLIC SMALL LETTER YERU}": "i",
        "\N{CYRILLIC SMALL LETTER SOFT SIGN}": "",
        "\N{CYRILLIC SMALL LETTER E}": "e",
        "\N{CYRILLIC SMALL LETTER YU}": "iu",
        "\N{CYRILLIC SMALL LETTER YA}": "ia",
        "\N{CYRILLIC SMALL LETTER BYELORUSSIAN-UKRAINIAN I}": "i",
        "\N{CYRILLIC SMALL LETTER YI}": "i",
        "\N{CYRILLIC SMALL LETTER UKRAINIAN IE}": "e",
        "\N{CYRILLIC SMALL LETTER GHE WITH UPTURN}": "g",
        "\N{CYRILLIC SMALL LETTER SHORT U}": "u",
    }
)

# The Latin spellings of one sound, longest first: what the table above writes
# for a Cyrillic letter, and what a hand writes for it.
_SPELLINGS = (
    ("shch", "sh"),
    ("sch", "sh"),
    ("tch", "ch"),
    ("kh", "h"),
    ("ts", "c"),
    ("tz", "c"),
    ("ph", "f"),
    ("ck", "k"),
    ("x", "ks"),
    ("w", "v"),
    ("q", "k"),
    ("j", "i"),
    ("y", "i"),
)
_SPELLING = re.compile("|".join(re.escape(spelling) for spelling, _ in _SPELLINGS))
_SPELLED = dict(_SPELLINGS)
_DOUBLED = re.compile(r"(.)\1+")


def _reduce(word: str) -> str:
    value = word.translate(_GREEK).translate(_CYRILLIC_TO_LATIN)
    value = _SPELLING.sub(lambda match: _SPELLED[match.group(0)], value)
    return _DOUBLED.sub(r"\1", value)


@lru_cache(maxsize=65536)
def skeletons(word: str) -> tuple[str, ...]:
    """The keys of one word of the normal form: one, or more where a digit stands for two letters."""

    if not _LETTERS.search(word):
        return (word,)
    table = _DIGITS_IN_CYRILLIC if _CYRILLIC.search(word) else _DIGITS_IN_LATIN
    spellings = [""]
    for char in word:
        options = table.get(char, (char,))
        spellings = [spelling + option for spelling in spellings for option in options][:MAX_SPELLINGS]
    return tuple(dict.fromkeys(_reduce(spelling) for spelling in spellings))


def skeleton(word: str) -> str:
    """The first key of a word: what a term or a name -- written plainly -- is filed under."""

    return skeletons(word)[0]


Word = tuple[str, ...]  # the skeletons of one word of a text
Segment = tuple[Word, ...]


def fold(text: str) -> tuple[Segment, ...]:
    """A text as the gates read it: the segments of the normal form, each word its skeletons."""

    return tuple(tuple(skeletons(word) for word in segment) for segment in normalize(text))


Part = tuple[str, bool]  # (skeleton, matches as a prefix)


@dataclass(frozen=True, slots=True)
class Pattern:
    """A term or a name, folded: what it is called, and its words as the gates compare them."""

    label: str
    words: tuple[Part, ...]

    @property
    def key(self) -> str:
        """The first letters of its first word: the bucket a compiled set files it under."""

        return self.words[0][0][:3]


@lru_cache(maxsize=65536)
def term_pattern(term: str) -> Pattern | None:
    """A dictionary term of the catalogue's grammar: words and `stem*`, one space apart."""

    words = [(skeleton(word[:-1]), True) if word.endswith("*") else (skeleton(word), False) for word in term.split(" ")]
    words = [part for part in words if part[0]]
    return Pattern(term, tuple(words)) if words else None


@lru_cache(maxsize=65536)
def name_pattern(normalized: str, label: str = "") -> Pattern | None:
    """A name of the registers in its normal form, its Cyrillic words declining."""

    raw = [word for word in normalized.split(" ") if word]
    words = []
    for word in raw:
        cyrillic = _CYRILLIC.search(word) is not None
        if cyrillic and len(word) >= 6:
            words.append((skeleton(word[:-2]), True))
        elif cyrillic and len(word) >= 4 and len(raw) > 1:
            words.append((skeleton(word[:-1]), True))
        else:
            words.append((skeleton(word), False))
    return Pattern(label or normalized, tuple(words)) if words else None


Span = tuple[int, int, int]  # segment, first word, word after the last


def _matches(word: Word, part: Part) -> bool:
    text, prefix = part
    return any(key.startswith(text) if prefix else key == text for key in word)


def spans(segments: tuple[Segment, ...], pattern: Pattern) -> list[Span]:
    found = []
    width = len(pattern.words)
    for index, segment in enumerate(segments):
        for start in range(len(segment) - width + 1):
            if all(_matches(segment[start + offset], pattern.words[offset]) for offset in range(width)):
                found.append((index, start, start + width))
    return found


class PatternSet:
    """Patterns filed by the first letters of their first word, so a text meets only its candidates."""

    def __init__(self, patterns: Iterable[Pattern]) -> None:
        self._buckets: dict[str, list[Pattern]] = {}
        self._short: list[Pattern] = []
        for pattern in patterns:
            if len(pattern.words[0][0]) < 3:
                self._short.append(pattern)
            else:
                self._buckets.setdefault(pattern.key, []).append(pattern)
        self.size = sum(len(bucket) for bucket in self._buckets.values()) + len(self._short)

    def found(self, segments: tuple[Segment, ...]) -> list[tuple[Pattern, Span]]:
        """Every match in the text, pattern by pattern."""

        keys = {key[:3] for segment in segments for word in segment for key in word}
        candidates = [pattern for key in keys for pattern in self._buckets.get(key, ())] + self._short
        result = []
        for pattern in dict.fromkeys(candidates):
            result.extend((pattern, span) for span in spans(segments, pattern))
        return result


def gap(left: Span, right: Span) -> int | None:
    """Words strictly between two matches in one segment; `None` if they overlap or lie in two."""

    if left[0] != right[0]:
        return None
    if left[2] <= right[1]:
        return right[1] - left[2]
    if right[2] <= left[1]:
        return left[1] - right[2]
    return None
