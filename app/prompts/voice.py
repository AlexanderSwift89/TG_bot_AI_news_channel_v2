"""The author's voice, by edition (`openspec/changes/post-knowledge-sheet-v1`).

The administrator's edition is a tech blog about AI, and its author writes
like one. Every other edition speaks in its own voice -- a moderator's rubric
about mortgages is not a tech blog -- so the sentence is the AI edition's
alone and other editions get nothing (`prompt-catalogue-v1`, «Промпты
говорят голосом издания владельца»).
"""

from __future__ import annotations

from app.edition import AI_EDITION, Edition

TECH_BLOGGER_VOICE_RU = (
    "Пиши как сильный техноблогер для практиков: объясняй, как технология устроена и что она "
    "меняет для тех, кто её внедряет; переводи термин на человеческий язык одной фразой; держи "
    "свою позицию и аргументируй её фактами из источников; без хайпа, превосходных степеней без "
    "цифр и пересказа пресс-релизов."
)


def voice_for(edition: Edition) -> str:
    """The voice sentence of an edition's author; empty for every edition but AI."""

    return TECH_BLOGGER_VOICE_RU if edition == AI_EDITION else ""


# What a meaning block does instead of retelling one source
# (`post-thesis-analysis-v1`): the tech blog's three questions for the AI
# edition, a neutral «why it matters» for every other one.
ANALYSIS_FRAME_AI_RU = (
    "- блоки не пересказывают новости по одной: каждый объясняет, как это устроено, где пределы и "
    "риски и что из этого следует для тех, кто внедряет;"
)
ANALYSIS_FRAME_RU = (
    "- блоки не пересказывают новости по одной: каждый объясняет, почему это важно и что из этого "
    "следует для читателя;"
)


def analysis_frame_for(edition: Edition) -> str:
    """The author's line of what a block explains, in the edition's voice."""

    return ANALYSIS_FRAME_AI_RU if edition == AI_EDITION else ANALYSIS_FRAME_RU


# Whom the last of the five questions of the research sheet asks for advice
# (`post-author-dossier-v1`, D2): the tech blog's practitioners, every other
# edition's reader. The conclusion of the article answers it.
PRACTICE_QUESTION_AI_RU = "что делать тем, кто внедряет технологию"
PRACTICE_QUESTION_RU = "что это значит для читателя издания и что ему делать"


def practice_question_for(edition: Edition) -> str:
    """What the `practice` question asks, in the edition's voice."""

    return PRACTICE_QUESTION_AI_RU if edition == AI_EDITION else PRACTICE_QUESTION_RU
