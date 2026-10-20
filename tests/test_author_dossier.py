"""The author's dossier: five questions of the thesis answered from the sources before the article.

`openspec/changes/post-author-dossier-v1`. The owner's Generated Knowledge
Prompting chain for the author -- theses, five questions to them, a
specialist's answers from the articles, the article -- in three calls: the
knowledge sheet asks the questions in its research form, `post_dossier`
answers them with quotes, and the author writes from the dossier. Python holds
every answer to the sources before the author reads it.
"""

from __future__ import annotations

import json
import re

from app.edition import AI_EDITION, rubric_edition
from app.knowledge import QUESTION_SLOTS, KnowledgeSheet, parse_knowledge
from app.models import NormalizedNewsItem
from app.prompts import POST_KNOWLEDGE, POST_KNOWLEDGE_RESEARCH
from tests._prompt_trail import PUBLISHED_AT

# The words of the AI niche a moderator's prompt must not carry
# (`tests/test_owner_edition.py`).
AI_NICHE = re.compile(r"AI|ИИ|искусственн|нейросет|индустри|industry")


def _item(title: str, summary: str, slug: str, language: str = "ru") -> NormalizedNewsItem:
    return NormalizedNewsItem(
        source_name="rss",
        title=title,
        canonical_url=f"https://example.ru/news/{slug}",
        dedup_signature=slug,
        language=language,
        quality_score=0.8,
        published_at=PUBLISHED_AT,
        summary=summary,
    )


ITEMS = [
    _item(
        "Северный банк перевёл агентов поддержки в работу",
        "Агенты на базе LLM закрывают 40% типовых обращений без оператора, сообщил банк.",
        "bank",
    ),
    _item("Acme Labs выпустила SDK для агентов", "Каждый вызов инструмента пишется в журнал действий.", "acme"),
    _item("Опрос: стоимость инференса мешает агентам", "Половина компаний называет цену главным барьером.", "survey"),
]

FACTS = [
    {"source": 1, "fact": "Агенты Северного банка закрывают 40% обращений"},
    {"source": 2, "fact": "Acme Labs пишет каждый вызов в журнал"},
]
CONTEXT = ["Агент на базе LLM сам выбирает инструмент и шаг, а не только отвечает текстом."]
THESIS = "Северный банк и Acme Labs выводят агентов из пилотов туда, где их действия можно проверить."


def _research_sheet(questions: object) -> str:
    return json.dumps(
        {
            "facts": FACTS,
            "context": CONTEXT,
            "terms": [],
            "implications": [],
            "angle": THESIS,
            "questions": questions,
        },
        ensure_ascii=False,
    )


QUESTIONS = {
    "mechanism": "Как Северный банк передал агентам типовые обращения?",
    "proof": "Что в источниках подтверждает, что агенты вышли из пилотов?",
    "novelty": "Чем журнал действий Acme Labs отличается от прежних чат-ботов?",
    "limits": "Где пределы агентов, если OpenAI потратила на них 5 млрд?",  # neither is in the sources
    "practice": "Что делать тем, кто внедряет агентов в поддержку?",
}


# --- The research form of the sheet ------------------------------------------


def test_the_research_sheet_keeps_questions_that_name_only_what_the_sources_name() -> None:
    sheet = parse_knowledge(_research_sheet(QUESTIONS), ITEMS, slots=True)

    assert sheet is not None
    assert sheet.question_slots == ["mechanism", "proof", "novelty", "practice"]
    assert sheet.questions[0] == QUESTIONS["mechanism"]
    assert sheet.slotted_questions()[2] == ("novelty", QUESTIONS["novelty"])
    assert sheet.dropped == {"questions": 1}


def test_the_questions_keep_their_keys_whatever_order_or_language_the_model_used() -> None:
    reordered = {
        "практика": QUESTIONS["practice"],
        "механизм": QUESTIONS["mechanism"],
        "proof": QUESTIONS["proof"],
    }

    sheet = parse_knowledge(_research_sheet(reordered), ITEMS, slots=True)

    assert sheet is not None
    assert sheet.slotted_questions() == [
        ("mechanism", QUESTIONS["mechanism"]),
        ("proof", QUESTIONS["proof"]),
        ("practice", QUESTIONS["practice"]),
    ]


def test_questions_listed_without_keys_take_the_keys_in_order() -> None:
    sheet = parse_knowledge(_research_sheet([QUESTIONS["mechanism"], QUESTIONS["proof"]]), ITEMS, slots=True)

    assert sheet is not None
    assert sheet.question_slots == ["mechanism", "proof"]


def test_the_readers_form_reads_the_same_answer_as_before() -> None:
    """Without `slots` the questions are the reader's: a name drops one, and no keys are kept."""

    answer = json.dumps(
        {"facts": FACTS, "context": CONTEXT, "angle": THESIS, "questions": ["Сколько стоит внедрение?", QUESTIONS["mechanism"]]},
        ensure_ascii=False,
    )

    sheet = parse_knowledge(answer, ITEMS)

    assert sheet is not None
    assert sheet.questions == ["Сколько стоит внедрение?"]
    assert sheet.question_slots == []
    assert "question_slots" not in sheet.as_dict()


def test_the_question_keys_survive_the_metadata_round_trip() -> None:
    sheet = parse_knowledge(_research_sheet(QUESTIONS), ITEMS, slots=True)
    assert sheet is not None

    restored = KnowledgeSheet.from_dict(json.loads(json.dumps(sheet.as_dict(), ensure_ascii=False)))

    assert restored is not None
    assert restored.slotted_questions() == sheet.slotted_questions()


def test_the_research_prompt_asks_five_questions_of_the_thesis_by_key() -> None:
    user = POST_KNOWLEDGE_RESEARCH.build_user(items=ITEMS, topic_label="Агенты", min_chars=900, max_chars=1400)

    assert all(f'"{slot}": "<вопрос>"' in user for slot in QUESTION_SLOTS)
    assert "подтверждает или опровергает тезис" in user
    assert "что делать тем, кто внедряет технологию" in user
    assert POST_KNOWLEDGE_RESEARCH.system(AI_EDITION) == POST_KNOWLEDGE.system(AI_EDITION)
    # The schema holds one required question per key.
    assert POST_KNOWLEDGE_RESEARCH.schema["properties"]["questions"]["required"] == list(QUESTION_SLOTS)


def test_the_research_prompt_differs_from_the_readers_only_in_the_questions() -> None:
    kwargs = {"items": ITEMS, "topic_label": "Агенты", "min_chars": 900, "max_chars": 1400}
    readers = POST_KNOWLEDGE.build_user(**kwargs).splitlines()
    research = POST_KNOWLEDGE_RESEARCH.build_user(**kwargs).splitlines()

    changed = [index for index, (left, right) in enumerate(zip(readers, research, strict=True)) if left != right]

    assert [readers[index][:14] for index in changed] == ["- questions — ", ' "questions": ']


def test_a_moderators_research_prompt_has_no_words_of_the_ai_niche() -> None:
    edition = rubric_edition("Ипотека")
    user = POST_KNOWLEDGE_RESEARCH.build_user(
        items=ITEMS[:1], topic_label="Ипотека", min_chars=900, max_chars=1400, edition=edition
    )
    rule = next(line for line in user.splitlines() if line.startswith("- questions"))

    assert "что это значит для читателя издания и что ему делать" in rule
    assert not AI_NICHE.search(rule)
