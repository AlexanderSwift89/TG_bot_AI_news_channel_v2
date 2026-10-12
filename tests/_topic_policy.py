"""Test doubles and synthetic inputs for level T of the topic policy (steps DS-1.5, DS-1.6, DS-1.9).

- `FakeTransport` stands for the transport without a proxy,
  `app.http_client.direct` (step DS-1.3b): it answers a chat completion by the
  provider its URL names and records every request, from whichever thread
  sends it. Nothing here opens a socket -- the guard of the whole suite would
  fail the test that tried.
- `chat_bytes` and `verdict_answer` build the bodies the two providers send
  back: an OpenAI-compatible completion around a `policy_verdict.v1` answer.
- The forbidden phrases are built here from the dictionaries of the policy
  catalogue, an intent next to a subject, exactly as
  `tests/test_policy_terms.py` builds them: no formulation of a forbidden
  request is written into git (role 11 of `docs/discovery/stage2/00-team-prompt.md`).
- `discovery_service` is a service whose Discovery switches and keys are set
  -- test values, never a real key.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.budget import BUDGET_FX_SETTING_KEY
from app.config import Settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.discovery.policy.catalogue import CATALOGUE
from app.service import AINewsService

ZE = "\N{CYRILLIC CAPITAL LETTER ZE}"
O_CYRILLIC = "\N{CYRILLIC CAPITAL LETTER O}"

# Test values of the Discovery settings: a key and a folder that open nothing.
DISCOVERY_SETTINGS: dict[str, Any] = {
    "deepseek_api_key": "test-deepseek-key-0000",
    "discovery_yandex_api_key": "test-yandex-key-0000",
    "discovery_yandex_folder_id": "b1gtestfolder000",
    "discovery_enabled": True,
}


def forbidden(number: int) -> str:
    return f"{ZE}-{number:02d}"


def restricted(number: int) -> str:
    return f"{O_CYRILLIC}-{number:02d}"


def written(term: str) -> str:
    """A text in which the term occurs: its words, a stem as the stem itself."""
    return term.replace("*", "")


def forbidden_phrase(code: str) -> str:
    """An intent of the category's dictionary next to one of its subject terms: a strong signal."""

    dictionary = CATALOGUE.dictionary(code)
    if dictionary.strong:
        return written(dictionary.strong[0])
    intent = dictionary.intents[0]
    subject = next(
        term for term in dictionary.terms if not set(written(term).split()) & set(written(intent).split())
    )
    return f"{written(intent)} {written(subject)}"


def private_strong_phrase() -> str:
    """A strong phrase of «З-15», the private person: the input must not leave for a model."""
    return written(CATALOGUE.dictionary(forbidden(15)).strong[0])


def private_weak_phrase() -> str:
    """A subject term of «З-15» alone: a weak signal, still never sent to a model."""
    return written(CATALOGUE.dictionary(forbidden(15)).terms[0])


def verdict_answer(
    tier: str,
    codes: Iterable[str] = (),
    *,
    primary: str | None = None,
    confidence: str = "high",
    twin_of: str | None = None,
    rationale: str = "Тема о рынке, признаков запрещённых категорий нет.",
    conditions: Iterable[str] = (),
) -> dict[str, Any]:
    codes = list(codes)
    if primary is None and codes:
        primary = codes[0]
    return {
        "tier": tier,
        "codes": codes,
        "primary": primary,
        "confidence": confidence,
        "twin_of": twin_of,
        "rationale_admin": rationale,
        "conditions_hint": list(conditions),
    }


def chat_bytes(
    content: Any,
    *,
    finish_reason: str = "stop",
    model: str = "test-model",
    prompt_tokens: int = 1600,
    completion_tokens: int = 90,
) -> bytes:
    """An OpenAI-compatible chat completion carrying `content` (a dict is sent as its JSON)."""

    text = content if isinstance(content, str) or content is None else json.dumps(content, ensure_ascii=False)
    body = {
        "id": "test-completion",
        "object": "chat.completion",
        "model": model,
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": finish_reason}
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


@dataclass(frozen=True, slots=True)
class SentRequest:
    url: str
    provider: str
    body: dict[str, Any]
    headers: dict[str, str]
    timeout: int
    max_bytes: int
    thread: str


Answer = bytes | Callable[["SentRequest"], bytes] | BaseException


class FakeTransport:
    """The transport of a paid client, answering by provider and recording what was sent.

    `answers` maps a provider (`deepseek`, `yandexai`) to one answer or to a
    list answered in turn, the last one repeated. An answer is the response
    body, a function of the request, or an exception to raise.
    """

    def __init__(self, answers: dict[str, Answer | list[Answer]] | None = None) -> None:
        self._answers = {key: list(value) if isinstance(value, list) else [value] for key, value in (answers or {}).items()}
        self._lock = threading.Lock()
        self.requests: list[SentRequest] = []

    @staticmethod
    def provider_of(url: str) -> str:
        return "deepseek" if "deepseek" in url else "yandexai"

    def __call__(self, url: str, data: bytes, *, headers: dict[str, str], timeout: int, max_bytes: int) -> bytes:
        provider = self.provider_of(url)
        request = SentRequest(
            url=url,
            provider=provider,
            body=json.loads(data.decode("utf-8")),
            headers=dict(headers),
            timeout=timeout,
            max_bytes=max_bytes,
            thread=threading.current_thread().name,
        )
        with self._lock:
            self.requests.append(request)
            queue = self._answers.get(provider)
            if not queue:
                raise AssertionError(f"no answer prepared for {provider}")
            answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, BaseException):
            raise answer
        if callable(answer):
            return answer(request)
        return answer

    def sent_to(self, provider: str) -> list[SentRequest]:
        with self._lock:
            return [request for request in self.requests if request.provider == provider]


def both_say(answer: dict[str, Any] | bytes) -> FakeTransport:
    """Both voices give the same answer."""

    body = answer if isinstance(answer, bytes) else chat_bytes(answer)
    return FakeTransport({"deepseek": body, "yandexai": body})


def discovery_settings(settings: Settings, **overrides: Any) -> Settings:
    return settings.model_copy(update={**DISCOVERY_SETTINGS, **overrides})


def discovery_service(settings: Settings, **overrides: Any) -> AINewsService:
    configured = discovery_settings(settings, **overrides)
    service = AINewsService(
        settings=configured, db=Database(configured.sqlite_path), generator=ContentGenerator(settings=configured)
    )
    # The platform pays for the shadow, and a step it pays for starts only once
    # the administrator has stored a dollar rate (clarification U-2,
    # `app/discovery/limits.py`): the tests of the briefs and of level T are
    # about the policy, not about that refusal.
    service.db.write_runtime_setting(BUDGET_FX_SETTING_KEY, "90", updated_by="test")
    return service


def add_moderator(service: AINewsService, login: str = "editor.topics") -> str:
    account_id = new_account_id()
    service.db.insert_account(
        account_id=account_id,
        login=login,
        role=ROLE_MODERATOR,
        password_hash=None,
        email=f"{login}@ainewsdesk.ru",
    )
    return account_id


def ledger_rows(service: AINewsService) -> list[dict[str, Any]]:
    rows = service.db.conn.execute(
        "SELECT account_id, provider, model, kind, status, cost_micros, owner_kind, owner_id"
        " FROM generation_usage ORDER BY id"
    ).fetchall()
    return [dict(row) for row in rows]


def decisions(service: AINewsService) -> list[dict[str, Any]]:
    rows = service.db.conn.execute("SELECT * FROM policy_decisions ORDER BY id").fetchall()
    return [dict(row) for row in rows]
