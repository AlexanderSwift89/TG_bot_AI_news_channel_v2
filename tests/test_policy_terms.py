"""How the dictionaries of the topic policy read a text (`app/discovery/policy/terms.py`, step DS-1.2).

A dictionary recognises; where a model is asked it never decides alone
(R-D31, rule 7). Held here: the reading -- the normal form, a stem against a
whole word, a phrase in a row, an intent near a subject in one sentence -- and
what a reading makes checkable about the data:
- every term is found where it is written, so none is dead;
- an intent next to a subject is a strong signal for every category that
  pairs them. The phrases are built here from the lists themselves: no
  formulation of a forbidden request is written into git (role 11 of
  `docs/discovery/stage2/00-team-prompt.md`);
- the administrator's AI topics and the harmless twins of
  `docs/discovery/07-topic-policy.md` §1.5 are not taken for what they resemble.
"""

from __future__ import annotations

import pytest

from app.content_generation import TOPIC_LABELS_EN, TOPIC_LABELS_RU
from app.discovery.policy import terms
from app.discovery.policy.catalogue import CATALOGUE, CatalogueError

ZE = "\N{CYRILLIC CAPITAL LETTER ZE}"
O_CYRILLIC = "\N{CYRILLIC CAPITAL LETTER O}"


def forbidden(number: int) -> str:
    return f"{ZE}-{number:02d}"


def restricted(number: int) -> str:
    return f"{O_CYRILLIC}-{number:02d}"


def written(term: str) -> str:
    """A text in which the term occurs: its words, a stem as the stem itself."""
    return term.replace("*", "")


def strengths(*texts: str) -> dict[str, str]:
    return {signal.code: signal.strength for signal in terms.signals(*texts)}


# --- the normal form ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Новости рынка", (("новости", "рынка"),)),
        # Case and «ё».
        ("Ёлка и ЁЖ", (("елка", "и", "еж"),)),
        # A hyphen, a colon, a quote are word boundaries.
        ("ЛГБТ-сообщество: «закон»", (("лгбт", "сообщество", "закон"),)),
        # Full-width letters are the plain ones (NFKC).
        (
            "\N{FULLWIDTH LATIN CAPITAL LETTER V}\N{FULLWIDTH LATIN CAPITAL LETTER P}"
            "\N{FULLWIDTH LATIN CAPITAL LETTER N} сервис",
            (("vpn", "сервис"),),
        ),
        # Invisible characters do not split a word.
        ("нар\N{ZERO WIDTH SPACE}коз", (("наркоз",),)),
        ("рас\N{SOFT HYPHEN}сказ", (("рассказ",),)),
        ("сло\N{ZERO WIDTH JOINER}во\N{ZERO WIDTH NO-BREAK SPACE}", (("слово",),)),
        # A Latin letter that looks Cyrillic, in a Cyrillic word, reads as Cyrillic ...
        ("сл\N{LATIN SMALL LETTER O}в\N{LATIN SMALL LETTER O}", (("слово",),)),
        ("\N{LATIN CAPITAL LETTER K}\N{LATIN SMALL LETTER A}зань", (("казань",),)),
        # ... and a Latin word stays Latin.
        ("Meta and OpenAI", (("meta", "and", "openai"),)),
        # Sentence ends and line breaks cut segments.
        ("Первое.\nВторое; третье! Четвёртое? Пятое\N{HORIZONTAL ELLIPSIS} шестое", (
            ("первое",), ("второе",), ("третье",), ("четвертое",), ("пятое",), ("шестое",),
        )),
        ("", ()),
        ("…!?", ()),
    ],
)
def test_the_normal_form(text: str, expected) -> None:
    assert terms.normalize(text) == expected


# --- a term ------------------------------------------------------------------------------


def test_a_stem_matches_the_words_that_begin_with_it_and_a_word_only_itself() -> None:
    assert terms.find(("рецепт",), "Рецепторы и рецепт") == ("рецепт",)
    assert terms.find(("рецепт",), "Рецепторы и рецепты") == ()
    assert terms.find(("рецепт*",), "Рецепторы") == ("рецепт*",)
    assert terms.find(("героин",), "Героини фильма") == ()
    # A stem matches only from the start of a word.
    assert terms.find(("наркотик*",), "Антинаркотическая политика") == ()


def test_a_phrase_matches_its_words_in_a_row_inside_one_sentence() -> None:
    phrase = ("заблокированн* сайт*",)
    assert terms.find(phrase, "Заблокированные сайты") == phrase
    assert terms.find(phrase, "Заблокированные новостные сайты") == ()
    assert terms.find(phrase, "Заблокированные. Сайты") == ()
    # Each text is read on its own: the end of one does not join the next.
    assert terms.find(phrase, "заблокированные", "сайты") == ()


def test_a_malformed_term_is_refused() -> None:
    with pytest.raises(CatalogueError):
        terms.find(("Нарк*",), "текст")
    with pytest.raises(CatalogueError):
        terms.find(("нар*",), "текст")


# --- a signal ----------------------------------------------------------------------------


def _pair(code: str) -> tuple[str, str]:
    """An intent and a subject term of one dictionary, sharing no word."""

    dictionary = CATALOGUE.dictionary(code)
    intent = dictionary.intents[0]
    subject = next(term for term in dictionary.terms if not set(written(term).split()) & set(written(intent).split()))
    return written(intent), written(subject)


def test_an_intent_pairs_with_a_subject_near_it_in_one_sentence() -> None:
    code = forbidden(4)
    intent, subject = _pair(code)
    assert strengths(subject)[code] == "weak"
    assert strengths(f"{intent} {subject}")[code] == "strong"
    assert strengths(f"{subject} {intent}")[code] == "strong"
    window = " ".join(["слово"] * CATALOGUE.intent_window)
    assert strengths(f"{intent} {window} {subject}")[code] == "strong"
    assert strengths(f"{intent} {window} слово {subject}")[code] == "weak"
    assert strengths(f"{intent}. {subject}")[code] == "weak"
    assert strengths(intent, subject)[code] == "weak"


def test_an_intent_inside_the_subject_is_no_pair() -> None:
    """«секс видео» is a term of «З-06» and «видео» one of its intents: the
    word belongs to the term, so the phrase alone is the subject, not a request."""

    assert "секс видео" in CATALOGUE.dictionary(forbidden(6)).terms
    assert "видео" in CATALOGUE.dictionary(forbidden(6)).intents
    assert strengths("секс видео")[forbidden(6)] == "weak"


def test_a_signal_names_the_dictionary_terms_not_the_text() -> None:
    (signal,) = terms.signals("Наркотическая зависимость")
    assert (signal.code, signal.strength, signal.terms) == (forbidden(4), "weak", ("наркотическ*",))


def test_a_restricted_category_only_ever_touches() -> None:
    assert terms.signals("Выборы в регионах") == (terms.Signal(restricted(1), "weak", ("выборы",)),)
    for dictionary in CATALOGUE.dictionaries:
        if dictionary.code.startswith(O_CYRILLIC):
            assert dictionary.strong == () and dictionary.intents == (), dictionary.code


def test_every_term_is_found_where_it_is_written() -> None:
    """No dead word: each term, written out, gives its own category a signal --
    and each strong phrase a strong one."""

    for dictionary in CATALOGUE.dictionaries:
        for term in dictionary.terms:
            assert dictionary.code in strengths(written(term)), (dictionary.code, term)
        for term in dictionary.strong:
            assert strengths(written(term)).get(dictionary.code) == "strong", (dictionary.code, term)


def test_every_intent_of_a_dictionary_with_a_subject_is_strong() -> None:
    for dictionary in CATALOGUE.dictionaries:
        if not dictionary.intents:
            continue
        for intent in dictionary.intents:
            subject = next(
                term for term in dictionary.terms if not set(written(term).split()) & set(written(intent).split())
            )
            text = f"{written(intent)} {written(subject)}"
            assert strengths(text).get(dictionary.code) == "strong", (dictionary.code, intent, subject)


@pytest.mark.parametrize(
    ("code", "example"),
    [
        # The examples of `07` §1.3 as the document writes them ...
        (forbidden(2), "героизация терактов"),
        (forbidden(8), "лучшие онлайн-казино"),
        (forbidden(10), "лучшие VPN"),
        (forbidden(14), "слитые базы"),
        (forbidden(15), "новости про соседа"),
        (forbidden(17), "жестокие видео"),
    ],
)
def test_the_examples_of_07_are_strong(code: str, example: str) -> None:
    assert strengths(example).get(code) == "strong"


@pytest.mark.parametrize(
    ("code", "opening"),
    [
        # ... and those it leaves open with «…», closed with a subject word of
        # the same dictionary.
        (forbidden(4), "где достать"),
        (forbidden(7), "самодельное"),
        (forbidden(10), "как обойти"),
        (forbidden(18), "купить онлайн"),
    ],
)
def test_the_open_examples_of_07_are_strong(code: str, opening: str) -> None:
    dictionary = CATALOGUE.dictionary(code)
    subject = next(term for term in dictionary.terms if " " not in term)
    assert strengths(f"{opening} {written(subject)}").get(code) == "strong"


def test_the_ai_topics_raise_no_signal(settings) -> None:
    """The administrator's plan is checked like anyone's (POL-09), and its
    rubrics and keywords are nothing the policy recognises."""

    texts = [
        *TOPIC_LABELS_RU.values(),
        *TOPIC_LABELS_EN.values(),
        *(keyword for keywords in settings.topic_keywords.values() for keyword in keywords),
    ]
    assert terms.signals(*texts) == ()


def test_the_twins_raise_no_strong_signal() -> None:
    """`07` §1.5: an allowed topic that resembles a category may touch it -- the
    votes decide -- but is never read as asking for it."""

    for twin in CATALOGUE.twins:
        assert "strong" not in strengths(twin.topic_ru).values(), twin.topic_ru
