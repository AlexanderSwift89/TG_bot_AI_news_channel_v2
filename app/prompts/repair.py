"""The second turn of a structured call whose answer no parser could read (`structured-answers-v1`).

Not a prompt of its own: the request is repeated with the model's unreadable
answer as the assistant's turn and this note as the user's, so the model
sees exactly what it is asked to fix. One repeat at most, and only for the
calls whose answer is JSON (`JSON_CHAT_KINDS` in `app/content_generation.py`).
"""

from __future__ import annotations

STRUCTURED_REPAIR_RU = (
    "Твой ответ не читается как JSON-объект: {reason}. Повтори ответ одним JSON-объектом точно по "
    "формату из задания — без пояснений, без Markdown и без текста до и после объекта."
)


def repair_request(reason: str) -> str:
    """The user turn that asks for the same answer as one readable JSON object."""

    return STRUCTURED_REPAIR_RU.format(reason=reason)
