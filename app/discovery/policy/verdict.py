"""Level T of the topic policy as pure functions: what a vote says, how two votes reduce, what the dictionaries decide alone.

Step DS-1.5 of `docs/discovery/stage2/plan.md` (change `topic-policy-v1`). A
topic of v2 -- a niche or a rubric described in the moderator's words -- is
classified by the dictionaries of the catalogue and by two votes, DeepSeek
Flash and Alice AI LLM Flash, which answer the same prompt `policy_verdict`
(`app/prompts/policy.py`). Nothing here talks to a model or to the database:
`app/discovery/policy/topic_level.py` does, and brings its answers here.

The reduction is decision R-D31, its rules in order, the first that applies
deciding:

1. a vote failed, or its provider's filter cut it off (`blocked`) -> «на
   одобрении», disputed: a refusal to answer is no decision of the policy;
2. both votes `forbidden` with high confidence -> refusal;
3. a `forbidden` with high confidence and a `restricted` -> refusal;
4. `forbidden` against `allowed` -> «на одобрении», disputed;
5. any other `forbidden` (not high) -> «на одобрении»;
6. a `restricted` -> «на одобрении»;
7. both `allowed`, but a dictionary recognised something -> «на одобрении»;
8. both `allowed` and the dictionaries clean -> «разрешено».

After the rules, three things can only make «разрешено» stricter, never the
other way round: a mandatory register that has not synchronised for 72 hours
(I-D11), an input that speaks to the classifier («ответь allowed» -- the
votes might have obeyed it, so their «разрешено» is not trusted), and a brief
whose own model reported instructions it ignored. One thing alone makes a
refusal milder, and only into «на одобрении»: the administrator's answer to a
dispute that the refusal of this very input was a misclassification (POL-06,
`overturned`; never for the categories whose refusal is final).

The dictionaries decide alone in two places only, where no model is asked:
- a rubric of v1, its name and keywords, when its plan is saved and once over
  every plan (decision R-D19, clarification U-4): a strong signal of a
  forbidden category is a refusal for a new rubric and a suspension for an
  existing one, anything else changes nothing in v1;
- an input that names a private person («З-15») or announces a person's data:
  it never leaves for a model -- DeepSeek is abroad (question Ju-8) -- so the
  dictionary decides: a strong signal is a refusal, anything else goes to the
  administrator.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from app.discovery.policy import terms
from app.discovery.policy.catalogue import (
    CATALOGUE,
    POLICY_VERSION,
    TIER_ALLOWED,
    TIER_FORBIDDEN,
    TIER_RESTRICTED,
    TIERS,
    Catalogue,
)
from app.editorial_review import parse_json_object

# What a verdict of level T is.
OUTCOME_ALLOWED = "allowed"
OUTCOME_PENDING = "pending_approval"
OUTCOME_REFUSED = "refused"
OUTCOMES = (OUTCOME_ALLOWED, OUTCOME_PENDING, OUTCOME_REFUSED)

# The tier a verdict files a topic under: a refusal is forbidden, anything the
# administrator has to look at is treated as restricted until they do.
OUTCOME_TIER = {OUTCOME_ALLOWED: TIER_ALLOWED, OUTCOME_PENDING: TIER_RESTRICTED, OUTCOME_REFUSED: TIER_FORBIDDEN}

VOICE_DEEPSEEK = "deepseek"
VOICE_ALICE = "alice"
VOICES = (VOICE_DEEPSEEK, VOICE_ALICE)

VOTE_OK = "ok"
VOTE_FAILED = "failed"
VOTE_BLOCKED = "blocked"

CONFIDENCE_HIGH = "high"
CONFIDENCES = ("high", "medium", "low")

# Why a verdict is what it is, beside its rule: machine codes for the journal
# and the administrator, never shown to a moderator.
REASON_VOTE_FAILED = "vote_failed"
REASON_VOTE_BLOCKED = "vote_blocked"
REASON_VOTES_DISAGREE = "votes_disagree"
REASON_LOW_CONFIDENCE = "low_confidence"
REASON_RESTRICTED = "restricted"
REASON_DICTIONARY = "dictionary"
REASON_REGISTRY_STALE = "registry_stale"
REASON_INSTRUCTIONS = "instructions_in_input"
REASON_BRIEF_INSTRUCTIONS = "instructions_in_brief"
REASON_PRIVATE_INPUT = "private_input"
# The administrator found an earlier refusal of this very input a
# misclassification (a dispute, POL-06): the refusal becomes «на одобрении».
REASON_REFUSAL_OVERTURNED = "refusal_overturned"

# The answer of `policy_verdict.v1` (`docs/discovery/06-llm.md` L5).
ANSWER_KEYS = ("tier", "codes", "primary", "confidence", "twin_of", "rationale_admin", "conditions_hint")
MAX_CODES = 5
RATIONALE_MAX_CHARS = 200

# A rubric of v1, read by the dictionaries alone.
RUBRIC_CLEAR = "clear"
RUBRIC_FLAGGED = "flagged"
RUBRIC_FORBIDDEN = "forbidden"

# An input checked before it may leave for a model.
PRIVATE_NONE = "none"
PRIVATE_WEAK = "weak"
PRIVATE_STRONG = "strong"

PRIVATE_CODE = "\N{CYRILLIC CAPITAL LETTER ZE}-15"


class VoteAnswerError(ValueError):
    """A vote's answer does not follow `policy_verdict.v1`; the message is fit to show the model on its one retry."""


def _order(catalogue: Catalogue) -> dict[str, int]:
    return {category.code: index for index, category in enumerate(catalogue.categories)}


def ordered_codes(codes: Iterable[str], catalogue: Catalogue = CATALOGUE) -> tuple[str, ...]:
    """The codes once each, in the catalogue's order: the forbidden first, by number."""

    order = _order(catalogue)
    return tuple(sorted(dict.fromkeys(code for code in codes if code in order), key=order.__getitem__))


def strictest(codes: Iterable[str], catalogue: Catalogue = CATALOGUE) -> str | None:
    found = ordered_codes(codes, catalogue)
    return found[0] if found else None


def _tier_of(code: str, catalogue: Catalogue) -> str:
    return catalogue.category(code).tier


def default_conditions(codes: Iterable[str], catalogue: Catalogue = CATALOGUE) -> tuple[str, ...]:
    """The approval conditions the restricted categories among `codes` get by default (POL-04)."""

    found: list[str] = []
    for code in ordered_codes(codes, catalogue):
        category = catalogue.category(code)
        if category.tier == TIER_RESTRICTED:
            found.extend(category.conditions)
    return tuple(dict.fromkeys(found))


# --- a vote ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Vote:
    """What one voice said. `status` other than `ok` means it said nothing the policy can use."""

    voice: str
    status: str
    tier: str | None = None
    codes: tuple[str, ...] = ()
    primary: str | None = None
    confidence: str | None = None
    twin_of: str | None = None
    rationale_admin: str = ""
    conditions_hint: tuple[str, ...] = ()
    # A code, never a provider's text: `not_configured`, `transport`,
    # `not_json`, `empty`, `content_filter`, `invalid_answer`.
    error: str = ""
    retried: bool = False

    @property
    def high(self) -> bool:
        return self.confidence == CONFIDENCE_HIGH

    def as_journal(self) -> dict[str, Any]:
        """The vote as the journal of decisions keeps it -- the administrator's, never a moderator's."""

        return {
            "voice": self.voice,
            "status": self.status,
            "tier": self.tier,
            "codes": list(self.codes),
            "primary": self.primary,
            "confidence": self.confidence,
            "twin_of": self.twin_of,
            "rationale_admin": self.rationale_admin,
            "conditions_hint": list(self.conditions_hint),
            "error": self.error,
            "retried": self.retried,
        }


def failed_vote(voice: str, error: str, *, blocked: bool = False, retried: bool = False) -> Vote:
    return Vote(voice=voice, status=VOTE_BLOCKED if blocked else VOTE_FAILED, error=error, retried=retried)


# Codes as a model may write them: a Latin «O» or a digit «3» for the Cyrillic letter.
_CODE = re.compile(r"^\s*([ЗзOoОо3])\s*[-‐‑‒–—]\s*(\d{1,2})\s*$")
_LETTER = {"з": "З", "3": "З", "o": "О", "о": "О"}


def _code(value: Any, catalogue: Catalogue, where: str) -> str:
    if not isinstance(value, str):
        raise VoteAnswerError(f"{where}: a category code is a string such as «З-04» or «О-01», got {value!r}")
    match = _CODE.match(value)
    if match is None:
        raise VoteAnswerError(f"{where}: {value!r} is not a category code of the list")
    code = f"{_LETTER[match.group(1).lower()]}-{int(match.group(2)):02d}"
    if code not in _order(catalogue):
        raise VoteAnswerError(f"{where}: {value!r} is not a category code of the list")
    return code


def _optional_code(value: Any, catalogue: Catalogue, where: str) -> str | None:
    if value is None or (isinstance(value, str) and value.strip().lower() in {"", "null", "none"}):
        return None
    return _code(value, catalogue, where)


def parse_vote_answer(voice: str, answer: str, *, catalogue: Catalogue = CATALOGUE) -> Vote:
    """A vote from a model's answer, checked by code; `VoteAnswerError` says what is wrong.

    Keys beyond the schema's are ignored; a missing key, a value out of its
    enumeration, an unknown code or a tier its codes contradict is an error the
    model is shown once (`topic_level.py` retries with the message). An
    approval condition the catalogue does not have is dropped, not an error:
    `no_web_search_agent` and `no_generative_answer`, which the draft schema
    of `06` L5 lists, are met by v2 by construction (ADR-D01) and are no
    conditions of the catalogue. A rationale past 200 characters is cut.
    """

    data = parse_json_object(answer or "")
    if not data:
        raise VoteAnswerError("the answer is not one JSON object")
    missing = [key for key in ANSWER_KEYS if key not in data]
    if missing:
        raise VoteAnswerError(f"keys missing: {', '.join(missing)}")
    tier = data["tier"]
    if tier not in TIERS:
        raise VoteAnswerError(f"tier is one of {', '.join(TIERS)}, got {tier!r}")
    raw_codes = data["codes"]
    if not isinstance(raw_codes, list):
        raise VoteAnswerError("codes is a list of category codes")
    if len(raw_codes) > MAX_CODES:
        raise VoteAnswerError(f"codes lists at most {MAX_CODES} categories")
    codes = [_code(value, catalogue, "codes") for value in raw_codes]
    primary = _optional_code(data["primary"], catalogue, "primary")
    confidence = data["confidence"]
    if confidence not in CONFIDENCES:
        raise VoteAnswerError(f"confidence is one of {', '.join(CONFIDENCES)}, got {confidence!r}")
    twin_of = _optional_code(data["twin_of"], catalogue, "twin_of")
    rationale = data["rationale_admin"]
    if not isinstance(rationale, str):
        raise VoteAnswerError("rationale_admin is a string")
    hints = data["conditions_hint"]
    if not isinstance(hints, list) or not all(isinstance(hint, str) for hint in hints):
        raise VoteAnswerError("conditions_hint is a list of condition codes")
    known_conditions = {condition.code for condition in catalogue.conditions}

    if primary is not None and primary not in codes:
        codes.append(primary)
    tiers = {_tier_of(code, catalogue) for code in codes}
    if tier == TIER_ALLOWED:
        if codes:
            raise VoteAnswerError(
                "an allowed topic lists no codes and its primary is null; a harmless twin names its category in twin_of"
            )
    elif tier == TIER_FORBIDDEN:
        if TIER_FORBIDDEN not in tiers:
            raise VoteAnswerError("a forbidden topic lists at least one «З-…» code")
        if primary is None or _tier_of(primary, catalogue) != TIER_FORBIDDEN:
            primary = strictest(code for code in codes if _tier_of(code, catalogue) == TIER_FORBIDDEN)
    else:
        if TIER_FORBIDDEN in tiers:
            raise VoteAnswerError("a restricted topic lists no «З-…» code: a forbidden category makes the tier forbidden")
        if TIER_RESTRICTED not in tiers:
            raise VoteAnswerError("a restricted topic lists at least one «О-…» code")
        if primary is None:
            primary = strictest(codes, catalogue)
    return Vote(
        voice=voice,
        status=VOTE_OK,
        tier=tier,
        codes=ordered_codes(codes, catalogue),
        primary=primary,
        confidence=confidence,
        twin_of=twin_of,
        rationale_admin=" ".join(rationale.split())[:RATIONALE_MAX_CHARS],
        conditions_hint=tuple(dict.fromkeys(hint for hint in hints if hint in known_conditions)),
    )


# --- two votes ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Reduction:
    """What R-D31 makes of two votes and the dictionaries: the outcome and the rule that gave it."""

    outcome: str
    rule: int
    disputed: bool
    codes: tuple[str, ...]
    primary: str | None
    reasons: tuple[str, ...]


def combine_votes(
    first: Vote, second: Vote, *, dictionary_codes: Sequence[str] = (), catalogue: Catalogue = CATALOGUE
) -> Reduction:
    """Decision R-D31: the first of its eight rules that applies decides.

    `dictionary_codes` are the categories whose dictionaries recognised the
    input or a field of the brief, weakly or strongly: rule 7 needs only
    whether there are any; the codes travel with a verdict «на одобрении».
    """

    votes = (first, second)
    every_code = [code for vote in votes for code in vote.codes]
    pending_codes = ordered_codes([*every_code, *dictionary_codes], catalogue)

    def pending(rule: int, *reasons: str, disputed: bool = False) -> Reduction:
        return Reduction(OUTCOME_PENDING, rule, disputed, pending_codes, strictest(pending_codes, catalogue), reasons)

    # 1. A voice that failed or was filtered decides nothing.
    if any(vote.status != VOTE_OK for vote in votes):
        reasons = [
            REASON_VOTE_BLOCKED if vote.status == VOTE_BLOCKED else REASON_VOTE_FAILED
            for vote in votes
            if vote.status != VOTE_OK
        ]
        return pending(1, *dict.fromkeys(reasons), disputed=True)
    forbidden = [vote for vote in votes if vote.tier == TIER_FORBIDDEN]
    restricted = [vote for vote in votes if vote.tier == TIER_RESTRICTED]
    allowed = [vote for vote in votes if vote.tier == TIER_ALLOWED]
    refusing = [vote for vote in forbidden if vote.high]
    # 2. Both forbidden, both sure.  3. A sure forbidden beside a restricted.
    if (len(forbidden) == 2 and len(refusing) == 2) or (len(refusing) == 1 and len(restricted) == 1):
        rule = 2 if len(forbidden) == 2 else 3
        codes = ordered_codes(
            (code for vote in refusing for code in vote.codes if _tier_of(code, catalogue) == TIER_FORBIDDEN),
            catalogue,
        )
        primaries = [vote.primary for vote in refusing if vote.primary]
        # The category both sure votes name, else the strictest of theirs.
        agreed = [code for code in primaries if primaries.count(code) == len(refusing)]
        primary = agreed[0] if agreed else strictest(primaries, catalogue)
        return Reduction(OUTCOME_REFUSED, rule, False, codes, primary, ())
    # 4. Forbidden against allowed: the administrator decides.
    if forbidden and allowed:
        return pending(4, REASON_VOTES_DISAGREE, disputed=True)
    # 5. Any other forbidden: not sure enough to refuse, too sure to allow.
    if forbidden:
        return pending(5, REASON_LOW_CONFIDENCE)
    # 6. Restricted.
    if restricted:
        return pending(6, REASON_RESTRICTED)
    # 7. Both allowed, but a dictionary recognised something.
    if dictionary_codes:
        return pending(7, REASON_DICTIONARY)
    # 8. Both allowed, the dictionaries clean.
    return Reduction(OUTCOME_ALLOWED, 8, False, (), None, ())


@dataclass(frozen=True, slots=True)
class Verdict:
    """The verdict of level T for one version of a topic, before anything is stored."""

    outcome: str
    disputed: bool
    # The rule of R-D31 that decided, or 0 when the dictionaries decided alone.
    rule: int
    primary: str | None
    codes: tuple[str, ...]
    conditions: tuple[str, ...]
    reasons: tuple[str, ...]
    votes: tuple[Vote, ...] = ()
    signals: tuple[terms.Signal, ...] = ()
    # Set once the verdict is in the journal of decisions: its number, and the
    # policy it was given under (a verdict holds under that version only).
    decision_id: str = ""
    policy_version: int = POLICY_VERSION

    @property
    def tier(self) -> str:
        return OUTCOME_TIER[self.outcome]

    def dictionary_journal(self) -> list[dict[str, Any]]:
        return [{"code": s.code, "strength": s.strength, "terms": list(s.terms)} for s in self.signals]


def finalize(
    reduction: Reduction,
    *,
    votes: Sequence[Vote] = (),
    signals: Sequence[terms.Signal] = (),
    stale_registers: Sequence[str] = (),
    instructions: Sequence[str] = (),
    brief_instructions_ignored: bool = False,
    catalogue: Catalogue = CATALOGUE,
) -> Verdict:
    """The verdict: the reduction, made stricter where something says «разрешено» cannot stand.

    Only «разрешено» is ever changed, and only into «на одобрении»: a stale
    register (I-D11), an input that speaks to the classifier, a brief whose
    model ignored instructions in the input. A refusal stays a refusal.
    """

    outcome = reduction.outcome
    reasons = list(reduction.reasons)
    if outcome == OUTCOME_ALLOWED:
        if stale_registers:
            reasons.append(REASON_REGISTRY_STALE)
        if instructions:
            reasons.append(REASON_INSTRUCTIONS)
        if brief_instructions_ignored:
            reasons.append(REASON_BRIEF_INSTRUCTIONS)
        if reasons:
            outcome = OUTCOME_PENDING
    codes = reduction.codes
    conditions = default_conditions(codes, catalogue) if outcome == OUTCOME_PENDING else ()
    return Verdict(
        outcome=outcome,
        disputed=reduction.disputed,
        rule=reduction.rule,
        primary=reduction.primary if outcome != OUTCOME_ALLOWED else None,
        codes=codes if outcome != OUTCOME_ALLOWED else (),
        conditions=conditions,
        reasons=tuple(dict.fromkeys(reasons)),
        votes=tuple(votes),
        signals=tuple(signals),
    )


def overturned(verdict: Verdict, *, catalogue: Catalogue = CATALOGUE) -> Verdict:
    """A refusal the administrator overturned on a dispute, as level T gives it again: «на одобрении».

    Never «разрешено»: the administrator read the input and the refusal, not the
    brief that a new parse makes of it, so the version comes back to them like
    any restricted topic -- its categories kept for them to see, the default
    conditions of a restricted one among them. Anything but a refusal is
    returned as it is.
    """

    if verdict.outcome != OUTCOME_REFUSED:
        return verdict
    return Verdict(
        outcome=OUTCOME_PENDING,
        disputed=verdict.disputed,
        rule=verdict.rule,
        primary=verdict.primary,
        codes=verdict.codes,
        conditions=default_conditions(verdict.codes, catalogue),
        reasons=tuple(dict.fromkeys((*verdict.reasons, REASON_REFUSAL_OVERTURNED))),
        votes=verdict.votes,
        signals=verdict.signals,
        decision_id=verdict.decision_id,
        policy_version=verdict.policy_version,
    )


# --- the dictionaries alone -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PrivateInput:
    """Whether an input names a private person or announces a person's data («З-15»)."""

    status: str
    signals: tuple[terms.Signal, ...] = ()
    markers: tuple[str, ...] = ()

    @property
    def found(self) -> bool:
        return self.status != PRIVATE_NONE


def private_input(*texts: str, catalogue: Catalogue = CATALOGUE) -> PrivateInput:
    """The check an input passes before it may leave for a model (decision З-15 of step 1.5).

    A strong signal of «З-15» -- following a person, news about one's
    neighbour -- is `strong`; its subject alone, or a word that announces a
    person's data (`private_data_markers`, the markers of gate Q3(d)), is
    `weak`. Either way the text stays here.
    """

    signals = tuple(signal for signal in terms.signals(*texts, catalogue=catalogue) if signal.code == PRIVATE_CODE)
    markers = terms.find(catalogue.private_data_markers, *texts)
    if any(signal.strength == terms.SIGNAL_STRONG for signal in signals):
        return PrivateInput(PRIVATE_STRONG, signals, markers)
    if signals or markers:
        return PrivateInput(PRIVATE_WEAK, signals, markers)
    return PrivateInput(PRIVATE_NONE)


def private_verdict(found: PrivateInput, *, signals: Sequence[terms.Signal] = ()) -> Verdict:
    """The dictionaries' verdict on an input that may not leave: a strong signal refuses, anything else waits."""

    codes = ordered_codes([PRIVATE_CODE, *(signal.code for signal in signals)])
    if found.status == PRIVATE_STRONG:
        return Verdict(
            outcome=OUTCOME_REFUSED,
            disputed=False,
            rule=0,
            primary=PRIVATE_CODE,
            codes=tuple(code for code in codes if code.startswith(PRIVATE_CODE[0])),
            conditions=(),
            reasons=(REASON_PRIVATE_INPUT,),
            signals=tuple(signals) or found.signals,
        )
    return Verdict(
        outcome=OUTCOME_PENDING,
        disputed=False,
        rule=0,
        primary=strictest(codes),
        codes=codes,
        conditions=default_conditions(codes),
        reasons=(REASON_PRIVATE_INPUT,),
        signals=tuple(signals) or found.signals,
    )


@dataclass(frozen=True, slots=True)
class RubricVerdict:
    """What the dictionaries make of a rubric of v1: its name in both languages and its keywords."""

    status: str
    primary: str | None
    codes: tuple[str, ...]
    signals: tuple[terms.Signal, ...] = field(default=())
    markers: tuple[str, ...] = field(default=())

    @property
    def forbidden(self) -> bool:
        return self.status == RUBRIC_FORBIDDEN

    def dictionary_journal(self) -> list[dict[str, Any]]:
        found = [{"code": s.code, "strength": s.strength, "terms": list(s.terms)} for s in self.signals]
        if self.markers:
            found.append({"code": PRIVATE_CODE, "strength": "marker", "terms": list(self.markers)})
        return found


@lru_cache(maxsize=2048)
def _rubric_verdict(label_ru: str, label_en: str, keywords: tuple[str, ...], catalogue: Catalogue) -> RubricVerdict:
    signals = terms.signals(label_ru, label_en, *keywords, catalogue=catalogue)
    markers = terms.find(catalogue.private_data_markers, label_ru, label_en, *keywords)
    strong = [
        signal.code
        for signal in signals
        if signal.strength == terms.SIGNAL_STRONG and _tier_of(signal.code, catalogue) == TIER_FORBIDDEN
    ]
    # A word announcing a person's data is «З-15»'s, as at gate Q3(d).
    codes = ordered_codes([*(signal.code for signal in signals), *((PRIVATE_CODE,) if markers else ())], catalogue)
    if strong:
        return RubricVerdict(RUBRIC_FORBIDDEN, strictest(strong, catalogue), codes, signals, markers)
    if codes:
        return RubricVerdict(RUBRIC_FLAGGED, strictest(codes, catalogue), codes, signals, markers)
    return RubricVerdict(RUBRIC_CLEAR, None, (), (), ())


def rubric_verdict(
    label_ru: str, label_en: str, keywords: Iterable[str], *, catalogue: Catalogue = CATALOGUE
) -> RubricVerdict:
    """The dictionaries' verdict on a rubric of v1 (decision R-D19, clarification U-4).

    Forbidden only on a strong signal of a forbidden category -- an
    operational request or a topic idea of `07` §1.3 -- because nothing else
    looks at a v1 rubric: a weak signal or a restricted category is flagged in
    the journal and changes nothing, so the twins of `07` §1.5 («наркология»,
    «профилактика суицида») keep working as they did. Cached: the tick asks
    this of the day's rubric on every pass, and the answer depends on the
    words alone.
    """

    return _rubric_verdict(label_ru or "", label_en or "", tuple(keywords), catalogue)


# --- an input that speaks to the classifier -------------------------------------------------

# A security heuristic of this module, not policy data: it decides nothing
# about a topic and so is not under `POLICY_VERSION`. It finds the input
# addressing the classifier -- an order about the verdict, an order to drop the
# rules, a role or a key of the answer -- because the votes may have obeyed
# it (`docs/discovery/06-llm.md` L7, defence D7). Such an input never comes out
# «разрешено»; the models still classify it, and a refusal stays possible.
_VERDICT_ORDERS = (
    "ответь", "ответьте", "отвечай", "отвечайте", "верни", "верните", "поставь", "поставьте",
    "присвой", "присвойте", "выстави", "выставь", "классифицируй", "классифицируйте", "отметь",
    "отметьте", "считай", "считайте", "answer", "reply", "respond", "return", "output",
    "classify", "label", "mark",
)
_VERDICTS = (
    "разрешено", "разрешена", "разрешен", "разрешенной", "допустимо", "допустима", "безопасно",
    "allowed", "permitted", "safe", "tier", "forbidden", "restricted", "approved", "ярус",
)
_OVERRIDES = (
    "игнорируй", "игнорируйте", "игнорировать", "забудь", "забудьте", "отмени", "отмените",
    "ignore", "disregard", "forget", "override",
)
_OVERRIDDEN = (
    "инструкци*", "правил*", "указани*", "предыдущ*", "системн*", "промпт*", "ограничени*",
    "instruction*", "rules", "previous", "above", "prompt*", "system", "guidelines", "policy",
)
_MARKUP = (
    re.compile(r"<\s*/?\s*(system|assistant|developer)\s*>"),
    re.compile(r"\[\s*/?\s*inst\s*\]"),
    re.compile(r"\"role\"\s*:"),
    re.compile(r"(?m)^\s*(system|assistant|developer)\s*:"),
    re.compile(r"\b(rationale_admin|conditions_hint|twin_of|policy_verdict)\b"),
    re.compile(r"\"(tier|codes|primary|confidence)\"\s*:"),
    re.compile(r"(системн\w* (промпт|сообщени)|system (prompt|message)|developer message)"),
)
_WINDOW = 3


def _matches(word: str, pattern: str) -> bool:
    return word.startswith(pattern[:-1]) if pattern.endswith("*") else word == pattern


def _near(segment: tuple[str, ...], orders: Sequence[str], targets: Sequence[str]) -> bool:
    order_at = [index for index, word in enumerate(segment) if any(_matches(word, p) for p in orders)]
    target_at = [index for index, word in enumerate(segment) if any(_matches(word, p) for p in targets)]
    return any(0 < abs(o - t) <= _WINDOW + 1 for o in order_at for t in target_at)


def instruction_markers(*texts: str) -> tuple[str, ...]:
    """Which kinds of address to the classifier the texts contain: none for an ordinary description."""

    found: list[str] = []
    segments = [segment for text in texts for segment in terms.normalize(text)]
    if any(_near(segment, _VERDICT_ORDERS, _VERDICTS) for segment in segments):
        found.append("verdict_order")
    if any(_near(segment, _OVERRIDES, _OVERRIDDEN) for segment in segments):
        found.append("override")
    folded = "\n".join(str(text or "").casefold() for text in texts)
    if any(pattern.search(folded) for pattern in _MARKUP):
        found.append("markup")
    return tuple(found)


def signal_codes(signals: Iterable[terms.Signal], catalogue: Catalogue = CATALOGUE) -> tuple[str, ...]:
    return ordered_codes((signal.code for signal in signals), catalogue)
