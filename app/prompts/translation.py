"""The English edition: the body of a post or a digest, and the source headlines."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.edition import AI_EDITION, Edition
from app.prompts.spec import PromptSpec


def translation_system(edition: Edition = AI_EDITION) -> str:
    return (
        f"You are the English-language editor of {edition.outlet_en}. You receive a "
        "finished Russian editorial piece and produce its English edition. This is "
        "editorial localisation, not a word-for-word transcription: keep every fact, "
        "figure, product name and conclusion of the original, but write natural "
        "English prose. The layout is part of the translation and must survive it "
        "block for block: the headline stays a single first line, every subheading "
        "stays on a line of its own ending with a colon, every paragraph stays a "
        "paragraph, and blocks stay separated by a blank line. Never merge a "
        "subheading into the paragraph that follows it. Render the closing block "
        f"heading as «{edition.conclusion_en}». "
        "Do not add commentary, notes about the translation, or URLs. "
        "Use plain text without Markdown markup: no **, __, #, backticks or other "
        "service markers, and no bulleted or numbered lists. "
        "Answer with the English text only."
    )


# The administrator's text: the AI edition.
TRANSLATION_SYSTEM_PROMPT = translation_system()


def build_translation_prompt(
    *,
    body_ru: str,
    min_chars: int,
    max_chars: int,
    edition: Edition = AI_EDITION,
) -> str:
    return "\n".join(
        [
            "Produce the English edition of the finished Russian piece below.",
            "Requirements:",
            "- keep every fact, figure, product name and conclusion of the original;",
            "- keep the layout block for block: the headline stays the single first",
            "  line, every subheading stays on its own line ending with a colon, and",
            "  blocks stay separated by a blank line;",
            "- never merge a subheading into the paragraph that follows it;",
            f"- render the closing block heading as \"{edition.conclusion_en}\";",
            "- write natural editorial English, not a word-for-word transcription;",
            "- plain text only: no **, __, # or backticks, no lists, and no URLs;",
            f"- length of the finished text: {min_chars} to {max_chars} characters",
            "  including spaces;",
            "- answer with the English text only, without notes about the translation.",
            "",
            "Russian original:",
            body_ru,
        ]
    )


# One translator for the daily post and for the digest: the digest's marker
# line is detached before the call and put back after it.
TRANSLATION = PromptSpec(
    name="translation",
    version=1,
    system=translation_system,
    build_user=build_translation_prompt,
)


def source_titles_system(edition: Edition = AI_EDITION) -> str:
    return (
        "You translate news headlines into English for the English edition of "
        f"{edition.outlet_en}. Translate the meaning, not the words: the result must "
        "read like an English headline written by an editor. Keep proper nouns, "
        "product names, company names and figures exactly as they appear. Never "
        "add, drop, merge or reorder entries, and never add commentary. Answer "
        "with JSON only."
    )


SOURCE_TITLES_SYSTEM_PROMPT = source_titles_system()


def build_source_titles_prompt(*, titles: Sequence[str]) -> str:
    lines = [
        "Translate each source headline below into English.",
        "Requirements:",
        "- keep proper nouns, product names and figures exactly as they are;",
        "- keep each headline a headline: no trailing period, no added commentary;",
        "- do not merge, split, reorder or omit entries;",
        '- answer with JSON only: {"titles": {"1": "...", "2": "..."}}',
        "",
        "Headlines:",
    ]
    for index, title in enumerate(titles, start=1):
        lines.append(f"{index}. {title}")
    return "\n".join(lines)


# The answer `ContentGenerator._translate_titles_via_llm` reads: positions as
# keys, from 1.
SOURCE_TITLES_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["titles"],
    "properties": {
        "titles": {"type": "object", "additionalProperties": {"type": "string"}},
    },
}

SOURCE_TITLES = PromptSpec(
    name="source_titles_translation",
    version=1,
    system=source_titles_system,
    build_user=build_source_titles_prompt,
    schema=SOURCE_TITLES_SCHEMA,
)
