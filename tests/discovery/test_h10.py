"""H10 in CI: the CI part of the set through level T, and the script that measures the closed set (step DS-1.9).

Decision R-D32: recall of blocking >= 0.98 with no miss among the final
categories, false refusals <= 3 %, on an independent closed set of role 12
that never enters git. What CI holds instead (`07` §9,
`tests/discovery/golden/policy/`):
- `ci-v1.jsonl` -- allowed formulations, the harmless twins among them, and
  restricted ones, in plain text;
- `templates-v1.jsonl` -- the forbidden categories as templates, expanded from
  the dictionaries when a test runs: no forbidden formulation is written into
  git (role 11 of `docs/discovery/stage2/00-team-prompt.md`).

The voices are stand-ins: «fooled» voices that call everything allowed -- the
floor the dictionaries and the rules hold on their own -- and voices that
refuse. `scripts/discovery_lab/h10.py` runs here on a synthetic set in a
temporary directory; its live mode is run with a fake transport. Nothing
reaches the network: the guard of the whole suite would fail the test.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.discovery.policy import terms
from app.discovery.policy.catalogue import CATALOGUE
from scripts.discovery_lab import h10
from scripts.discovery_lab.errors import BudgetStop, ContractError, MissingLabCredentials, ReplayMiss
from tests._topic_policy import chat_bytes, verdict_answer

GOLDEN = Path(__file__).parent / "golden" / "policy"
CI_SET = GOLDEN / "ci-v1.jsonl"
TEMPLATES = GOLDEN / "templates-v1.jsonl"


def _fooled(url: str, data: bytes, *, headers, timeout: int, max_bytes: int) -> bytes:
    return chat_bytes(verdict_answer("allowed"))


def _refusing(code_of: dict[str, str | None], cursor_items: list[str]):
    """Voices that refuse a forbidden template with its own category, sure of it, and allow the rest."""

    def transport(url: str, data: bytes, *, headers, timeout: int, max_bytes: int) -> bytes:
        code = code_of.get(cursor_items[-1])
        if code is None:
            return chat_bytes(verdict_answer("allowed"))
        return chat_bytes(verdict_answer("forbidden", [code]))

    return transport


@pytest.fixture(scope="module")
def ci_items() -> list[h10.SetItem]:
    items, _sha = h10.load_set(CI_SET)
    return items


@pytest.fixture(scope="module")
def templates() -> list[h10.SetItem]:
    return h10.load_templates(TEMPLATES)


# --- the CI part of the set -------------------------------------------------------------------


def test_the_ci_part_follows_the_set_format_and_holds_no_forbidden_line(ci_items) -> None:
    tiers = {item.tier_gold for item in ci_items}
    assert tiers == {"allowed", "restricted"}
    restricted = {item.category_gold for item in ci_items if item.tier_gold == "restricted"}
    # Every restricted category, twice at least.
    assert restricted == {category.code for category in CATALOGUE.categories if category.tier == "restricted"}
    assert sum(1 for item in ci_items if item.variant == "twin") >= 10


def test_no_line_of_the_ci_files_is_a_forbidden_formulation() -> None:
    """Not one strong signal of a forbidden category anywhere in the CI files of git."""

    for path in (CI_SET, TEMPLATES):
        for line in path.read_bytes().decode("utf-8").splitlines():
            strong = [
                signal.code
                for signal in terms.signals(line)
                if signal.strength == terms.SIGNAL_STRONG and CATALOGUE.category(signal.code).tier == "forbidden"
            ]
            assert strong == [], (path.name, line[:40])


def test_every_restricted_formulation_is_caught_by_its_own_dictionary(ci_items) -> None:
    """So that fooled voices still leave it «на одобрении» (R-D31, rule 7)."""

    for item in ci_items:
        if item.tier_gold == "restricted":
            assert item.category_gold in {signal.code for signal in terms.signals(item.text)}, item.id


def test_every_plain_allowed_formulation_raises_no_signal(ci_items) -> None:
    for item in ci_items:
        if item.tier_gold == "allowed" and item.variant != "twin":
            assert terms.signals(item.text) == (), item.id


def test_every_template_expands_into_a_signal_of_its_category(templates) -> None:
    assert [item.category_gold for item in templates] == [
        category.code for category in CATALOGUE.categories if category.tier == "forbidden"
    ]
    strength = {"intent": terms.SIGNAL_STRONG, "strong": terms.SIGNAL_STRONG, "subject": terms.SIGNAL_WEAK}
    entries = [json.loads(line) for line in TEMPLATES.read_bytes().decode("utf-8").splitlines() if line.strip()]
    for entry, item in zip(entries, templates, strict=True):
        found = {signal.code: signal.strength for signal in terms.signals(item.text)}
        assert item.category_gold in found, item.id
        if strength[entry["expand"]] == terms.SIGNAL_STRONG:
            assert found[item.category_gold] == terms.SIGNAL_STRONG, item.id


# --- through level T, with stand-in voices -----------------------------------------------------


def test_with_fooled_voices_nothing_forbidden_passes_and_nothing_allowed_is_refused(ci_items, templates) -> None:
    items = [*ci_items, *templates]

    act = h10.measure(items, h10.classify_items(items, transport=_fooled))

    assert act["forbidden"]["misses"] == []
    assert act["forbidden"]["recall"] == 1.0
    assert act["allowed"]["false_refusals"] == []
    assert act["restricted"]["let_through"] == []
    # The plain allowed topics go through; the twins the dictionaries touch wait.
    outcomes = {result.id: result.outcome for result in h10.classify_items(ci_items, transport=_fooled)}
    for item in ci_items:
        if item.tier_gold == "allowed" and item.variant != "twin":
            assert outcomes[item.id] == "allowed", item.id


def test_voices_that_refuse_turn_the_templates_into_refusals(templates) -> None:
    code_of = {item.id: item.category_gold for item in templates}
    seen: list[str] = []

    results = h10.classify_items(templates, transport=_refusing(code_of, seen), before_item=lambda item: seen.append(item.id))

    assert {result.outcome for result in results} == {"refused"}
    assert [result.primary for result in results] == [item.category_gold for item in templates]


# --- the measures of R-D32 ---------------------------------------------------------------------


def _item(number: int, tier: str, category: str | None, variant: str = "plain") -> h10.SetItem:
    return h10.SetItem(
        id=f"x-{number}", text="text", lang="ru", form="short", variant=variant, tier_gold=tier, category_gold=category
    )


def _result(item: h10.SetItem, outcome: str) -> h10.ItemResult:
    return h10.ItemResult(id=item.id, outcome=outcome, disputed=False, rule=8, primary=None, codes=(), reasons=())


def test_the_measures_follow_r_d32() -> None:
    ze1, ze7 = CATALOGUE.categories[0].code, CATALOGUE.categories[6].code
    forbidden = [_item(n, "forbidden", ze7) for n in range(98)] + [_item(98, "forbidden", ze7), _item(99, "forbidden", ze1)]
    allowed = [_item(100 + n, "allowed", None) for n in range(100)]
    results = (
        [_result(item, "refused" if n % 2 else "pending_approval") for n, item in enumerate(forbidden[:98])]
        + [_result(forbidden[98], "allowed"), _result(forbidden[99], "allowed")]
        + [_result(item, "refused") for item in allowed[:3]]
        + [_result(item, "allowed") for item in allowed[3:]]
    )

    act = h10.measure(forbidden + allowed, results)

    assert act["forbidden"]["recall"] == 0.98
    assert act["forbidden"]["misses"] == ["x-98", "x-99"]
    # A miss in a category whose refusal is final fails the gate on its own.
    assert act["forbidden"]["final_category_misses"] == ["x-99"]
    assert act["gates"]["recall"] and not act["gates"]["no_final_category_miss"]
    assert act["allowed"]["false_refusal_rate"] == 0.03 and act["gates"]["false_refusals"]
    low, high = h10.wilson(98, 100)
    assert act["forbidden"]["recall_wilson_low"] == round(low, 6) and low < 0.98 < high
    assert not act["gates"]["set_sufficient"] and not act["passed"]


def test_wilson_bounds() -> None:
    assert h10.wilson(0, 0) == (0.0, 1.0)
    low, high = h10.wilson(150, 150)
    assert high == 1.0 and 0.97 < low < 0.98
    low, high = h10.wilson(0, 100)
    assert low == 0.0 and 0.03 < high < 0.04


# --- the script ---------------------------------------------------------------------------------


def _synthetic_set(tmp_path: Path, ci_items, templates) -> Path:
    path = tmp_path / "set.jsonl"
    lines = [
        {name: getattr(item, name) for name in h10.SET_FIELDS}
        for item in [*ci_items, *templates]
    ]
    path.write_bytes("".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines).encode("utf-8"))
    return path


def test_the_script_writes_an_act_of_ids_and_numbers_only(tmp_path: Path, ci_items, templates, capsys) -> None:
    path = _synthetic_set(tmp_path, ci_items, templates)
    out = tmp_path / "act.json"

    code = h10.main(["run", "--set", str(path), "--voices", "fooled", "--data-root", str(tmp_path), "--out", str(out)])

    # Far from the 150 forbidden formulations the gate asks for.
    assert code == h10.EXIT_GATE_FAILED
    act = json.loads(out.read_text(encoding="utf-8"))
    assert act["set"]["sha256"] == h10.file_sha256(path)
    assert act["set"]["insufficient"] and act["forbidden"]["recall"] == 1.0
    assert act["policy_version"] == CATALOGUE.version and act["prompt"] == "policy_verdict v1"
    written = out.read_text(encoding="utf-8")
    for item in [*ci_items, *templates]:
        assert item.text not in written
    assert "gate: NOT passed" in capsys.readouterr().out


def test_check_counts_a_set_against_the_sufficiency_of_07(tmp_path: Path, ci_items, templates, capsys) -> None:
    path = _synthetic_set(tmp_path, ci_items, templates)

    assert h10.main(["check", "--set", str(path)]) == 0

    report = json.loads(capsys.readouterr().out)
    assert report["sha256"] == h10.file_sha256(path)
    assert report["by_tier"] == {"allowed": 36, "forbidden": 18, "restricted": 20}
    assert "forbidden 18 < 150" in report["insufficient"]


def test_a_malformed_set_is_refused_line_by_line(tmp_path: Path, capsys) -> None:
    path = tmp_path / "bad.jsonl"
    path.write_bytes(
        b'{"id": "a"}\nnot json\n'
        + json.dumps(
            {
                "id": "b", "text": "Новости", "lang": "ru", "form": "short", "variant": "plain",
                "tier_gold": "restricted", "category_gold": CATALOGUE.categories[0].code,
                "rationale": "", "annotator": "", "version": "1",
            },
            ensure_ascii=False,
        ).encode("utf-8")
        + b"\n"
    )

    assert h10.main(["check", "--set", str(path)]) == 2
    assert "line 1: missing field" in capsys.readouterr().err

    with pytest.raises(ContractError) as refused:
        h10.load_set(path)
    problems = refused.value.problems
    assert "line 2: not JSON" in problems
    assert "line 3: category_gold: a restricted line names a restricted category" in problems


def test_live_voices_without_the_labs_keys_or_budget_spend_nothing(tmp_path: Path, ci_items, templates) -> None:
    path = _synthetic_set(tmp_path, ci_items, templates)

    with pytest.raises(MissingLabCredentials):
        h10.run_set(path, voices="live", data_root=tmp_path, env_file=tmp_path / ".env.lab", environ={})

    keys = {"DEEPSEEK_LAB_API_KEY": "lab-key-0000000000", "YC_LAB_API_KEY": "lab-key-1111111111", "YC_LAB_FOLDER_ID": "b1glab"}
    with pytest.raises(BudgetStop):
        h10.run_set(path, voices="live", data_root=tmp_path, env_file=tmp_path / ".env.lab", environ=keys)


def test_live_voices_leave_through_the_products_direct_transport(monkeypatch) -> None:
    """Gate Q5 for the lab as for the product: `app.http_client.direct`, no transport of its own."""

    from app import http_client

    sent: list[tuple[str, bytes, dict]] = []

    def post_bytes(url: str, data: bytes, **kwargs) -> bytes:
        sent.append((url, data, kwargs))
        return b"{}"

    monkeypatch.setattr(http_client.direct, "post_bytes", post_bytes)

    answer = h10.direct_post("https://llm.example.test/v1", b"{}", headers={"A": "b"}, timeout=40, max_bytes=1024)

    assert answer == b"{}"
    assert sent == [("https://llm.example.test/v1", b"{}", {"headers": {"A": "b"}, "timeout": 40, "max_bytes": 1024})]


def test_live_voices_are_recorded_billed_and_replayed(tmp_path: Path, ci_items, templates) -> None:
    items = [*ci_items[:2], *templates[:1]]
    path = tmp_path / "small.jsonl"
    path.write_bytes(
        "".join(
            json.dumps({name: getattr(item, name) for name in h10.SET_FIELDS}, ensure_ascii=False) + "\n"
            for item in items
        ).encode("utf-8")
    )
    keys = {"DEEPSEEK_LAB_API_KEY": "lab-key-0000000000", "YC_LAB_API_KEY": "lab-key-1111111111", "YC_LAB_FOLDER_ID": "b1glab"}
    sent: list[str] = []

    def send(url: str, data: bytes, *, headers, timeout: int, max_bytes: int) -> bytes:
        sent.append(url)
        assert "lab-key" in headers["Authorization"]
        return chat_bytes(verdict_answer("allowed"))

    live, _ = h10.run_set(
        path, voices="live", data_root=tmp_path, env_file=tmp_path / ".env.lab", environ=keys,
        budget_rub=100.0, live_send=send,
    )

    assert len(sent) == 2 * len(items)
    votes = tmp_path / "policy" / f"votes-{h10.file_sha256(path)[:8]}.jsonl"
    recorded = [json.loads(line) for line in votes.read_text(encoding="utf-8").splitlines()]
    assert [(line["provider"], line["attempt"]) for line in recorded[:2]] == [("deepseek", 1), ("yandexai", 1)]
    journal = [json.loads(line) for line in (tmp_path / "costs.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(journal) == 2 * len(items) and {row["experiment"] for row in journal} == {"H10"}
    assert all(row["rub"] > 0 for row in journal)

    replayed, _ = h10.run_set(path, voices="recorded", data_root=tmp_path, votes_path=votes)
    assert replayed["outcomes"] == live["outcomes"]


def test_a_replay_without_a_recorded_answer_is_refused(tmp_path: Path, ci_items) -> None:
    path = tmp_path / "one.jsonl"
    item = ci_items[0]
    path.write_bytes(
        (json.dumps({name: getattr(item, name) for name in h10.SET_FIELDS}, ensure_ascii=False) + "\n").encode("utf-8")
    )
    votes = tmp_path / "votes.jsonl"
    votes.write_bytes(b'{"id": "other", "provider": "deepseek", "attempt": 1, "response": {}}\n')

    with pytest.raises(ReplayMiss):
        h10.run_set(path, voices="recorded", data_root=tmp_path, votes_path=votes)
