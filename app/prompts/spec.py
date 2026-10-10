"""`PromptSpec`: one prompt as a contract between the service and a model."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class PromptSpec:
    """One prompt: its name, its version, its two parts and the answer it asks for.

    `system` and `build_user` produce the two parts a model receives. Both are
    callables, because both may take inputs: a system part names the owner's
    edition (`app/edition.py`) and, for a channel version, its character
    budget; every user part carries the material. `version` is raised with any
    change of text --
    `tests/test_prompt_catalogue.py` fails on a prompt whose text changed under
    the version it was recorded with. `schema` describes the JSON object the
    prompt asks for and is `None` for free text. It documents the answer; the
    answer is still read by the lenient parsers next to the loops
    (`app/editorial_review.py`, `app/content_generation.py`).
    """

    name: str
    version: int
    system: Callable[..., str]
    build_user: Callable[..., str]
    schema: Mapping[str, Any] | None = None


def fixed(text: str) -> Callable[[], str]:
    """A system part that takes no inputs: the text itself."""

    def system() -> str:
        return text

    return system
