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
