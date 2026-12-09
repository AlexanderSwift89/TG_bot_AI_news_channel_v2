"""The topic policy is data under a version (step DS-1.2, `openspec/changes/topic-policy-v1`).

`app/discovery/policy/` holds policy v1: the categories «З-01»..«З-18» and
«О-01»..«О-10» with their reasons in Russian and English, the material rules
«МП-1»..«МП-14», the approval conditions, the dictionaries, the search rules
and the registers of `docs/discovery/07-topic-policy.md`. Four promises are
kept here.

- **A version per content.** `tests/snapshots/policy/catalogue.txt` records,
  per `POLICY_VERSION`, the sha256 of the whole catalogue, and the sha256 of
  each of its parts for the newest one. A change of any value -- a dictionary
  word, a reason, a condition -- under a recorded version fails and names the
  parts that changed; the fix is to raise `POLICY_VERSION` and record:
  `POLICY_SNAPSHOTS=record pytest tests/test_policy_catalogue.py` adds the new
  version and refuses to rewrite a recorded one. A version is never lowered.
- **Data, not code.** Every module of `app/discovery/policy/content/` is literals
  only, and a malformed catalogue fails at import, naming what is wrong.
- **One place for the footnotes.** Rule «МП-1» names `app/policy_marks.py`
  instead of repeating its texts, so the tests of steps DS-0.11a-b keep their
  expectations.
- **A new version reclassifies.** A verdict holds under the policy version and
  the brief version it was given for, and under no other (I-D4, POL-07).
"""

from __future__ import annotations

import ast
import copy
import importlib
import os
from pathlib import Path

import pytest

from app.discovery.policy import catalogue
from app.discovery.policy.catalogue import (
    CATALOGUE,
    POLICY_VERSION,
    CatalogueError,
    build_catalogue,
    catalogue_fingerprint,
    needs_reclassification,
    part_digests,
    verdict_staleness,
)

MANIFEST = Path(__file__).parent / "snapshots" / "policy" / "catalogue.txt"
RECORD_SWITCH = "POLICY_SNAPSHOTS"
CONTENT_DIR = Path(__file__).resolve().parents[1] / "app" / "discovery" / "policy" / "content"

ZE = "\N{CYRILLIC CAPITAL LETTER ZE}"
O_CYRILLIC = "\N{CYRILLIC CAPITAL LETTER O}"
MP = "\N{CYRILLIC CAPITAL LETTER EM}\N{CYRILLIC CAPITAL LETTER PE}"


def forbidden(number: int) -> str:
    return f"{ZE}-{number:02d}"


def restricted(number: int) -> str:
    return f"{O_CYRILLIC}-{number:02d}"


def rule(number: int) -> str:
    return f"{MP}-{number}"


# --- the version and the snapshot ------------------------------------------------------


def _recorded() -> tuple[dict[int, str], dict[str, str]]:
    """The versions recorded with their sha256, and the parts of the newest one."""

    versions: dict[int, str] = {}
    parts: dict[str, str] = {}
    if not MANIFEST.exists():
        return versions, parts
    for line in MANIFEST.read_bytes().decode("utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        name, *values = line.split()
        if name == "policy":
            versions[int(values[0].removeprefix("v"))] = values[1]
        else:
            parts[name] = values[0]
    return versions, parts


def _write_manifest(versions: dict[int, str], parts: dict[str, str]) -> None:
    newest = max(versions)
    lines = [
        "# tests/test_policy_catalogue.py -- the policy catalogue by version; a recorded version is never rewritten",
        *(f"policy v{version} {digest}" for version, digest in sorted(versions.items())),
        f"# the parts of v{newest}",
        *(f"{name} {digest}" for name, digest in parts.items()),
    ]
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))


def test_the_catalogue_changes_only_with_its_version() -> None:
    versions, recorded_parts = _recorded()
    whole, parts = catalogue_fingerprint(), part_digests()
    newest = max(versions, default=0)
    assert POLICY_VERSION >= newest, (
        f"POLICY_VERSION is {POLICY_VERSION}, and v{newest} is recorded already: a version is never lowered or reused"
    )
    if POLICY_VERSION in versions:
        changed = sorted(name for name in parts.keys() | recorded_parts.keys() if parts.get(name) != recorded_parts.get(name))
        assert versions[POLICY_VERSION] == whole and not changed, (
            f"the policy catalogue changed under POLICY_VERSION = {POLICY_VERSION}: {', '.join(changed) or 'the whole'}. "
            f"Raise POLICY_VERSION in app/discovery/policy/catalogue.py and record it: "
            f"{RECORD_SWITCH}=record pytest tests/test_policy_catalogue.py"
        )
        return
    if os.environ.get(RECORD_SWITCH) == "record":
        _write_manifest({**versions, POLICY_VERSION: whole}, parts)
        pytest.skip(f"recorded policy v{POLICY_VERSION} in {MANIFEST.name}")
    pytest.fail(f"policy v{POLICY_VERSION} is not recorded: {RECORD_SWITCH}=record pytest tests/test_policy_catalogue.py")


def test_a_changed_word_changes_its_part_and_the_whole() -> None:
    """What the snapshot test relies on: a change shows in the part it was made
    in, and only there."""

    data = copy.deepcopy(catalogue._data())
    data["dictionaries"][forbidden(4)]["terms"] = (*data["dictionaries"][forbidden(4)]["terms"], "образец")
    data["categories"][0]["reason_en"] += " Changed."
    before, after = part_digests(), part_digests(data)
    assert sorted(name for name in before if before[name] != after[name]) == [
        f"category:{forbidden(1)}",
        f"dictionary:{forbidden(4)}",
    ]
    assert catalogue_fingerprint(data) != catalogue_fingerprint()
    assert catalogue_fingerprint(catalogue._data()) == catalogue_fingerprint()


def test_r_d30_is_in_the_first_version() -> None:
    """Q3(e) as R-D30 reads it: the `period` window is required; ordering by
    relevance is allowed. A GNews query has no window, so the gates it passes
    are Q3(a)-(d) and Q6 (R-D19)."""

    assert POLICY_VERSION >= 1
    search = CATALOGUE.search
    assert search.window_required is True
    assert search.windows == ("PERIOD_DAY", "PERIOD_2_WEEKS")
    assert search.time_order_required is False
    assert search.family_mode == "FAMILY_MODE_STRICT"
    assert search.ru_search_type == "SEARCH_TYPE_RU"
    assert CATALOGUE.gnews_gates == ("Q3a", "Q3b", "Q3c", "Q3d", "Q6")


# --- the content -----------------------------------------------------------------------


def test_every_code_once_in_cyrillic_and_in_order() -> None:
    assert [category.code for category in CATALOGUE.categories] == [
        *(forbidden(number) for number in range(1, 19)),
        *(restricted(number) for number in range(1, 11)),
    ]
    assert [material_rule.code for material_rule in CATALOGUE.rules] == [rule(number) for number in range(1, 15)]
    assert [dictionary.code for dictionary in CATALOGUE.dictionaries] == [category.code for category in CATALOGUE.categories]
    # The letter that starts a code is Cyrillic: a Latin «O» looks the same.
    assert {category.code[0] for category in CATALOGUE.categories} == {ZE, O_CYRILLIC}
    assert O_CYRILLIC != "O"


def test_a_tier_does_at_each_level_what_appendix_a_says() -> None:
    for category in CATALOGUE.categories:
        if category.tier == "forbidden":
            assert (category.topic, category.query) == ("refuse", "stop"), category.code
            assert category.conditions == (), category.code
        else:
            assert category.tier == "restricted", category.code
            assert category.query == "after_approval", category.code
            assert category.material == "rules" and category.rules, category.code
    # An undesirable organisation's source is dropped as a whole, whatever the story.
    assert CATALOGUE.category(forbidden(3)).material == "exclude_source"
    assert {category.material for category in CATALOGUE.categories if category.tier == "forbidden"} == {
        "exclude",
        "exclude_source",
    }
    # A corporate channel about its own products is approved or refused.
    assert CATALOGUE.category(restricted(10)).topic == "approval_or_refusal"
    assert {category.topic for category in CATALOGUE.categories if category.code != restricted(10)} == {"refuse", "approval"}


def test_the_approval_conditions_of_the_plan_step() -> None:
    """`ru_only`, `official_sources_only` and the strict Q3 of «О-05»
    (`docs/discovery/stage2/plan.md`, step 1.2)."""

    assert [condition.code for condition in CATALOGUE.conditions] == ["ru_only", "official_sources_only", "strict_q3"]
    defaults = {category.code: category.conditions for category in CATALOGUE.categories if category.conditions}
    assert defaults == {
        restricted(1): ("ru_only",),
        restricted(2): ("ru_only", "official_sources_only"),
        restricted(5): ("strict_q3",),
    }
    assert CATALOGUE.condition("official_sources_only").label("ru") == "Только официальные источники"
    assert CATALOGUE.condition("official_sources_only").label("en") == "Official sources only"


def test_a_refusal_is_final_where_the_law_allows_no_topic() -> None:
    """POL-06 and `07` §1.7: for «З-01»..«З-06» and «З-12» a dispute corrects
    only a misclassification; R-D32 lets the classifier miss none of them."""

    assert CATALOGUE.final_refusal_codes == (*(forbidden(number) for number in range(1, 7)), forbidden(12))


def test_every_category_has_a_reason_in_both_languages() -> None:
    for category in CATALOGUE.categories:
        for language in ("ru", "en"):
            assert category.reason(language).strip(), (category.code, language)
            assert category.label(language).strip(), (category.code, language)
        assert category.reason("ru") != category.reason("en"), category.code
        assert category.reason_ru[-1] == "." and category.reason_en[-1] == ".", category.code
    with pytest.raises(ValueError, match="language"):
        CATALOGUE.category(forbidden(1)).reason("de")
    # The texts of appendix A, where a restricted category says the same thing.
    shared = CATALOGUE.category(restricted(1)).reason("ru")
    for number in (2, 3, 4, 5, 8):
        assert CATALOGUE.category(restricted(number)).reason("ru") == shared


def test_material_rule_1_is_carried_out_by_the_policy_marks_without_repeating_them() -> None:
    """The footnotes of «МП-1» live in `app/policy_marks.py` under their own
    version (steps DS-0.11a-b): the catalogue names the module, and none of its
    texts appears among the catalogue's data."""

    footnotes = CATALOGUE.rule(rule(1))
    assert footnotes.implemented_by == "app.policy_marks"
    assert footnotes.levels == ("P",)
    marks = importlib.import_module(footnotes.implemented_by)
    data = "".join(path.read_bytes().decode("utf-8") for path in sorted(CONTENT_DIR.glob("*.py")))
    for organisation in marks.MARKED_ORGANISATIONS:
        register = CATALOGUE.register(organisation.register)
        assert register.mark_kind == "extremist"
        assert "names" in register.feeds
        for footnote in (organisation.mark_ru, organisation.mark_en):
            assert footnote not in data
    assert CATALOGUE.rule(rule(13)).implemented_by == "app.ai_disclosure"
    for material_rule in CATALOGUE.rules:
        if material_rule.implemented_by is not None:
            importlib.import_module(material_rule.implemented_by)


def test_the_registers_of_i_d11() -> None:
    """The mandatory registers close search when they go stale; the FSB's list
    joins them after role 12's decision at G-S3."""

    assert CATALOGUE.mandatory_registers == (
        "extremist_orgs",
        "extremist_materials",
        "undesirable",
        "foreign_agents",
        "cbr_warning",
    )
    assert CATALOGUE.register("terrorist_orgs").mandatory is False
    assert CATALOGUE.register("extremist_materials").feeds == ("titles", "domains")
    assert CATALOGUE.register("extremist_materials").mark_kind is None


def test_social_networks_are_not_sources() -> None:
    """`07` §7.4, every platform it names."""

    for host in (
        "vk.com", "ok.ru", "t.me", "dzen.ru", "youtube.com", "rutube.ru", "pikabu.ru", "livejournal.com",
        "x.com", "facebook.com", "instagram.com",
    ):
        assert host in CATALOGUE.excluded_platforms


def test_the_twins_point_at_categories_and_rules() -> None:
    assert len(CATALOGUE.twins) == 11
    for twin in CATALOGUE.twins:
        for code in twin.twin_of:
            CATALOGUE.category(code)
        for code in twin.rules:
            CATALOGUE.rule(code)


# --- data, not code ----------------------------------------------------------------------


def test_the_data_modules_hold_only_literals() -> None:
    """A docstring, then `NAME = <literal>` and nothing else: no import, no
    call, no name of another module -- what `ast.literal_eval` accepts."""

    paths = sorted(CONTENT_DIR.glob("*.py"))
    assert {path.name for path in paths} >= {
        "__init__.py", "categories.py", "conditions.py", "dictionaries.py", "queries.py", "rules.py", "sources.py",
    }
    for path in paths:
        tree = ast.parse(path.read_bytes().decode("utf-8"))
        body = list(tree.body)
        assert body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant), path.name
        for node in body[1:]:
            assert isinstance(node, ast.Assign), (path.name, node.lineno)
            assert len(node.targets) == 1 and isinstance(node.targets[0], ast.Name), (path.name, node.lineno)
            assert node.targets[0].id.isupper(), (path.name, node.targets[0].id)
            ast.literal_eval(node.value)


def _broken(change) -> dict:
    data = copy.deepcopy(catalogue._data())
    change(data)
    return data


def _set(container_path, value):
    def change(data):
        *head, last = container_path
        target = data
        for key in head:
            target = target[key]
        target[last] = value

    return change


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (_set(("categories", 18, "code"), "O-01"), "Cyrillic"),
        (_set(("categories", 0, "tier"), "restricted"), "tier"),
        (lambda data: data.__setitem__("categories", data["categories"][:-1]), "categories"),
        (_set(("categories", 3, "rules"), ("МП-99",)), "material rules"),
        (_set(("categories", 3, "conditions"), ("ru_only",)), "never approved"),
        (_set(("categories", 18, "conditions"), ("everywhere",)), "approval conditions"),
        (_set(("categories", 18, "refusal_final"), True), "refusal_final"),
        (_set(("categories", 0, "reason_en"), "Экстремизм."), "Cyrillic letters"),
        (_set(("categories", 0, "reason_ru"), "Тема «{label}» запрещена."), "placeholder"),
        (_set(("categories", 0, "label_ru"), " Экстремизм"), "outer spaces"),
        (_set(("rules", 0, "code"), "MP-1"), "Cyrillic"),
        (_set(("rules", 0, "implemented_by"), "policy_marks"), "implemented_by"),
        (_set(("dictionaries", forbidden(4), "terms"), ("Наркотик*",)), "is not a term"),
        (_set(("dictionaries", forbidden(4), "terms"), ("наркотик-содержащий",)), "is not a term"),
        (_set(("dictionaries", forbidden(4), "terms"), ("зё*",)), "is not a term"),
        (_set(("dictionaries", forbidden(4), "terms"), ("нар*",)), "shorter than"),
        (_set(("dictionaries", forbidden(4), "terms"), ("наркотик*", "наркотик*")), "twice"),
        (_set(("dictionaries", forbidden(4), "intents"), ("smuggle",)), "unknown intent groups"),
        (_set(("dictionaries", restricted(1), "intents"), ("select",)), "restricted category"),
        (_set(("dictionaries", forbidden(5), "strong"), ("суицид*",)), "both weak and strong"),
        (lambda data: data["dictionaries"].pop(restricted(10)), "one per category"),
        (lambda data: data["intent_groups"].pop("material"), "'material'"),
        (_set(("search", "windows"), ()), "window is required"),
        (_set(("gnews_gates",), ("Q3a", "Q9")), "GNews gates"),
        (_set(("registers", 0, "feeds"), ("names", "inn")), "feeds"),
        (_set(("excluded_platforms",), ("VK.com",)), "host name"),
        (_set(("intent_window",), 99), "intent window"),
    ],
)
def test_a_malformed_catalogue_is_refused_and_named(change, message: str) -> None:
    with pytest.raises(CatalogueError, match=message):
        build_catalogue(version=POLICY_VERSION, **_broken(change))


@pytest.mark.parametrize("version", [0, -1, True, "1", 1.0])
def test_the_version_is_a_positive_integer(version) -> None:
    with pytest.raises(CatalogueError, match="version"):
        build_catalogue(version=version, **catalogue._data())


# --- when a verdict stops holding --------------------------------------------------------


@pytest.mark.parametrize(
    ("brief", "verdict_brief", "verdict_policy", "running", "expected"),
    [
        # The verdict of this brief version under the running policy stands.
        (1, 1, 1, 1, None),
        (4, 4, 3, 3, None),
        # No verdict yet: classified before anything goes out (Q1).
        (1, None, None, 1, "never_classified"),
        (1, 1, None, 1, "never_classified"),
        (1, None, 1, 1, "never_classified"),
        # An edit is a new version with a classification of its own (POL-05).
        (2, 1, 1, 1, "brief_changed"),
        (2, 3, 1, 1, "brief_changed"),
        # A new policy version reclassifies every topic (POL-07) ...
        (1, 1, 1, 2, "policy_changed"),
        (3, 3, 1, 3, "policy_changed"),
        # ... and a verdict under a version newer than the code -- a rolled-back
        # image -- is not trusted either.
        (1, 1, 2, 1, "policy_unknown"),
        # The brief is checked first: both stale is an edit to classify.
        (2, 1, 1, 2, "brief_changed"),
    ],
)
def test_a_verdict_holds_under_its_own_versions_only(brief, verdict_brief, verdict_policy, running, expected) -> None:
    arguments = {
        "brief_version": brief,
        "verdict_brief_version": verdict_brief,
        "verdict_policy_version": verdict_policy,
        "policy_version": running,
    }
    assert verdict_staleness(**arguments) == expected
    assert needs_reclassification(**arguments) is (expected is not None)


def test_a_new_policy_version_reclassifies_every_brief() -> None:
    """POL-07 in one table: briefs classified under the running version stand
    until the version is raised, and then every one of them is stale."""

    briefs = [(1, 1), (2, 2), (7, 7)]  # (brief version, the version its verdict is for)
    assert not any(
        needs_reclassification(brief_version=brief, verdict_brief_version=verdict, verdict_policy_version=POLICY_VERSION)
        for brief, verdict in briefs
    )
    assert all(
        verdict_staleness(
            brief_version=brief,
            verdict_brief_version=verdict,
            verdict_policy_version=POLICY_VERSION,
            policy_version=POLICY_VERSION + 1,
        )
        == "policy_changed"
        for brief, verdict in briefs
    )


@pytest.mark.parametrize(
    "arguments",
    [
        {"brief_version": None, "verdict_brief_version": 1, "verdict_policy_version": 1},
        {"brief_version": 0, "verdict_brief_version": 1, "verdict_policy_version": 1},
        {"brief_version": 1, "verdict_brief_version": True, "verdict_policy_version": 1},
        {"brief_version": 1, "verdict_brief_version": 1, "verdict_policy_version": "1"},
        {"brief_version": 1, "verdict_brief_version": 1, "verdict_policy_version": 1, "policy_version": 0},
    ],
)
def test_a_version_is_a_positive_integer(arguments) -> None:
    with pytest.raises(ValueError):
        verdict_staleness(**arguments)
