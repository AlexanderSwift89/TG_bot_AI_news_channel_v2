from __future__ import annotations

from app.editorial_review import (
    QUALITY_CRITERIA,
    ReviewCandidate,
    ReviewIssue,
    ReviewVerdict,
    criteria_for,
    deterministic_checks,
    is_ready,
    parse_fact_check,
    parse_review,
    pick_best,
)
from app.prompts.review import build_editor_prompt, build_revision_prompt


def _verdict(verdict: str = "approve", **kwargs: object) -> ReviewVerdict:
    return ReviewVerdict(verdict=verdict, **kwargs)  # type: ignore[arg-type]


def test_a_well_formed_editor_answer_becomes_a_verdict() -> None:
    parsed = parse_review(
        '{"verdict": "revise", "scores": {"grounding": 2, "format": 5},'
        ' "issues": [{"criterion": "grounding", "severity": "blocker",'
        ' "problem": "цифра 40% не встречается в источниках", "fix": "убрать"}],'
        ' "summary": "нужна доработка"}'
    )

    assert parsed is not None
    assert parsed.verdict == "revise"
    assert parsed.scores == {"grounding": 2, "format": 5}
    assert parsed.summary == "нужна доработка"
    assert len(parsed.issues) == 1
    assert parsed.issues[0].blocking is True


def test_a_verdict_fenced_in_prose_is_still_read() -> None:
    parsed = parse_review('Вот моё решение:\n{"verdict": "approve"}\nГотово.')

    assert parsed is not None
    assert parsed.verdict == "approve"


def test_an_answer_without_any_review_is_unreadable() -> None:
    assert parse_review("Текст выглядит неплохо, публикуйте.") is None
    assert parse_review("") is None
    assert parse_review('{"unrelated": true}') is None


def test_unknown_criteria_and_severities_are_normalised_instead_of_crashing() -> None:
    parsed = parse_review(
        '{"verdict": "revise", "scores": {"vibes": 5, "format": 9},'
        ' "issues": [{"criterion": "vibes", "severity": "catastrophic",'
        ' "problem": "не нравится"}]}'
    )

    assert parsed is not None
    assert parsed.scores == {"format": 5}
    assert parsed.issues[0].criterion == "general"
    # A level nobody can read blocks rather than passing as advice (`structured-answers-v1`).
    assert parsed.issues[0].severity == "major"


def test_an_issue_without_a_problem_statement_is_dropped() -> None:
    parsed = parse_review(
        '{"verdict": "revise", "issues": [{"criterion": "format", "severity": "blocker"}]}'
    )

    assert parsed is not None
    assert parsed.issues == []


def test_readiness_needs_the_verdict_the_issues_and_the_scores_to_agree() -> None:
    approved = _verdict(scores={"grounding": 4, "format": 5})
    assert is_ready(approved, min_score=4) is True
    assert is_ready(approved, min_score=5) is False

    assert is_ready(_verdict("revise", scores={"grounding": 5}), min_score=4) is False
    assert is_ready(None, min_score=4) is False


def test_a_blocking_issue_overrides_the_models_own_approval() -> None:
    contradictory = _verdict(
        scores={"grounding": 5, "format": 5},
        issues=[ReviewIssue(criterion="grounding", severity="blocker", problem="выдуманная цифра")],
    )

    assert is_ready(contradictory, min_score=4) is False


def test_an_advisory_remark_never_blocks_readiness() -> None:
    advised = _verdict(
        scores={"grounding": 5},
        issues=[
            ReviewIssue(
                criterion="grounding",
                severity="blocker",
                problem="по моим знаниям это сомнительно",
                advisory=True,
            )
        ],
    )

    assert is_ready(advised, min_score=4) is True


def test_scores_the_editor_omitted_are_not_treated_as_failures() -> None:
    assert is_ready(_verdict(scores={}), min_score=5) is True


def test_pick_best_prefers_an_approved_candidate_over_a_later_one() -> None:
    approved = ReviewCandidate(round=1, body="одобренный", verdict=_verdict(), ready=True)
    later = ReviewCandidate(
        round=2,
        body="поздний",
        verdict=_verdict("revise", scores={"format": 5}),
        ready=False,
    )

    assert pick_best([approved, later]).body == "одобренный"


def test_pick_best_ranks_by_blockers_then_majors_then_score_then_round() -> None:
    blocked = ReviewCandidate(
        round=1,
        body="с блокером",
        verdict=_verdict(
            "revise",
            scores={"format": 5},
            issues=[ReviewIssue(criterion="format", severity="blocker", problem="p")],
        ),
    )
    major_only = ReviewCandidate(
        round=2,
        body="только major",
        verdict=_verdict(
            "revise",
            scores={"format": 3},
            issues=[ReviewIssue(criterion="format", severity="major", problem="p")],
        ),
    )

    assert pick_best([blocked, major_only]).body == "только major"

    low_score = ReviewCandidate(round=1, body="низкий балл", verdict=_verdict("revise", scores={"format": 2}))
    high_score = ReviewCandidate(round=2, body="высокий балл", verdict=_verdict("revise", scores={"format": 4}))
    assert pick_best([low_score, high_score]).body == "высокий балл"

    early = ReviewCandidate(round=1, body="ранний", verdict=_verdict("revise", scores={"format": 4}))
    late = ReviewCandidate(round=2, body="поздний", verdict=_verdict("revise", scores={"format": 4}))
    assert pick_best([early, late]).body == "поздний"


def test_deterministic_checks_report_the_shortfall_in_characters() -> None:
    checks = deterministic_checks("короткий текст", min_chars=900, max_chars=1400)

    assert any("НЕДОБОР 886" in check for check in checks)


def test_deterministic_checks_report_the_overflow_and_the_residue() -> None:
    checks = deterministic_checks(
        "x" * 1500 + " **жирно** и ссылка https://example.com/a",
        min_chars=900,
        max_chars=1400,
    )

    assert any("ПРЕВЫШЕНИЕ" in check for check in checks)
    assert any("Markdown" in check and "**" in check for check in checks)
    assert any("URL" in check for check in checks)


def test_deterministic_checks_confirm_a_body_inside_the_range() -> None:
    checks = deterministic_checks("x" * 1000, min_chars=900, max_chars=1400)

    assert any("в диапазоне 900–1400" in check for check in checks)
    assert not any("Markdown" in check for check in checks)


def test_the_digest_rubric_swaps_topic_relevance_for_week_coherence() -> None:
    post_criteria = criteria_for(digest=False)
    digest_criteria = criteria_for(digest=True)

    # The post's rubric adds `analysis`; the digest is judged by the week's
    # coherence instead (`post-thesis-analysis-v1`).
    assert [c.key for c in post_criteria if c.key != "analysis"] == [c.key for c in digest_criteria]
    assert "analysis" in [c.key for c in post_criteria]
    assert post_criteria is QUALITY_CRITERIA
    post_titles = {c.key: c.title for c in post_criteria}
    digest_titles = {c.key: c.title for c in digest_criteria}
    assert post_titles["topic_relevance"] == "Соответствие теме"
    assert digest_titles["topic_relevance"] == "Связность недели"


def test_the_editor_prompt_carries_the_rubric_the_checks_and_the_sources() -> None:
    prompt = build_editor_prompt(
        "тело материала",
        topic_label="LLM и агенты",
        sources=["[ru] Заголовок источника."],
        checks=["длина 1000 символов — в диапазоне 900–1400"],
        criteria=QUALITY_CRITERIA,
        min_chars=900,
        max_chars=1400,
        min_score=4,
        digest=False,
    )

    assert "LLM и агенты" in prompt
    assert "[ru] Заголовок источника." in prompt
    assert "длина 1000 символов" in prompt
    assert "не оспаривай их" in prompt
    for criterion in QUALITY_CRITERIA:
        assert criterion.key in prompt
    assert "оценка не ниже 4" in prompt


def test_the_revision_prompt_lists_the_issues_and_hides_advisory_notes() -> None:
    prompt = build_revision_prompt(
        "тело материала",
        topic_label="LLM и агенты",
        sources=["[ru] Заголовок источника."],
        issues=[
            ReviewIssue(criterion="format", severity="blocker", problem="слишком коротко", fix="дописать блок"),
            ReviewIssue(criterion="grounding", severity="major", problem="догадка модели", advisory=True),
        ],
        criteria=QUALITY_CRITERIA,
        min_chars=900,
        max_chars=1400,
    )

    assert "слишком коротко" in prompt
    assert "дописать блок" in prompt
    assert "догадка модели" not in prompt


def test_fact_check_splits_unsupported_claims_from_advisory_doubts() -> None:
    issues, notes = parse_fact_check(
        '{"claims": ['
        '{"claim": "рынок вырос на 40%", "status": "unsupported", "note": "нет в источниках"},'
        '{"claim": "компания X выпустила модель", "status": "supported"},'
        '{"claim": "модель работает быстрее", "status": "unverifiable"}],'
        ' "advisory_notes": ["по моим данным цифра занижена"]}'
    )

    assert len(issues) == 1
    assert issues[0].criterion == "grounding"
    assert issues[0].severity == "blocker"
    assert "рынок вырос на 40%" in issues[0].problem
    assert any("не проверяется" in note for note in notes)
    assert "по моим данным цифра занижена" in notes


def test_an_unreadable_fact_check_answer_yields_nothing() -> None:
    assert parse_fact_check("проверил, всё в порядке") == ([], [])
