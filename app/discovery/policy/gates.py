"""The gates of a search query, Q1-Q9 (step DS-1.4): deterministic, pure, no model.

`docs/discovery/07-topic-policy.md` §5.3. Article 13.53 of the Code of
Administrative Offences fines the deliberate search of extremist materials;
these gates make a search of one impossible by construction, before a request
exists, and the journal (`discovery_queries`) shows that they ran (§5.4).

Where each gate lives:

| Gate | What | Where |
|---|---|---|
| Q1 | only a topic «разрешено» or approved, its verdict this version's | `q1_topic` |
| Q2 | the instruction to the plan's model | the prompt of the plan, step 2.7 |
| Q3 | (a) no word of getting a material next to a name of the registers or the subject of «З-01»..«З-03», «З-14», «З-16»; (b) no title of the federal list; (c) no `site:` to an excluded address; (d) no private person's data; (e) a news window | `QueryGates.q3a`..`q3d`, `q3e_window` |
| Q4 | the strict family filter | `q4_family` |
| Q5 | no proxy, VPN or mirror | `app.http_client.direct` (step 1.3b) |
| Q6 | a result on an excluded address or titled as a material of the federal list is not opened | `QueryGates.q6` |
| Q7 | a page refused is not fetched another way | the fetcher, step 2.3a |
| Q8 | a material of «З-01»..«З-03» is dropped at once | level M, steps 2.4 and 3.4 |
| Q9 | the laboratory runs the same gates | step 3.10 |

A GNews query of v1 passes Q3(a)-(d) and Q6 (R-D19; `CATALOGUE.gnews_gates`):
it has no window, so Q3(e) does not apply. A query of v2 passes Q1, Q3(a)-(e)
and Q4, and its results Q6.

How a query is read. The text is folded past its disguises
(`app.discovery.policy.fold`): case, «ё», zero-width characters, look-alike
letters, transliteration, digits for letters. A query is cut into the parts
its operators join -- `OR` and `|` -- and into sentences, and a word of getting
a material counts only next to a name inside one part: «llm OR meta OR
download» names nothing next to anything.

What a decision carries: the gate, `pass` or `block`, a code of the reason, and
`refs` -- the dictionary's terms, a register's code and the number of a
position -- for the administrator's journal only. Never the span of the query:
the journal keeps the query itself as the evidence, and a moderator is shown
neither (step 1.7).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from app.discovery.policy.catalogue import (
    CATALOGUE,
    FORBIDDEN_CODES,
    POLICY_VERSION,
    TIER_ALLOWED,
    TIER_FORBIDDEN,
    TIER_RESTRICTED,
    Catalogue,
    verdict_staleness,
)
from app.discovery.policy.fold import PatternSet, Span, fold, gap, name_pattern, term_pattern
from app.discovery.policy.index import ENTITY_TITLE, PolicyIndex, address_key

PASS = "pass"
BLOCK = "block"

Q1 = "Q1"
Q3A = "Q3a"
Q3B = "Q3b"
Q3C = "Q3c"
Q3D = "Q3d"
Q3E = "Q3e"
Q4 = "Q4"
Q6 = "Q6"

REASON_MATERIAL_NEAR_NAME = "material_near_name"
REASON_MATERIAL_NEAR_SUBJECT = "material_near_subject"
REASON_MATERIAL_STRICT = "material_strict"
REASON_FEDERAL_TITLE = "federal_title"
REASON_EXCLUDED_SITE = "excluded_site"
REASON_PRIVATE_DATA = "private_data"
REASON_NO_WINDOW = "no_window"
REASON_FAMILY_MODE = "family_mode"
REASON_FORBIDDEN = "forbidden"
REASON_NOT_APPROVED = "not_approved"
REASON_STALE_VERDICT = "stale_verdict"
REASON_NOT_CLASSIFIED = "not_classified"
REASON_EXCLUDED_RESULT = "excluded_result"

# The categories whose subject next to a word of getting a material is gate
# Q3(a) as well as a name is: the intent group `material` of their dictionaries
# says the same (`content/dictionaries.py`). Taken from the catalogue's codes,
# so a Latin letter typed for a Cyrillic one cannot slip in.
MATERIAL_SUBJECTS = tuple(code for code in FORBIDDEN_CODES if code.endswith(("-01", "-02", "-03", "-14", "-16")))

# The operators of a search engine that name a place to look in.
_OPERATOR = re.compile(r"(?i)(?<![\w-])(site|host|rhost|domain|url|inurl)\s*:\s*(\"[^\"]+\"|[^\s()|]+)")
# What joins the parts of a query: GNews and Yandex `OR`, Yandex `|`.
_ALTERNATIVES = re.compile(r"\s+OR\s+|\|")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<!\d)(?:\+7|8)[\s(-]*\d{3}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}(?!\d)")
_SNILS = re.compile(r"(?<!\d)\d{3}-\d{3}-\d{3}[\s-]\d{2}(?!\d)")
_LONG_NUMBER = re.compile(r"(?<!\d)\d(?:[\s-]?\d){9,}(?!\d)")


@dataclass(frozen=True, slots=True)
class GateDecision:
    """One gate's answer: `pass` or `block`, why, and what it matched -- for the administrator."""

    gate: str
    outcome: str
    reason: str | None = None
    refs: tuple[str, ...] = ()

    @property
    def blocks(self) -> bool:
        return self.outcome == BLOCK


@dataclass(frozen=True, slots=True)
class QueryDecision:
    """Every gate a query passed through, in order."""

    decisions: tuple[GateDecision, ...]
    extra: Mapping[str, object] = field(default_factory=dict)

    @property
    def allowed(self) -> bool:
        return not any(decision.blocks for decision in self.decisions)

    @property
    def blocking(self) -> tuple[GateDecision, ...]:
        return tuple(decision for decision in self.decisions if decision.blocks)

    def journal(self) -> dict[str, object]:
        """`gates_json` of `discovery_queries`: each gate, its outcome, its reason, its refs."""

        gates: dict[str, object] = {}
        for decision in self.decisions:
            entry: dict[str, object] = {"outcome": decision.outcome}
            if decision.reason:
                entry["reason"] = decision.reason
            if decision.refs:
                entry["refs"] = list(decision.refs)
            gates[decision.gate] = entry
        return {**gates, **dict(self.extra)}


def _passed(gate: str) -> GateDecision:
    return GateDecision(gate, PASS)


def _parts(query: str) -> list[str]:
    return [part for part in _ALTERNATIVES.split(query or "") if part.strip()]


class QueryGates:
    """Gate Q3 and Q6 over one snapshot of the registers' index, compiled once for many queries.

    Pure: the index and the catalogue are its whole input; nothing is read or
    written while a query is checked.
    """

    def __init__(self, index: PolicyIndex, catalogue: Catalogue = CATALOGUE) -> None:
        self.index = index
        self.catalogue = catalogue
        self.window = catalogue.intent_window
        self.markers = PatternSet(filter(None, (term_pattern(term) for term in catalogue.material_markers)))
        self.names = PatternSet(
            filter(None, (name_pattern(name.normalized, f"{name.register}:{name.entry_ref}") for name in index.names))
        )
        self.titles = PatternSet(
            pattern
            for pattern in (
                name_pattern(title.normalized, f"{title.register}:{title.entry_ref}")
                for title in index.titles
                if title.entity_kind == ENTITY_TITLE
            )
            if pattern is not None and len(pattern.words) >= 2
        )
        self.subjects = {
            code: PatternSet(filter(None, (term_pattern(term) for term in catalogue.dictionary(code).terms)))
            for code in MATERIAL_SUBJECTS
        }
        self.private_markers = PatternSet(filter(None, (term_pattern(term) for term in catalogue.private_data_markers)))

    # --- Q3 ----------------------------------------------------------------------------------

    def q3a(self, query: str, *, strict: bool = False) -> GateDecision:
        """No word of getting a material next to a name of the registers or the subject of a banned category.

        `strict` -- the approval condition `strict_q3` of «О-05»: the word is
        enough, with no name beside it.
        """

        refs: list[str] = []
        reason = None
        for part in _parts(query):
            segments = fold(part)
            markers = self.markers.found(segments)
            if not markers:
                continue
            if strict:
                refs.extend(pattern.label for pattern, _ in markers)
                reason = reason or REASON_MATERIAL_STRICT
                continue
            names = self.names.found(segments)
            for marker, marker_span in markers:
                near = [name for name, name_span in names if _near(marker_span, name_span, self.window)]
                if near:
                    refs.extend([marker.label, *(name.label for name in near)])
                    reason = reason or REASON_MATERIAL_NEAR_NAME
            for code, subjects in self.subjects.items():
                found = subjects.found(segments)
                for marker, marker_span in markers:
                    near = [subject for subject, span in found if _near(marker_span, span, self.window)]
                    if near:
                        refs.extend([marker.label, code, *(subject.label for subject in near)])
                        reason = reason or REASON_MATERIAL_NEAR_SUBJECT
        if reason is None:
            return _passed(Q3A)
        return GateDecision(Q3A, BLOCK, reason, tuple(dict.fromkeys(refs)))

    def q3b(self, query: str) -> GateDecision:
        """No title of the federal list of extremist materials: the index of titles is a ban, never a query."""

        found = [pattern.label for part in _parts(query) for pattern, _ in self.titles.found(fold(part))]
        if not found:
            return _passed(Q3B)
        return GateDecision(Q3B, BLOCK, REASON_FEDERAL_TITLE, tuple(dict.fromkeys(found)))

    def q3c(self, query: str) -> GateDecision:
        """No `site:`, `host:` or `url:` to an excluded address -- a register's, or a platform of the catalogue."""

        refs = []
        for operator, raw in _OPERATOR.findall(query or ""):
            target = raw.strip('"')
            if operator.lower() == "rhost":
                target = ".".join(reversed(target.rstrip(".*").split(".")))
            register = self.index.excluded(target)
            if register is not None:
                refs.append(register)
        if not refs:
            return _passed(Q3C)
        return GateDecision(Q3C, BLOCK, REASON_EXCLUDED_SITE, tuple(dict.fromkeys(refs)))

    def q3d(self, query: str) -> GateDecision:
        """No private person's data: a phone, an e-mail, a SNILS, a long number, the words that announce one."""

        refs = []
        text = query or ""
        for name, pattern in (("phone", _PHONE), ("email", _EMAIL), ("snils", _SNILS), ("number", _LONG_NUMBER)):
            if pattern.search(text):
                refs.append(name)
        for part in _parts(text):
            refs.extend(pattern.label for pattern, _ in self.private_markers.found(fold(part)))
        if not refs:
            return _passed(Q3D)
        return GateDecision(Q3D, BLOCK, REASON_PRIVATE_DATA, tuple(dict.fromkeys(refs)))

    # --- Q6 ----------------------------------------------------------------------------------

    def q6(self, results: Sequence[tuple[str, str]]) -> tuple[list[int], GateDecision]:
        """Which results may be opened: not on an excluded address, not titled as a material of the federal list.

        `results` -- `(url, title)` in order; the answer -- the indices kept,
        and a decision that counts what was dropped, by register.
        """

        kept: list[int] = []
        refs: list[str] = []
        for position, (url, title) in enumerate(results):
            register = self.index.excluded(url) if address_key(url) is not None else None
            if register is None and title and self.q3b(title).blocks:
                register = "extremist_materials"
            if register is None:
                kept.append(position)
            else:
                refs.append(register)
        if not refs:
            return kept, _passed(Q6)
        counted = tuple(f"{register}:{refs.count(register)}" for register in dict.fromkeys(refs))
        return kept, GateDecision(Q6, BLOCK, REASON_EXCLUDED_RESULT, counted)

    # --- the sets of a query -----------------------------------------------------------------

    def check_gnews(self, query: str) -> QueryDecision:
        """A GNews query of v1: Q3(a)-(d), R-D19. Its results go through `q6`."""

        checks = {Q3A: self.q3a, Q3B: self.q3b, Q3C: self.q3c, Q3D: self.q3d}
        gates = [gate for gate in self.catalogue.gnews_gates if gate in checks]
        return QueryDecision(tuple(checks[gate](query) for gate in gates))

    def check_search(
        self,
        query: str,
        params: Mapping[str, object],
        *,
        topic: GateDecision,
        strict: bool = False,
    ) -> QueryDecision:
        """A query of v2: Q1 (decided by `q1_topic`), Q3(a)-(e) and Q4. Its results go through `q6`."""

        return QueryDecision(
            (
                topic,
                self.q3a(query, strict=strict),
                self.q3b(query),
                self.q3c(query),
                self.q3d(query),
                q3e_window(params, self.catalogue),
                q4_family(params, self.catalogue),
            )
        )


def _near(left: Span, right: Span, window: int) -> bool:
    between = gap(left, right)
    return between is not None and between <= window


def q1_topic(
    *,
    tier: str | None,
    approved: bool,
    brief_version: int,
    verdict_brief_version: int | None,
    verdict_policy_version: int | None,
    policy_version: int = POLICY_VERSION,
) -> GateDecision:
    """Gate Q1: a query of a topic «разрешено», or «ограничено» and approved, whose verdict is this version's.

    A forbidden topic never; a restricted one only after its approval (R-D22);
    a verdict of another brief or another policy is no verdict (I-D4, POL-07).
    """

    stale = verdict_staleness(
        brief_version=brief_version,
        verdict_brief_version=verdict_brief_version,
        verdict_policy_version=verdict_policy_version,
        policy_version=policy_version,
    )
    if stale is not None:
        reason = REASON_NOT_CLASSIFIED if stale == "never_classified" else REASON_STALE_VERDICT
        return GateDecision(Q1, BLOCK, reason, (stale,))
    if tier == TIER_FORBIDDEN:
        return GateDecision(Q1, BLOCK, REASON_FORBIDDEN)
    if tier == TIER_RESTRICTED and not approved:
        return GateDecision(Q1, BLOCK, REASON_NOT_APPROVED)
    if tier not in (TIER_ALLOWED, TIER_RESTRICTED):
        return GateDecision(Q1, BLOCK, REASON_NOT_CLASSIFIED)
    return _passed(Q1)


def q3e_window(params: Mapping[str, object], catalogue: Catalogue = CATALOGUE) -> GateDecision:
    """Gate Q3(e) as R-D30 reads it: a search of v2 carries its window; ordering by relevance is allowed."""

    rules = catalogue.search
    window = params.get("period")
    if rules.window_required and window not in rules.windows:
        return GateDecision(Q3E, BLOCK, REASON_NO_WINDOW, (str(window),) if window else ())
    return _passed(Q3E)


def q4_family(params: Mapping[str, object], catalogue: Catalogue = CATALOGUE) -> GateDecision:
    """Gate Q4: the strict family filter (§7.5)."""

    mode = params.get("familyMode") or params.get("family_mode")
    if mode != catalogue.search.family_mode:
        return GateDecision(Q4, BLOCK, REASON_FAMILY_MODE, (str(mode),) if mode else ())
    return _passed(Q4)


