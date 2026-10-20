"""The provider is asked for JSON where a parser reads the answer, and an unreadable answer once more.

`openspec/changes/structured-answers-v1`, provider part. Nothing asked the
models for JSON: the editor, the fact-checker and the knowledge sheet were
free text that happened to be JSON most of the time. DeepSeek takes
`response_format: {"type": "json_object"}`; GigaChat takes
`{"type": "json_schema", "schema": …, "strict": true}` (developers.sber.ru,
«Сгенерировать ответ», updated 2026-10-07). A provider that refuses the format
is asked again without it, and an answer no parser can read is asked for once
more with the reason. These tests were written before the code.
"""

from __future__ import annotations

import json

from app.config import Settings
from app.content_generation import ContentGenerator, build_chat_payload
from app.editorial_review import QUALITY_CRITERIA
from app.prompts.review import editor_verdict_schema


def _answer(text: str) -> dict[str, object]:
    return {
        "model": "m",
        "choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


class Wire:
    """A provider that answers from a script and remembers every request."""

    def __init__(self, generator: ContentGenerator, *replies: object) -> None:
        self.replies = list(replies)
        self.requests: list[dict[str, object]] = []
        generator._post_chat = self  # type: ignore[method-assign]
        self.generator = generator

    def __call__(self, provider: str, payload: dict[str, object], timeout: int) -> dict[str, object] | None:
        self.requests.append(json.loads(json.dumps(payload)))
        reply = self.replies.pop(0)
        if isinstance(reply, str) and reply.startswith("HTTP "):
            self.generator._last_request_error = reply
            return None
        return _answer(str(reply))


def _generator(settings: Settings, provider: str = "deepseek", **overrides: object) -> ContentGenerator:
    keys = {"deepseek_api_key": "k"} if provider == "deepseek" else {"gigachat_api_key": "bearer.token"}
    return ContentGenerator(settings=settings.model_copy(update={"content_provider": provider, **keys, **overrides}))


VERDICT = json.dumps({"verdict": "approve", "scores": {"grounding": 5}, "issues": []})


def _review(generator: ContentGenerator, provider: str = "deepseek") -> str | None:
    return generator._complete_text(
        provider=provider,
        system_prompt="Отвечай только JSON.",
        user_prompt="Оцени текст.",
        kind="editorial_review",
        schema=editor_verdict_schema(QUALITY_CRITERIA),
    )


def test_the_payload_is_unchanged_without_a_format(settings: Settings) -> None:
    plain = build_chat_payload(settings, "deepseek", "s", "u", None, "editorial_review")

    assert "response_format" not in plain


def test_deepseek_is_asked_for_a_json_object(settings: Settings) -> None:
    generator = _generator(settings)
    wire = Wire(generator, VERDICT)

    assert _review(generator) == VERDICT
    assert wire.requests[0]["response_format"] == {"type": "json_object"}


def test_gigachat_is_given_the_schema_with_the_rubric_keys(settings: Settings) -> None:
    generator = _generator(settings, "gigachat")
    wire = Wire(generator, VERDICT)

    _review(generator, "gigachat")

    fmt = wire.requests[0]["response_format"]
    assert fmt["type"] == "json_schema" and fmt["strict"] is True
    scores = fmt["schema"]["properties"]["scores"]
    assert set(scores["properties"]) == {criterion.key for criterion in QUALITY_CRITERIA}
    assert set(scores["required"]) == set(scores["properties"])


def test_a_text_call_is_never_asked_for_json(settings: Settings) -> None:
    generator = _generator(settings)
    wire = Wire(generator, "Текст статьи.")

    generator._complete_text(provider="deepseek", system_prompt="s", user_prompt="u", kind="post_summary")

    assert "response_format" not in wire.requests[0]


def test_the_switch_turns_the_format_off(settings: Settings) -> None:
    generator = _generator(settings, llm_structured_output=False)
    wire = Wire(generator, VERDICT)

    _review(generator)

    assert "response_format" not in wire.requests[0]


def test_a_refused_format_is_dropped_and_not_sent_again(settings: Settings) -> None:
    generator = _generator(settings, "gigachat")
    wire = Wire(generator, "HTTP 422 Unprocessable Entity | Invalid params: response_format", VERDICT, VERDICT)

    assert _review(generator, "gigachat") == VERDICT
    _review(generator, "gigachat")

    assert "response_format" in wire.requests[0]
    assert "response_format" not in wire.requests[1]
    assert "response_format" not in wire.requests[2]


def test_an_unreadable_answer_is_asked_for_once_more(settings: Settings) -> None:
    generator = _generator(settings)
    wire = Wire(generator, "Вердикт: одобрено, всё хорошо.", VERDICT)

    assert _review(generator) == VERDICT

    repair = wire.requests[1]["messages"]
    assert repair[-2] == {"role": "assistant", "content": "Вердикт: одобрено, всё хорошо."}
    assert "JSON" in repair[-1]["content"] and repair[-1]["role"] == "user"
    log = generator.drain_prompt_logs()[-1]
    assert log["response"] == VERDICT


def test_a_second_unreadable_answer_is_kept_for_the_parser_to_refuse(settings: Settings) -> None:
    generator = _generator(settings)
    Wire(generator, "не JSON", "снова не JSON")

    assert _review(generator) == "не JSON"


def test_a_text_answer_is_never_repaired(settings: Settings) -> None:
    generator = _generator(settings)
    wire = Wire(generator, "Просто текст статьи без JSON.")

    generator._complete_text(provider="deepseek", system_prompt="s", user_prompt="u", kind="post_summary")

    assert len(wire.requests) == 1
