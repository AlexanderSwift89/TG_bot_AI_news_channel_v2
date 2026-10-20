"""The golden set: «rubric × day» cases of real news, frozen as JSON (`docs/quality_lab.md`).

A case is what one daily post is written from: a rubric of the
administrator's plan, a day, and the on-topic news items of that day as the
product normalised them. Frozen once, it lets every variant of a prompt or a
model be measured on the same input. The cases hold feed titles and excerpts,
so they live under `data/quality_lab/cases/` (git-ignored), never in git.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from app.models import NormalizedNewsItem


@dataclass(slots=True)
class Case:
    case_id: str
    topic: str
    topic_label: str
    day: str
    items: list[NormalizedNewsItem] = field(default_factory=list)


def item_to_dict(item: NormalizedNewsItem) -> dict[str, object]:
    return {
        "source_name": item.source_name,
        "title": item.title,
        "canonical_url": item.canonical_url,
        "dedup_signature": item.dedup_signature,
        "language": item.language,
        "quality_score": item.quality_score,
        "published_at": item.published_at.isoformat(),
        "summary": item.summary,
    }


def item_from_dict(payload: dict[str, object]) -> NormalizedNewsItem:
    return NormalizedNewsItem(
        source_name=str(payload["source_name"]),
        title=str(payload["title"]),
        canonical_url=str(payload["canonical_url"]),
        dedup_signature=str(payload["dedup_signature"]),
        language=str(payload["language"]),  # type: ignore[arg-type]
        quality_score=float(payload["quality_score"]),  # type: ignore[arg-type]
        published_at=datetime.fromisoformat(str(payload["published_at"])),
        summary=str(payload.get("summary") or ""),
    )


def save_case(case: Case, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{case.case_id}.json"
    payload = {
        "case_id": case.case_id,
        "topic": case.topic,
        "topic_label": case.topic_label,
        "day": case.day,
        "items": [item_to_dict(item) for item in case.items],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_case(path: Path) -> Case:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return Case(
        case_id=str(payload["case_id"]),
        topic=str(payload["topic"]),
        topic_label=str(payload.get("topic_label") or payload["topic"]),
        day=str(payload["day"]),
        items=[item_from_dict(entry) for entry in payload.get("items") or []],
    )


def load_cases(directory: Path) -> list[Case]:
    """Every case of a directory, in the order of their ids."""

    return [load_case(path) for path in sorted(directory.glob("*.json"))]
