"""The prompt catalogue: every prompt a model receives, by name and version.

Each prompt is a `PromptSpec` -- its name, its version, the system part, the
builder of the user part and the schema of the answer -- and `CATALOGUE` lists
them all. The generator (`app/content_generation.py`) takes its prompts from
here and from nowhere else; the rubric they quote and the parsers that read
the answers stay with the review (`app/editorial_review.py`). A prompt that
names the publication takes the owner's `Edition` (`app/edition.py`, step
DS-0.7b): the AI niche's words by default, a moderator's rubric otherwise.

Moved here out of `app/content_generation.py` and `app/editorial_review.py`
without a byte of text changing (step DS-0.7a of the Discovery v2 stage 2
plan; Stage 1.1 queue item 5.10, R-50): `tests/test_prompt_snapshots.py`
recorded every prompt the generator sends before the move and was not
touched by it. The prompts of stage 2 -- the brief, the policy votes, the
query plan (`app/prompts/plan.py`, step DS-2.7), the grades and the pairs of
the grey zone (`app/prompts/grades.py`, step DS-3.3) -- are born here, with a
version and a schema.

A text change raises the prompt's `version`: `tests/test_prompt_catalogue.py`
holds the version each text was recorded under and fails on a text that
changed without one.
"""

from __future__ import annotations

from app.prompts.author import POST_SUMMARY, POST_SUMMARY_EMPTY, WEEKLY_DIGEST
from app.prompts.brief import TOPIC_BRIEF
from app.prompts.channel import DZEN_ADAPT, MESSENGER_ADAPT, MESSENGER_REVIEW, MESSENGER_REVISION
from app.prompts.cover import IMAGE_PROMPT, LOCAL_COVER
from app.prompts.grades import CANDIDATE_GRADES, STORY_PAIRS
from app.prompts.knowledge import POST_KNOWLEDGE
from app.prompts.plan import QUERY_PLAN
from app.prompts.policy import POLICY_VERDICT
from app.prompts.review import EDITORIAL_REVIEW, EDITORIAL_REVISION, FACT_CHECK, MODERATOR_REVISION
from app.prompts.selection import TOPIC_SELECTION, TOPIC_SELECTION_LOCAL
from app.prompts.spec import PromptSpec
from app.prompts.translation import SOURCE_TITLES, TRANSLATION

CATALOGUE: dict[str, PromptSpec] = {
    spec.name: spec
    for spec in (
        TOPIC_SELECTION,
        TOPIC_SELECTION_LOCAL,
        POST_SUMMARY,
        POST_SUMMARY_EMPTY,
        POST_KNOWLEDGE,
        WEEKLY_DIGEST,
        EDITORIAL_REVIEW,
        FACT_CHECK,
        EDITORIAL_REVISION,
        MODERATOR_REVISION,
        TRANSLATION,
        SOURCE_TITLES,
        MESSENGER_ADAPT,
        DZEN_ADAPT,
        MESSENGER_REVIEW,
        MESSENGER_REVISION,
        IMAGE_PROMPT,
        LOCAL_COVER,
        POLICY_VERDICT,
        TOPIC_BRIEF,
        QUERY_PLAN,
        CANDIDATE_GRADES,
        STORY_PAIRS,
    )
}

__all__ = [
    "CANDIDATE_GRADES",
    "CATALOGUE",
    "DZEN_ADAPT",
    "EDITORIAL_REVIEW",
    "EDITORIAL_REVISION",
    "FACT_CHECK",
    "IMAGE_PROMPT",
    "LOCAL_COVER",
    "MESSENGER_ADAPT",
    "MESSENGER_REVIEW",
    "MESSENGER_REVISION",
    "MODERATOR_REVISION",
    "POLICY_VERDICT",
    "POST_KNOWLEDGE",
    "POST_SUMMARY",
    "POST_SUMMARY_EMPTY",
    "QUERY_PLAN",
    "SOURCE_TITLES",
    "STORY_PAIRS",
    "TOPIC_BRIEF",
    "TOPIC_SELECTION",
    "TOPIC_SELECTION_LOCAL",
    "TRANSLATION",
    "WEEKLY_DIGEST",
    "PromptSpec",
]
