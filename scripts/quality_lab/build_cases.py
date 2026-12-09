"""Build the golden set from real feeds: «rubric × day» cases (`docs/quality_lab.md`).

    python -m scripts.quality_lab.build_cases --days 14 --max-cases 10

The database holds no fortnight of past days, so the set is collected from the
feeds themselves: every RSS feed is read once, its items normalised by the
product (`normalize_items`), grouped by the day they were published, and for
each rubric of the plan the day's items about it are kept -- by the same
keyword relevance the product falls back on (`filter_items_by_topic`). A day
and rubric with fewer than `--min-items` items is not a case. Cases are spread
over the rubrics in turn, newest days first, and frozen under
`data/quality_lab/cases/`. Synthetic news is not a golden set: nothing here
writes an item.

Reads no keys and no `.env`; RSS needs neither.
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from collections.abc import Callable, Sequence
from datetime import date, datetime, timedelta
from pathlib import Path

from app.config import Settings
from app.content_generation import ContentGenerator, topic_label
from app.models import NormalizedNewsItem
from scripts.quality_lab import CASES_DIR
from scripts.quality_lab.cases import Case, save_case

# The reference feed list of the AI edition (`.env.example`, `RSS_URLS`); the
# production list lives in the VM's `.env`, which the lab never reads.
DEFAULT_FEEDS: tuple[str, ...] = (
    "https://techcrunch.com/category/artificial-intelligence/feed/",
    "https://venturebeat.com/category/ai/feed/",
    "https://www.technologyreview.com/topic/artificial-intelligence/feed/",
    "https://rss.arxiv.org/rss/cs.ai",
    "https://openai.com/news/rss.xml",
    "https://habr.com/ru/rss/hubs/artificial_intelligence/articles/?fl=ru",
    "https://habr.com/ru/rss/flows/ai_and_ml/articles/?fl=ru",
    "https://habr.com/ru/rss/hubs/machine_learning/articles/?fl=ru",
    "https://nplus1.ru/rss",
)


def lab_settings(**overrides: object) -> Settings:
    """Settings of the lab: never the `.env` file, no production key, no database file."""

    values: dict[str, object] = {
        "sqlite_path": ":memory:",
        "moderator_token": "quality-lab",
        "source_provider": "real",
        "content_provider": "local",
        "image_provider": "local",
        "deepseek_api_key": "",
        "gigachat_api_key": "",
        "gnews_api_key": "",
        "yandex_art_api_key": "",
        "scheduler_enabled": False,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def group_by_window(
    items: Sequence[NormalizedNewsItem], *, since: date, window_days: int = 1
) -> dict[str, list[NormalizedNewsItem]]:
    """Items by issue day: each day takes what was published in the `window_days` up to it.

    The windows do not overlap -- issue days step back from the newest by the
    window -- so two cases never share their news.
    """

    dated = [item for item in items if item.published_at.date() >= since]
    if not dated:
        return {}
    window = max(window_days, 1)
    newest = max(item.published_at.date() for item in dated)
    windows: dict[str, list[NormalizedNewsItem]] = defaultdict(list)
    for item in dated:
        back = (newest - item.published_at.date()).days // window
        windows[(newest - timedelta(days=back * window)).isoformat()].append(item)
    return dict(windows)


def build_cases(
    items: Sequence[NormalizedNewsItem],
    *,
    topics: Sequence[str],
    on_topic: Callable[[list[NormalizedNewsItem], str], list[NormalizedNewsItem]],
    since: date,
    per_case: int = 10,
    min_items: int = 4,
    max_cases: int = 10,
    window_days: int = 1,
) -> list[Case]:
    """Cases from normalised items: per rubric and issue day, the on-topic items, rubrics taken in turn."""

    days = group_by_window(items, since=since, window_days=window_days)
    per_topic: dict[str, list[Case]] = {}
    for topic in topics:
        found: list[Case] = []
        for day in sorted(days, reverse=True):
            chosen = on_topic(days[day], topic)[:per_case]
            if len(chosen) >= min_items:
                found.append(Case(f"{topic}-{day}", topic, topic_label(topic), day, chosen))
        per_topic[topic] = found
    cases: list[Case] = []
    while len(cases) < max_cases and any(per_topic.values()):
        for topic in topics:
            if per_topic[topic] and len(cases) < max_cases:
                cases.append(per_topic[topic].pop(0))
    return cases


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Freeze «rubric × day» cases from real RSS feeds.")
    parser.add_argument("--days", type=int, default=14, help="how many days back to keep")
    parser.add_argument("--per-case", type=int, default=10, help="items per case at most")
    parser.add_argument("--min-items", type=int, default=4, help="fewer on-topic items is not a case")
    parser.add_argument("--max-cases", type=int, default=10)
    parser.add_argument("--window-days", type=int, default=2, help="days of news one case is written from")
    parser.add_argument("--per-feed", type=int, default=60, help="entries read from each feed")
    parser.add_argument("--topic", action="append", default=[], help="a rubric slug; default: every rubric")
    parser.add_argument("--feed", action="append", default=[], help="an RSS url; default: the reference list")
    parser.add_argument("--out", default=str(CASES_DIR))
    args = parser.parse_args(argv)

    from app import sources
    from app.ingestion import normalize_items
    from app.sources import SourceClient

    # A daily run keeps the newest eight entries of a feed; a golden set of past
    # days needs every entry the feed still carries.
    sources._MAX_ITEMS_PER_FEED = args.per_feed
    feeds = list(args.feed) or list(DEFAULT_FEEDS)
    settings = lab_settings(rss_urls=feeds)
    client = SourceClient(settings)
    items = normalize_items(client.fetch_rss(feeds))
    for warning in client.fetch_warnings:
        print(f"feed warning: {warning}")
    generator = ContentGenerator(settings=settings)
    topics = list(args.topic) or list(settings.topic_keywords)
    since = datetime.now().date() - timedelta(days=args.days)
    cases = build_cases(
        items,
        topics=topics,
        on_topic=generator.filter_items_by_topic,
        since=since,
        per_case=args.per_case,
        min_items=args.min_items,
        max_cases=args.max_cases,
        window_days=args.window_days,
    )
    out = Path(args.out)
    for case in cases:
        save_case(case, out)
    days = sorted({case.day for case in cases})
    print(f"{len(items)} items from {len(feeds)} feeds; {len(cases)} cases over {len(days)} days -> {out}")
    if len(cases) < args.max_cases:
        print("fewer cases than asked: the feeds keep only their latest entries; run again on later days")
    return 0


if __name__ == "__main__":
    sys.exit(main())
