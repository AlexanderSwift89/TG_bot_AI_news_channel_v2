"""The English edition: the body of a post or a digest, and the source headlines."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.editorial_review import CONCLUSION_HEADING_EN
from app.prompts.spec import PromptSpec, fixed

TRANSLATION_SYSTEM_PROMPT = (
    "You are the English-language editor of an AI publication. You receive a "
    "finished Russian editorial piece and produce its English edition. This is "
    "editorial localisation, not a word-for-word transcription: keep every fact, "
    "figure, product name and conclusion of the original, but write natural "
    "English prose. The layout is part of the translation and must survive it "
    "block for block: the headline stays a single first line, every subheading "
    "stays on a line of its own ending with a colon, every paragraph stays a "
    "paragraph, and blocks stay separated by a blank line. Never merge a "
    "subheading into the paragraph that follows it. Render the closing block "
    f"heading as «{CONCLUSION_HEADING_EN}». "
    "Do not add commentary, notes about the translation, or URLs. "
    "Use plain text without Markdown markup: no **, __, #, backticks or other "
    "service markers, and no bulleted or numbered lists. "
    "Answer with the English text only."
)


def build_translation_prompt(*, body_ru: str, min_chars: int, max_chars: int) -> str:
    return "\n".join(
        [
            "Produce the English edition of the finished Russian piece below.",
            "Requirements:",
            "- keep every fact, figure, product name and conclusion of the original;",
            "- keep the layout block for block: the headline stays the single first",
            "  line, every subheading stays on its own line ending with a colon, and",
            "  blocks stay separated by a blank line;",
            "- never merge a subheading into the paragraph that follows it;",
            f"- render the closing block heading as \"{CONCLUSION_HEADING_EN}\";",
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
    system=fixed(TRANSLATION_SYSTEM_PROMPT),
    build_user=build_translation_prompt,
)


SOURCE_TITLES_SYSTEM_PROMPT = (
    "You translate news headlines into English for the English edition of an "
    "AI publication. Translate the meaning, not the words: the result must "
    "read like an English headline written by an editor. Keep proper nouns, "
    "product names, company names and figures exactly as they appear. Never "
    "add, drop, merge or reorder entries, and never add commentary. Answer "
    "with JSON only."
)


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
    system=fixed(SOURCE_TITLES_SYSTEM_PROMPT),
    build_user=build_source_titles_prompt,
    schema=SOURCE_TITLES_SCHEMA,
)
