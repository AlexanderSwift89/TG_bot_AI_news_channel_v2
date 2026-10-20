"""The stand: the real `generate_post` over the golden set, per variant, recorded and priced.

    python -m scripts.quality_lab.run --variant gigachat --variant gigachat-deepseek-review --budget-rub 500
    python -m scripts.quality_lab.run --variant gigachat --offline        # replay only, free

Each variant is a model setup of the product (`VARIANTS`): who writes, who
reviews, how many rounds, the knowledge sheet on or off, the author's dossier
on or off (`post-author-dossier-v1`). A case is written by
the product's own `ContentGenerator.generate_post` -- the sheet, the author,
the chain of editor, fact-checker and revisions, the steps after the loop --
in the length range of the run (2500-3500 by default, the owner's decision
for the AI edition).

The transport is recorded: every chat request is keyed by the sha256 of its
provider and body, and an answer recorded once is replayed for free. A
comparison that changes only the editor reuses the author's recorded answers;
`--offline` never reaches the network. A paid call first passes the budget
guard of the run (`costs.py`), so the run stops before it would cross the
limit, never after.

Keys come from `.env.lab` (`DEEPSEEK_LAB_API_KEY`, `GIGACHAT_LAB_AUTH_KEY`,
`GIGACHAT_LAB_SCOPE`, `scripts/discovery_lab/env.py`); the production `.env` is
never read. Drafts, metrics and the comparison land in
`data/quality_lab/runs/<run>/`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.body_length import ORIGIN_OVERRIDE, BodyLength, metadata_value
from app.content_generation import ContentGenerator
from app.dossier import DOSSIER_METADATA_KEY
from app.knowledge import KNOWLEDGE_METADATA_KEY
from app.material import editorial_review_metadata
from app.usage_tracking import UsageRecord
from scripts.quality_lab import CASES_DIR, JOURNAL_PATH, RECORDINGS_DIR, RUNS_DIR
from scripts.quality_lab.build_cases import lab_settings
from scripts.quality_lab.cases import Case, load_cases
from scripts.quality_lab.costs import DEFAULT_USD_RUB, BudgetStop, CostJournal, planned_rub, price_record
from scripts.quality_lab.measure import PostMeasure, measure_post, summarize

DEFAULT_RANGE = (2500, 3500)
# What `_complete_text` needs to see to reach the transport in a replay: a key
# is checked before the request is built, and a replay never sends it.
REPLAY_KEY = "replay-only"


@dataclass(frozen=True)
class Variant:
    name: str
    author: str
    review: str = "same"
    rounds: int = 2
    knowledge: bool = True
    dossier: bool = False
    description: str = ""


VARIANTS: dict[str, Variant] = {
    variant.name: variant
    for variant in (
        Variant("gigachat", "gigachat", description="как в проде: GigaChat пишет, редактирует и проверяет"),
        Variant("gigachat-deepseek-review", "gigachat", "deepseek",
                description="автор GigaChat, редактор и фактчекер DeepSeek"),
        Variant("deepseek", "deepseek", description="DeepSeek пишет, редактирует и проверяет"),
        Variant("gigachat-3-rounds", "gigachat", rounds=3, description="как в проде, три раунда"),
        Variant("gigachat-deepseek-review-3-rounds", "gigachat", "deepseek", rounds=3,
                description="автор GigaChat, редактор и фактчекер DeepSeek, три раунда"),
        Variant("gigachat-no-sheet", "gigachat", knowledge=False, description="как в проде, без листа знаний"),
        Variant("gigachat-dossier", "gigachat", dossier=True,
                description="как в проде, с досье автора (post-author-dossier-v1)"),
        Variant("deepseek-dossier", "deepseek", dossier=True,
                description="DeepSeek пишет, редактирует и проверяет, с досье автора"),
    )
}


def request_key(provider: str, payload: dict[str, object]) -> str:
    """The identity of one chat request: its provider and its body, byte for byte."""

    body = json.dumps({"provider": provider, "payload": payload}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _prompt_chars(payload: dict[str, object]) -> int:
    messages = payload.get("messages")
    return sum(len(str(message.get("content", ""))) for message in messages if isinstance(message, dict)) \
        if isinstance(messages, list) else 0


Transport = Callable[[str, dict[str, object], int], "dict[str, object] | None"]


@dataclass
class Recorder:
    """The recorded transport of a run and the ledger of what each call cost."""

    directory: Path
    journal: CostJournal
    run_id: str
    offline: bool = False
    usd_rub: float = DEFAULT_USD_RUB
    variant: str = ""
    case: str = ""
    replayed: bool = False
    costs: dict[str, float] = field(default_factory=dict)
    spent: float = 0.0
    misses: int = 0

    def attach(self, generator: ContentGenerator, transport: Transport | None = None) -> None:
        """Route the generator's chat calls through the recording; `transport` is the live one."""

        live = transport or generator._post_chat

        def post_chat(provider: str, payload: dict[str, object], timeout: int) -> dict[str, object] | None:
            key = request_key(provider, payload)
            path = self.directory / f"{key}.json"
            if path.is_file():
                self.replayed = True
                return json.loads(path.read_text(encoding="utf-8"))["response"]
            self.replayed = False
            if self.offline:
                self.misses += 1
                generator._last_request_error = f"replay miss {key[:12]}: no recorded answer"
                return None
            self.journal.guard(
                planned_rub(provider, str(payload.get("model") or ""), _prompt_chars(payload), usd_rub=self.usd_rub),
                run=self.run_id,
                what=f"{self.variant}/{self.case}",
            )
            response = live(provider, payload, timeout)
            if response:
                self.directory.mkdir(parents=True, exist_ok=True)
                path.write_text(
                    json.dumps({"provider": provider, "response": response}, ensure_ascii=False), encoding="utf-8"
                )
            return response

        generator._post_chat = post_chat  # type: ignore[method-assign]
        if self.offline:
            generator._gigachat_access_token = lambda: REPLAY_KEY  # type: ignore[method-assign]
        generator.usage_sink = self.record

    def record(self, record: UsageRecord) -> None:
        """One ledger record: priced always, written to the journal only when it was paid for."""

        price = price_record(record, usd_rub=self.usd_rub)
        self.costs[record.call_id] = round(self.costs.get(record.call_id, 0.0) + price.rub, 6)
        if self.replayed:
            return
        self.spent += price.rub
        self.journal.append(
            {
                "run": self.run_id,
                "variant": self.variant,
                "case": self.case,
                "kind": record.kind,
                "provider": record.provider,
                "model": record.model,
                "input_tokens": record.input_tokens,
                "output_tokens": record.output_tokens,
                "rub": price.rub,
                "priced": price.priced,
            }
        )


def lab_generator(variant: Variant, *, keys: dict[str, str], offline: bool) -> ContentGenerator:
    """A generator of the variant's setup, on lab keys (dummy ones in a replay)."""

    deepseek = REPLAY_KEY if offline else keys.get("deepseek", "")
    gigachat = REPLAY_KEY if offline else keys.get("gigachat", "")
    settings = lab_settings(
        content_provider=variant.author,
        editorial_review_provider=variant.review,
        editorial_review_enabled=True,
        editorial_review_max_rounds=variant.rounds,
        editorial_fact_check_enabled=True,
        editorial_knowledge_enabled=variant.knowledge,
        editorial_dossier_enabled=variant.dossier,
        deepseek_api_key=deepseek,
        gigachat_api_key=gigachat,
        gigachat_scope=keys.get("gigachat_scope") or "GIGACHAT_API_PERS",
    )
    return ContentGenerator(settings=settings)


def write_case(generator: ContentGenerator, case: Case, body_range: tuple[int, int]) -> tuple[str, dict[str, str]]:
    """One draft of a case, and the metadata the service would store with it."""

    length = BodyLength(body_range[0], body_range[1], ORIGIN_OVERRIDE)
    generator.drain_prompt_logs()
    with generator.body_length_scope(length):
        body, _links = generator.generate_post(list(case.items), case.topic)
    metadata: dict[str, str] = {
        "topic": case.topic,
        "topic_label": case.topic_label,
        "body_length_json": metadata_value(length),
        "source_digest_json": json.dumps(generator.last_source_digest, ensure_ascii=False),
        **editorial_review_metadata(generator.last_editorial_review),
    }
    if generator.last_knowledge:
        metadata[KNOWLEDGE_METADATA_KEY] = json.dumps(generator.last_knowledge, ensure_ascii=False)
    if generator.last_dossier:
        metadata[DOSSIER_METADATA_KEY] = json.dumps(generator.last_dossier, ensure_ascii=False)
    metadata["prompt_logs_json"] = json.dumps(generator.drain_prompt_logs(), ensure_ascii=False)
    return body, metadata


def run_variant(
    variant: Variant,
    cases: Sequence[Case],
    recorder: Recorder,
    *,
    keys: dict[str, str],
    body_range: tuple[int, int] = DEFAULT_RANGE,
    out_dir: Path,
    transport: Transport | None = None,
) -> list[PostMeasure]:
    """Every case through one variant; the drafts and their numbers are written as they come."""

    measures: list[PostMeasure] = []
    for case in cases:
        generator = lab_generator(variant, keys=keys, offline=recorder.offline)
        recorder.variant, recorder.case = variant.name, case.case_id
        recorder.costs = {}
        recorder.attach(generator, transport)
        spent_before = recorder.spent
        body, metadata = write_case(generator, case, body_range)
        measure = measure_post(draft_id=case.case_id, body=body, metadata=metadata, costs=recorder.costs)
        measures.append(measure)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"{case.case_id}.json").write_text(
            json.dumps(
                {
                    "case_id": case.case_id,
                    "variant": variant.name,
                    "body": body,
                    "metadata": metadata,
                    "cost_rub": measure.cost_rub,
                    "spent_rub": round(recorder.spent - spent_before, 6),
                    "measure": measure.as_dict(),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    return measures


_ROWS: tuple[tuple[str, str], ...] = (
    ("headline_defect", "Заголовок-заглушка или сирота"),
    ("conclusion_present", "Блок вывода в тексте"),
    ("trim_over_5pct", "Обрезка после цикла > 5 %"),
    ("length_in_range", "Длина в диапазоне"),
    ("picked_farther", "Версия дальше от диапазона"),
    ("ready", "Готовые версии"),
    ("ready_first_round", "Готово с первого раунда"),
    ("sheet_with_thesis", "Лист знаний с тезисом"),
    ("dossier_ok", "Досье получено"),
    ("unreadable_answers", "Нечитаемые ответы"),
    ("single_source_blocks", "Блоки на одном источнике"),
)


def render_comparison(results: dict[str, list[PostMeasure]], *, run_id: str, body_range: tuple[int, int],
                      spent: float, usd_rub: float) -> str:
    """The variants side by side, in Russian."""

    names = list(results)
    summaries = {name: summarize(measures) for name, measures in results.items()}

    def cell(value: Any) -> str:
        if value is None:
            return "—"
        return f"{value * 100:.0f} %" if isinstance(value, float) else str(value)

    def number(value: Any) -> str:
        return "—" if value is None else f"{value:g}"

    def delta(value: float | None, reference: float | None) -> float | None:
        return None if value is None or reference is None else round(value - reference, 2)

    lines = [
        f"# Стенд качества: прогон {run_id}",
        "",
        f"Диапазон {body_range[0]}–{body_range[1]} знаков; потрачено в этом прогоне {spent:.2f} ₽ "
        f"(DeepSeek пересчитан по {usd_rub:g} ₽ за доллар).",
        "",
        "| Метрика | " + " | ".join(names) + " |",
        "|---|" + "---|" * len(names),
        "| Кейсов | " + " | ".join(str(summaries[name]["posts"]) for name in names) + " |",
    ]
    for key, label in _ROWS:
        lines.append(f"| {label} | " + " | ".join(cell(summaries[name][key]) for name in names) + " |")
    numbers = (
        ("unsupported_first_mean", "Неподтверждённые и опровергнутые, раунд 1 (среднее)"),
        ("unsupported_published_mean", "Неподтверждённые и опровергнутые, опубликованная версия (среднее)"),
        ("dossier_answered_mean", "Вопросов досье с ответом (среднее)"),
        ("cost_rub_mean", "Стоимость поста, ₽ (среднее)"),
    )
    for key, label in numbers:
        lines.append(f"| {label} | " + " | ".join(number(summaries[name][key]) for name in names) + " |")
    dossier_rub = [summaries[name]["cost_by_kind_mean"].get("post_dossier") for name in names]
    lines.append("| Досье, ₽ на пост (среднее) | " + " | ".join(number(rub) for rub in dossier_rub) + " |")
    base = summaries[names[0]]["cost_rub_mean"] if names else None
    lines.append(
        f"| Прибавка к `{names[0]}`, ₽ | "
        + " | ".join(number(delta(summaries[name]["cost_rub_mean"], base)) for name in names)
        + " |"
    )
    lines += ["", "Варианты:"]
    lines += [f"- `{name}` — {VARIANTS[name].description}" for name in names if name in VARIANTS]
    lines += ["", "Качество текста сравнивает судья: `python -m scripts.quality_lab.judge`."]
    return "\n".join(lines) + "\n"


def parse_range(value: str) -> tuple[int, int]:
    low, _, high = value.partition("-")
    return int(low), int(high)


def load_keys(env_file: str | None) -> dict[str, str]:
    """Lab keys from `.env.lab`; the production `.env` is refused by the loader."""

    from scripts.discovery_lab.env import load_lab_env

    env = load_lab_env(Path(env_file) if env_file else None)
    keys: dict[str, str] = {}
    for name, key in (("DEEPSEEK_LAB_API_KEY", "deepseek"), ("GIGACHAT_LAB_AUTH_KEY", "gigachat")):
        secret = env.secret(name)
        if secret:
            keys[key] = secret.reveal()
    keys["gigachat_scope"] = env.value("GIGACHAT_LAB_SCOPE") or ""
    return keys


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate the golden set through model variants.")
    parser.add_argument("--variant", action="append", default=[], choices=sorted(VARIANTS))
    parser.add_argument("--cases", default=str(CASES_DIR))
    parser.add_argument("--limit", type=int, default=0, help="first N cases only")
    parser.add_argument("--range", default=f"{DEFAULT_RANGE[0]}-{DEFAULT_RANGE[1]}", help="body length, e.g. 2500-3500")
    parser.add_argument("--budget-rub", type=float, default=None, help="hard stop of this run, rubles")
    parser.add_argument("--usd-rub", type=float, default=DEFAULT_USD_RUB)
    parser.add_argument("--offline", action="store_true", help="replay recorded answers only")
    parser.add_argument("--run-id", default="")
    parser.add_argument("--env-file", default=None)
    args = parser.parse_args(argv)

    from scripts.discovery_lab import ensure_repo_app

    ensure_repo_app()
    variants = [VARIANTS[name] for name in (args.variant or ["gigachat"])]
    cases = load_cases(Path(args.cases))
    if args.limit:
        cases = cases[: args.limit]
    if not cases:
        print(f"no cases in {args.cases}: run python -m scripts.quality_lab.build_cases first")
        return 2
    run_id = args.run_id or datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    body_range = parse_range(args.range)
    keys = {} if args.offline else load_keys(args.env_file)
    journal = CostJournal(JOURNAL_PATH, budget_rub=args.budget_rub)
    recorder = Recorder(RECORDINGS_DIR, journal, run_id, offline=args.offline, usd_rub=args.usd_rub)
    run_dir = RUNS_DIR / run_id
    results: dict[str, list[PostMeasure]] = {}
    stopped = ""
    try:
        for variant in variants:
            results[variant.name] = run_variant(
                variant, cases, recorder, keys=keys, body_range=body_range, out_dir=run_dir / variant.name
            )
    except BudgetStop as exc:
        # Stopped before the call that would cross the limit: what was written stays.
        stopped = str(exc)
    run_dir.mkdir(parents=True, exist_ok=True)
    report = render_comparison(results, run_id=run_id, body_range=body_range, spent=recorder.spent, usd_rub=args.usd_rub)
    if stopped:
        report += f"\nПрогон остановлен бюджетом: {stopped}\n"
    (run_dir / "report.md").write_text(report, encoding="utf-8")
    print(f"run {run_id}: {len(cases)} cases x {len(variants)} variants, spent {recorder.spent:.2f} RUB, "
          f"replay misses {recorder.misses}; report: {run_dir / 'report.md'}")
    if stopped:
        print(stopped)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
