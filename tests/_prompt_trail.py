"""The prompts the generator sends, recorded call by call on fixed inputs.

The machinery of the prompt snapshot (`tests/test_prompt_snapshots.py`). A
scenario drives the product's `ContentGenerator` through one pipeline -- a
post's day, a desk review with moderator notes, the Sunday digest, the channel
versions, the offline profile -- and returns its prompt log: every call in
order, with the system and the user part as the model would read them.

No network and no model. Two seams are replaced on the instance, nothing else:
`_post_chat`, the one HTTP call of a text completion, answers from a script
keyed by the kind of the call; `_generate_image_via_yandexart` returns a
constant cover. The prompt builders, the editorial loops, `_complete_text` and
the prompt log are the product's code, and the scripted transport checks that
the request body carries exactly the two parts the log recorded -- so the
trail is what a model receives, not what a test assembled.

Inputs are fixed and explicit: `Settings` gets every value a prompt reads, so
neither the developer's environment nor a changed default can move a byte;
the news items, the model answers and the published bodies are synthetic.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app.config import Settings
from app.content_generation import WEEKLY_DIGEST_TOPIC, ContentGenerator
from app.models import NormalizedNewsItem

SNAPSHOT_DIR = Path(__file__).parent / "snapshots" / "prompts"

# Environment switch of the recorder: `PROMPT_SNAPSHOTS=record` writes the
# trails instead of comparing them (`tests/test_prompt_snapshots.py`).
RECORD_SWITCH = "PROMPT_SNAPSHOTS"

PUBLISHED_AT = datetime(2026, 10, 5, 9, 0)
WEEK_KEY = "2026-10-04"
COVER_DATA_URI = "data:image/png;base64,iVBORw0KGgo="

# Limits the prompts quote. Smaller than production on purpose: the bodies in
# the trail stay short enough to read, and the numbers are inputs, not text.
BODY_MIN_CHARS = 300
BODY_MAX_CHARS = 700
MESSENGER_LIMIT = 400
DZEN_LIMIT = 3000
SELECTION_LIMIT = 6

MODERATOR_NOTES = "Добавь в вывод цифру из первого источника.\n\nУбери повтор во вводном абзаце."
COVER_GUIDANCE = "Без людей в кадре, только интерфейсы и схемы."

POST_KEYS = ("grounding", "topic_relevance", "structure", "specificity", "no_meta", "format", "language")


def trail_settings(
    *,
    offline: bool = False,
    topic_keywords: Mapping[str, list[str]] | None = None,
    dossier: bool = False,
) -> Settings:
    """Every setting a prompt or a loop reads, spelled out.

    `offline` is the profile of a keyless install: the local writer, the local
    cover, no editor. Otherwise DeepSeek writes and reviews and YandexART draws,
    with keys that never leave the process. `dossier` switches the author's
    dossier on (`post-author-dossier-v1`).
    """

    keywords = dict(topic_keywords or DEFAULT_TOPIC_KEYWORDS)
    return Settings(
        sqlite_path=":memory:",
        moderator_token="test-token",
        content_provider="local" if offline else "deepseek",
        image_provider="local" if offline else "yandexart",
        source_provider="local",
        deepseek_api_key="" if offline else "snapshot-key",
        gigachat_api_key="",
        yandex_art_api_key="" if offline else "snapshot-key",
        yandex_art_folder_id="" if offline else "snapshot-folder",
        yandex_art_style="digital illustration",
        yandex_art_prompt_max_chars=500,
        gnews_api_key="",
        rss_urls=[],
        post_body_min_chars=BODY_MIN_CHARS,
        post_body_max_chars=BODY_MAX_CHARS,
        editorial_review_enabled=True,
        editorial_review_max_rounds=2,
        editorial_review_min_score=4,
        editorial_review_provider="same",
        editorial_fact_check_enabled=True,
        editorial_knowledge_enabled=True,
        editorial_dossier_enabled=dossier,
        messenger_editorial_review_max_rounds=2,
        topic_selection_min_items=3,
        daily_topics=list(keywords),
        topic_keywords=keywords,
    )


DEFAULT_TOPIC_KEYWORDS: dict[str, list[str]] = {
    "llm_and_agents": ["LLM", "агент", "agent"],
    "ai_in_business": ["бизнес", "business"],
    "ai_in_development": ["разработк", "developer"],
    "robotics_and_hardware": ["робот", "robot"],
    "ai_regulation_and_security": ["регулирован", "regulation"],
}


@dataclass(frozen=True)
class TrailFixture:
    """The synthetic material of one rubric: news, model answers, published bodies.

    `name` prefixes the snapshot files of the fixture. The texts are what the
    scripted model answers; they reach the trail only where the pipeline hands
    an answer on -- the author's body to the editor, a revision to the next
    round, the art director's description to the cover call.
    """

    name: str
    topic: str
    label_ru: str
    label_en: str
    items: tuple[NormalizedNewsItem, ...]
    post: str
    post_revised: str
    english: str
    titles_json: str
    cover: str
    digest_posts: tuple[str, ...]
    digest: str
    digest_revised: str
    digest_english: str
    digest_cover: str
    messenger_long: str
    messenger: str
    messenger_revised: str
    dzen: str


def news_item(title: str, summary: str, language: str, slug: str) -> NormalizedNewsItem:
    host = "example.ru" if language == "ru" else "example.com"
    return NormalizedNewsItem(
        source_name="rss" if language == "ru" else "gnews",
        title=title,
        canonical_url=f"https://{host}/news/{slug}",
        dedup_signature=slug,
        language=language,  # type: ignore[arg-type]
        quality_score=0.8,
        published_at=PUBLISHED_AT,
        summary=summary,
    )


AI_FIXTURE = TrailFixture(
    name="ai",
    topic="llm_and_agents",
    label_ru="LLM и агенты",
    label_en="LLM and agents",
    items=(
        news_item(
            "Северный банк перевёл агентов поддержки в работу",
            "Банк сообщил, что агенты на базе LLM закрывают 40% типовых обращений без оператора.",
            "ru",
            "bank-agents",
        ),
        news_item(
            "Платформа «Полка» открыла агентам внутренний поиск",
            "Агенты получили доступ к каталогу и остаткам, ответы проверяет дежурный сотрудник.",
            "ru",
            "polka-search",
        ),
        news_item(
            "Acme Labs ships an agent SDK with tool-call logs",
            "Every tool call an agent makes is logged, so teams can audit actions before production.",
            "en",
            "acme-sdk",
        ),
        news_item(
            "Survey: inference cost is the top blocker for agents",
            "Acme Research polled 300 teams; most named inference cost as the main obstacle.",
            "en",
            "acme-survey",
        ),
    ),
    post=(
        "LLM и агенты: Банки переводят агентов поддержки в работу\n\n"
        "Северный банк перевёл агентов поддержки из пилота в работу — они закрывают 40% "
        "типовых обращений без оператора.\n\n"
        "Где агенты уже работают:\n\n"
        "В поддержке агент отвечает на типовые вопросы и передаёт сложные случаи людям.\n\n"
        "Что тормозит внедрение:\n\n"
        "Команды называют главным препятствием цену инференса и просят журнал действий агента.\n\n"
        "Что это значит для индустрии:\n\n"
        "Агент окупается там, где поток обращений велик, а каждое действие можно проверить."
    ),
    post_revised=(
        "LLM и агенты: Банки переводят агентов поддержки в работу\n\n"
        "Северный банк перевёл агентов поддержки из пилота в работу — они закрывают 40% "
        "типовых обращений без оператора.\n\n"
        "Где агенты уже работают:\n\n"
        "По данным банка, агент отвечает на типовые вопросы, а сложные случаи передаёт людям.\n\n"
        "Что тормозит внедрение:\n\n"
        "В опросе Acme Research команды назвали главным препятствием цену инференса; "
        "Acme Labs отвечает журналом вызовов инструментов.\n\n"
        "Что это значит для индустрии:\n\n"
        "Агент окупается там, где поток обращений велик, а каждое действие видно в журнале."
    ),
    english=(
        "Banks move support agents into production\n\n"
        "Northern Bank has moved its support agents from pilot to production: they close 40% "
        "of routine requests without an operator.\n\n"
        "Where agents already work:\n\n"
        "According to the bank, the agent answers routine questions and hands complex cases to people.\n\n"
        "What slows adoption:\n\n"
        "In an Acme Research survey, teams named inference cost the main obstacle; Acme Labs "
        "answers with a log of tool calls.\n\n"
        "What this means for the industry:\n\n"
        "An agent pays off where request volume is high and every action shows in the log."
    ),
    titles_json=json.dumps(
        {
            "titles": {
                "1": "Northern Bank moves support agents into production",
                "2": "Polka platform opens its internal search to agents",
            }
        },
        ensure_ascii=False,
    ),
    cover="Светлый зал поддержки, на мониторах схема маршрута обращения от агента к оператору, синие тона.",
    digest_posts=(
        "LLM и агенты: Банки переводят агентов поддержки в работу\n\n"
        "Северный банк закрывает агентами 40% типовых обращений без оператора.",
        "ИИ в бизнесе: Ритейл считает экономику ассистентов\n\n"
        "Сеть «Полка» подсчитала, что ассистент вдвое сокращает время ответа покупателю.",
        "ИИ в разработке: Команды проверяют код агентами\n\n"
        "Acme Labs показала агента, который пишет тесты к каждому изменению.",
    ),
    digest=(
        "Недельный дайджест: Агенты выходят из пилотов\n\n"
        "На неделе компании обсуждали не возможности агентов, а их экономику и контроль.\n\n"
        "Поддержка и продажи:\n\n"
        "Северный банк закрывает агентами 40% типовых обращений, а сеть «Полка» вдвое "
        "сократила время ответа покупателю.\n\n"
        "Разработка:\n\n"
        "Acme Labs показала агента, который пишет тесты к каждому изменению.\n\n"
        "Что это значит для индустрии:\n\n"
        "Агенты становятся рабочим инструментом там, где результат можно измерить."
    ),
    digest_revised=(
        "Недельный дайджест: Агенты выходят из пилотов\n\n"
        "Неделя показала, что компании считают экономику агентов, а не обсуждают их возможности.\n\n"
        "Поддержка и продажи:\n\n"
        "Северный банк закрывает агентами 40% типовых обращений, а сеть «Полка» вдвое "
        "сократила время ответа покупателю.\n\n"
        "Разработка:\n\n"
        "Acme Labs показала агента, который пишет тесты к каждому изменению кода.\n\n"
        "Что это значит для индустрии:\n\n"
        "Агенты становятся рабочим инструментом там, где результат можно измерить в цифрах."
    ),
    digest_english=(
        "Agents leave the pilots\n\n"
        "The week showed companies counting the economics of agents rather than discussing their promise.\n\n"
        "Support and sales:\n\n"
        "Northern Bank closes 40% of routine requests with agents, and the Polka chain halved "
        "its response time.\n\n"
        "Development:\n\n"
        "Acme Labs showed an agent that writes tests for every code change.\n\n"
        "What this means for the industry:\n\n"
        "Agents become a working tool wherever the result can be measured."
    ),
    digest_cover="Три окна интерфейса на светлом фоне: чат поддержки, витрина магазина, редактор кода.",
    messenger_long=(
        "LLM и агенты: Банки переводят агентов поддержки в работу\n\n"
        "🏦 Северный банк перевёл агентов поддержки из пилота в работу, и теперь они закрывают "
        "40% типовых обращений клиентов без участия оператора.\n\n"
        "🔍 По данным банка, агент отвечает на типовые вопросы, а сложные и нестандартные случаи "
        "сразу передаёт людям.\n\n"
        "💸 В опросе Acme Research команды назвали главным препятствием цену инференса.\n\n"
        "✅ Агент окупается там, где поток обращений велик, а каждое действие можно проверить."
    ),
    messenger=(
        "LLM и агенты: Банки переводят агентов поддержки в работу\n\n"
        "🏦 Северный банк закрывает агентами 40% типовых обращений без оператора.\n\n"
        "🔍 Сложные случаи агент передаёт людям.\n\n"
        "💸 Главное препятствие внедрения — цена инференса.\n\n"
        "✅ Агент окупается при большом потоке обращений."
    ),
    messenger_revised=(
        "LLM и агенты: Банки переводят агентов поддержки в работу\n\n"
        "🏦 Северный банк закрывает агентами 40% типовых обращений без оператора.\n\n"
        "🔍 По данным банка, сложные случаи агент передаёт людям.\n\n"
        "💸 Команды в опросе Acme Research назвали главным препятствием цену инференса.\n\n"
        "✅ Агент окупается при большом потоке обращений."
    ),
    dzen="Версия для Дзена: агенты поддержки в Северном банке.",
)


# --- The scripted model ---------------------------------------------------------


def _verdict(verdict: str, scores: Mapping[str, int], issues: list[dict[str, str]], summary: str) -> str:
    return json.dumps(
        {"verdict": verdict, "scores": dict(scores), "issues": issues, "summary": summary},
        ensure_ascii=False,
    )


def _scores(value: int, **overrides: int) -> dict[str, int]:
    scores = {key: value for key in POST_KEYS}
    scores.update(overrides)
    return scores


REVISE_GROUNDING = _verdict(
    "revise",
    _scores(5, grounding=3, specificity=3),
    [
        {
            "criterion": "grounding",
            "severity": "blocker",
            "problem": "цифра во вводном абзаце не прослеживается до источников",
            "fix": "опереться на цифру из первого источника",
        },
        {
            "criterion": "specificity",
            "severity": "major",
            "problem": "второй блок не называет ни одной компании",
            "fix": "назвать компанию из источников",
        },
    ],
    "Нужна опора на источники и конкретика во втором блоке.",
)

REVISE_SPECIFICITY = _verdict(
    "revise",
    _scores(5, specificity=3),
    [
        {
            "criterion": "specificity",
            "severity": "major",
            "problem": "вывод повторяет вводный абзац",
            "fix": "закончить выводом, которого нет в начале",
        }
    ],
    "Вывод нужно сделать самостоятельным.",
)

REVISE_DIGEST = _verdict(
    "revise",
    _scores(5, structure=3),
    [
        {
            "criterion": "structure",
            "severity": "major",
            "problem": "вводный абзац не формулирует сквозной тезис недели",
            "fix": "начать с тезиса, который объединяет посты недели",
        }
    ],
    "Нужен сквозной тезис во вводном абзаце.",
)

APPROVE = _verdict("approve", _scores(5), [], "Материал готов к публикации.")

FACT_CHECK = json.dumps(
    {
        "claims": [
            {"claim": "цифра во вводном абзаце", "status": "supported", "source": "1", "note": ""},
            {
                "claim": "команды просят журнал действий",
                "status": "unsupported",
                "source": "",
                "note": "в источниках этого нет",
            },
            {"claim": "окупаемость при большом потоке", "status": "unverifiable", "source": "", "note": ""},
        ],
        "advisory_notes": ["Срок окупаемости в источниках не назван."],
    },
    ensure_ascii=False,
)

# The ledger of a version with nothing to object to: the fact-checker reads
# every version since the chain change (`app/editorial_chain.py`).
FACT_CHECK_CLEAN = json.dumps(
    {
        "claims": [
            {"claim": "цифра во вводном абзаце", "status": "supported", "source": "1", "note": ""},
        ],
        "advisory_notes": [],
    },
    ensure_ascii=False,
)

MESSENGER_FACT_CHECK = json.dumps(
    {
        "claims": [
            {
                "claim": "главное препятствие внедрения",
                "status": "unsupported",
                "source": "",
                "note": "в каноне это сказано об опросе, а не о всех командах",
            }
        ],
        "advisory_notes": [],
    },
    ensure_ascii=False,
)


MESSENGER_FACT_CHECK_CLEAN = json.dumps(
    {
        "claims": [
            {"claim": "40% типовых обращений", "status": "supported", "source": "1", "note": ""},
        ],
        "advisory_notes": [],
    },
    ensure_ascii=False,
)


def knowledge_sheet(fixture: TrailFixture) -> str:
    """The researcher's sheet for a fixture: a fact its first source carries, plain context."""

    first = fixture.items[0]
    return json.dumps(
        {
            "facts": [{"source": 1, "fact": first.summary}],
            "context": ["Тема дня объясняется через то, как меняется ежедневная работа команд."],
            "terms": [{"term": "пилот", "explain": "проба на части процесса до полного внедрения"}],
            "implications": ["Решение о внедрении принимают по измеримому результату."],
            "angle": "Новое приживается там, где результат можно измерить.",
            "questions": ["Что меняется для тех, кто внедряет?"],
        },
        ensure_ascii=False,
    )


def _opening(text: str, words: int = 7) -> str:
    """The first words of a source's description: a quote the dossier's veto finds verbatim."""

    return " ".join(text.split()[:words]).rstrip(",.;:")


def research_sheet(fixture: TrailFixture) -> str:
    """The sheet in its research form: the questions of the thesis, one per key."""

    sheet = json.loads(knowledge_sheet(fixture))
    sheet["questions"] = {
        "mechanism": "Как устроено то, что описывают главные сюжеты?",
        "proof": "Что в источниках подтверждает или опровергает тезис?",
        "novelty": "Что изменилось по сравнению с прежним положением дел?",
        "limits": "Где пределы и риски?",
        "practice": "Что делать тем, кого это касается?",
    }
    return json.dumps(sheet, ensure_ascii=False)


def dossier_answer(fixture: TrailFixture) -> str:
    """The expert's dossier: quotes of the first two sources, every status, the thesis holds."""

    first, second = (_opening(item.summary) for item in fixture.items[:2])
    return json.dumps(
        {
            "evidence": [
                {"question": "mechanism", "source": 1, "quote": first},
                {"question": "proof", "source": 2, "quote": second},
                {"question": "practice", "source": 1, "quote": first},
            ],
            "answers": [
                {
                    "question": "mechanism",
                    "status": "answered",
                    "answer": f"{first}.",
                    "explain": "Решение работает там, где результат можно проверить.",
                },
                {"question": "proof", "status": "answered", "answer": f"{second}.", "explain": ""},
                {
                    "question": "novelty",
                    "status": "not_in_sources",
                    "answer": "",
                    "explain": "Источники не сравнивают с прежним положением дел.",
                },
                {"question": "limits", "status": "not_in_sources", "answer": "", "explain": ""},
                {
                    "question": "practice",
                    "status": "partial",
                    "answer": f"{first}.",
                    "explain": "Сначала измерить результат на части процесса.",
                },
            ],
            "thesis_check": {"verdict": "holds", "thesis": ""},
        },
        ensure_ascii=False,
    )


def scripts(fixture: TrailFixture) -> dict[str, dict[str, list[str]]]:
    """The model's answers per scenario, per kind, in the order they are asked for."""

    post_day = {
        "topic_selection": ['{"selected_indices": [1, 2, 3, 4]}'],
        "post_knowledge": [knowledge_sheet(fixture)],
        "post_summary": [fixture.post],
        "editorial_review": [REVISE_GROUNDING, APPROVE],
        "editorial_fact_check": [FACT_CHECK, FACT_CHECK_CLEAN],
        "editorial_revision": [fixture.post_revised],
        "source_titles_translation": [fixture.titles_json],
        "post_translation": [fixture.english],
        "image_prompt": [fixture.cover],
    }
    return {
        "post_day": post_day,
        # The same day with the author's dossier (`post-author-dossier-v1`).
        "post_day_dossier": {
            **post_day,
            "post_knowledge": [research_sheet(fixture)],
            "post_dossier": [dossier_answer(fixture)],
        },
        "desk_review": {
            "moderator_revision": [fixture.post_revised],
            "editorial_review": [REVISE_SPECIFICITY, APPROVE],
            "editorial_fact_check": [FACT_CHECK_CLEAN],
            "editorial_revision": [fixture.post_revised],
        },
        "digest": {
            "weekly_digest": [fixture.digest],
            "editorial_review": [REVISE_DIGEST, APPROVE],
            "editorial_fact_check": [FACT_CHECK_CLEAN],
            "editorial_revision": [fixture.digest_revised],
            "digest_translation": [fixture.digest_english],
            "image_prompt": [fixture.digest_cover],
        },
        "channels": {
            "surface_adapt_max": [fixture.messenger_long, fixture.messenger],
            "messenger_editorial_review": [REVISE_GROUNDING, APPROVE],
            "messenger_editorial_fact_check": [MESSENGER_FACT_CHECK, MESSENGER_FACT_CHECK_CLEAN],
            "messenger_editorial_revision": [fixture.messenger_revised],
            "surface_adapt_dzen": [fixture.dzen],
        },
        "offline": {},
    }


class ScriptedTransport:
    """`_post_chat` that answers from a script and proves what was sent.

    The kind of the call is read from the entry `_complete_text` logged just
    before the request, and the request body must carry exactly that entry's
    two parts. Each kind's answers are used in order; the last one repeats.
    """

    def __init__(self, generator: ContentGenerator, script: Mapping[str, list[str]]) -> None:
        self.generator = generator
        self.script = {kind: list(answers) for kind, answers in script.items()}

    def __call__(self, provider: str, payload: dict[str, object], timeout: int) -> dict[str, object]:
        entry = self.generator._prompt_logs[-1]
        assert payload["messages"] == [
            {"role": "system", "content": entry.system_prompt},
            {"role": "user", "content": entry.user_prompt},
        ], f"the request for {entry.kind} is not what the prompt log recorded"
        answers = self.script.get(entry.kind)
        assert answers, f"no scripted answer for {entry.kind}"
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        return {
            "choices": [{"message": {"role": "assistant", "content": answer}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
        }


# --- Scenarios ----------------------------------------------------------------------


def _post_day(generator: ContentGenerator, fixture: TrailFixture) -> None:
    """`ingest_and_prepare` in miniature: selection, author, editor, titles, English, cover."""

    items = list(fixture.items)
    generator.select_items_for_topic(items, fixture.topic, SELECTION_LIMIT)
    body, links = generator.generate_post(items, fixture.topic)
    generator.translate_source_titles(links)
    generator.translate_to_en(body, topic_label=fixture.label_ru, topic_label_en=fixture.label_en)
    generator.generate_image(body, fixture.topic, guidance=COVER_GUIDANCE)


def _desk_review(generator: ContentGenerator, fixture: TrailFixture) -> None:
    """«Ещё цикл редактуры» on a stored draft with the moderator's notes."""

    links = [
        {"title": item.title, "url": item.canonical_url, "language": item.language}
        for item in fixture.items
    ]
    generator.run_editorial_review(
        fixture.post,
        topic=fixture.topic,
        sources=generator.source_digest_from_links(links),  # type: ignore[arg-type]
        moderator_notes=MODERATOR_NOTES,
    )


def _digest(generator: ContentGenerator, fixture: TrailFixture) -> None:
    """The Sunday digest: author, editor, English edition, cover."""

    body = generator.generate_weekly_digest(list(fixture.digest_posts), week_key=WEEK_KEY)
    generator.translate_to_en(body, kind="digest_translation", digest=True)
    generator.generate_image(body, WEEKLY_DIGEST_TOPIC)


def _channels(generator: ContentGenerator, fixture: TrailFixture) -> None:
    """The messenger version with its editorial loop, then the Dzen version."""

    generator.adapt_for_surface(
        fixture.post_revised,
        surface_kind="max",
        limit_chars=MESSENGER_LIMIT,
        topic_label=fixture.label_ru,
    )
    generator.adapt_for_surface(
        fixture.post_revised,
        surface_kind="dzen",
        limit_chars=DZEN_LIMIT,
        topic_label=fixture.label_ru,
    )


def _offline(generator: ContentGenerator, fixture: TrailFixture) -> None:
    """The keyless profile: every local branch that writes a prompt into the log."""

    items = list(fixture.items)
    generator.select_items_for_topic(items, fixture.topic, SELECTION_LIMIT)
    generator.generate_post([], fixture.topic)
    body, links = generator.generate_post(items, fixture.topic)
    generator.translate_source_titles(links)
    generator.translate_to_en(body, topic_label=fixture.label_ru, topic_label_en=fixture.label_en)
    generator.generate_weekly_digest(list(fixture.digest_posts), week_key=WEEK_KEY)
    generator.generate_image(body, fixture.topic, guidance=COVER_GUIDANCE)


SCENARIOS: dict[str, Callable[[ContentGenerator, TrailFixture], None]] = {
    "post_day": _post_day,
    "post_day_dossier": _post_day,
    "desk_review": _desk_review,
    "digest": _digest,
    "channels": _channels,
    "offline": _offline,
}


def run_trail(
    scenario: str,
    fixture: TrailFixture,
    *,
    configure: Callable[[ContentGenerator], None] | None = None,
    settings: Settings | None = None,
) -> list[dict[str, str]]:
    """The prompt log of one scenario on a fresh generator.

    `configure` runs on the generator before the scenario -- whatever an
    owner's settings would have told it.
    """

    generator = ContentGenerator(
        settings or trail_settings(offline=scenario == "offline", dossier=scenario == "post_day_dossier")
    )
    if configure is not None:
        configure(generator)
    generator._post_chat = ScriptedTransport(generator, scripts(fixture)[scenario])  # type: ignore[method-assign]
    generator._generate_image_via_yandexart = lambda prompt: COVER_DATA_URI  # type: ignore[method-assign]
    SCENARIOS[scenario](generator, fixture)
    return generator.drain_prompt_logs()


# --- Rendering and comparison -----------------------------------------------------


def render_trail(logs: Iterable[Mapping[str, str]], *, title: str) -> str:
    """One readable text: a header per call, then its system and its user part."""

    lines = [f"# {title}", ""]
    for index, entry in enumerate(logs, start=1):
        header = f"=== {index} {entry['kind']} · {entry['provider']}"
        if entry.get("round"):
            header = f"{header} · round {entry['round']}"
        lines += [header, "--- system", entry["system_prompt"], "--- user", entry["user_prompt"], ""]
    return "\n".join(lines)


def _sections(text: str) -> list[str]:
    parts = text.split("\n=== ")
    return [parts[0], *(f"=== {part}" for part in parts[1:])]


def first_difference(name: str, expected: str, actual: str) -> str:
    """Which call of the trail changed, and the first line where it did."""

    old, new = _sections(expected), _sections(actual)
    for index in range(max(len(old), len(new))):
        before = old[index] if index < len(old) else ""
        after = new[index] if index < len(new) else ""
        if before == after:
            continue
        header = (after or before).splitlines()[0] if (after or before) else "(end of trail)"
        before_lines, after_lines = before.splitlines(), after.splitlines()
        for number in range(max(len(before_lines), len(after_lines))):
            was = before_lines[number] if number < len(before_lines) else "(nothing)"
            now = after_lines[number] if number < len(after_lines) else "(nothing)"
            if was != now:
                return (
                    f"prompt trail {name}: the call «{header}» differs from the snapshot "
                    f"at its line {number + 1}\n  recorded: {was!r}\n  now:      {now!r}"
                )
        return f"prompt trail {name}: the call «{header}» differs from the snapshot"
    return f"prompt trail {name}: differs from the snapshot"
