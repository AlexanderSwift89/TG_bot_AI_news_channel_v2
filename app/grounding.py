"""Whether a model's sentence stands in the day's sources: the checks the vetoes share.

Model output read from untrusted sources is held to them by Python before
anyone reads it. The knowledge sheet (`app/knowledge.py`,
`post-knowledge-sheet-v1`) keeps a fact only if its figures, quotes and Latin
names stand in its source, and an explanation only if it names nothing; the
fact-checker's `background` claims obey the same rule
(`app/editorial_chain.py`).

What counts:
- a figure is compared by value, so «50 тыс.», «50 000», «50,000» and «50k»
  are one number (`post-thesis-analysis-v1`);
- a quote is text in «», "" or “”;
- a name is a Latin word with a capital or a digit inside, or a capitalised
  word after the first of a sentence; short all-capital acronyms (LLM, RAG,
  API, GPU) explain rather than name.

Pure: no network, no settings.
"""

from __future__ import annotations

import re

_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_DIGIT_GROUP_SPACE = re.compile(r"(?<=\d)[\s  ](?=\d{3}\b)")
_QUOTED = re.compile(r"«([^»]{2,})»|\"([^\"]{2,})\"|“([^”]{2,})”")
# Inner dots belong to the name (Node.js), a sentence's full stop does not.
_LATIN_WORD = re.compile(r"[A-Za-z][A-Za-z0-9\-+]*(?:\.[A-Za-z0-9]+)*")
_WORD = re.compile(r"[^\W\d_][\w\-+]*", re.UNICODE)
_SENTENCE_BREAK = re.compile(r"(?<=[.!?…])\s+")
# Acronyms a sentence may explain without naming anyone: LLM, RAG, API, GPU.
_ACRONYM_MAX = 5


def clean_text(text: object) -> str:
    """The text with fence marks and hidden characters removed, on one line."""

    # Imported here: `app.prompts` imports the prompt modules, one of which
    # renders the knowledge sheet, and a module-level import would make the two
    # wait for each other.
    from app.prompts.data import clean

    return " ".join(clean(str(text or "")).split())


def clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0].rstrip(",;:—- ")
    return f"{cut}…"


# A number with the word of its scale after it: «50 тыс.», «1,5 млрд», «$1.5 billion», «70B».
_SCALED_NUMBER = re.compile(r"(\d+(?:[.,]\d+)?)\s*([^\W\d_]+)?", re.UNICODE)
# An English thousands separator: a comma before exactly three digits («50,000»);
# a Russian decimal comma («1,5») has fewer.
_THOUSANDS_COMMA = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
_SCALES: tuple[tuple[re.Pattern[str], float], ...] = (
    (re.compile(r"^(?:тыс|тысяч|thousand|k$)", re.IGNORECASE), 1e3),
    (re.compile(r"^(?:млн|миллион|million|mln$|m$)", re.IGNORECASE), 1e6),
    (re.compile(r"^(?:млрд|миллиард|billion|bn$|b$)", re.IGNORECASE), 1e9),
    (re.compile(r"^(?:трлн|триллион|trillion|tn$)", re.IGNORECASE), 1e12),
)


def numbers(text: str) -> set[str]:
    """The values a text states, so «50 тыс.», «50 000», «50,000» and «50k» are one number.

    Compared by value (`post-thesis-analysis-v1`): the veto used to compare
    digits as written, and a fact that said «50 тыс.» of a source that said
    «50 000» was dropped as invented.
    """

    joined = _THOUSANDS_COMMA.sub("", _DIGIT_GROUP_SPACE.sub("", text))
    values: set[str] = set()
    for match in _SCALED_NUMBER.finditer(joined):
        value = float(match.group(1).replace(",", "."))
        word = match.group(2) or ""
        factor = next((scale for pattern, scale in _SCALES if pattern.match(word)), 1.0)
        values.add(f"{value * factor:g}")
    return values


def quotes(text: str) -> list[str]:
    return [next(group for group in match.groups() if group) for match in _QUOTED.finditer(text)]


def is_acronym(word: str) -> bool:
    letters = word.replace("-", "")
    return letters.isupper() and letters.isalpha() and len(letters) <= _ACRONYM_MAX


def named_latin(text: str) -> list[str]:
    """Latin words that name something: a capital or a digit inside, acronyms aside."""

    return [
        word
        for word in _LATIN_WORD.findall(text)
        if not is_acronym(word) and (any(ch.isupper() for ch in word) or any(ch.isdigit() for ch in word))
    ]


def names_something(text: str) -> bool:
    """Whether a sentence states rather than explains: a figure, a quote or a name.

    A name is a capitalised word after the first one (Cyrillic or Latin) or a
    Latin word with a capital or a digit; short all-capital acronyms do not
    count. The fact-checker's `background` claims are held to the same rule.
    """

    if _NUMBER.search(text) or quotes(text):
        return True
    if named_latin(text):
        return True
    # The first word of each sentence is capitalised by grammar, not by name.
    for sentence in _SENTENCE_BREAK.split(text):
        words = _WORD.findall(sentence)
        if any(word[:1].isupper() and not is_acronym(word) for word in words[1:]):
            return True
    return False


def fact_holds(fact: str, source_text: str) -> bool:
    """Every figure, quote and Latin name of a fact stands in its source."""

    source_lower = source_text.lower()
    if not numbers(fact) <= numbers(source_text):
        return False
    if any(quote.lower() not in source_lower for quote in quotes(fact)):
        return False
    return all(word.lower() in source_lower for word in named_latin(fact))


def grounded(text: str, sources_text: str) -> bool:
    """Every figure, quote and name of a sentence stands somewhere in the day's sources.

    The thesis is checked this way rather than refused for naming anything
    (`post-thesis-analysis-v1`): it goes to the author alone, and a thesis
    about the day's news names the day's companies -- refused for that, the
    sheet lost its thesis almost every time. Latin names are matched by
    spelling (`fact_holds`); a capitalised Cyrillic word after the first of
    a sentence, by its stem, so «Сбера» finds «Сбер».
    """

    if not fact_holds(text, sources_text):
        return False
    lower = sources_text.lower()
    for sentence in _SENTENCE_BREAK.split(text):
        for word in _WORD.findall(sentence)[1:]:
            if not word[:1].isupper() or is_acronym(word) or not ("А" <= word[:1] <= "Я" or word[:1] == "Ё"):
                continue
            if word.lower()[: max(4, len(word) - 2)] not in lower:
                return False
    return True
