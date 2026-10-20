"""The author → editor → fact-checker chain: every version checked, every output handed on.

`openspec/changes/editorial-chain-handoff-v1`, `app/editorial_chain.py`. The
loop used to fact-check once -- round 1, and only when the editor mentioned
the sourcing -- so a figure invented by the round-1 revision reached the
round-2 editor alone and could be published. These tests were written against
that loop and failed on it.
"""

from __future__ import annotations

import json

from app.config import Settings
from app.editorial_chain import (
    Claim,
    FactCheckResult,
    parse_fact_check_result,
    parse_issue_resolution,
    pick_best_checked,
    text_sha,
)
from app.editorial_review import ReviewCandidate, ReviewIssue, ReviewVerdict
from tests.test_editorial_review import _approval, _kinds, _long_body, _reviewing_generator

SOURCES = ["[ru] Банк закрывает агентами 40% обращений.", "[en] Acme ships an agent SDK."]

CLEAN = json.dumps(
    {"claims": [{"claim": "40% обращений", "status": "supported", "source": "1"}], "advisory_notes": []},
    ensure_ascii=False,
)
INVENTED = json.dumps(
    {
        "claims": [
            {"claim": "40% обращений", "status": "supported", "source": 1},
            {"claim": "рынок вырос втрое", "status": "unsupported", "source": "", "note": "нет в источниках"},
            {"claim": "окупаемость за квартал", "status": "unverifiable", "source": ""},
        ],
        "advisory_notes": ["срок окупаемости в источниках не назван"],
    },
    ensure_ascii=False,
)


def _revise(problem: str = "вывод повторяет ввод", criterion: str = "specificity") -> str:
    return json.dumps(
        {
            "verdict": "revise",
            "scores": {"grounding": 5, "specificity": 3},
            "issues": [{"criterion": criterion, "severity": "major", "problem": problem, "fix": "переписать вывод"}],
            "summary": "нужна правка",
        },
        ensure_ascii=False,
    )


def _calls_of(calls: list[dict[str, object]], kind: str) -> list[dict[str, object]]:
    return [call for call in calls if call["kind"] == kind]


def test_the_text_after_a_revision_is_fact_checked_before_it_can_be_published(settings: Settings) -> None:
    first, revised = _long_body("Версия 1"), _long_body("Версия 2 с выдуманной цифрой")
    generator, calls = _reviewing_generator(
        settings,
        {
            ("editorial_review", 1): _revise(),
            ("editorial_review", 2): _approval(grounding=5, specificity=5),
            ("editorial_fact_check", 1): CLEAN,
            ("editorial_fact_check", 2): INVENTED,
            "editorial_revision": revised,
        },
        editorial_review_max_rounds=2,
    )

    result = generator.run_editorial_review(first, topic="llm_and_agents", sources=SOURCES)

    assert [call["round"] for call in _calls_of(calls, "editorial_fact_check")] == [1, 2]
    review = generator.last_editorial_review
    # The editor approved round 2, the fact-checker did not: not ready.
    assert review["ready"] is False
    assert review["fact_check_complete"] is True
    round_two = review["chain"][1]
    assert round_two["editor"]["verdict"] == "approve"
    assert round_two["fact_check"]["counts"]["unsupported"] == 1
    assert round_two["fact_check"]["blockers"] == ["r2-f1"]
    assert round_two["ready"] is False
    # Round 1 has no blocking claim, so the clean version is the one published.
    assert result == generator.clean_editorial_text(first)
    assert review["published_round"] == 1


def test_the_fact_check_runs_even_when_the_editor_never_mentions_the_sourcing(settings: Settings) -> None:
    generator, calls = _reviewing_generator(
        settings,
        {"editorial_review": _approval(grounding=5, format=5), "editorial_fact_check": INVENTED},
        editorial_review_max_rounds=1,
    )

    generator.run_editorial_review(_long_body("Текст"), topic="llm_and_agents", sources=SOURCES)

    assert _kinds(calls) == ["editorial_review", "editorial_fact_check"]
    review = generator.last_editorial_review
    assert review["ready"] is False
    assert review["fact_check_mode"] == "every_version"


def test_every_round_of_the_chain_names_the_version_it_read(settings: Settings) -> None:
    first, revised = _long_body("Первая"), _long_body("Вторая")
    generator, _calls = _reviewing_generator(
        settings,
        {
            ("editorial_review", 1): _revise(),
            ("editorial_review", 2): _approval(grounding=5, specificity=5),
            "editorial_fact_check": CLEAN,
            "editorial_revision": revised,
        },
        editorial_review_max_rounds=2,
    )

    result = generator.run_editorial_review(first, topic="llm_and_agents", sources=SOURCES)

    review = generator.last_editorial_review
    chain = review["chain"]
    assert [entry["round"] for entry in chain] == [1, 2]
    assert chain[0]["text_sha256"] == text_sha(generator.clean_editorial_text(first))
    assert chain[1]["text_sha256"] == text_sha(generator.clean_editorial_text(revised))
    assert chain[0]["author"] == "post_summary" and chain[1]["author"] == "editorial_revision"
    assert chain[0]["revised"] is True and chain[1]["revised"] is False
    assert chain[1]["fact_check"]["counts"]["supported"] == 1
    assert review["final_text_sha256"] == text_sha(result)
    assert review["ready"] is True
    assert review["claims"] == [{"claim": "40% обращений", "status": "supported", "source": 1, "note": ""}]


def test_the_revision_receives_the_fact_checkers_output(settings: Settings) -> None:
    generator, calls = _reviewing_generator(
        settings,
        {
            ("editorial_review", 1): _revise(),
            ("editorial_review", 2): _approval(grounding=5, specificity=5),
            ("editorial_fact_check", 1): INVENTED,
            ("editorial_fact_check", 2): CLEAN,
            "editorial_revision": _long_body("Исправлено"),
        },
        editorial_review_max_rounds=2,
    )

    generator.run_editorial_review(_long_body("Текст"), topic="llm_and_agents", sources=SOURCES)

    prompt = str(_calls_of(calls, "editorial_revision")[0]["user_prompt"])
    assert "[r1-e1] [major] specificity: вывод повторяет ввод" in prompt
    assert "[r1-f1] [blocker] grounding: «рынок вырос втрое» — unsupported" in prompt
    assert "фактчекер подтвердил источниками" in prompt and "«40% обращений»" in prompt
    assert "не подтверждают и не опровергают" in prompt and "«окупаемость за квартал»" in prompt


def test_the_next_editor_and_fact_checker_receive_what_the_last_round_handed_on(settings: Settings) -> None:
    resolution = json.dumps(
        {
            "verdict": "approve",
            "scores": {"grounding": 5, "specificity": 5},
            "issues": [],
            "resolved_issues": [{"id": "r1-e1", "resolved": True}, {"id": "invented-id", "resolved": True}],
            "summary": "готово",
        },
        ensure_ascii=False,
    )
    generator, calls = _reviewing_generator(
        settings,
        {
            ("editorial_review", 1): _revise("нет опоры на источник", criterion="grounding"),
            ("editorial_review", 2): resolution,
            ("editorial_fact_check", 1): INVENTED,
            ("editorial_fact_check", 2): CLEAN,
            "editorial_revision": _long_body("Исправлено"),
        },
        editorial_review_max_rounds=2,
    )

    generator.run_editorial_review(_long_body("Текст"), topic="llm_and_agents", sources=SOURCES)

    editor_two = str(_calls_of(calls, "editorial_review")[1]["user_prompt"])
    assert "Замечания прошлого раунда" in editor_two and "[r1-e1]" in editor_two
    assert '"resolved_issues"' in editor_two
    assert "«рынок вырос втрое»" in editor_two
    # The fact-checker of round 1 saw the editor's doubt; round 2 saw last round's violation.
    check_one = str(_calls_of(calls, "editorial_fact_check")[0]["user_prompt"])
    check_two = str(_calls_of(calls, "editorial_fact_check")[1]["user_prompt"])
    assert "Сомнения редактора" in check_one and "нет опоры на источник" in check_one
    assert "«рынок вырос втрое»" in check_two
    chain = generator.last_editorial_review["chain"]
    assert chain[1]["editor"]["resolved"] == ["r1-e1"]


def test_an_unreadable_fact_check_never_counts_as_a_clean_one(settings: Settings) -> None:
    generator, calls = _reviewing_generator(
        settings,
        {"editorial_review": _approval(grounding=5, format=5), "editorial_fact_check": "всё проверил, ок"},
        editorial_review_max_rounds=2,
    )

    result = generator.run_editorial_review(_long_body("Текст"), topic="llm_and_agents", sources=SOURCES)

    review = generator.last_editorial_review
    assert result
    assert review["ready"] is False
    assert review["fact_check_complete"] is False
    assert review["fact_check_error"]
    # The editor approved: an approved text is not revised only because the checker failed.
    assert "editorial_revision" not in _kinds(calls)


def test_with_the_fact_check_switched_off_the_loop_is_editor_and_author(settings: Settings) -> None:
    generator, calls = _reviewing_generator(
        settings,
        {"editorial_review": _approval(grounding=5, format=5)},
        editorial_review_max_rounds=2,
        editorial_fact_check_enabled=False,
    )

    generator.run_editorial_review(_long_body("Текст"), topic="llm_and_agents", sources=SOURCES)

    assert _kinds(calls) == ["editorial_review"]
    review = generator.last_editorial_review
    assert review["ready"] is True
    assert review["fact_check_mode"] == "disabled"
    assert review["chain"][0]["fact_check"] == {"ran": False, "reason": "disabled"}


def test_an_unchanged_revision_keeps_its_ledger_without_a_second_call(settings: Settings) -> None:
    body = _long_body("Тот же текст")
    generator, calls = _reviewing_generator(
        settings,
        {
            ("editorial_review", 1): _revise(),
            ("editorial_review", 2): _approval(grounding=5, specificity=5),
            "editorial_fact_check": CLEAN,
            "editorial_revision": body,
        },
        editorial_review_max_rounds=2,
    )

    generator.run_editorial_review(body, topic="llm_and_agents", sources=SOURCES)

    assert len(_calls_of(calls, "editorial_fact_check")) == 1
    chain = generator.last_editorial_review["chain"]
    assert chain[1]["fact_check"]["reused"] is True


def test_the_steps_after_the_loop_are_recorded(settings: Settings) -> None:
    generator, _calls = _reviewing_generator(
        settings,
        {"post_summary": _long_body("Пост") * 3, "editorial_review": _approval(grounding=5, format=5), "editorial_fact_check": CLEAN},
    )
    items = []
    from app.models import NormalizedNewsItem
    from tests._prompt_trail import PUBLISHED_AT

    items = [
        NormalizedNewsItem(
            source_name="rss",
            title="Банк перевёл агентов в работу",
            canonical_url="https://example.ru/news/a",
            dedup_signature="a",
            language="ru",
            quality_score=0.8,
            published_at=PUBLISHED_AT,
            summary="Агенты закрывают 40% обращений.",
        )
    ]
    body, _links = generator.generate_post(items, "llm_and_agents")

    review = generator.last_editorial_review
    steps = {step["step"]: step for step in review["post_loop"]}
    # The rubric is put in the headline before the editor reads the version
    # (`post-length-fit-v1`), so the step after the loop finds nothing to do.
    assert steps["headline_prefix"]["changed"] is False
    assert body.startswith("LLM и агенты: ")
    assert steps["length"]["action"] == "trimmed"
    assert steps["length"]["method"] in {"sentences", "block", "conclusion", "cut"}
    assert steps["length"]["after"] == len(body) <= settings.post_body_max_chars
    assert review["published_text_sha256"] == text_sha(body)


def test_the_moderators_revision_is_fact_checked_in_round_one(settings: Settings) -> None:
    generator, calls = _reviewing_generator(
        settings,
        {
            "moderator_revision": _long_body("По рекомендациям"),
            "editorial_review": _approval(grounding=5, format=5),
            "editorial_fact_check": CLEAN,
        },
    )

    generator.run_editorial_review(
        _long_body("Исходный"), topic="llm_and_agents", sources=SOURCES, moderator_notes="Сократи вывод."
    )

    assert _kinds(calls)[:3] == ["moderator_revision", "editorial_review", "editorial_fact_check"]
    check = str(_calls_of(calls, "editorial_fact_check")[0]["user_prompt"])
    assert "По рекомендациям" in check
    assert generator.last_editorial_review["chain"][0]["author"] == "moderator_revision"


def test_every_digest_version_is_fact_checked(settings: Settings) -> None:
    generator, calls = _reviewing_generator(
        settings,
        {
            "weekly_digest": _long_body("Недельный дайджест: Неделя"),
            ("editorial_review", 1): _revise(),
            ("editorial_review", 2): _approval(grounding=5, specificity=5),
            "editorial_fact_check": CLEAN,
            "editorial_revision": _long_body("Недельный дайджест: Неделя исправлена"),
        },
        editorial_review_max_rounds=2,
    )

    generator.generate_weekly_digest([_long_body("Пост недели")], week_key="2026-10-18")

    assert [call["round"] for call in _calls_of(calls, "editorial_fact_check")] == [1, 2]
    assert generator.last_editorial_review["chain"][0]["author"] == "weekly_digest"


# --- The evidence the fact-checker reads ------------------------------------------
# Every version is fact-checked now, so what it is checked against decides what
# survives: a fact-check against less than the author had would cut correct facts.


def test_on_headlines_absent_is_unverifiable_and_a_contradiction_still_blocks(settings: Settings) -> None:
    answer = json.dumps(
        {
            "claims": [
                {"claim": "контекст 1 млн токенов", "status": "unsupported", "source": ""},
                {"claim": "модель вышла в 2024 году", "status": "contradicted", "source": "1"},
            ],
            "advisory_notes": [],
        },
        ensure_ascii=False,
    )
    generator, _calls = _reviewing_generator(
        settings,
        {"editorial_review": _approval(grounding=5, format=5), "editorial_fact_check": answer},
        editorial_review_max_rounds=1,
    )

    generator.run_editorial_review(
        _long_body("Текст"), topic="llm_and_agents", sources=["[en] OpenAI ships GPT-5.5."], headlines_only=True
    )

    review = generator.last_editorial_review
    assert review["evidence"] == "headlines"
    statuses = {claim["claim"]: claim["status"] for claim in review["claims"]}
    assert statuses == {"контекст 1 млн токенов": "unverifiable", "модель вышла в 2024 году": "contradicted"}
    assert any("1 млн токенов" in note for note in review["advisory_notes"])
    assert review["ready"] is False  # the contradiction blocks


def test_the_digest_fact_checker_reads_every_post_whole(settings: Settings) -> None:
    tail = "В конце поста: сеть «Полка» вдвое сократила время ответа."
    post = _long_body("Пост недели") + "\n\n" + tail
    generator, calls = _reviewing_generator(
        settings,
        {
            "weekly_digest": _long_body("Недельный дайджест: Неделя"),
            "editorial_review": _approval(grounding=5, specificity=5),
            "editorial_fact_check": CLEAN,
        },
    )

    generator.generate_weekly_digest([post], week_key="2026-10-18")

    editor = next(call for call in calls if call["kind"] == "editorial_review")
    check = next(call for call in calls if call["kind"] == "editorial_fact_check")
    assert tail not in str(editor["user_prompt"])  # the editor reads the head of each post
    assert tail in str(check["user_prompt"])  # the fact-checker reads it whole


def test_the_ledger_reads_source_numbers_and_refuses_an_unreadable_answer() -> None:
    result = parse_fact_check_result(INVENTED, evidence_count=2, round_no=1, text_sha256="x")
    assert result.ok
    assert [claim.source for claim in result.claims] == [1, None, None]
    assert [claim.text for claim in result.blockers] == ["рынок вырос втрое"]
    assert result.counts() == {
        "supported": 1,
        "unsupported": 1,
        "contradicted": 0,
        "unverifiable": 1,
        # An explanation without facts (`post-knowledge-sheet-v1`).
        "background": 0,
    }
    # A source number outside the list the checker was given is not a source.
    outside = parse_fact_check_result(
        '{"claims": [{"claim": "x", "status": "supported", "source": "7"}], "advisory_notes": []}',
        evidence_count=2,
    )
    assert outside.claims[0].source is None
    assert parse_fact_check_result("ок", evidence_count=2).ok is False


def test_resolution_reads_only_the_ids_the_last_round_handed_out() -> None:
    answer = '{"resolved_issues": [{"id": "r1-e1", "resolved": "true"}, {"id": "r9-e9", "resolved": true}]}'
    assert parse_issue_resolution(answer, ["r1-e1", "r1-e2"]) == {"r1-e1": True}
    assert parse_issue_resolution(answer, []) == {}


def test_a_fully_checked_version_without_false_claims_beats_a_better_editor_score() -> None:
    clean = FactCheckResult(round=1, text_sha256="a", claims=[Claim("x", "supported", 1)])
    dirty = FactCheckResult(round=2, text_sha256="b", claims=[Claim("y", "unsupported")])
    verdict = ReviewVerdict(verdict="revise", scores={"grounding": 3})
    better = ReviewVerdict(verdict="revise", scores={"grounding": 5})
    first = ReviewCandidate(round=1, body="чистая", verdict=verdict, fact_check=clean)
    second = ReviewCandidate(round=2, body="с выдумкой", verdict=better, fact_check=dirty)
    unchecked = ReviewCandidate(
        round=3, body="без проверки", verdict=better, fact_check=None, fact_check_complete=False
    )
    assert pick_best_checked([first, second, unchecked]).body == "чистая"
    issue = ReviewIssue(criterion="grounding", severity="blocker", problem="p", origin="fact_check", id="r1-f1")
    assert issue.as_dict()["id"] == "r1-f1" and issue.as_dict()["origin"] == "fact_check"
    assert "id" not in ReviewIssue(criterion="language", severity="minor", problem="p").as_dict()
