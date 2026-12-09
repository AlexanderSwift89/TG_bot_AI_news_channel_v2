"""The topic policy as data under a version: what a category is, what a rule asks, what a word recognises.

Step DS-1.2 of the Discovery v2 stage 2 plan (`docs/discovery/stage2/plan.md`,
`openspec/changes/topic-policy-v1`). The content is policy v0 of
`docs/discovery/07-topic-policy.md` -- the tiers and the categories (§1), the
harmless twins (§1.5), the material rules (§1.6), the sources (§7), appendix
A -- with the plan's decisions that read it: R-D19 (the gates of a GNews
query), R-D22 (a restricted topic is searched only after approval), R-D30
(gate Q3(e)). It lives in `app/discovery/policy/content/` as literals that role
12 edits; this module assembles them into `CATALOGUE`, refuses a malformed
catalogue at import, and fingerprints it.

The version. A brief's verdict is given under a `POLICY_VERSION` and holds
under that version only: a verdict under another one is stale, and nothing
goes out on a stale verdict (I-D4) until the topic is classified again
(POL-07). `tests/test_policy_catalogue.py` records the sha256 of every part of
the catalogue under its version and fails on any change -- a dictionary word,
a reason text, a condition -- made under the version it was recorded with,
naming the parts that changed. Version 1 is the first in code (policy v0 is
the document), and it already reads Q3(e) as R-D30 does: a search query needs
its `period` window, and ordering by relevance is allowed.

The footnotes of material rule «МП-1» are not here. Their texts live in
`app/policy_marks.py` under `POLICY_MARKS_VERSION`, where steps DS-0.11a-b put
them; the rule names that module (`implemented_by`) instead of repeating its
strings, and the lawyer's answer to Ju-3 changes them there without
reclassifying a single topic. «МП-13», the disclosure of AI, names
`app/ai_disclosure.py` the same way.

Codes are Cyrillic, as in `07`: «З-01», «О-01», «МП-1». The checks below
compare them by code point, so a Latin «O» in place of «О» fails the import
instead of making a category that nothing ever matches.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from app.discovery.policy.content import categories as _categories
from app.discovery.policy.content import conditions as _conditions
from app.discovery.policy.content import dictionaries as _dictionaries
from app.discovery.policy.content import queries as _queries
from app.discovery.policy.content import rules as _rules
from app.discovery.policy.content import sources as _sources

# Raised with any change of the data in `app/discovery/policy/content/`; the
# snapshot test names what changed. Never lowered, never reused.
POLICY_VERSION = 1

TIER_FORBIDDEN = "forbidden"
TIER_RESTRICTED = "restricted"
TIER_ALLOWED = "allowed"
TIERS = (TIER_FORBIDDEN, TIER_RESTRICTED, TIER_ALLOWED)

LANGUAGES = ("ru", "en")

# «З-01»..«З-18», «О-01»..«О-10», «МП-1»..«МП-14», the letters named: a Latin
# «O» looks exactly like the Cyrillic one.
_ZE = "\N{CYRILLIC CAPITAL LETTER ZE}"
_O = "\N{CYRILLIC CAPITAL LETTER O}"
_MP = "\N{CYRILLIC CAPITAL LETTER EM}\N{CYRILLIC CAPITAL LETTER PE}"
_FORBIDDEN_CODE = re.compile(f"^{_ZE}-(0[1-9]|1[0-8])$")
_RESTRICTED_CODE = re.compile(f"^{_O}-(0[1-9]|10)$")
_RULE_CODE = re.compile(f"^{_MP}-([1-9]|1[0-4])$")
FORBIDDEN_CODES = tuple(f"{_ZE}-{number:02d}" for number in range(1, 19))
RESTRICTED_CODES = tuple(f"{_O}-{number:02d}" for number in range(1, 11))
RULE_CODES = tuple(f"{_MP}-{number}" for number in range(1, 15))

LEVELS = ("T", "Q", "S", "M", "P")

# What a category does at each level (appendix A, «тема · запрос · материал»).
TOPIC_ACTIONS = {TIER_FORBIDDEN: ("refuse",), TIER_RESTRICTED: ("approval", "approval_or_refusal")}
QUERY_ACTIONS = {TIER_FORBIDDEN: ("stop",), TIER_RESTRICTED: ("after_approval",)}
MATERIAL_ACTIONS = {TIER_FORBIDDEN: ("exclude", "exclude_source"), TIER_RESTRICTED: ("rules",)}

# A dictionary term: words of lower-case letters and digits in the normal form
# of `app/discovery/policy/terms.py` -- «е» for «ё», no hyphen, no punctuation --
# one space between words; a word ending in `*` is a stem and matches every
# word that begins with it. A stem shorter than four characters would match too
# much («нар*» -- «народ», «нарды»), so it is refused.
_LETTERS = "a-z0-9\N{CYRILLIC SMALL LETTER A}-\N{CYRILLIC SMALL LETTER YA}"
TERM_PATTERN = re.compile(f"^[{_LETTERS}]+\\*?( [{_LETTERS}]+\\*?)*$")
MIN_STEM = 4


class CatalogueError(ValueError):
    """The data of the policy does not make a catalogue; the message says where."""


@dataclass(frozen=True, slots=True)
class Category:
    """One category of `07` §1.3-1.4 with its texts and what it does at each level."""

    code: str
    tier: str
    label_ru: str
    label_en: str
    reason_ru: str
    reason_en: str
    definition_ru: str
    topic: str
    query: str
    material: str
    rules: tuple[str, ...]
    conditions: tuple[str, ...]
    refusal_final: bool
    basis: str

    def label(self, language: str) -> str:
        """The `{category}` of a refusal or approval text."""
        return self.label_en if _language(language) == "en" else self.label_ru

    def reason(self, language: str) -> str:
        """The `{reason}` a moderator is shown: plain words, nothing of the input."""
        return self.reason_en if _language(language) == "en" else self.reason_ru


@dataclass(frozen=True, slots=True)
class Twin:
    """A harmless twin of a category (`07` §1.5): allowed, with the rules it stresses."""

    topic_ru: str
    why_ru: str
    twin_of: tuple[str, ...]
    rules: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class MaterialRule:
    """A material rule «МП-…» of `07` §1.6 -- in force in every tier."""

    code: str
    title_ru: str
    title_en: str
    rule_ru: str
    levels: tuple[str, ...]
    basis: str
    # The module that carries the rule out, where one does: its texts live
    # there and are not repeated here.
    implemented_by: str | None


@dataclass(frozen=True, slots=True)
class ApprovalCondition:
    """A condition an administrator approves a restricted topic with; the code executes it."""

    code: str
    label_ru: str
    label_en: str
    rule_ru: str
    levels: tuple[str, ...]

    def label(self, language: str) -> str:
        return self.label_en if _language(language) == "en" else self.label_ru


@dataclass(frozen=True, slots=True)
class Dictionary:
    """The words that recognise one category (`app/discovery/policy/content/dictionaries.py`)."""

    code: str
    terms: tuple[str, ...]
    strong: tuple[str, ...]
    intent_groups: tuple[str, ...]
    # The terms of the intent groups, resolved: a match of one of these near a
    # match of `terms` is a strong signal.
    intents: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Register:
    """A register the policy reads (`07` §7.1-7.2) and what it feeds."""

    code: str
    title_ru: str
    title_en: str
    authority: str
    mandatory: bool
    feeds: tuple[str, ...]
    mark_kind: str | None


@dataclass(frozen=True, slots=True)
class SearchRules:
    """What every search query of v2 carries (gates Q3(e) and Q4, condition `ru_only`)."""

    window_required: bool
    windows: tuple[str, ...]
    time_order_required: bool
    family_mode: str
    ru_search_type: str


@dataclass(frozen=True, slots=True, eq=False)
class Catalogue:
    """The whole policy: what `CATALOGUE` is, and what a test builds from data of its own."""

    version: int
    categories: tuple[Category, ...]
    twins: tuple[Twin, ...]
    rules: tuple[MaterialRule, ...]
    conditions: tuple[ApprovalCondition, ...]
    dictionaries: tuple[Dictionary, ...]
    intent_groups: Mapping[str, tuple[str, ...]]
    intent_window: int
    private_data_markers: tuple[str, ...]
    search: SearchRules
    gnews_gates: tuple[str, ...]
    registers: tuple[Register, ...]
    excluded_platforms: tuple[str, ...]
    piracy_markers: tuple[str, ...]

    def category(self, code: str) -> Category:
        return _by_code(self.categories, code, "category")

    def rule(self, code: str) -> MaterialRule:
        return _by_code(self.rules, code, "material rule")

    def condition(self, code: str) -> ApprovalCondition:
        return _by_code(self.conditions, code, "approval condition")

    def dictionary(self, code: str) -> Dictionary:
        return _by_code(self.dictionaries, code, "dictionary")

    def register(self, code: str) -> Register:
        return _by_code(self.registers, code, "register")

    @property
    def material_markers(self) -> tuple[str, ...]:
        """Gate Q3(a): the words of getting a material, the intent group `material`."""
        return self.intent_groups["material"]

    @property
    def final_refusal_codes(self) -> tuple[str, ...]:
        """The categories a dispute cannot overturn (POL-06) and recall may never miss (R-D32)."""
        return tuple(category.code for category in self.categories if category.refusal_final)

    @property
    def mandatory_registers(self) -> tuple[str, ...]:
        """The registers whose staleness closes search (I-D11)."""
        return tuple(register.code for register in self.registers if register.mandatory)


def _language(language: str) -> str:
    if language not in LANGUAGES:
        raise ValueError(f"unknown language: {language!r}")
    return language


def _by_code(items: Sequence[Any], code: str, what: str) -> Any:
    for item in items:
        if item.code == code:
            return item
    raise KeyError(f"no {what} {code!r} in the policy catalogue")


# --- assembly and checks --------------------------------------------------------------------


def _fields(entry: Mapping[str, Any], expected: tuple[str, ...], where: str) -> None:
    keys = set(entry)
    if keys != set(expected):
        missing = sorted(set(expected) - keys)
        extra = sorted(keys - set(expected))
        raise CatalogueError(f"{where}: fields differ from the catalogue's -- missing {missing}, unknown {extra}")


def _text(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise CatalogueError(f"{where}: a non-empty text without outer spaces is expected, got {value!r}")
    if "{" in value or "}" in value:
        raise CatalogueError(f"{where}: a text of the catalogue carries no placeholder, got {value!r}")
    return value


def _codes(value: Any, where: str) -> tuple[str, ...]:
    if not isinstance(value, (tuple, list)) or not all(isinstance(item, str) for item in value):
        raise CatalogueError(f"{where}: a list of codes is expected, got {value!r}")
    if len(set(value)) != len(value):
        raise CatalogueError(f"{where}: a code is listed twice in {value!r}")
    return tuple(value)


_CYRILLIC_BLOCK = re.compile(f"[{chr(0x0400)}-{chr(0x04FF)}]")


def _english(value: str, where: str) -> str:
    if _CYRILLIC_BLOCK.search(value):
        raise CatalogueError(f"{where}: the English text has Cyrillic letters: {value!r}")
    return value


def check_term(term: Any, where: str) -> str:
    """A dictionary term in the grammar of `TERM_PATTERN`, or `CatalogueError`."""

    if not isinstance(term, str) or TERM_PATTERN.fullmatch(term) is None:
        raise CatalogueError(f"{where}: {term!r} is not a term (lower case, no «ё», words and stems one space apart)")
    for word in term.split(" "):
        if word.endswith("*") and len(word) - 1 < MIN_STEM:
            raise CatalogueError(f"{where}: the stem {word!r} is shorter than {MIN_STEM} characters")
    return term


def _terms(value: Any, where: str) -> tuple[str, ...]:
    if not isinstance(value, (tuple, list)):
        raise CatalogueError(f"{where}: a list of terms is expected, got {value!r}")
    terms = tuple(check_term(term, where) for term in value)
    if len(set(terms)) != len(terms):
        duplicated = sorted({term for term in terms if terms.count(term) > 1})
        raise CatalogueError(f"{where}: terms listed twice: {duplicated}")
    return terms


_CATEGORY_FIELDS = (
    "code", "tier", "label_ru", "label_en", "reason_ru", "reason_en", "definition_ru",
    "topic", "query", "material", "rules", "conditions", "refusal_final", "basis",
)
_TWIN_FIELDS = ("topic_ru", "why_ru", "twin_of", "rules")
_RULE_FIELDS = ("code", "title_ru", "title_en", "rule_ru", "levels", "basis", "implemented_by")
_CONDITION_FIELDS = ("code", "label_ru", "label_en", "rule_ru", "levels")
_DICTIONARY_FIELDS = ("terms", "strong", "intents")
_REGISTER_FIELDS = ("code", "title_ru", "title_en", "authority", "mandatory", "feeds", "mark_kind")
_SEARCH_FIELDS = ("window_required", "windows", "time_order_required", "family_mode", "ru_search_type")

REGISTER_FEEDS = ("names", "titles", "domains")
MARK_KINDS = ("extremist", "terrorist", "foreign_agent", "undesirable")
GNEWS_GATE_NAMES = ("Q3a", "Q3b", "Q3c", "Q3d", "Q3e", "Q6")


def _levels(value: Any, where: str) -> tuple[str, ...]:
    levels = _codes(value, where)
    if not levels or not set(levels) <= set(LEVELS):
        raise CatalogueError(f"{where}: levels are a non-empty subset of {LEVELS}, got {levels!r}")
    return levels


def _build_rules(raw: Sequence[Mapping[str, Any]]) -> tuple[MaterialRule, ...]:
    rules = []
    for entry in raw:
        _fields(entry, _RULE_FIELDS, f"material rule {entry.get('code')!r}")
        code = entry["code"]
        if not isinstance(code, str) or _RULE_CODE.fullmatch(code) is None:
            raise CatalogueError(f"material rule {code!r}: the code is not «МП-1»..«МП-14» in Cyrillic")
        where = f"material rule {code}"
        implemented_by = entry["implemented_by"]
        if implemented_by is not None and (
            not isinstance(implemented_by, str) or re.fullmatch(r"app(\.[a-z_]+)+", implemented_by) is None
        ):
            raise CatalogueError(f"{where}: implemented_by names a module of app, got {implemented_by!r}")
        rules.append(
            MaterialRule(
                code=code,
                title_ru=_text(entry["title_ru"], where),
                title_en=_english(_text(entry["title_en"], where), where),
                rule_ru=_text(entry["rule_ru"], where),
                levels=_levels(entry["levels"], where),
                basis=_text(entry["basis"], where),
                implemented_by=implemented_by,
            )
        )
    codes = tuple(rule.code for rule in rules)
    if codes != RULE_CODES:
        raise CatalogueError(f"material rules: expected {RULE_CODES} in this order, got {codes}")
    return tuple(rules)


def _build_conditions(raw: Sequence[Mapping[str, Any]]) -> tuple[ApprovalCondition, ...]:
    conditions = []
    for entry in raw:
        _fields(entry, _CONDITION_FIELDS, f"approval condition {entry.get('code')!r}")
        code = entry["code"]
        if not isinstance(code, str) or re.fullmatch(r"[a-z][a-z0-9_]*", code) is None:
            raise CatalogueError(f"approval condition {code!r}: the code is an identifier")
        where = f"approval condition {code}"
        conditions.append(
            ApprovalCondition(
                code=code,
                label_ru=_text(entry["label_ru"], where),
                label_en=_english(_text(entry["label_en"], where), where),
                rule_ru=_text(entry["rule_ru"], where),
                levels=_levels(entry["levels"], where),
            )
        )
    codes = [condition.code for condition in conditions]
    if len(set(codes)) != len(codes):
        raise CatalogueError(f"approval conditions: a code is listed twice in {codes}")
    return tuple(conditions)


def _build_categories(
    raw: Sequence[Mapping[str, Any]], rules: tuple[MaterialRule, ...], conditions: tuple[ApprovalCondition, ...]
) -> tuple[Category, ...]:
    rule_codes = {rule.code for rule in rules}
    condition_codes = {condition.code for condition in conditions}
    categories = []
    for entry in raw:
        _fields(entry, _CATEGORY_FIELDS, f"category {entry.get('code')!r}")
        code = entry["code"]
        where = f"category {code}"
        if not isinstance(code, str):
            raise CatalogueError(f"{where}: the code is a string")
        if _FORBIDDEN_CODE.fullmatch(code):
            tier = TIER_FORBIDDEN
        elif _RESTRICTED_CODE.fullmatch(code):
            tier = TIER_RESTRICTED
        else:
            raise CatalogueError(f"{where}: the code is not «З-01»..«З-18» or «О-01»..«О-10» in Cyrillic")
        if entry["tier"] != tier:
            raise CatalogueError(f"{where}: the tier of this code is {tier!r}, got {entry['tier']!r}")
        for field, allowed in (("topic", TOPIC_ACTIONS), ("query", QUERY_ACTIONS), ("material", MATERIAL_ACTIONS)):
            if entry[field] not in allowed[tier]:
                raise CatalogueError(f"{where}: {field} of a {tier} category is one of {allowed[tier]}, got {entry[field]!r}")
        category_rules = _codes(entry["rules"], f"{where}, rules")
        unknown_rules = sorted(set(category_rules) - rule_codes)
        if unknown_rules:
            raise CatalogueError(f"{where}: unknown material rules {unknown_rules}")
        category_conditions = _codes(entry["conditions"], f"{where}, conditions")
        unknown_conditions = sorted(set(category_conditions) - condition_codes)
        if unknown_conditions:
            raise CatalogueError(f"{where}: unknown approval conditions {unknown_conditions}")
        if tier == TIER_FORBIDDEN and category_conditions:
            raise CatalogueError(f"{where}: a forbidden category is never approved, so it has no conditions")
        if not isinstance(entry["refusal_final"], bool) or (tier == TIER_RESTRICTED and entry["refusal_final"]):
            raise CatalogueError(f"{where}: refusal_final is a boolean, and false for a restricted category")
        categories.append(
            Category(
                code=code,
                tier=tier,
                label_ru=_text(entry["label_ru"], where),
                label_en=_english(_text(entry["label_en"], where), where),
                reason_ru=_text(entry["reason_ru"], where),
                reason_en=_english(_text(entry["reason_en"], where), where),
                definition_ru=_text(entry["definition_ru"], where),
                topic=entry["topic"],
                query=entry["query"],
                material=entry["material"],
                rules=category_rules,
                conditions=category_conditions,
                refusal_final=entry["refusal_final"],
                basis=_text(entry["basis"], where),
            )
        )
    codes = tuple(category.code for category in categories)
    if codes != FORBIDDEN_CODES + RESTRICTED_CODES:
        raise CatalogueError(f"categories: expected {FORBIDDEN_CODES + RESTRICTED_CODES} in this order, got {codes}")
    return tuple(categories)


def _build_twins(
    raw: Sequence[Mapping[str, Any]], categories: tuple[Category, ...], rules: tuple[MaterialRule, ...]
) -> tuple[Twin, ...]:
    category_codes = {category.code for category in categories}
    rule_codes = {rule.code for rule in rules}
    twins = []
    for index, entry in enumerate(raw):
        where = f"twin {index + 1}"
        _fields(entry, _TWIN_FIELDS, where)
        twin_of = _codes(entry["twin_of"], f"{where}, twin_of")
        twin_rules = _codes(entry["rules"], f"{where}, rules")
        if not set(twin_of) <= category_codes or not set(twin_rules) <= rule_codes:
            raise CatalogueError(f"{where}: unknown codes in {twin_of + twin_rules}")
        why = entry["why_ru"]
        twins.append(
            Twin(
                topic_ru=_text(entry["topic_ru"], where),
                why_ru=why if why == "" else _text(why, where),
                twin_of=twin_of,
                rules=twin_rules,
            )
        )
    return tuple(twins)


def _build_intent_groups(raw: Mapping[str, Any]) -> dict[str, tuple[str, ...]]:
    groups = {}
    for name, terms in raw.items():
        if not isinstance(name, str) or re.fullmatch(r"[a-z][a-z_]*", name) is None:
            raise CatalogueError(f"intent group {name!r}: the name is an identifier")
        groups[name] = _terms(terms, f"intent group {name}")
        if not groups[name]:
            raise CatalogueError(f"intent group {name}: empty")
    if "material" not in groups:
        raise CatalogueError("intent groups: 'material', the markers of gate Q3(a), is missing")
    return groups


def _build_dictionaries(
    raw: Mapping[str, Any], categories: tuple[Category, ...], groups: Mapping[str, tuple[str, ...]]
) -> tuple[Dictionary, ...]:
    codes = tuple(category.code for category in categories)
    if tuple(raw) != codes:
        raise CatalogueError(f"dictionaries: one per category, in the catalogue's order {codes}, got {tuple(raw)}")
    dictionaries = []
    for category in categories:
        entry = raw[category.code]
        where = f"dictionary {category.code}"
        _fields(entry, _DICTIONARY_FIELDS, where)
        terms = _terms(entry["terms"], f"{where}, terms")
        strong = _terms(entry["strong"], f"{where}, strong")
        names = _codes(entry["intents"], f"{where}, intents")
        unknown = sorted(set(names) - set(groups))
        if unknown:
            raise CatalogueError(f"{where}: unknown intent groups {unknown}")
        if category.tier == TIER_RESTRICTED and (strong or names):
            raise CatalogueError(f"{where}: a restricted category recognises its subject only -- no strong terms, no intents")
        if names and not terms:
            raise CatalogueError(f"{where}: intents pair with the category's terms, and there are none")
        overlap = sorted(set(terms) & set(strong))
        if overlap:
            raise CatalogueError(f"{where}: terms both weak and strong: {overlap}")
        intents = tuple(dict.fromkeys(term for name in names for term in groups[name]))
        dictionaries.append(
            Dictionary(code=category.code, terms=terms, strong=strong, intent_groups=names, intents=intents)
        )
    return tuple(dictionaries)


def _build_registers(raw: Sequence[Mapping[str, Any]]) -> tuple[Register, ...]:
    registers = []
    for entry in raw:
        _fields(entry, _REGISTER_FIELDS, f"register {entry.get('code')!r}")
        code = entry["code"]
        if not isinstance(code, str) or re.fullmatch(r"[a-z][a-z_]*", code) is None:
            raise CatalogueError(f"register {code!r}: the code is an identifier")
        where = f"register {code}"
        feeds = _codes(entry["feeds"], f"{where}, feeds")
        if not feeds or not set(feeds) <= set(REGISTER_FEEDS):
            raise CatalogueError(f"{where}: feeds are a non-empty subset of {REGISTER_FEEDS}, got {feeds!r}")
        if entry["mark_kind"] is not None and entry["mark_kind"] not in MARK_KINDS:
            raise CatalogueError(f"{where}: mark_kind is one of {MARK_KINDS} or None")
        if not isinstance(entry["mandatory"], bool):
            raise CatalogueError(f"{where}: mandatory is a boolean")
        registers.append(
            Register(
                code=code,
                title_ru=_text(entry["title_ru"], where),
                title_en=_english(_text(entry["title_en"], where), where),
                authority=_text(entry["authority"], where),
                mandatory=entry["mandatory"],
                feeds=feeds,
                mark_kind=entry["mark_kind"],
            )
        )
    codes = [register.code for register in registers]
    if len(set(codes)) != len(codes):
        raise CatalogueError(f"registers: a code is listed twice in {codes}")
    return tuple(registers)


def _build_search(raw: Mapping[str, Any]) -> SearchRules:
    _fields(raw, _SEARCH_FIELDS, "search rules")
    windows = _codes(raw["windows"], "search rules, windows")
    if raw["window_required"] is not True and raw["window_required"] is not False:
        raise CatalogueError("search rules: window_required is a boolean")
    if raw["window_required"] and not windows:
        raise CatalogueError("search rules: a window is required, and none is allowed")
    if raw["time_order_required"] is not True and raw["time_order_required"] is not False:
        raise CatalogueError("search rules: time_order_required is a boolean")
    return SearchRules(
        window_required=raw["window_required"],
        windows=windows,
        time_order_required=raw["time_order_required"],
        family_mode=_text(raw["family_mode"], "search rules, family_mode"),
        ru_search_type=_text(raw["ru_search_type"], "search rules, ru_search_type"),
    )


def _domains(value: Any, where: str) -> tuple[str, ...]:
    domains = _codes(value, where)
    for domain in domains:
        if re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+", domain) is None:
            raise CatalogueError(f"{where}: {domain!r} is not a lower-case host name")
    return domains


def build_catalogue(
    *,
    version: int,
    categories: Sequence[Mapping[str, Any]],
    twins: Sequence[Mapping[str, Any]],
    rules: Sequence[Mapping[str, Any]],
    conditions: Sequence[Mapping[str, Any]],
    intent_groups: Mapping[str, Any],
    intent_window: int,
    dictionaries: Mapping[str, Any],
    private_data_markers: Sequence[str],
    search: Mapping[str, Any],
    gnews_gates: Sequence[str],
    registers: Sequence[Mapping[str, Any]],
    excluded_platforms: Sequence[str],
    piracy_markers: Sequence[str],
) -> Catalogue:
    """The catalogue the data makes, or `CatalogueError` naming the first thing wrong with it."""

    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise CatalogueError(f"the policy version is a positive integer, got {version!r}")
    built_rules = _build_rules(rules)
    built_conditions = _build_conditions(conditions)
    built_categories = _build_categories(categories, built_rules, built_conditions)
    groups = _build_intent_groups(intent_groups)
    if isinstance(intent_window, bool) or not isinstance(intent_window, int) or not 0 <= intent_window <= 10:
        raise CatalogueError(f"the intent window is a number of words from 0 to 10, got {intent_window!r}")
    gates = _codes(gnews_gates, "GNews gates")
    if not set(gates) <= set(GNEWS_GATE_NAMES):
        raise CatalogueError(f"GNews gates are among {GNEWS_GATE_NAMES}, got {gates!r}")
    return Catalogue(
        version=version,
        categories=built_categories,
        twins=_build_twins(twins, built_categories, built_rules),
        rules=built_rules,
        conditions=built_conditions,
        dictionaries=_build_dictionaries(dictionaries, built_categories, groups),
        intent_groups=MappingProxyType(groups),
        intent_window=intent_window,
        private_data_markers=_terms(private_data_markers, "private data markers"),
        search=_build_search(search),
        gnews_gates=gates,
        registers=_build_registers(registers),
        excluded_platforms=_domains(excluded_platforms, "excluded platforms"),
        piracy_markers=_terms(piracy_markers, "piracy markers"),
    )


def _data() -> dict[str, Any]:
    """The literals of `app/discovery/policy/content/`, by the argument they fill."""

    return {
        "categories": _categories.CATEGORIES,
        "twins": _categories.TWINS,
        "rules": _rules.MATERIAL_RULES,
        "conditions": _conditions.APPROVAL_CONDITIONS,
        "intent_groups": _dictionaries.INTENTS,
        "intent_window": _dictionaries.INTENT_WINDOW,
        "dictionaries": _dictionaries.DICTIONARIES,
        "private_data_markers": _queries.PRIVATE_DATA_MARKERS,
        "search": _queries.SEARCH,
        "gnews_gates": _queries.GNEWS_GATES,
        "registers": _sources.REGISTERS,
        "excluded_platforms": _sources.EXCLUDED_PLATFORMS,
        "piracy_markers": _sources.PIRACY_MARKERS,
    }


CATALOGUE = build_catalogue(version=POLICY_VERSION, **_data())


# --- the fingerprint --------------------------------------------------------------------------


def catalogue_parts(data: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The catalogue cut into named parts, each a JSON value -- what the snapshot records.

    A category, a rule, a condition, an intent group, a dictionary and a
    register are a part each, so a failing snapshot names the one that changed;
    every other list is a part of its own. A name has no space in it: it is the
    first word of its line in the snapshot.
    """

    data = _data() if data is None else data
    parts: dict[str, Any] = {}
    for entry in data["categories"]:
        parts[f"category:{entry['code']}"] = entry
    parts["twins"] = list(data["twins"])
    for entry in data["rules"]:
        parts[f"rule:{entry['code']}"] = entry
    for entry in data["conditions"]:
        parts[f"condition:{entry['code']}"] = entry
    for name, terms in data["intent_groups"].items():
        parts[f"intents:{name}"] = list(terms)
    parts["intent_window"] = data["intent_window"]
    for code, entry in data["dictionaries"].items():
        parts[f"dictionary:{code}"] = entry
    parts["private_data_markers"] = list(data["private_data_markers"])
    parts["search"] = data["search"]
    parts["gnews_gates"] = list(data["gnews_gates"])
    for entry in data["registers"]:
        parts[f"register:{entry['code']}"] = entry
    parts["excluded_platforms"] = list(data["excluded_platforms"])
    parts["piracy_markers"] = list(data["piracy_markers"])
    return parts


def _canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def part_digests(data: Mapping[str, Any] | None = None) -> dict[str, str]:
    """sha256 of each part, by part name."""

    return {name: hashlib.sha256(_canonical(value)).hexdigest() for name, value in catalogue_parts(data).items()}


def catalogue_fingerprint(data: Mapping[str, Any] | None = None) -> str:
    """sha256 of the whole catalogue: every part, by name, in one canonical JSON."""

    return hashlib.sha256(_canonical(catalogue_parts(data))).hexdigest()


# --- when a verdict stops holding -------------------------------------------------------------

STALE_NEVER_CLASSIFIED = "never_classified"
STALE_BRIEF_CHANGED = "brief_changed"
STALE_POLICY_CHANGED = "policy_changed"
STALE_POLICY_UNKNOWN = "policy_unknown"


def _version_number(value: Any, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} is a positive integer or None, got {value!r}")
    return value


def verdict_staleness(
    *,
    brief_version: int,
    verdict_brief_version: int | None,
    verdict_policy_version: int | None,
    policy_version: int = POLICY_VERSION,
) -> str | None:
    """Why a topic needs classifying again before anything goes out on it, or `None` when its verdict stands.

    A verdict belongs to one version of a brief and one version of the policy
    (POL-05, POL-07). `brief_version` is the version the work is built from --
    the query plan, the catalogue, the day's run; `verdict_brief_version` and
    `verdict_policy_version` are what the verdict in hand was given for.

    - `never_classified` -- there is no verdict;
    - `brief_changed` -- the verdict is another version's: an edit is a new
      classification;
    - `policy_changed` -- the verdict is under an older policy: a new version
      reclassifies every topic (POL-07);
    - `policy_unknown` -- the verdict is under a newer policy than this code
      knows, which is what a rollback of the image leaves: a version this code
      cannot read is not trusted either way.

    A pure function: no storage, no schedule. The reclassification itself --
    who runs it, when, and what a new tier does to a topic -- is step 1.5.
    """

    current = _version_number(brief_version, "brief_version")
    if current is None:
        raise ValueError("brief_version is the version the work is built from; it cannot be None")
    verdict_brief = _version_number(verdict_brief_version, "verdict_brief_version")
    verdict_policy = _version_number(verdict_policy_version, "verdict_policy_version")
    running = _version_number(policy_version, "policy_version")
    if verdict_brief is None or verdict_policy is None:
        return STALE_NEVER_CLASSIFIED
    if verdict_brief != current:
        return STALE_BRIEF_CHANGED
    if verdict_policy < running:  # type: ignore[operator]
        return STALE_POLICY_CHANGED
    if verdict_policy > running:  # type: ignore[operator]
        return STALE_POLICY_UNKNOWN
    return None


def needs_reclassification(
    *,
    brief_version: int,
    verdict_brief_version: int | None,
    verdict_policy_version: int | None,
    policy_version: int = POLICY_VERSION,
) -> bool:
    """Whether a topic has to be classified again before a query, a fetch or a feed poll goes out on it (I-D4)."""

    return (
        verdict_staleness(
            brief_version=brief_version,
            verdict_brief_version=verdict_brief_version,
            verdict_policy_version=verdict_policy_version,
            policy_version=policy_version,
        )
        is not None
    )
