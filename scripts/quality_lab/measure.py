"""The deterministic metrics of one generated post (`docs/quality_lab.md`, «Метрики»).

Each number answers one defect of the 2026-10-19 review of a production draft:
the headline the model wrote that never reached the reader, the conclusion a
tail trim cut off, a version picked further from the range than another, a
knowledge sheet that lost its thesis to the veto, an answer the parsers could
not read, blocks that each retell one source. They are read off the stored
body and its `metadata_json` -- the review protocol, the knowledge sheet, the
prompt log -- and off the spend ledger, so the same function measures a
production draft (`report.py`) and a draft of the stand (`run.py`).

Pure: no database, no network.
"""

from __future__ import annotations

import json
import re
import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from app.editorial_chain import CLAIM_STATUSES, parse_fact_check_result
from app.editorial_review import (
    SEVERITIES,
    analyze_structure,
    is_subheading,
    looks_like_headline,
    parse_json_object,
    parse_review,
    split_blocks,
)

# `ContentGenerator.fallback_post_title`: the name the service puts after the
# rubric when the model wrote none (`tests/test_quality_lab.py` keeps the two equal).
FALLBACK_TITLE = "Что меняется в теме сегодня"

# Calls whose answer is JSON a parser has to read.
STRUCTURED_KINDS = ("editorial_review", "editorial_fact_check", "post_knowledge", "post_dossier")
# What `_complete_text` writes into the log when there was no answer to read.
_NO_ANSWER = ("(no answer", "(not called")
# A trim that removed more than this share of the text is a defect of the loop:
# the author should have cut it.
TRIM_DEFECT_SHARE = 0.05

_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_LATIN = re.compile(r"[A-Za-z][A-Za-z0-9\-+.]{2,}")
_CYRILLIC_NAME = re.compile(r"\b[А-ЯЁ][а-яё]{3,}")
_STEM = 5


@dataclass(slots=True)
class PostMeasure:
    """One post, measured. `None` means «not applicable», never «zero»."""

    draft_id: str
    created_at: str = ""
    topic: str = ""
    chars: int = 0
    range_min: int | None = None
    range_max: int | None = None
    in_range: bool | None = None
    headline: str = ""
    fallback_headline: bool = False
    orphan_title: bool = False
    has_conclusion: bool = False
    review_ran: bool = False
    rounds: int = 0
    ready: bool = False
    published_round: int = 0
    closest_round: int = 0
    picked_farther: bool = False
    length_action: str = ""
    trimmed_share: float = 0.0
    trim_method: str = ""
    knowledge_state: str = ""
    knowledge_error: str = ""
    # `unparseable`, `veto`, `no_answer`: why the sheet is missing (`structured-answers-v1`).
    knowledge_reason: str = ""
    thesis_kept: bool | None = None
    knowledge_dropped: dict[str, int] = field(default_factory=dict)
    # The author's dossier (`post-author-dossier-v1`): "" without a record (the
    # switch off), "ok" or "failed" with its reason, the verdict on the thesis,
    # how many questions kept an answer and how many the sources did not answer.
    dossier_state: str = ""
    dossier_reason: str = ""
    dossier_verdict: str = ""
    dossier_answered: int = 0
    dossier_not_in_sources: int = 0
    dossier_dropped: dict[str, int] = field(default_factory=dict)
    # Claims the fact-checker found unsupported or contradicted, in the first
    # round and in the published one; `None` without a readable fact-check.
    unsupported_first: int | None = None
    unsupported_published: int | None = None
    ready_first_round: bool | None = None
    # Rubles by kind of call, by the prompts' `call_id`.
    cost_by_kind: dict[str, float] = field(default_factory=dict)
    single_source_blocks: int = 0
    blocks_with_sources: int = 0
    parsed: dict[str, list[int]] = field(default_factory=dict)
    unknown_severities: int = 0
    unknown_statuses: int = 0
    cost_rub: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def length_gap(chars: int, low: int | None, high: int | None) -> int:
    """Characters outside the range; 0 inside it or without a range."""

    if low is None or high is None:
        return 0
    if chars < low:
        return low - chars
    if chars > high:
        return chars - high
    return 0


def _json(metadata: Mapping[str, object], key: str) -> Any:
    raw = metadata.get(key)
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _range(metadata: Mapping[str, object], review: Mapping[str, Any] | None) -> tuple[int | None, int | None]:
    for payload in (_json(metadata, "body_length_json"), (review or {}).get("body_length")):
        if isinstance(payload, Mapping):
            try:
                return int(payload["min_chars"]), int(payload["max_chars"])
            except (KeyError, TypeError, ValueError):
                continue
    return None, None


def headline_defects(body: str) -> tuple[bool, bool]:
    """`(fallback, orphan)`: the service's fallback name, and a title left below it.

    An orphan is what the old split left: a bare rubric or the fallback on the
    first line and, as the next block, one line shaped like a headline.
    """

    blocks = split_blocks(body)
    if not blocks:
        return False, False
    first = blocks[0]
    fallback = first.rstrip().endswith(FALLBACK_TITLE)
    bare = first.rstrip().endswith(":")
    orphan = (
        (fallback or bare)
        and len(blocks) > 2
        and "\n" not in blocks[1]
        and looks_like_headline(blocks[1])
    )
    return fallback, orphan


def has_full_conclusion(body: str) -> bool:
    """The closing heading with a paragraph after it."""

    report = analyze_structure(body)
    return report.has_conclusion and report.conclusion_index < len(report.blocks) - 1


def _tokens(text: str) -> set[str]:
    """What names a source: figures, Latin words, capitalised Cyrillic words (stemmed)."""

    found = {number.replace(",", ".") for number in _NUMBER.findall(text)}
    found |= {word.lower().rstrip(".") for word in _LATIN.findall(text)}
    found |= {word.lower()[:_STEM] for word in _CYRILLIC_NAME.findall(text)}
    return found


def _paragraph_tokens(text: str) -> set[str]:
    words = {number.replace(",", ".") for number in _NUMBER.findall(text)}
    words |= {word.lower().rstrip(".") for word in _LATIN.findall(text)}
    words |= {word.lower()[:_STEM] for word in re.findall(r"[А-ЯЁа-яё]{4,}", text)}
    return words


def meaning_blocks(body: str) -> list[str]:
    """The text under each subheading but the closing one."""

    blocks: list[str] = []
    collecting = False
    for block in split_blocks(body)[1:]:
        if is_subheading(block):
            lowered = block.lower()
            collecting = not (lowered.startswith("что это значит") or lowered.startswith("what this means"))
            if collecting:
                blocks.append("")
            continue
        if collecting:
            blocks[-1] = f"{blocks[-1]} {block}".strip()
    return [block for block in blocks if block]


def source_coverage(body: str, sources: Sequence[str]) -> tuple[int, int]:
    """`(single, covered)`: meaning blocks that name one source only, of those naming any.

    An estimate by shared names and figures: a block that retells one news
    item names that item's company, product and numbers and nobody else's.
    """

    # «Кратко:» opens the excerpt of every source line (`_source_digest`).
    source_tokens = [_tokens(line.replace("Кратко:", " ")) for line in sources]
    single = covered = 0
    for block in meaning_blocks(body):
        words = _paragraph_tokens(block)
        hits = sum(1 for tokens in source_tokens if tokens and tokens & words)
        if hits:
            covered += 1
            if hits == 1:
                single += 1
    return single, covered


def replay_parsers(logs: Iterable[Mapping[str, Any]]) -> tuple[dict[str, list[int]], int, int]:
    """Read the stored answers again: `({kind: [answers, unreadable]}, raw unknown severities, statuses)`.

    An answer the service could not read silently became «no verdict», «no
    ledger» or «no sheet»; replaying the parsers on what the models really
    said is how often that happened.
    """

    parsed: dict[str, list[int]] = {}
    unknown_severities = unknown_statuses = 0
    for entry in logs:
        kind = str(entry.get("kind") or "")
        answer = str(entry.get("response") or "")
        if kind not in STRUCTURED_KINDS or not answer or answer.startswith(_NO_ANSWER):
            continue
        counts = parsed.setdefault(kind, [0, 0])
        counts[0] += 1
        payload = parse_json_object(answer)
        if kind == "editorial_review":
            unreadable = parse_review(answer) is None
            issues = payload.get("issues")
            for issue in issues if isinstance(issues, list) else []:
                if isinstance(issue, dict) and str(issue.get("severity", "")).strip().lower() not in SEVERITIES:
                    unknown_severities += 1
        elif kind == "editorial_fact_check":
            unreadable = not parse_fact_check_result(answer, evidence_count=0).ok
            claims = payload.get("claims")
            for claim in claims if isinstance(claims, list) else []:
                if isinstance(claim, dict) and str(claim.get("status", "")).strip().lower() not in CLAIM_STATUSES:
                    unknown_statuses += 1
        else:
            unreadable = not payload
        if unreadable:
            counts[1] += 1
    return parsed, unknown_severities, unknown_statuses


def _unsupported(entry: Mapping[str, Any]) -> int | None:
    """Unsupported and contradicted claims of one round's fact-check; `None` when it was not read."""

    checked = entry.get("fact_check")
    if not isinstance(checked, Mapping) or not checked.get("ran") or not checked.get("ok"):
        return None
    counts = checked.get("counts")
    if not isinstance(counts, Mapping):
        return None
    return int(counts.get("unsupported") or 0) + int(counts.get("contradicted") or 0)


def _review_numbers(measure: PostMeasure, review: Mapping[str, Any]) -> None:
    measure.review_ran = bool(review.get("enabled"))
    measure.rounds = int(review.get("rounds") or 0)
    measure.ready = bool(review.get("ready"))
    measure.published_round = int(review.get("published_round") or 0)
    chain = [entry for entry in review.get("chain") or [] if isinstance(entry, Mapping)]
    if chain:
        gaps = {
            int(entry.get("round") or 0): length_gap(int(entry.get("chars") or 0), measure.range_min, measure.range_max)
            for entry in chain
        }
        measure.closest_round = min(gaps, key=lambda round_no: (gaps[round_no], -round_no))
        published = gaps.get(measure.published_round)
        measure.picked_farther = published is not None and published > gaps[measure.closest_round]
        by_round = {int(entry.get("round") or 0): entry for entry in chain}
        first = by_round.get(min(by_round))
        if first is not None:
            measure.unsupported_first = _unsupported(first)
            measure.ready_first_round = bool(first.get("ready"))
        if measure.published_round in by_round:
            measure.unsupported_published = _unsupported(by_round[measure.published_round])
    for step in review.get("post_loop") or []:
        if isinstance(step, Mapping) and step.get("step") == "length":
            measure.length_action = str(step.get("action") or "")
            measure.trim_method = str(step.get("method") or "")
            before = int(step.get("before") or 0)
            after = int(step.get("after") or 0)
            if before and after < before:
                measure.trimmed_share = round((before - after) / before, 4)


def _knowledge_numbers(measure: PostMeasure, record: Mapping[str, Any] | None) -> None:
    if not isinstance(record, Mapping):
        return
    if not record.get("enabled"):
        measure.knowledge_state = "off"
        return
    sheet = record.get("sheet")
    measure.knowledge_error = str(record.get("error") or "")
    if isinstance(sheet, Mapping):
        measure.knowledge_state = "ok"
        measure.thesis_kept = bool(str(sheet.get("angle") or "").strip())
        dropped = sheet.get("dropped")
        if isinstance(dropped, Mapping):
            measure.knowledge_dropped = {str(key): int(value) for key, value in dropped.items()}
    else:
        measure.knowledge_state = "failed"
        measure.knowledge_reason = str(record.get("reason") or "")
        measure.thesis_kept = False


def _dossier_numbers(measure: PostMeasure, record: Mapping[str, Any] | None) -> None:
    if not isinstance(record, Mapping):
        return
    dossier = record.get("dossier")
    if not isinstance(dossier, Mapping):
        measure.dossier_state = "failed"
        measure.dossier_reason = str(record.get("reason") or "")
        return
    measure.dossier_state = "ok"
    measure.dossier_verdict = str(dossier.get("verdict") or "")
    answers = [answer for answer in dossier.get("answers") or [] if isinstance(answer, Mapping)]
    with_answer = [a for a in answers if a.get("answer") and a.get("status") != "not_in_sources"]
    measure.dossier_answered = len(with_answer)
    measure.dossier_not_in_sources = len(answers) - len(with_answer)
    dropped = dossier.get("dropped")
    if isinstance(dropped, Mapping):
        measure.dossier_dropped = {str(key): int(value) for key, value in dropped.items()}


def measure_post(
    *,
    draft_id: str,
    body: str,
    metadata: Mapping[str, object],
    created_at: str = "",
    costs: Mapping[str, float] | None = None,
) -> PostMeasure:
    """Every metric of one post. `costs` maps a prompt's `call_id` to its rubles."""

    review = _json(metadata, "editorial_review_json")
    review = review if isinstance(review, Mapping) else {}
    low, high = _range(metadata, review)
    text = body or ""
    measure = PostMeasure(
        draft_id=draft_id,
        created_at=created_at,
        topic=str(metadata.get("topic") or ""),
        chars=len(text),
        range_min=low,
        range_max=high,
        in_range=None if low is None else length_gap(len(text), low, high) == 0,
        headline=text.split("\n", 1)[0],
        has_conclusion=has_full_conclusion(text),
    )
    measure.fallback_headline, measure.orphan_title = headline_defects(text)
    _review_numbers(measure, review)
    _knowledge_numbers(measure, _json(metadata, "knowledge_json"))
    _dossier_numbers(measure, _json(metadata, "dossier_json"))
    sources = _json(metadata, "source_digest_json")
    if isinstance(sources, list):
        measure.single_source_blocks, measure.blocks_with_sources = source_coverage(
            text, [str(line) for line in sources]
        )
    logs = _json(metadata, "prompt_logs_json")
    logs = [entry for entry in logs if isinstance(entry, Mapping)] if isinstance(logs, list) else []
    measure.parsed, measure.unknown_severities, measure.unknown_statuses = replay_parsers(logs)
    if costs is not None:
        spent = [costs[str(entry.get("call_id"))] for entry in logs if str(entry.get("call_id")) in costs]
        measure.cost_rub = round(sum(spent), 2) if spent else None
        by_kind: dict[str, float] = {}
        for entry in logs:
            call_id = str(entry.get("call_id"))
            if call_id in costs:
                kind = str(entry.get("kind") or "")
                by_kind[kind] = round(by_kind.get(kind, 0.0) + costs[call_id], 6)
        measure.cost_by_kind = by_kind
    return measure


def _share(hits: int, total: int) -> float | None:
    return round(hits / total, 4) if total else None


def summarize(measures: Sequence[PostMeasure]) -> dict[str, Any]:
    """The table of the plan: one share per defect, with its base."""

    total = len(measures)
    reviewed = [m for m in measures if m.review_ran]
    trimmed = [m for m in reviewed if m.length_action]
    ranged = [m for m in measures if m.in_range is not None]
    sheets = [m for m in measures if m.knowledge_state in {"ok", "failed"}]
    answers = sum(counts[0] for m in measures for counts in m.parsed.values())
    unreadable = sum(counts[1] for m in measures for counts in m.parsed.values())
    by_kind: dict[str, list[int]] = {}
    for m in measures:
        for kind, (seen, bad) in m.parsed.items():
            slot = by_kind.setdefault(kind, [0, 0])
            slot[0] += seen
            slot[1] += bad
    dropped: dict[str, int] = {}
    for m in measures:
        for kind, count in m.knowledge_dropped.items():
            dropped[kind] = dropped.get(kind, 0) + count
    reasons: dict[str, int] = {}
    for m in measures:
        if m.knowledge_state == "failed":
            key = m.knowledge_reason or "unknown"
            reasons[key] = reasons.get(key, 0) + 1
    dossiers = [m for m in measures if m.dossier_state in {"ok", "failed"}]
    dossier_reasons: dict[str, int] = {}
    dossier_dropped: dict[str, int] = {}
    for m in dossiers:
        if m.dossier_state == "failed":
            key = m.dossier_reason or "unknown"
            dossier_reasons[key] = dossier_reasons.get(key, 0) + 1
        for kind, count in m.dossier_dropped.items():
            dossier_dropped[kind] = dossier_dropped.get(kind, 0) + count
    first_checked = [m.unsupported_first for m in measures if m.unsupported_first is not None]
    published_checked = [m.unsupported_published for m in measures if m.unsupported_published is not None]
    first_rounds = [m for m in reviewed if m.ready_first_round is not None]
    kind_costs: dict[str, list[float]] = {}
    for m in measures:
        for kind, rub in m.cost_by_kind.items():
            kind_costs.setdefault(kind, []).append(rub)
    covered = sum(m.blocks_with_sources for m in measures)
    costs = [m.cost_rub for m in measures if m.cost_rub is not None]
    return {
        "posts": total,
        "headline_defect": _share(sum(1 for m in measures if m.fallback_headline or m.orphan_title), total),
        "conclusion_present": _share(sum(1 for m in measures if m.has_conclusion), total),
        "trim_over_5pct": _share(sum(1 for m in trimmed if m.trimmed_share > TRIM_DEFECT_SHARE), len(trimmed)),
        "length_in_range": _share(sum(1 for m in ranged if m.in_range), len(ranged)),
        "picked_farther": _share(sum(1 for m in reviewed if m.picked_farther), len(reviewed)),
        "ready": _share(sum(1 for m in reviewed if m.ready), len(reviewed)),
        "sheet_with_thesis": _share(sum(1 for m in sheets if m.thesis_kept), len(sheets)),
        "sheet_failed": _share(sum(1 for m in sheets if m.knowledge_state == "failed"), len(sheets)),
        "sheet_dropped": dropped,
        "sheet_reasons": reasons,
        "unreadable_answers": _share(unreadable, answers),
        "unreadable_by_kind": by_kind,
        "unknown_severities": sum(m.unknown_severities for m in measures),
        "unknown_statuses": sum(m.unknown_statuses for m in measures),
        "single_source_blocks": _share(sum(m.single_source_blocks for m in measures), covered),
        "cost_rub_mean": round(statistics.fmean(costs), 2) if costs else None,
        "cost_rub_median": round(statistics.median(costs), 2) if costs else None,
        "cost_by_kind_mean": {kind: round(statistics.fmean(rubs), 2) for kind, rubs in sorted(kind_costs.items())},
        "ready_first_round": _share(sum(1 for m in first_rounds if m.ready_first_round), len(first_rounds)),
        "unsupported_first_mean": round(statistics.fmean(first_checked), 2) if first_checked else None,
        "unsupported_published_mean": round(statistics.fmean(published_checked), 2) if published_checked else None,
        "dossier_ok": _share(sum(1 for m in dossiers if m.dossier_state == "ok"), len(dossiers)),
        "dossier_answered_mean": (
            round(statistics.fmean(m.dossier_answered for m in dossiers if m.dossier_state == "ok"), 2)
            if any(m.dossier_state == "ok" for m in dossiers)
            else None
        ),
        "dossier_reasons": dossier_reasons,
        "dossier_dropped": dossier_dropped,
        "bases": {
            "reviewed": len(reviewed),
            "length_steps": len(trimmed),
            "ranged": len(ranged),
            "sheets": len(sheets),
            "dossiers": len(dossiers),
            "answers": answers,
            "covered_blocks": covered,
            "priced": len(costs),
        },
    }


# The plan's targets (`docs/quality_lab.md`): `(key, label, target, higher is better)`.
TARGETS: tuple[tuple[str, str, float, bool], ...] = (
    ("headline_defect", "Заголовок-заглушка или строка-сирота", 0.0, False),
    ("conclusion_present", "Блок вывода в тексте", 1.0, True),
    ("trim_over_5pct", "Обрезка после цикла больше 5 % текста", 0.05, False),
    ("length_in_range", "Длина в диапазоне", 0.90, True),
    ("picked_farther", "Опубликована версия дальше от диапазона, чем другая", 0.0, False),
    ("sheet_with_thesis", "Лист знаний с тезисом", 0.90, True),
    ("unreadable_answers", "Нечитаемые структурированные ответы", 0.02, False),
)


def _percent(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.0f} %"


def render_markdown(summary: Mapping[str, Any], measures: Sequence[PostMeasure], *, title: str) -> str:
    """The report in Russian: the table against the targets, then one line per post."""

    bases = summary["bases"]
    lines = [
        f"# {title}",
        "",
        f"Постов: {summary['posts']}; с редакторским циклом: {bases['reviewed']}; "
        f"структурированных ответов: {bases['answers']}.",
        "",
        "| Метрика | Значение | Цель |",
        "|---|---|---|",
    ]
    for key, label, target, higher in TARGETS:
        value = summary.get(key)
        sign = "≥" if higher else "≤"
        mark = ""
        if value is not None:
            mark = " ✓" if (value >= target if higher else value <= target) else " ✗"
        lines.append(f"| {label} | {_percent(value)}{mark} | {sign} {_percent(target)} |")
    lines += [
        f"| Блоки, которые пересказывают один источник (оценка) | {_percent(summary['single_source_blocks'])} | "
        "вдвое меньше базы |",
        f"| Стоимость поста, ₽ (среднее / медиана) | {summary['cost_rub_mean'] or '—'} / "
        f"{summary['cost_rub_median'] or '—'} | ≤ 25 |",
        "",
        f"Готовых версий: {_percent(summary['ready'])}. Лист знаний не получен: "
        f"{_percent(summary['sheet_failed'])} "
        f"(причины: {json.dumps(summary['sheet_reasons'], ensure_ascii=False)}). Отброшено вето по видам: "
        f"{json.dumps(summary['sheet_dropped'], ensure_ascii=False) or '{}'}.",
        f"Нечитаемо по видам вызова (ответов, нечитаемых): "
        f"{json.dumps(summary['unreadable_by_kind'], ensure_ascii=False)}. Важность вне словаря: "
        f"{summary['unknown_severities']}, статусы утверждений вне словаря: {summary['unknown_statuses']}.",
        "",
        "## Посты",
        "",
        "| Черновик | Знаков | Диапазон | Раунд / ближайший | Обрезка | Вывод | Заголовок | Лист | ₽ |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for m in measures:
        target = f"{m.range_min}–{m.range_max}" if m.range_min is not None else "—"
        rounds = f"{m.published_round} / {m.closest_round}" if m.review_ran else "—"
        trim = f"{m.length_action} {m.trimmed_share * 100:.0f} %" if m.length_action == "trimmed" else m.length_action or "—"
        headline = "заглушка" if m.fallback_headline else "ок"
        if m.orphan_title:
            headline += " + сирота"
        sheet = m.knowledge_state or "—"
        if m.knowledge_state == "ok":
            sheet += ", тезис" if m.thesis_kept else ", без тезиса"
        lines.append(
            f"| {m.draft_id} | {m.chars} | {target} | {rounds} | {trim} | "
            f"{'есть' if m.has_conclusion else 'НЕТ'} | {headline} | {sheet} | "
            f"{'—' if m.cost_rub is None else m.cost_rub} |"
        )
    return "\n".join(lines) + "\n"
